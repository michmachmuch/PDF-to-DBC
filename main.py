"""Start de PDF -> J1939 DBC converter (grafische versie).

Extra: `--selftest <pdf> <uit.dbc>` controleert zonder vensters dat de
(gebundelde) applicatie werkt: PDF inlezen, Qt starten, DBC schrijven.
Het resultaat staat in <uit.dbc>.log; exitcode 0 = gelukt.
"""

import sys


def selftest(pdf: str, out: str) -> int:
    import traceback

    log = open(out + ".log", "w", encoding="utf-8")
    try:
        from PySide6.QtWidgets import QApplication

        from pdf_to_dbc.gui.main_window import MainWindow
        from pdf_to_dbc.project import Project

        app = QApplication.instance() or QApplication([sys.argv[0], "-platform", "offscreen"])
        win = MainWindow()
        win.project = Project()
        doc = win.project.add_pdf(pdf)
        win.refresh()
        n_sig = sum(len(m.signals) for m in doc.messages)
        warnings = win.project.export_dbc(out)
        log.write(f"OK: {len(doc.messages)} berichten, {n_sig} signalen, "
                  f"{len(warnings)} meldingen\n")
        app.quit()
        return 0 if doc.messages else 2
    except Exception:
        log.write(traceback.format_exc())
        return 1
    finally:
        log.close()


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--selftest":
        sys.exit(selftest(sys.argv[2], sys.argv[3]))
    from pdf_to_dbc.gui.main_window import main

    sys.exit(main(sys.argv))
