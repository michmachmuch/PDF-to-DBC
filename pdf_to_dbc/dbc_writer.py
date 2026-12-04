"""Schrijft een J1939 DBC-bestand (Vector-formaat)."""

from __future__ import annotations

from typing import Optional

from .model import Message, Signal
from .values import MAX_NAME_LENGTH, sanitize_name

NO_NODE = "Vector__XXX"

NS_BLOCK = """NS_ :
\tNS_DESC_
\tCM_
\tBA_DEF_
\tBA_
\tVAL_
\tCAT_DEF_
\tCAT_
\tFILTER
\tBA_DEF_DEF_
\tEV_DATA_
\tENVVAR_DATA_
\tSGTYPE_
\tSGTYPE_VAL_
\tBA_DEF_SGTYPE_
\tBA_SGTYPE_
\tSIG_TYPE_REF_
\tVAL_TABLE_
\tSIG_GROUP_
\tSIG_VALTYPE_
\tSIGTYPE_VALTYPE_
\tBO_TX_BU_
\tBA_DEF_REL_
\tBA_REL_
\tBA_DEF_DEF_REL_
\tBU_SG_REL_
\tBU_EV_REL_
\tBU_BO_REL_
\tSG_MUL_VAL_
"""


def node_name(sa: Optional[int]) -> str:
    if sa is None:
        return NO_NODE
    return f"SA_0x{sa:02X}"


def _num(value: Optional[float]) -> str:
    if value is None:
        return "0"
    text = f"{value:.15g}"
    if "e" in text:
        text = f"{value:.15f}".rstrip("0").rstrip(".")
    return text


def _str(text: str) -> str:
    return " ".join((text or "").replace('"', "'").replace("\\", "/").split())


def _dbc_name(name: str, fallback: str) -> tuple[str, str]:
    """Geeft (korte naam, lange naam of '')."""
    clean = sanitize_name(name) or fallback
    if len(clean) <= MAX_NAME_LENGTH:
        return clean, ""
    return clean[:MAX_NAME_LENGTH], clean


