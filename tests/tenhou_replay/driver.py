"""Feed XML decisions to the production turn loop and check its settlements."""

from collections import deque

from mahjong.core.player_state import Wind
from mahjong.core.tile import Tile
from mahjong.core.wall import Wall
from mahjong.engine.action import Action
from mahjong.engine.action import ActionType as A
from mahjong.engine.event import EventBus, EventType
from mahjong.engine.game import GameConfig, GameState
from mahjong.engine.round import run_round

from .parser import EventType as E
from .verifier import ReplayVerificationError, verify_agari_score, verify_yaku
from .wall_builder import build_wall


def check(actual, expected, label):
    if actual != expected:
        raise ReplayVerificationError(f"{label}: engine={actual}, XML={expected}")


def _changes(sc, count):
    return [sc[2 * i + 1] * 100 for i in range(count)]


def _verify_ryuukyoku(rs, rd, event, step_desc):
    result = rs.result
    if result is None or not result.is_draw:
        raise ReplayVerificationError(f"{step_desc}: expected a completed draw")
    if not event.ryuukyoku_sc and event.ryuukyoku_type == "exhaustive":
        raise ReplayVerificationError(f"{step_desc}: missing draw payments")
    if event.ryuukyoku_sc:
        check(
            result.score_changes,
            _changes(event.ryuukyoku_sc, rs.num_players),
            step_desc + " draw payments",
        )
    kinds = {
        "yao9": "kyuushu",
        "kaze4": "4wind",
        "reach4": "4riichi",
        "kan4": "4kan",
        "ron3": "triple_ron",
        "nm": "nagashi",
    }
    check(
        result.draw_type,
        kinds.get(event.ryuukyoku_type, event.ryuukyoku_type),
        step_desc + " draw type",
    )
    if event.ryuukyoku_hai and result.draw_type == "exhaustive":
        check(
            result.tenpai_players,
            [i for i, h in enumerate(event.ryuukyoku_hai) if h],
            step_desc + " tenpai",
        )


def _same_kind(tiles, ids):
    return sorted(t.name for t in tiles) == sorted(Tile(i).name for i in ids)


class Script:
    """XML has no explicit pass actions. Only consume decisions for this seat."""

    def __init__(self, rd, bus):
        self.queue = deque(
            e for e in rd.events if e.event_type not in (E.RIICHI_SCORE, E.AGARI, E.RYUUKYOKU)
        )
        self.wins = [e for e in rd.events if e.event_type == E.AGARI]
        self.draw = next((e for e in rd.events if e.event_type == E.RYUUKYOKU), None)
        self.accepted = []
        self.moves = 0
        self.dora_steps = []
        bus.subscribe(EventType.DRAW, self.on_move)
        bus.subscribe(EventType.DISCARD, self.on_move)
        bus.subscribe(
            EventType.DORA_REVEAL, lambda e: self.dora_steps.append((self.moves, e.data["tile"].id))
        )
        bus.subscribe(EventType.DRAW, self.on_draw)
        bus.subscribe(EventType.RIICHI_ACCEPTED, lambda e: self.accepted.append(e.data["player"]))

    def on_move(self, event):
        self.moves += 1

    def on_draw(self, event):
        if not self.queue:
            raise ReplayVerificationError("Unexpected draw after last XML decision")
        expected = self.queue.popleft()
        check(
            (E.DRAW, event.data["player"], event.data["tile"].id),
            (expected.event_type, expected.player, expected.tile_id),
            "draw",
        )

    def choose(self, seat, options):
        if not self.queue:
            if any(e.agari_who == seat for e in self.wins):
                return Action(A.TSUMO if options.can_discard else A.RON, seat)
            if self.draw and self.draw.ryuukyoku_type == "yao9" and options.can_discard:
                return Action(A.KYUUSHU, seat)
            if self.draw and self.draw.ryuukyoku_type == "ron3" and options.can_ron:
                return Action(A.RON, seat)
            return Action(A.SKIP, seat)

        event = self.queue[0]
        if event.player != seat or event.event_type == E.DRAW:
            return Action(A.SKIP, seat)
        self.queue.popleft()
        riichi = event.event_type == E.RIICHI_DECLARE
        if riichi:
            event = self.queue.popleft()
            check((event.player, event.event_type), (seat, E.DISCARD), "riichi discard")
        if event.event_type == E.DISCARD:
            tiles = options.riichi_candidates if riichi else options.can_discard
            expected = Tile(event.tile_id)
            # Equal non-red copies can be interchanged by a deduplicated call.
            tile = next((t for t in tiles if t == expected), None)
            if tile is None:
                tile = next((t for t in tiles if t.name == expected.name), None)
            if tile is not None:
                return (
                    Action(A.RIICHI, seat, riichi_discard=tile)
                    if riichi
                    else Action(A.DISCARD, seat, tile=tile)
                )
        if event.event_type == E.MELD:
            dm = event.decoded_meld
            kind = dm.meld_type.value
            if kind == "kita":
                return Action(A.KITA, seat)
            if kind == "ankan":
                for group in options.can_ankan:
                    if _same_kind(group, dm.tiles_136):
                        return Action(A.ANKAN, seat, tile=group[0])
            if kind == "kakan":
                for tile in options.can_shouminkan:
                    if tile.id in dm.tiles_136:
                        return Action(A.SHOUMINKAN, seat, tile=tile)
            for meld in options.can_pon + options.can_chi + options.can_daiminkan:
                if (
                    meld.meld_type.value == kind
                    and _same_kind(meld.tiles, dm.tiles_136)
                    and meld.called_tile.name == Tile(dm.called_tile_136).name
                ):
                    return Action(A(kind), seat, meld=meld)
        raise ReplayVerificationError(f"Illegal XML decision for seat {seat}: {event}")


