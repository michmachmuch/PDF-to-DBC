"""Hoofdvenster van de PDF -> J1939 DBC converter."""

from __future__ import annotations

import os
import sys
import traceback

import time

from PySide6.QtCore import QObject, QThread, Qt, Signal, Slot
from PySide6.QtGui import QAction, QBrush
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QFileDialog,
                               QHeaderView, QInputDialog, QLabel, QMainWindow,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QSplitter,
                               QTableWidget, QTableWidgetItem, QToolBar, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from ..model import Document
from ..normalize import is_open, message_problems, signal_problems
from ..project import Project, load_pdf
from .common import STATUS_COLORS, fmt_hex, fmt_num, legend_html
from .correction_dialog import CorrectionDialog
from .merge_dialog import MergeDialog

DOC_HEADERS = ["Document", "Byte-telling", "Bit-telling", "Bepaald via", "Berichten",
               "Signalen", "Meldingen"]
TREE_HEADERS = ["Bericht / Signaal", "Identifier / SPN", "PGN", "Startbit", "Lengte",
                "Resolutie", "Offset", "Min", "Max", "Eenheid", "Cyclus (ms)", "Meldingen"]
SIG_STATUS_COL = {3: "start_bit", 4: "length", 5: "resolution", 6: "offset", 7: "minimum",
                  8: "maximum"}


class LoadCancelled(Exception):
    pass


