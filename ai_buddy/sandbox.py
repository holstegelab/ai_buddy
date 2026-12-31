"""Run a new script on invented examples in bubblewrap, without network or lab files."""

import json
import os
from pathlib import Path
import shutil
import subprocess

from .runner import LIMIT_EXIT, LIMITS, MIB


class SandboxError(Exception):
    pass


def _sandbox(work: Path, runtime: Path | None, files: tuple[str, ...]) -> list[str]:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise SandboxError("bubblewrap unavailable")
    argv = [bwrap, "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent",
            "--cap-drop", "ALL", "--new-session", "--proc", "/proc", "--dev", "/dev",
            "--size", str(4 * MIB), "--tmpfs", "/dev/shm", "--remount-ro", "/dev",
            "--size", str(LIMITS["tmp_mib"] * MIB), "--tmpfs", "/tmp",
            "--size", str(LIMITS["work_mib"] * MIB), "--tmpfs", "/work",
            "--ro-bind", str(Path(__file__).with_name("runner.py").resolve()), "/runner.py"]
    for path in ("/usr/bin", "/usr/lib", "/usr/lib64", "/usr/share", "/bin", "/lib", "/lib64",
                 "/etc/ld.so.cache"):
        if Path(path).exists():
            argv += ["--ro-bind", path, path]
    path_env = "/usr/bin:/bin"
    if runtime:
        # Keep the original interpreter path for conda entry-point shebangs.
        if runtime.is_symlink():
            raise SandboxError("provide a dedicated conda runtime")
        runtime = runtime.resolve()
        if (":" in str(runtime) or not str(runtime).isprintable()
                or any(not (runtime / name).is_dir() or (runtime / name).is_symlink()
                       for name in ("bin", "lib", "conda-meta"))):
            raise SandboxError("provide a dedicated conda runtime")
        python = (runtime / "bin/python").resolve()
        if python.parent != runtime / "bin" or not python.is_file() or not os.access(python, os.X_OK):
            raise SandboxError("incomplete or unsafe conda runtime")
        for name in ("bin", "lib", "share"):
            directory = runtime / name
            if directory.is_dir() and not directory.is_symlink():
                argv += ["--ro-bind", str(directory), str(directory)]
        path_env = f"{runtime}/bin:/usr/bin:/bin"
    for name in files:
        argv += ["--ro-bind", str(work / name), "/work/" + name]
    for key, value in {"HOME": "/tmp", "TMPDIR": "/tmp", "USER": "demo", "PATH": path_env,
                       "LANG": "C.UTF-8", "OPENBLAS_NUM_THREADS": "1",
                       "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}.items():
        argv += ["--setenv", key, value]
    python = "python" if runtime else "python3"
    return argv + ["--remount-ro", "/", "--chdir", "/work", python, "-I", "-B", "/runner.py"]


def _execute(command: list[str], timeout: int) -> dict:
    # Only the trusted helper writes this one reply. Candidate logs stay on
    # capped tmpfs. The PID namespace tears down descendants on timeout.
    try:
        result = subprocess.run(command, cwd="/", env={}, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
        if result.returncode == LIMIT_EXIT:
            raise SandboxError("isolated resource limit exceeded")
        if result.returncode:
            raise SandboxError("isolated helper failed, check runtime, inputs and outputs")
        reply = json.loads(result.stdout)
        if (not isinstance(reply, dict) or set(reply) != {"status", "log", "table"}
                or type(reply["status"]) is not int
                or not isinstance(reply["log"], str) or len(reply["log"]) > 8192
                or reply["table"] is not None
                and (not isinstance(reply["table"], str) or len(reply["table"]) > 1024)):
            raise SandboxError("invalid isolated result")
        return reply
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        raise SandboxError("isolated check failed or timed out") from None
