"""Gedeelde GUI-hulpmiddelen: kleuren en opmaak."""

from __future__ import annotations

from typing import Optional

from PySide6.QtGui import QColor

from ..model import COMPUTED, DEFAULT, EDITED, MISSING
from ..normalize import ACCEPTED

STATUS_COLORS = {
    MISSING: QColor("#f6b8b8"),
    DEFAULT: QColor("#fcd9a6"),
    COMPUTED: QColor("#d4e4fa"),
    EDITED: QColor("#c9ebc9"),
    ACCEPTED: QColor("#e8f3e8"),
}

STATUS_LEGEND = [
    (MISSING, "Ontbreekt"),
    (DEFAULT, "Standaardwaarde ingevuld"),
    (COMPUTED, "Berekend"),
    (EDITED, "Handmatig aangepast"),
    (ACCEPTED, "Gecontroleerd"),
]


def fmt_num(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.10g}"
    return str(value)


def fmt_hex(value: Optional[int], width: int = 0) -> str:
    if value is None:
        return ""
    return f"0x{value:0{width}X}"


def legend_html() -> str:
    parts = []
    for status, label in STATUS_LEGEND:
        color = STATUS_COLORS[status].name()
        parts.append(f'<span style="background:{color}">&nbsp;&nbsp;&nbsp;&nbsp;</span> {label}')
    return " &nbsp; ".join(parts)