class LoadWorker(QObject):
    # bestandsindex, aantal bestanden, naam, fractie van dit bestand (0..1), fase
    progress = Signal(int, int, str, float, str)
    loaded = Signal(object)
    failed = Signal(str, str)
    finished = Signal(bool)     # True = gestopt door gebruiker

    def __init__(self, paths: list[str]):
        super().__init__()
        self.paths = paths
        self.cancel = False

    def run(self):
        n = len(self.paths)
        for index, path in enumerate(self.paths):
            if self.cancel:
                break
            name = os.path.basename(path)

            def report(frac: float, text: str, index=index, name=name):
                if self.cancel:
                    raise LoadCancelled()
                self.progress.emit(index, n, name, frac, text)

            try:
                doc = load_pdf(path, report)
                self.loaded.emit(doc)
            except LoadCancelled:
                break
            except Exception as exc:  # pragma: no cover - afhankelijk van PDF
                self.failed.emit(name, f"{exc}\n{traceback.format_exc(limit=3)}")
        self.finished.emit(self.cancel)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("PDF → J1939 DBC")
        self.resize(1400, 850)
        self.project = Project()
        self._thread = None

        tb = QToolBar("Acties")
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.addToolBar(tb)

        self._edit_actions: list[QAction] = []

        def act(text, slot, tip=""):
            a = QAction(text, self)
            a.triggered.connect(slot)
            if tip:
                a.setToolTip(tip)
            tb.addAction(a)
            self._edit_actions.append(a)
            return a

        act("PDF's toevoegen", self.add_pdfs, "Eén of meer PDF's inlezen")
        act("Document verwijderen", self.remove_doc)
        tb.addSeparator()
        act("Ontbrekende info corrigeren", self.open_corrections,
            "Tabel met ontbrekende/aangevulde waarden – per regel en in bulk aanpassen")
        act("Dubbele SPN's samenvoegen", self.open_merge,
            "Dubbele SPN's uit verschillende documenten samenvoegen")
        tb.addSeparator()
        act("Exporteer DBC", self.export_dbc)
        act("Meldingen exporteren (CSV)", self.export_csv)
        tb.addSeparator()
        act("Project openen", self.open_project)
        act("Project opslaan", self.save_project)
        act("Instellingen", self.settings)

        central = QWidget()
        layout = QVBoxLayout(central)
        vsplit = QSplitter(Qt.Vertical)
        hsplit = QSplitter(Qt.Horizontal)

        self.doc_table = QTableWidget(0, len(DOC_HEADERS))
        self.doc_table.setHorizontalHeaderLabels(DOC_HEADERS)
        self.doc_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.doc_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.doc_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.doc_table.itemSelectionChanged.connect(self.refresh_tree)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(TREE_HEADERS)
        self.tree.setAlternatingRowColors(False)

        hsplit.addWidget(self.doc_table)
        hsplit.addWidget(self.tree)
        hsplit.setSizes([450, 950])

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)

        vsplit.addWidget(hsplit)
        vsplit.addWidget(self.log)
        vsplit.setSizes([650, 180])
        layout.addWidget(vsplit)
        legend = QLabel(legend_html())
        layout.addWidget(legend)
        self.setCentralWidget(central)

        # Voortgangsbalk onderin (alleen zichtbaar tijdens het inlezen)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1000)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setMinimumWidth(520)
        self.progress_bar.hide()
        self.stop_button = QPushButton("Stoppen")
        self.stop_button.setToolTip("Inlezen stoppen; al ingelezen PDF's blijven staan")
        self.stop_button.clicked.connect(self.cancel_load)
        self.stop_button.hide()
        self.statusBar().addPermanentWidget(self.progress_bar, 1)
        self.statusBar().addPermanentWidget(self.stop_button)
        self._worker = None
        self._thread = None
        self.statusBar().showMessage("Voeg PDF's toe om te beginnen.")

    # ------------------------------------------------------------ helpers

    def info(self, text: str):
        self.log.appendPlainText(text)

    def selected_doc(self) -> Document | None:
        rows = self.doc_table.selectionModel().selectedRows()
        if not rows:
            return None
        r = rows[0].row()
        return self.project.documents[r] if r < len(self.project.documents) else None

    # ------------------------------------------------------------ verversen

    def refresh(self):
        self.refresh_docs()
        self.refresh_tree()
        p = self.project
        n_sig = sum(len(m.signals) for d in p.documents for m in d.messages)
        self.statusBar().showMessage(
            f"{len(p.documents)} documenten, {n_sig} signalen, "
            f"{p.open_problem_count()} open meldingen, "
            f"{len(p.duplicate_groups())} groepen dubbele SPN's")

    def refresh_docs(self):
        sel = self.doc_table.currentRow()
        self.doc_table.blockSignals(True)
        self.doc_table.setRowCount(len(self.project.documents))
        for r, d in enumerate(self.project.documents):
            self.doc_table.setItem(r, 0, QTableWidgetItem(d.name))
            self.doc_table.item(r, 0).setToolTip(d.path)
            for col, attr in ((1, "byte_base"), (2, "bit_base")):
                combo = QComboBox()
                combo.addItem("0-7", 0)
                combo.addItem("1-8", 1)
                combo.setCurrentIndex(getattr(d, attr))
                combo.currentIndexChanged.connect(
                    lambda _i, doc=d, a=attr, c=combo: self.numbering_changed(doc, a, c))
                self.doc_table.setCellWidget(r, col, combo)
            src = QTableWidgetItem(d.numbering_source)
            src.setToolTip(d.numbering_evidence or "Niet in de tekst gevonden")
            if d.numbering_source == "standaard" or "standaard" in d.numbering_source:
                src.setBackground(QBrush(STATUS_COLORS["default"]))
            self.doc_table.setItem(r, 3, src)
            self.doc_table.setItem(r, 4, QTableWidgetItem(str(len(d.messages))))
            self.doc_table.setItem(r, 5, QTableWidgetItem(
                str(sum(len(m.signals) for m in d.messages))))
            self.doc_table.setItem(r, 6, QTableWidgetItem(str(self.project.open_problem_count(d))))
        self.doc_table.blockSignals(False)
        if 0 <= sel < self.doc_table.rowCount():
            self.doc_table.selectRow(sel)

    def refresh_tree(self):
        self.tree.clear()
        doc = self.selected_doc()
        docs = [doc] if doc else self.project.documents
        for d in docs:
            for m in d.messages:
                mi = QTreeWidgetItem(self.tree)
                mi.setText(0, m.name + (f"  – {m.title}" if m.title and m.title != m.name else ""))
                mi.setText(1, fmt_hex(m.identifier, 8))
                mi.setText(2, fmt_hex(m.pgn))
                mi.setText(10, fmt_num(m.cycle_time))
                probs = [p.text for p in message_problems(m) if is_open(p, m)]
                mi.setText(11, "; ".join(probs))
                f = mi.font(0)
                f.setBold(True)
                mi.setFont(0, f)
                mi.setToolTip(0, f"{d.name}, pagina {m.source_page}")
                for s in m.signals:
                    si = QTreeWidgetItem(mi)
                    si.setText(0, s.name)
                    si.setToolTip(0, s.description)
                    si.setText(1, fmt_num(s.spn))
                    si.setText(3, fmt_num(s.start_bit))
                    si.setText(4, fmt_num(s.length))
                    si.setText(5, fmt_num(s.resolution))
                    si.setText(6, fmt_num(s.offset))
                    si.setText(7, fmt_num(s.minimum))
                    si.setText(8, fmt_num(s.maximum))
                    si.setText(9, s.unit)
                    sp = [p.text for p in signal_problems(s, m) if is_open(p, s)]
                    si.setText(11, "; ".join(sp))
                    for col, key in SIG_STATUS_COL.items():
                        st = s.status.get(key)
                        if st in STATUS_COLORS:
                            si.setBackground(col, QBrush(STATUS_COLORS[st]))
        self.tree.expandAll()
        for i in range(len(TREE_HEADERS) - 1):
            self.tree.resizeColumnToContents(i)
        self.tree.setColumnWidth(0, min(self.tree.columnWidth(0), 380))

    def numbering_changed(self, doc: Document, attr: str, combo: QComboBox):
        byte_base = combo.currentData() if attr == "byte_base" else doc.byte_base
        bit_base = combo.currentData() if attr == "bit_base" else doc.bit_base
        self.project.set_numbering(doc, byte_base, bit_base)
        self.info(f"{doc.name}: telling handmatig gezet op byte {'0-7' if byte_base == 0 else '1-8'}, "
                  f"bit {'0-7' if bit_base == 0 else '1-8'}; startbits herberekend.")
        self.refresh()

    # ------------------------------------------------------------ acties

    def add_pdfs(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "PDF's kiezen", "", "PDF (*.pdf)")
        if paths:
            self.load_paths(paths)

    @property
    def loading(self) -> bool:
        return self._worker is not None

    def load_paths(self, paths: list[str], interactive: bool = True):
        if self.loading:
            QMessageBox.information(self, "Bezig", "Er worden al PDF's ingelezen.")
            return
        self._interactive = interactive
        self._load_started = time.monotonic()
        self._load_count = 0
        worker = LoadWorker(paths)
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        # Slots zijn methodes van dit venster: Qt roept ze in de GUI-thread aan
        worker.progress.connect(self._on_load_progress)
        worker.loaded.connect(self._on_doc_loaded)
        worker.failed.connect(self._on_load_failed)
        worker.finished.connect(self._on_load_finished)
        worker.finished.connect(thread.quit)
        thread.finished.connect(thread.deleteLater)
        self._worker, self._thread = worker, thread

        for a in self._edit_actions:
            a.setEnabled(False)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat(f"%p%  –  {len(paths)} PDF('s) inlezen...")
        self.progress_bar.show()
        self.stop_button.setEnabled(True)
        self.stop_button.show()
        self.statusBar().clearMessage()
        thread.start()

    def closeEvent(self, event):
        if self._worker is not None and self._thread is not None:
            self._worker.cancel = True
            self._thread.quit()
            self._thread.wait(10000)
        super().closeEvent(event)

    def cancel_load(self):
        if self._worker is not None:
            self._worker.cancel = True
            self.stop_button.setEnabled(False)
            self.progress_bar.setFormat(self.progress_bar.format() + "  –  stoppen...")

    @Slot(int, int, str, float, str)
    def _on_load_progress(self, index: int, total: int, name: str, frac: float, stage: str):
        overall = (index + frac) / max(total, 1)
        self.progress_bar.setValue(int(overall * 1000))
        self.progress_bar.setFormat(
            f"%p%  –  bestand {index + 1} van {total}: {name}  –  {stage}")

    @Slot(object)
    def _on_doc_loaded(self, doc: Document):
        self.project.documents.append(doc)
        self._load_count += 1
        n_sig = sum(len(m.signals) for m in doc.messages)
        self.info(f"{doc.name}: {len(doc.messages)} berichten, {n_sig} signalen. "
                  f"Telling byte {'0-7' if doc.byte_base == 0 else '1-8'}, bit "
                  f"{'0-7' if doc.bit_base == 0 else '1-8'} (bepaald via: {doc.numbering_source}"
                  f"{'; ' + doc.numbering_evidence if doc.numbering_evidence else ''})")
        for w in doc.warnings:
            self.info(f"  ! {w}")
        self.refresh_docs()   # al ingelezen documenten zijn direct te bekijken

    @Slot(str, str)
    def _on_load_failed(self, name: str, err: str):
        self.info(f"FOUT bij {name}: {err}")

    @Slot(bool)
    def _on_load_finished(self, cancelled: bool):
        self._worker = None
        self._thread = None
        self.progress_bar.hide()
        self.stop_button.hide()
        for a in self._edit_actions:
            a.setEnabled(True)
        self.refresh()
        seconds = time.monotonic() - self._load_started
        verb = "gestopt na" if cancelled else "klaar:"
        text = f"Inlezen {verb} {self._load_count} PDF('s) in {seconds:.1f} s."
        self.info(text)
        self.statusBar().showMessage(text + "  " + self.statusBar().currentMessage(), 15000)
        if self._interactive and not cancelled:
            self.after_load()

    def after_load(self):
        if self.project.open_problem_count() > 0:
            self.open_corrections()
        groups = self.project.duplicate_groups()
        new = [g for g in groups if g.key not in self.project.reviewed_groups]
        if new:
            if QMessageBox.question(
                    self, "Dubbele SPN's",
                    f"Er zijn {len(new)} groepen dubbele SPN's/signalen gevonden. "
                    f"Wil je nu aangeven hoe ze samengevoegd worden?") == QMessageBox.Yes:
                self.open_merge()

    def remove_doc(self):
        doc = self.selected_doc()
        if doc is None:
            return
        if QMessageBox.question(self, "Verwijderen", f"'{doc.name}' verwijderen?") == QMessageBox.Yes:
            self.project.documents.remove(doc)
            self.refresh()

    def open_corrections(self):
        if not self.project.documents:
            return
        dlg = CorrectionDialog(self.project.documents, self)
        if dlg.exec() == CorrectionDialog.Accepted:
            self.info("Correcties opgeslagen.")
        else:
            self.project.documents[:] = dlg.restore_backup()
            self.info("Correcties geannuleerd.")
        self.refresh()

    def open_merge(self):
        groups = self.project.duplicate_groups()
        if not groups:
            QMessageBox.information(self, "Dubbele SPN's", "Geen dubbele SPN's gevonden.")
            return
        dlg = MergeDialog(groups, self.project.decisions, self.project.field_choices,
                          self.project.reviewed_groups, self)
        if dlg.exec() == MergeDialog.Accepted:
            self.project.decisions.update(dlg.decisions)
            self.project.field_choices = dlg.field_choices
            self.project.reviewed_groups = dlg.reviewed
            self.info(f"Samenvoeg-keuzes opgeslagen voor {len(groups)} groepen.")
        self.refresh()

    def export_dbc(self):
        p = self.project
        if not p.documents:
            return
        errors = sum(1 for d in p.documents for m in d.messages for s in m.signals
                     for pr in signal_problems(s, m) if pr.level == "fout" and is_open(pr, s))
        if errors:
            r = QMessageBox.question(
                self, "Ontbrekende informatie",
                f"Er zijn nog {errors} fouten (bv. ontbrekende lengte/startbit). Die signalen "
                f"worden overgeslagen. Eerst corrigeren?",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            if r == QMessageBox.Yes:
                self.open_corrections()
                return
            if r == QMessageBox.Cancel:
                return
        unreviewed = [g for g in p.duplicate_groups() if g.key not in p.reviewed_groups]
        if unreviewed:
            r = QMessageBox.question(
                self, "Dubbele SPN's",
                f"{len(unreviewed)} groepen dubbele SPN's zijn nog niet bekeken. Eerst bekijken? "
                f"(Nee = standaard: zelfde PGN wordt samengevoegd, eerste document leidend)",
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel)
            if r == QMessageBox.Yes:
                self.open_merge()
                return
            if r == QMessageBox.Cancel:
                return
        path, _ = QFileDialog.getSaveFileName(self, "DBC opslaan", "j1939.dbc", "DBC (*.dbc)")
        if not path:
            return
        warnings = p.export_dbc(path)
        self.info(f"DBC geschreven: {path}")
        for w in warnings:
            self.info(f"  ! {w}")
        QMessageBox.information(self, "Export", f"DBC opgeslagen.\n{len(warnings)} meldingen "
                                                f"(zie logvenster).")

    def export_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Meldingen opslaan", "meldingen.csv",
                                              "CSV (*.csv)")
        if path:
            self.project.export_problems_csv(path)
            self.info(f"Meldingen geschreven: {path}")

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Project openen", "",
                                              "PDF2DBC project (*.p2d.json *.json)")
        if path:
            try:
                self.project = Project.load(path)
            except Exception as exc:
                QMessageBox.critical(self, "Fout", f"Kon project niet laden:\n{exc}")
                return
            self.info(f"Project geladen: {path}")
            self.refresh()

    def save_project(self):
        path, _ = QFileDialog.getSaveFileName(self, "Project opslaan",
                                              self.project.path or "project.p2d.json",
                                              "PDF2DBC project (*.p2d.json)")
        if path:
            self.project.save(path)
            self.info(f"Project opgeslagen: {path}")

    def settings(self):
        name, ok = QInputDialog.getText(
            self, "Instellingen",
            "Naam van de eigen module (ontvanger van Rx-berichten in de DBC):",
            text=self.project.own_node)
        if ok and name.strip():
            self.project.own_node = name.strip()


def main(argv=None):
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("PDF naar J1939 DBC")
    win = MainWindow()
    win.show()
    paths = [a for a in (argv or sys.argv)[1:] if a.lower().endswith(".pdf")]
    if paths:
        win.load_paths(paths)
    return app.exec()
