"""Allocate hand value, honba, responsibility and deposits by seat."""

from dataclasses import replace
from typing import List, Optional, Tuple

from mahjong.core.tile import Tile
from mahjong.rules.agari import get_waiting_tiles
from mahjong.rules.scoring import ScoreResult
from mahjong.rules.yaku import BIG_DRAGONS, BIG_WINDS


class RoundResult:
    """Result of a completed round."""

    def __init__(self, num_players: int = 4):
        self.winners: List[int] = []  # Seat indices of winners
        self.loser: Optional[int] = None  # Seat index of deal-in player
        self.score_results: List[Tuple[int, ScoreResult]] = []  # (seat, result) pairs
        self.deposits = [0] * num_players
        self.score_changes: List[int] = [0] * num_players
        self.is_draw: bool = False
        self.draw_type: str = ""  # "exhaustive", "4kan", "4wind", "4riichi", "kyuushu"
        self.tenpai_players: List[int] = []  # For exhaustive draw
        self.nagashi_players: List[int] = []
        self.dealer_continues: bool = False
        self.riichi_sticks_winner: Optional[int] = None
        # Sticks left on the table after a draw (carried to the next round)
        self.riichi_sticks_on_table: int = 0
        self.win_tile: Optional[Tile] = None

    @property
    def net_changes(self):
        """Net from the beginning of the hand, including accepted deposits."""
        return [v - paid for v, paid in zip(self.score_changes, self.deposits, strict=True)]


def responsibility_seat(hand, score):
    """Find the supplier of the decisive exposed set in meld order."""
    yaku = dict(score.yaku)
    for name, group in ((BIG_DRAGONS, range(31, 34)), (BIG_WINDS, range(27, 31))):
        if name not in yaku:
            continue
        exposed = [m for m in hand.melds if m.tile_index34 in group]
        if len(exposed) == len(group):
            return exposed[-1].from_player
    return None


def _transfer(result, payer, winner, amount):
    result.score_changes[payer] -= amount
    result.score_changes[winner] += amount


def _split_tsumo(result, players, winner, dealer_payment, other_payment):
    for seat, player in enumerate(players):
        if seat != winner:
            _transfer(result, seat, winner, dealer_payment if player.is_dealer else other_payment)


def settle_win(rs, winners, loser=None, tile=None):
    """Winners are ordered from the discarder. Only the nearest gets extras."""
    result = RoundResult(rs.num_players)
    result.deposits = rs.deposits.copy()
    result.loser = loser
    result.win_tile = tile
    if loser is not None:
        winners = sorted(winners, key=lambda w: (w[0] - loser) % rs.num_players)
    for idx, (seat, score) in enumerate(winners):
        player = rs.players[seat]
        if idx and score.honba:
            bonus = score.honba * (rs.num_players - 1) * 100
            score = replace(
                score,
                honba=0,
                ron_payment=score.ron_payment - bonus,
                total_points=score.total_points - bonus,
            )
        result.winners.append(seat)
        result.score_results.append((seat, score))
        result.dealer_continues |= player.is_dealer
        liable = responsibility_seat(player.hand, score) if rs.rules.responsibility else None
        if liable is not None:
            # Ron splits the base value. Honba are charged to the liable seat.
            share = 0
            if loser is not None:
                share = (score.ron_payment - score.honba * (rs.num_players - 1) * 100) // 2
                _transfer(result, loser, seat, share)
            _transfer(result, liable, seat, score.total_points - share)
        elif loser is None:
            _split_tsumo(result, rs.players, seat, score.dealer_payment, score.non_dealer_payment)
        else:
            _transfer(result, loser, seat, score.ron_payment)
    first = result.winners[0]
    result.riichi_sticks_winner = first
    result.score_changes[first] += rs.riichi_sticks * 1000
    return result


def settle_draw(rs, kind="exhaustive"):
    result = RoundResult(rs.num_players)
    result.deposits = rs.deposits.copy()
    result.is_draw = True
    result.draw_type = kind
    result.riichi_sticks_on_table = rs.riichi_sticks
    if kind != "exhaustive":
        result.dealer_continues = True
        return result

    for seat, player in enumerate(rs.players):
        hand = player.hand
        if get_waiting_tiles(hand.to_34_array()):
            result.tenpai_players.append(seat)
            result.dealer_continues |= player.is_dealer
        if (
            rs.rules.nagashi_mangan
            and hand.discard_pool
            and all(t.is_yaochu for t in hand.discard_pool)
            and not any(hand.discard_called)
        ):
            result.draw_type = "nagashi"
            result.nagashi_players.append(seat)
            _split_tsumo(result, rs.players, seat, 4000, 4000 if player.is_dealer else 2000)

    n = len(result.tenpai_players)
    if result.draw_type == "exhaustive" and 0 < n < rs.num_players:
        pool = rs.rules.sanma_noten_pool if rs.is_sanma else rs.rules.yonma_noten_pool
        result.score_changes = [
            pool // n if i in result.tenpai_players else -(pool // (rs.num_players - n))
            for i in range(rs.num_players)
        ]
    return result
