"""Popup om dubbele SPN's uit verschillende documenten samen te voegen.

Per groep geef je per regel aan:
  Leidend        - deze regel blijft en ontvangt de samenvoeging
  Samenvoegen    - wordt opgenomen in de leidende regel en verdwijnt zelf
  Niet wijzigen  - blijft ongewijzigd en apart staan
Dubbelklik op een waarde in een regel om juist die waarde in het resultaat
te gebruiken (per veld).
"""

from __future__ import annotations

import copy

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
                               QMenu, QPushButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout)

from ..merge import (ACTION_LABELS, COMPARE_FIELDS, KEEP, LEAD, MERGE, DuplicateGroup,
                     _fix_single_lead, decision_for, default_decision, merged_signal)
from .common import fmt_hex, fmt_num

FIELD_TITLES = {"name": "Naam", "spn": "SPN", "start_bit": "Startbit", "length": "Lengte",
                "resolution": "Resolutie", "offset": "Offset", "minimum": "Min",
                "maximum": "Max", "unit": "Eenheid"}
HEADERS = ["Groep / Document", "Actie", "Bericht", "PGN", "Bron"] + \
    [FIELD_TITLES[f] for f in COMPARE_FIELDS]
FIRST_FIELD_COL = 5

CONFLICT = QColor("#fff2a8")
CHOSEN = QColor("#b9e3b9")
RESULT = QColor("#eef3fb")
ACTIONS = [LEAD, MERGE, KEEP]


