"""Independent synthetic checks for the two confirmed changes."""

from dataclasses import asdict, dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Callable
from weakref import WeakKeyDictionary

from . import carrier_checks as carriers
from .base import ENV_BLOB, check_base
from .branch import Branch, BranchError
from .catalog import CARRIER, ENV_FILE, PILOT, CatalogError
from .llama import agent_reply, LlamaError
from .runner import LIMIT_EXIT, LIMITS, MIB


# Exact contents inspected for safe execution, including a deliberately faulty
# fixture. This is not a pass list. Unfamiliar code needs a new inspection.
INSPECTED = frozenset({
    "e2beaae7e8a4b23cea11a90a7ba2be2f1d7165b949726b3f9d6c9bc231c8f4b1",
    "7fa6548f2b0d731ec7cb21cad14c8cbacfe2ab790711e79edaaad7f44cce5977",
})
VCF = """##fileformat=VCFv4.2
##contig=<ID=chr1,length=1000>
##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">
##FORMAT=<ID=DP,Number=1,Type=Integer,Description="Read depth">
#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tA\tB\tC
chr1\t101\t.\tA\tG\t.\tPASS\t.\tGT:DP\t0/1:8\t0/0:10\t1/1:.
chr1\t102\t.\tT\tC\t.\tPASS\t.\tGT:DP\t0/1:.\t./.:.\t0/0:.
chr1\t103\t.\tA\tC,G\t.\tPASS\t.\tGT:DP\t./.:0\t0/2:9\t0/0:14
chr1\t103\t.\tA\tT\t.\tPASS\t.\tGT:DP\t0/1:.\t0/0:4\t./.:.
"""
# Derived by hand, independently of the writer and the command builder.
EXPECTED = {
    "all": "chr1\t101\t1\t33.33%\nchr1\t102\t0\t0.00%\nchr1\t103\t2\t66.67%\nchr1\t103\t1\t33.33%\n",
    "observed": "chr1\t101\t1\t50.00%\nchr1\t102\t0\tNA\nchr1\t103\t2\t66.67%\nchr1\t103\t1\t100.00%\n",
}
OUTPUT = "demo.low_dp_counts.tsv"


class ReviewError(Exception):
    pass


@dataclass(frozen=True)
class Inspection:
    """Trusted operator attestation after reading this exact change, never model input."""

    commit: str
    digest: str


def _inspect_new(branch: Branch, commit: str, code: str, digest: str,
                 inspection: Inspection | None, model: Path | None, llama_runtime: Path | None,
                 llama_threads: int, llama_timeout: float, gpu_layers: int):
    if type(inspection) is not Inspection or inspection != Inspection(commit, digest):
        raise ReviewError("unfamiliar code needs a trusted inspection for this commit and digest")
    if model is None or llama_runtime is None:
        raise ReviewError("unfamiliar code needs an independent local review session")
    diff = branch.git("diff", branch.gap.revision, commit, "--", branch.script)
    prompt = (
        "Check this full Snakemake workflow and its diff for safe isolated testing. "
        "Review inputs, side effects, resource use, paths, dependencies and privacy. "
        "Check one row per VCF record, FORMAT/DP <10 reads regardless of GT, missing DP never low. "
        "Default all divides by all samples. Opt-in observed divides by samples with DP, "
        "NA for no DP, no observed region mode. Reject other denominator values. "
        "Independently derive both headerless TSVs for the invented VCF. Columns are CHROM, POS, "
        "low count, percentage (two decimals with % or NA). Include final newlines. "
        'Return {"safe_to_test": true, "concerns": [], "expected": {"all": "TSV", "observed": "TSV"}}. '
        "If unsafe or uncertain set safe_to_test false and report concerns.\n"
        + json.dumps({"workflow": code, "diff": diff, "synthetic_vcf": VCF})
    )
    expected = EXPECTED
    if branch.new_file:
        expected = {"carriers": carriers.TABLE, "empty": carriers.COLUMNS}
        prompt = (
            "Independently inspect this new Python command for safety, privacy and resource use. "
            "Check streaming bcftools query, no new dependencies, no overwrite or partial output. "
            "Check one TSV row per VCF record and ALT in order. Count each carrier once using "
            "complete diploid GTs only. Include phased calls. Skip no ALT, reject called non-diploids "
            "and invalid alleles. No filters. Derive the TSV for this VCF and for header-only input. "
            "Use the header CHROM POS REF ALT carriers with tabs and a final newline. "
            'Return {"safe_to_test": true, "concerns": [], "expected": {"carriers": "TSV", "empty": "TSV"}}. '
            "If unsafe or uncertain set safe_to_test false and report concerns.\n"
            + json.dumps({"new_file_diff": diff, "synthetic_vcf": carriers.VCF})
        )
    try:
        answer = agent_reply("review", prompt, model=model, runtime=llama_runtime,
                             threads=llama_threads, timeout=llama_timeout, gpu_layers=gpu_layers)
    except LlamaError:
        raise ReviewError("local review unavailable or malformed") from None
    if (answer != {"safe_to_test": True, "concerns": [], "expected": expected}
            or answer["safe_to_test"] is not True):
        raise ReviewError("independent review uncertain or inconsistent, ask a bioinformatician")


