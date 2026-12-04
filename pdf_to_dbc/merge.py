"""Dubbele SPN's (of signalen op dezelfde plek) over documenten heen vinden
en volgens de keuzes van de gebruiker samenvoegen.

Per groep dubbele signalen krijgt elke regel een actie:
* LEAD   ("Leidend")       - deze regel blijft staan en ontvangt de samenvoeging
* MERGE  ("Samenvoegen")   - wordt in de leidende regel opgenomen en verdwijnt
* KEEP   ("Niet wijzigen") - blijft ongewijzigd en apart staan
Daarnaast kan per veld gekozen worden van welke regel de waarde komt.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Optional

from .model import COMPUTED, DEFAULT, EDITED, FOUND, MISSING, Document, Message, Signal

LEAD = "lead"
MERGE = "merge"
KEEP = "keep"
ACTION_LABELS = {LEAD: "Leidend", MERGE: "Samenvoegen", KEEP: "Niet wijzigen"}

COMPARE_FIELDS = ["name", "spn", "start_bit", "length", "resolution", "offset",
                  "minimum", "maximum", "unit"]
WEAK_STATES = (None, MISSING, DEFAULT, COMPUTED)


@dataclass
class Member:
    doc: Document
    msg: Message
    sig: Signal

    @property
    def label(self) -> str:
        return f"{self.doc.name} / {self.msg.name}"


@dataclass
class DuplicateGroup:
    key: str
    members: list[Member] = field(default_factory=list)

    def conflicts(self) -> list[str]:
        out = []
        for f in COMPARE_FIELDS:
            vals = {_cmp(getattr(m.sig, f)) for m in self.members}
            if len(vals) > 1:
                out.append(f)
        if len({m.msg.pgn for m in self.members}) > 1:
            out.append("pgn")
        if len({m.msg.source_address for m in self.members}) > 1:
            out.append("source_address")
        return out

    @property
    def same_pgn(self) -> bool:
        return len({m.msg.pgn for m in self.members}) == 1

    @property
    def same_message(self) -> bool:
        """Zelfde PGN én zelfde bron-adres: hetzelfde bericht op de bus."""
        return len({(m.msg.pgn, m.msg.source_address) for m in self.members}) == 1

    @property
    def documents(self) -> set[str]:
        return {m.doc.name for m in self.members}


def _cmp(value):
    if isinstance(value, float):
        return round(value, 9)
    if isinstance(value, str):
        return value.strip().lower()
    return value


def key_to_str(key) -> str:
    if key[0] == "SPN":
        return f"SPN:{key[1]}"
    return f"POS:{key[1]}:{key[2]}:{key[3]}"


def find_duplicate_groups(documents: list[Document]) -> list[DuplicateGroup]:
    groups: dict[str, DuplicateGroup] = {}
    for doc in documents:
        for msg in doc.messages:
            for sig in msg.signals:
                key = sig.duplicate_key(msg.pgn)
                if key is None:
                    continue
                k = key_to_str(key)
                groups.setdefault(k, DuplicateGroup(k)).members.append(Member(doc, msg, sig))
    # Alleen dubbelen die over verschillende documenten verdeeld zijn; binnen
    # één document komt dezelfde SPN vaak terecht in meerdere berichten voor.
    return [g for g in groups.values() if len(g.members) > 1 and len(g.documents) > 1]


def default_decision(group: DuplicateGroup) -> dict[int, str]:
    """Standaard: zelfde bericht (PGN + bron-adres) -> eerste leidend, rest
    samenvoegen. Anders alles ongewijzigd laten (anders verdwijnt het
    signaal uit een bericht dat het wel bevat)."""
    first = group.members[0]
    key = (first.msg.pgn, first.msg.source_address)
    out = {m.sig.id: (MERGE if (m.msg.pgn, m.msg.source_address) == key else KEEP)
           for m in group.members}
    if any(a == MERGE for sid, a in out.items() if sid != first.sig.id):
        out[first.sig.id] = LEAD
    else:
        out = {m.sig.id: KEEP for m in group.members}
    return out


def decision_for(group: DuplicateGroup, decisions: dict[str, dict[int, str]]) -> dict[int, str]:
    stored = decisions.get(group.key)
    ids = {m.sig.id for m in group.members}
    if stored and set(stored) == ids:
        return stored
    base = default_decision(group)
    if stored:
        for sid, action in stored.items():
            if sid in base:
                base[sid] = action
    return _fix_single_lead(group, base)


def _fix_single_lead(group: DuplicateGroup, decision: dict[int, str]) -> dict[int, str]:
    leads = [m.sig.id for m in group.members if decision.get(m.sig.id) == LEAD]
    merges = [m.sig.id for m in group.members if decision.get(m.sig.id) == MERGE]
    if merges and not leads:
        decision[merges[0]] = LEAD
    elif len(leads) > 1:
        for sid in leads[1:]:
            decision[sid] = MERGE
    return decision


def merged_signal(group: DuplicateGroup, decision: dict[int, str],
                  field_choices: Optional[dict[str, int]] = None) -> Optional[Signal]:
    """Bereken het resultaat van de samenvoeging (zonder iets te wijzigen)."""
    field_choices = field_choices or {}
    lead = next((m for m in group.members if decision.get(m.sig.id) == LEAD), None)
    if lead is None:
        return None
    others = [m for m in group.members if decision.get(m.sig.id) == MERGE]
    result = copy.deepcopy(lead.sig)
    by_id = {m.sig.id: m for m in group.members}
    for f in COMPARE_FIELDS:
        chosen = field_choices.get(f)
        if chosen in by_id and (chosen == lead.sig.id or decision.get(chosen) == MERGE):
            src = by_id[chosen].sig
            setattr(result, f, getattr(src, f))
            result.status[f] = EDITED if chosen != lead.sig.id else src.status.get(f, FOUND)
            continue
        if result.status.get(f) in WEAK_STATES or getattr(result, f) in (None, ""):
            for m in others:
                if m.sig.status.get(f) in (FOUND, EDITED) and getattr(m.sig, f) not in (None, ""):
                    setattr(result, f, getattr(m.sig, f))
                    result.status[f] = m.sig.status[f]
                    break
    if result.start_bit is not None:
        result.start_byte, result.start_bit_in_byte = divmod(result.start_bit, 8)
    for m in others:
        for k, v in m.sig.value_table.items():
            result.value_table.setdefault(k, v)
        if not result.description and m.sig.description:
            result.description = m.sig.description
        for r in m.sig.receivers:
            if r not in result.receivers:
                result.receivers.append(r)
    result.merged_from = sorted({lead.doc.name, *(m.doc.name for m in others)})
    return result


@dataclass
class CombinedResult:
    messages: list[Message]
    warnings: list[str]


def build_combined(documents: list[Document], decisions: dict[str, dict[int, str]],
                   field_choices: dict[str, dict[str, int]]) -> CombinedResult:
    """Pas de samenvoeg-keuzes toe en bundel alles tot één lijst berichten."""
    warnings: list[str] = []
    groups = find_duplicate_groups(documents)
    replace: dict[int, Signal] = {}   # signal id -> nieuw signaal
    remove: set[int] = set()
    for g in groups:
        dec = decision_for(g, decisions)
        res = merged_signal(g, dec, field_choices.get(g.key))
        if res is None:
            continue
        lead_id = next(sid for sid, a in dec.items() if a == LEAD)
        replace[lead_id] = res
        remove.update(sid for sid, a in dec.items() if a == MERGE)

    combined: dict = {}
    order: list = []
    for doc in documents:
        for msg in doc.messages:
            new_signals = []
            for s in msg.signals:
                if s.id in remove:
                    continue
                new_signals.append(copy.deepcopy(replace.get(s.id, s)))
            key = msg.identifier if msg.identifier is not None else ("doc", doc.name, msg.id)
            if key not in combined:
                m2 = copy.deepcopy(msg)
                m2.signals = new_signals
                combined[key] = m2
                order.append(key)
                continue
            target = combined[key]
            for attr in ("name", "title", "dlc", "cycle_time", "direction", "transmitter",
                         "description"):
                a, b = getattr(target, attr), getattr(msg, attr)
                if a in (None, "") and b not in (None, ""):
                    setattr(target, attr, b)
                elif (b not in (None, "") and a != b and attr in ("dlc", "cycle_time")
                      and msg.status.get(attr) in (FOUND, EDITED)
                      and target.status.get(attr) in (FOUND, EDITED)):
                    warnings.append(
                        f"Bericht 0x{msg.identifier:08X}: {attr} verschilt "
                        f"({a} in {target.source_doc}, {b} in {doc.name}); {a} gebruikt")
            if doc.name not in target.source_doc.split(", "):
                target.source_doc += ", " + doc.name
            target.signals.extend(new_signals)
    messages = [combined[k] for k in order]
    _unique_names(messages)
    return CombinedResult(messages, warnings)


def _unique_names(messages: list[Message]) -> None:
    seen_msg: dict[str, int] = {}
    for m in messages:
        base = m.name or "MSG"
        n = seen_msg.get(base, 0)
        seen_msg[base] = n + 1
        if n:
            m.name = f"{base[:29]}_{n + 1}"
        seen_sig: dict[str, int] = {}
        for s in m.signals:
            base_s = s.name or (f"SPN{s.spn}" if s.spn is not None else "Signal")
            k = seen_sig.get(base_s, 0)
            seen_sig[base_s] = k + 1
            s.name = base_s if not k else f"{base_s[:29]}_{k + 1}"
