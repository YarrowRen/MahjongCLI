"""Build local manifests and replay every selected hand, retaining all failures."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from contextlib import ExitStack
from pathlib import Path
from zipfile import ZipFile

from tests.tenhou_replay import driver, parser
from tests.tenhou_replay.parser import EventType as E

from . import mjai
from .select import holdout, inventory, read_entry, sample


def tenhou_stats(hand, counts):
    counts["actions"] += len(hand.events) + len(hand.extra_dora)
    counts["accepted"] += sum(e.event_type == E.RIICHI_SCORE for e in hand.events)
    counts["double_ron"] += int(sum(e.event_type == E.AGARI for e in hand.events) == 2)
    if hand.round_number >= (4 if hand.is_tonpuu else 8):
        counts["extension"] += 1
    for e in hand.events:
        if e.decoded_meld:
            counts[e.decoded_meld.meld_type.value] += 1
        elif e.event_type == E.RYUUKYOKU:
            counts[e.ryuukyoku_type] += 1
        elif e.event_type == E.AGARI:
            counts["tsumo" if e.agari_from == e.agari_who else "ron"] += 1
            ids = (
                e.agari_yaku
                if e.is_yakuman
                else [i for i, v in zip(e.agari_yaku[::2], e.agari_yaku[1::2], strict=True) if v]
            )
            for i in ids:
                counts[f"yaku_{i}"] += 1


def verify_row(row, raw, source, counts, fail):
    if hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise ValueError("Content differs from manifest")
    if source == "tenhou":
        hands = parser.parse_bytes(raw)
        if not hands or hands[-1].final_scores is None:
            raise ValueError("No complete game / owari")
        first = hands[0]
        n = first.num_players
        driver.check(
            (first.round_number, first.honba, first.riichi_sticks, first.scores[:n]),
            (0, 0, 0, [35000 if n == 3 else 25000] * n),
            "initial scores",
        )
    else:
        hands = mjai.split_game(raw)
        n = len(hands[0][0]["scores"])
        driver.check(hands[0][0]["scores"], [35000 if n == 3 else 25000] * n, "initial scores")
    for i, hand in enumerate(hands):
        counts["hands"] += 1
        following = hands[i + 1] if i + 1 < len(hands) else None
        try:
            if source == "tenhou":
                tenhou_stats(hand, counts)
                driver.replay_round(hand, i, following)
            else:
                counts["actions"] += len(hand) - 1
                mjai.verify(hand, following[0] if following else None, row["final"])
        except Exception as exc:
            counts["failed_hands"] += 1
            fail(i, exc)


def run(root, manifest, splits, output):
    failures = []
    summary = {}
    source = manifest["source"]
    seen = set()
    if not splits:
        raise ValueError("No splits selected")
    for split in splits:
        rows = manifest["splits"].get(split)
        if not rows:
            raise ValueError(f"No matches for split {split}")
        for row in rows:
            if row["sha256"] in seen:
                raise ValueError("Duplicate match in selection")
            seen.add(row["sha256"])
    with ExitStack() as stack:
        files = {}
        for split in splits:
            stats = defaultdict(Counter)
            summary[split] = stats
            for idx, row in enumerate(manifest["splits"][split]):
                name = row["archive"]
                counts = stats[row["mode"]]
                counts["games"] += 1
                for tag in row.get("tags", []):
                    counts["games_with_" + tag] += 1
                old = len(failures)

                def fail(i, exc):
                    err = dict(
                        split=split,
                        index=idx,
                        hand=i,
                        mode=row["mode"],
                        error=type(exc).__name__,
                        detail=str(exc)[:500],
                    )
                    failures.append(err)
                    print(err, flush=True)

                try:
                    if name not in files:
                        files[name] = stack.enter_context(ZipFile(root / name))
                    raw = read_entry(files[name], row["name"])
                    verify_row(row, raw, source, counts, fail)
                except Exception as exc:
                    fail(None, exc)
                    counts["file_errors"] += 1
                if old != len(failures):
                    counts["failed_games"] += 1
                if idx % 50 == 0:
                    print(split, idx, row["mode"], counts["hands"], flush=True)
            print(
                split,
                sum(c["games"] for c in stats.values()),
                sum(c["hands"] for c in stats.values()),
                "hands",
                len(failures),
                "cumulative failures",
                flush=True,
            )
            report = dict(
                source=source, inventory=manifest["inventory"], stats=summary, failures=failures
            )
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return not failures


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", choices=["tenhou", "mjai"])
    cli.add_argument("--root", type=Path)
    cli.add_argument(
        "--per-mode", type=int, help="Total balanced matches per mode, including validation"
    )
    cli.add_argument("--rare", type=int, default=8)
    cli.add_argument("--seed", default="ranked-v1")
    cli.add_argument(
        "--holdout",
        type=int,
        default=0,
        help="Reserve up to this many extra unused Tenhou games per mode",
    )
    cli.add_argument("--reuse", action="store_true")
    cli.add_argument("--split", choices=["dev", "validation", "challenge", "holdout"])
    args = cli.parse_args()
    root = args.root or Path("tests/xml") / args.source
    path = root / "selection.json"
    if args.reuse:
        if args.holdout or args.per_mode is not None or args.seed != "ranked-v1" or args.rare != 8:
            cli.error("--reuse uses the saved sample, omit selection options")
        manifest = json.loads(path.read_text())
        if manifest["source"] != args.source:
            raise ValueError("Wrong source")
    else:
        if args.holdout < 0 or (args.holdout and args.source != "tenhou"):
            cli.error("--holdout requires a nonnegative number and Tenhou archives")
        rows, counts = inventory(root, args.source)
        quota = (
            args.per_mode
            if args.per_mode is not None
            else (200 if args.source == "tenhou" else 100)
        )
        splits = sample(rows, args.source, quota, args.rare, args.seed)
        if args.holdout:
            splits["holdout"] = holdout(rows, splits, args.holdout, args.seed)
        if args.split and not splits.get(args.split):
            cli.error(f"No games selected for {args.split}")
        manifest = dict(
            source=args.source,
            holdout=args.holdout,
            inventory=counts,
            splits=splits,
            seed=args.seed,
            per_mode=quota,
            rare=args.rare,
        )
        path.write_text(json.dumps(manifest), encoding="utf-8")
    splits = [args.split] if args.split else list(manifest["splits"])
    output = root / ("report-" + (args.split or "all") + ".json")
    if not run(root, manifest, splits, output):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
