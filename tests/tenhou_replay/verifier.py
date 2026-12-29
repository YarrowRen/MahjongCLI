from typing import List


class ReplayVerificationError(Exception):
    """Raised when replay state doesn't match expected."""

    pass


def verify_agari_score(ten: List[int], engine_fu: int, engine_points: int, step_desc: str):
    """Verify fu and total points from AGARI ten attribute.

    ten = [fu, points, tsumo_damage_flag]
    """
    expected_fu = ten[0]
    expected_points = ten[1]

    if expected_fu != 0 and engine_fu != expected_fu:
        raise ReplayVerificationError(
            f"[{step_desc}] Fu mismatch: engine={engine_fu}, expected={expected_fu}"
        )
    if engine_points != expected_points:
        raise ReplayVerificationError(
            f"[{step_desc}] Points mismatch: engine={engine_points}, expected={expected_points}"
        )


# mjlog IDs. Special wait variants have the same value in this ruleset.
YAKU = [
    "門前清自摸和",
    "立直",
    "一発",
    "搶槓",
    "嶺上開花",
    "海底摸月",
    "河底撈魚",
    "平和",
    "断幺九",
    "一杯口",
    "自風 東",
    "自風 南",
    "自風 西",
    "自風 北",
    "場風 東",
    "場風 南",
    "場風 西",
    "場風 北",
    "役牌 白",
    "役牌 發",
    "役牌 中",
    "両立直",
    "七対子",
    "混全帯幺九",
    "一気通貫",
    "三色同順",
    "三色同刻",
    "三槓子",
    "対対和",
    "三暗刻",
    "小三元",
    "混老頭",
    "二杯口",
    "純全帯幺九",
    "混一色",
    "清一色",
    "人和",
    "天和",
    "地和",
    "大三元",
    "四暗刻",
    "四暗刻",
    "字一色",
    "緑一色",
    "清老頭",
    "九蓮宝燈",
    "九蓮宝燈",
    "国士無双",
    "国士無双",
    "大四喜",
    "小四喜",
    "四槓子",
    "ドラ",
    "裏ドラ",
    "赤ドラ",
]


def verify_yaku(event, score, label):
    values = event.agari_yaku
    if event.is_yakuman:
        expected = [(YAKU[i], 13) for i in values]
    else:
        expected = [(YAKU[i], han) for i, han in zip(values[::2], values[1::2], strict=True)]
        # Tenhou explicitly records a riichi winner with zero ura as (53, 0).
        expected = [entry for entry in expected if entry != (YAKU[53], 0)]
    if sorted(expected) != sorted(score.yaku):
        raise ReplayVerificationError(f"{label}: yaku engine={score.yaku}, XML={expected}")
