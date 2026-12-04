"""Projectbeheer: PDF's inlezen, herberekenen, opslaan/laden en exporteren."""

from __future__ import annotations

import csv
import json
import os
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional

from . import model
from .dbc_writer import write_dbc
from .merge import build_combined, decision_for, find_duplicate_groups
from .model import Document
from .normalize import (determine_numbering, is_open, message_problems,
                        normalize_document, signal_problems)
from .parser import DocumentParser, text_numbering
from .pdf_extract import extract_blocks


# Aandeel van elke fase in de voortgang van één bestand
READ_SHARE = 0.85      # pagina's lezen (tabellen en tekst)
PARSE_SHARE = 0.10     # tabellen analyseren


def load_pdf(path: str,
             progress: Optional[Callable[[float, str], None]] = None) -> Document:
    """Lees één PDF. `progress(fractie 0..1, omschrijving)` wordt tussendoor
    aangeroepen; die functie mag een exceptie gooien om het inlezen te stoppen."""
    def report(frac: float, text: str) -> None:
        if progress:
            progress(min(max(frac, 0.0), 1.0), text)

    report(0.0, "openen")
    blocks = extract_blocks(
        path, lambda i, n: report(READ_SHARE * i / max(n, 1), f"pagina {i} van {n}"))
    report(READ_SHARE, "tabellen analyseren")
    doc = Document(path=path, name=os.path.basename(path))
    parser = DocumentParser(doc)
    parser.parse(blocks)
    report(READ_SHARE + PARSE_SHARE, "waarden berekenen")
    doc.text_numbering = text_numbering(parser)
    determine_numbering(doc, doc.text_numbering)
    normalize_document(doc)
    if not doc.messages:
        doc.warnings.append("Geen berichten of signalen gevonden in dit document")
    report(1.0, "klaar")
    return doc


@dataclass
class Project:
    documents: list[Document] = field(default_factory=list)
    decisions: dict[str, dict[int, str]] = field(default_factory=dict)
    field_choices: dict[str, dict[str, int]] = field(default_factory=dict)
    reviewed_groups: set[str] = field(default_factory=set)
    own_node: str = "ECU"
    path: str = ""

    def add_pdf(self, path: str, progress=None) -> Document:
        doc = load_pdf(path, progress)
        self.documents.append(doc)
        return doc

    def set_numbering(self, doc: Document, byte_base: int, bit_base: int) -> None:
        doc.byte_base = byte_base
        doc.bit_base = bit_base
        doc.numbering_source = "handmatig"
        normalize_document(doc)

    def recompute(self) -> None:
        for doc in self.documents:
            normalize_document(doc)

    # -- overzicht van problemen ---------------------------------------------

    def open_problem_count(self, doc: Optional[Document] = None) -> int:
        docs = [doc] if doc else self.documents
        count = 0
        for d in docs:
            for msg in d.messages:
                count += sum(1 for p in message_problems(msg) if is_open(p, msg))
                for s in msg.signals:
                    count += sum(1 for p in signal_problems(s, msg) if is_open(p, s))
        return count

    def duplicate_groups(self):
        return find_duplicate_groups(self.documents)

    def decision(self, group):
        return decision_for(group, self.decisions)

    # -- export --------------------------------------------------------------

    def export_dbc(self, path: str) -> list[str]:
        self.recompute()
        result = build_combined(self.documents, self.decisions, self.field_choices)
        names = ", ".join(d.name for d in self.documents)
        warnings = list(result.warnings)
        warnings += write_dbc(result.messages, path, self.own_node,
                              f"Gegenereerd uit: {names}")
        return warnings

    def export_problems_csv(self, path: str) -> None:
        with open(path, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh, delimiter=";")
            w.writerow(["Document", "Bericht", "PGN", "Signaal", "SPN", "Niveau", "Veld",
                        "Melding"])
            for d in self.documents:
                for m in d.messages:
                    pgn = f"0x{m.pgn:X}" if m.pgn is not None else ""
                    for p in message_problems(m):
                        if is_open(p, m):
                            w.writerow([d.name, m.name, pgn, "", "", p.level, p.field, p.text])
                    for s in m.signals:
                        for p in signal_problems(s, m):
                            if is_open(p, s):
                                w.writerow([d.name, m.name, pgn, s.name, s.spn or "",
                                            p.level, p.field, p.text])

    # -- opslaan / laden -------------------------------------------------------

    def save(self, path: str) -> None:
        data = {
            "version": 1,
            "own_node": self.own_node,
            "documents": [asdict(d) for d in self.documents],
            "decisions": {k: {str(i): a for i, a in v.items()}
                          for k, v in self.decisions.items()},
            "field_choices": self.field_choices,
            "reviewed_groups": sorted(self.reviewed_groups),
        }
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1, ensure_ascii=False)
        self.path = path

    @classmethod
    def load(cls, path: str) -> "Project":
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        p = cls(own_node=data.get("own_node", "ECU"), path=path)
        max_id = 0
        for dd in data.get("documents", []):
            dd = {k: v for k, v in dd.items() if k in Document.__dataclass_fields__}
            doc = model.document_from_dict(dd)
            for m in doc.messages:
                max_id = max(max_id, m.id, *(s.id for s in m.signals), 0)
            p.documents.append(doc)
        model.bump_id_counter(max_id)
        p.decisions = {k: {int(i): a for i, a in v.items()}
                       for k, v in data.get("decisions", {}).items()}
        p.field_choices = data.get("field_choices", {})
        p.reviewed_groups = set(data.get("reviewed_groups", []))
        return p
