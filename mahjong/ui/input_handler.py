"""User input handling for the terminal UI."""

from typing import Optional

from rich.console import Console

from mahjong.engine.action import Action, ActionType, AvailableActions
from mahjong.ui.i18n import t
from mahjong.ui.tile_display import tile_to_display_str
from mahjong.ui.timeout_input import timed_input


def get_player_input(console: Console, game_view, available: AvailableActions,
                     deadline: Optional[float] = None,
                     base_end: Optional[float] = None) -> Action:
    """Get action from human player via terminal input."""
    player_idx = available.player
    allowed_set = set(tile.id for tile in available.can_discard)

    # Riichi: only tsumogiri allowed — pause to show board, then auto-discard
    if game_view.my_hand.is_riichi and available.can_discard:
        if not available.can_tsumo and not available.can_ankan and not available.can_kita:
            tile = available.can_discard[0]
            console.print(f"  {t('msg.riichi_tsumogiri')} [bold]{tile_to_display_str(tile)}[/bold]")
            result = timed_input(f"  > {t('prompt.press_enter')}", deadline, base_end=base_end)
            if result is None:
                console.print(f"  [yellow]{t('tc.timeout')}[/yellow]")
            return Action(ActionType.DISCARD, player_idx, tile=tile)

    # If only discard is available (and nothing else special)
    if not available.has_action and available.can_discard:
        return _get_discard_input(console, game_view, available, allowed_set, deadline, base_end)

    # Show action options
    while True:
        # Check for auto-actions first
        if available.can_tsumo or available.can_ron:
            if available.can_tsumo:
                console.print(f"  {t('action.tsumo')}")
            if available.can_ron:
                console.print(f"  {t('action.ron')}")

        prompt_parts = []
        if available.can_tsumo:
            prompt_parts.append(t('prompt.action_tsumo'))
        if available.can_ron:
            prompt_parts.append(t('prompt.action_ron'))
        if available.can_riichi:
            prompt_parts.append(t('prompt.action_riichi'))
        if available.can_pon:
            prompt_parts.append(t('prompt.action_pon'))
        if available.can_chi:
            prompt_parts.append(t('prompt.action_chi'))
        if (available.can_ankan or available.can_shouminkan
                or available.can_daiminkan):
            prompt_parts.append(t('prompt.action_kan'))
        if available.can_kita:
            prompt_parts.append(t('prompt.action_kita'))
        if available.can_kyuushu:
            prompt_parts.append(t('prompt.action_kyuushu'))
        if available.can_discard:
            prompt_parts.append(t('prompt.action_discard'))
        prompt_parts.append(t('prompt.action_skip'))

        prompt = "  > " + " | ".join(prompt_parts) + ": "
        choice = timed_input(prompt, deadline, base_end=base_end)

        if choice is None:
            console.print(f"  [yellow]{t('tc.timeout')}[/yellow]")
            return _default_action(available, player_idx)

        choice = choice.strip().lower()

        if choice == 't' and available.can_tsumo:
            return Action(ActionType.TSUMO, player_idx)

        if choice == 'h' and available.can_ron:
            return Action(ActionType.RON, player_idx)

        if choice == 'r' and available.can_riichi:
            # Choose riichi discard
            console.print(f"  {t('prompt.choose_riichi_discard')}")
            for i, tile in enumerate(available.riichi_candidates):
                console.print(f"    {i+1}. {tile_to_display_str(tile)}")
            while True:
                result = timed_input(f"  > {t('prompt.number')} ", deadline, base_end=base_end)
                if result is None:
                    console.print(f"  [yellow]{t('tc.timeout')}[/yellow]")
                    return _default_action(available, player_idx)
                try:
                    idx = int(result.strip()) - 1
                    if 0 <= idx < len(available.riichi_candidates):
                        return Action(ActionType.RIICHI, player_idx,
                                      riichi_discard=available.riichi_candidates[idx])
                except ValueError:
                    pass
                console.print(f"  [red]{t('prompt.invalid_input')}[/red]")

        if choice in ("p", "c", "k"):
            candidates = []
            if choice == "p":
                title = "prompt.choose_pon"
                candidates = [Action(ActionType.PON, player_idx, meld=m)
                              for m in available.can_pon]
            elif choice == "c":
                title = "prompt.choose_chi"
                candidates = [Action(ActionType.CHI, player_idx, meld=m)
                              for m in available.can_chi]
            else:
                title = "prompt.choose_kan"
                candidates = [Action(ActionType.ANKAN, player_idx, tile=group[0])
                              for group in available.can_ankan]
                candidates.extend(Action(ActionType.SHOUMINKAN, player_idx, tile=tile)
                                  for tile in available.can_shouminkan)
                candidates.extend(Action(ActionType.DAIMINKAN, player_idx, meld=m)
                                  for m in available.can_daiminkan)
            if len(candidates) == 1:
                return candidates[0]
            if candidates:
                console.print(t(title))
                for i, candidate in enumerate(candidates, 1):
                    group = candidate.meld.tiles if candidate.meld else [candidate.tile]
                    names = " ".join(tile_to_display_str(ti) for ti in group)
                    console.print(f"    {i}. {names}")
                while True:
                    raw = timed_input(f"  > {t('prompt.number')} ", deadline, base_end=base_end)
                    if raw is None:
                        return _default_action(available, player_idx)
                    try:
                        idx = int(raw) - 1
                        if 0 <= idx < len(candidates):
                            return candidates[idx]
                    except ValueError:
                        pass
                    console.print(t("prompt.invalid_input"))

        if choice == 'n' and available.can_kita:
            return Action(ActionType.KITA, player_idx)

        if choice == 'q' and available.can_kyuushu:
            return Action(ActionType.KYUUSHU, player_idx)

        if choice == 's':
            if available.can_discard:
                return _get_discard_input(console, game_view, available, allowed_set, deadline, base_end)
            return Action(ActionType.SKIP, player_idx)

        # Try as number for discard
        if available.can_discard:
            try:
                idx = int(choice) - 1
                tiles = _get_sorted_display_tiles(game_view)
                if 0 <= idx < len(tiles):
                    tile = tiles[idx]
                    if tile.id in allowed_set:
                        return Action(ActionType.DISCARD, player_idx, tile=tile)
                    else:
                        console.print(f"  [red]{t('msg.invalid_discard')}[/red]")
                        continue
            except ValueError:
                pass

        console.print(f"  [red]{t('prompt.invalid_retry')}[/red]")


