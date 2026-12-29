"""Tile definition with dual encoding (136/34) and red dora support."""

from dataclasses import dataclass
from enum import IntEnum
from typing import List


class TileSuit(IntEnum):
    MAN = 0   # 万子
    PIN = 1   # 筒子
    SOU = 2   # 索子
    WIND = 3  # 风牌
    DRAGON = 4  # 三元牌


# Red dora tile IDs (in 136 encoding)
RED_FIVE_MAN = 16    # 赤5m - the first 5m (id 16 among 5m: 16,17,18,19)
RED_FIVE_PIN = 52    # 赤5p
RED_FIVE_SOU = 88    # 赤5s
RED_DORA_IDS = {RED_FIVE_MAN, RED_FIVE_PIN, RED_FIVE_SOU}

# Yaochu (terminal + honor) tile indices in 34 encoding
YAOCHU_INDICES = [0, 8, 9, 17, 18, 26, 27, 28, 29, 30, 31, 32, 33]

# Tile names for 34 encoding
TILE_NAMES_34 = [
    "1m", "2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m",
    "1p", "2p", "3p", "4p", "5p", "6p", "7p", "8p", "9p",
    "1s", "2s", "3s", "4s", "5s", "6s", "7s", "8s", "9s",
    "東", "南", "西", "北", "白", "發", "中",
]


@dataclass(frozen=True, slots=True, init=False, eq=False)
class Tile:
    """Immutable tile with 136 encoding (unique identity) and 34 encoding (algorithm use)."""
    _id: int
    _index34: int
    _suit: TileSuit
    _number: int
    _is_red: bool

    def __init__(self, tile_id: int):
        if not isinstance(tile_id, int) or not 0 <= tile_id < 136:
            raise ValueError(f"tile_id must be 0..135, got {tile_id}")
        index = tile_id // 4
        if index < 27:
            suit, number = TileSuit(index // 9), index % 9 + 1
        elif index < 31:
            suit, number = TileSuit.WIND, index - 26
        else:
            suit, number = TileSuit.DRAGON, index - 30
        object.__setattr__(self, "_id", tile_id)
        object.__setattr__(self, "_index34", index)
        object.__setattr__(self, "_suit", suit)
        object.__setattr__(self, "_number", number)
        object.__setattr__(self, "_is_red", tile_id in RED_DORA_IDS)

    @property
    def id(self) -> int:
        return self._id

    @property
    def index34(self) -> int:
        return self._index34

    @property
    def suit(self) -> TileSuit:
        return self._suit

    @property
    def number(self) -> int:
        return self._number

    @property
    def is_red(self) -> bool:
        return self._is_red

    @property
    def is_honor(self) -> bool:
        return self._suit in (TileSuit.WIND, TileSuit.DRAGON)

    @property
    def is_terminal(self) -> bool:
        return not self.is_honor and self._number in (1, 9)

    @property
    def is_yaochu(self) -> bool:
        return self.is_honor or self.is_terminal

    @property
    def is_number_tile(self) -> bool:
        return self._suit in (TileSuit.MAN, TileSuit.PIN, TileSuit.SOU)

    @property
    def name(self) -> str:
        if self._is_red:
            suit_char = {TileSuit.MAN: 'm', TileSuit.PIN: 'p', TileSuit.SOU: 's'}
            return f"0{suit_char[self._suit]}"
        return TILE_NAMES_34[self._index34]

    def __repr__(self):
        return f"Tile({self.name})"

    def __eq__(self, other):
        if isinstance(other, Tile):
            return self._id == other._id
        return NotImplemented

    def __hash__(self):
        return self._id

    def __lt__(self, other):
        if isinstance(other, Tile):
            if self._index34 != other._index34:
                return self._index34 < other._index34
            return self._id < other._id
        return NotImplemented


def tile_id_to_34(tile_id: int) -> int:
    """Convert 136 encoding to 34 encoding."""
    return tile_id // 4


def tile_34_to_name(index34: int) -> str:
    """Get tile name from 34 encoding."""
    return TILE_NAMES_34[index34]


def tiles_to_34_array(tiles: List[Tile]) -> List[int]:
    """Convert list of tiles to 34-length count array."""
    arr = [0] * 34
    for t in tiles:
        arr[t.index34] += 1
    return arr


def tile_34_array_from_ids(tile_ids: List[int]) -> List[int]:
    """Convert list of 136 tile IDs to 34-length count array."""
    arr = [0] * 34
    for tid in tile_ids:
        arr[tid // 4] += 1
    return arr


# Pre-create all 136 tiles
ALL_TILES_136 = [Tile(i) for i in range(136)]


def next_tile_index(index34: int, is_sanma: bool = False) -> int:
    """Get the 'next' tile index for dora indicator calculation.

    For number tiles: wraps 9->1 (sanma man: 1m indicator -> 9m dora, skipping 2-8)
    For wind: 東→南→西→北→東
    For dragon: 白→發→中→白
    """
    if index34 < 9:
        # Man tiles
        if is_sanma:
            # In sanma, 1m->9m, 9m->1m (skip 2-8m)
            if index34 == 0:
                return 8
            elif index34 == 8:
                return 0
            else:
                return (index34 + 1) % 9
        else:
            return (index34 + 1) % 9
    elif index34 < 18:
        # Pin tiles
        return 9 + (index34 - 9 + 1) % 9
    elif index34 < 27:
        # Sou tiles
        return 18 + (index34 - 18 + 1) % 9
    elif index34 < 31:
        # Wind tiles: 27=東,28=南,29=西,30=北
        return 27 + (index34 - 27 + 1) % 4
    else:
        # Dragon tiles: 31=白,32=發,33=中
        return 31 + (index34 - 31 + 1) % 3


def parse_tile_str(name: str) -> Tile:
    """Decode one stable log symbol. Normal fives always exclude the red ID."""
    if name in ("0m", "0p", "0s"):
        return ALL_TILES_136[16 + 36 * "mps".index(name[1])]
    first = TILE_NAMES_34.index(name) * 4
    return ALL_TILES_136[first + (first in RED_DORA_IDS)]


def make_tiles_from_string(s: str) -> List[Tile]:
    """Parse 123m456p789s東南西北, allocating distinct physical copies per hand."""
    used = set()
    result = []
    digits = ""
    for ch in s:
        if ch.isspace():
            continue
        if ch in "0123456789":
            digits += ch
            continue
        if ch in "mps" and digits:
            names = [n + ch for n in digits]
            digits = ""
        elif not digits and ch in TILE_NAMES_34[27:]:
            names = [ch]
        else:
            raise ValueError(f"Invalid tile group in {s!r}")
        for name in names:
            first = parse_tile_str(name)
            tile_id = first.id
            while tile_id in used:
                tile_id += 1
            if tile_id // 4 != first.index34 or (first.is_red and tile_id != first.id):
                raise ValueError(f"Too many copies of {name} in {s!r}")
            used.add(tile_id)
            result.append(ALL_TILES_136[tile_id])
    if digits:
        raise ValueError(f"Missing suit in {s!r}")
    return result
