"""Popup om ontbrekende of aangevulde informatie te corrigeren,
per regel (dubbelklik in een cel) of in bulk (selectie + kolom + waarde)."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Any, Callable, Optional

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QBrush, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QTableView,
                               QTabWidget, QVBoxLayout, QWidget)

from .. import values as V
from ..model import COMPUTED, DEFAULT, EDITED, MISSING, Document, Message, Signal
from ..normalize import (ACCEPTED, compute_message, compute_signal, is_open,
                         message_problems, signal_problems)
from .common import STATUS_COLORS, fmt_hex, fmt_num, legend_html


@dataclass
class Col:
    key: str
    title: str
    get: Callable[[Any], Any]
    set: Optional[Callable[[Any, str], None]] = None   # None = alleen lezen
    status_key: str = ""
    tooltip: str = ""


@dataclass
class Row:
    doc: Document
    msg: Message
    sig: Optional[Signal] = None

    @property
    def obj(self):
        return self.sig if self.sig is not None else self.msg


# ------------------------------------------------------------- setters


def _empty(text: str) -> bool:
    return text is None or str(text).strip() == ""


def _set_signal_field(row: Row, key: str, value) -> None:
    sig = row.sig
    if value is None:
        setattr(sig, key, None)
        sig.status.pop(key, None)
    else:
        setattr(sig, key, value)
        sig.status[key] = EDITED
    compute_signal(sig, row.doc.byte_base, row.doc.bit_base)


def _float_setter(key):
    def setter(row: Row, text: str):
        if _empty(text):
            _set_signal_field(row, key, None)
            return
        val = V.parse_float(text)
        if val is None:
            raise ValueError(f"'{text}' is geen getal")
        _set_signal_field(row, key, val)
    return setter


def _int_setter(key, lo=None, hi=None):
    def setter(row: Row, text: str):
        if _empty(text):
            _set_signal_field(row, key, None)
            return
        val = V.parse_int(text.strip())
        if val is None:
            raise ValueError(f"'{text}' is geen geheel getal")
        if (lo is not None and val < lo) or (hi is not None and val > hi):
            raise ValueError(f"{val} valt buiten {lo}..{hi}")
        _set_signal_field(row, key, val)
    return setter


def _set_name(row: Row, text: str):
    name = V.sanitize_name(text)
    row.sig.name = name
    row.sig.status["name"] = EDITED if name else MISSING
    compute_signal(row.sig, row.doc.byte_base, row.doc.bit_base)


def _set_unit(row: Row, text: str):
    row.sig.unit = (text or "").strip()
    row.sig.status["unit"] = EDITED


def _set_start_bit(row: Row, text: str):
    sig = row.sig
    if _empty(text):
        sig.status.pop("start_bit", None)
        compute_signal(sig, row.doc.byte_base, row.doc.bit_base)
        return
    val = V.parse_int(text.strip())
    if val is None or not 0 <= val <= 511:
        raise ValueError(f"Ongeldige startbit '{text}'")
    sig.start_bit = val
    sig.status["start_bit"] = EDITED
    compute_signal(sig, row.doc.byte_base, row.doc.bit_base)


def _set_byte_or_bit(which: str):
    def setter(row: Row, text: str):
        sig = row.sig
        val = V.parse_int((text or "").strip())
        if val is None or val < 0 or (which == "bit" and val > 7) or val > 63:
            raise ValueError(f"Ongeldige waarde '{text}' (0-telling)")
        byte = sig.start_byte if sig.start_byte is not None else 0
        bit = sig.start_bit_in_byte if sig.start_bit_in_byte is not None else 0
        if which == "byte":
            byte = val
        else:
            bit = val
        sig.start_bit = byte * 8 + bit
        sig.status["start_bit"] = EDITED
        compute_signal(sig, row.doc.byte_base, row.doc.bit_base)
    return setter


# ------------------------------------------------------- bericht-setters


def _msg_setter(key: str, parse: Callable[[str], Any], rebuild_id: bool = False):
    def setter(row: Row, text: str):
        msg = row.msg
        if _empty(text):
            setattr(msg, key, None if key not in ("name", "direction") else "")
            msg.status.pop(key, None)
        else:
            val = parse(text.strip())
            if val is None:
                raise ValueError(f"Ongeldige waarde '{text}'")
            setattr(msg, key, val)
            msg.status[key] = EDITED
        if key == "identifier":
            for k in ("priority", "source_address", "pgn"):
                if msg.status.get(k) in (COMPUTED, DEFAULT, MISSING, None):
                    msg.status[k] = COMPUTED
        elif rebuild_id and msg.pgn is not None:
            msg.status["identifier"] = COMPUTED
        compute_message(msg)
    return setter


def _parse_hex(text: str):
    t = text.lower().replace("0x", "").rstrip("h").strip()
    try:
        v = int(t, 16)
    except ValueError:
        return None
    return v if v <= 0x1FFFFFFF else None


def _parse_sa(text: str):
    v = V.parse_hex_or_int(text)
    return v if v is not None and 0 <= v <= 255 else None


def _parse_direction(text: str):
    t = text.strip().lower()
    if t.startswith("t"):
        return "Tx"
    if t.startswith("r"):
        return "Rx"
    return None


# ------------------------------------------------------------- kolommen


def _problems_text(row: Row) -> str:
    if row.sig is not None:
        probs = signal_problems(row.sig, row.msg)
    else:
        probs = message_problems(row.msg)
    return "; ".join(p.text for p in probs if is_open(p, row.obj))


SIGNAL_COLS = [
    Col("doc", "Document", lambda r: r.doc.name),
    Col("msg", "Bericht", lambda r: r.msg.name),
    Col("pgn", "PGN", lambda r: fmt_hex(r.msg.pgn)),
    Col("name", "Signaalnaam", lambda r: r.sig.name, _set_name, "name"),
    Col("spn", "SPN", lambda r: fmt_num(r.sig.spn), _int_setter("spn", 0, 524287), "spn"),
    Col("raw_position", "Positie in PDF", lambda r: r.sig.raw_position,
        tooltip="Zoals in de PDF vermeld"),
    Col("start_byte", "Byte (0-7)", lambda r: fmt_num(r.sig.start_byte),
        _set_byte_or_bit("byte"), "start_bit"),
    Col("start_bit_in_byte", "Bit (0-7)", lambda r: fmt_num(r.sig.start_bit_in_byte),
        _set_byte_or_bit("bit"), "start_bit"),
    Col("start_bit", "Startbit", lambda r: fmt_num(r.sig.start_bit), _set_start_bit, "start_bit"),
    Col("length", "Lengte", lambda r: fmt_num(r.sig.length), _int_setter("length", 1, 64),
        "length"),
    Col("resolution", "Resolutie", lambda r: fmt_num(r.sig.resolution),
        _float_setter("resolution"), "resolution"),
    Col("offset", "Offset", lambda r: fmt_num(r.sig.offset), _float_setter("offset"), "offset"),
    Col("minimum", "Min", lambda r: fmt_num(r.sig.minimum), _float_setter("minimum"), "minimum"),
    Col("maximum", "Max", lambda r: fmt_num(r.sig.maximum), _float_setter("maximum"), "maximum"),
    Col("unit", "Eenheid", lambda r: r.sig.unit, _set_unit, "unit"),
    Col("problems", "Meldingen", _problems_text),
]

MESSAGE_COLS = [
    Col("doc", "Document", lambda r: r.doc.name),
    Col("name", "Berichtnaam", lambda r: r.msg.name,
        _msg_setter("name", lambda t: V.sanitize_name(t) or None), "name"),
    Col("title", "Titel in PDF", lambda r: r.msg.title),
    Col("identifier", "Identifier", lambda r: fmt_hex(r.msg.identifier, 8),
        _msg_setter("identifier", _parse_hex), "identifier"),
    Col("pgn", "PGN", lambda r: fmt_hex(r.msg.pgn),
        _msg_setter("pgn", V.parse_hex_or_int, rebuild_id=True), "pgn"),
    Col("priority", "Prio", lambda r: fmt_num(r.msg.priority),
        _msg_setter("priority", lambda t: (lambda v: v if v is not None and 0 <= v <= 7 else None)(V.parse_int(t)), rebuild_id=True),
        "priority"),
    Col("source_address", "Bron-adres", lambda r: fmt_hex(r.msg.source_address, 2),
        _msg_setter("source_address", _parse_sa, rebuild_id=True), "source_address"),
    Col("dlc", "DLC", lambda r: fmt_num(r.msg.dlc),
        _msg_setter("dlc", lambda t: (lambda v: v if v is not None and 0 <= v <= 64 else None)(V.parse_int(t))),
        "dlc"),
    Col("cycle_time", "Cyclustijd (ms)", lambda r: fmt_num(r.msg.cycle_time),
        _msg_setter("cycle_time", V.parse_cycle_time), "cycle_time"),
    Col("direction", "Tx/Rx", lambda r: r.msg.direction,
        _msg_setter("direction", _parse_direction), "direction"),
    Col("transmitter", "Zender (PDF)", lambda r: r.msg.transmitter),
    Col("signals", "Signalen", lambda r: str(len(r.msg.signals))),
    Col("problems", "Meldingen", _problems_text),
]


class RowModel(QAbstractTableModel):
    def __init__(self, rows: list[Row], cols: list[Col], parent=None):
        super().__init__(parent)
        self.rows = rows
        self.cols = cols

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.cols)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal:
            if role == Qt.DisplayRole:
                return self.cols[section].title
            if role == Qt.ToolTipRole:
                c = self.cols[section]
                return c.tooltip or ("Bewerkbaar" if c.set else "Alleen lezen")
        elif role == Qt.DisplayRole:
            return section + 1
        return None

    def flags(self, index):
        f = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if self.cols[index.column()].set is not None:
            f |= Qt.ItemIsEditable
        return f

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        col = self.cols[index.column()]
        if role in (Qt.DisplayRole, Qt.EditRole):
            return col.get(row)
        if role == Qt.BackgroundRole and col.status_key:
            st = row.obj.status.get(col.status_key)
            if st in STATUS_COLORS:
                return QBrush(STATUS_COLORS[st])
        if role == Qt.ToolTipRole:
            if col.key == "problems":
                return col.get(row)
            if row.sig is not None and row.sig.description and col.key == "name":
                return row.sig.description
        return None

    def setData(self, index, value, role=Qt.EditRole):
        if role != Qt.EditRole or not index.isValid():
            return False
        col = self.cols[index.column()]
        if col.set is None:
            return False
        row = self.rows[index.row()]
        try:
            col.set(row, str(value))
        except ValueError as exc:
            QMessageBox.warning(None, "Ongeldige invoer", str(exc))
            return False
        self.row_changed(index.row())
        return True

    def row_changed(self, r: int):
        self.dataChanged.emit(self.index(r, 0), self.index(r, len(self.cols) - 1))

    def set_rows(self, rows: list[Row]):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()


class FilterProxy(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.only_open = True
        self.doc_name = ""
        self.text = ""

    def filterAcceptsRow(self, source_row, source_parent):
        model: RowModel = self.sourceModel()
        row = model.rows[source_row]
        if self.doc_name and row.doc.name != self.doc_name:
            return False
        if self.only_open and not _problems_text(row):
            return False
        if self.text:
            hay = " ".join(str(c.get(row)) for c in model.cols).lower()
            if self.text.lower() not in hay:
                return False
        return True

    def refresh(self):
        self.invalidate()


class EditTab(QWidget):
    """Eén tabblad (signalen of berichten) met filter en bulkbewerking."""

    def __init__(self, rows: list[Row], cols: list[Col], documents: list[Document],
                 on_delete: Optional[Callable[[list[Row]], None]] = None, parent=None):
        super().__init__(parent)
        self.model = RowModel(rows, cols, self)
        self.proxy = FilterProxy(self)
        self.proxy.setSourceModel(self.model)
        self.on_delete = on_delete

        layout = QVBoxLayout(self)

        # Filters
        flt = QHBoxLayout()
        self.only_open = QCheckBox("Alleen regels met meldingen")
        self.only_open.setChecked(True)
        self.only_open.toggled.connect(self._filters_changed)
        self.doc_combo = QComboBox()
        self.doc_combo.addItem("Alle documenten", "")
        for d in documents:
            self.doc_combo.addItem(d.name, d.name)
        self.doc_combo.currentIndexChanged.connect(self._filters_changed)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Zoeken...")
        self.search.textChanged.connect(self._filters_changed)
        self.count_label = QLabel()
        flt.addWidget(self.only_open)
        flt.addWidget(QLabel("Document:"))
        flt.addWidget(self.doc_combo)
        flt.addWidget(self.search, 1)
        flt.addWidget(self.count_label)
        layout.addLayout(flt)

        # Tabel
        self.view = QTableView()
        self.view.setModel(self.proxy)
        self.view.setSortingEnabled(True)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.view.setEditTriggers(QAbstractItemView.DoubleClicked
                                  | QAbstractItemView.EditKeyPressed
                                  | QAbstractItemView.AnyKeyPressed)
        self.view.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        self.view.horizontalHeader().setStretchLastSection(True)
        self.view.setAlternatingRowColors(False)
        layout.addWidget(self.view, 1)

        # Bulkbewerking
        bulk = QHBoxLayout()
        bulk.addWidget(QLabel("Bulk – kolom:"))
        self.bulk_col = QComboBox()
        for i, c in enumerate(cols):
            if c.set is not None:
                self.bulk_col.addItem(c.title, i)
        self.bulk_value = QLineEdit()
        self.bulk_value.setPlaceholderText("Nieuwe waarde (leeg = opnieuw bepalen)")
        apply_btn = QPushButton("Toepassen op selectie")
        apply_btn.clicked.connect(self.apply_bulk)
        self.bulk_value.returnPressed.connect(self.apply_bulk)
        accept_btn = QPushButton("Markeer selectie als gecontroleerd")
        accept_btn.setToolTip("Standaard- en berekende waarden goedkeuren; de regel "
                              "verdwijnt dan uit 'Alleen regels met meldingen'")
        accept_btn.clicked.connect(self.accept_selection)
        bulk.addWidget(self.bulk_col)
        bulk.addWidget(self.bulk_value, 1)
        bulk.addWidget(apply_btn)
        bulk.addWidget(accept_btn)
        if on_delete is not None:
            del_btn = QPushButton("Verwijder selectie")
            del_btn.clicked.connect(self.delete_selection)
            bulk.addWidget(del_btn)
        layout.addLayout(bulk)

        QShortcut(QKeySequence.SelectAll, self.view, activated=self.view.selectAll)
        self._filters_changed()
        self.view.resizeColumnsToContents()
        for i, c in enumerate(cols):
            if self.view.columnWidth(i) > 280:
                self.view.setColumnWidth(i, 280)

    def _filters_changed(self, *args):
        self.proxy.only_open = self.only_open.isChecked()
        self.proxy.doc_name = self.doc_combo.currentData() or ""
        self.proxy.text = self.search.text()
        self.proxy.refresh()
        self.count_label.setText(f"{self.proxy.rowCount()} van {self.model.rowCount()} regels")

    def selected_source_rows(self) -> list[int]:
        rows = {self.proxy.mapToSource(i).row() for i in self.view.selectionModel().selectedRows()}
        return sorted(rows)

    def apply_bulk(self):
        rows = self.selected_source_rows()
        if not rows:
            QMessageBox.information(self, "Bulk", "Selecteer eerst één of meer regels.")
            return
        col = self.model.cols[self.bulk_col.currentData()]
        errors = []
        for r in rows:
            try:
                col.set(self.model.rows[r], self.bulk_value.text())
            except ValueError as exc:
                errors.append(str(exc))
                break
            self.model.row_changed(r)
        if errors:
            QMessageBox.warning(self, "Ongeldige invoer", errors[0])
        self._after_change()

    def accept_selection(self):
        rows = self.selected_source_rows()
        for r in rows:
            obj = self.model.rows[r].obj
            for k, v in list(obj.status.items()):
                if v in (DEFAULT, COMPUTED):
                    obj.status[k] = ACCEPTED
            if self.model.rows[r].sig is not None and obj.spn is None:
                obj.status["spn"] = ACCEPTED
            if self.model.rows[r].sig is None and obj.cycle_time is None:
                obj.status["cycle_time"] = ACCEPTED
            self.model.row_changed(r)
        self._after_change()

    def delete_selection(self):
        rows = self.selected_source_rows()
        if not rows:
            return
        if QMessageBox.question(self, "Verwijderen",
                                f"{len(rows)} regel(s) verwijderen?") != QMessageBox.Yes:
            return
        victims = [self.model.rows[r] for r in rows]
        self.on_delete(victims)
        self.model.set_rows([r for r in self.model.rows if r not in victims])
        self._after_change()

    def _after_change(self):
        # Filter niet direct opnieuw toepassen bij handmatige bewerking zou
        # regels laten "verspringen"; bij bulkacties wel.
        self._filters_changed()


class CorrectionDialog(QDialog):
    def __init__(self, documents: list[Document], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ontbrekende informatie corrigeren")
        self.resize(1400, 750)
        self.documents = documents
        self._backup = copy.deepcopy(documents)

        sig_rows = [Row(d, m, s) for d in documents for m in d.messages for s in m.signals]
        msg_rows = [Row(d, m) for d in documents for m in d.messages]

        layout = QVBoxLayout(self)
        info = QLabel("Dubbelklik op een cel om één regel aan te passen, of selecteer meerdere "
                      "regels (Shift/Ctrl) en gebruik de bulkregel onderaan. Een lege waarde "
                      "laat het programma de waarde opnieuw bepalen. Byte en bit zijn hier "
                      "altijd 0-7.<br>" + legend_html())
        info.setWordWrap(True)
        layout.addWidget(info)

        self.tabs = QTabWidget()
        self.sig_tab = EditTab(sig_rows, SIGNAL_COLS, documents, self._delete_signals)
        self.msg_tab = EditTab(msg_rows, MESSAGE_COLS, documents, self._delete_messages)
        self.tabs.addTab(self.sig_tab, f"Signalen (SPN's) – {len(sig_rows)}")
        self.tabs.addTab(self.msg_tab, f"Berichten (PGN's) – {len(msg_rows)}")
        self.msg_tab.model.dataChanged.connect(lambda *a: self.sig_tab.model.layoutChanged.emit())
        layout.addWidget(self.tabs, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Opslaan")
        buttons.button(QDialogButtonBox.Cancel).setText("Annuleren")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _delete_signals(self, rows: list[Row]):
        for r in rows:
            if r.sig in r.msg.signals:
                r.msg.signals.remove(r.sig)

    def _delete_messages(self, rows: list[Row]):
        for r in rows:
            if r.msg in r.doc.messages:
                r.doc.messages.remove(r.msg)
        gone = {id(r.msg) for r in rows}
        self.sig_tab.model.set_rows([r for r in self.sig_tab.model.rows if id(r.msg) not in gone])
        self.sig_tab._filters_changed()

    def restore_backup(self) -> list[Document]:
        return self._backup
