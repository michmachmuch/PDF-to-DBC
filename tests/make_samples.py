"""Maakt voorbeeld-PDF's die de drie aangeleverde opmaken nabootsen.

Gebruik: python tests/make_samples.py <uitvoermap>
"""

from __future__ import annotations

import os
import sys

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

GRID = TableStyle([
    ("GRID", (0, 0), (-1, -1), 0.6, colors.black),
    ("FONTSIZE", (0, 0), (-1, -1), 7),
    ("VALIGN", (0, 0), (-1, -1), "TOP"),
])
styles = getSampleStyleSheet()


def man_style(path: str) -> None:
    """Voorbeeld 1: berichtregels en signaalregels in één tabel, telling 0-7."""
    doc = SimpleDocTemplate(path, pagesize=A4)
    data = [
        ["CAN-Message-Name (DLC)", "Identifier", "", "Cycletime", "Description"],
        ["CAN-Signal-Name", "Byte-/Bit- Pos.", "Bit-Length", "Unit", ""],
        ["AIR1supplyPressure (8)", "0x18FEAE30", "", "1000ms", "Air Supply Pressure - SAE variant"],
        ["CAN_parkingTrailerAirPressure, S.36", "1 / 0", "8", "kPa", "parkingTrailerAirPressure"],
        ["CAN_serviceBrakeAirPressureCircuit1, S.38", "2 / 0", "8", "kPa", "circuit 1"],
        ["CAN_serviceBrakeAirPressureCircuit2, S.38", "3 / 0", "8", "kPa", "circuit 2"],
        ["ASC1 (8)", "0x0CFE5A2F", "", "100ms", "Used for suspension control information"],
        ["CAN_nominalLevelFrontAxle, S.35", "0 / 0", "4", "-", "Nominal level front axle"],
        ["CAN_nominalLevelRearAxle, S.35", "0 / 4", "4", "-", "Nominal level rear axle"],
        ["CAN_belowNominalLevelFrontAxle, S.27", "1 / 0", "2", "-",
         "00 = not below; 01 = below; 10 = error; 11 = not available"],
        ["CAN_belowNominalLevelRearAxle, S.28", "1 / 2", "2", "-", "below nominal rear"],
    ]
    t = Table(data, colWidths=[170, 70, 60, 50, 180])
    t.setStyle(GRID)
    t.setStyle(TableStyle([("SPAN", (1, 0), (2, 0)), ("SPAN", (1, 2), (2, 2)),
                           ("SPAN", (1, 6), (2, 6))]))
    doc.build([Paragraph("1 CAN-Message-Table", styles["Heading1"]), t])


def at1_style(path: str) -> None:
    """Voorbeeld 2: aparte bericht- en signaaltabel, 'byte.bit' 1-8."""
    doc = SimpleDocTemplate(path, pagesize=landscape(A4))
    story = [Paragraph("Aftertreatment 1 Diesel Exhaust Fluid Tank 1 Information 1",
                       styles["Heading3"])]
    m = Table([
        ["Message", "Identifier", "Rate", "Prio", "DP", "DLC", "PGN", "Source", "Tx", "ICE", "Electric"],
        ["AT1T1I1", "0x18FE5600", "1000 ms", "06", "0", "8", "0x00FE56", "0x00", "vehicle", "X", ""],
    ])
    m.setStyle(GRID)
    s = Table([
        ["Signal name", "Start", "Length", "Unit", "Min", "Max", "Offset", "Res",
         "Additional information", "SPN"],
        ["Aftertreatment 1 Diesel Exhaust Fluid Tank Volume", "1.1", "8", "%", "0", "100", "0", "0.4", "", "1761"],
        ["Aftertreatment 1 Diesel Exhaust Fluid Tank Temperature 1", "2.1", "8", "°C", "-40", "210", "-40", "1", "", "3031"],
        ["Aftertreatment Diesel Exhaust Fluid Tank Low Level Indicator", "5.6", "3", "state", "0", "7", "0", "1", "", "5245"],
        ["Aftertreatment SCR Operator Inducement Severity", "6.6", "3", "state", "0", "7", "0", "1", "", "5246"],
        ["Aftertreatment 1 Diesel Exhaust Fluid Tank Heater", "7.1", "8", "%", "0", "100", "0", "0.4", "", "3363"],
    ])
    s.setStyle(GRID)
    story += [m, Spacer(1, 12), s, Paragraph("Back to overview", styles["Normal"])]
    doc.build(story)


