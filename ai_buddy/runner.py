"""Trusted helper inside the synthetic test's private PID and mount namespaces."""

import json
import os
from pathlib import Path
import re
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
    # Use this interpreter for version checks and every subsequent command.
    if args[0] == "snakemake":
        args = [sys.executable, "-I", "-B", "-m", *args]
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


def _versions(depth):
    def probe(*args):
        status, text = _run(args)
        if status:
            raise ValueError("version probe failed")
        return text

    def version(pattern, text):
        match = re.search(pattern, text, re.MULTILINE)
        if not match:
            raise ValueError("unrecognized version")
        return match[1]

    tools = probe("bcftools", "--version")
    result = {"python": ".".join(map(str, sys.version_info[:3])),
              "bcftools": version(r"^bcftools ([0-9.]+)$", tools),
              "htslib": version(r"^Using htslib ([0-9.]+)$", tools)}
    if depth:
        result["snakemake"] = version(r"^([0-9.]+)$", probe("snakemake", "--version"))
        result["awk"] = version(r"^((?:mawk|GNU Awk) [0-9.]+)\b", probe("awk", "-W", "version"))
    return result


def _check(output, mode, *args):
    table = Path(output)
    original = set(Path(".").iterdir())
    if mode == "existing":
        table.write_bytes(b"keep existing table\n")
        before = table.stat()
    status, log = _run(args)
    if args[0] != "snakemake" and set(Path(".").iterdir()) - original - {table}:
        raise ValueError("unexpected files")
    result = None
    if os.path.lexists(table):
        if table.is_symlink() or not table.is_file() or table.stat().st_size > 1024:
            raise ValueError("unexpected output")
        result = table.read_bytes().decode("ascii")
    if mode == "existing" and (result != "keep existing table\n" or
                               table.stat().st_ctime_ns != before.st_ctime_ns):
        raise ValueError("existing table changed")
    return {"status": status, "log": log, "table": result}


if __name__ == "__main__":
    if (__file__ != "/runner.py" or Path.cwd() != Path("/work")
            or not os.statvfs(__file__).f_flag & os.ST_RDONLY):
        sys.exit("This helper runs only inside the synthetic sandbox.")
    _limits()
    if sys.argv[1] == "versions":
        reply = _versions(sys.argv[2] == "depth")
    else:
        reply = _check(*sys.argv[1:])
    print(json.dumps(reply))
