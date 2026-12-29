"""Small synthetic mjlog fixtures. No external games required."""

import pytest

from mahjong.core.tile import make_tiles_from_string

from . import driver, parser
from .decoder import TenhouMeldType, decode_meld
from .verifier import ReplayVerificationError


def xml(hands, suffix, drawn, indicator=101, sanma=False):
    used = set(drawn) | {indicator}
    for hand in hands:
        assert len(hand) == 13 and not used.intersection(hand)
        used.update(hand)
    pool = [i for i in range(136) if i not in used and not (sanma and 4 <= i < 32)]
    while len(hands) < (3 if sanma else 4):
        hands.append(pool[:13])
        del pool[:13]
    attrs = " ".join(f'hai{i}="{",".join(map(str, hand))}"' for i, hand in enumerate(hands))
    return (
        f'<mjloggm><GO type="{16 if sanma else 0}"/>'
        f'<INIT seed="0,0,0,0,0,{indicator}" ten="250,250,250,250" oya="0" {attrs}/>'
        + suffix
        + "</mjloggm>"
    )


def ids(s):
    return [t.id for t in make_tiles_from_string(s)]


def read(tmp_path, text):
    path = tmp_path / "generated.xml"
    path.write_text(text, encoding="utf-8")
    return parser.parse(path)


def test_riichi_discard_ron_and_negative_controls(tmp_path):
    east = ids("123m456p789s234s北")
    south = ids("789m123p444s白白白南")
    south[6:9] = [85, 86, 87]
    data = xml(
        [east, south],
        '<T113/><REACH who="0" step="1"/><D113/>'
        '<AGARI who="1" fromWho="0" machi="113" ten="50,1600,0" yaku="18,1" '
        'doraHai="101" sc="250,-16,250,16,250,0,250,0"/>',
        [113],
    )
    driver.replay_game(read(tmp_path, data))
    for broken in [
        data.replace('yaku="18,1"', 'yaku="19,1"'),
        data.replace("-16", "-26"),
        data.replace("1600", "3200"),
        data.replace("50,1600", "40,1600"),
    ]:
        with pytest.raises(ReplayVerificationError):
            driver.replay_game(read(tmp_path, broken))


def test_first_turn_abortive_draw(tmp_path):
    text = xml(
        [ids("19m19p19s東南西北白發中")],
        '<T1/><RYUUKYOKU type="yao9" sc="250,0,250,0,250,0,250,0"/>',
        [1],
    )
    (first,) = read(tmp_path, text)
    (second,) = read(tmp_path, text)
    second.honba = 1
    driver.replay_game([first, second])
    second.honba = 2
    with pytest.raises(ReplayVerificationError, match="next honba"):
        driver.replay_game([first, second])
    with pytest.raises(ReplayVerificationError):
        driver.replay_game(read(tmp_path, text.replace("250,0,250,0,", "250,10,250,-10,")))


def test_kita_uses_replacement_queue(tmp_path):
    text = xml(
        [ids("123p456p789s白白白8s")],
        '<T120/><N who="0" m="30752"/><T102/>'
        '<AGARI who="0" fromWho="0" machi="102" ten="40,8000,0" '
        'yaku="0,1,4,1,18,1,52,1" doraHai="32" sc="250,80,250,-40,250,-40,0,0"/>',
        [120, 102],
        indicator=32,
        sanma=True,
    )
    # Dealer 4 han, 40 fu, tsumo loss: 4,000 from each of two opponents.
    driver.replay_game(read(tmp_path, text))
    assert decode_meld(120 << 8, True).meld_type == TenhouMeldType.ANKAN