def prepare_round(rd):
    """Only the known wall and the initial state are injected."""
    bus = EventBus()
    game = GameState(
        GameConfig(is_sanma=rd.is_sanma, is_tonpuu=rd.is_tonpuu),
        list("ABCD")[: rd.num_players],
        bus,
    )
    game.round_wind = Wind(rd.round_number // 4)
    game.round_number = rd.dealer
    game.riichi_sticks, game.honba = rd.riichi_sticks, rd.honba
    rs = game.setup_round()
    live, dead, revealed = build_wall(rd)
    rs.wall = Wall.from_tiles(live, dead, rd.is_sanma, revealed)
    for i, player in enumerate(rs.players):
        player.score = rd.scores[i]
        player.hand.closed_tiles = sorted(Tile(t) for t in rd.hands[i])
    return game, rs


def replay_round(rd, round_index=0, following=None):
    game, rs = prepare_round(rd)
    script = Script(rd, game.event_bus)
    label = f"hand {round_index}"
    result = run_round(rs, script.choose, deal=False)
    check(len(script.queue), 0, label + " unconsumed events")
    check(
        script.accepted,
        [e.player for e in rd.events if e.event_type == E.RIICHI_SCORE],
        label + " accepted riichi",
    )
    actual_sources = []
    for player in rs.players:
        for meld in player.hand.melds:
            if meld.from_player is not None:
                actual_sources.append((player.seat, meld.called_tile.name, meld.from_player))
    expected_sources = []
    for e in rd.events:
        dm = e.decoded_meld
        if dm and dm.meld_type.value in ("pon", "chi", "daiminkan"):
            expected_sources.append(
                (e.player, Tile(dm.called_tile_136).name, (e.player + dm.from_who_relative) % 4)
            )
    check(sorted(actual_sources), sorted(expected_sources), label + " call sources")
    check(script.dora_steps, rd.dora_steps, label + " dora timing")
    if script.draw:
        _verify_ryuukyoku(rs, rd, script.draw, label)
    else:
        check(sorted(result.winners), sorted(e.agari_who for e in script.wins), label + " winners")
        if not script.wins:
            raise ReplayVerificationError(label + " has no terminal event")
        changes = [0] * rd.num_players
        for event in script.wins:
            seat = event.agari_who
            score = dict(result.score_results)[seat]
            check(seat if score.is_tsumo else result.loser, event.agari_from, label + " source")
            if event.winning_hand is not None:
                concealed = list(rs.players[seat].hand.closed_tiles)
                if not score.is_tsumo:
                    concealed.append(result.win_tile)
                check(_same_kind(concealed, event.winning_hand), True, label + " winning hand")
            check(result.win_tile.name, Tile(event.agari_machi).name, label + " winning tile")
            if event.agari_dora:
                check([t.id for t in rs.wall.dora_indicators], event.agari_dora, label + " dora")
            if event.agari_uradora:
                check(
                    [t.id for t in rs.wall.uradora_indicators],
                    event.agari_uradora,
                    label + " ura dora",
                )
            bonus = score.honba * (rd.num_players - 1) * 100
            verify_agari_score(event.agari_ten, score.fu, score.total_points - bonus, label)
            verify_yaku(event, score, label)
            for i, value in enumerate(_changes(event.agari_sc, rd.num_players)):
                changes[i] += value
        check(result.score_changes, changes, label + " payments")
    if rd.final_scores is not None:
        check(following is None, True, label + " unexpected owari")
        game.advance_round(result)
        check(game.is_finished, True, label + " missing end")
        check(game.final_scores, rd.final_scores, label + " final scores")
    elif following is not None:
        game.advance_round(result)
        check(game.is_finished, False, label + " premature game end")
        check([p.score for p in game.players], following.scores[: rs.num_players], "next scores")
        check(game.riichi_sticks, following.riichi_sticks, "next deposits")
        check(game.dealer_seat, following.dealer, "next dealer")
        check(game.round_wind.value, following.round_number // 4, "next wind")
        check(game.honba, following.honba, "next honba")
    return rs


def replay_game(rounds):
    for i, rd in enumerate(rounds):
        following = rounds[i + 1] if i + 1 < len(rounds) else None
        replay_round(rd, i, following)
