"""Isolated local Llama. A session keeps one model loaded, each reply starts from an empty context."""

from contextlib import contextmanager, redirect_stderr
import json
import os
import re
import select
import shutil
import subprocess
import sys
import time
from pathlib import Path


class LlamaError(Exception):
    """Safe to display without leaking the model prompt, stderr or private paths."""


class QuestionError(LlamaError):
    """Rejected locally before writing to a worker. The session can continue."""


class ReplyError(LlamaError):
    """One unusable reply from a worker that is still running."""


# One agent of the new-script team can receive a whole script and return a corrected one.
_MAX_RECORD, _MAX_REPLY = 131072, 65536
_LONGEST = 1200  # Every reply may take this many seconds, or --timeout if that is longer.
CONTEXT, AGENT_CONTEXT = 8192, 32768
_INVALID = "Invalid local Llama reply. Expected a single structured answer."


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise LlamaError(_INVALID)
        result[key] = value
    return result


def _object(raw: bytes, limit: int) -> dict:
    def reject_constant(value):
        raise LlamaError(_INVALID)

    if len(raw) > limit:
        raise LlamaError(_INVALID)
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=reject_constant)
        if not isinstance(data, dict) or not data:
            raise LlamaError(_INVALID)
        # Reject escaped lone surrogates and numbers that overflowed to infinity.
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (ValueError, RecursionError):
        raise LlamaError(_INVALID) from None
    return data


_GPU_LIBRARY = re.compile(
    r"lib(?:cuda|nvidia-[\w-]+|cudart|cublas\w*|nvrtc[\w-]*|nvJitLink)\.so(?:\.\d+)*"
)


def _gpu_libraries():
    """Find individual driver libraries when Spider modules use non-system directories."""
    for entry in os.environ.get("LD_LIBRARY_PATH", "").split(os.pathsep):
        directory = Path(entry)
        if directory.is_absolute() and directory.is_dir():
            yield from directory.glob("lib*.so*")
    for path in ("/sbin/ldconfig", "/usr/sbin/ldconfig"):
        if Path(path).is_file():
            result = subprocess.run([path, "-p"], env={}, capture_output=True, timeout=10)
            for line in result.stdout.splitlines():
                if b" => /" in line:
                    yield Path(os.fsdecode(line.split(b" => ", 1)[1]))
            break


def _gpu_mounts(command: list[str], libs: list[str]):
    """Keep the caller's device selection and inherited compute-node permissions."""
    visible = os.environ.get("CUDA_VISIBLE_DEVICES")
    if visible is not None:
        device = r"(?:[0-9]+|(?:GPU-|MIG-(?:GPU-)?)[a-fA-F0-9-]+(?:/[0-9]+/[0-9]+)?)"
        if not re.fullmatch(rf"{device}(?:,{device})*", visible):
            raise LlamaError("No valid GPU selection. Check CUDA_VISIBLE_DEVICES in the GPU allocation.")
        command.extend(["--setenv", "CUDA_VISIBLE_DEVICES", visible])
    order = os.environ.get("CUDA_DEVICE_ORDER")
    if order in ("PCI_BUS_ID", "FASTEST_FIRST"):
        command.extend(["--setenv", "CUDA_DEVICE_ORDER", order])
    # CUDA ordinals can be relative to a job's cgroup, unlike /dev/nvidiaN.
    devices = [p for p in Path("/dev").glob("nvidia*")
               if re.fullmatch(r"nvidia(?:ctl|[0-9]+|-uvm(?:-tools)?|-modeset)", p.name)
               and p.is_char_device() and os.access(p, os.R_OK | os.W_OK)]
    if Path("/dev/nvidiactl") not in devices or not any(p.name[-1].isdigit() for p in devices):
        raise LlamaError("This machine has no GPU. Start a GPU session on Spider first, or use --llama cpu.")
    devices.extend(p for p in Path("/dev/nvidia-caps").glob("nvidia-cap[0-9]*")
                   if p.is_char_device() and os.access(p, os.R_OK))
    for path in sorted(devices):
        command.extend(["--dev-bind", str(path), str(path)])
    for directory in ("/sys/devices", "/sys/bus/pci", "/proc/driver/nvidia", "/etc/alternatives"):
        if Path(directory).exists():
            command.extend(["--ro-bind", directory, directory])
    mounted = set()
    for path in _gpu_libraries():
        if path.name in mounted or not _GPU_LIBRARY.fullmatch(path.name):
            continue
        source = path.resolve()
        if _GPU_LIBRARY.fullmatch(source.name) and source.is_file():
            command.extend(["--ro-bind", str(source), f"/gpu-libs/{path.name}"])
            mounted.add(path.name)
    if mounted:
        libs.append("/gpu-libs")
    command.extend(["--setenv", "CUDA_CACHE_PATH", "/tmp/cuda-cache"])