def _default_action(available: AvailableActions, player_idx: int) -> Action:
    """Return the safest default action on timeout."""
    if available.can_discard:
        # Discard the last tile in can_discard (draw tile position)
        return Action(ActionType.DISCARD, player_idx, tile=available.can_discard[-1])
    return Action(ActionType.SKIP, player_idx)


def _get_discard_input(console: Console, game_view, available: AvailableActions,
                       allowed_set: set, deadline: Optional[float] = None,
                       base_end: Optional[float] = None) -> Action:
    """Get discard tile selection, validating against allowed tiles."""
    tiles = _get_sorted_display_tiles(game_view)
    n = len(tiles)

    prompt = f"  > {t('prompt.choose_discard', n=n)} "
    while True:
        choice = timed_input(prompt, deadline, base_end=base_end)
        if choice is None:
            console.print(f"  [yellow]{t('tc.timeout')}[/yellow]")
            # Default: discard last tile (draw tile)
            return Action(ActionType.DISCARD, available.player, tile=available.can_discard[-1])
        try:
            idx = int(choice.strip()) - 1
            if 0 <= idx < n:
                tile = tiles[idx]
                if tile.id in allowed_set:
                    return Action(ActionType.DISCARD, available.player, tile=tile)
                else:
                    console.print(f"  [red]{t('msg.invalid_discard')}[/red]")
                    continue
        except ValueError:
            pass
        console.print(f"  [red]{t('prompt.invalid_input')}[/red]")


def _get_sorted_display_tiles(game_view) -> list:
    """Get tiles in display order (sorted, draw tile last)."""
    hand = game_view.my_hand
    draw_tile = hand.draw_tile

    display = []
    for tile in hand.closed_tiles:
        if tile == draw_tile:
            continue
        display.append(tile)
    display.sort()

    if draw_tile:
        display.append(draw_tile)

    return display
