"""Game management - hanchan (半荘) / tonpuusen (東風戦)."""

from typing import List

from mahjong.core.player_state import PlayerState, Wind
from mahjong.core.wall import Wall
from mahjong.engine.event import EventBus, EventType, GameEvent
from mahjong.engine.progression import should_end
from mahjong.engine.round import RoundResult, RoundState
from mahjong.engine.time_control import TIME_CONTROL_PRESETS, TimeControl
from mahjong.rules.profile import DEFAULT_RULES, RuleSet


class GameConfig:
    """Game configuration."""

    def __init__(
        self,
        num_players: int | None = None,
        is_sanma: bool | None = None,
        is_tonpuu: bool = False,
        starting_score: int | None = None,
        target_score: int | None = None,
        time_control: TimeControl | None = None,
        rules: RuleSet = DEFAULT_RULES,
    ):
        self.is_sanma = num_players == 3 if is_sanma is None else is_sanma
        self.num_players = 3 if self.is_sanma else 4
        if num_players is not None and num_players != self.num_players:
            raise ValueError("Inconsistent player count and table mode")
        self.is_tonpuu = is_tonpuu
        self.starting_score = (
            (35000 if self.is_sanma else 25000) if starting_score is None else starting_score
        )
        self.target_score = (
            (40000 if self.is_sanma else 30000) if target_score is None else target_score
        )
        self.time_control = time_control or TIME_CONTROL_PRESETS[0]
        self.rules = rules


class GameState:
    """Manages a complete game (hanchan or tonpuusen)."""

    def __init__(self, config: GameConfig, player_names: List[str], event_bus: EventBus):
        self.config = config
        self.event_bus = event_bus

        if len(player_names) != config.num_players:
            raise ValueError("One player per seat is required")
        # Create players
        self.players = []
        for i, name in enumerate(player_names[: config.num_players]):
            self.players.append(PlayerState(i, name, config.starting_score))

        # Game progression
        self.round_wind = Wind.EAST
        self.round_number = 0  # 0-based within current wind (東1=0, 東2=1, ...)
        self.honba = 0
        self.riichi_sticks = 0

        # History
        self.round_results: List[RoundResult] = []
        self.is_finished = False
        self.final_scores: List[int] = []

    @property
    def dealer_seat(self) -> int:
        """Current dealer seat index."""
        return self.round_number % self.config.num_players

    def setup_round(self) -> RoundState:
        """Set up state for a new round."""
        # Assign seat winds
        for i in range(self.config.num_players):
            wind_idx = (i - self.dealer_seat) % self.config.num_players
            self.players[i].reset_for_round(Wind(wind_idx), wind_idx == 0)

        wall = Wall(is_sanma=self.config.is_sanma)

        round_state = RoundState(
            players=self.players,
            wall=wall,
            round_wind=self.round_wind,
            honba=self.honba,
            riichi_sticks=self.riichi_sticks,
            event_bus=self.event_bus,
            is_sanma=self.config.is_sanma,
            rules=self.config.rules,
        )
        round_state.current_player = self.dealer_seat

        return round_state

    def advance_round(self, result: RoundResult):
        """Advance game state based on round result."""
        if self.is_finished or (self.round_results and self.round_results[-1] is result):
            raise ValueError("Cannot settle a completed hand twice")
        if len(result.score_changes) != self.config.num_players:
            raise ValueError("Settlement must include every seat")
        self.round_results.append(result)

        # Apply score changes
        for i in range(self.config.num_players):
            self.players[i].score += result.score_changes[i]

        # Handle riichi sticks
        if result.riichi_sticks_winner is not None:
            self.riichi_sticks = 0
        else:
            # Draw: sticks (including ones declared this round) stay on the table
            self.riichi_sticks = result.riichi_sticks_on_table

        scores = [p.score for p in self.players]
        if should_end(self.config, self.round_wind, self.round_number, scores, result):
            self.is_finished = True
            self._finalize()
            return

        self.honba = self.honba + 1 if result.dealer_continues or result.is_draw else 0
        if not result.dealer_continues:
            self.round_number += 1
            if self.round_number == self.config.num_players:
                self.round_number = 0
                self.round_wind = Wind(self.round_wind + 1)

    def _finalize(self):
        """Calculate final scores and rankings."""
        # Leftover riichi sticks go to the top player (seat order breaks ties)
        if self.riichi_sticks > 0:
            top = max(self.players, key=lambda p: p.score)
            top.score += self.riichi_sticks * 1000
            self.riichi_sticks = 0

        self.final_scores = [p.score for p in self.players]

        self.event_bus.emit(
            GameEvent(
                EventType.GAME_END,
                {
                    "scores": self.final_scores,
                    "players": [(p.name, p.score) for p in self.players],
                },
            )
        )
