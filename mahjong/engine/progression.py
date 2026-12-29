"""Match progression evaluated on the completed hand, before rotating seats."""

from mahjong.core.player_state import Wind


def should_end(config, wind, number, scores, result):
    if min(scores) < 0:
        return True
    last_wind = Wind.EAST if config.is_tonpuu else Wind.SOUTH
    last_seat = number == config.num_players - 1
    if wind < last_wind or (wind == last_wind and not last_seat):
        return False

    # Abortive draws always repeat. In a tie the initial seat order wins.
    top = max(range(len(scores)), key=scores.__getitem__)
    reached = scores[top] >= config.target_score
    if result.dealer_continues:
        can_stop = bool(result.winners) or number in result.tenpai_players
        return config.rules.stop_top_dealer and can_stop and reached and top == number
    return reached or not config.rules.extend_match or (wind > last_wind and last_seat)
