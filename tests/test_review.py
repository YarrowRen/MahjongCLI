"""Regressions from the fe966b8 audit. Target rules are documented in README."""

import random
from io import StringIO
from unittest.mock import Mock

import pytest
from rich.console import Console

from mahjong.core.hand import Hand
from mahjong.core.meld import Meld
from mahjong.core.meld import MeldType as M
from mahjong.core.player_state import Wind
from mahjong.core.tile import Tile, make_tiles_from_string
from mahjong.engine import game_logger
from mahjong.engine.action import Action
from mahjong.engine.action import ActionType as A
from mahjong.engine.event import EventBus
from mahjong.engine.game import GameConfig, GameState
from mahjong.engine.round import RoundResult, run_round
from mahjong.player.base import build_game_view
from mahjong.replay.loader import list_game_logs
from mahjong.replay.state import PlayerReplay, RoundReplay, parse_tile_str
from mahjong.rules.agari import get_waiting_tiles
from mahjong.rules.scoring import calculate_score
from mahjong.rules.shanten import shanten
from mahjong.ui.replay_screen import _render_player


@pytest.fixture(autouse=True)
def seeded_wall():
    state = random.getstate()
    random.seed(42)
    yield
    random.setstate(state)


def tiles(s):
    return make_tiles_from_string(s)


def game(sanma=False, east=False):
    return GameState(
        GameConfig(is_sanma=sanma, is_tonpuu=east), list("ABC" if sanma else "ABCD"), EventBus()
    )


def hand(s, melds=()):
    h = Hand()
    h.closed_tiles = tiles(s)
    h.melds = list(melds)
    return h


def ron(h, **kwargs):
    return calculate_score(
        h, h.closed_tiles[-1], False, 28, 27, False, kwargs.pop("dora", []), [], **kwargs
    )


def test_control_normal_ron():
    assert ron(hand("123m456p789s白白白東東")).han == 1


def test_no_yaku_ron_before_first_draw():
    rs = game().setup_round()
    rs.players[1].hand = hand("123m456p789s234s北")
    win = Tile(121)
    assert rs.process_ron(1, 0, win) is None
    assert not rs.get_response_actions(1, win, 0).can_ron


def test_declaration_discard_ron_no_deposit():
    g = game()
    rs = g.setup_round()
    rs.wall.dead_wall[0] = Tile(100)
    h = hand("123m456p789s234s北")
    rs.players[0].hand = h
    h.draw(Tile(113))
    rs.players[1].hand = hand("789m123p444s白白白南")
    assert h.draw_tile in rs.get_draw_actions(0).riichi_candidates
    rs.process_riichi(0, h.draw_tile)
    r = rs.process_ron(1, 0, rs.last_discard)
    assert r
    rs.process_ron_result([(1, r)], 0, rs.last_discard)
    g.advance_round(rs.result)
    assert g.players[0].score == 25000 - r.ron_payment


def test_tenhou_double_ron_honba_once():
    rs = game().setup_round()
    rs.honba = 1
    rs.wall.dead_wall[0] = Tile(100)  # 8s indicator, neither hand has 9s
    rs.players[1].hand = hand("789m123p444s白白白南")
    rs.players[2].hand = hand("123m789p333s發發發南")
    rs.players[2].hand.closed_tiles[-1] = Tile(113)
    win = Tile(114)
    winners = [(i, rs.process_ron(i, 0, win)) for i in (1, 2)]
    rs.process_ron_result(winners, 0, win)
    assert rs.result.score_changes[0] == -(1600 + 1600 + 300)


def test_tenhou_compound_yakuman():
    # Big three dragons + all honors, ron on the third West.
    h = hand("白白白發發發中中中東東西西西")
    result = ron(h)
    assert result.han == 26
    assert result.ron_payment == 64000


def test_three_kans_as_only_yaku():
    melds = []
    for s in ["1111m", "2222p", "3333s"]:
        ts = tiles(s)
        melds.append(Meld(M.DAIMINKAN, tuple(ts), ts[-1], 0))
    result = ron(hand("678m西西", melds))
    assert result is not None and result.han == 2