def _command(model: Path, runtime: Path, threads: int, gpu_layers: int,
             context: int) -> list[str]:
    # Adapted from ../llama/rd_inventory.py. Bind only the interpreter and its
    # libraries, never the project, working directory or a whole user prefix.
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise LlamaError("The local model cannot start safely on this machine, because bubblewrap (bwrap) does not work here. "
                         "Try a Spider compute node, or leave out --llama to use the built-in questions.")
    model = model.expanduser().resolve()
    runtime = runtime.expanduser().resolve()
    python = (runtime / "bin/python").resolve()
    lib = runtime / "lib"
    if model.suffix.lower() != ".gguf" or not model.is_file():
        raise LlamaError(f"{model} is not a GGUF model file. docs/setup.md says where to get one.")
    if (python.parent != runtime / "bin" or not python.is_file() or not os.access(python, os.X_OK)
            or not lib.is_dir() or lib.is_symlink()):
        raise LlamaError("Provide a dedicated conda prefix containing bin/python and lib.")

    command = [str(Path(bwrap).resolve()), "--die-with-parent", "--unshare-all", "--new-session",
               "--cap-drop", "ALL", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for path in ("/usr/lib", "/usr/lib64", "/lib", "/lib64", "/etc/ld.so.cache"):
        if Path(path).exists():
            command.extend(["--ro-bind", path, path])
    for source, target in ((python, "/runtime/bin/python"), (lib, "/runtime/lib"),
                           (model, "/model.gguf"), (Path(__file__).resolve(), "/worker.py")):
        command.extend(["--ro-bind", str(source), target])
    # CUDA wheels can ship their libraries outside the system linker cache.
    libs = ["/runtime/lib"]
    for directory in sorted(lib.glob("python*/site-packages/nvidia/*/lib*")):
        if directory.is_dir():
            libs.append(f"/runtime/{directory.relative_to(runtime)}")
    if gpu_layers:
        _gpu_mounts(command, libs)
    for key, value in {"HOME": "/tmp", "TMPDIR": "/tmp", "LD_LIBRARY_PATH": ":".join(libs),
                       "OMP_NUM_THREADS": str(threads), "MKL_NUM_THREADS": str(threads),
                       "OPENBLAS_NUM_THREADS": str(threads)}.items():
        command.extend(["--setenv", key, value])
    return command + ["--chdir", "/tmp", "/runtime/bin/python", "-I", "-B", "-X", "utf8",
                      "/worker.py", str(threads), str(gpu_layers), str(context)]


@contextmanager
def _worker(command):
    try:
        process = subprocess.Popen(command, env={}, cwd="/", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL)
    except (OSError, ValueError):
        raise LlamaError("Cannot start the isolated Llama worker. Check local settings.") from None
    with process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.kill()


def _transfer(process, payload: bytes, timeout: float) -> bytes:
    # A script can exceed a pipe buffer. Use one deadline for writing and reading.
    deadline = time.monotonic() + timeout
    reply = bytearray()
    try:
        offset = 0
        while offset < len(payload):
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [process.stdin], [], remaining)[1]:
                raise TimeoutError
            chunk = payload[offset:offset + select.PIPE_BUF]
            offset += os.write(process.stdin.fileno(), chunk)
        while len(reply) <= _MAX_REPLY:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
                raise TimeoutError
            chunk = os.read(process.stdout.fileno(), _MAX_REPLY + 1 - len(reply))
            if not chunk:
                status = process.wait(timeout=deadline - time.monotonic())
                if status == 78:
                    raise LlamaError("GPU offload could not be verified. Check the CUDA runtime and allocation.")
                raise LlamaError("Local Llama failed. Check bubblewrap, the runtime, GGUF and prompt length.")
            reply.extend(chunk)
            if b"\n" in chunk:
                break
    except (TimeoutError, subprocess.TimeoutExpired):
        raise LlamaError("Local Llama timed out. Increase --timeout or use a smaller model.") from None
    except OSError:
        raise LlamaError("Lost the isolated Llama worker. Check the runtime and allocation.") from None
    if len(reply) > _MAX_REPLY or reply.count(b"\n") != 1 or not reply.endswith(b"\n"):
        raise LlamaError(_INVALID)
    return bytes(reply)


def _settings(model, runtime, threads, timeout, gpu_layers, context):
    if type(threads) is not int or not 1 <= threads <= 128:
        raise LlamaError("Choose 1 to 128 CPU threads.")
    if type(timeout) not in (int, float) or not 0 < timeout <= 3600:
        raise LlamaError("Choose a positive timeout of at most 3600 seconds.")
    if type(gpu_layers) is not int or not -1 <= gpu_layers <= 1024:
        raise LlamaError("Choose -1 for full GPU offload, 0 for CPU or 1 to 1024 GPU layers.")
    try:
        return _command(model, runtime, threads, gpu_layers, context)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
        raise LlamaError("Cannot prepare the isolated Llama worker. Check local settings.") from None


def _payload(record):
    try:
        payload = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
    except UnicodeError:
        raise QuestionError("Supply valid UTF-8 text.") from None
    if len(payload) > _MAX_RECORD:
        raise QuestionError(f"Shorten the input to fit one {_MAX_RECORD}-byte JSON record.")
    return payload


