"""Export a verified, local-only subset of an existing regression manifest."""

import argparse
import hashlib
import json
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from .select import read_entry


def compact(root: Path, output: Path, max_mib: int | None = None):
    """Build in a sibling directory. Never alter the original corpus."""
    if output.exists():
        raise FileExistsError(output)
    manifest = json.loads((root / "selection.json").read_text(encoding="utf-8"))
    suffix = {"tenhou": "xml", "mjai": "jsonl"}[manifest["source"]]
    splits = manifest["splits"]
    if not splits or not all(splits.values()):
        raise ValueError("Empty selection or split")
    rows = [row for group in splits.values() for row in group]
    if len({row["sha256"] for row in rows}) != len(rows):
        raise ValueError("Duplicate match in selection")

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp) / "export"
        stage.mkdir(mode=0o700)
        archive = stage / "selected.zip"
        with ExitStack() as stack, ZipFile(archive, "x", ZIP_DEFLATED, compresslevel=9) as out:
            opened = {}
            for index, row in enumerate(rows):
                name = row["archive"]
                if Path(name).name != name or not name.endswith(".zip"):
                    raise ValueError("Expected an archive filename")
                if name not in opened:
                    opened[name] = stack.enter_context(ZipFile(root / name))
                raw = read_entry(opened[name], row["name"])
                row["archive"] = archive.name
                row["name"] = f"{index}.{suffix}"
                out.writestr(row["name"], raw)

        # Verify the actual exported bytes against the original, uncompressed digests.
        with ZipFile(archive) as saved:
            for row in rows:
                if hashlib.sha256(read_entry(saved, row["name"])).hexdigest() != row["sha256"]:
                    raise ValueError(f"Content differs from manifest at {row['name']}")

        manifest["compact"] = True
        (stage / "selection.json").write_text(
            json.dumps(manifest, separators=(",", ":")), encoding="utf-8"
        )
        size = sum(p.stat().st_size for p in stage.iterdir())
        if max_mib is not None and size > max_mib * 1024**2:
            raise ValueError(f"Export exceeds {max_mib} MiB")
        stage.rename(output)
    return len(rows), size


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path, help="Source directory containing selection.json")
    cli.add_argument("output", type=Path, help="New directory for the compact set")
    cli.add_argument("--max-mib", type=int, help="Fail if the ZIP and manifest exceed this size")
    args = cli.parse_args()
    count, size = compact(args.root, args.output, args.max_mib)
    print(f"Verified {count} games, {size / 1024**2:.2f} MiB in {args.output}")


if __name__ == "__main__":
    main()
