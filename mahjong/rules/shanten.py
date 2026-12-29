"""Shanten (向聴数) calculation.

Shanten = minimum number of tiles needed to reach tenpai (waiting to win).
-1 means already a complete hand (agari).
0 means tenpai (one tile away).
"""

from functools import lru_cache
from typing import List


def shanten(tiles_34: List[int]) -> int:
    """Calculate minimum shanten number across all hand forms."""
    return _shanten_cached(tuple(tiles_34))


@lru_cache(maxsize=65536)
def _shanten_cached(key: tuple) -> int:
    tiles_34 = list(key)
    return min(
        shanten_standard(tiles_34),
        shanten_chiitoi(tiles_34),
        shanten_kokushi(tiles_34),
    )


@lru_cache(maxsize=32768)
def _groups(counts: tuple) -> tuple:
    """Pareto frontier of (complete sets, partial sets, pair reserved as head).

    Split by suit so repeated shapes are shared between AI discard simulations.
    Honors form pairs and triplets only.
    """
    i = next((i for i, n in enumerate(counts) if n), None)
    if i is None:
        return ((0, 0, 0),)

    best = {}

    def take(indices, m=0, t=0, h=0):
        rest = list(counts)
        for index in indices:
            rest[index] -= 1
        for sets, partial, head in _groups(tuple(rest)):
            if head + h <= 1 and sets + m <= 4:
                key = sets + m, head + h
                best[key] = max(best.get(key, 0), partial + t)

    take((i,))
    if counts[i] >= 3:
        take((i, i, i), m=1)
    if counts[i] >= 2:
        take((i, i), h=1)
        take((i, i), t=1)
    if len(counts) == 9:
        for j in range(i + 1, min(i + 3, 9)):
            if counts[j]:
                take((i, j), t=1)
        if i <= 6 and counts[i + 1] and counts[i + 2]:
            take((i, i + 1, i + 2), m=1)

    return tuple((m, t, h) for (m, h), t in best.items())


def shanten_standard(tiles_34: List[int]) -> int:
    """Shanten of the concealed portion, including single-tile tanki waits."""
    total = sum(tiles_34)
    if not 1 <= total <= 14:
        return 8
    needed = 4 - (14 - total) // 3
    states = {(0, 0): 0}
    for start in (0, 9, 18, 27):
        options = _groups(tuple(tiles_34[start : start + 9]))
        combined = {}
        for (sets, head), partial in states.items():
            for m, t, h in options:
                if head + h <= 1 and sets + m <= needed:
                    key = sets + m, head + h
                    combined[key] = max(combined.get(key, 0), partial + t)
        states = combined
    best = min(2 * (needed - m) - min(t, needed - m) - h for (m, h), t in states.items())
    if best == 0 and total % 3 == 1 and 4 in tiles_34:
        # Four copies in the concealed portion cannot wait for a fifth.
        from mahjong.rules.agari import get_waiting_tiles

        if not get_waiting_tiles(tiles_34):
            return 1
    return best


def shanten_chiitoi(tiles_34: List[int]) -> int:
    """Shanten for seven pairs (七対子).

    Formula: 6 - (number of pairs).
    Only valid when total=13 or 14 (no melds).
    """
    total = sum(tiles_34)
    if total not in (13, 14):
        return 99  # Not applicable with melds

    pairs = sum(1 for c in tiles_34 if c >= 2)
    # Count unique types that contribute
    kinds = sum(1 for c in tiles_34 if c >= 1)

    s = 6 - pairs
    # If we don't have 7 different types, we need extra tiles
    if kinds < 7:
        s += 7 - kinds
    return s


def shanten_kokushi(tiles_34: List[int]) -> int:
    """Shanten for thirteen orphans (国士無双).

    Formula: 13 - (number of yaochu types) - (1 if any yaochu pair).
    Only valid when total=13 or 14 (no melds).
    """
    total = sum(tiles_34)
    if total not in (13, 14):
        return 99

    yaochu = [0, 8, 9, 17, 18, 26, 27, 28, 29, 30, 31, 32, 33]
    types = sum(1 for idx in yaochu if tiles_34[idx] >= 1)
    has_pair = any(tiles_34[idx] >= 2 for idx in yaochu)

    return 13 - types - (1 if has_pair else 0)
