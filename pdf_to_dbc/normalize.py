"""Normaliseren: byte/bit-telling, startbit, standaardwaarden, min/max en
het verzamelen van ontbrekende informatie.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .j1939 import decode_identifier, encode_identifier, pgn_matches
from .model import (COMPUTED, DEFAULT, EDITED, FOUND, MISSING, Document, Message,
                    Signal)

ACCEPTED = "accepted"
USER_STATES = (EDITED, ACCEPTED)

# ------------------------------------------------------------ byte/bit-telling


def _decide_axis(values_hard0: bool, values_hard1: bool, soft0: int, soft1: int):
    if values_hard0 and not values_hard1:
        return 0, "data"
    if values_hard1 and not values_hard0:
        return 1, "data"
    if values_hard0 and values_hard1:
        return None, "conflict"
    if soft0 > soft1:
        return 0, "data"
    if soft1 > soft0:
        return 1, "data"
    return None, ""


def data_numbering_evidence(doc: Document) -> dict:
    """Bepaal uit de waarden zelf of er vanaf 0 of 1 geteld wordt.

    Harde aanwijzingen: byte/bit 0 bestaat alleen bij 0-telling, byte/bit 8
    alleen bij 1-telling. Zachte aanwijzingen: uitlijning van 2- en 4-bit
    velden (J1939 lijnt deze uit op 1,3,5,7 resp. 1,5 bij 1-telling) en of
    een signaal binnen de byte/het bericht past.
    """
    byte0 = byte8 = bit0 = bit8 = False
    soft_bit0 = soft_bit1 = soft_byte0 = soft_byte1 = 0
    for msg in doc.messages:
        for s in msg.signals:
            if s.raw_byte is not None:
                if s.raw_byte == 0:
                    byte0 = True
                if s.raw_byte >= 8:
                    byte8 = True
                if s.length_hint:
                    end = s.raw_byte + s.length_hint // 8 - 1
                    if end >= 8:
                        byte8 = True
            if s.raw_bit is not None:
                if s.raw_bit == 0:
                    bit0 = True
                if s.raw_bit >= 8:
                    bit8 = True
                n = s.length
                if n and n < 8:
                    if s.raw_bit + n > 8:        # past niet bij 0-telling
                        soft_bit1 += 2
                    if s.raw_bit - 1 + n > 8:    # past niet bij 1-telling
                        soft_bit0 += 2
                    if n in (2, 4):
                        if s.raw_bit % n == 0:
                            soft_bit0 += 1
                        elif s.raw_bit % n == 1:
                            soft_bit1 += 1
            if s.raw_byte is not None and s.length:
                bit0b = (s.raw_bit or 0)
                end_bit_0 = s.raw_byte * 8 + bit0b + s.length  # bij 0-telling
                if end_bit_0 > 64 and s.raw_byte >= 1:
                    soft_byte1 += 2
    return {
        "byte": _decide_axis(byte0, byte8, soft_byte0, soft_byte1),
        "bit": _decide_axis(bit0, bit8, soft_bit0, soft_bit1),
    }


def determine_numbering(doc: Document, text_found: dict[str, int]) -> None:
    if doc.numbering_source == "handmatig":
        return
    data = data_numbering_evidence(doc)
    result: dict[str, int] = {}
    sources: dict[str, str] = {}
    notes: list[str] = []
    for axis in ("byte", "bit"):
        data_base, data_src = data[axis]
        if data_src == "conflict":
            notes.append(f"{axis}: zowel 0 als 8 gevonden in de data")
        if axis in text_found:
            result[axis] = text_found[axis]
            sources[axis] = "tekst"
            if data_base is not None and data_base != text_found[axis] and data_src == "data":
                hard = data_numbering_hard(doc, axis)
                if hard is not None:
                    result[axis] = hard
                    sources[axis] = "data"
                    notes.append(f"{axis}: tekst zegt {text_found[axis]}-telling, "
                                 f"maar de data bewijst {hard}-telling")
        elif data_base is not None:
            result[axis] = data_base
            sources[axis] = "data"
    # Ontbrekende as: tekstregel geldt voor beide, anders 1-8
    for axis, other in (("byte", "bit"), ("bit", "byte")):
        if axis not in result:
            if sources.get(other) == "tekst":
                result[axis] = result[other]
                sources[axis] = "tekst"
            else:
                result[axis] = 1
                sources[axis] = "standaard"
    doc.byte_base = result["byte"]
    doc.bit_base = result["bit"]
    if sources["byte"] == sources["bit"]:
        doc.numbering_source = sources["byte"]
    else:
        doc.numbering_source = f"byte: {sources['byte']}, bit: {sources['bit']}"
    if notes:
        doc.warnings.extend(notes)
        doc.numbering_evidence = "; ".join(filter(None, [doc.numbering_evidence] + notes))


def data_numbering_hard(doc: Document, axis: str) -> Optional[int]:
    zero = eight = False
    for msg in doc.messages:
        for s in msg.signals:
            v = s.raw_byte if axis == "byte" else s.raw_bit
            if v is None:
                continue
            zero |= v == 0
            eight |= v >= 8
    if zero and not eight:
        return 0
    if eight and not zero:
        return 1
    return None


# ------------------------------------------------------------- normaliseren


def compute_signal(sig: Signal, byte_base: int, bit_base: int) -> None:
    """(Her)bereken afgeleide velden. Handmatig aangepaste velden blijven."""
    st = sig.status
    # Startpositie
    if st.get("start_bit") != EDITED:
        if sig.raw_abs_bit is not None:
            sig.start_bit = sig.raw_abs_bit
            sig.start_byte, sig.start_bit_in_byte = divmod(sig.start_bit, 8)
            st["start_bit"] = FOUND
        elif sig.raw_byte is not None:
            sig.start_byte = sig.raw_byte - byte_base
            if sig.raw_bit is not None:
                sig.start_bit_in_byte = sig.raw_bit - bit_base
                st["start_bit"] = FOUND   # byte en bit staan in de PDF
            else:
                sig.start_bit_in_byte = 0
                st["start_bit"] = COMPUTED
            if sig.start_byte < 0 or not (0 <= sig.start_bit_in_byte <= 7):
                sig.start_bit = None
                st["start_bit"] = MISSING
            else:
                sig.start_bit = sig.start_byte * 8 + sig.start_bit_in_byte
        else:
            sig.start_bit = None
            sig.start_byte = sig.start_bit_in_byte = None
            st["start_bit"] = MISSING
    elif sig.start_bit is not None:
        sig.start_byte, sig.start_bit_in_byte = divmod(sig.start_bit, 8)

    # Lengte
    if sig.length is None or st.get("length") in (COMPUTED, MISSING):
        if sig.length_hint:
            sig.length = sig.length_hint
            st["length"] = COMPUTED
        elif st.get("length") != EDITED:
            sig.length = None
            st["length"] = MISSING

    # Resolutie en offset
    if sig.resolution is None or st.get("resolution") == DEFAULT:
        sig.resolution = 1.0
        st["resolution"] = DEFAULT
    if sig.offset is None or st.get("offset") == DEFAULT:
        sig.offset = 0.0
        st["offset"] = DEFAULT

    # Min/max: min = offset, max = 2^lengte * resolutie + offset
    for key in ("minimum", "maximum"):
        if getattr(sig, key) is None or st.get(key) in (COMPUTED, MISSING):
            if sig.length:
                if key == "minimum":
                    value = sig.offset
                else:
                    value = (2 ** sig.length) * sig.resolution + sig.offset
                setattr(sig, key, _round(value))
                st[key] = COMPUTED
            else:
                setattr(sig, key, None)
                st[key] = MISSING

    if not sig.name:
        st["name"] = MISSING
    elif st.get("name") == MISSING:
        st["name"] = FOUND


def _round(value: float) -> float:
    return float(f"{value:.10g}")


def compute_message(msg: Message) -> None:
    st = msg.status
    if msg.identifier is not None and st.get("identifier") not in (COMPUTED, DEFAULT):
        d = decode_identifier(msg.identifier)
        for key in ("priority", "source_address"):
            if getattr(msg, key) is None or st.get(key) in (COMPUTED, DEFAULT):
                setattr(msg, key, d[key])
                st[key] = COMPUTED
        if msg.pgn is None or st.get("pgn") in (COMPUTED, MISSING):
            msg.pgn = d["pgn"]
            st["pgn"] = COMPUTED
        st.setdefault("identifier", FOUND)
    elif msg.pgn is not None:
        # Identifier opbouwen uit PGN + prioriteit + bron-adres
        if msg.priority is None or st.get("priority") == DEFAULT:
            msg.priority = 6
            st["priority"] = DEFAULT
        if msg.source_address is None or st.get("source_address") == DEFAULT:
            msg.source_address = 0xFE
            st["source_address"] = DEFAULT
        msg.identifier = encode_identifier(msg.pgn, msg.priority, msg.source_address,
                                           msg.destination_address)
        st["identifier"] = COMPUTED
    else:
        st["identifier"] = MISSING
        st["pgn"] = MISSING

    if msg.dlc is None or st.get("dlc") == DEFAULT:
        msg.dlc = 8
        st["dlc"] = DEFAULT
    if msg.cycle_time is None:
        st["cycle_time"] = MISSING
    if not msg.name:
        if msg.title:
            from .values import short_name
            msg.name = short_name(msg.title)
        elif msg.pgn is not None:
            msg.name = f"PGN_{msg.pgn:05X}"
        elif msg.identifier is not None:
            msg.name = f"MSG_{msg.identifier:08X}"
        if msg.name:
            st["name"] = COMPUTED
        else:
            st["name"] = MISSING


def normalize_document(doc: Document) -> None:
    for msg in doc.messages:
        compute_message(msg)
        for sig in msg.signals:
            compute_signal(sig, doc.byte_base, doc.bit_base)


# ------------------------------------------------------------- problemen

FIELD_LABELS = {
    "name": "Naam", "spn": "SPN", "start_bit": "Startbit", "length": "Lengte",
    "resolution": "Resolutie", "offset": "Offset", "minimum": "Min",
    "maximum": "Max", "unit": "Eenheid", "identifier": "Identifier", "pgn": "PGN",
    "priority": "Prioriteit", "source_address": "Bron-adres", "dlc": "DLC",
    "cycle_time": "Cyclustijd",
}


@dataclass
class Problem:
    level: str      # "fout", "standaard", "berekend", "waarschuwing"
    field: str
    text: str


def signal_problems(sig: Signal, msg: Optional[Message] = None) -> list[Problem]:
    out: list[Problem] = []
    for key in ("name", "start_bit", "length"):
        if sig.status.get(key) == MISSING:
            out.append(Problem("fout", key, f"{FIELD_LABELS[key]} ontbreekt"))
    for key in ("resolution", "offset"):
        if sig.status.get(key) == DEFAULT:
            val = "1" if key == "resolution" else "0"
            out.append(Problem("standaard", key,
                               f"{FIELD_LABELS[key]} niet gevonden, op {val} gezet"))
    for key in ("minimum", "maximum"):
        if sig.status.get(key) == COMPUTED:
            out.append(Problem("berekend", key,
                               f"{FIELD_LABELS[key]} niet gevonden, berekend uit lengte"))
        elif sig.status.get(key) == MISSING:
            out.append(Problem("fout", key, f"{FIELD_LABELS[key]} ontbreekt"))
    if sig.spn is None:
        out.append(Problem("waarschuwing", "spn", "Geen SPN gevonden"))
    if sig.start_bit is not None and sig.length:
        dlc = msg.dlc if msg and msg.dlc else 8
        if sig.start_bit + sig.length > dlc * 8:
            out.append(Problem("fout", "start_bit",
                               f"Signaal valt buiten het bericht ({dlc} bytes)"))
    if sig.status.get("start_bit") == COMPUTED and sig.raw_bit is None and sig.raw_byte is not None:
        out.append(Problem("berekend", "start_bit", "Geen bitpositie, bit 0 aangenomen"))
    return out


def message_problems(msg: Message) -> list[Problem]:
    out: list[Problem] = []
    if msg.status.get("identifier") == MISSING:
        out.append(Problem("fout", "identifier", "Identifier en PGN ontbreken"))
    elif msg.status.get("identifier") == COMPUTED:
        out.append(Problem("berekend", "identifier", "Identifier opgebouwd uit PGN/prio/bron"))
    for key in ("priority", "source_address", "dlc"):
        if msg.status.get(key) == DEFAULT:
            out.append(Problem("standaard", key,
                               f"{FIELD_LABELS[key]} niet gevonden, standaardwaarde gebruikt"))
    if msg.status.get("cycle_time") == MISSING:
        out.append(Problem("waarschuwing", "cycle_time", "Cyclustijd niet gevonden"))
    if msg.status.get("name") in (MISSING, COMPUTED):
        out.append(Problem("waarschuwing", "name", "Berichtnaam niet gevonden"))
    if (msg.identifier is not None and msg.pgn is not None
            and msg.status.get("pgn") == FOUND and msg.status.get("identifier") == FOUND
            and not pgn_matches(msg.identifier, msg.pgn)):
        out.append(Problem("fout", "pgn",
                           f"PGN 0x{msg.pgn:X} past niet bij identifier 0x{msg.identifier:08X}"))
    # Overlappende signalen
    used: dict[int, str] = {}
    for s in msg.signals:
        if s.start_bit is None or not s.length:
            continue
        for b in range(s.start_bit, s.start_bit + s.length):
            if b in used and used[b] != s.name:
                out.append(Problem("waarschuwing", "signals",
                                   f"{s.name} overlapt met {used[b]}"))
                break
            used[b] = s.name
    return out


def is_open(problem: Problem, obj) -> bool:
    """Is een probleem nog niet door de gebruiker afgehandeld?"""
    return obj.status.get(problem.field) not in USER_STATES
