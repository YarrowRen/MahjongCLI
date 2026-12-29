"""Generate legal choices at a draw or response boundary."""

from itertools import combinations
from typing import List

from mahjong.core.hand import Hand
from mahjong.core.meld import Meld, MeldType
from mahjong.core.tile import YAOCHU_INDICES, Tile
from mahjong.engine.action import AvailableActions
from mahjong.engine.action_validator import post_call_discards
from mahjong.rules.agari import get_waiting_tiles, is_agari
from mahjong.rules.furiten import is_discard_furiten
from mahjong.rules.shanten import shanten


class MoveGeneration:
    """RoundState queries. No state is mutated while enumerating choices."""

    def get_draw_actions(self, player_idx: int) -> AvailableActions:
        """Get available actions after drawing a tile."""
        hand = self.players[player_idx].hand
        closed_34 = hand.to_34_array()
        actions = AvailableActions(player=player_idx)

        # Check tsumo (win) - only if player actually drew a tile and has yaku
        if hand.draw_tile is not None and is_agari(closed_34):
            if self._has_valid_score(player_idx, hand.draw_tile, is_tsumo=True):
                actions.can_tsumo = True

        # Check riichi
        if (
            hand.is_menzen
            and not hand.is_riichi
            and self.players[player_idx].score >= 1000
            and self.wall.remaining >= self.num_players
            and not self.four_kan_pending
            # Removing a tile cannot improve the minimum shanten of a 14-tile hand.
            and shanten(closed_34) <= 0
        ):
            riichi_tiles = self._get_riichi_candidates(player_idx)
            if riichi_tiles:
                actions.can_riichi = True
                actions.riichi_candidates = riichi_tiles

        if self.can_kan:
            for i, count in enumerate(closed_34):
                if count != 4:
                    continue
                if hand.is_riichi:
                    if not hand.draw_tile or hand.draw_tile.index34 != i:
                        continue
                    before = list(closed_34)
                    before[i] -= 1
                    after = list(closed_34)
                    after[i] -= 4
                    waits = get_waiting_tiles(before)
                    if not waits or waits != get_waiting_tiles(after):
                        continue
                actions.can_ankan.append([t for t in hand.closed_tiles if t.index34 == i])
            if not hand.is_riichi:
                for meld in hand.melds:
                    if meld.meld_type == MeldType.PON:
                        actions.can_shouminkan.extend(
                            t for t in hand.closed_tiles if t.index34 == meld.tile_index34
                        )

        if self.is_sanma and self.wall.can_replace and not self.four_kan_pending:
            actions.can_kita = bool(
                closed_34[30]
                and (not hand.is_riichi or (hand.draw_tile and hand.draw_tile.index34 == 30))
            )

        # Check kyuushu kyuuhai (nine terminals redraw):
        # only on the player's first draw with no calls made before it
        if self.first_draw[player_idx] and self._no_calls_made():
            yaochu_types = sum(1 for i in YAOCHU_INDICES if closed_34[i] > 0)
            if yaochu_types >= 9:
                actions.can_kyuushu = True

        # Always can discard
        if hand.is_riichi:
            # Must tsumogiri (discard drawn tile)
            if hand.draw_tile:
                actions.can_discard = [hand.draw_tile]
        else:
            actions.can_discard = list(hand.closed_tiles)

        return actions

    def get_response_actions(
        self,
        player_idx: int,
        discard_tile: Tile,
        discard_player: int,
        is_chankan: bool = False,
        ron_only: bool = False,
    ) -> AvailableActions:
        """Get available actions in response to another player's discard.

        With is_chankan=True the tile is a shouminkan tile being robbed:
        only ron is possible and the chankan yaku applies.
        """
        hand = self.players[player_idx].hand
        closed_34 = hand.to_34_array()
        actions = AvailableActions(player=player_idx)

        tile_34 = discard_tile.index34

        # Check ron
        test_34 = list(closed_34)
        test_34[tile_34] += 1
        if (
            test_34[tile_34] <= 4
            and is_agari(test_34)
            and not self.temp_furiten[player_idx]
            and not self.riichi_furiten[player_idx]
            and not is_discard_furiten(hand)
        ):
            actions.can_ron = self._has_valid_score(
                player_idx, discard_tile, is_tsumo=False, is_chankan=is_chankan
            )

        if is_chankan or ron_only or self.wall.is_empty or self.four_kan_pending:
            return actions

        if hand.is_riichi:
            # Can only ron after riichi, no other calls
            return actions

        # Check pon
        if closed_34[tile_34] >= 2:
            seen = set()
            matching = [t for t in hand.closed_tiles if t.index34 == tile_34]
            for pair in combinations(matching, 2):
                has_red = any(t.is_red for t in pair)
                if has_red in seen:
                    continue
                seen.add(has_red)
                meld = Meld(MeldType.PON, pair + (discard_tile,), discard_tile, discard_player)
                if post_call_discards(hand, meld, self.rules):
                    actions.can_pon.append(meld)

        # Check daiminkan
        if self.can_kan and closed_34[tile_34] >= 3:
            kan_tiles = [t for t in hand.closed_tiles if t.index34 == tile_34][:3]
            meld = Meld(
                meld_type=MeldType.DAIMINKAN,
                tiles=tuple(kan_tiles) + (discard_tile,),
                called_tile=discard_tile,
                from_player=discard_player,
            )
            actions.can_daiminkan.append(meld)

        # Check chi - only from the player to the left (previous player)
        if not self.is_sanma:
            left_player = (player_idx - 1) % self.num_players
            if discard_player == left_player:
                self._check_chi(actions, hand, discard_tile, discard_player)
                actions.can_chi = [
                    m for m in actions.can_chi if post_call_discards(hand, m, self.rules)
                ]

        return actions

    def _check_chi(
        self, actions: AvailableActions, hand: Hand, discard_tile: Tile, from_player: int
    ):
        """Check possible chi combinations."""
        if discard_tile.is_honor:
            return

        idx = discard_tile.index34
        suit_start = (idx // 9) * 9
        num = idx - suit_start  # 0-8

        closed_34 = hand.to_34_array()
        closed = hand.closed_tiles

        # Signature-based dedup: avoid identical-looking combos (same index34+is_red pair).
        # Red and normal 5 have the same index34 but different is_red, so they produce
        # distinct signatures and both are offered to the player.
        seen_sigs: set = set()

        def _candidates(i34):
            return [t for t in closed if t.index34 == i34]

        def _add(tile_tuple):
            sig = tuple(sorted((t.index34, t.is_red) for t in tile_tuple if t is not discard_tile))
            if sig not in seen_sigs:
                seen_sigs.add(sig)
                actions.can_chi.append(Meld(MeldType.CHI, tile_tuple, discard_tile, from_player))

        # Pattern: [discard]-X-Y
        if num <= 6 and closed_34[idx + 1] >= 1 and closed_34[idx + 2] >= 1:
            for t1 in _candidates(idx + 1):
                for t2 in _candidates(idx + 2):
                    _add((discard_tile, t1, t2))

        # Pattern: X-[discard]-Y
        if 1 <= num <= 7 and closed_34[idx - 1] >= 1 and closed_34[idx + 1] >= 1:
            for t1 in _candidates(idx - 1):
                for t2 in _candidates(idx + 1):
                    _add((t1, discard_tile, t2))

        # Pattern: X-Y-[discard]
        if num >= 2 and closed_34[idx - 2] >= 1 and closed_34[idx - 1] >= 1:
            for t1 in _candidates(idx - 2):
                for t2 in _candidates(idx - 1):
                    _add((t1, t2, discard_tile))

    def _get_riichi_candidates(self, player_idx: int) -> List[Tile]:
        """Get tiles that can be discarded for riichi (must result in tenpai)."""
        hand = self.players[player_idx].hand
        candidates = []
        seen = set()

        for tile in hand.closed_tiles:
            if (tile.index34, tile.is_red) in seen:
                continue
            seen.add((tile.index34, tile.is_red))

            test_34 = hand.to_34_array()
            test_34[tile.index34] -= 1
            if shanten(test_34) == 0 and get_waiting_tiles(test_34):
                candidates.append(tile)

        return candidates