def write_dbc(messages: list[Message], path: str, own_node: str = "ECU",
              database_comment: str = "") -> list[str]:
    """Schrijf de DBC. Geeft een lijst met waarschuwingen terug."""
    warnings: list[str] = []
    nodes: dict[str, str] = {}
    own = sanitize_name(own_node) or "ECU"
    lines: list[str] = ['VERSION ""', "", "", NS_BLOCK, "BS_:", ""]

    bo_lines: list[str] = []
    comments: list[str] = []
    attrs: list[str] = []
    vals: list[str] = []
    need_own = False
    used_msg_names: set[str] = set()

    for msg in messages:
        if msg.identifier is None:
            warnings.append(f"Bericht '{msg.name}' overgeslagen: geen identifier")
            continue
        tx = node_name(msg.source_address)
        if tx != NO_NODE:
            label = msg.transmitter or ""
            if label and label not in nodes.get(tx, ""):
                nodes[tx] = (nodes.get(tx, "") + ", " + label).strip(", ")
            else:
                nodes.setdefault(tx, "")
        frame_id = msg.identifier | 0x80000000
        name, long_name = _dbc_name(msg.name, f"MSG_{msg.identifier:08X}")
        base = name
        i = 2
        while name in used_msg_names:
            name = f"{base[:28]}_{i}"
            i += 1
        used_msg_names.add(name)
        dlc = msg.dlc or 8
        bo_lines.append(f"BO_ {frame_id} {name}: {dlc} {tx}")

        receivers = own if msg.direction == "Rx" else NO_NODE
        if msg.direction == "Rx":
            need_own = True

        used_sig: set[str] = set()
        for sig in msg.signals:
            if sig.start_bit is None or not sig.length:
                warnings.append(
                    f"Signaal '{sig.name}' in '{name}' overgeslagen: "
                    f"{'startbit' if sig.start_bit is None else 'lengte'} ontbreekt")
                continue
            if sig.start_bit + sig.length > max(dlc, 8) * 8:
                warnings.append(f"Signaal '{sig.name}' in '{name}' valt buiten het bericht")
            fallback = f"SPN{sig.spn}" if sig.spn is not None else f"Sig_{sig.start_bit}"
            sname, slong = _dbc_name(sig.name, fallback)
            b, j = sname, 2
            while sname in used_sig:
                sname = f"{b[:28]}_{j}"
                j += 1
            used_sig.add(sname)
            sign = "-" if sig.is_signed else "+"
            recv = ",".join(sig.receivers) if sig.receivers else receivers
            bo_lines.append(
                f" SG_ {sname} : {sig.start_bit}|{sig.length}@1{sign} "
                f"({_num(sig.resolution if sig.resolution is not None else 1)},"
                f"{_num(sig.offset)}) [{_num(sig.minimum)}|{_num(sig.maximum)}] "
                f"\"{_str(sig.unit)}\" {recv}")
            comment = sig.description
            if sig.merged_from:
                comment = (comment + " " if comment else "") + \
                    f"[samengevoegd uit: {', '.join(sig.merged_from)}]"
            if comment:
                comments.append(f'CM_ SG_ {frame_id} {sname} "{_str(comment)}";')
            if sig.spn is not None:
                attrs.append(f'BA_ "SPN" SG_ {frame_id} {sname} {sig.spn};')
            if slong:
                attrs.append(f'BA_ "SystemSignalLongSymbol" SG_ {frame_id} {sname} "{slong}";')
            if sig.value_table:
                items = " ".join(f'{k} "{_str(v)}"' for k, v in
                                 sorted(sig.value_table.items(), reverse=True))
                vals.append(f"VAL_ {frame_id} {sname} {items} ;")
        bo_lines.append("")

        parts = [msg.title] if msg.title else []
        if msg.description and msg.description.strip().lower() != (msg.title or "").strip().lower():
            parts.append(msg.description)
        if msg.alt_identifiers:
            parts.append("Ook verzonden met identifier(s): " +
                         ", ".join(f"0x{i:08X}" for i in msg.alt_identifiers))
        msg_comment = " - ".join(parts)
        if msg_comment:
            comments.append(f'CM_ BO_ {frame_id} "{_str(msg_comment)}";')
        attrs.append(f'BA_ "VFrameFormat" BO_ {frame_id} 3;')
        if msg.cycle_time:
            attrs.append(f'BA_ "GenMsgCycleTime" BO_ {frame_id} {msg.cycle_time};')
        if long_name:
            attrs.append(f'BA_ "SystemMessageLongSymbol" BO_ {frame_id} "{long_name}";')

    if need_own:
        nodes.setdefault(own, "")
    node_list = sorted(nodes)
    lines.append("BU_: " + " ".join(node_list))
    lines.append("")
    lines.append("")
    lines.extend(bo_lines)
    lines.append("")

    if database_comment:
        lines.append(f'CM_ "{_str(database_comment)}";')
    for n, label in nodes.items():
        if label:
            lines.append(f'CM_ BU_ {n} "{_str(label)}";')
    lines.extend(comments)

    lines += [
        'BA_DEF_ SG_  "SPN" INT 0 524287;',
        'BA_DEF_ SG_  "SystemSignalLongSymbol" STRING ;',
        'BA_DEF_ BO_  "SystemMessageLongSymbol" STRING ;',
        'BA_DEF_ BO_  "VFrameFormat" ENUM  "StandardCAN","ExtendedCAN","reserved","J1939PG";',
        'BA_DEF_ BO_  "GenMsgCycleTime" INT 0 65535;',
        'BA_DEF_ BU_  "NmStationAddress" INT 0 255;',
        'BA_DEF_  "ProtocolType" STRING ;',
        'BA_DEF_  "BusType" STRING ;',
        'BA_DEF_DEF_  "SPN" 0;',
        'BA_DEF_DEF_  "SystemSignalLongSymbol" "";',
        'BA_DEF_DEF_  "SystemMessageLongSymbol" "";',
        'BA_DEF_DEF_  "VFrameFormat" "J1939PG";',
        'BA_DEF_DEF_  "GenMsgCycleTime" 0;',
        'BA_DEF_DEF_  "NmStationAddress" 254;',
        'BA_DEF_DEF_  "ProtocolType" "J1939";',
        'BA_DEF_DEF_  "BusType" "CAN";',
        'BA_ "ProtocolType" "J1939";',
        'BA_ "BusType" "CAN";',
    ]
    for n in node_list:
        if n.startswith("SA_0x"):
            lines.append(f'BA_ "NmStationAddress" BU_ {n} {int(n[5:], 16)};')
    lines.extend(attrs)
    lines.extend(vals)
    lines.append("")

    with open(path, "w", encoding="cp1252", errors="replace", newline="\n") as fh:
        fh.write("\n".join(lines))
    return warnings
