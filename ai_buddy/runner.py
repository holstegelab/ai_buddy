"""Trusted helper inside the synthetic test's private PID and mount namespaces."""

import json
import os
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
import time


MIB = 1024 * 1024
LIMITS = {"rss_mib": 1024, "threads": 64, "file_kib": 256, "work_mib": 32, "tmp_mib": 32}
LIMIT_EXIT = 75


def _limits():
    # Children cannot raise the hard limits. NPROC is per UID, so leave
    # headroom for other sessions and check this isolated group separately.
    for kind, bound in ((resource.RLIMIT_AS, LIMITS["rss_mib"] * MIB),
                        (resource.RLIMIT_NPROC, 1024),
                        (resource.RLIMIT_FSIZE, LIMITS["file_kib"] * 1024),
                        (resource.RLIMIT_NOFILE, 256), (resource.RLIMIT_CORE, 0)):
        soft, hard = resource.getrlimit(kind)
        if hard != resource.RLIM_INFINITY:
            bound = min(bound, hard)
        resource.setrlimit(kind, (bound if soft == resource.RLIM_INFINITY else min(bound, soft), bound))


def _check_group():
    # /proc contains only this bubblewrap PID namespace. Count descendants
    # even if they started another session. Shared pages count conservatively.
    rss = tasks = 0
    for status in Path("/proc").glob("[0-9]*/status"):
        try:
            lines = status.read_bytes().splitlines()
        except (FileNotFoundError, ProcessLookupError):
            continue
        for line in lines:
            if line.startswith(b"VmRSS:"):
                rss += int(line.split()[1])
            elif line.startswith(b"Threads:"):
                tasks += int(line.split()[1])
        if rss > LIMITS["rss_mib"] * 1024 or tasks > LIMITS["threads"]:
            raise SystemExit(LIMIT_EXIT)


def _run(args):
    original = set(Path("/proc").glob("[0-9]*"))
    with tempfile.TemporaryFile(dir="/tmp") as log:
        with subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT) as child:
            try:
                while child.poll() is None:
                    _check_group()
                    time.sleep(0.025)
            finally:
                if child.poll() is None:
                    child.kill()
        if set(Path("/proc").glob("[0-9]*")) - original:
            raise ValueError("unfinished subprocess")
        size = os.fstat(log.fileno()).st_size
        if size >= LIMITS["file_kib"] * 1024:
            raise SystemExit(LIMIT_EXIT)
        if child.returncode and size > 8192:
            raise ValueError("incomplete diagnostic")
        log.seek(0)
        return child.returncode, log.read(8192).decode("utf-8", "replace")


def _check(output, *args):
    table = Path(output)
    original = set(Path(".").iterdir())
    status, log = _run(args)
    if set(Path(".").iterdir()) - original - {table}:
        raise ValueError("unexpected files")
    result = None
    if os.path.lexists(table):
        if table.is_symlink() or not table.is_file() or table.stat().st_size > 1024:
            raise ValueError("unexpected output")
        result = table.read_bytes().decode("ascii")
    return {"status": status, "log": log, "table": result}


if __name__ == "__main__":
    if (__file__ != "/runner.py" or Path.cwd() != Path("/work")
            or not os.statvfs(__file__).f_flag & os.ST_RDONLY):
        sys.exit("This helper runs only inside the synthetic sandbox.")
    _limits()
    print(json.dumps(_check(*sys.argv[1:])))
