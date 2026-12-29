"""State mutations for one hand. Decision routing lives in engine.turns."""

from typing import List, Optional, Set

from mahjong.core.meld import Meld, MeldType
from mahjong.core.player_state import PlayerState, Wind
from mahjong.core.tile import Tile
from mahjong.core.wall import Wall
from mahjong.engine.action import Action
from mahjong.engine.event import EventBus, EventType, GameEvent
from mahjong.engine.moves import MoveGeneration
from mahjong.engine.settlement import RoundResult, settle_draw, settle_win
from mahjong.engine.turns import run_round as run_round
from mahjong.rules.agari import is_agari
from mahjong.rules.profile import DEFAULT_RULES, RuleSet
from mahjong.rules.scoring import calculate_score


class RoundState(MoveGeneration):
    """State for a single round of play."""

    def __init__(
        self,
        players: List[PlayerState],
        wall: Wall,
        round_wind: Wind,
        honba: int,
        riichi_sticks: int,
        event_bus: EventBus,
        is_sanma: bool = False,
        rules: RuleSet = DEFAULT_RULES,
    ):
        self.players = players
        self.wall = wall
        self.round_wind = round_wind
        self.honba = honba
        self.riichi_sticks = riichi_sticks
        self.event_bus = event_bus
        self.is_sanma = is_sanma
        self.num_players = 3 if is_sanma else 4

        self.current_player = 0  # Dealer starts
        self.turn_count = 0
        self.first_draw = [True] * self.num_players
        self.kan_count_total = 0
        self.rules = rules
        self.pending_riichi = None
        self.response_kind = "discard"
        if len(players) != self.num_players or any(i != p.seat for i, p in enumerate(players)):
            raise ValueError("Expected one player per seat, ordered by seat")
        self.pending_kan_dora = 0
        self.last_discard: Optional[Tile] = None
        self.last_discard_player: int = -1
        self.is_rinshan = False
        self.is_haitei = False

        # Furiten tracking
        self.temp_furiten: List[Set[int]] = [set() for _ in range(self.num_players)]
        self.riichi_furiten: List[Set[int]] = [set() for _ in range(self.num_players)]

        # Abortive draw tracking
        self.first_discard_winds: List[int] = []  # 34 indices of first discards
        self.riichi_declared_count = 0
        self.deposits = [0] * self.num_players

        # Result
        self.result: Optional[RoundResult] = None
        self.is_finished = False

    def deal_tiles(self):
        """Deal initial hands."""
        for _ in range(13):
            for i in range(self.num_players):
                tile = self.wall.draw()
                if tile:
                    self.players[i].hand.draw(tile)

        for i in range(self.num_players):
            self.players[i].hand.sort_closed()
            self.players[i].hand.draw_tile = None

        self.event_bus.emit(
            GameEvent(
                EventType.ROUND_START,
                {
                    "round_wind": self.round_wind,
                    "honba": self.honba,
                    "dora_indicators": self.wall.dora_indicators,
                },
            )
        )

        self.event_bus.emit(
            GameEvent(
                EventType.DEAL,
                {
                    "players": self.players,
                    "wall": self.wall,
                    "round_wind": self.round_wind.kanji,
                    "honba": self.honba,
                    "riichi_sticks": self.riichi_sticks,
                },
            )
        )

    def _no_calls_made(self) -> bool:
        """Whether no chi/pon/kan (or kita in sanma) has happened this round."""
        no_calls = all(len(p.hand.melds) == 0 for p in self.players)
        if self.is_sanma:
            no_calls = no_calls and all(len(p.kita_tiles) == 0 for p in self.players)
        return no_calls

    def _has_valid_score(self, player_idx, win_tile, is_tsumo, is_chankan=False):
        return self._score(player_idx, win_tile, is_tsumo, is_chankan) is not None

    def _score(self, player_idx, win_tile, is_tsumo, is_chankan=False):
        """Check if a win would produce valid yaku (not just a pattern match)."""
        player = self.players[player_idx]
        hand = player.hand

        if is_tsumo:
            test_hand = hand
        else:
            test_hand = hand.clone()
            test_hand.closed_tiles.append(win_tile)

        return calculate_score(
            hand=test_hand,
            win_tile=win_tile,
            is_tsumo=is_tsumo,
            seat_wind_34=player.seat_wind.index34,
            round_wind_34=self.round_wind.index34,
            is_dealer=player.is_dealer,
            dora_tiles_34=self.wall.get_dora_tiles_34(),
            uradora_tiles_34=self.wall.get_uradora_tiles_34(),
            honba=self.honba,
            is_riichi=hand.is_riichi,
            is_double_riichi=hand.is_double_riichi,
            is_ippatsu=hand.is_ippatsu,
            is_haitei=self.is_haitei if is_tsumo else False,
            is_houtei=not is_tsumo and not is_chankan and self.wall.is_empty,
            is_rinshan=is_tsumo and self.is_rinshan,
            is_chankan=is_chankan,
            is_tenhou=(
                is_tsumo
                and player.is_dealer
                and self.first_draw[player_idx]
                and self._no_calls_made()
            ),
            is_chiihou=(
                is_tsumo
                and not player.is_dealer
                and self.first_draw[player_idx]
                and self._no_calls_made()
            ),
            is_sanma=self.is_sanma,
            kita_count=len(player.kita_tiles),
        )

    def process_draw(self, player_idx: int) -> Optional[Tile]:
        """Draw a tile for a player. Returns None if wall is empty."""
        if self.wall.is_empty:
            return None

        # Low-level callers advancing directly to the next draw have also
        # closed the previous response window. Acceptance is idempotent.
        self.accept_riichi()
        self.is_rinshan = False
        self.is_haitei = self.wall.remaining == 1
        tile = self.wall.draw()
        if tile:
            self.players[player_idx].hand.draw(tile)
            self.event_bus.emit(
                GameEvent(
                    EventType.DRAW,
                    {
                        "player": player_idx,
                        "tile": tile,
                    },
                )
            )
        return tile

    def process_rinshan_draw(self, player_idx: int) -> Optional[Tile]:
        """Draw a rinshan tile after kan."""
        tile = self.wall.draw_rinshan()
        self.is_haitei = False
        self.response_kind = "discard"
        self.last_discard, self.last_discard_player = None, -1
        if tile:
            self.players[player_idx].hand.draw(tile)
            self.is_rinshan = True
            self.event_bus.emit(
                GameEvent(
                    EventType.DRAW,
                    {
                        "player": player_idx,
                        "tile": tile,
                        "is_rinshan": True,
                    },
                )
            )
        return tile

    def process_discard(self, player_idx: int, tile: Tile):
        """Process a discard action."""
        hand = self.players[player_idx].hand
        is_tsumogiri = tile == hand.draw_tile
        self._reveal_pending()
        hand.discard(tile, is_tsumogiri)
        self.response_kind = "discard"

        self.last_discard = tile
        self.last_discard_player = player_idx
        self.is_rinshan = False

        # Cancel only the discarding player's own ippatsu.
        # Other players' ippatsu is cancelled by calls (chi/pon/kan), not discards.
        # A new declaration gains ippatsu only upon acceptance.
        if self.players[player_idx].hand.is_ippatsu:
            self.players[player_idx].hand.is_ippatsu = False

        # Track first discards for 4-wind abort
        if self.first_draw[player_idx]:
            self.first_draw[player_idx] = False
            self.first_discard_winds.append(tile.index34)

        self.event_bus.emit(
            GameEvent(
                EventType.DISCARD,
                {
                    "player": player_idx,
                    "tile": tile,
                    "is_tsumogiri": is_tsumogiri,
                },
            )
        )

    def process_call(self, action: Action):
        """Process a meld call (chi/pon/daiminkan)."""
        player_idx = action.player
        hand = self.players[player_idx].hand
        meld = action.meld

        # Cancel all ippatsu
        for p in self.players:
            p.hand.is_ippatsu = False

        # Move tiles from hand into the meld (the called tile stays external)
        for t in meld.tiles:
            if t != meld.called_tile:
                hand.closed_tiles.remove(t)
        hand.draw_tile = None
        hand.add_meld(meld)

        # Mark the claimed discard in the discarder's pool
        if self.last_discard_player >= 0:
            discarder_hand = self.players[self.last_discard_player].hand
            if discarder_hand.discard_pool:
                discarder_hand.discard_called[-1] = True

        if meld.meld_type == MeldType.DAIMINKAN:
            self._register_kan(player_idx, meld)
        else:
            event_type = EventType.CHI if meld.meld_type == MeldType.CHI else EventType.PON
            self.event_bus.emit(
                GameEvent(
                    event_type,
                    {
                        "player": player_idx,
                        "meld": meld,
                    },
                )
            )

    def process_ankan(self, player_idx: int, tiles: List[Tile]):
        """Process an ankan (closed kan)."""
        hand = self.players[player_idx].hand
        for t in tiles:
            hand.closed_tiles.remove(t)
        hand.draw_tile = None
        meld = Meld(MeldType.ANKAN, tuple(tiles))
        hand.add_meld(meld)
        self._register_kan(player_idx, meld)

    def process_shouminkan(self, player_idx: int, tile: Tile):
        """Process a shouminkan (added kan / promote pon)."""
        hand = self.players[player_idx].hand
        # Validate the target pon before mutating the hand.
        for i, meld in enumerate(hand.melds):
            if meld.meld_type == MeldType.PON and meld.tile_index34 == tile.index34:
                new_meld = Meld(
                    MeldType.SHOUMINKAN,
                    meld.tiles + (tile,),
                    meld.called_tile,
                    meld.from_player,
                )
                hand.closed_tiles.remove(tile)
                hand.draw_tile = None
                hand.melds[i] = new_meld
                break
        else:
            raise ValueError("No matching pon for added kan")

        self._register_kan(player_idx, new_meld)

    @property
    def can_kan(self):
        return self.kan_count_total < 4 and self.wall.can_replace

    @property
    def four_kan_pending(self):
        return (
            self.rules.abort_four_kans
            and self.kan_count_total == 4
            and sum(any(m.is_kan for m in p.hand.melds) for p in self.players) > 1
        )

    def _reveal_pending(self):
        while self.pending_kan_dora:
            self.pending_kan_dora -= 1
            self.wall.reveal_new_dora()
            self.event_bus.emit(
                GameEvent(
                    EventType.DORA_REVEAL,
                    {
                        "player": self.current_player,
                        "tile": self.wall.dora_indicators[-1],
                    },
                )
            )

    def _register_kan(self, player_idx, meld):
        self._reveal_pending()
        self.kan_count_total += 1
        self.pending_kan_dora += 1
        for player in self.players:
            player.hand.is_ippatsu = False
        self.event_bus.emit(GameEvent(EventType.KAN, {"player": player_idx, "meld": meld}))
        if not meld.is_open or not self.rules.delayed_open_kan_dora:
            self._reveal_pending()

    def process_riichi(self, player_idx: int, discard_tile: Tile):
        """Declare intent. A ron on this discard voids the deposit."""
        double = self.first_draw[player_idx] and self._no_calls_made()
        self.pending_riichi = (player_idx, double)
        self.event_bus.emit(
            GameEvent(
                EventType.RIICHI_DECLARE,
                {
                    "player": player_idx,
                    "is_double": double,
                },
            )
        )
        self.process_discard(player_idx, discard_tile)

    def accept_riichi(self):
        if self.pending_riichi is None:
            return
        seat, double = self.pending_riichi
        self.pending_riichi = None
        player = self.players[seat]
        player.score -= 1000
        self.deposits[seat] = 1000
        self.riichi_sticks += 1
        self.riichi_declared_count += 1
        hand = player.hand
        hand.is_riichi = hand.is_ippatsu = True
        hand.is_double_riichi = double
        hand.riichi_discard_index = len(hand.discard_pool) - 1
        self.event_bus.emit(
            GameEvent(
                EventType.RIICHI_ACCEPTED,
                {
                    "player": seat,
                    "is_double": double,
                },
            )
        )

    def process_tsumo(self, player_idx):
        tile = self.players[player_idx].hand.draw_tile
        if tile is None:
            return None
        score = self._score(player_idx, tile, True)
        if score:
            self.result = settle_win(self, [(player_idx, score)], tile=tile)
            self.is_finished = True
            self.event_bus.emit(
                GameEvent(
                    EventType.TSUMO,
                    {
                        "player": player_idx,
                        "score_result": score,
                        "tile": tile,
                    },
                )
            )
        return score

    def process_ron(self, winner_idx, loser_idx, win_tile, is_chankan=False):
        return self._score(winner_idx, win_tile, False, is_chankan)

    def process_ron_result(self, winners, loser_idx, win_tile=None):
        self.pending_riichi = None
        self.result = settle_win(self, winners, loser_idx, win_tile)
        self.is_finished = True
        for seat, score in self.result.score_results:
            self.event_bus.emit(
                GameEvent(
                    EventType.RON,
                    {
                        "player": seat,
                        "from_player": loser_idx,
                        "score_result": score,
                        "tile": win_tile,
                        "source": self.response_kind,
                    },
                )
            )

    def process_exhaustive_draw(self):
        self.result = settle_draw(self)
        self.is_finished = True
        self.event_bus.emit(
            GameEvent(
                EventType.EXHAUSTIVE_DRAW,
                {
                    "tenpai_players": self.result.tenpai_players,
                    "nagashi_players": self.result.nagashi_players,
                },
            )
        )

    def process_abortive_draw(self, draw_type):
        self.pending_riichi = None
        self.result = settle_draw(self, draw_type)
        self.is_finished = True
        self.event_bus.emit(GameEvent(EventType.ABORTIVE_DRAW, {"type": draw_type}))

    def check_abortive_draw(self) -> Optional[str]:
        """Check for abortive draw conditions."""
        # Four winds (四風連打) - all 4 first discards are the same wind
        if (
            not self.is_sanma
            and self._no_calls_made()
            and len(self.first_discard_winds) == 4
            and all(w == self.first_discard_winds[0] for w in self.first_discard_winds)
            and 27 <= self.first_discard_winds[0] <= 30
        ):
            return "4wind"

        # Four kans by different players (四開槓)
        if self.four_kan_pending:
            return "4kan"

        if not self.is_sanma and self.riichi_declared_count == 4:
            return "4riichi"

        return None

    def update_temp_furiten(self, discard_player: int, discard_tile: Tile):
        """Update temporary furiten for all other players."""
        tile_34 = discard_tile.index34
        for i in range(self.num_players):
            if i != discard_player:
                counts = self.players[i].hand.to_34_array()
                counts[tile_34] += 1
                if counts[tile_34] <= 4 and is_agari(counts):
                    self.temp_furiten[i].add(tile_34)
                    if self.players[i].hand.is_riichi:
                        self.riichi_furiten[i].add(tile_34)

    def clear_temp_furiten(self, player_idx: int):
        """Clear temporary furiten when a player draws."""
        if not self.players[player_idx].hand.is_riichi:
            self.temp_furiten[player_idx].clear()

    def next_player(self, current: int) -> int:
        """Get the next player index."""
        return (current + 1) % self.num_players

    def kita_tile(self, player_idx: int) -> Tile:
        hand = self.players[player_idx].hand
        if hand.draw_tile and hand.draw_tile.index34 == 30:
            return hand.draw_tile
        return next(t for t in hand.closed_tiles if t.index34 == 30)

    def process_kita(self, player_idx: int):
        """Process kita (north tile declaration in sanma)."""
        hand = self.players[player_idx].hand
        north_tile = self.kita_tile(player_idx)
        hand.closed_tiles.remove(north_tile)
        hand.draw_tile = None
        self.players[player_idx].kita_tiles.append(north_tile)
        # A successful extraction closes the delayed open-kan window before the next draw.
        self._reveal_pending()

        # Cancel all ippatsu
        for p in self.players:
            p.hand.is_ippatsu = False

        self.event_bus.emit(
            GameEvent(
                EventType.KITA,
                {
                    "player": player_idx,
                    "tile": north_tile,
                },
            )
        )