def bb_style(path: str) -> None:
    """Voorbeeld 3: identifier-tabel + signaaltabel met verticale koppen en
    statusregels; geen min/max kolom; byte en bit apart (1-8)."""
    doc = SimpleDocTemplate(path, pagesize=landscape(A4))
    story = [Paragraph("Bodybuilder telltales (BBTT)", styles["Heading3"])]
    ident = Table([
        ["Identifier", "Tmin", "Tmax", "PGN", "Default\nPriority", "Message\nType", "DPext",
         "DP", "Group\nExtension", "Source", "Destination", "Standard/\nproprietary"],
        ["18FF4FFE", "100", "100", "0x0FF4F", "6", "Cyclic", "0", "0", "4F", "0xFE", "", "Prop"],
    ])
    ident.setStyle(GRID)
    vert = lambda w: "\n".join(w)
    rows = [[vert("Sender"), vert("Receiver"), vert("Byte"), vert("Bit"), vert("Length"),
             "Explanation", vert("State"), "Resolution", "Offset",
             "Operating range\nData range", "Unit", vert("Note")]]
    for n, bit in ((1, "1"), (2, "3"), (3, "5")):
        rows.append(["X", "", "1", bit, "2", f"BBTelltale{n} (Bodybuilder telltale {n})", "",
                     "1.0", "0.0", "0 - 3", "", ""])
        for label, state in (("Red", "0x00"), ("Yellow", "0x01"), ("Green", "0x02"),
                             ("TakeNoAction", "0x03")):
            rows.append(["X", "", "", "", "", label, state, "", "", "", "", ""])
    rows.append(["X", "", "2", "1", "", "BBLampTest (Lamp test request)", "", "", "", "", "", ""])
    sig = Table(rows)
    sig.setStyle(GRID)
    story += [ident, Spacer(1, 12), sig]
    doc.build(story)


def j1939_text_style(path: str) -> None:
    """Tekstgebaseerd (J1939-71 achtig) met SPN-details buiten tabellen."""
    doc = SimpleDocTemplate(path, pagesize=A4)
    P = lambda t: Paragraph(t, styles["Normal"])
    story = [
        P("Byte numbering starts at 1, bit numbering starts at 1."),
        Spacer(1, 10),
        Paragraph("Electronic Engine Controller 1 - EEC1", styles["Heading3"]),
        P("Transmission Repetition Rate: 20 ms"),
        P("Data Length: 8"),
        P("Default Priority: 3"),
        P("PGN 61444 (0xF004)"),
        P("1.1 4 bits Engine Torque Mode 899"),
        P("4-5 2 bytes Engine Speed 190"),
        Spacer(1, 10),
        Paragraph("Aftertreatment 1 Diesel Exhaust Fluid Tank 1 Information 1", styles["Heading3"]),
        P("PGN 65110 (0xFE56)"),
        P("Transmission Repetition Rate: 1000 ms"),
        P("1 1 byte Aftertreatment 1 Diesel Exhaust Fluid Tank Volume 1761"),
        Spacer(1, 10),
        P("SPN 190 Engine Speed"),
        P("Resolution: 0.125 rpm/bit, 0 offset"),
        P("Data Range: 0 to 8031.875 rpm"),
        P("SPN 1761 Aftertreatment 1 Diesel Exhaust Fluid Tank Volume"),
        P("Resolution: 0.5 %/bit, 0 offset"),
    ]
    doc.build(story)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "samples"
    os.makedirs(out, exist_ok=True)
    man_style(os.path.join(out, "voorbeeld1_man.pdf"))
    at1_style(os.path.join(out, "voorbeeld2_at1t1i1.pdf"))
    bb_style(os.path.join(out, "voorbeeld3_bodybuilder.pdf"))
    j1939_text_style(os.path.join(out, "voorbeeld4_tekst.pdf"))
    print("Voorbeelden gemaakt in", out)
