"""Parsen van losse waarden uit PDF-cellen (getallen, posities, namen)."""

from __future__ import annotations

import re
from fractions import Fraction
from typing import Optional

NUM = r"[-+−]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?"


def _norm_minus(text: str) -> str:
    return text.replace("−", "-").replace("–", "-").replace("—", "-")


def parse_float(text: str) -> Optional[float]:
    """'0.4', '0,4', '0.4 %/bit', '1/8', '-40', '1E-3' -> float."""
    if text is None:
        return None
    t = _norm_minus(str(text)).strip()
    if not t or t in {"-", "--", "n/a", "na", "N/A", "/"}:
        return None
    m = re.match(r"^\s*([-+]?\d+)\s*/\s*(\d+)(?!\d)", t)
    if m and not re.match(r"^\s*[-+]?\d+\s*/\s*\d+\s*/", t):
        denom = int(m.group(2))
        if denom:
            return float(Fraction(int(m.group(1)), denom))
    m = re.search(NUM.replace("\\u2212", ""), t)
    if not m:
        return None
    s = m.group(0)
    # 1.000,5 / 1,000.5 / 0,4
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def parse_int(text: str) -> Optional[int]:
    """Decimaal, hex ('0x1F', '1Fh') of binair ('01b')."""
    if text is None:
        return None
    t = str(text).strip()
    if not t:
        return None
    m = re.match(r"^0x([0-9A-Fa-f]+)$", t)
    if m:
        return int(m.group(1), 16)
    m = re.match(r"^([0-9A-Fa-f]+)\s*h$", t)
    if m:
        return int(m.group(1), 16)
    m = re.match(r"^(?:0b)?([01]+)\s*b$", t) or re.match(r"^0b([01]+)$", t)
    if m:
        return int(m.group(1), 2)
    m = re.match(r"^[-+]?\d+$", t)
    if m:
        return int(t)
    return None


def parse_hex_or_int(text: str) -> Optional[int]:
    """Identifier/PGN/adres: '0x18FEAE30', '18FEAE30', '18FEAE30h', '65110'."""
    if text is None:
        return None
    t = str(text).strip().replace(" ", "")
    if not t:
        return None
    m = re.match(r"^0x([0-9A-Fa-f]+)$", t)
    if m:
        return int(m.group(1), 16)
    m = re.match(r"^([0-9A-Fa-f]+)h$", t)
    if m:
        return int(m.group(1), 16)
    if re.match(r"^\d+$", t):
        return int(t)
    if re.match(r"^[0-9A-Fa-f]+$", t):
        return int(t, 16)
    return None


def parse_identifier(text: str) -> Optional[int]:
    """Een CAN-identifier is altijd hex (met of zonder 0x)."""
    if not text:
        return None
    t = str(text).strip().replace(" ", "")
    m = re.search(r"(?:0x)?([0-9A-Fa-f]{6,8})h?\b", t)
    if not m:
        return None
    value = int(m.group(1), 16)
    if value > 0x1FFFFFFF:
        return None
    return value


def parse_pgn(text: str) -> Optional[int]:
    """PGN: hex met 0x/h, of decimaal. Bij '65110 (0xFE56)' wordt de eerste genomen."""
    if not text:
        return None
    t = str(text).strip()
    m = re.search(r"0x([0-9A-Fa-f]+)", t)
    if m and t.lower().startswith("0x"):
        return int(m.group(1), 16)
    m = re.match(r"^(\d+)\b", t)
    if m:
        return int(m.group(1))
    m = re.match(r"^([0-9A-Fa-f]+)h?$", t.replace(" ", ""))
    if m:
        return int(m.group(1), 16)
    if m := re.search(r"0x([0-9A-Fa-f]+)", t):
        return int(m.group(1), 16)
    return None


def parse_length(text: str) -> tuple[Optional[int], bool]:
    """'8', '8 bit', '2 bits', '2 bytes' -> (bits, gevonden)."""
    if not text:
        return None, False
    t = str(text).strip().lower()
    m = re.match(r"^(\d+)\s*(bytes?|byte|b(?!it))?", t)
    if not m:
        return None, False
    n = int(m.group(1))
    if m.group(2) and m.group(2).startswith("byte"):
        n *= 8
    return n, True


def parse_cycle_time(text: str) -> Optional[int]:
    """'1000ms', '100', '1 s', 'on request' -> ms."""
    if not text:
        return None
    t = str(text).strip().lower()
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(ms|s|sec)?\b", t)
    if not m:
        return None
    value = float(m.group(1).replace(",", "."))
    if m.group(2) in ("s", "sec"):
        value *= 1000
    return int(round(value))


def parse_range(text: str) -> tuple[Optional[float], Optional[float]]:
    """'0 - 3', '0 to 250.996', '-40...210', '-40 - 210' -> (min, max)."""
    if not text:
        return None, None
    t = _norm_minus(str(text))
    m = re.search(
        r"(" + NUM + r")\s*(?:\.\.\.?|…|to|bis|tot|t/m|-)\s*(" + NUM + r")", t)
    if not m:
        return None, None
    return parse_float(m.group(1)), parse_float(m.group(2))


