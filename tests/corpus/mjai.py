"""Replay an independent MJAI stream using the production decision loop."""

import json
from collections import defaultdict

from mahjong.core.tile import ALL_TILES_136
from mahjong.engine.event import EventType as Live
from mahjong.engine.round import run_round
from tests.tenhou_replay.decoder import DecodedMeld, TenhouMeldType
from tests.tenhou_replay.driver import Script, check, prepare_round
from tests.tenhou_replay.parser import Event, RoundData
from tests.tenhou_replay.parser import EventType as E

COPIES = defaultdict(list)
for tile in ALL_TILES_136:
    name = tile.name
    if tile.is_honor:
        name = "ESWNPFC"[tile.index34 - 27]
    elif tile.is_red:
        name = "5" + name[1] + "r"
    COPIES[name].append(tile.id)

DRAWS = {
    "exhaustive_draw": "exhaustive",
    "kyushu_kyuhai": "kyuushu",
    "nagashimangan": "nagashi",
    "sufuurenta": "4wind",
    "suucha_riichi": "4riichi",
    "suukansanra": "4kan",
    "sanchaho": "triple_ron",
}
CALLS = {v.value for v in TenhouMeldType}


def split_game(raw):
    events = [json.loads(line) for line in raw.splitlines()]
    if events[0]["type"] != "start_game" or events[-1]["type"] != "end_game":
        raise ValueError("Missing game boundary")
    hands = []
    hand = None
    for e in events[1:-1]:
        if e["type"] == "start_kyoku":
            if hand is not None:
                raise ValueError("Missing end_kyoku")
            hand = [e]
        elif hand is None:
            raise ValueError("Event outside hand")
        elif e["type"] == "end_kyoku":
            hands.append(hand)
            hand = None
        else:
            hand.append(e)
    if hand is not None or not hands:
        raise ValueError("Incomplete game")
    return hands


def _kind(pai):
    # MJAI has no physical ID. A decision only identifies the kind and red flag.
    return COPIES[pai][0]


def _adapt(hand):
    stock = {key: ids.copy() for key, ids in COPIES.items()}

    def take(pai):
        if not stock.get(pai):
            raise ValueError(f"Impossible tile allocation: {pai}")
        return stock[pai].pop()

    init = hand[0]
    n = len(init["scores"])
    if n not in (3, 4) or len(init["tehais"]) != n or any(len(h) != 13 for h in init["tehais"]):
        raise ValueError("Invalid initial hands")
    check(init["oya"], init["kyoku"] - 1, "dealer")
    rd = RoundData(
        "ESWN".index(init["bakaze"]) * 4 + init["oya"],
        init["honba"],
        init["kyotaku"],
        init["oya"],
        init["scores"],
        take(init["dora_marker"]),
        [[take(pai) for pai in h] for h in init["tehais"]],
        n == 3,
        n,
    )
    terminal = []
    ura = []
    for e in hand[1:]:
        typ, seat = e["type"], e.get("actor", -1)
        if terminal and not (typ == "hora" and terminal[0]["type"] == "hora"):
            raise ValueError("Event after settlement")
        if typ == "tsumo":
            rd.events.append(Event(E.DRAW, seat, take(e["pai"])))
        elif typ == "dahai":
            rd.events.append(Event(E.DISCARD, seat, _kind(e["pai"])))
        elif typ == "dora":
            rd.extra_dora.append(take(e["dora_marker"]))
        elif typ in ("reach", "reach_accepted"):
            rd.events.append(Event(E.RIICHI_DECLARE if typ == "reach" else E.RIICHI_SCORE, seat))
        elif typ in CALLS:
            tiles = [_kind(t) for t in e.get("consumed", [])]
            if typ != "ankan":
                tiles.append(_kind(e["pai"]))
            if typ == "kakan":
                base = _kind(e["pai"]) // 4 * 4
                if len(tiles) != 4 or any(t // 4 != base // 4 for t in tiles):
                    raise ValueError("Invalid added kan")
                tiles = list(range(base, base + 4))
            dm = DecodedMeld(TenhouMeldType(typ), tiles, _kind(e["pai"]), 0)
            rd.events.append(Event(E.MELD, seat, decoded_meld=dm))
        elif typ == "hora":
            terminal.append(e)
            markers = e["ura_markers"]
            if markers and ura:
                check(markers, ura, "inconsistent ura")
            ura = markers or ura
            rd.events.append(Event(E.AGARI, seat, agari_who=seat))
        elif typ == "ryukyoku":
            terminal.append(e)
            reason = DRAWS[e["reason"]]
            code = {"kyuushu": "yao9", "triple_ron": "ron3"}.get(reason, reason)
            rd.events.append(Event(E.RYUUKYOKU, -1, ryuukyoku_type=code))
        else:
            raise ValueError(f"Unsupported MJAI action: {typ}")
    if not terminal:
        raise ValueError("Missing settlement")
    if ura:
        rd.events[-1].agari_uradora = [take(t) for t in ura]
    return rd, terminal


def verify(hand, following=None, final=None):
    rd, terminal = _adapt(hand)
    game, rs = prepare_round(rd)
    bus = game.event_bus
    script = Script(rd, bus)
    sources = []

    def on_call(event):
        meld = event.data["meld"]
        if meld.meld_type.value in ("chi", "pon", "daiminkan"):
            sources.append(meld.from_player)

    for typ in (Live.CHI, Live.PON, Live.KAN):
        bus.subscribe(typ, on_call)
    result = run_round(rs, script.choose, deal=False)
    check(len(script.queue), 0, "unconsumed actions")
    check(
        sources,
        [e["target"] for e in hand if e["type"] in ("chi", "pon", "daiminkan")],
        "call sources",
    )
    check([i for _, i in script.dora_steps], rd.extra_dora, "dora")
    check(script.accepted, [e["actor"] for e in hand if e["type"] == "reach_accepted"], "riichi")
    if script.draw:
        check(result.is_draw, True, "expected draw")
        check(result.draw_type, DRAWS[terminal[0]["reason"]], "draw type")
    else:
        check(sorted(result.winners), sorted(e["actor"] for e in terminal), "winners")
        for win in terminal:
            check(win["actor"] if result.loser is None else result.loser, win["target"], "payer")
    changes = [sum(v) for v in zip(*(e["deltas"] for e in terminal), strict=True)]
    check(result.score_changes, changes, "payments")
    game.advance_round(result)
    if following is not None:
        check(game.is_finished, False, "premature end")
        check([p.score for p in game.players], following["scores"], "next scores")
        check(game.round_wind.kanji, "東南西北"["ESWN".index(following["bakaze"])], "next wind")
        check(game.dealer_seat, following["oya"], "next dealer")
        check(game.honba, following["honba"], "next honba")
        check(game.riichi_sticks, following["kyotaku"], "next deposits")
    elif final is not None:
        check(game.is_finished, True, "missing game end")
        check(game.final_scores, [p["score"] for p in final], "final scores")
        order = sorted(range(rd.num_players), key=lambda i: -game.final_scores[i])
        check(
            [order.index(i) + 1 for i in range(rd.num_players)], [p["rank"] for p in final], "rank"
        )
    return result
