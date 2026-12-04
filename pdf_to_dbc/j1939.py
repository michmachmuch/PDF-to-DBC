"""J1939 hulpfuncties: identifier opbouwen/ontleden."""

from __future__ import annotations

from typing import Optional


def decode_identifier(can_id: int) -> dict:
    """Ontleed een 29-bit J1939 identifier."""
    priority = (can_id >> 26) & 0x7
    edp = (can_id >> 25) & 0x1
    dp = (can_id >> 24) & 0x1
    pf = (can_id >> 16) & 0xFF
    ps = (can_id >> 8) & 0xFF
    sa = can_id & 0xFF
    if pf < 240:  # PDU1: PS is destination address, hoort niet bij PGN
        pgn = (edp << 17) | (dp << 16) | (pf << 8)
        da = ps
    else:         # PDU2: PS is group extension
        pgn = (edp << 17) | (dp << 16) | (pf << 8) | ps
        da = None
    return {
        "priority": priority,
        "pgn": pgn,
        "source_address": sa,
        "destination_address": da,
        "data_page": dp,
        "pdu_format": pf,
    }


def encode_identifier(pgn: int, priority: int = 6, source_address: int = 0xFE,
                      destination_address: Optional[int] = None) -> int:
    pf = (pgn >> 8) & 0xFF
    if pf < 240:
        ps = destination_address if destination_address is not None else 0xFF
        pgn = (pgn & 0x3FF00) | ps
    return ((priority & 0x7) << 26) | ((pgn & 0x3FFFF) << 8) | (source_address & 0xFF)


def pgn_from_identifier(can_id: int) -> int:
    return decode_identifier(can_id)["pgn"]


def pgn_matches(identifier: int, pgn: int) -> bool:
    """Vergelijk PGN uit identifier met opgegeven PGN (ook PDU1 met DA erin)."""
    got = pgn_from_identifier(identifier)
    if got == pgn:
        return True
    # Sommige documenten noemen bij PDU1 de PGN inclusief DA-byte
    pf = (pgn >> 8) & 0xFF
    return pf < 240 and (pgn & 0x3FF00) == got
