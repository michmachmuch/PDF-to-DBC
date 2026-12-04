"""Interpretatie van de uit de PDF gehaalde blokken tot berichten en signalen.

Strategie (volledig lokaal, heuristisch):
* Kolomkoppen worden herkend via trefwoorden (Engels/Nederlands/Duits),
  ook verticale koppen ("S e n d e r") en tweeregelige koppen
  (berichtkop + signaalkop in één tabel).
* Een tabel kan een berichttabel zijn (Identifier, PGN, DLC, ...), een
  signaaltabel (Start/Byte/Bit, Length, ...) of een mix van beide.
* Tekst buiten de tabellen wordt gebruikt voor: titels, identifiers/PGN's,
  cyclustijd, DLC, prioriteit, bron-adres, SPN-detailbeschrijvingen
  (Resolution/Offset/Data Range) en de beschrijving van de byte-telling.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

from . import values as V
from .j1939 import decode_identifier
from .model import COMPUTED, FOUND, Document, Message, Signal
from .pdf_extract import Block

# ---------------------------------------------------------------- kolomkoppen


def _norm(text: str) -> str:
    t = (text or "").lower()
    t = t.replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return re.sub(r"[^a-z0-9]", "", t)


# (veld, exacte namen, bevat-namen)
HEADER_RULES: list[tuple[str, set[str], tuple[str, ...]]] = [
    ("spn", {"spn", "spnno", "spnnr", "spnnumber"}, ("suspectparameter",)),
    ("msg_name", {"message", "msg", "canmessage", "bericht", "berichtnaam", "acronym", "label",
                  "messagename", "nachricht", "pgname", "pgnname", "pglabel"},
     ("canmessagename", "messagename", "berichtnaam", "nachrichtenname")),
    ("signal_name", {"name", "signal", "signalname", "parameter", "parametername",
                     "signaal", "signaalnaam", "explanation", "bezeichnung",
                     "cansignalname", "signalbezeichnung"},
     ("signalname", "parametername", "signaalnaam", "cansignal")),
    ("identifier", {"id", "canid", "identifier", "canidentifier", "msgid", "29bitid"},
     ("identifier",)),
    ("pgn", {"pgn", "pgnhex", "pgndec"}, ("parametergroupnumber",)),
    ("position", {"start", "startposition", "position", "pos", "startpos",
                  "bytebitpos", "bytebit", "bytebitposition", "startbyte",
                  "startbytebit", "startbit", "bitposition", "positie"},
     ("bytebit", "startpos")),
    ("byte", {"byte", "bytes", "byteno", "bytenr", "bytenumber", "bytepos"}, ()),
    ("bit", {"bit", "bitno", "bitnr", "bitpos", "bitnumber"}, ()),
    ("length", {"length", "len", "size", "lengte", "laenge", "bitlength",
                "bitlengte", "lengthbit", "lengthbits", "nrofbits", "bits"},
     ("length", "lengte", "laenge")),
    ("unit", {"unit", "units", "eenheid", "einheit", "unitunit"}, ()),
    ("min", {"min", "minimum", "minvalue", "physmin"}, ()),
    ("max", {"max", "maximum", "maxvalue", "physmax"}, ()),
    ("range", set(), ("range", "bereik", "bereich", "wertebereich")),
    ("offset", {"offset", "ofs"}, ("offset",)),
    ("resolution", {"res", "resolution", "scaling", "factor", "resolutie", "scale",
                    "gain", "aufloesung", "schaling", "faktor"},
     ("resolution", "resolutie", "aufloesung")),
    ("state", {"state", "value", "waarde", "wert", "status", "states", "rawvalue"},
     ()),
    ("sender", {"sender", "transmitter", "send", "zender"}, ()),
    ("receiver", {"receiver", "receive", "ontvanger", "empfaenger"}, ()),
    ("tx", {"tx", "transmit"}, ()),
    ("rx", {"rx"}, ()),
    ("txrx", {"txrx", "direction", "richting", "dir"}, ()),
    ("description", {"description", "additionalinformation", "note", "notes",
                     "comment", "comments", "remark", "remarks", "beschreibung",
                     "info", "beschrijving", "omschrijving", "opmerking", "bemerkung",
                     "messagecontent", "content", "inhoud"},
     ("description", "additionalinfo", "beschrijving")),
    ("cycle", {"rate", "cycletime", "cycle", "cyclustijd", "period", "zykluszeit",
               "transmissionrate", "repetitionrate", "cycletimeunit", "interval"},
     ("cycletime", "repetitionrate", "transmissionrate", "cyclustijd")),
    ("tmin", {"tmin"}, ()),
    ("tmax", {"tmax"}, ()),
    ("priority", {"prio", "priority", "defaultpriority", "prioriteit"}, ("priority",)),
    ("dp", {"dp", "datapage"}, ()),
    ("edp", {"dpext", "edp", "extendeddatapage"}, ()),
    ("dlc", {"dlc", "datalength", "datalengthcode", "bytesize"}, ()),
    ("source", {"source", "sourceaddress", "sa", "src", "bron"}, ("sourceaddress",)),
    ("destination", {"destination", "destinationaddress", "da", "dest"}, ()),
    ("ignore", {"messagetype", "type", "groupextension", "ge", "ps", "pf",
                "standardproprietary", "ice", "electric", "n", "note"}, ()),
]

MESSAGE_FIELDS = {"msg_name", "identifier", "pgn", "cycle", "tmin", "tmax",
                  "priority", "dp", "edp", "dlc", "source", "destination"}
SIGNAL_POSITION_FIELDS = {"position", "byte", "bit"}


def classify_header(text: str) -> Optional[str]:
    n = _norm(text)
    if not n:
        return None
    for fieldname, exact, contains in HEADER_RULES:
        if n in exact:
            return fieldname
    for fieldname, exact, contains in HEADER_RULES:
        if any(c in n for c in contains):
            return fieldname
    return None


@dataclass
class HeaderMap:
    columns: dict[str, int] = field(default_factory=dict)
    raw: list[str] = field(default_factory=list)
    position_header: str = ""

    @property
    def is_signal(self) -> bool:
        has_pos = bool(SIGNAL_POSITION_FIELDS & self.columns.keys())
        return has_pos and ("length" in self.columns or "signal_name" in self.columns
                            or "spn" in self.columns)

    @property
    def is_message(self) -> bool:
        keys = self.columns.keys()
        return ("identifier" in keys or "pgn" in keys
                or ("msg_name" in keys and ("dlc" in keys or "cycle" in keys)))

    def get(self, row: list[str], name: str) -> str:
        idx = self.columns.get(name)
        if idx is None or idx >= len(row):
            return ""
        return row[idx] or ""


def header_map(row: list[str]) -> Optional[HeaderMap]:
    hm = HeaderMap(raw=list(row))
    matches = 0
    non_empty = 0
    ambiguous: set[str] = set()
    for i, cell in enumerate(row):
        if not cell:
            continue
        non_empty += 1
        f = classify_header(cell)
        if f is None:
            continue
        matches += 1
        if f == "ignore":
            continue
        if f not in hm.columns:
            hm.columns[f] = i
            if f == "position":
                hm.position_header = _norm(cell)
        elif f in ("tx", "rx", "txrx"):
            ambiguous.add(f)
        elif f == "signal_name" and "description" not in hm.columns:
            hm.columns["description"] = i
    for f in ambiguous:   # bv. "Tx | Tx" met "Vehicle | Body" eronder
        hm.columns.pop(f, None)
    if matches >= 2 and matches >= non_empty * 0.5:
        # "Explanation"/naam-kolom zonder expliciete naamkolom
        return hm
    return None


# --------------------------------------------------------------- tekstpatronen

RE_IDENTIFIER_KV = re.compile(
    r"(?:identifier|can[-\s]?id|\bid\b|frame\s*id)\s*[:=]?\s*"
    r"(0x[0-9A-Fa-f]{6,8}|[0-9A-Fa-f]{8}h?)\b", re.I)
RE_IDENTIFIER_HEX = re.compile(r"\b0x([0-9A-Fa-f]{8})\b")
RE_PGN_KV = re.compile(
    r"(?:\bPGN\b|parameter\s+group\s+number)\s*[:=#]?\s*"
    r"(0x[0-9A-Fa-f]+|\d+|[0-9A-Fa-f]{4,5}h)(?:\s*\(\s*(0x[0-9A-Fa-f]+|[0-9A-Fa-f]+h?|\d+)\s*\))?",
    re.I)
RE_CYCLE_KV = re.compile(
    r"(?:transmission\s+(?:repetition\s+)?rate|repetition\s+rate|cycle\s*time|"
    r"cyclus(?:tijd)?|zykluszeit|update\s+rate|\brate\b|periode?)\s*[:=]?\s*"
    r"(\d+(?:[.,]\d+)?)\s*(ms|s|sec)\b", re.I)
RE_DLC_KV = re.compile(r"(?:data\s+length(?:\s+code)?|\bdlc\b)\s*[:=]?\s*(\d)\b", re.I)
RE_PRIO_KV = re.compile(r"(?:default\s+)?\bprio(?:rity|riteit)?\b\s*[:=]?\s*(\d)\b", re.I)
RE_SA_KV = re.compile(
    r"source\s*(?:address)?\s*[:=]?\s*(0x[0-9A-Fa-f]{1,2}|\d{1,3}|[0-9A-Fa-f]{2}h)\b", re.I)

RE_SPN_HEAD = re.compile(r"^\s*(?:SPN\s*[:#]?\s*)(\d{1,6})\b(.*)$", re.I)
RE_RES_KV = re.compile(r"\bresolution\s*[:=]?\s*(.+)$", re.I)
RE_OFFSET_KV = re.compile(r"\boffset\s*[:=]?\s*(" + V.NUM + r")", re.I)
RE_OFFSET_INLINE = re.compile(r"(" + V.NUM + r")\s*[^\s,;]*\s*offset", re.I)
RE_RANGE_KV = re.compile(r"\b(?:data|operating|operational)\s+range\s*[:=]?\s*(.+)$", re.I)
RE_LEN_KV = re.compile(r"\b(?:data|slot)\s+length\s*[:=]?\s*(\d+)\s*(bits?|bytes?)", re.I)

# J1939-71 achtige tekstregel: "4-5 2 bytes Engine Speed 190"
RE_TEXT_SIGNAL = re.compile(
    r"^(\d(?:\s*[./]\s*\d)?(?:\s*-\s*\d(?:\s*[./]\s*\d)?)?)\s+"
    r"(\d+)\s*(bits?|bytes?)\s+(.+?)\s+(\d{2,6})$", re.I)

NUMBERING_PATTERNS = [
    # (regex, as, base-bepaling)
    (re.compile(r"\bbytes?\s*(?:numbering|count(?:ing)?|index|nummering|telling|"
                r"zaehlung|zählung)?\s*(?:starts?|begins?|begint|beginnt|start)\s*"
                r"(?:at|with|from|bij|met|bei|mit)\s*(?:byte\s*)?([01])\b", re.I), "byte", "direct"),
    (re.compile(r"\bbits?\s*(?:numbering|count(?:ing)?|index|nummering|telling|"
                r"zaehlung|zählung)?\s*(?:starts?|begins?|begint|beginnt|start)\s*"
                r"(?:at|with|from|bij|met|bei|mit)\s*(?:bit\s*)?([01])\b", re.I), "bit", "direct"),
    (re.compile(r"\b(?:numbering|count(?:ing)?|nummering|telling|zählung|zaehlung)"
                r"\s*(?:starts?|begins?|begint|beginnt)\s*(?:at|with|from|bij|met|bei|mit)\s*([01])\b",
                re.I), "both", "direct"),
    (re.compile(r"\bbytes?\s*([01])\s*(?:-|–|to|\.\.\.?|bis|tot|t/m|through)\s*([78])\b",
                re.I), "byte", "range"),
    (re.compile(r"\bbits?\s*([01])\s*(?:-|–|to|\.\.\.?|bis|tot|t/m|through)\s*([78])\b",
                re.I), "bit", "range"),
    (re.compile(r"\bfirst\s+byte\s+(?:is|=)\s*(?:byte\s*)?([01])\b", re.I), "byte", "direct"),
    (re.compile(r"\beerste\s+byte\s+(?:is|=)\s*(?:byte\s*)?([01])\b", re.I), "byte", "direct"),
    (re.compile(r"\blsb\s*(?:is|=)\s*bit\s*([01])\b", re.I), "bit", "direct"),
]


def detect_numbering_from_text(lines: list[str]) -> tuple[dict[str, int], str]:
    """Zoek in de tekst (vooral voorin) naar een beschrijving van de telling."""
    found: dict[str, int] = {}
    evidence = ""
    for line in lines:
        for regex, axis, kind in NUMBERING_PATTERNS:
            m = regex.search(line)
            if not m:
                continue
            if kind == "range":
                lo, hi = int(m.group(1)), int(m.group(2))
                if (lo, hi) == (0, 7):
                    base = 0
                elif (lo, hi) == (1, 8):
                    base = 1
                else:
                    continue
            else:
                base = int(m.group(1))
            axes = ["byte", "bit"] if axis == "both" else [axis]
            for a in axes:
                if a not in found:
                    found[a] = base
                    if line.strip()[:120] not in evidence:
                        evidence = (evidence + " | " if evidence else "") + line.strip()[:120]
        if "byte" in found and "bit" in found:
            break
    return found, evidence


# ------------------------------------------------------------------- parser


@dataclass
class ParseContext:
    doc: Document
    current: Optional[Message] = None
    pending_text: list[str] = field(default_factory=list)
    last_signal_header: Optional[HeaderMap] = None
    last_message_header: Optional[HeaderMap] = None
    last_signal: Optional[Signal] = None
    last_table_cols: int = 0
    last_col_ranges: list = field(default_factory=list)
    last_was_mixed: bool = False
    spn_details: dict[int, dict] = field(default_factory=dict)


def _text_message_info(lines: list[str]) -> dict:
    """Haal berichtinformatie uit losse tekstregels."""
    info: dict = {}
    joined = "\n".join(lines)
    if m := RE_IDENTIFIER_KV.search(joined):
        info["identifier"] = V.parse_identifier(m.group(1))
    elif m := RE_IDENTIFIER_HEX.search(joined):
        info["identifier"] = int(m.group(1), 16)
    if m := RE_PGN_KV.search(joined):
        info["pgn"] = V.parse_pgn(m.group(1))
    if m := RE_CYCLE_KV.search(joined):
        info["cycle_time"] = V.parse_cycle_time(m.group(1) + m.group(2))
    if m := RE_DLC_KV.search(joined):
        info["dlc"] = int(m.group(1))
    if m := RE_PRIO_KV.search(joined):
        info["priority"] = int(m.group(1))
    if m := RE_SA_KV.search(joined):
        info["source_address"] = V.parse_hex_or_int(m.group(1))
    return {k: v for k, v in info.items() if v is not None}


RE_JUNK_TITLE = re.compile(
    r"^(back\s+to\s+overview|page\s+\d+|pagina\s+\d+|seite\s+\d+|\d+\s*/\s*\d+|"
    r"\d+\s+of\s+\d+|table\s+\d+|tabel\s+\d+|continued|vervolg)\b", re.I)


class StyledLine(str):
    """Tekstregel met lettergrootte en vet-informatie."""
    size: float = 0.0
    bold: bool = False


def styled(text: str, size: float, bold: bool) -> StyledLine:
    line = StyledLine(text)
    line.size, line.bold = size, bold
    return line


def _title_from_pending(lines: list) -> str:
    """Kies de titel: de regel met de grootste (vette) letter; bij gelijke
    grootte de laatste. `lines` bevat str of StyledLine."""
    candidates = []
    for order, item in enumerate(lines):
        text, size, bold = str(item), getattr(item, "size", 0.0), getattr(item, "bold", False)
        if _is_title_candidate(text):
            candidates.append((size, bold, order, text))
    if not candidates:
        return ""
    best = max(candidates)
    return re.sub(r"^\d+(\.\d+)*\s+", "", best[3].strip())   # hoofdstuknummer weg


def _is_title_candidate(line: str) -> bool:
    for _ in (0,):
        t = line.strip()
        if len(t) < 3 or len(t) > 120 or RE_JUNK_TITLE.match(t):
            continue
        if not re.search(r"[A-Za-z]{3}", t):
            continue
        if any(r.search(t) for r in (RE_IDENTIFIER_KV, RE_CYCLE_KV, RE_PGN_KV, RE_DLC_KV,
                                     RE_PRIO_KV, RE_SA_KV, RE_IDENTIFIER_HEX)):
            continue
        if any(r.search(t) for r, _, _ in NUMBERING_PATTERNS):
            continue
        if re.match(r"^[\W_]*(pre-?condition|note|opmerking|hinweis)\b", t, re.I):
            continue
        return True
    return False


RE_ACRONYM = re.compile(r"(?:\(\s*([A-Z][A-Z0-9_]{1,11})\s*\)|[-\u2013:]\s*([A-Z][A-Z0-9_]{1,11}))\s*$")


def acronym_from_title(title: str) -> str:
    """'Electronic Engine Controller 1 - EEC1' -> 'EEC1', 'Telltales (BBTT)' -> 'BBTT'."""
    m = RE_ACRONYM.search(title or "")
    if not m:
        return ""
    word = m.group(1) or m.group(2)
    return word if re.search(r"[A-Z]{2}", word) else ""


def _apply_info(msg: Message, info: dict, overwrite: bool = False) -> None:
    for key, value in info.items():
        if value is None:
            continue
        if overwrite or getattr(msg, key) in (None, ""):
            setattr(msg, key, value)
            msg.status[key] = FOUND


def _finish_message_ids(msg: Message) -> None:
    """Vul PGN/prio/SA aan vanuit de identifier."""
    if msg.identifier is None:
        return
    d = decode_identifier(msg.identifier)
    for key in ("priority", "source_address", "data_page"):
        if getattr(msg, key) is None:
            setattr(msg, key, d[key])
            msg.status[key] = COMPUTED
    if msg.pgn is None:
        msg.pgn = d["pgn"]
        msg.status["pgn"] = COMPUTED
    if msg.destination_address is None and d["destination_address"] is not None:
        msg.destination_address = d["destination_address"]


class DocumentParser:
    def __init__(self, doc: Document):
        self.ctx = ParseContext(doc=doc)

    # -- berichten ---------------------------------------------------------

    def _new_message(self, page: int, info: Optional[dict] = None) -> Message:
        doc = self.ctx.doc
        msg = Message(source_doc=doc.name, source_page=page)
        title = _title_from_pending(self.ctx.pending_text)
        if title:
            msg.title = title
            acr = acronym_from_title(title)
            if acr:
                msg.name = acr
                msg.status["name"] = FOUND
        _apply_info(msg, _text_message_info(self.ctx.pending_text))
        if info:
            _apply_info(msg, info, overwrite=True)
        doc.messages.append(msg)
        self.ctx.current = msg
        self.ctx.last_signal = None
        return msg

    def _message_from_row(self, hm: HeaderMap, row: list[str], page: int) -> Optional[Message]:
        info: dict = {}
        name_cell = hm.get(row, "msg_name")
        if name_cell:
            name, dlc = V.split_message_name(name_cell)
            info["name"] = V.short_name(name) if name else ""
            if dlc is not None:
                info["dlc"] = dlc
        ident = V.parse_identifier(hm.get(row, "identifier"))
        if ident is not None:
            info["identifier"] = ident
        pgn = V.parse_pgn(hm.get(row, "pgn"))
        if pgn is not None:
            info["pgn"] = pgn
        cyc = hm.get(row, "cycle") or hm.get(row, "tmax") or hm.get(row, "tmin")
        if (ct := V.parse_cycle_time(cyc)) is not None:
            info["cycle_time"] = ct
        if (p := V.parse_int(hm.get(row, "priority"))) is not None:
            info["priority"] = p
        if (dp := V.parse_int(hm.get(row, "dp"))) is not None:
            info["data_page"] = dp
        if (dlc := V.parse_int(hm.get(row, "dlc"))) is not None:
            info["dlc"] = dlc
        src = hm.get(row, "source")
        if src:
            sa = V.parse_hex_or_int(src) if re.match(r"^(0x)?[0-9A-Fa-f]{1,2}h?$|^\d{1,3}$", src) else None
            if sa is not None and sa <= 0xFF:
                info["source_address"] = sa
            else:
                info["transmitter"] = src
        if (da := V.parse_hex_or_int(hm.get(row, "destination"))) is not None and da <= 0xFF:
            info["destination_address"] = da
        tx = hm.get(row, "tx")
        rx = hm.get(row, "rx")
        if tx:
            if tx.strip().lower() in ("x", "yes", "ja", "1", "✓"):
                info["direction"] = "Tx"
            else:
                info["transmitter"] = tx.strip()
        elif rx and rx.strip().lower() in ("x", "yes", "ja", "1", "✓"):
            info["direction"] = "Rx"
        txrx = hm.get(row, "txrx").strip().lower()
        if txrx.startswith("t") or txrx in ("send", "out"):
            info["direction"] = "Tx"
        elif txrx.startswith("r") or txrx in ("in",):
            info["direction"] = "Rx"
        desc = hm.get(row, "description")
        if desc:
            info["description"] = desc
        if not any(k in info for k in ("identifier", "pgn", "name")):
            return None
        return self._new_message(page, info)

    # -- signalen ------------------------------------------------------------

    def _signal_from_row(self, hm: HeaderMap, row: list[str], page: int) -> Optional[Signal]:
        ctx = self.ctx
        name_raw = hm.get(row, "signal_name")
        desc = hm.get(row, "description")
        if not name_raw and desc and "signal_name" not in hm.columns:
            name_raw = desc
            desc = ""
        pos_text = hm.get(row, "position")
        byte_text = hm.get(row, "byte")
        bit_text = hm.get(row, "bit")
        length_text = hm.get(row, "length")
        state_text = hm.get(row, "state")

        has_position = bool(pos_text or byte_text or bit_text)

        # Statusregel (bv. "Red 0x00") hoort bij het vorige signaal
        if not has_position and not length_text and state_text and ctx.last_signal:
            value = V.parse_int(state_text)
            label = name_raw or desc
            if value is not None and label:
                ctx.last_signal.value_table[value] = label.strip()
            return None

        if not name_raw and not has_position:
            return None
        # Vervolgregel van een omschrijving (geen positie, geen lengte)
        if not has_position and not length_text and ctx.last_signal is not None:
            extra = " ".join(x for x in (name_raw, desc) if x)
            if extra:
                ctx.last_signal.description = (ctx.last_signal.description + " " + extra).strip()
            return None

        name, extra_desc = V.clean_signal_name(name_raw)
        if name and V.SKIP_NAMES.match(name):
            return None

        sig = Signal(source_doc=ctx.doc.name, source_page=page)
        sig.description = " ".join(x for x in (extra_desc, desc) if x).strip()
        full_name = name
        sig.name = V.short_name(full_name) if full_name else ""
        if full_name and sig.name != full_name:
            sig.description = (full_name + (". " + sig.description if sig.description else ""))
        sig.status["name"] = FOUND if sig.name else "missing"

        # SPN
        spn_text = hm.get(row, "spn")
        if spn_text and (m := re.search(r"\d+", spn_text)):
            sig.spn = int(m.group(0))
            sig.status["spn"] = FOUND

        # Positie
        if pos_text:
            sig.raw_position = pos_text
            pos = V.parse_position(pos_text)
            if pos is not None:
                header = hm.position_header
                is_abs = ("bit" in header and "byte" not in header
                          and pos.get("bit") is None and pos["byte"] > 8)
                if is_abs:
                    sig.raw_abs_bit = pos["byte"]
                else:
                    sig.raw_byte = pos["byte"]
                    sig.raw_bit = pos.get("bit")
                    if pos.get("end_byte") is not None and pos.get("end_bit") is None:
                        sig.length_hint = (pos["end_byte"] - pos["byte"] + 1) * 8
                    elif pos.get("end_byte") is not None:
                        sig.length_hint = ((pos["end_byte"] - pos["byte"]) * 8
                                           + pos["end_bit"] - pos["bit"] + 1)
        else:
            sig.raw_position = " / ".join(x for x in (byte_text, bit_text) if x)
            bpos = V.parse_position(byte_text) if byte_text else None
            if bpos:
                sig.raw_byte = bpos["byte"]
                if bpos.get("end_byte") is not None:
                    sig.length_hint = (bpos["end_byte"] - bpos["byte"] + 1) * 8
            if bit_text:
                sig.raw_bit = V.parse_int(bit_text.split("-")[0].strip())

        # Lengte
        length, ok = V.parse_length(length_text)
        if ok:
            sig.length = length
            sig.status["length"] = FOUND

        # Schaal
        res_text = hm.get(row, "resolution")
        if (res := V.parse_float(res_text)) is not None:
            sig.resolution = res
            sig.status["resolution"] = FOUND
            m = re.search(r"([^\d\s.,/][^/]*?)\s*/\s*bit", res_text or "")
            if m:
                sig.unit = m.group(1).strip()
        if (off := V.parse_float(hm.get(row, "offset"))) is not None:
            sig.offset = off
            sig.status["offset"] = FOUND
        mn = V.parse_float(hm.get(row, "min"))
        mx = V.parse_float(hm.get(row, "max"))
        if mn is None and mx is None and hm.get(row, "range"):
            mn, mx = V.parse_range(hm.get(row, "range"))
        if mn is not None:
            sig.minimum = mn
            sig.status["minimum"] = FOUND
        if mx is not None:
            sig.maximum = mx
            sig.status["maximum"] = FOUND

        unit = hm.get(row, "unit").strip()
        if unit and unit not in ("-", "--", "/"):
            sig.unit = unit

        # Zender / ontvanger
        if ctx.current is not None and not ctx.current.direction:
            snd = hm.get(row, "sender").strip().lower()
            rcv = hm.get(row, "receiver").strip().lower()
            if snd in ("x", "✓", "yes", "ja"):
                ctx.current.direction = "Tx"
            elif rcv in ("x", "✓", "yes", "ja"):
                ctx.current.direction = "Rx"

        # Waardetabel uit staat-kolom of omschrijving
        if state_text and "=" in state_text:
            sig.value_table.update(V.parse_value_table(state_text, sig.length))
        if sig.description:
            sig.value_table.update(V.parse_value_table(sig.description, sig.length))
        if not sig.name and sig.spn is None and sig.raw_byte is None and sig.raw_abs_bit is None:
            return None
        return sig

    def _add_signal(self, sig: Signal, page: int) -> None:
        if self.ctx.current is None:
            self._new_message(page)
        self.ctx.current.signals.append(sig)
        self.ctx.last_signal = sig

    # -- blokken -------------------------------------------------------------

    @staticmethod
    def _repair_split_headers(rows: list[list[str]]) -> list[list[str]]:
        """Kopteksten die door een lijn in tweeën zijn geknipt ('Offse' | 't')
        weer samenvoegen, inclusief de kolom eronder."""
        for h in range(min(3, len(rows))):
            if header_map(rows[h]) is None:
                break   # alleen echte kopregels repareren
            j = 0
            while j < len(rows[h]) - 1:
                a, b = rows[h][j], rows[h][j + 1]
                joined = a + b
                if (a and b and classify_header(joined) not in (None, "ignore")
                        and classify_header(a) is None and classify_header(b) is None
                        and not any(r[j] and r[j + 1] for r in rows[h + 1:] if len(r) > j + 1)):
                    for r in rows:
                        if len(r) > j + 1:
                            r[j] = (r[j] + r[j + 1]) if r is rows[h] else (r[j] or r[j + 1])
                            del r[j + 1]
                    continue
                j += 1
        return rows

    def _handle_table(self, block: Block) -> None:
        ctx = self.ctx
        rows = self._repair_split_headers([list(r) for r in block.rows])
        ncols = max(len(r) for r in rows)
        msg_hm: Optional[HeaderMap] = None
        sig_hm: Optional[HeaderMap] = None
        start = 0
        # Maximaal drie kopregels bekijken
        for i in range(min(3, len(rows))):
            hm = header_map(rows[i])
            if hm is None:
                break
            if hm.is_signal and sig_hm is None:
                sig_hm = hm
            elif hm.is_message and msg_hm is None:
                msg_hm = hm
            elif sig_hm is None and msg_hm is None:
                # Kop zonder duidelijk type: combineer met volgende regel
                pass
            start = i + 1

        new_info = _text_message_info(ctx.pending_text)

        continuation = False
        if msg_hm is None and sig_hm is None:
            # Vervolg van een tabel van de vorige pagina?
            remapped = self._remap_columns(rows, block.cols, ctx.last_col_ranges)
            if ctx.last_signal_header and (ncols == ctx.last_table_cols or remapped):
                if remapped and ncols != ctx.last_table_cols:
                    rows = remapped
                sig_hm = ctx.last_signal_header
                msg_hm = ctx.last_message_header if ctx.last_was_mixed else None
                continuation = True
            elif self._try_text_rows(rows, block.page):
                ctx.pending_text = []
                return
            else:
                ctx.pending_text.extend(" ".join(c for c in r if c) for r in rows)
                return
        else:
            ctx.last_table_cols = ncols
            ctx.last_col_ranges = list(block.cols)

        if sig_hm is not None and msg_hm is not None and not continuation:
            # Kolommen die alleen in de berichtkop staan (bv. Description)
            used = set(sig_hm.columns.values())
            for fname, idx in msg_hm.columns.items():
                if idx not in used and fname not in MESSAGE_FIELDS and fname not in sig_hm.columns:
                    sig_hm.columns[fname] = idx
        if sig_hm is not None:
            ctx.last_signal_header = sig_hm
        if msg_hm is not None:
            ctx.last_message_header = msg_hm
        if not continuation:
            ctx.last_was_mixed = msg_hm is not None and sig_hm is not None

        data_rows = rows[start:]

        if msg_hm is not None and sig_hm is None:
            # Pure berichttabel: 1 rij = bericht, meer rijen = overzicht
            created = []
            for row in data_rows:
                if created and self._is_alt_identifier_row(msg_hm, row, created[-1]):
                    continue
                m = self._message_from_row(msg_hm, row, block.page)
                if m is not None:
                    created.append(m)
            if len(created) > 1:
                ctx.current = None  # overzichtstabel, geen context
                for m in created:   # titel boven een overzicht hoort niet bij elk bericht
                    m.title = ""
            ctx.pending_text = []
            return

        # Signaaltabel, mogelijk met berichtregels ertussen
        if msg_hm is None and new_info and (
                ctx.current is None
                or (new_info.get("identifier") not in (None, ctx.current.identifier))
                or (new_info.get("pgn") not in (None, ctx.current.pgn))):
            self._new_message(block.page)
        elif ctx.current is None and msg_hm is None:
            self._new_message(block.page)
        elif (msg_hm is None and not continuation and ctx.current is not None
              and ctx.current.signals and self._starts_at_first_byte(sig_hm, data_rows)
              and _title_from_pending(ctx.pending_text)):
            # Nieuwe signaaltabel met eigen kop die weer bij byte 0/1 begint:
            # hoort bij een nieuw bericht.
            self._new_message(block.page)
        ctx.pending_text = []

        for row in data_rows:
            if msg_hm is not None and self._is_message_row(msg_hm, sig_hm, row):
                self._message_from_row(msg_hm, row, block.page)
                continue
            sig = self._signal_from_row(sig_hm, row, block.page)
            if sig is not None:
                self._add_signal(sig, block.page)

    @staticmethod
    def _remap_columns(rows, cols, ref_cols):
        """Zet kolommen van een vervolgtabel om naar de kolommen van de vorige
        tabel (op basis van horizontale overlap). None als het niet past."""
        if not cols or not ref_cols or len(cols) != len(rows[0]):
            return None
        mapping = []
        for a, b in cols:
            overlaps = [min(b, y) - max(a, x) for x, y in ref_cols]
            k = max(range(len(ref_cols)), key=lambda i: overlaps[i])
            if overlaps[k] <= 0:
                return None
            mapping.append(k)
        out = []
        for r in rows:
            new = [""] * len(ref_cols)
            for i, cell in enumerate(r):
                if cell:
                    k = mapping[i]
                    new[k] = (new[k] + " " + cell).strip() if new[k] else cell
            out.append(new)
        return out

    @staticmethod
    def _is_alt_identifier_row(hm: HeaderMap, row: list[str], prev: Message) -> bool:
        """Regel met alleen een andere identifier (en prio) voor hetzelfde PGN."""
        if hm.get(row, "msg_name").strip() or prev.identifier is None:
            return False
        ident = V.parse_identifier(hm.get(row, "identifier"))
        if ident is None:
            return False
        if decode_identifier(ident)["pgn"] != decode_identifier(prev.identifier)["pgn"]:
            return False
        if ident != prev.identifier and ident not in prev.alt_identifiers:
            prev.alt_identifiers.append(ident)
        return True

    @staticmethod
    def _starts_at_first_byte(hm: HeaderMap, rows: list[list[str]]) -> bool:
        for row in rows:
            text = hm.get(row, "position") or hm.get(row, "byte")
            pos = V.parse_position(text) if text else None
            if pos is not None:
                return pos["byte"] in (0, 1)
        return False

    @staticmethod
    def _is_message_row(msg_hm: HeaderMap, sig_hm: HeaderMap, row: list[str]) -> bool:
        ident = msg_hm.get(row, "identifier")
        if ident and V.parse_identifier(ident) is not None and re.search(r"[0-9A-Fa-f]{6,8}", ident):
            return True
        pgn = msg_hm.get(row, "pgn")
        if pgn and "pgn" not in sig_hm.columns and V.parse_pgn(pgn) is not None:
            return True
        return False

    def _try_text_rows(self, rows: list[list[str]], page: int) -> bool:
        any_found = False
        for row in rows:
            if self._try_text_signal(" ".join(c for c in row if c), page):
                any_found = True
        return any_found

    def _try_text_signal(self, line: str, page: int) -> bool:
        m = RE_TEXT_SIGNAL.match(line.strip())
        if not m:
            return False
        pos_text, ln, unit, name, spn = m.groups()
        sig = Signal(source_doc=self.ctx.doc.name, source_page=page)
        sig.raw_position = pos_text
        pos = V.parse_position(pos_text.replace(" ", ""))
        if pos:
            sig.raw_byte = pos["byte"]
            sig.raw_bit = pos.get("bit")
        n = int(ln) * (8 if unit.lower().startswith("byte") else 1)
        sig.length = n
        sig.status["length"] = FOUND
        sig.name = V.short_name(name)
        if sig.name != V.sanitize_name(name):
            sig.description = name
        sig.status["name"] = FOUND
        sig.spn = int(spn)
        sig.status["spn"] = FOUND
        if self.ctx.current is None or _text_message_info(self.ctx.pending_text):
            self._new_message(page)
            self.ctx.pending_text = []
        self._add_signal(sig, page)
        return True

    def _collect_spn_details(self, blocks: list[Block]) -> None:
        current: Optional[int] = None
        for b in blocks:
            if b.kind != "text":
                continue
            line = b.text
            if m := RE_SPN_HEAD.match(line):
                current = int(m.group(1))
                self.ctx.spn_details.setdefault(current, {})
                continue
            if current is None:
                continue
            d = self.ctx.spn_details[current]
            if (m := RE_RES_KV.search(line)) and "resolution" not in d:
                res = V.parse_float(m.group(1))
                if res is not None:
                    d["resolution"] = res
                    if mu := re.search(r"([^\d\s.,/][^/,]*?)\s*/\s*bit", m.group(1)):
                        d["unit"] = mu.group(1).strip()
                    if mo := RE_OFFSET_INLINE.search(m.group(1)):
                        d["offset"] = V.parse_float(mo.group(1))
            if (m := RE_OFFSET_KV.search(line)) and "offset" not in d:
                d["offset"] = V.parse_float(m.group(1))
            if (m := RE_RANGE_KV.search(line)) and "minimum" not in d:
                mn, mx = V.parse_range(m.group(1))
                if mn is not None and mx is not None:
                    d["minimum"], d["maximum"] = mn, mx
            if (m := RE_LEN_KV.search(line)) and "length" not in d:
                n = int(m.group(1))
                d["length"] = n * 8 if m.group(2).lower().startswith("byte") else n

    def _apply_spn_details(self) -> None:
        for msg in self.ctx.doc.messages:
            for sig in msg.signals:
                if sig.spn is None or sig.spn not in self.ctx.spn_details:
                    continue
                for key, value in self.ctx.spn_details[sig.spn].items():
                    if value is not None and getattr(sig, key) in (None, ""):
                        setattr(sig, key, value)
                        sig.status[key] = FOUND

    def parse(self, blocks: list[Block]) -> Document:
        doc = self.ctx.doc
        # Byte/bit-telling uit tekst (voorin het document)
        text_lines = [b.text for b in blocks if b.kind == "text"]
        found, evidence = detect_numbering_from_text(text_lines)
        doc.numbering_evidence = evidence
        self._text_numbering = found

        for block in blocks:
            if block.kind == "text":
                if self._try_text_signal(block.text, block.page):
                    continue
                self.ctx.pending_text.append(styled(block.text, block.size, block.bold))
                # Te veel losse tekst: houd alleen de laatste regels
                if len(self.ctx.pending_text) > 40:
                    self.ctx.pending_text = self.ctx.pending_text[-40:]
            else:
                self._handle_table(block)

        self._collect_spn_details(blocks)
        self._apply_spn_details()

        # Lege berichten zonder identificatie weggooien
        doc.messages = [m for m in doc.messages
                        if m.signals or m.identifier is not None or m.pgn is not None]
        merge_same_messages(doc)
        for msg in doc.messages:
            _finish_message_ids(msg)
        return doc


def merge_same_messages(doc: Document) -> None:
    """Berichten met dezelfde identifier binnen één document samenvoegen
    (bv. overzichtstabel + detailtabel)."""
    by_key: dict = {}
    result: list[Message] = []
    for msg in doc.messages:
        key = msg.identifier if msg.identifier is not None else (
            ("PGN", msg.pgn) if msg.pgn is not None and not msg.signals else None)
        if key is None or key not in by_key:
            if key is not None:
                by_key[key] = msg
            result.append(msg)
            continue
        target = by_key[key]
        if msg.signals and not target.signals:
            # Detailbericht gaat voor op de regel uit het overzicht
            result[result.index(target)] = msg
            by_key[key] = msg
            target, msg = msg, target
        for ident in msg.alt_identifiers:
            if ident not in target.alt_identifiers and ident != target.identifier:
                target.alt_identifiers.append(ident)
        for attr in ("name", "title", "pgn", "priority", "source_address", "dlc",
                     "cycle_time", "direction", "transmitter", "description",
                     "data_page", "destination_address"):
            if getattr(target, attr) in (None, "") and getattr(msg, attr) not in (None, ""):
                setattr(target, attr, getattr(msg, attr))
                if attr in msg.status:
                    target.status[attr] = msg.status[attr]
        target.signals.extend(msg.signals)
    # Overzichtsregels met een alternatieve identifier (zelfde naam/PGN,
    # andere prioriteit) opnemen in het detailbericht.
    final: list[Message] = []
    with_signals = [m for m in result if m.signals and m.identifier is not None]
    for msg in result:
        if not msg.signals and msg.identifier is not None:
            pgn = decode_identifier(msg.identifier)["pgn"]
            match = next((t for t in with_signals
                          if msg.identifier in t.alt_identifiers
                          or (t.name and t.name == msg.name
                              and decode_identifier(t.identifier)["pgn"] == pgn)), None)
            if match is not None:
                if msg.identifier not in match.alt_identifiers and msg.identifier != match.identifier:
                    match.alt_identifiers.append(msg.identifier)
                if not match.description and msg.description:
                    match.description = msg.description
                continue
        final.append(msg)
    doc.messages = final


def text_numbering(parser: DocumentParser) -> dict[str, int]:
    return getattr(parser, "_text_numbering", {})