def _sandbox(work: Path | None, runtime: Path | None, *, script: str = PILOT) -> list[str]:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise ReviewError("bubblewrap unavailable")
    argv = [bwrap, "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent",
            "--cap-drop", "ALL", "--new-session", "--proc", "/proc", "--dev", "/dev",
            "--size", str(4 * MIB), "--tmpfs", "/dev/shm", "--remount-ro", "/dev",
            "--size", str(LIMITS["tmp_mib"] * MIB), "--tmpfs", "/tmp",
            "--size", str(LIMITS["work_mib"] * MIB), "--tmpfs", "/work",
            "--ro-bind", str(Path(__file__).with_name("runner.py").resolve()), "/runner.py"]
    if script == PILOT:
        # Debian's /usr/bin/awk traverses /etc/alternatives, which stays outside.
        awk = Path("/usr/bin/awk").resolve()
        if not awk.is_file() or awk.parent != Path("/usr/bin") or not os.access(awk, os.X_OK):
            raise ReviewError("system awk unavailable")
        argv += ["--ro-bind", str(awk), "/tools/awk"]
    for path in ("/usr/bin", "/usr/lib", "/usr/lib64", "/usr/share", "/bin", "/lib", "/lib64",
                 "/etc/ld.so.cache"):
        if Path(path).exists():
            argv += ["--ro-bind", path, path]
    path_env = "/tools:/usr/bin:/bin"
    if runtime:
        # Keep the original interpreter path for conda entry-point shebangs.
        if runtime.is_symlink():
            raise ReviewError("provide a dedicated conda runtime")
        runtime = runtime.resolve()
        if (":" in str(runtime) or not str(runtime).isprintable()
                or any(not (runtime / name).is_dir() or (runtime / name).is_symlink()
                       for name in ("bin", "lib", "conda-meta"))):
            raise ReviewError("provide a dedicated conda runtime")
        tools = ("bcftools", "python") if script == CARRIER else ("snakemake", "bcftools", "python")
        for tool in tools:
            executable = (runtime / "bin" / tool).resolve()
            if (executable.parent != runtime / "bin" or not executable.is_file()
                    or not os.access(executable, os.X_OK)):
                raise ReviewError("incomplete or unsafe conda runtime")
        for name in ("bin", "lib", "share"):
            directory = runtime / name
            if directory.is_dir() and not directory.is_symlink():
                argv += ["--ro-bind", str(directory), str(directory)]
        path_env = f"/tools:{runtime}/bin:/usr/bin:/bin"
    if work is not None:
        for name in (script, "demo.vcf", "demo.bed", "envs"):
            if (work / name).exists():
                argv += ["--ro-bind", str(work / name), "/work/" + name]
    for key, value in {"HOME": "/tmp", "TMPDIR": "/tmp", "USER": "demo", "PATH": path_env,
                       "LANG": "C.UTF-8", "OPENBLAS_NUM_THREADS": "1",
                       "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}.items():
        argv += ["--setenv", key, value]
    python = "python" if runtime else "python3"
    return argv + ["--remount-ro", "/", "--chdir", "/work", python, "-I", "-B", "/runner.py"]


def _execute(command: list[str], timeout: int, *, probe: bool = False) -> dict:
    # Only the trusted helper writes this one reply. Candidate logs stay on
    # capped tmpfs. The PID namespace tears down descendants on timeout.
    try:
        result = subprocess.run(command, cwd="/", env={}, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
        if result.returncode == LIMIT_EXIT:
            raise ReviewError("isolated resource limit exceeded")
        if result.returncode:
            raise ReviewError("isolated helper failed, check runtime, inputs and outputs")
        reply = json.loads(result.stdout)
        if not isinstance(reply, dict):
            raise ReviewError("invalid isolated result")
        if not probe and (set(reply) != {"status", "log", "table"} or type(reply["status"]) is not int
                          or not isinstance(reply["log"], str) or len(reply["log"]) > 8192
                          or reply["table"] is not None and
                          (not isinstance(reply["table"], str) or len(reply["table"]) > 1024)):
            raise ReviewError("invalid isolated result")
        return reply
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        raise ReviewError("isolated check failed or timed out") from None


@dataclass(frozen=True)
class Runtime:
    kind: str
    python: str
    bcftools: str
    htslib: str
    snakemake: str | None = None
    awk: str | None = None


def _probe(runtime: Path | None, script: str) -> Runtime:
    prefix = _sandbox(None, runtime, script=script)
    versions = _execute([*prefix, "versions", "depth" if script == PILOT else "carriers"], 30, probe=True)
    fields = {"python", "bcftools", "htslib"}
    if script == PILOT:
        fields.update(("snakemake", "awk"))
    if set(versions) != fields or any(
            not isinstance(value, str) or not re.fullmatch(
                (r"(?:GNU Awk|mawk) " if key == "awk" else "") + r"[0-9]+(?:\.[0-9]+){1,3}", value)
            for key, value in versions.items()):
        raise ReviewError("cannot verify isolated tool versions")
    return Runtime("conda" if runtime else "system", **versions)


def _runtime_matches(tools: Runtime | None, script: str) -> bool:
    return bool(tools and tools.kind == "conda" and tools.python.startswith("3.11.")
                and tools.bcftools == tools.htslib == "1.17"
                and (script == CARRIER or tools.snakemake and tools.snakemake.startswith("7.") and tools.awk))


def run_synthetic(source: str, mode: str, runtime: Path | None = None) -> str:
    """Direct calls are limited to the independently inspected pilot fixtures."""
    if hashlib.sha256(source.encode()).hexdigest() not in INSPECTED or mode not in EXPECTED:
        raise ReviewError("uninspected candidate or test mode")
    return _run_synthetic(source, mode, runtime, None)


def _unchanged(inputs: dict[Path, bytes]):
    for path, data in inputs.items():
        if (path.parent.is_symlink() or path.is_symlink() or not path.is_file()
                or path.stat().st_size != len(data) or path.read_bytes() != data):
            raise ReviewError("synthetic input changed")


def _specific_error(log: str, pattern: str) -> bool:
    if re.search(r"read-only file system|permission denied|no such file|not found|i/o error|"
                 r"input/output error|no space left|cannot allocate|memoryerror|file too large|"
                 r"\b(?:cannot|could not|failed to) (?:open|access|write|load|start|execute)\b|"
                 r"importerror|modulenotfounderror|syntaxerror|missinginputexception|"
                 r"error while loading shared libraries|resource temporarily unavailable", log, re.I):
        return False
    return any("--config" not in line and re.search(pattern, line, re.I) for line in log.splitlines())


def _diagnosed(log: bytes | str, region: bool) -> bool:
    if isinstance(log, bytes):
        log = log.decode("utf-8", "replace")
    if region:
        # The inspected pilot uses a combined message for these two invalid choices.
        pattern = (r"\binvalid denominator or unsupported region\b|"
                   r"(?=.*\bobserved\b)(?=.*(?<![./])\b(?:region|whole[- ]file)\b)"
                   r".*\b(?:unsupported|not supported|incompatible|not allowed|"
                   r"cannot (?:be )?(?:used?|combined?)|requires? (?:a )?whole[- ]file|"
                   r"only (?:for |in )?whole[- ]file|whole[- ]file only)\b")
    else:
        pattern = (r"\b(?:invalid|unknown|unsupported|unrecognized) (?:value for )?denominator\b|"
                   r"\bdenominator\b.*\b(?:must be|should be|is invalid|is not supported)\b")
    return _specific_error(log, pattern)


def _run_synthetic(source: str, mode: str, runtime: Path | None, environment: str | None) -> str:
    """Only invoked after inspection. Inputs stay read-only during both steps."""
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        inputs = {work / PILOT: source.encode(), work / "demo.vcf": VCF.encode()}
        if mode == "explicit_all":
            inputs[work / "demo.bed"] = b"chr1\t100\t103\n"
        if environment is not None:
            (work / "envs").mkdir()
            inputs[work / ENV_FILE] = environment.encode()
        for path, data in inputs.items():
            path.write_bytes(data)
        prefix = [*_sandbox(work, runtime), OUTPUT, mode]
        args = ["snakemake", "--cores", "1", "--snakefile", PILOT]
        target = [OUTPUT, "--config", "vcf=demo.vcf"]
        if mode == "explicit_all":
            # A failed dry run is evidence of input validation only when it
            # specifically diagnoses the invalid setting. Discard its raw log.
            for options in (["denominator=invalid"], ["denominator=observed", "region=demo.bed"]):
                result = _execute([*prefix, *args, "--dry-run", *target, *options], 60)
                _unchanged(inputs)
                if (result["status"] != 1 or result["table"] is not None
                        or not _diagnosed(result["log"], "region=demo.bed" in options)):
                    raise ReviewError("could not verify rejection of unsupported settings")
            target.append("denominator=all")
        elif mode == "observed":
            target.append("denominator=observed")
        for step, options in (("dry run", ["--dry-run"]), ("workflow", [])):
            result = _execute([*prefix, *args, *options, *target], 60)
            _unchanged(inputs)
            if result["status"]:
                raise ReviewError(f"isolated {step} failed")
            if options and result["table"] is not None:
                raise ReviewError("dry run produced an output")
        if result["table"] is None:
            raise ReviewError("missing or unexpected output")
        return result["table"]


def _run_carriers(source: str, mode: str, runtime: Path | None) -> str:
    """Run a single inspected command with fresh, read-only synthetic inputs."""
    vcf, diagnostic = carriers.INVALID.get(mode, (carriers.HEADER if mode == "empty" else carriers.VCF, None))
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        inputs = {work / CARRIER: source.encode(), work / "demo.vcf": vcf.encode()}
        for path, data in inputs.items():
            path.write_bytes(data)
        prefix = _sandbox(work, runtime, script=CARRIER)
        args = ["python" if runtime else "python3", "-I", "-B", CARRIER,
                "--vcf", "demo.vcf", "--output", carriers.OUTPUT]
        result = _execute([*prefix, carriers.OUTPUT, mode, *args], 30)
        _unchanged(inputs)
        if diagnostic:
            if (result["status"] not in (1, 2) or not _specific_error(result["log"], diagnostic)
                    or mode != "existing" and result["table"] is not None):
                raise ReviewError("expected specific rejection and no partial output")
            return "rejected"
        if result["status"] or result["table"] is None:
            raise ReviewError("carrier command failed or returned an unexpected table")
        return result["table"]


def _expected(branch: Branch):
    return carriers.EXPECTED if branch.new_file else EXPECTED


def _inspected(branch: Branch, digest: str):
    return digest in (carriers.INSPECTED if branch.new_file else INSPECTED)


# A JSON record is audit history only. After restart rerun the real checks.
_verified = WeakKeyDictionary()


@dataclass(frozen=True, eq=False)
class Review:
    request_id: str
    commit: str
    digest: str
    runner: str
    observed: dict[str, str]
    errors: tuple[str, ...]
    runtime: Runtime | None = None

    @property
    def passed(self) -> bool:
        return (self in _verified and self.runner == "bubblewrap"
                and not self.errors and self.observed == _expected(_verified[self][0]))

    @property
    def runtime_matches(self) -> bool:
        return self.passed and _runtime_matches(self.runtime, _verified[self][0].script)

    def require_current(self, branch: Branch, *, publication: bool = False):
        if (type(self) is not Review or not self.passed
                or _verified[self] != (branch, self.request_id, self.commit, self.digest, self.runtime)):
            raise ReviewError("No current passing review. Reinspect and repeat the synthetic checks.")
        if publication and not self.runtime_matches:
            raise ReviewError("Runtime mismatch. Repeat review with the advertised conda environment.")
        try:
            branch.verify_history(self.commit)
            code = branch.file(self.commit, branch.script)
            if branch.tip() != self.commit or hashlib.sha256(code.encode()).hexdigest() != self.digest:
                raise ReviewError("Branch changed. Repeat inspection and the synthetic checks.")
            if publication and branch.has_notes(self.commit) and not branch.notes_current(self.commit):
                raise ReviewError("Notes carried from an earlier revision need a fresh documentation check.")
        except BranchError:
            raise ReviewError("Could not verify the current candidate.") from None


def inspect_change(branch: Branch, commit: str, *, inspection: Inspection | None = None,
                   model: Path | None = None, llama_runtime: Path | None = None,
                   llama_threads: int = 4, llama_timeout: float = 120, gpu_layers: int = 0) -> str:
    """Compare the complete tree with the reviewed base before any execution."""
    try:
        check_base(branch.gap, branch.git)
    except CatalogError as exc:
        raise ReviewError(str(exc)) from None
    branch.verify_history(commit)
    code = branch.file(commit, branch.script)
    digest = hashlib.sha256(code.encode()).hexdigest()
    if branch.notes_current(commit):
        # A code correction may carry old notes privately until documentation
        # is refreshed. An actual notes commit must match the complete example.
        from .documentation import DocumentationError, validate_notes

        try:
            validate_notes(branch.file(commit, branch.notes), digest, script=branch.script)
        except DocumentationError:
            raise ReviewError("documentation disagrees with the workflow or synthetic results") from None
    if not _inspected(branch, digest):
        _inspect_new(branch, commit, code, digest, inspection, model, llama_runtime,
                     llama_threads, llama_timeout, gpu_layers)
    if branch.tip() != commit:
        raise ReviewError("branch changed during inspection")
    return code


def review(branch: Branch, *, runtime: Path | None = None, test_runner: Callable | None = None,
           model: Path | None = None, llama_runtime: Path | None = None,
           llama_threads: int = 4, llama_timeout: float = 120, gpu_layers: int = 0,
           inspection: Inspection | None = None) -> Review:
    """Record failed and skipped checks locally as well as successful results."""
    commit = branch.tip()
    errors, observed, digest, checked = [], {}, "", "pending"
    explicit_all = tools = None
    runner = "simulation" if test_runner is not None else "bubblewrap"
    try:
        digest = hashlib.sha256(branch.file(commit, branch.script).encode()).hexdigest()
        code = inspect_change(branch, commit, model=model, llama_runtime=llama_runtime,
                              llama_threads=llama_threads, llama_timeout=llama_timeout,
                              gpu_layers=gpu_layers, inspection=inspection)
        checked = "inspected fixture" if _inspected(branch, digest) else "operator and local reviewer"
        environment = branch.file(commit, ENV_FILE)
        expectations = dict(_expected(branch))
        if test_runner is None:
            tools = _probe(runtime, branch.script)
            if not branch.new_file:
                expectations["explicit_all"] = EXPECTED["all"]
        for mode, expected in expectations.items():
            try:
                if test_runner is not None:
                    result = test_runner(code, mode)
                elif branch.new_file:
                    result = _run_carriers(code, mode, runtime)
                else:
                    result = _run_synthetic(code, mode, runtime, environment)
                if not isinstance(result, str) or len(result) > 1024:
                    raise ReviewError("unexpected synthetic output")
                if mode == "explicit_all":
                    explicit_all = result
                else:
                    observed[mode] = result
                if result != expected:
                    errors.append(f"{mode} table differs from the independent expectation")
            except ReviewError as exc:
                errors.append(f"{mode} skipped or failed — {exc}")
            except (OSError, ValueError, RuntimeError):
                errors.append(f"{mode} output unavailable or malformed")
    except ReviewError as exc:
        errors.append(f"Tests skipped — {exc}")
    except BranchError:
        errors.append("Tests skipped — invalid candidate or private Git history")
    if branch.tip() != commit:
        errors.append("Branch changed during review")
    request_id = branch.request_id or branch.gap.key
    report = Review(request_id, commit, digest, runner, observed, tuple(errors), tools)
    if test_runner is None and tools and not errors and observed == _expected(branch):
        _verified[report] = (branch, request_id, commit, digest, tools)
    record = {**asdict(report), "expected": _expected(branch), "passed": report.passed,
              "script": branch.script,
              "runtime_matches": report.runtime_matches,
              "limits": LIMITS if test_runner is None else None,
              "inspection": checked, "base": branch.gap.revision}
    if explicit_all is not None:
        record["explicit_all"] = {"observed": explicit_all, "expected": EXPECTED["all"],
                                  "invalid_settings_rejected": True}
    with tempfile.NamedTemporaryFile("w", dir=branch.git_dir.parent, prefix="review-",
                                     suffix=".json", delete=False, encoding="utf-8") as file:
        json.dump(record, file, indent=2, sort_keys=True)
    return report