class MergeDialog(QDialog):
    def __init__(self, groups: list[DuplicateGroup], decisions: dict, field_choices: dict,
                 reviewed: set, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Dubbele SPN's samenvoegen")
        self.resize(1400, 750)
        self.groups = groups
        self.decisions = {g.key: dict(decision_for(g, decisions)) for g in groups}
        self.field_choices = copy.deepcopy(field_choices)
        self.reviewed = set(reviewed)
        self._building = False

        layout = QVBoxLayout(self)
        info = QLabel(
            "Per groep dubbele signalen (zelfde SPN, of zonder SPN: zelfde PGN + startbit + "
            "lengte) kies je per regel: <b>Leidend</b> (blijft staan en ontvangt de "
            "samenvoeging), <b>Samenvoegen</b> (gaat op in de leidende regel) of <b>Niet "
            "wijzigen</b> (blijft apart en ongewijzigd). Geel = waarden verschillen. "
            "Dubbelklik op een waarde om die in het resultaat te gebruiken (groen). De "
            "groepsregel toont het resultaat. Ontbrekende of standaardwaarden in de "
            "leidende regel worden automatisch aangevuld uit de samengevoegde regels.")
        info.setWordWrap(True)
        layout.addWidget(info)

        top = QHBoxLayout()
        self.only_conflicts = QCheckBox("Alleen groepen met verschillen")
        self.only_conflicts.toggled.connect(self._apply_filter)
        top.addWidget(self.only_conflicts)
        top.addStretch(1)
        for text, fn in (("Alle: eerste leidend, rest samenvoegen", self._all_merge),
                         ("Alle: niet wijzigen", self._all_keep),
                         ("Alle: standaard herstellen", self._all_default),
                         ("Selectie: eerste leidend, rest samenvoegen", self._sel_merge),
                         ("Selectie: niet wijzigen", self._sel_keep)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            top.addWidget(b)
        layout.addLayout(top)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(HEADERS)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setAlternatingRowColors(False)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.header().setSectionResizeMode(QHeaderView.Interactive)
        layout.addWidget(self.tree, 1)

        self.summary = QLabel()
        layout.addWidget(self.summary)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Opslaan")
        buttons.button(QDialogButtonBox.Cancel).setText("Annuleren")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._build()
        self.tree.expandAll()
        for i in range(len(HEADERS)):
            self.tree.resizeColumnToContents(i)
        self.tree.setColumnWidth(0, min(self.tree.columnWidth(0), 320))

    # -- opbouw -------------------------------------------------------------

    def _build(self):
        self._building = True
        self.tree.clear()
        self.items: dict[str, QTreeWidgetItem] = {}
        for g in self.groups:
            gi = QTreeWidgetItem(self.tree)
            gi.setData(0, Qt.UserRole, g.key)
            f = gi.font(0)
            f.setBold(True)
            gi.setFont(0, f)
            self.items[g.key] = gi
            for m in g.members:
                ci = QTreeWidgetItem(gi)
                ci.setData(0, Qt.UserRole, (g.key, m.sig.id))
                ci.setText(0, f"{m.doc.name}  (p. {m.sig.source_page or '?'})")
                ci.setText(2, m.msg.name)
                ci.setText(3, fmt_hex(m.msg.pgn))
                ci.setText(4, fmt_hex(m.msg.source_address, 2))
                ci.setToolTip(0, m.sig.description or "")
                for j, fld in enumerate(COMPARE_FIELDS):
                    ci.setText(FIRST_FIELD_COL + j, fmt_num(getattr(m.sig, fld)))
                combo = QComboBox()
                for a in ACTIONS:
                    combo.addItem(ACTION_LABELS[a], a)
                combo.currentIndexChanged.connect(
                    lambda _i, key=g.key, sid=m.sig.id, c=combo: self._action_changed(key, sid, c))
                self.tree.setItemWidget(ci, 1, combo)
            self._refresh_group(g)
        self._building = False
        self._apply_filter()

    def _group(self, key: str) -> DuplicateGroup:
        return next(g for g in self.groups if g.key == key)

    def _refresh_group(self, g: DuplicateGroup):
        building = self._building
        self._building = True
        gi = self.items[g.key]
        dec = self.decisions[g.key]
        choices = self.field_choices.get(g.key, {})
        conflicts = g.conflicts()
        label = g.key.replace("SPN:", "SPN ").replace("POS:", "Positie ")
        n_merge = sum(1 for a in dec.values() if a == MERGE)
        n_keep = sum(1 for a in dec.values() if a == KEEP)
        state = "✔ " if g.key in self.reviewed else ""
        gi.setText(0, f"{state}{label} – {len(g.members)}x")
        gi.setToolTip(0, "Verschillen in: " + (", ".join(conflicts) or "geen"))
        gi.setText(1, f"{n_merge} samenvoegen, {n_keep} apart")
        res = merged_signal(g, dec, choices)
        for j, fld in enumerate(COMPARE_FIELDS):
            col = FIRST_FIELD_COL + j
            gi.setText(col, fmt_num(getattr(res, fld)) if res is not None else "")
            gi.setBackground(col, QBrush(RESULT))
        if res is not None:
            gi.setText(2, next(m.msg.name for m in g.members if dec[m.sig.id] == LEAD))
        else:
            gi.setText(2, "(geen samenvoeging)")
        for i in range(gi.childCount()):
            ci = gi.child(i)
            _, sid = ci.data(0, Qt.UserRole)
            combo = self.tree.itemWidget(ci, 1)
            if combo is not None:
                combo.blockSignals(True)
                combo.setCurrentIndex(ACTIONS.index(dec[sid]))
                combo.blockSignals(False)
            for j, fld in enumerate(COMPARE_FIELDS):
                col = FIRST_FIELD_COL + j
                font = ci.font(col)
                if choices.get(fld) == sid:
                    ci.setBackground(col, QBrush(CHOSEN))
                    font.setBold(True)
                elif fld in conflicts:
                    ci.setBackground(col, QBrush(CONFLICT))
                    font.setBold(False)
                else:
                    ci.setBackground(col, QBrush())
                    font.setBold(False)
                ci.setFont(col, font)
            ci.setBackground(3, QBrush(CONFLICT) if "pgn" in conflicts else QBrush())
            ci.setBackground(4, QBrush(CONFLICT) if "source_address" in conflicts else QBrush())
        self._building = building
        self._update_summary()

    def _update_summary(self):
        total = len(self.groups)
        conflicts = sum(1 for g in self.groups if g.conflicts())
        merges = sum(1 for d in self.decisions.values() if any(a == MERGE for a in d.values()))
        self.summary.setText(f"{total} groepen, waarvan {conflicts} met verschillen; "
                             f"{merges} groepen worden samengevoegd.")

    def _apply_filter(self):
        only = self.only_conflicts.isChecked()
        for g in self.groups:
            self.items[g.key].setHidden(only and not g.conflicts())

    # -- acties -------------------------------------------------------------

    def _action_changed(self, key: str, sid: int, combo: QComboBox):
        if self._building:
            return
        g = self._group(key)
        dec = self.decisions[key]
        new = combo.currentData()
        if new == LEAD:
            for k, a in dec.items():
                if a == LEAD and k != sid:
                    dec[k] = MERGE
        dec[sid] = new
        _fix_single_lead(g, dec)
        self.reviewed.add(key)
        self._refresh_group(g)

    def _double_clicked(self, item: QTreeWidgetItem, column: int):
        data = item.data(0, Qt.UserRole)
        if not isinstance(data, tuple) or column < FIRST_FIELD_COL:
            return
        key, sid = data
        fld = COMPARE_FIELDS[column - FIRST_FIELD_COL]
        self._choose_field(key, sid, fld)

    def _choose_field(self, key: str, sid: int, fld: str):
        dec = self.decisions[key]
        if dec.get(sid) == KEEP:
            dec[sid] = MERGE
            _fix_single_lead(self._group(key), dec)
        choices = self.field_choices.setdefault(key, {})
        if choices.get(fld) == sid:
            del choices[fld]
        else:
            choices[fld] = sid
        self.reviewed.add(key)
        self._refresh_group(self._group(key))

    def _context_menu(self, pos):
        item = self.tree.itemAt(pos)
        if item is None:
            return
        col = self.tree.columnAt(pos.x())
        data = item.data(0, Qt.UserRole)
        menu = QMenu(self)
        if isinstance(data, tuple):
            key, sid = data
            for a in ACTIONS:
                act = menu.addAction(f"Maak '{ACTION_LABELS[a]}'")
                act.triggered.connect(lambda _c=False, a=a, key=key, sid=sid: self._set_action(key, sid, a))
            if col >= FIRST_FIELD_COL:
                fld = COMPARE_FIELDS[col - FIRST_FIELD_COL]
                menu.addSeparator()
                act = menu.addAction(f"Gebruik deze waarde voor '{FIELD_TITLES[fld]}'")
                act.triggered.connect(lambda _c=False: self._choose_field(key, sid, fld))
        else:
            key = data
            menu.addAction("Eerste leidend, rest samenvoegen").triggered.connect(
                lambda: self._set_group(key, "merge"))
            menu.addAction("Niet wijzigen").triggered.connect(lambda: self._set_group(key, "keep"))
            menu.addAction("Standaard herstellen").triggered.connect(
                lambda: self._set_group(key, "default"))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _set_action(self, key, sid, action):
        dec = self.decisions[key]
        if action == LEAD:
            for k, a in dec.items():
                if a == LEAD:
                    dec[k] = MERGE
        dec[sid] = action
        _fix_single_lead(self._group(key), dec)
        self.reviewed.add(key)
        self._refresh_group(self._group(key))

    def _set_group(self, key: str, mode: str):
        g = self._group(key)
        if mode == "merge":
            dec = {m.sig.id: MERGE for m in g.members}
            dec[g.members[0].sig.id] = LEAD
        elif mode == "keep":
            dec = {m.sig.id: KEEP for m in g.members}
            self.field_choices.pop(key, None)
        else:
            dec = default_decision(g)
            self.field_choices.pop(key, None)
        self.decisions[key] = dec
        self.reviewed.add(key)
        self._refresh_group(g)

    def _selected_keys(self) -> list[str]:
        keys = []
        for item in self.tree.selectedItems():
            d = item.data(0, Qt.UserRole)
            k = d[0] if isinstance(d, tuple) else d
            if k not in keys:
                keys.append(k)
        return keys

    def _all_merge(self):
        for g in self.groups:
            self._set_group(g.key, "merge")

    def _all_keep(self):
        for g in self.groups:
            self._set_group(g.key, "keep")

    def _all_default(self):
        for g in self.groups:
            self._set_group(g.key, "default")

    def _sel_merge(self):
        for k in self._selected_keys():
            self._set_group(k, "merge")

    def _sel_keep(self):
        for k in self._selected_keys():
            self._set_group(k, "keep")

    def _accept(self):
        # Alle getoonde groepen gelden als bekeken
        self.reviewed.update(g.key for g in self.groups)
        self.accept()
