#!/usr/bin/env python3
"""Screenshot a slop_ramus GUI app on a real Xvfb display.

This sandbox blocks unix-socket creation, so Xvfb cannot listen on
/tmp/.X11-unix and `xvfb-run` never produces a usable display (libxcb-cursor0
IS installed; Qt's error hint about it is a red herring). The workaround is a
TCP-only Xvfb:

    Xvfb :99 -nolisten unix -listen tcp -ac -screen 0 1280x900x24
    DISPLAY=127.0.0.1:99 QT_QPA_PLATFORM=xcb python3 -m slop_ramus.viewer model

This script automates: free-display discovery, Xvfb startup, app launch,
screenshot via xwd, xwd->PNG conversion via ffmpeg, and full cleanup.

Usage:
    python3 tools/xvfb_screenshot.py viewer path/to/model.rsf -o shot.png
    python3 tools/xvfb_screenshot.py editor path/to/model.rsf -o shot.png \
        --wait 6 --size 1280x900x24

Requires: Xvfb, xwd (x11-apps), ffmpeg. Importable: capture("viewer", ...).
"""

from __future__ import annotations

import argparse
import contextlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
X_TCP_BASE_PORT = 6000  # X display :N listens on TCP port 6000+N
APPS = ("viewer", "editor")


def _process_is_live(pid: int) -> bool:
    """True when ``pid`` exists and is NOT stopped/zombie/exiting.

    ``os.kill(pid, 0)`` is not enough in this sandbox: killed Xvfb servers
    linger as stopped processes, so the signal succeeds while the server
    answers nothing. Read the state field of /proc/<pid>/stat instead.
    """
    if pid <= 0:
        return False
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as fh:
            fields = fh.read().rsplit(")", 1)
        if len(fields) < 2:
            return False
        state = fields[1].split()[0]
    except (OSError, IndexError):
        return False
    return state not in ("Z", "T", "t", "X", "x")


def _reap_stale_locks(start: int, tries: int) -> None:
    """Remove /tmp/.X<N>-lock files left by servers that no longer run.

    Xvfb refuses to start when a lock exists for the display, even though the
    TCP port is free, so a killed run would otherwise poison that display
    number for every later run.
    """
    for n in range(start, start + tries):
        # X servers always place their lock in /tmp; this is the location the
        # X protocol itself inspects, not a directory of our choosing.
        lock = Path(f"/tmp/.X{n}-lock")  # noqa: S108
        try:
            pid = int(lock.read_text().split()[0])
        except (OSError, ValueError, IndexError):
            continue
        if _process_is_live(pid):
            continue
        with contextlib.suppress(OSError):
            lock.unlink()


def _unix_display_held(n: int) -> bool:
    """True when any X socket for display ``n`` still exists.

    Xvfb refuses to start when one does, and reports "server already running" -
    even for a socket left behind by a *stopped* server, which has no lock file
    and answers nothing on its TCP port. Both of the older probes therefore saw
    such a display as free, Xvfb exited immediately, and the caller waited out
    its timeout. ``/proc/net/unix`` lists them, abstract (``@``) or not.
    """
    try:
        with open("/proc/net/unix", encoding="utf-8", errors="replace") as listing:
            for line in listing:
                fields = line.split()
                if len(fields) < 8:
                    continue
                path = fields[-1].lstrip("@")
                if path == f"/tmp/.X11-unix/X{n}":
                    return True
    except OSError:
        return False
    return False


def find_free_display(start: int = 99, tries: int = 20) -> int:
    """Return an X display number whose TCP port (6000+N) is currently free.

    A port counts as free only if nothing accepts connections on it AND we
    can bind it: this sandbox sometimes leaves stopped (zombie) Xvfb
    processes holding a listen port without speaking the X protocol. Stale
    X lock files are cleared first, since Xvfb refuses a locked display even
    when the port is free.
    """
    _reap_stale_locks(start, tries)
    for n in range(start, start + tries):
        if _unix_display_held(n):
            continue
        # A live lock holder owns the display even when its TCP port looks
        # free: `xvfb-run` starts Xvfb with -nolisten tcp, so connect()/bind()
        # both succeed for a display that is very much in use. Checking only
        # the port made Xvfb abort with "server already running".
        lock = Path(f"/tmp/.X{n}-lock")  # noqa: S108
        if lock.exists():
            try:
                holder = int(lock.read_text().split()[0])
            except (OSError, ValueError, IndexError):
                holder = 0
            if _process_is_live(holder):
                continue

        port = X_TCP_BASE_PORT + n
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.settimeout(0.3)
            try:
                probe.connect(("127.0.0.1", port))
            except OSError:
                pass  # nothing listening: good, candidate
            else:
                continue  # something answers: in use
        # Deliberately WITHOUT SO_REUSEADDR: a killed Xvfb can linger as a
        # stopped process that still owns its listening socket, so the port
        # answers nothing yet cannot be bound. With SO_REUSEADDR the probe
        # reports such a display as free and Xvfb then dies with "server
        # already running", which surfaced as a 10s timeout.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return n
    raise RuntimeError(f"No free X display number in range {start}..{start + tries - 1}")


