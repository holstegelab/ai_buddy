"""Run one prepared script, check its table and describe the result. Uses only the standard library.

A copy of this file lies next to every new script, so the folder works without ai_buddy. It runs in the
same bwrap as the script. The metadata file holds no paths and can be shared once a person has read it.
The provenance file holds the local paths and stays private.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import uuid


MISSING = "NA"
HASH_LIMIT = 20 * 1024 ** 3
_TYPES = {"integer": r"[+-]?\d+", "number": r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", "string": r"\S(?:.*\S)?"}


def table_problem(lines, columns) -> str | None:
    """Compare a table with its described columns, one line at a time."""
    names = [column["name"] for column in columns]
    header = None
    names_line = "\t".join(names)
    for number, line in enumerate(lines, 1):
        cells = line.rstrip("\n").split("\t")
        if header is None:
            header = cells
            if line.rstrip("\n") == names_line + "\r":
                return "Lines end with CRLF. With csv, use lineterminator='\\n'."
            if cells != names:
                return "The header line does not have exactly the described columns, in the same order."
            continue
        if len(cells) != len(names):
            return f"Line {number} of the table has {len(cells)} columns instead of {len(names)}."
        for cell, column in zip(cells, columns):
            if cell != MISSING and not re.fullmatch(_TYPES[column["type"]], cell):
                # The value itself could be a sample name, so it is not shown.
                return (f"Line {number}, column {column['name']} is not of type {column['type']}. "
                        f"Write {MISSING} for a missing value.")
    return None if header else "The table is empty."


def _state(path: Path):
    info = path.stat()
    return info.st_size, info.st_mtime_ns


def _checksum(path: Path) -> str | None:
    if path.stat().st_size > HASH_LIMIT:
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(path: Path, data: dict):
    with path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def main(argv: list[str]) -> int:
    folder = Path(__file__).resolve().parent
    metadata = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
    details, resource = metadata["ai_buddy"], metadata["resources"][0]
    script = folder / argv[0]
    parser = argparse.ArgumentParser(prog=script.name, allow_abbrev=False)
    for item in details["inputs"] + details["settings"]:
        parser.add_argument("--" + item["name"].replace("_", "-"), dest=item["name"], required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = vars(parser.parse_args(argv[1:]))
    output = args["output"]
    shared, private = (output.with_name(f"{output.stem}.{kind}.json") for kind in ("metadata", "provenance"))
    if existing := [path.name for path in (output, shared, private) if path.exists()]:
        sys.exit(f"Already there: {', '.join(existing)}. Nothing was run. Move the files or choose another --output.")
    if _checksum(script) != details["script"]["hash"]:
        sys.exit(f"{script.name} was changed after the agents checked it. Nothing was run.")
    inputs = {item["name"]: Path(args[item["name"]]) for item in details["inputs"]}
    before = {name: _state(path) for name, path in inputs.items()}

    started = _now()
    status = subprocess.run([sys.executable, "-I", "-B", str(script), *argv[1:]]).returncode
    if status:
        print("The script failed, so no metadata was written.", file=sys.stderr)
        return status if status > 0 else 1
    finished = _now()
    with output.open(encoding="utf-8", newline="\n") as handle:
        problem = table_problem(handle, resource["schema"]["fields"])
    if problem:
        sys.exit(f"{problem} Do not use {output.name}. No metadata was written.")
    checksums = {name: _checksum(path) for name, path in inputs.items()}
    if before != {name: _state(path) for name, path in inputs.items()}:
        sys.exit(f"An input file changed during the run. Do not use {output.name}. No metadata was written.")

    identifier = uuid.uuid4().urn
    metadata.update(id=identifier, created=finished)
    resource.update(path=output.name, bytes=output.stat().st_size, hash=_checksum(output))
    for item in details["inputs"]:
        item.update(bytes=before[item["name"]][0], hash=checksums[item["name"]])
        if item["hash"] is None:
            item["note"] = "No checksum, because the file is larger than 20 GB."
    for item in details["settings"]:
        item["value"] = args[item["name"]]
    details["run"] = {"started": started, "finished": finished, "python": platform.python_version()}
    _write(shared, metadata)
    _write(private, {
        "describes": identifier, "output": str(output.resolve()), "folder": str(folder),
        "inputs": {name: str(path.resolve()) for name, path in inputs.items()},
        "command": ["python", "-I", "-B", Path(__file__).name, *argv], "slurm_job": os.environ.get("SLURM_JOB_ID"), "computer": platform.node(),
    })
    print(f"Checked {output.name} and described it in {shared.name}. {private.name} holds local paths, keep it private.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, UnicodeDecodeError) as exc:
        sys.exit(f"Stopped. {getattr(exc, 'filename', None) or 'The table'}: "
                 f"{getattr(exc, 'strerror', None) or 'not UTF-8 text'}. No metadata was written.")
