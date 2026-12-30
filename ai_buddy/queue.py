"""Private, idempotent storage of confirmed specifications, without chat text."""

import json
import os
from pathlib import Path
import re
import stat
import tempfile

from .budget import Gap


def _record(directory: Path, key: str) -> Path:
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{64}", key):
        raise ValueError("Provide a complete request key.")
    if (directory.is_symlink() or not directory.is_dir()
            or stat.S_IMODE(directory.stat().st_mode) != 0o700):
        raise ValueError("Provide a private local queue directory with permissions 0700.")
    return directory / (key + ".json")


def _read(path: Path) -> str:
    """Apply identical limits and permissions to duplicate saves and intake."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600
                    or not 0 < info.st_size <= 4096):
                raise ValueError("Require a regular pending record with permissions 0600.")
            return os.read(fd, 4097).decode("utf-8")
        finally:
            os.close(fd)
    except (OSError, UnicodeError):
        raise ValueError("Unsafe or unreadable pending record.") from None


def enqueue(directory: Path, gap: Gap) -> str:
    """Write one complete record per distinct catalog match. Never dispatch."""
    pending = _record(directory, gap.key)
    body = json.dumps(gap.spec(), sort_keys=True, indent=2) + "\n"
    with tempfile.NamedTemporaryFile("w", dir=directory, encoding="utf-8") as file:
        file.write(body)
        file.flush()
        os.fsync(file.fileno())
        try:
            os.link(file.name, pending)
        except FileExistsError:
            pass
        if _read(pending) != body:
            raise ValueError("A different local queue record already exists.")
    return gap.key


def read_pending(directory: Path, key: str, catalog) -> Gap:
    """Reconstruct only a recognized, complete specification on current main."""
    from .pilot import DepthRequest
    from .carriers import CarrierRequest

    body = _read(_record(directory, key))
    try:
        data = json.loads(body)
        if data["task"] == "carriers":
            gap = Gap.confirm(catalog, CarrierRequest(data["ploidy"], data["missing_gt"]))
        else:
            request = DepthRequest(data["threshold"], data["missing"], data["denominator"])
            gap = Gap.confirm(catalog, request, empty=data["empty"])
    except (TypeError, KeyError, ValueError, RecursionError):
        raise ValueError("Reconfirm the pending request against the catalog.") from None
    if gap.key != key or body != json.dumps(gap.spec(), sort_keys=True, indent=2) + "\n":
        raise ValueError("Stale or altered specification. Recheck the catalog.")
    return gap
