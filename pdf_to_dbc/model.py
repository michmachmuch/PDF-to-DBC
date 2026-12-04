"""Datamodel voor berichten (PGN's) en signalen (SPN's).

Alle velden worden zowel als "ruwe" tekst uit de PDF bewaard als in
genormaliseerde vorm. De genormaliseerde velden zijn wat in de DBC komt
en wat de gebruiker in de correctie-popup aanpast.
"""

from __future__ import annotations

import itertools
from dataclasses import asdict, dataclass, field
from typing import Optional

_ids = itertools.count(1)


def new_id() -> int:
    return next(_ids)


def bump_id_counter(minimum: int) -> None:
    """Zorgt dat nieuwe id's niet botsen na het laden van een project."""
    global _ids
    current = next(_ids)
    _ids = itertools.count(max(current, minimum + 1))


# Status van een veld: hoe is de waarde tot stand gekomen?
FOUND = "found"          # letterlijk in de PDF gevonden
COMPUTED = "computed"    # berekend (bv. startbit, min/max uit lengte)
DEFAULT = "default"      # standaardwaarde ingevuld (offset 0, resolutie 1)
MISSING = "missing"      # ontbreekt en kon niet bepaald worden
EDITED = "edited"        # handmatig door gebruiker aangepast


@dataclass
class Signal:
    name: str = ""
    spn: Optional[int] = None
    # Positie zoals in de PDF (ruw), plus genormaliseerd 0..7
    raw_position: str = ""
    raw_byte: Optional[int] = None         # byte zoals in de PDF (0- of 1-telling)
    raw_bit: Optional[int] = None          # bit zoals in de PDF (0- of 1-telling)
    raw_abs_bit: Optional[int] = None      # absolute startbit uit PDF (indien zo vermeld)
    length_hint: Optional[int] = None      # lengte afgeleid uit bytebereik, bv. "2-3"
    start_byte: Optional[int] = None      # 0-gebaseerd
    start_bit_in_byte: Optional[int] = None  # 0-gebaseerd
    start_bit: Optional[int] = None       # byte*8 + bit (Intel / little endian)
    length: Optional[int] = None
    resolution: Optional[float] = None
    offset: Optional[float] = None
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    unit: str = ""
    description: str = ""
    receivers: list[str] = field(default_factory=list)
    value_table: dict[int, str] = field(default_factory=dict)
    is_signed: bool = False
    # Herkomst
    source_doc: str = ""
    source_page: Optional[int] = None
    # Veldstatus, bv. {"offset": "default", "length": "missing"}
    status: dict[str, str] = field(default_factory=dict)
    # Merge-informatie
    merged_from: list[str] = field(default_factory=list)
    id: int = field(default_factory=new_id)

    def duplicate_key(self, pgn: Optional[int]):
        """Sleutel waarmee dubbele signalen herkend worden.

        Met SPN: het SPN-nummer. Zonder SPN: zelfde PGN + startbit + lengte.
        """
        if self.spn is not None:
            return ("SPN", self.spn)
        if pgn is None or self.start_bit is None or self.length is None:
            return None
        return ("POS", pgn, self.start_bit, self.length)


@dataclass
class Message:
    name: str = ""
    title: str = ""
    identifier: Optional[int] = None   # 29-bit CAN-identifier
    alt_identifiers: list[int] = field(default_factory=list)  # zelfde PGN, andere prio
    pgn: Optional[int] = None
    priority: Optional[int] = None
    source_address: Optional[int] = None
    destination_address: Optional[int] = None
    data_page: Optional[int] = None
    dlc: Optional[int] = None
    cycle_time: Optional[int] = None   # ms
    direction: str = ""                # "Tx", "Rx" of ""
    transmitter: str = ""              # naam zoals in PDF (bv. "vehicle")
    description: str = ""
    signals: list[Signal] = field(default_factory=list)
    source_doc: str = ""
    source_page: Optional[int] = None
    status: dict[str, str] = field(default_factory=dict)
    id: int = field(default_factory=new_id)

    @property
    def can_id(self) -> Optional[int]:
        return self.identifier


@dataclass
class Document:
    path: str
    name: str
    # Byte/bit-telling: 0 of 1 voor bytes en bits apart
    byte_base: int = 1
    bit_base: int = 1
    numbering_source: str = "standaard"   # "tekst", "data", "standaard", "handmatig"
    numbering_evidence: str = ""
    text_numbering: dict = field(default_factory=dict)
    messages: list[Message] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def message_to_dict(m: Message) -> dict:
    return asdict(m)


def signal_from_dict(d: dict) -> Signal:
    d = dict(d)
    d["value_table"] = {int(k): v for k, v in d.get("value_table", {}).items()}
    return Signal(**d)


def message_from_dict(d: dict) -> Message:
    d = dict(d)
    d["signals"] = [signal_from_dict(s) for s in d.get("signals", [])]
    return Message(**d)


def document_from_dict(d: dict) -> Document:
    d = dict(d)
    d["messages"] = [message_from_dict(m) for m in d.get("messages", [])]
    return Document(**d)