def parse_position(text: str):
    """Ontleed een positie zoals in de PDF.

    Geeft dict met byte, bit, end_byte, end_bit, abs_bit (allemaal zoals in
    de PDF, dus nog niet genormaliseerd) of None.
    Voorbeelden: '1/0', '1 / 0', '1.1', '5.6', '2', '2-3', '4..5', '1.1-2.8'.
    """
    if text is None:
        return None
    t = _norm_minus(str(text)).strip().lower()
    t = re.sub(r"^(byte|start)\s*", "", t)
    if not t:
        return None
    m = re.match(r"^(\d+)\s*[./,]\s*(\d+)\s*(?:-|\.\.|to)\s*(\d+)\s*[./,]\s*(\d+)$", t)
    if m:
        return {"byte": int(m.group(1)), "bit": int(m.group(2)),
                "end_byte": int(m.group(3)), "end_bit": int(m.group(4))}
    m = re.match(r"^(\d+)\s*[./,]\s*(\d+)$", t)
    if m:
        return {"byte": int(m.group(1)), "bit": int(m.group(2))}
    m = re.match(r"^(\d+)\s*(?:-|\.\.|to)\s*(\d+)$", t)
    if m:
        return {"byte": int(m.group(1)), "bit": None, "end_byte": int(m.group(2))}
    m = re.match(r"^(\d+)$", t)
    if m:
        return {"byte": int(m.group(1)), "bit": None}
    return None


# --------------------------------------------------------------- namen

ABBREVIATIONS = [
    ("Aftertreatment", "AT"), ("Diesel Exhaust Fluid", "DEF"), ("Temperature", "Temp"),
    ("Pressure", "Press"), ("Information", "Info"), ("Indicator", "Ind"),
    ("Operator", "Op"), ("Inducement", "Induc"), ("Severity", "Sev"),
    ("Engine", "Eng"), ("Transmission", "Trans"), ("Vehicle", "Veh"),
    ("Position", "Pos"), ("Percent", "Pct"), ("Request", "Req"),
    ("Control", "Ctrl"), ("Status", "Stat"), ("Selected", "Sel"),
    ("Actual", "Act"), ("Maximum", "Max"), ("Minimum", "Min"),
    ("Command", "Cmd"), ("Switch", "Sw"), ("Signal", "Sig"),
    ("Volume", "Vol"), ("Level", "Lvl"), ("Number", "Num"),
    ("Circuit", "Circ"), ("Service", "Svc"), ("Brake", "Brk"),
    ("Supply", "Sup"), ("Desired", "Des"), ("Nominal", "Nom"),
    ("Front", "Frt"), ("Axle", "Ax"), ("Heater", "Htr"),
    ("Tank", "Tnk"), ("Speed", "Spd"), ("Torque", "Trq"),
]

MAX_NAME_LENGTH = 32


def sanitize_name(text: str) -> str:
    """Maak een geldige DBC-naam (letters, cijfers, underscore)."""
    t = (text or "").replace("°", "deg").replace("%", "Pct")
    t = re.sub(r"[äÄ]", "ae", t)
    t = re.sub(r"[öÖ]", "oe", t)
    t = re.sub(r"[üÜ]", "ue", t)
    t = t.replace("ß", "ss")
    words = re.split(r"[^A-Za-z0-9_]+", t)
    words = [w for w in words if w]
    if not words:
        return ""
    if len(words) == 1:
        name = words[0]
    else:
        name = "".join(w[:1].upper() + w[1:] for w in words)
    if re.match(r"^\d", name):
        name = "_" + name
    return name


def short_name(text: str, limit: int = MAX_NAME_LENGTH) -> str:
    """Geldige naam van max. `limit` tekens; afkortingen waar nodig."""
    name = sanitize_name(text)
    if len(name) <= limit:
        return name
    t = text
    for long, short in ABBREVIATIONS:
        t = re.sub(long, short, t, flags=re.IGNORECASE)
        name = sanitize_name(t)
        if len(name) <= limit:
            return name
    return name[:limit]


def clean_signal_name(text: str) -> tuple[str, str]:
    """Haal paginaverwijzingen weg en splits 'Naam (omschrijving)'.

    Geeft (naam, extra omschrijving).
    """
    t = (text or "").strip()
    t = re.sub(r",?\s*S\.\s*\d+\s*$", "", t)          # ", S.36"
    t = re.sub(r",?\s*(?:p\.|page|pag\.)\s*\d+\s*$", "", t, flags=re.I)
    m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*\((.+)\)\s*$", t)
    if m:
        return m.group(1), m.group(2).strip()
    return t, ""


def split_message_name(text: str) -> tuple[str, Optional[int]]:
    """'AIR1supplyPressure (8)' -> ('AIR1supplyPressure', 8)."""
    t = (text or "").strip()
    m = re.match(r"^(.*?)\s*\((\d)\)\s*$", t)
    if m:
        return m.group(1).strip(), int(m.group(2))
    return t, None


SKIP_NAMES = re.compile(
    r"^(reserved|not\s*(used|defined|available)|unused|spare|undefined|"
    r"gereserveerd|niet\s+gebruikt|reserviert)\b", re.I)


def parse_value_table(text: str, length: Optional[int] = None) -> dict[int, str]:
    """Zoek '00 = Off; 01 = On' achtige definities in tekst."""
    result: dict[int, str] = {}
    if not text or "=" not in text:
        return result
    pattern = re.compile(
        r"(?<![\w.])(0x[0-9A-Fa-f]+|[01]+b|\d+)\s*=\s*([^;,\n]+?)"
        r"(?=\s*(?:[;,\n]|(?<![\w.])(?:0x[0-9A-Fa-f]+|[01]+b|\d+)\s*=|$))")
    found = pattern.findall(text)
    keys = [k for k, _ in found]
    lengths = {len(k) for k in keys}
    as_binary = (
        bool(keys) and all(re.fullmatch(r"[01]+", k) for k in keys)
        and len(lengths) == 1 and max(lengths) > 1
        and (length is None or max(lengths) == length or max(lengths) >= 2))
    for key, label in found:
        if as_binary:
            value = int(key, 2)
        else:
            value = parse_int(key)
        if value is None:
            continue
        label = label.strip().strip(".").strip()
        if label and len(label) <= 80:
            result[value] = label
    return result
