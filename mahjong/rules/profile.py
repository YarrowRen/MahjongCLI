"""Versioned table rules. Unspecified point settings follow the player count."""

from dataclasses import dataclass


@dataclass(frozen=True)
class RuleSet:
    name: str = "ranked-v1"
    allow_kuikae: bool = False
    delayed_open_kan_dora: bool = True
    nagashi_mangan: bool = True
    responsibility: bool = True
    abort_four_kans: bool = True
    extend_match: bool = True
    stop_top_dealer: bool = True
    sanma_noten_pool: int = 2000
    yonma_noten_pool: int = 3000

    def __post_init__(self):
        if (
            self.sanma_noten_pool < 0
            or self.sanma_noten_pool % 200
            or self.yonma_noten_pool < 0
            or self.yonma_noten_pool % 600
        ):
            raise ValueError("Noten payments must split evenly in hundreds")


DEFAULT_RULES = RuleSet()
