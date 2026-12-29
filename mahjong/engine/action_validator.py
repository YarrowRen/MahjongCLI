"""Build canonical actions separate from the options exposed to a player."""

from mahjong.core.meld import MeldType
from mahjong.engine.action import Action
from mahjong.engine.action import ActionType as A


def legal_actions(options):
    seat = options.player
    if not options.can_discard:
        yield Action(A.SKIP, seat)
    for kind, enabled in (
        (A.TSUMO, options.can_tsumo),
        (A.RON, options.can_ron),
        (A.KITA, options.can_kita),
        (A.KYUUSHU, options.can_kyuushu),
    ):
        if enabled:
            yield Action(kind, seat)
    for tile in options.can_discard:
        yield Action(A.DISCARD, seat, tile=tile)
    if options.can_riichi:
        for tile in options.riichi_candidates:
            yield Action(A.RIICHI, seat, riichi_discard=tile)
    for group in options.can_ankan:
        yield Action(A.ANKAN, seat, tile=group[0])
    for tile in options.can_shouminkan:
        yield Action(A.SHOUMINKAN, seat, tile=tile)
    for kind, melds in (
        (A.CHI, options.can_chi),
        (A.PON, options.can_pon),
        (A.DAIMINKAN, options.can_daiminkan),
    ):
        for meld in melds:
            yield Action(kind, seat, meld=meld)


def request_action(choose, options):
    seat = options.player
    candidates = tuple(legal_actions(options))
    action = choose(options.player, options)
    if isinstance(action, Action):
        if action.action_type == A.RIICHI and action.riichi_discard is None:
            action = Action(A.RIICHI, action.player, riichi_discard=action.tile)
        for candidate in candidates:
            if candidate == action:
                return candidate
    raise ValueError(f"Illegal action for seat {seat}")


def post_call_discards(hand, meld, rules):
    """Called tile and the opposite end of a called run are forbidden."""
    used = set(meld.tiles) - {meld.called_tile}
    forbidden = set()
    if not rules.allow_kuikae:
        called = meld.called_tile.index34
        forbidden.add(called)
        if meld.meld_type == MeldType.CHI:
            start = min(t.index34 for t in meld.tiles)
            if called == start and called % 9 < 6:
                forbidden.add(called + 3)
            elif called == start + 2 and called % 9 > 2:
                forbidden.add(called - 3)
    return [t for t in hand.closed_tiles if t not in used and t.index34 not in forbidden]