def _wait_for_port(
    port: int, timeout: float = 10.0, proc: subprocess.Popen | None = None
) -> None:
    """Block until 127.0.0.1:port accepts TCP connections.

    Fails immediately if ``proc`` (the Xvfb server) exits: waiting the full
    timeout for a dead server turned one bad display number into a 10 s stall
    with no explanation.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.5)
            try:
                s.connect(("127.0.0.1", port))
            except OSError:
                if proc is not None and proc.poll() is not None:
                    raise TimeoutError(
                        f"Xvfb exited ({proc.returncode}) before listening on port {port}"
                    ) from None
                time.sleep(0.2)
            else:
                return
    raise TimeoutError(f"Xvfb did not start listening on TCP port {port}")


def _stop(proc: subprocess.Popen | None) -> None:
    """Terminate a subprocess, escalating to kill if needed."""
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5.0)


def _read_tail(path: Path, limit: int = 500) -> str:
    """Read the last `limit` characters of a text file, tolerating failures."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")[-limit:]
    except OSError:
        return "(stderr log unavailable)"


def _start_xvfb(size: str = "1280x900x24", attempts: int = 3) -> tuple[int, subprocess.Popen]:
    """Start Xvfb on the first display that actually comes up.

    ``find_free_display`` only checks the lock file and the TCP port, and in
    this sandbox a stopped (zombie) server can hold a display in a way neither
    test sees - Xvfb then exits with "server already running" and the caller
    waited the full timeout for nothing. Trying the next candidate turns that
    into a non-event, and the server's own stderr is captured so a real failure
    says why instead of just timing out.
    """
    errors: list[str] = []
    for _ in range(attempts):
        display = find_free_display()
        log_path = Path(tempfile.gettempdir()) / f"xvfb_server_{display}.log"
        with open(log_path, "wb") as log:
            proc = subprocess.Popen(
                [
                    "Xvfb", f":{display}",
                    "-nolisten", "unix", "-listen", "tcp", "-ac",
                    "-screen", "0", size,
                ],
                stdout=subprocess.DEVNULL,
                stderr=log,
            )
            try:
                _wait_for_port(X_TCP_BASE_PORT + display, proc=proc)
            except TimeoutError as exc:
                _stop(proc)
                errors.append(f"display {display}: {exc} {_read_tail(log_path, 200)}")
                continue
        return display, proc
    raise RuntimeError("Xvfb could not start on any free display:\n" + "\n".join(errors))


def capture(
    app: str,
    model: str | None,
    out: str,
    wait: float = 5.0,
    size: str = "1280x900x24",
) -> Path:
    """Run slop_ramus.{app} on a fresh TCP Xvfb display and capture a PNG.

    Args:
        app: "viewer" or "editor".
        model: optional model file to open at startup.
        out: output PNG path.
        wait: seconds to let the app start and paint before capturing.
        size: Xvfb screen geometry WxHxD.

    Returns:
        The PNG path.

    Raises:
        RuntimeError: required tools missing, or the app exited early.
        subprocess.CalledProcessError: xwd or ffmpeg failed.
    """
    if app not in APPS:
        raise ValueError(f"Unknown app {app!r}; expected one of {APPS}")
    missing = [t for t in ("Xvfb", "xwd", "ffmpeg") if shutil.which(t) is None]
    if missing:
        raise RuntimeError(f"Required tools not found: {', '.join(missing)}")

    display, xvfb = _start_xvfb(size)
    env = os.environ.copy()
    env["DISPLAY"] = f"127.0.0.1:{display}"
    env["QT_QPA_PLATFORM"] = "xcb"

    xwd_path = Path(tempfile.gettempdir()) / f"xvfb_shot_{display}.xwd"
    stderr_path = Path(tempfile.gettempdir()) / f"xvfb_shot_{display}.log"
    app_proc: subprocess.Popen | None = None
    try:
        cmd = [sys.executable, "-m", f"slop_ramus.{app}"]
        if model:
            cmd.append(model)
        try:
            with open(stderr_path, "wb") as stderr_file:
                app_proc = subprocess.Popen(
                    cmd,
                    cwd=str(PROJECT_ROOT),
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=stderr_file,
                )
        except OSError as e:
            raise RuntimeError(f"Failed to launch {app}: {e}") from e
        time.sleep(wait)
        if app_proc.poll() is not None:
            raise RuntimeError(
                f"{app} exited early; stderr tail:\n{_read_tail(stderr_path)}"
            )

        subprocess.run(
            ["xwd", "-root", "-out", str(xwd_path)],
            env=env,
            check=True,
            timeout=30.0,
        )
        subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(xwd_path), str(out)],
            check=True,
            timeout=60.0,
        )
        return Path(out)
    finally:
        _stop(app_proc)
        _stop(xvfb)
        xwd_path.unlink(missing_ok=True)
        stderr_path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(
        description="Screenshot a slop_ramus GUI app on a real TCP Xvfb display."
    )
    parser.add_argument("app", choices=APPS, help="which app to launch")
    parser.add_argument("model", nargs="?", help="optional model file to open")
    parser.add_argument("-o", "--out", required=True, help="output PNG path")
    parser.add_argument(
        "--wait", type=float, default=5.0,
        help="seconds to wait before capturing (default 5)",
    )
    parser.add_argument(
        "--size", default="1280x900x24",
        help="Xvfb screen geometry (default 1280x900x24)",
    )
    args = parser.parse_args(argv)
    try:
        png = capture(args.app, args.model, args.out, wait=args.wait, size=args.size)
    except (RuntimeError, ValueError, TimeoutError, subprocess.CalledProcessError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"screenshot: {png}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
