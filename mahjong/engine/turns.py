"""One live turn loop for humans, AI and scripted replays."""

from mahjong.engine.action import ActionType as A
from mahjong.engine.action import AvailableActions
from mahjong.engine.action_validator import post_call_discards, request_action


def _responses(rs, choose, seat, tile, source="discard"):
    """Offer every seat a single response and resolve ron before calls."""
    rs.last_discard = tile
    rs.last_discard_player = seat
    rs.response_kind = source
    chankan = source == "chankan"
    winners = []
    calls = []
    for offset in range(1, rs.num_players):
        other = (seat + offset) % rs.num_players
        options = rs.get_response_actions(
            other, tile, seat, is_chankan=chankan, ron_only=source != "discard"
        )
        if not options.has_action:
            continue
        choice = request_action(choose, options)
        if choice.action_type == A.RON:
            score = rs.process_ron(other, seat, tile, is_chankan=chankan)
            winners.append((other, score))
        elif choice.action_type != A.SKIP:
            calls.append(choice)

    if len(winners) == 3:
        rs.process_abortive_draw("triple_ron")
    elif winners:
        rs.process_ron_result(winners, seat, tile)
    else:
        rs.update_temp_furiten(seat, tile)
        rs.accept_riichi()
        if source == "discard":
            abort = rs.check_abortive_draw()
            if abort:
                rs.process_abortive_draw(abort)
            elif calls:
                return min(calls, key=lambda c: c.action_type == A.CHI)
    return None


def run_round(round_state, get_player_action, *, deal=True):
    """Play a hand until settlement. Replay may supply an already dealt wall."""
    rs = round_state
    if deal:
        rs.deal_tiles()
    current = rs.current_player
    after_call = None
    replacement = False
    while not rs.is_finished:
        rs.current_player = current
        if after_call is not None:
            options = AvailableActions(current, can_discard=after_call)
            after_call = None
        else:
            if replacement:
                drawn = rs.process_rinshan_draw(current)
                replacement = False
                if drawn is None:
                    raise RuntimeError("No replacement tile after a legal declaration")
            else:
                drawn = rs.process_draw(current)
                if drawn is None:
                    rs.process_exhaustive_draw()
                    break
                rs.turn_count += 1
            rs.clear_temp_furiten(current)
            options = rs.get_draw_actions(current)

        action = request_action(get_player_action, options)
        kind = action.action_type
        if kind == A.TSUMO:
            rs.process_tsumo(current)
            break
        if kind == A.KYUUSHU:
            rs.process_abortive_draw("kyuushu")
            break
        if kind == A.ANKAN:
            tiles = [
                t for t in rs.players[current].hand.closed_tiles if t.index34 == action.tile.index34
            ]
            rs.process_ankan(current, tiles)
            replacement = True
            continue
        if kind in (A.SHOUMINKAN, A.KITA):
            if kind == A.KITA:
                tile = rs.kita_tile(current)
                _responses(rs, get_player_action, current, tile, "kita")
            else:
                _responses(rs, get_player_action, current, action.tile, "chankan")
            if rs.is_finished:
                break
            if kind == A.KITA:
                rs.process_kita(current)
            else:
                rs.process_shouminkan(current, action.tile)
            replacement = True
            continue
        if kind == A.RIICHI:
            rs.process_riichi(current, action.riichi_discard)
        else:
            rs.process_discard(current, action.tile)

        call = _responses(rs, get_player_action, current, rs.last_discard)
        if call is None:
            current = rs.next_player(current)
        else:
            current = call.player
            if call.action_type == A.DAIMINKAN:
                replacement = True
            else:
                after_call = post_call_discards(rs.players[current].hand, call.meld, rs.rules)
            rs.process_call(call)

    return rs.result
