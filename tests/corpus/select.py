"""Offline selection of independent full matches. No downloads or log uploads."""

import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from zipfile import ZipFile

MODES = ("3E", "3S", "4E", "4S")


def tags(raw):
    """Rare-event strata derived from the recording, never from engine output."""
    result = set()
    for kind in re.findall(rb'<RYUUKYOKU [^>]*?type="(\w+)"', raw):
        result.add(kind.decode())
    if b'paoWho="' in raw:
        result.add("pao")
    if re.search(rb"<AGARI[^>]+/>\s*<AGARI", raw):
        result.add("double_ron")
    if re.search(rb'<REACH [^>]*step="1"[^>]*/>\s*<[DEFG]\d+/>\s*<AGARI', raw):
        result.add("declaration_ron")
    if re.search(rb'<N [^>]*m="(?:30752|31008|31264|31520)"[^>]*/>\s*<AGARI', raw):
        result.add("kita_ron")
    if re.search(rb'<N [^>]*m="(?:30752|31008|31264|31520)"[^>]*/>\s*<DORA', raw):
        result.add("kita_after_kan")
    for ids in re.findall(rb' yakuman="([\d,]+)"', raw):
        result.update("yakuman_" + i.decode() for i in ids.split(b","))
        if b"," in ids:
            result.add("multiple_yakuman")
    for pairs in re.findall(rb' yaku="([\d,]+)"', raw):
        for i in pairs.split(b",")[::2]:
            if i in (b"3", b"4", b"5", b"6", b"21", b"26", b"27", b"31", b"32"):
                result.add("yaku_" + i.decode())
    return sorted(result)


def read_entry(z, name):
    data = z.read(name)
    return gzip.decompress(data) if data.startswith(b"\x1f\x8b") else data


def inventory(root, source):
    manifest = root / "selection.json"
    if manifest.is_file() and json.loads(manifest.read_text(encoding="utf-8")).get("compact"):
        raise ValueError("Fixed regression sample. Use --reuse or supply full archives via --root")
    counts = Counter()
    seen, contents = set(), set()
    rows = []
    for path in sorted(root.glob("*.zip")):
        with ZipFile(path) as z:
            if source == "mjai":
                games = json.loads(z.read("games.json"))
                if games["date"] < "2026-12-13":
                    raise ValueError("Use the RiichiLab CC BY 4.0 archives")
                entries = [("logs/" + g["game_uuid"] + ".jsonl.gz", g) for g in games["games"]]
            else:
                entries = [
                    (n, None) for n in z.namelist() if n.endswith((".mjlog", ".xml", ".xml.gz"))
                ]
            if not entries:
                raise ValueError(f"No games in {path}")
            for pos, (name, g) in enumerate(entries):
                counts["files"] += 1
                if g and any(p["is_penalized"] or p["is_disconnected"] for p in g["players"]):
                    counts["penalty_or_disconnect"] += 1
                    continue
                raw = read_entry(z, name)
                digest = hashlib.sha256(raw).hexdigest()
                if g:
                    uid = g["game_uuid"]
                    mode = str(g["player_count"]) + "S"
                    features = []
                else:
                    m = re.search(rb'<GO [^>]*type="(\d+)"', raw)
                    if not m:
                        raise ValueError(f"Missing GO: {name}")
                    code = int(m[1])
                    if code & 6 or not code & 1 or not re.search(rb'<GO [^>]*lobby="0"', raw):
                        counts["other_rules"] += 1
                        continue
                    mode = ("3" if code & 16 else "4") + ("S" if code & 8 else "E")
                    uid = Path(name).name.split("&")[0] if "gm-" in name else digest
                    features = tags(raw)
                if uid in seen or digest in contents:
                    counts["duplicates"] += 1
                    continue
                seen.add(uid)
                contents.add(digest)
                counts[mode] += 1
                row = dict(
                    position=pos,
                    archive=path.name,
                    name=name,
                    mode=mode,
                    sha256=digest,
                    tags=features,
                )
                if g:
                    row["date"] = games["date"]
                    row["final"] = [{"score": p["score"], "rank": p["rank"]} for p in g["players"]]
                rows.append(row)
    return rows, dict(counts)


def sample(rows, source, per_mode, rare, seed):
    """Reserve validation matches before selecting challenge matches."""
    if per_mode < 2 or per_mode % 2 or rare < 0:
        raise ValueError("Expected a positive even per-mode quota and non-negative rare quota")
    groups = defaultdict(list)
    for r in sorted(rows, key=lambda r: hashlib.sha256((seed + r["sha256"]).encode()).digest()):
        groups[r["mode"]].append(r)
    selected = defaultdict(list)
    pool = []
    for mode in MODES if source == "tenhou" else ("3S", "4S"):
        group = groups[mode]
        if len(group) < per_mode:
            raise ValueError(f"{mode}: need {per_mode} matches, found {len(group)}")
        if source == "mjai":
            # Keep later matches for validation, independent of local filenames.
            days = sorted({r["date"] for r in group})
            if len(days) != 2:
                raise ValueError("Expected two daily archives")
            for day, split in zip(days, ("dev", "validation")):
                batch = [r for r in group if r["date"] == day][: per_mode // 2]
                if len(batch) != per_mode // 2:
                    raise ValueError("Insufficient daily quota")
                selected[split].extend(batch)
        else:
            # Keep the initial archive probes out of validation. Assign whole games.
            balanced = group[:per_mode]
            candidates = [r for r in balanced[per_mode // 2 :] if r["position"] >= 34]
            quota = max(1, per_mode // 4)
            if len(candidates) < quota:
                raise ValueError(f"{mode}: too few untouched games for validation")
            validation = candidates[:quota]
            reserved = {r["sha256"] for r in validation}
            selected["dev"].extend(r for r in balanced if r["sha256"] not in reserved)
            selected["validation"].extend(validation)
            pool.extend(group[per_mode:])
    hits = Counter()
    # Mix modes before filling quotas so no mode gets first choice.
    pool.sort(key=lambda r: hashlib.sha256((seed + r["sha256"]).encode()).digest())
    for r in pool:
        if any(hits[t] < rare for t in r["tags"]):
            selected["challenge"].append(r)
            hits.update(r["tags"])
    return dict(selected)


def holdout(rows, splits, limit, seed):
    """Unseen games per mode, with an explicit cap when a mode is scarce."""
    used = {r["sha256"] for batch in splits.values() for r in batch}
    matches = []
    for mode in MODES:
        candidates = [
            r for r in rows if r["mode"] == mode and r["sha256"] not in used and r["position"] >= 34
        ]
        if not candidates:
            raise ValueError(f"No untouched games left in {mode}")
        candidates.sort(
            key=lambda r: hashlib.sha256(("holdout" + seed + r["sha256"]).encode()).digest()
        )
        matches.extend(candidates[:limit])
    return matches
