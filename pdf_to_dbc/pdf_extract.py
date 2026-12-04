"""Haalt tabellen en losse tekstregels uit een PDF, in leesvolgorde.

Alles gebeurt lokaal met pdfplumber. Het resultaat is een lijst blokken
("text" of "table") per pagina, gesorteerd van boven naar beneden, zodat
de parser informatie buiten de tabellen (koppen, identifiers, notities
over byte-telling) aan de juiste tabel kan koppelen.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

import pdfplumber


@dataclass
class Block:
    kind: str            # "text" of "table"
    page: int            # 1-gebaseerd paginanummer
    top: float
    text: str = ""
    rows: list[list[str]] = field(default_factory=list)
    size: float = 0.0     # lettergrootte (tekstregels)
    bold: bool = False
    cols: list = field(default_factory=list)   # (x0, x1) per kolom (tabellen)


def _clean_cell(cell) -> str:
    if cell is None:
        return ""
    return " ".join(str(cell).replace(" ", " ").split())


def _vertical_header_text(cell) -> str:
    """Kolomkoppen die letter-voor-letter onder elkaar staan ("S\\ne\\nn...")."""
    if cell is None:
        return ""
    parts = str(cell).split("\n")
    if len(parts) > 2 and all(len(p.strip()) <= 1 for p in parts):
        return "".join(p.strip() for p in parts)
    return _clean_cell(cell)


def _inside(obj, bbox, margin: float = 1.0) -> bool:
    x0, top, x1, bottom = bbox
    ox = (obj["x0"] + obj["x1"]) / 2
    oy = (obj["top"] + obj["bottom"]) / 2
    return (x0 - margin) <= ox <= (x1 + margin) and (top - margin) <= oy <= (bottom + margin)


TABLE_SETTINGS = {
    "vertical_strategy": "lines",
    "horizontal_strategy": "lines",
    # Strakke toleranties: veel PDF's tekenen celranden als gevulde
    # rechthoeken; ruime toleranties schuiven randen dan door tekst heen.
    "snap_tolerance": 1,
    "join_tolerance": 1,
    "intersection_tolerance": 1,
}

ANCHOR_TOLERANCE = 4.0   # pt: celranden dichter bij elkaar = zelfde kolom
TABLE_GAP = 3.0          # pt: verticale ruimte tussen rijen = nieuwe tabel


def _cluster(values: list[float], tol: float) -> list[float]:
    """Waarden die dichter dan `tol` bij elkaar liggen samennemen (gemiddelde)."""
    groups: list[list[float]] = []
    for v in sorted(values):
        if groups and v - groups[-1][-1] <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) / len(g) for g in groups]


def _table_to_grids(table) -> list[tuple[float, list[list[str]], list]]:
    """Zet een pdfplumber-tabel om in één of meer nette grids.

    Kolomgrenzen = geclusterde celranden van alle rijen. Elke cel met tekst
    gaat naar de kolom waarmee hij het meest overlapt; zo komen samengevoegde
    cellen, dubbele randlijnen en achtergrondvlakken toch in de juiste kolom.
    Lege kolommen worden verwijderd. Rijen met verticale ruimte ertussen
    worden als aparte tabellen behandeld.
    """
    texts = table.extract()
    all_cells = [bbox for row_obj in table.rows for bbox in row_obj.cells if bbox is not None]

    def nested(c) -> bool:
        """Cel ligt volledig in een grotere cel (bv. tekstvak binnen celrand)."""
        for d in all_cells:
            if d is c or d == c:
                continue
            if (d[0] <= c[0] + 0.5 and d[2] >= c[2] - 0.5 and d[1] <= c[1] + 0.5
                    and d[3] >= c[3] - 0.5
                    and (d[2] - d[0]) * (d[3] - d[1]) > (c[2] - c[0]) * (c[3] - c[1])):
                return True
        return False

    rows = []
    for row_obj, row_texts in zip(table.rows, texts):
        cells = []
        for bbox, text in zip(row_obj.cells, row_texts):
            if bbox is None or bbox[2] - bbox[0] < 3 or nested(bbox):
                continue
            cells.append((bbox[0], bbox[2], "" if text is None else str(text)))
        if any(t.strip() for _, _, t in cells):
            rows.append((row_obj.bbox[1], row_obj.bbox[3], cells))
    groups: list[list] = []
    prev_bottom = None
    for top, bottom, cells in rows:
        if prev_bottom is None or top - prev_bottom > TABLE_GAP:
            groups.append([])
        groups[-1].append((top, bottom, cells))
        prev_bottom = bottom
    result = []
    for group in groups:
        edges = _cluster([x for _, _, cells in group for c in cells for x in c[:2]],
                         ANCHOR_TOLERANCE)
        cols = list(zip(edges, edges[1:]))
        if not cols:
            continue
        grid = []
        for r_index, (_, _, cells) in enumerate(group):
            row = [""] * len(cols)
            for x0, x1, text in cells:
                if not text.strip():
                    continue
                overlaps = [min(x1, b) - max(x0, a) for a, b in cols]
                i = max(range(len(cols)), key=lambda k: (overlaps[k], -k))
                cell = _vertical_header_text(text) if r_index < 3 else _clean_cell(text)
                row[i] = (row[i] + " " + cell).strip() if row[i] else cell
            grid.append(row)
        keep = [i for i in range(len(cols)) if any(r[i] for r in grid)]
        grid = [[r[i] for i in keep] for r in grid]
        result.append((group[0][0], grid, [cols[i] for i in keep]))
    return result


def extract_blocks(path: str,
                   progress: Optional[Callable[[int, int], None]] = None) -> list[Block]:
    blocks: list[Block] = []
    with pdfplumber.open(path) as pdf:
        total = len(pdf.pages)
        for index, page in enumerate(pdf.pages, start=1):
            if progress:
                progress(index, total)
            try:
                page = page.dedupe_chars(tolerance=1)
            except Exception:  # pragma: no cover
                pass
            try:
                tables = page.find_tables(TABLE_SETTINGS)
            except Exception:  # pragma: no cover - kapotte pagina
                tables = []
            bboxes = []
            for table in tables:
                grids = _table_to_grids(table)
                if not grids:
                    continue
                bboxes.append(table.bbox)
                for top, grid, cols in grids:
                    blocks.append(Block("table", index, top, rows=grid, cols=cols))

            if bboxes:
                outside = page.filter(
                    lambda obj: obj.get("object_type") != "char"
                    or not any(_inside(obj, bb) for bb in bboxes))
            else:
                outside = page
            try:
                lines = outside.extract_text_lines(layout=False, strip=True)
            except Exception:  # pragma: no cover
                lines = []
            for line in lines:
                text = _clean_cell(line.get("text", ""))
                if text:
                    chars = line.get("chars") or []
                    size = max((c.get("size", 0) for c in chars), default=0.0)
                    bold = any("bold" in str(c.get("fontname", "")).lower() for c in chars)
                    blocks.append(Block("text", index, line["top"], text=text,
                                        size=round(size, 1), bold=bold))
    blocks.sort(key=lambda b: (b.page, b.top, 0 if b.kind == "text" else 1))
    return blocks
