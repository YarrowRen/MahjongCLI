"""Cross-module checks for the ranked rules, UI and v2 logs."""

import random
from io import StringIO

import pytest
from rich.console import Console

from mahjong.core.meld import Meld, MeldType
from mahjong.core.player_state import Wind
from mahjong.core.tile import Tile, tiles_to_34_array
from mahjong.core.tile import make_tiles_from_string as tiles
from mahjong.core.wall import Wall
from mahjong.engine.action import Action, AvailableActions
from mahjong.engine.action import ActionType as A
from mahjong.engine.action_validator import request_action
from mahjong.engine.event import EventBus, EventType
from mahjong.engine.game import GameConfig, GameState
from mahjong.engine.game_logger import GameLogger
from mahjong.engine.round import RoundResult, run_round
from mahjong.player.base import build_game_view
from mahjong.replay.state import RoundReplay
from mahjong.rules.agari import get_waiting_tiles
from mahjong.rules.profile import RuleSet
from mahjong.rules.shanten import shanten
from mahjong.ui import input_handler


def table(**settings):
    config = GameConfig(**settings)
    return GameState(config, list("ABCD")[: config.num_players], EventBus())


def test_pending_deposit_accepted_once_and_cancel_ippatsu():
    game = table()
    rs = game.setup_round()
    hand = rs.players[0].hand
    hand.closed_tiles = tiles("111m234p678s234s東")
    hand.draw(Tile(113))
    events = []
    for event in (EventType.RIICHI_DECLARE, EventType.RIICHI_ACCEPTED, EventType.DISCARD):
        rs.event_bus.subscribe(event, lambda e: events.append(e.event_type))
    rs.process_riichi(0, hand.draw_tile)
    assert not hand.is_riichi and rs.riichi_sticks == 0
    rs.accept_riichi()
    rs.accept_riichi()
    assert hand.is_ippatsu and hand.is_double_riichi
    assert rs.riichi_sticks == 1 and rs.players[0].score == 24000
    assert events == [EventType.RIICHI_DECLARE, EventType.DISCARD, EventType.RIICHI_ACCEPTED]
    rs.players[2].hand.closed_tiles = [Tile(112), Tile(114), Tile(120)]
    call = rs.get_response_actions(2, Tile(113), 0).can_pon[0]
    rs.process_call(Action(A.PON, 2, meld=call))
    assert hand.is_riichi and not hand.is_ippatsu
    rs.process_exhaustive_draw()
    assert sum(rs.result.net_changes) == -1000
    game.advance_round(rs.result)
    assert sum(p.score for p in game.players) == 99000 and game.riichi_sticks == 1


def test_unchanged_riichi_ankan_is_legal():
    rs = table().setup_round()
    h = rs.players[1].hand
    h.is_riichi = True
    h.closed_tiles = tiles("白白白234m789p123s西")
    h.draw(Tile(127))
    assert len(rs.get_draw_actions(1).can_ankan) == 1


def test_options_tampering_and_wrong_actor():
    def fake(i, options):
        options.can_kyuushu = True
        return Action(A.KYUUSHU, i)

    with pytest.raises(ValueError):
        request_action(fake, AvailableActions(0, can_discard=[Tile(0)]))
    with pytest.raises(ValueError):
        request_action(lambda i, a: Action(A.RON, 2), AvailableActions(1, can_ron=True))


def test_fourth_kan_allows_rinshan_before_abort():
    rs = table().setup_round()
    for seat, group in enumerate(("1111m", "2222p", "3333s"), 1):
        rs.players[seat].hand.melds = [Meld(MeldType.ANKAN, tuple(tiles(group)))]
    rs.kan_count_total = 3
    h = rs.players[0].hand
    h.closed_tiles = tiles("白白白234m789p123s西")
    rs.wall.live_wall = [Tile(127), Tile(36)]
    rs.wall.dead_wall[-1] = Tile(117)

    def choose(i, a):
        if a.can_ankan:
            return Action(A.ANKAN, i, tile=a.can_ankan[0][0])
        assert a.can_tsumo and not a.can_ankan
        return Action(A.TSUMO, i)

    result = run_round(rs, choose, deal=False)
    assert result.winners == [0]
    assert "嶺上開花" in dict(result.score_results[0][1].yaku)


def test_extension_stops_on_target_without_repeat():
    game = table(is_tonpuu=True)
    game.round_wind = Wind.SOUTH
    r = RoundResult()
    r.score_changes = [-5000, 5000, 0, 0]
    game.advance_round(r)
    assert game.is_finished


def test_fixed_length_profile():
    game = table(rules=RuleSet(extend_match=False))
    game.round_number = 3
    game.round_wind = Wind.SOUTH
    game.advance_round(RoundResult())
    assert game.is_finished


@pytest.mark.parametrize("size", [1, 4, 7, 10, 13])
def test_zero_shanten_matches_actual_waits(size):
    rng = random.Random(90 + size)
    for _ in range(100):
        hand = [Tile(i) for i in rng.sample(range(136), size)]
        a = tiles_to_34_array(hand)
        assert (shanten(a) == 0) == bool(get_waiting_tiles(a))


