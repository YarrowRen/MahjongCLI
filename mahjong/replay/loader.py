"""Load and summarize game log files written by GameLogger."""

import json
import os
from dataclasses import dataclass
from typing import Dict, List

from mahjong.engine.game_logger import LEGACY_LOG_DIR, LOG_DIR


@dataclass
class GameSummary:
    """Lightweight summary of one logged game for list display."""

    path: str
    session_id: str
    timestamp: str
    players: List[str]
    final_scores: Dict[str, int]
    num_rounds: int
    is_sanma: bool


def list_game_logs(log_dir: str = None) -> List[GameSummary]:
    """List all game logs, newest first. Skips unreadable files."""
    if log_dir is None and not os.environ.get("RIICHI_LOG_DIR") and LOG_DIR != LEGACY_LOG_DIR:
        by_id = {s.session_id: s for d in (LEGACY_LOG_DIR, LOG_DIR) for s in list_game_logs(d)}
        return sorted(by_id.values(), key=lambda s: s.timestamp, reverse=True)
    log_dir = log_dir or LOG_DIR
    if not os.path.isdir(log_dir):
        return []

    summaries = []
    try:
        entries = os.listdir(log_dir)
    except OSError:
        return []
    for name in entries:
        if not (name.startswith("game_") and name.endswith(".json")):
            continue
        path = os.path.join(log_dir, name)
        try:
            data = load_game(path)
            summaries.append(
                GameSummary(
                    path=path,
                    session_id=data["session_id"],
                    timestamp=data["timestamp"],
                    players=list(data["players"]),
                    final_scores=dict(data.get("final_scores") or {}),
                    num_rounds=len(data.get("rounds") or []),
                    is_sanma=bool(data.get("config", {}).get("is_sanma")),
                )
            )
        except (OSError, ValueError, KeyError):
            continue

    summaries.sort(key=lambda s: s.timestamp, reverse=True)
    return summaries


def load_game(path: str) -> dict:
    """Load the full game log."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if (
        not isinstance(data, dict)
        or data.get("version", 1) not in (1, 2)
        or not isinstance(data.get("session_id"), str)
        or not isinstance(data.get("timestamp"), str)
        or not isinstance(data.get("players"), list)
        or not all(isinstance(n, str) for n in data["players"])
        or not isinstance(data.get("config", {}), dict)
        or not isinstance(data.get("rounds"), list)
        or not all(isinstance(rd, dict) for rd in data["rounds"])
        or not isinstance(data.get("final_scores", {}), dict)
    ):
        raise ValueError("Invalid or unsupported game log")
    return data