def test_tenhou_ankan_not_chuuren():
    h = hand("23456788999m", [Meld(M.ANKAN, tuple(tiles("1111m")))])
    assert ("九蓮宝燈", 13) not in ron(h).yaku


def test_repeated_north_dora():
    h = hand("111p234p789s白白白東東")
    r = ron(h, is_sanma=True, kita_count=1, dora=[30, 30])
    assert dict(r.yaku)["ドラ"] == 3


def test_riichi_ankan_changes_wait():
    rs = game().setup_round()
    h = rs.players[1].hand = hand("1113m123p789s東東東")
    h.is_riichi = True
    assert get_waiting_tiles(h.to_34_array()) == [1, 2]
    h.draw(Tile(3))
    assert get_waiting_tiles(hand("3m123p789s東東東").to_34_array()) == [2]
    assert not rs.get_draw_actions(1).can_ankan


def test_final_discard_no_calls():
    rs = game().setup_round()
    rs.wall.live_wall.clear()
    rs.players[1].hand = hand("11123m123p789s東東")
    a = rs.get_response_actions(1, Tile(3), 0)
    assert not (a.can_chi or a.can_pon or a.can_daiminkan)


@pytest.mark.parametrize("end", ["empty_wall", "four_kans"])
def test_no_kan_without_replacement(end):
    rs = game().setup_round()
    if end == "empty_wall":
        rs.wall.live_wall.clear()
    else:
        rs.kan_count_total = 4
        for _ in range(4):
            rs.wall.draw_rinshan()
    rs.players[1].hand = hand("1111m123p789s東東東南")
    assert not rs.get_draw_actions(1).can_ankan


def test_tenhou_kuikae_after_chi():
    rs = game().setup_round()
    rs.deal_tiles = lambda: None
    rs.wall.live_wall = tiles("1m9p")
    rs.players[1].hand = hand("234m123p789s東東東南")

    class Checked(Exception):
        pass

    def choose(i, a):
        if i == 0:
            return Action(A.DISCARD, i, tile=a.can_discard[-1])
        if a.can_chi:
            return Action(A.CHI, i, meld=a.can_chi[0])
        assert 3 not in [t.index34 for t in a.can_discard]
        raise Checked

    with pytest.raises(Checked):
        run_round(rs, choose)


def test_passed_chankan_furiten():
    rs = game().setup_round()
    rs.deal_tiles = lambda: None
    rs.wall.live_wall = tiles("9p8p")
    ts = tiles("111m")
    rs.players[0].hand = hand("234p678s東東東南", [Meld(M.PON, tuple(ts), ts[-1], 2)])
    rs.players[0].hand.closed_tiles.append(Tile(3))
    rs.players[1].hand = hand("23m123p789s白白白南南")
    rs.first_draw = [False] * 4

    class Checked(Exception):
        pass

    passed = []

    def choose(i, a):
        if a.can_shouminkan:
            return Action(A.SHOUMINKAN, i, tile=a.can_shouminkan[0])
        if i == 1:
            assert a.can_ron
            passed.append(True)
            return Action(A.SKIP, i)
        assert passed
        assert not rs.get_response_actions(1, Tile(12), 0).can_ron
        raise Checked

    rs.wall.dead_wall[-1] = Tile(12)
    with pytest.raises(Checked):
        run_round(rs, choose)


def test_tenhou_delayed_kakan_indicator():
    rs = game().setup_round()
    ts = tiles("111m")
    h = rs.players[1].hand = hand("234p678s東東東南", [Meld(M.PON, tuple(ts), ts[-1], 2)])
    h.draw(Tile(3))
    rs.process_shouminkan(1, h.draw_tile)
    rs.process_rinshan_draw(1)
    assert len(rs.wall.dora_indicators) == 1