def _confirmed(layers, requested):
    if not isinstance(layers, (tuple, list)) or len(layers) != 2:
        return False
    count, total = layers
    return (type(count) is int and type(total) is int and 0 < count <= total
            and count == (total if requested == -1 else min(requested, total)))


def _answer(raw, turn, gpu_layers) -> dict:
    data = _object(raw, _MAX_REPLY)
    if (set(data) != {"turn", "offloaded", "answer"} or type(data["turn"]) is not int
            or data["turn"] != turn or not isinstance(data["answer"], (dict, type(None)))):
        raise LlamaError(_INVALID)
    layers = data["offloaded"]
    if gpu_layers:
        if not _confirmed(layers, gpu_layers):
            raise LlamaError("GPU offload could not be verified. Check the CUDA runtime and allocation.")
        if turn == 1:
            print(f"GPU offload verified. {layers[0]}/{layers[1]} layers on GPU.", file=sys.stderr)
    elif layers is not None:
        raise LlamaError(_INVALID)
    if data["answer"] is None:
        raise ReplyError(_INVALID)
    return data["answer"]


class Session:
    """One loaded model. Every agent gets its own instructions and an empty context."""

    def __init__(self, process, timeout, gpu_layers):
        self._process, self._timeout, self._gpu_layers = process, timeout, gpu_layers
        self._turn = 0

    def agent(self, system: str, prompt: str, schema: dict, max_tokens: int) -> dict:
        """Callers must validate the fields of the reply. Writing a script can take many minutes."""
        payload = _payload({"system": system, "prompt": prompt, "schema": schema, "max_tokens": max_tokens})
        self._turn += 1
        raw = _transfer(self._process, payload, max(self._timeout, _LONGEST))
        return _answer(raw, self._turn, self._gpu_layers)


@contextmanager
def llama_session(*, model: Path, runtime: Path, threads: int = 4, timeout: float = 120,
                  gpu_layers: int = 0, context: int = CONTEXT):
    """Load the model once. Send only text over stdin and never run inference outside bubblewrap."""
    command = _settings(model, runtime, threads, timeout, gpu_layers, context)
    with _worker(command) as process:
        yield Session(process, timeout, gpu_layers)


def _complete(llm, record: dict, context: int) -> dict:
    system, prompt, max_tokens = record["system"], record["prompt"], record["max_tokens"]
    if len(llm.tokenize((system + prompt).encode("utf-8"))) + max_tokens + 512 >= context:
        raise LlamaError("Input exceeds model context.")
    result = llm.create_chat_completion(
        messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        temperature=0, max_tokens=max_tokens, response_format={"type": "json_object", "schema": record["schema"]})
    choice = result["choices"][0]
    if choice.get("finish_reason") != "stop":
        raise LlamaError(_INVALID)
    return _object(choice["message"]["content"].encode("utf-8"), _MAX_REPLY)


class _OffloadLog:
    """Keep only the layer counts from llama-cpp-python's loading messages."""

    def __init__(self):
        self.layers = None
        self.tail = ""

    def write(self, text):
        for part in text.splitlines(keepends=True):
            self.tail = (self.tail + part)[:256]
            if part.endswith("\n"):
                match = re.fullmatch(r"(?:llm_|llama_model_)?load_tensors: +offloaded "
                                     r"(\d{1,5})/(\d{1,5}) layers to GPU\r?\n", self.tail)
                if match and self.layers is None:
                    self.layers = tuple(map(int, match.groups()))
                self.tail = ""
        return len(text)

    def flush(self):
        pass


def _load_model(threads, gpu_layers, context):
    import llama_cpp

    if gpu_layers and not llama_cpp.llama_supports_gpu_offload():
        sys.exit(78)
    log = _OffloadLog()
    with redirect_stderr(log):
        llm = llama_cpp.Llama(model_path="/model.gguf", n_ctx=context,
                              n_threads=threads, n_threads_batch=threads, n_gpu_layers=gpu_layers,
                              seed=42, verbose=bool(gpu_layers))
    if gpu_layers and not _confirmed(log.layers, gpu_layers):
        sys.exit(78)
    return llm, log.layers if gpu_layers else None


_FIELDS = {"system", "prompt", "schema", "max_tokens"}


def _serve(threads, gpu_layers, context):
    llm, layers, turn = None, None, 0
    while line := sys.stdin.buffer.readline(_MAX_RECORD + 1):
        record = _object(line, _MAX_RECORD)
        if set(record) != _FIELDS:
            sys.exit("Unexpected request fields.")
        if llm is None:
            llm, layers = _load_model(threads, gpu_layers, context)
        turn += 1
        try:
            answer = _complete(llm, record, context)
        except LlamaError:
            answer = None
        print(json.dumps({"turn": turn, "offloaded": layers, "answer": answer}, ensure_ascii=False), flush=True)
        llm.reset()


if __name__ == "__main__":
    if __file__ != "/worker.py" or not all(os.statvfs(name).f_flag & os.ST_RDONLY
                                           for name in ("/worker.py", "/model.gguf", "/runtime/lib")):
        sys.exit("This worker needs the local Llama sandbox.")
    _serve(*map(int, sys.argv[1:4]))
