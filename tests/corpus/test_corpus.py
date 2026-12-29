"""Synthetic controls: failures must remain visible without private archives."""

import gzip
import hashlib
import json
from collections import Counter
from zipfile import ZipFile

import pytest

from mahjong.core.meld import Meld, MeldType
from mahjong.core.tile import Tile
from mahjong.engine.event import EventType
from tests.tenhou_replay import driver, parser
from tests.tenhou_replay.test_synthetic import ids, xml
from tests.tenhou_replay.verifier import ReplayVerificationError, verify_yaku
from tests.test_engine_contracts import table

from . import mjai
from .run import run
from .select import MODES, inventory, sample, tags


def test_pending_kan_indicator_precedes_kita_replacement():
    rs = table(is_sanma=True).setup_round()
    h = rs.players[0].hand
    pon = tuple(Tile(i) for i in (124, 125, 126))
    h.melds = [Meld(MeldType.PON, pon, pon[0], 1)]
    h.draw(Tile(127))
    rs.wall.dead_wall[-1] = Tile(120)
    events = []
    for t in (EventType.DRAW, EventType.DORA_REVEAL):
        rs.event_bus.subscribe(t, lambda e: events.append(e.event_type))
    rs.process_shouminkan(0, Tile(127))
    rs.process_rinshan_draw(0)
    assert len(rs.wall.dora_indicators) == 1
    rs.process_kita(0)
    rs.process_rinshan_draw(0)
    assert events == [EventType.DRAW, EventType.DORA_REVEAL, EventType.DRAW]
    assert len(rs.wall.dora_indicators) == 2


def test_only_explicit_zero_ura_is_ignored():
    from types import SimpleNamespace

    score = SimpleNamespace(yaku=[("立直", 1)])
    event = SimpleNamespace(agari_yaku=[1, 1, 53, 0], is_yakuman=False)
    verify_yaku(event, score, "zero")
    for code, han in [(53, 1), (52, 0), (8, 0)]:
        event.agari_yaku = [1, 1, code, han]
        with pytest.raises(ReplayVerificationError):
            verify_yaku(event, score, "mutated")


def test_direct_mjlog_and_negative_controls(tmp_path):
    raw = xml(
        [ids("19m19p19s東南西北白發中")],
        '<T1/><RYUUKYOKU type="yao9" sc="250,0,250,0,250,0,250,0"/>',
        [1],
    )
    path = tmp_path / "private.mjlog"
    path.write_bytes(gzip.compress(raw.encode()))
    (rd,) = parser.parse(path)
    driver.replay_round(rd)
    rd.dora_steps = [(0, 32)]
    with pytest.raises(ReplayVerificationError, match="dora timing"):
        driver.replay_round(rd)
    rd.dora_steps = []
    rd.final_scores = rd.scores
    with pytest.raises(ReplayVerificationError, match="missing end"):
        driver.replay_round(rd)
    with pytest.raises(ValueError, match="Unsupported table"):
        parser.parse_bytes(raw.replace('GO type="0"', 'GO type="3"').encode())


def test_selection_is_reproducible_and_stratified():
    rows = [
        dict(mode=m, position=50 + i, sha256=f"{m}-{i}", tags=["rare"])
        for m in MODES
        for i in range(12)
    ]
    groups = sample(rows, "tenhou", 8, 2, "x")
    assert groups == sample(list(reversed(rows)), "tenhou", 8, 2, "x")
    assert Counter(r["mode"] for r in groups["dev"]) == {m: 6 for m in MODES}
    assert Counter(r["mode"] for r in groups["validation"]) == {m: 2 for m in MODES}
    assert len({r["sha256"] for s in groups.values() for r in s}) == 34
    with pytest.raises(ValueError, match="need"):
        sample(rows, "tenhou", 14, 1, "x")


def test_duplicate_and_wrong_rules_never_count_as_passes(tmp_path):
    raw = b'<mjloggm><GO type="169" lobby="0"/></mjloggm>'
    with ZipFile(tmp_path / "test.zip", "w") as z:
        z.writestr("one.mjlog", gzip.compress(raw))
        z.writestr("two.xml", raw)
        z.writestr("three.xml", raw.replace(b"169", b"171"))
    rows, counts = inventory(tmp_path, "tenhou")
    assert counts == {"files": 3, "duplicates": 1, "other_rules": 1, "4S": 1}
    assert rows[0]["sha256"] == hashlib.sha256(raw).hexdigest()
    report = tmp_path / "report.json"
    manifest = dict(source="tenhou", inventory=counts, splits={"dev": rows})
    assert not run(tmp_path, manifest, ["dev"], report)
    assert json.loads(report.read_text())["stats"]["dev"]["4S"]["file_errors"] == 1
    rows[0]["sha256"] = "bad"
    assert not run(tmp_path, manifest, ["dev"], report)
    assert "Content differs" in json.loads(report.read_text())["failures"][0]["detail"]
    with pytest.raises(ValueError, match="No matches"):
        run(tmp_path, manifest, ["validation"], report)


