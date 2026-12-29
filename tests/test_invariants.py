"""Full-game invariant tests using AI self-play.

These act as a safety net for engine refactoring: they run complete
games with GreedyAI players and assert global invariants hold.
"""

import random

import pytest

from mahjong.engine.event import EventBus
from mahjong.engine.game import GameConfig, GameState
from mahjong.engine.round import run_round
from mahjong.player.base import build_game_view
from mahjong.player.greedy_ai import GreedyAI


def _play_full_game(seed: int, config: GameConfig) -> GameState:
    """Run a complete AI-vs-AI game and return the finished GameState.

    Asserts the point-conservation invariant after every round:
    player scores plus riichi sticks on the table must always equal
    the total starting points.
    """
    random.seed(seed)
    names = [f"AI{i}" for i in range(config.num_players)]
    game = GameState(config, names, EventBus())
    ais = [GreedyAI(n) for n in names]
    total_points = config.num_players * config.starting_score

    rounds_played = 0
    while not game.is_finished:
        before = [p.score for p in game.players]
        round_state = game.setup_round()

        def get_action(player_idx, available):
            gv = build_game_view(
                player_idx, game.players,
                game.round_wind, game.honba, round_state.riichi_sticks,
                round_state.wall.remaining,
                round_state.wall.dora_indicators,
            )
            return ais[player_idx].choose_action(gv, available)

        result = run_round(round_state, get_action)
        assert result is not None, "round ended without a result"
        expected = [s + v for s, v in zip(before, result.net_changes, strict=True)]
        # Count each physical tile once, excluding claimed discards.
        physical = round_state.wall.live_wall + round_state.wall.dead_wall
        for p in game.players:
            physical.extend(p.hand.closed_tiles + p.kita_tiles)
            physical.extend(t for m in p.hand.melds for t in m.tiles)
            physical.extend(t for t, called in zip(p.hand.discard_pool, p.hand.discard_called,
                                                    strict=True) if not called)
        assert sorted(physical) == sorted(round_state.wall.all_tiles)
        game.advance_round(result)
        if game.is_finished:
            top = max(range(len(expected)), key=expected.__getitem__)
            expected[top] += result.riichi_sticks_on_table * 1000
        assert [p.score for p in game.players] == expected

        current = sum(p.score for p in game.players) + game.riichi_sticks * 1000
        assert current == total_points, (
            f"point conservation violated after round {rounds_played}: "
            f"{current} != {total_points}"
        )

        rounds_played += 1
        assert rounds_played < 100, "game did not terminate"

    # At game end all leftover sticks must have been distributed
    assert game.riichi_sticks == 0
    assert sum(p.score for p in game.players) == total_points
    return game


@pytest.mark.parametrize("seed", [1, 7, 42])
def test_yonma_hanchan_completes(seed):
    """4-player hanchan: AI self-play must finish without errors."""
    config = GameConfig(num_players=4)
    game = _play_full_game(seed, config)
    assert game.is_finished
    assert len(game.round_results) > 0


@pytest.mark.parametrize("seed", [3, 11])
def test_sanma_hanchan_completes(seed):
    """3-player hanchan: AI self-play must finish without errors."""
    config = GameConfig(num_players=3, is_sanma=True)
    game = _play_full_game(seed, config)
    assert game.is_finished
    assert len(game.round_results) > 0


def test_tonpuu_completes():
    """East-only game must finish without errors."""
    config = GameConfig(num_players=4, is_tonpuu=True)
    game = _play_full_game(5, config)
    assert game.is_finished
