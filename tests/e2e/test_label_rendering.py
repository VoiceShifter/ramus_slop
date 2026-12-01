"""Label fields decide what is drawn: override text, alignment, background."""

from __future__ import annotations

import pytest
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from slop_ramus.render import _paint_arrow

LABEL = {"text_x": 50.0, "text_y": 40.0, "text_width": 160.0, "text_height": 18.0}


@pytest.fixture
def qapp(headless_env: str):
    inst = QApplication.instance()
    if inst is not None and not isinstance(inst, QApplication):
        pytest.skip("a plain QGuiApplication blocks widget creation")
    yield inst if inst is not None else QApplication([])


def _arrow(**overrides) -> dict:
    arrow = {
        "name": "Flow",
        "color": "#000000",
        "points": [[40.0, 60.0], [400.0, 60.0]],
        **LABEL,
    }
    arrow.update(overrides)
    return arrow


def _render(arrow: dict, *, backdrop: bool = False) -> QImage:
    image = QImage(450, 120, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0xFFFFFFFF)
    painter = QPainter(image)
    if backdrop:
        # Something behind the label: a transparent label must not hide it.
        painter.fillRect(50, 40, 160, 18, QColor("#000000"))
    _paint_arrow(painter, arrow, 0.0, 1.0)
    painter.end()
    return image


def _is_ink(image: QImage, x: int, y: int) -> bool:
    return image.pixelColor(x, y).red() < 128


def _ink_centroid(image: QImage) -> float:
    xs = [
        x
        for x in range(image.width())
        for y in range(35, 62)
        if _is_ink(image, x, y)
    ]
    assert xs, "expected label ink"
    return sum(xs) / len(xs)


def test_alternative_text_replaces_the_name(qapp) -> None:
    with_alt = _render(_arrow(name="Flow", alternative_text="Alternative"))
    renamed = _render(_arrow(name="Alternative"))

    assert with_alt == renamed


def test_empty_alternative_text_keeps_the_name(qapp) -> None:
    assert _render(_arrow(alternative_text="")) == _render(_arrow())


def test_alignment_moves_the_text_left_to_right(qapp) -> None:
    left = _ink_centroid(_render(_arrow(text_alignment="left")))
    center = _ink_centroid(_render(_arrow(text_alignment="center")))
    right = _ink_centroid(_render(_arrow(text_alignment="right")))

    assert left < center < right, (left, center, right)


def _label_box() -> tuple[int, int, int, int]:
    """The rect the renderer actually fills for this label."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFontMetrics

    from slop_ramus.render import ARROW_FONT_SIZE, effective_label_bounds, qfont

    flags = int(
        Qt.AlignmentFlag.AlignLeft
        | Qt.AlignmentFlag.AlignTop
        | Qt.TextFlag.TextWordWrap
    )
    ex, ey, ew, eh = effective_label_bounds(
        QFontMetrics(qfont("Arial", ARROW_FONT_SIZE)),
        "Flow",
        LABEL["text_x"],
        LABEL["text_y"],
        LABEL["text_width"],
        LABEL["text_height"],
        flags,
    )
    return int(ex) + 1, int(ey) + 1, int(ew) - 2, int(eh) - 2


def _dark_in_box(image: QImage) -> int:
    x0, y0, w, h = _label_box()
    return sum(
        1
        for x in range(x0, x0 + w)
        for y in range(y0, y0 + h)
        if _is_ink(image, x, y)
    )


def test_opaque_label_hides_what_it_covers(qapp) -> None:
    """A non-transparent label paints the sheet background behind its text."""
    x0, y0, w, h = _label_box()
    area = w * h
    dark = _dark_in_box(_render(_arrow(transparent_label=False), backdrop=True))

    assert dark < area * 0.25, f"label did not cover its background ({dark}/{area})"


def test_transparent_label_shows_what_is_behind(qapp) -> None:
    x0, y0, w, h = _label_box()
    area = w * h
    dark = _dark_in_box(_render(_arrow(transparent_label=True), backdrop=True))

    assert dark > area * 0.75, f"transparent label hid its background ({dark}/{area})"