def test_sanma_riichi_kita_cannot_remove_old_north():
    rs = game(True).setup_round()
    h = rs.players[1].hand = hand("123p456p789s234s北")
    h.is_riichi = True
    h.draw(Tile(0))
    assert not rs.get_draw_actions(1).can_kita


def test_sanma_no_kita_after_final_draw():
    rs = game(True).setup_round()
    rs.wall.live_wall.clear()
    h = rs.players[1].hand = hand("123p456p789s234s東")
    h.draw(Tile(120))
    assert not rs.get_draw_actions(1).can_kita


def test_tenhou_sanma_kita_ron():
    rs = game(True).setup_round()
    rs.deal_tiles = lambda: None
    rs.wall.live_wall = tiles("北9p8p")
    rs.players[1].hand = hand("123p456p789s白白白北")
    rs.players[1].hand.closed_tiles[-1] = Tile(121)

    def choose(i, a):
        if a.can_kita:
            return Action(A.KITA, i)
        if a.can_ron:
            return Action(A.RON, i)
        if a.can_discard:
            return Action(A.DISCARD, i, tile=a.can_discard[-1])
        return Action(A.SKIP, i)

    assert run_round(rs, choose).winners == [1]


def test_tenhou_sanma_three_riichi():
    rs = game(True).setup_round()
    rs.riichi_declared_count = 3
    assert rs.check_abortive_draw() is None


def test_tenhou_sanma_three_winds():
    rs = game(True).setup_round()
    rs.first_discard_winds = [27] * 3
    assert rs.check_abortive_draw() is None


def test_tenhou_west_extension():
    g = game()
    g.round_wind, g.round_number = Wind.SOUTH, 3
    r = RoundResult()
    r.is_draw = True
    g.advance_round(r)
    assert not g.is_finished and g.round_wind == Wind.WEST


def test_tenhou_final_dealer_top():
    g = game()
    g.round_wind, g.round_number = Wind.SOUTH, 3
    for p, n in zip(g.players, [20000, 24000, 24000, 32000]):
        p.score = n
    r = RoundResult()
    r.dealer_continues = True
    r.winners = [3]
    r.score_changes = [-1500, 0, 0, 1500]
    g.advance_round(r)
    assert g.is_finished


def test_shanten_one_closed_tile():
    a = hand("東").to_34_array()
    assert get_waiting_tiles(a) == [27]
    assert shanten(a) == 0


def test_shanten_no_fifth_east():
    a = hand("123m456p789s東東東東").to_34_array()
    assert get_waiting_tiles(a) == []
    assert shanten(a) == 1


def test_view_isolation():
    rs = game().setup_round()
    rs.players[0].hand = hand("123m456p789s東東東南")
    gv = build_game_view(0, rs.players, Wind.EAST, 0, 0, 70, [])
    gv.my_hand.closed_tiles.clear()
    assert len(rs.players[0].hand.closed_tiles) == 13


@pytest.mark.parametrize("sanma", [False, True])
def test_replay_remaining_after_deal(sanma, tmp_path, monkeypatch):
    monkeypatch.setattr(game_logger, "LOG_DIR", str(tmp_path))
    g = game(sanma)
    names = [p.name for p in g.players]
    log = game_logger.GameLogger(names, {"is_sanma": sanma})
    log.subscribe_events(g.event_bus)
    rs = g.setup_round()
    rs.deal_tiles()
    rr = RoundReplay(log._current_round, names, sanma)
    assert rr.remaining == rs.wall.remaining


def test_replay_show_repeated_draw():
    p = PlayerReplay(0, "A", closed=[parse_tile_str("1m")])
    p.draw_tile = parse_tile_str("1m")
    p.closed.append(p.draw_tile)
    rr = Mock(data={"initial_hands": {"A": {}}})
    out = StringIO()
    _render_player(Console(file=out, width=100), rr, p)
    assert out.getvalue().count("[1m]") == 2


def test_loader_ignores_wrong_json_shape(tmp_path):
    (tmp_path / "game_bad.json").write_text("[]")
    assert list_game_logs(str(tmp_path)) == []