def test_sanma_replacement_tiles_are_unique():
    wall = Wall(is_sanma=True, shuffle=False)
    initial = wall.remaining
    replacements = [wall.draw_rinshan() for _ in range(8)]
    assert wall.draw_rinshan() is None
    assert wall.remaining == initial - 8
    assert len(set(wall.live_wall + wall.dead_wall + replacements)) == 108


def test_replay_agrees_after_every_action():
    game = table(is_sanma=True)
    log = GameLogger(["A", "B", "C"], {})
    log.subscribe_events(game.event_bus)
    rs = game.setup_round()
    rs.wall = Wall(is_sanma=True, shuffle=False)
    rs.deal_tiles()
    rr = RoundReplay(log._current_round, log.player_names, True)

    def compare():
        rr.goto(rr.num_steps)
        assert rr.remaining == rs.wall.remaining
        assert rr.dora_indicators == rs.wall.dora_indicators
        assert rr.riichi_sticks == rs.riichi_sticks
        assert rr.scores == [p.score for p in rs.players]
        for p, replay in zip(rs.players, rr.players):
            assert sorted(replay.closed) == sorted(p.hand.closed_tiles)
            assert replay.discards == p.hand.discard_pool
            assert replay.is_riichi == p.hand.is_riichi
            assert replay.kita_count == len(p.kita_tiles)
            assert [tuple(m.tiles) for m in replay.melds] == [m.tiles for m in p.hand.melds]

    compare()
    rs.process_draw(0)
    compare()
    rs.process_riichi(0, rs.players[0].hand.draw_tile)
    compare()
    rs.accept_riichi()
    compare()
    rr.goto(0)
    compare()


def test_legacy_log_remaining():
    hands = {n: {"seat": i, "tiles": ["1m"] * 13} for i, n in enumerate("ABCD")}
    rr = RoundReplay(
        {
            "initial_hands": hands,
            "wall": {"tile_ids": list(range(136))},
            "actions": [{"action": "draw", "seat": 0, "tile": "1m"}],
        },
        list(hands),
    )
    assert rr.remaining == 70
    rr.goto(1)
    assert rr.remaining == 69 and len(rr.players[0].closed) == 14


@pytest.mark.parametrize("key, expected", [("9", A.DISCARD), ("q", A.KYUUSHU)])
def test_ninth_tile_does_not_abort(monkeypatch, key, expected):
    rs = table().setup_round()
    h = rs.players[0].hand
    h.closed_tiles = tiles("19m19p19s東南西北白發中")
    h.draw(Tile(1))
    gv = build_game_view(0, rs.players, Wind.EAST, 0, 0, 70, [])
    monkeypatch.setattr(input_handler, "timed_input", lambda *a, **k: key)
    act = input_handler.get_player_input(Console(file=StringIO()), gv, rs.get_draw_actions(0))
    assert act.action_type == expected


def test_ron_liability_and_deposit_are_independent():
    game = table()
    game.honba, game.riichi_sticks = 1, 2
    rs = game.setup_round()
    h = rs.players[1].hand
    for group, seat in [("白白白", 0), ("發發發", 2), ("中中中", 3)]:
        group = tiles(group)
        h.melds.append(Meld(MeldType.PON, tuple(group), group[0], seat))
    h.closed_tiles = tiles("234m西")
    r = rs.process_ron(1, 2, Tile(117))
    rs.process_ron_result([(1, r)], 2, Tile(117))
    assert rs.result.score_changes == [0, 34300, -16000, -16300]


def test_reject_double_settlement():
    game = table()
    result = RoundResult()
    game.advance_round(result)
    with pytest.raises(ValueError):
        game.advance_round(result)


def test_visible_tiles_are_immutable():
    with pytest.raises(AttributeError):
        Tile(12)._id = 42


def test_multikan_input_chooses_specific_candidate(monkeypatch):
    rs = table().setup_round()
    h = rs.players[0].hand
    h.closed_tiles = tiles("1111m2222p345s白白白")
    h.draw_tile = h.closed_tiles[-1]
    gv = build_game_view(0, rs.players, Wind.EAST, 0, 0, 70, [])
    answers = iter(["k", "2"])
    monkeypatch.setattr(input_handler, "timed_input", lambda *a, **k: next(answers))
    action = input_handler.get_player_input(Console(file=StringIO()), gv, rs.get_draw_actions(0))
    assert action.action_type == A.ANKAN and action.tile.name == "2p"


def test_v2_replay_rejects_wrong_call_source_and_indicator():
    game = table()
    log = GameLogger(list("ABCD"), {})
    log.subscribe_events(game.event_bus)
    rs = game.setup_round()
    rs.wall = Wall(shuffle=False)
    rs.deal_tiles()
    rs.process_draw(0)
    rs.process_discard(0, Tile(0))
    rd = log.rounds[0]
    actions = rd["actions"]
    actions.append(
        {
            "action": "pon",
            "seat": 1,
            "from_seat": 2,
            "called_id": 0,
            "tile_ids": [1, 2, 0],
        }
    )
    rr = RoundReplay(rd, log.player_names)
    with pytest.raises(ValueError, match="preceding discard"):
        rr.goto(rr.num_steps)
    actions[-1] = {"action": "dora", "seat": 0, "tile_id": 1}
    with pytest.raises(ValueError, match="indicator"):
        rr.goto(rr.num_steps)