def test_rare_features_come_from_input():
    assert set(
        tags(b'<N who="0" m="30752" /><DORA hai="44" /><AGARI yakuman="39,42" paoWho="1" />')
    ) == {"multiple_yakuman", "yakuman_39", "yakuman_42", "pao", "kita_after_kan"}


def test_mjai_independent_score_control():
    pais = [p for p, copies in mjai.COPIES.items() for _ in copies]

    def take(p):
        pais.remove(p)
        return p

    first = [take(p) for p in "1m 9m 1p 9p 1s 9s E S W N P F C".split()]
    indicator = take("2p")
    draw = take("1m")
    hand = [
        dict(
            type="start_kyoku",
            bakaze="E",
            kyoku=1,
            honba=0,
            kyotaku=0,
            oya=0,
            scores=[25000] * 4,
            tehais=[first, pais[:13], pais[13:26], pais[26:39]],
            dora_marker=indicator,
        ),
        dict(type="tsumo", actor=0, pai=draw),
        dict(type="ryukyoku", reason="kyushu_kyuhai", deltas=[0] * 4),
    ]
    assert mjai.verify(hand).draw_type == "kyuushu"
    hand[-1]["deltas"] = [100, -100, 0, 0]
    with pytest.raises(ReplayVerificationError, match="payments"):
        mjai.verify(hand)


def test_holdout_excludes_pilot_and_previous_matches():
    from .select import holdout

    rows = [dict(mode=m, position=i, sha256=f"{m}-{i}") for m in MODES for i in (1, 34, 35)]
    selected = holdout(rows, {"dev": rows[1::3]}, 25, "seed")
    assert selected == rows[2::3]


def test_four_kans_and_nine_gate_waits():
    # Supplement rare yakuman not guaranteed to be present in real matches.
    from mahjong.core.hand import Hand
    from mahjong.core.tile import make_tiles_from_string
    from mahjong.rules.scoring import calculate_score

    for rank in range(1, 10):
        hand = Hand()
        hand.closed_tiles = make_tiles_from_string(f"1112345678999{rank}p")
        win = next(t for t in hand.closed_tiles if t.number == rank)
        score = calculate_score(hand, win, False, 28, 27, False, [], [])
        assert score.yaku == [("九蓮宝燈", 13)]
        assert score.ron_payment == 32000

    hand = Hand()
    for idx in (1, 11, 24, 27):
        group = tuple(Tile(4 * idx + i) for i in range(4))
        hand.melds.append(Meld(MeldType.DAIMINKAN, group, group[0], 0))
    hand.closed_tiles = make_tiles_from_string("77p")
    score = calculate_score(hand, hand.closed_tiles[-1], False, 28, 27, False, [], [])
    assert score.yaku == [("四槓子", 13)]
    assert score.ron_payment == 32000


@pytest.mark.parametrize("source", ["tenhou", "mjai"])
def test_compact_keeps_only_selected_content_and_preserves_splits(tmp_path, source):
    from .compact import compact

    source_dir = tmp_path / "raw"
    source_dir.mkdir()
    output = tmp_path / "compact"
    splits = {}
    for idx, split in enumerate(("dev", "validation")):
        raw = f"selected game {idx}".encode()
        archive = f"{idx}.zip"
        with ZipFile(source_dir / archive, "w") as z:
            z.writestr("game", gzip.compress(raw) if idx else raw)
            z.writestr("unused", "not selected")
        splits[split] = [
            dict(archive=archive, name="game", mode="4S", sha256=hashlib.sha256(raw).hexdigest())
        ]
    manifest = json.dumps(dict(source=source, splits=splits))
    path = source_dir / "selection.json"
    path.write_text(manifest)
    count, size = compact(source_dir, output, max_mib=1)
    assert count == 2 and size == sum(p.stat().st_size for p in output.iterdir())
    assert path.read_text() == manifest
    saved = json.loads((output / "selection.json").read_text())
    with ZipFile(output / "selected.zip") as z:
        assert len(z.namelist()) == 2
        for idx, split in enumerate(splits):
            (row,) = saved["splits"][split]
            assert row["sha256"] == splits[split][0]["sha256"]
            assert z.read(row["name"]) == f"selected game {idx}".encode()
    with pytest.raises(ValueError, match="--reuse"):
        inventory(output, source)
    with pytest.raises(FileExistsError):
        compact(source_dir, output)


def test_compact_does_not_install_invalid_or_oversized_exports(tmp_path):
    from .compact import compact

    with ZipFile(tmp_path / "input.zip", "w") as z:
        z.writestr("game", b"data")
    row = dict(archive="input.zip", name="game", sha256="bad")
    output = tmp_path / "output"
    for error, digest in [
        ("Content differs", "bad"),
        ("exceeds", hashlib.sha256(b"data").hexdigest()),
    ]:
        row["sha256"] = digest
        (tmp_path / "selection.json").write_text(
            json.dumps(dict(source="tenhou", splits={"dev": [row]}))
        )
        with pytest.raises(ValueError, match=error):
            compact(tmp_path, output, max_mib=0)
        assert not output.exists()