def test_simple_parser_normal_five():
    assert not make_tiles_from_string("5m")[0].is_red


def test_simple_parser_unique_ids():
    assert len(set(make_tiles_from_string("111m"))) == 3


def test_control_no_yaku_normal_turn():
    rs = game().setup_round()
    rs.first_draw[1] = False
    rs.players[1].hand = hand("123m456p789s234s北")
    assert not rs.get_response_actions(1, Tile(121), 0).can_ron


def test_control_single_yakuman():
    assert ron(hand("白白白發發發中中中22p333s")).ron_payment == 32000


def test_illegal_action_cannot_abort_round():
    rs = game().setup_round()
    rs.deal_tiles = lambda: None
    rs.players[0].hand = hand("234m234p234s678s東")
    rs.wall.live_wall = tiles("南西")

    def choose(i, a):
        assert not a.can_kyuushu
        return Action(A.KYUUSHU, i)

    try:
        r = run_round(rs, choose)
    except ValueError:
        return
    assert r.draw_type != "kyuushu"


def test_cli_current_sticks(tmp_path, monkeypatch):
    from mahjong import cli
    from mahjong.engine.ai_delay import AIDelay

    monkeypatch.setattr(game_logger, "LOG_DIR", str(tmp_path))
    render, choose = Mock(), Mock()
    monkeypatch.setattr(cli.Renderer, "render_game_view", render)
    monkeypatch.setattr(cli.GreedyAI, "choose_action", choose)

    class Checked(Exception):
        pass

    def probe(rs, get_action):
        h = rs.players[0].hand = hand("123m456p789s234s北")
        h.draw(Tile(113))
        rs.process_riichi(0, h.draw_tile)
        rs.process_draw(1)
        get_action(1, rs.get_draw_actions(1))
        assert (render.call_args.args[0].riichi_sticks, choose.call_args.args[0].riichi_sticks) == (
            1,
            1,
        )
        raise Checked

    monkeypatch.setattr(cli, "run_round", probe)
    with pytest.raises(Checked):
        cli.play_game(5, None, AIDelay("", 0))


def test_riichi_discard_red_choice():
    rs = game().setup_round()
    h = rs.players[0].hand = hand("123m456p789s234s北")
    h.draw(Tile(52))
    assert {t.id for t in rs.get_draw_actions(0).riichi_candidates if t.index34 == 13} == {52, 53}


def test_tenhou_sanma_starting_points():
    g = game(True)
    assert (g.config.starting_score, g.config.target_score) == (35000, 40000)


def test_no_haitei_on_last_kita_replacement():
    rs = game(True).setup_round()
    rs.deal_tiles = lambda: None
    rs.wall.live_wall = [Tile(120), Tile(107)]
    rs.wall.dead_wall[-1] = Tile(102)  # kita now draws a replacement
    rs.players[0].hand = hand("123p456p789s白白白8s")

    def choose(i, a):
        if a.can_kita:
            return Action(A.KITA, i)
        if a.can_tsumo:
            return Action(A.TSUMO, i)
        if a.can_discard:
            return Action(A.DISCARD, i, tile=a.can_discard[-1])
        return Action(A.SKIP, i)

    r = run_round(rs, choose)
    yaku = dict(r.score_results[0][1].yaku)
    assert "嶺上開花" in yaku and "海底摸月" not in yaku


def test_verifier_detects_invalid_draw_payments():
    from tests.tenhou_replay.driver import _verify_ryuukyoku
    from tests.tenhou_replay.verifier import ReplayVerificationError

    rs = game().setup_round()
    rs.deal_tiles()
    rs.process_exhaustive_draw()
    event = Mock(ryuukyoku_type="exhaustive", ryuukyoku_sc=[250, 999, 250, 0, 250, 0, 250, 0])
    with pytest.raises(ReplayVerificationError):
        _verify_ryuukyoku(rs, Mock(), event, "impossible, non-zero-sum draw")


