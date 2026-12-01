# slop_ramus

A Python rewrite of [Ramus](https://github.com/Vitaliy-Yakovchuk/ramus), the Java
IDEF0/DFD modeller — plus an **MCP server** so an LLM can read, edit, validate and
export the same diagrams you have open.

IDEF0 today (DFD/DFDS are not implemented yet). Work in progress: `STATUS.md` is
the authoritative inventory — what exists, what is missing for parity, and test
coverage.

---

## Requirements

- **Python 3.12+**
- **PySide6** (the GUI and the sheet renderer)
- `jsonschema`, `defusedxml` (`.idef0.json` validation, safe `.rsf` parsing)
- For the live MCP server only: `mcp`, `pydantic`, `starlette`, `uvicorn`

## Install

```bash
cd slop_ramus
python3 -m pip install -e .          # editor + viewer
python3 -m pip install -e '.[mcp]'   # also the MCP server
python3 -m pip install -e '.[dev]'   # also pytest
```

That gives you two entry points:

| Command | What it starts |
|---|---|
| `slop-ramus [model]` | the editor |
| `slop-ramus-viewer [model]` | the read-only viewer |

The `python3 -m slop_ramus.…` forms below work without installing.

## Launch

```bash
# Editor - asks which notation the new model is drawn in
python3 -m slop_ramus.editor

# Editor with a model open
python3 -m slop_ramus.editor model.rsf
python3 -m slop_ramus.editor "~/Projects/ramus/dest/doc/en/Enterprise activity.rsf"

# Read-only viewer
python3 -m slop_ramus.viewer model.rsf
```

Launched without a model, the window opens full screen with the notation choice
filling the diagram area - **IDEF0**, **DFD** or **DFDS**: the same question and
the same default (IDEF0) as Ramus' `NewProjectDialog`, instead of opening a
ready-made IDEF0 frame. Picking one draws the empty context sheet there in that
notation; pass a path to skip the choice. Each level created afterwards asks
again (`Ctrl+D`), so this only decides where the model starts.

All three model formats open in both apps and are auto-detected:

| Format | What it is |
|---|---|
| `.rsf` | legacy Ramus ZIP archive — read, and saved back **merge-style** (tables this app does not manage stay byte-identical) |
| `.idef0.json` | native format, full hierarchy, JSON Schema 2020-12 validated |
| doc JSON | the flat single-level document format (what `export_model` writes with `format: "doc"`) |

A single-box root opens as the **A-0 context** sheet; decompose a box to get `A0`,
`A1`, … below it.

A level can be drawn as **IDEF0**, **DFD** or **DFDS** - **Diagram → Level notation**
(or the activity dialog's *Shows as level*, or MCP `set_level_type`). Decomposing asks
for the notation first (`Ctrl+D`), preselected from the box, because that choice belongs
to the level being created - the same question Ramus asks in its context master dialog.
Unlike the original, it can also be changed afterwards, on a level that already has
boxes.

On a DFD level a process is a rounded rectangle, arrows may enter any side and every
border strip works in both directions; FIPS 183 / ICOM checks are skipped. DFDS draws
role boxes with small rounded corners. Externals keep their double top/left rule and
data stores their code column on every notation.

## Editing

Mouse:

| Gesture | Effect |
|---|---|
| Double-click empty canvas | add a box there |
| Drag a box | move it (arrows follow) |
| Box corner/edge handles | resize (minimum 60×40) |
| Drag from a box's orange port dot | draw an arrow; release on another box or near the sheet edge |
| Press inside the 20 px sheet border | spawn a boundary arrow without changing tool |
| Drag an arrow's shaft | slide that segment perpendicular to itself (a straight arrow takes its label along) |
| **Ctrl**+drag a shaft | insert a break point there |
| Shift+drag a shaft | always grab the shaft, never the endpoint |
| Drag an arrow's tip square | detach that end and re-attach it elsewhere |
| Drag an arrow's label | move the label; bottom-right handle resizes it |
| Double-click a box, arrow or label | open its properties / rename |
| Right-click | context menu: detach arrow ends, delete, add box |
| Wheel / **Ctrl**+`+` / **Ctrl**+`-` / **Ctrl**+`0` | zoom, zoom, zoom, fit |
| Middle-drag or **Space**+drag | pan |

Keyboard:

| Keys | Effect |
|---|---|
| `Ctrl+O` / `Ctrl+S` / `Ctrl+Shift+S` | open / save / save as |
| `Ctrl+Z` / `Ctrl+Y` | undo / redo (one step per edit) |
| `Ctrl+N` | add a box at the next staircase slot |
| `F2` / `Del` | edit / delete the selection (deleting a box removes its arrows) |
| `Ctrl+D` / `Ctrl+Down` / `Ctrl+Up` | decompose (asks for the level's notation and name) / drill down / go up |
| `Ctrl+E` | FIPS 183 + ICOM diagnostics for this level |
| *Diagrams → Add External Reference / Data Store* | create a box that is not a process (own outline, never decomposed) |
| `Ctrl+Shift+O` | outline every object that overlaps another in red |
| `Ctrl+Shift+M` | show/hide the model tree (left dock: every level, click to open) |
| `Ctrl+Shift+[` / `Ctrl+Shift+]` / `Ctrl+Shift+D` | detach arrow start / end / both |

Double-clicking a box opens its properties, including **function type** (Ramus' `F_TYPE`: the process classifications, external reference, data store). External references are drawn with a second rule along their top and left edges and data stores with a divider, exactly as Ramus draws them; neither is ever decomposed.

Double-clicking an arrow opens its properties: label text and **alternative text**, alignment, transparent background, font, colour, stroke style, the tilda, and tunnel brackets at either end.

An arrow end attached to the sheet border is **pinned to that edge**: it slides along it, cannot be dragged away, and the line is drawn out to the frame. A straight arrow drags its label along when moved; a bent one leaves the label where you put it.

The **Settings** drawer (toolbar pencil) holds the auto-fit toggle, arrow thickness and the defaults for new arrows (transparent label, label alignment, label font size). They are remembered across sessions in `editor.json` beside the MCP settings.

The drawer follows your system theme; its colours are computed from the palette with a contrast floor, so the hint text stays readable in light and dark themes.

The same drawer has **Apply to this diagram** at the bottom: *Label style to all arrows* re-styles every arrow on the open level with those defaults, and *Fit all boxes to text* grows any box that cannot hold its name. Each is a single undo step and leaves other levels alone.

File menu also has **Export PNG/SVG** (current level) and **Export All Levels**,
which writes one file per diagram named by node index.

## MCP server

One server, bound to the open editor. (An older headless stdio server was
removed: it could only edit its own JSON document, never a real `.rsf` model.)

Enable it in the app: toolbar **MCP server** button, or **File → MCP Server…**.
Nothing listens until you do.

- **Port** defaults to `8765` and is remembered; `0` picks a free one.
- **Token** is generated once and **persisted**, so the client configuration you
  paste works on every later launch. Located at
  `~/.config/slop_ramus/mcp.json` (mode `0600` inside a `0700` directory;
  `%APPDATA%` on Windows, `~/Library/Application Support` on macOS).
  **New token…** rotates it.
- **Start automatically when the editor opens** keeps the listener up with the
  window, so you never touch the agent config again.
- **Copy configuration** gives you the exact JSON to paste:

```json
{
  "mcpServers": {
    "ramus": {
      "type": "http",
      "url": "http://127.0.0.1:8765/mcp",
      "headers": { "Authorization": "Bearer <the token from the dialog>" }
    }
  }
}
```

Environment overrides (nothing secret is written to disk when they are used):
`RAMUS_MCP_TOKEN`, `RAMUS_MCP_PORT`, `RAMUS_MCP_CONFIG_DIR`.

**35 tools** (14 read / 21 write), read-only unless you tick *Allow edits*:

- **read**: `get_guide`, `get_model`, `list_levels`, `get_diagram`, `get_activity`, `get_selection`, `find`, `validate`, `find_overlaps`, `list_owners`, `render_svg`, `export_diagram`, `export_model`, `wait_for_change`
- **write**: `add_activity`, `set_activity`, `delete_activity`, `add_arrow`, `set_arrow`, `move_arrow`, `move_arrow_label`, `break_arrow`, `delete_arrow`, `detach_arrow_end`, `apply_label_style`, `fit_boxes`, `move_activities`, `rename_stream`, `duplicate_activity`, `decompose_activity`, `undecompose_activity`, `set_level_type`, `set_view`, `undo`, `redo`

Plus resources `ramus://guide`, `ramus://model`, `ramus://model/svg` and a
`model-review` prompt.

**The server documents itself** — you do not need IDEF0 instructions in your
agent configuration. The `initialize` handshake carries a short brief and the
`get_guide` tool (or the `ramus://guide` resource) returns the full guide: ICOM
sides, coordinates, the node scheme, FIPS 183 rules and per-tool recipes.

**Concurrency.** Every mutation must echo the `revision` it read from
`get_model`; a stale revision is refused, so two clients cannot clobber each
other and the user's own edits always win. Edits land in the window immediately
and are undoable there — nothing is written to disk until you save.

**Security.** Loopback only, `Host` allow-list, browser `Origin` headers
refused, constant-time bearer check, 256 KB body cap. No shell and no file
system access; `export_*` write only to a path you pass explicitly.

## Tests

```bash
python3 -m pytest tests/unit -q                  # ~0.6 s
python3 -m pytest tests/e2e/test_mcp_live.py -q  # live MCP, ~11 s
python3 -m pytest tests/e2e/test_editor_gui.py -q
python3 -m pytest tests/ -q \
  --ignore=tests/e2e/test_adversarial_m1_challenger2.py   # ~2 min
```

`tests/e2e/test_adversarial_m1_challenger2.py` is a multiprocess/sleep stress
suite that takes several minutes; run it deliberately.

Headless machines: set `QT_QPA_PLATFORM=offscreen` (the e2e fixtures do it for
you). If a display is needed for a real window, an X server is required —
`xvfb-run -a` works on a normal Linux box.

Set `SLOP_RAMUS_LOG=INFO` (or `DEBUG`) for diagnostics on stderr; the default is
`WARNING`.

## Layout

```text
slop_ramus/
├── core/         domain engine, no GUI: metamodel, Manhattan router, ICOM
│                 balance, decomposition, visual geometry, overlap detection,
│                 tunnel display rules, border pinning
├── persistence/  .idef0.json, legacy .rsf (merge-save), XML tables, ByteA
├── render.py     IDEF0 sheet renderer (title blocks, boxes, arrows, labels)
├── viewer.py     read-only viewer
├── editor.py     editor: tools, undo, dialogs, layout, diagnostics
├── model_tree.py model hierarchy dock (click a level to open it)
├── dialogs.py    property dialogs
├── app_settings.py  remembered settings (`editor.json`)
├── palette.py    theme-aware, contrast-checked colours
├── icons/        bundled Breeze icons (LGPL-3.0-or-later)
├── mcp/          live server, transport, settings, guide
└── logs.py       logging setup (`SLOP_RAMUS_LOG`)
```

Behaviour that other software still reads (`.rsf` files) is pinned to the
upstream spelling and layout; see the conventions table at the top of
`STATUS.md` before "fixing" any identifier a linter flags.
