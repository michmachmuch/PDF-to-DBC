"""Tests met gegenereerde voorbeeld-PDF's (zie make_samples.py)."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import make_samples  # noqa: E402
from pdf_to_dbc import values as V  # noqa: E402
from pdf_to_dbc.merge import KEEP, LEAD, MERGE  # noqa: E402
from pdf_to_dbc.project import Project, load_pdf  # noqa: E402


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    d = tmp_path_factory.mktemp("samples")
    make_samples.man_style(str(d / "man.pdf"))
    make_samples.at1_style(str(d / "at1.pdf"))
    make_samples.bb_style(str(d / "bb.pdf"))
    make_samples.j1939_text_style(str(d / "text.pdf"))
    return d


def sig(doc, name):
    return next(s for m in doc.messages for s in m.signals if s.name == name)


def test_man_style_zero_based(samples):
    doc = load_pdf(str(samples / "man.pdf"))
    assert (doc.byte_base, doc.bit_base) == (0, 0)
    assert [m.name for m in doc.messages] == ["AIR1supplyPressure", "ASC1"]
    assert doc.messages[0].identifier == 0x18FEAE30
    assert doc.messages[0].cycle_time == 1000
    s = sig(doc, "CAN_nominalLevelRearAxle")
    assert (s.start_bit, s.length) == (4, 4)
    # Geen res/offset/min/max: standaard 1 / 0 en max = 2^lengte * res + offset
    assert (s.resolution, s.offset, s.minimum, s.maximum) == (1, 0, 0, 16)
    assert s.status["resolution"] == "default"
    assert sig(doc, "CAN_belowNominalLevelFrontAxle").value_table[3].startswith("not avail")


def test_at1_style_one_based(samples):
    doc = load_pdf(str(samples / "at1.pdf"))
    assert (doc.byte_base, doc.bit_base) == (1, 1)
    m = doc.messages[0]
    assert (m.name, m.pgn, m.priority, m.source_address) == ("AT1T1I1", 0xFE56, 6, 0)
    assert m.title.startswith("Aftertreatment 1 Diesel")
    s = next(s for s in m.signals if s.spn == 5245)
    assert (s.start_bit, s.length) == (37, 3)      # 5.6 -> byte 4, bit 5
    t = next(s for s in m.signals if s.spn == 3031)
    assert (t.offset, t.minimum, t.maximum, t.unit) == (-40, -40, 210, "°C")


def test_bodybuilder_states_and_continuation(samples):
    doc = load_pdf(str(samples / "bb.pdf"))
    m = doc.messages[0]
    assert m.identifier == 0x18FF4FFE and m.name == "BBTT"
    assert [s.start_bit for s in m.signals[:3]] == [0, 2, 4]
    assert m.signals[2].value_table == {0: "Red", 1: "Yellow", 2: "Green", 3: "TakeNoAction"}
    lamp = sig(doc, "BBLampTest")       # staat op pagina 2 (vervolgtabel)
    assert lamp.length is None and lamp.status["length"] == "missing"


def test_text_style(samples):
    doc = load_pdf(str(samples / "text.pdf"))
    assert doc.numbering_source == "tekst"
    eec1 = doc.messages[0]
    assert (eec1.name, eec1.pgn, eec1.priority, eec1.cycle_time) == ("EEC1", 0xF004, 3, 20)
    speed = sig(doc, "EngineSpeed")
    assert (speed.start_bit, speed.length, speed.resolution, speed.unit) == (24, 16, 0.125, "rpm")


def test_merge_and_export(samples, tmp_path):
    p = Project()
    for n in ("at1.pdf", "text.pdf", "man.pdf"):
        p.add_pdf(str(samples / n))
    groups = p.duplicate_groups()
    g = next(g for g in groups if g.key == "SPN:1761")
    # verschillend bron-adres -> standaard niet samenvoegen
    assert set(p.decision(g).values()) == {KEEP}
    # gebruiker kiest: eerste leidend, tweede samenvoegen, resolutie van de tweede
    a, b = g.members
    p.decisions[g.key] = {a.sig.id: LEAD, b.sig.id: MERGE}
    p.field_choices[g.key] = {"resolution": b.sig.id}
    out = tmp_path / "out.dbc"
    p.export_dbc(str(out))
    text = out.read_text(encoding="cp1252")
    assert "BO_ 2566804992 AT1T1I1: 8 SA_0x00" in text
    assert "(0.5,0)" in text and "samengevoegd uit" in text
    cantools = pytest.importorskip("cantools")
    db = cantools.database.load_file(str(out))
    msg = db.get_message_by_frame_id(0x18FE5600)
    vol = next(s for s in msg.signals if s.start == 0)
    assert vol.scale == 0.5


def test_project_roundtrip(samples, tmp_path):
    p = Project()
    p.add_pdf(str(samples / "bb.pdf"))
    lamp = sig(p.documents[0], "BBLampTest")
    lamp.length = 1
    lamp.status["length"] = "edited"
    p.save(str(tmp_path / "p.p2d.json"))
    q = Project.load(str(tmp_path / "p.p2d.json"))
    q.recompute()
    lamp2 = sig(q.documents[0], "BBLampTest")
    assert (lamp2.length, lamp2.maximum) == (1, 2)


@pytest.mark.parametrize("text,expected", [
    ("1/0", {"byte": 1, "bit": 0}),
    ("5.6", {"byte": 5, "bit": 6}),
    ("4-5", {"byte": 4, "bit": None, "end_byte": 5}),
])
def test_parse_position(text, expected):
    assert V.parse_position(text) == expected


def test_value_tables():
    assert V.parse_value_table("00 = Off 01 = On 10 = Error 11 = Not available", 2) == \
        {0: "Off", 1: "On", 2: "Error", 3: "Not available"}
    vt = V.parse_value_table("00000 = P1 = Accelerator Pedal 11111 = Not available", 5)
    assert vt == {0: "P1 = Accelerator Pedal", 31: "Not available"}