def test_cli_eof_exits_menu(monkeypatch):
    from mahjong import cli

    console = Mock()
    console.input.side_effect = [EOFError(), "0"]
    monkeypatch.setattr(cli, "console", console)
    cli.main()
    assert console.input.call_count == 1


def test_end_to_end_declaration_discard():
    """Real deal, complete wall, no mocked transitions. South wins 1 han 50 fu."""
    from mahjong.core.wall import Wall

    g = game()
    rs = g.setup_round()
    east = tiles("123m456p789s234s北")
    south = tiles("789m123p444s白白白南")
    # 4s is already present in East, use the other three copies for South.
    south[6:9] = [Tile(i) for i in (85, 86, 87)]
    discard, indicator = Tile(113), Tile(101)  # South, 8s -> 9s
    used = set(east + south + [discard, indicator])
    pool = [Tile(i) for i in range(136) if Tile(i) not in used]
    deal = [t for row in zip(east, south, pool[:13], pool[13:26]) for t in row]
    live = deal + [discard] + pool[26:-13]
    dead = [indicator] + pool[-13:]
    assert len(live) == 122 and len(set(live + dead)) == 136
    rs.wall = Wall.from_tiles(live, dead)

    def choose(i, a):
        if i == 0:
            assert discard in a.riichi_candidates
            return Action(A.RIICHI, 0, riichi_discard=discard)
        if i == 1:
            assert a.can_ron
            return Action(A.RON, 1)
        return Action(A.SKIP, i)

    r = run_round(rs, choose)
    assert r.winners == [1] and r.score_results[0][1].ron_payment == 1600
    g.advance_round(r)
    assert [p.score for p in g.players] == [23400, 26600, 25000, 25000]


def test_tenhou_sanma_noten_pool():
    rs = game(True).setup_round()
    for player, s in zip(
        rs.players, ("123p456p789s東東東南", "19m147p147s西西白發中", "19m258p258s南北白發中")
    ):
        player.hand = hand(s)
    rs.process_exhaustive_draw()
    assert rs.result.tenpai_players == [0]
    assert rs.result.score_changes == [2000, -1000, -1000]


def test_tenhou_pao_tsumo():
    rs = game().setup_round()
    melds = []
    for s, seat in [("白白白", 0), ("發發發", 2), ("中中中", 3)]:
        ts = tiles(s)
        melds.append(Meld(M.PON, tuple(ts), ts[-1], seat))
    h = rs.players[1].hand = hand("234m西", melds)
    h.draw(Tile(117))
    r = rs.process_tsumo(1)
    assert r.total_points == 32000
    assert rs.result.score_changes == [0, 32000, 0, -32000]


def test_tenhou_nagashi():
    rs = game().setup_round()
    pool = [Tile(i) for i in range(136)]
    south_river = [t for t in pool if t.is_yaochu][:18]
    pool = [t for t in pool if t not in south_river]
    random.shuffle(pool)
    for i, p in enumerate(rs.players):
        p.hand.closed_tiles = pool[:13]
        del pool[:13]
        if i == 1:
            p.hand.discard_pool = south_river
        else:
            n = 18 if i == 0 else 17
            p.hand.discard_pool = pool[:n]
            del pool[:n]
            assert any(not t.is_yaochu for t in p.hand.discard_pool)
        p.hand.discard_called = [False] * len(p.hand.discard_pool)
    assert len(pool) == 14
    rs.wall.live_wall = []
    rs.wall.dead_wall = pool
    rs.process_exhaustive_draw()
    assert rs.result.score_changes == [-4000, 8000, -2000, -2000]


def test_three_seats_config_does_not_crash_on_deal():
    try:
        g = GameState(GameConfig(num_players=3), list("ABC"), EventBus())
    except ValueError:
        return  # Explicit config rejection is fine, index errors are not.
    rs = g.setup_round()
    rs.deal_tiles()
    assert rs.num_players == len(g.players) == 3 and rs.is_sanma
