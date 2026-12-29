"""Replay state reconstruction from logged actions.

GameLogger records stable tile strings ("5m", "0m" for red five, kanji
honors) and the full post-shuffle wall as 136-encoding ids. This module
rebuilds per-step board states by applying logged actions in order.

No UI dependencies: rendering lives in mahjong/ui/replay_screen.py.
"""

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from mahjong.core.tile import ALL_TILES_136, Tile, next_tile_index, parse_tile_str


def _tiles(info):
    if "tile_ids" in info:
        return [Tile(i) for i in info["tile_ids"]]
    return [parse_tile_str(name) for name in info["tiles"]]


@dataclass
class ReplayMeld:
    """A meld as reconstructed from the log."""

    kind: str  # "chi" / "pon" / "ankan" / "daiminkan" / "shouminkan"
    tiles: List[Tile]
    from_player: Optional[int] = None
    called_tile: Optional[Tile] = None


@dataclass
class PlayerReplay:
    """One player's visible state at the current replay step."""

    seat: int
    name: str
    is_dealer: bool = False
    closed: List[Tile] = field(default_factory=list)
    draw_tile: Optional[Tile] = None
    discards: List[Tile] = field(default_factory=list)
    discard_called: List[bool] = field(default_factory=list)
    melds: List[ReplayMeld] = field(default_factory=list)
    is_riichi: bool = False
    riichi_index: int = -1
    kita_count: int = 0

    def remove(self, tile: Tile):
        try:
            self.closed.remove(tile)
        except ValueError as exc:
            raise ValueError(f"replay desync: {self.name} has no {tile.name}") from exc


class RoundReplay:
    """Step-by-step state reconstruction for one logged round.

    Usage:
        rr = RoundReplay(round_data, player_names, is_sanma)
        rr.goto(n)       # state after the first n actions (0 = after deal)
        rr.players, rr.dora_indicators, rr.remaining, ...
    """

    def __init__(self, round_data: dict, player_names: List[str], is_sanma: bool = False):
        self.data = round_data
        self.player_names = list(player_names)
        self.is_sanma = is_sanma
        self.actions: List[dict] = round_data.get("actions", [])
        self.result: Optional[dict] = round_data.get("result")

        wall_ids = round_data["wall"]["tile_ids"]
        self._dead_wall = [ALL_TILES_136[i] for i in wall_ids[-14:]]
        dealt = sum(len(h["tiles"]) for h in round_data["initial_hands"].values())
        self._initial_live = round_data.get("remaining", len(wall_ids) - 14 - dealt)
        self.version = round_data.get("version", 1)

        self.step = 0
        self.players: List[PlayerReplay] = []
        self.remaining = 0
        self.kan_count = 0
        self.last_discard: Optional[Tuple[int, str]] = None  # (seat, tile_str)
        self._pending_riichi: set = set()
        self.reset()

    # ------------------------------------------------------------------
    # State construction
    # ------------------------------------------------------------------

    def reset(self):
        """Back to the post-deal state (step 0)."""
        self.players = []
        hands = self.data["initial_hands"]
        for name in self.player_names:
            info = hands[name]
            p = PlayerReplay(seat=info["seat"], name=name, is_dealer=info.get("is_dealer", False))
            p.closed = sorted(_tiles(info))
            self.players.append(p)
        self.players.sort(key=lambda p: p.seat)

        self.remaining = self._initial_live
        self.riichi_sticks = self.data.get("riichi_sticks", 0)
        self.scores = list(self.data.get("scores", []))
        self._revealed = 1
        self.kan_count = 0
        self.last_discard = None
        self._pending_riichi = set()
        self.step = 0

    @property
    def num_steps(self) -> int:
        return len(self.actions)

    def goto(self, n: int):
        """Rebuild the state after the first n actions (clamped to range)."""
        n = max(0, min(n, self.num_steps))
        if n < self.step:
            self.reset()
        while self.step < n:
            self._apply(self.actions[self.step])
            self.step += 1

    @property
    def dora_indicators(self) -> List[Tile]:
        return [self._dead_wall[i * 2] for i in range(self._revealed)]

    @property
    def dora_tiles_34(self) -> List[int]:
        return [next_tile_index(ind.index34, self.is_sanma) for ind in self.dora_indicators]

    @property
    def current_action(self) -> Optional[dict]:
        """The action that produced the current state (None at step 0)."""
        if self.step == 0:
            return None
        return self.actions[self.step - 1]

    @property
    def is_finished(self) -> bool:
        return self.step >= self.num_steps

    # ------------------------------------------------------------------
    # Action application
    # ------------------------------------------------------------------

    def _apply(self, action: dict):
        kind = action["action"]
        seat = action["seat"]
        p = self.players[seat]

        if kind in ("draw", "discard", "kita"):
            tile = (
                Tile(action["tile_id"])
                if "tile_id" in action
                else parse_tile_str(action.get("tile", "北"))
            )
        if kind == "draw":
            p.closed.append(tile)
            p.draw_tile = tile
            if self.version >= 2 or not action.get("is_rinshan"):
                self.remaining -= 1
        elif kind == "discard":
            p.remove(tile)
            p.discards.append(tile)
            p.discard_called.append(False)
            p.draw_tile = None
            self.last_discard = (seat, tile.name)
            if seat in self._pending_riichi:
                self._accept(p)
                self._pending_riichi.remove(seat)
        elif kind in ("chi", "pon", "daiminkan", "ankan", "shouminkan"):
            tiles = _tiles(action)
            if kind == "shouminkan":
                # The added tile is appended to the original pon by the engine.
                p.remove(tiles[-1])
                meld = next(
                    m for m in p.melds if m.kind == "pon" and m.tiles[0].index34 == tiles[0].index34
                )
                meld.kind, meld.tiles = kind, tiles
            else:
                owned = list(tiles)
                source = called = None
                if kind != "ankan":
                    if self.last_discard is None:
                        raise ValueError("Call without a preceding discard")
                    source = self.last_discard[0]
                    discarder = self.players[source]
                    called = discarder.discards[-1]
                    if self.version >= 2 and (
                        source != action["from_seat"] or called.id != action["called_id"]
                    ):
                        raise ValueError("Call does not match the preceding discard")
                    owned.remove(called)
                    discarder.discard_called[-1] = True
                for tile in owned:
                    p.remove(tile)
                p.melds.append(ReplayMeld(kind, tiles, source, called))
            p.draw_tile = None
            if kind not in ("chi", "pon"):
                self.kan_count += 1
                if self.version == 1:
                    self.remaining -= 1
                    self._revealed += 1
        elif kind == "dora":
            if self._revealed >= 5 or action["tile_id"] != self._dead_wall[self._revealed * 2].id:
                raise ValueError("Dora indicator does not match the wall")
            self._revealed += 1
        elif kind == "riichi":
            if self.version == 1:
                self._pending_riichi.add(seat)
            else:
                self._accept(p)
        elif kind == "kita":
            p.remove(tile)
            p.kita_count += 1
            p.draw_tile = None
        elif kind not in ("tsumo", "ron", "riichi_declare"):
            raise ValueError(f"Unknown action {kind}")

    def _accept(self, player):
        player.is_riichi = True
        player.riichi_index = len(player.discards) - 1
        self.riichi_sticks += 1
        if self.scores:
            self.scores[player.seat] -= 1000
