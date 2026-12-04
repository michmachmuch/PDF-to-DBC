"""Opdrachtregel: python -m pdf_to_dbc.cli a.pdf b.pdf -o uit.dbc [--report meldingen.csv]

Zonder GUI: dubbele SPN's worden met de standaardregel samengevoegd
(zelfde PGN + bron-adres -> eerste document leidend).
"""

from __future__ import annotations

import argparse
import sys

from .project import Project


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="PDF's met J1939-tabellen omzetten naar één DBC")
    ap.add_argument("pdf", nargs="+", help="PDF-bestanden")
    ap.add_argument("-o", "--output", required=True, help="DBC-uitvoerbestand")
    ap.add_argument("--report", help="CSV met ontbrekende/aangevulde informatie")
    ap.add_argument("--project", help="Ook als project (.p2d.json) opslaan")
    ap.add_argument("--own-node", default="ECU", help="Naam eigen module (ontvanger Rx)")
    args = ap.parse_args(argv)

    project = Project(own_node=args.own_node)
    for path in args.pdf:
        doc = project.add_pdf(path)
        n_sig = sum(len(m.signals) for m in doc.messages)
        print(f"{doc.name}: {len(doc.messages)} berichten, {n_sig} signalen, telling byte "
              f"{'0-7' if doc.byte_base == 0 else '1-8'} / bit {'0-7' if doc.bit_base == 0 else '1-8'}"
              f" ({doc.numbering_source})")
        for w in doc.warnings:
            print("  !", w)
    groups = project.duplicate_groups()
    if groups:
        print(f"{len(groups)} groepen dubbele SPN's (standaardregel toegepast)")
    print(f"{project.open_problem_count()} open meldingen")
    for w in project.export_dbc(args.output):
        print("  !", w)
    print("DBC geschreven:", args.output)
    if args.report:
        project.export_problems_csv(args.report)
        print("Meldingen geschreven:", args.report)
    if args.project:
        project.save(args.project)
    return 0


if __name__ == "__main__":
    sys.exit(main())
