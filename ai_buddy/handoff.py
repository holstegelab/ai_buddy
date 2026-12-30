"""Single-attempt Anthropic Messages handoff. No external actions by default."""

from dataclasses import dataclass
from decimal import Decimal
import fcntl
import hashlib
from pathlib import Path
import re

from .base import OBSERVED, UnsupportedBase, check_base
from .branch import Branch, BranchError
from .budget import Decision, Gap, Ledger, Rates
from .catalog import CATALOG, CatalogError, PILOT, git_read, load_catalog
from .carriers import CarrierRequest, prompt as carrier_prompt
from .queue import enqueue, read_pending


PUBLIC_SOURCE = "044025725d88f8ea598a71798dd1a7c23ba2f83842195c839751e2dc5b7e6fc8"
# These are fixed instructions for an operator-confirmed finding. Never include a raw log.
_COMMON = {
    "patch_format": "Fix the malformed diff. Check the exact file header, hunk lengths and final newline.",
    "diagnostic": "Name the invalid option or field in the rejection and leave no partial output.",
}
_DEPTH = {**_COMMON, "depth_counts": "Count DP=0 as low. Use NA only when all depths are missing in observed mode."}
_CARRIERS = {
    **_COMMON,
    "carrier_counts": "Recheck distinct carriers per ALT, homozygotes and incomplete calls.",
    "overwrite": "Refuse existing output before writing. Leave its contents and metadata unchanged.",
}
# Review the complete messages before changing any excerpt or correction.
APPROVED_MESSAGES = {
    # Depth, followed by its three single-issue corrections.
    "838d4b4441b3cc795f3b2f33394423b86bbbe8ae72153b5e7401703673f4b7f3",
    "d85be3fd225a3b7ee9ee43a080073a3c6f0b09c4a4283c3996ff545557d551ce",
    "33bd70cd26d5b7d6fae33f29548a85e95530512b0111186476117377c5601fd0",
    "d2acb30da3e91f0f86ac6549562f7f85b4d91099b7953da6af4cca49ab03c6de",
    # Carrier counts, followed by its four single-issue corrections.
    "3dbd3e0bcf481b1b6caef2c674679bca20ca3338aa3718eb4ca7929a56a71b92",
    "e6c8d2d3bf35a1ae0ea8cb1f1dc5e1d2cf46ef29b2bae746cee076e17cf6c7d1",
    "02dbaf754cf88cdedaae6b0b021626c54e534ddf4491560c9c584e68ff9514d7",
    "ee1075ac32a7472ef18badd5a909ad722c7b458cd354842ef1bcbb7fa6a88dae",
    "e9b4f9e9b53ac839a4527d90f5d42879d25e9c19ef0f38fb4b665f271579444a",
}


@dataclass(frozen=True)
class Draft:
    decision: Decision
    status: str
    commit: str | None = None
    reason: str | None = None


def _retain(ledger: Ledger, gap: Gap):
    pending = ledger.path.parent / "pending"
    pending.mkdir(mode=0o700, exist_ok=True)
    enqueue(pending, gap)


def prepare(repo: Path, gap: Gap, *, correction: str | None = None, catalog_path: Path = CATALOG) -> str:
    catalog = load_catalog(repo, catalog_path)
    if catalog.revision != gap.revision:
        raise CatalogError("Recheck the reviewed base before preparing a request.")
    carrier = isinstance(gap.request, CarrierRequest)
    if not carrier and (gap.request != OBSERVED or gap.empty != "NA"
                        or not gap.request.differences(catalog, empty=gap.empty)):
        raise ValueError("Only the confirmed observed-DP pilot with NA for an empty denominator is supported.")
    check_base(gap, lambda *args: git_read(repo, *args))
    instructions = _CARRIERS if carrier else _DEPTH
    fix = ""
    if correction is not None:
        if type(correction) is not str or correction not in instructions:
            raise ValueError("Confirm a supported correction reason for this task.")
        fix = f"Correction requested. {instructions[correction]} Replace the patch against the original base.\n"
    if carrier:
        if not gap.request.differences(catalog):
            raise CatalogError("Existing carrier source or notes. Repeat local lookup.")
        return carrier_prompt() + fix
    source = git_read(repo, "cat-file", "blob", f"{gap.revision}:{PILOT}")
    if hashlib.sha256(source.encode()).hexdigest() != PUBLIC_SOURCE:
        raise CatalogError("The reviewed public excerpt changed.")
    lines = source.splitlines()
    prompt = (
        "Return only a minimal unified diff (--- a/low_dp_counts.smk, +++ b/low_dp_counts.smk). "
        "Add opt-in --config denominator=observed for whole VCF records. Keep default all. "
        "Reject unknown denominators and observed with region mode. Preserve all other behavior. "
        "Count nonmissing FORMAT/DP < 10, divide by the number of reported depths per record. "
        "Use NA for a zero denominator. No new files or dependencies. "
        "Synthetic input CHROM POS DPs and expected headerless TSV rows:\n"
        "chr1 101 8,10,. -> chr1\\t101\\t1\\t50.00%\n"
        "chr1 102 .,.,. -> chr1\\t102\\t0\\tNA\n"
        "Default all still yields 33.33% for the first row.\n"
    )
    prompt += fix
    prompt += "Original excerpts (lines 1-7 and 25-39)\n" + "\n".join(lines[:7] + lines[24:39])
    data = prompt.encode("ascii")
    if len(data) > 2048:
        raise ValueError("Prompt exceeds the local handoff limit.")
    return prompt


def _message(prompt: str) -> list[dict]:
    # Fresh list for each API operation. The original conversation, identifiers
    # and file paths are not parameters of this function or of prepare().
    if (type(prompt) is not str or not prompt.isascii() or not 1 <= len(prompt) <= 2048
            or hashlib.sha256(prompt.encode()).hexdigest() not in APPROVED_MESSAGES):
        raise ValueError("Invalid public request.")
    return [{"role": "user", "content": prompt}]


def _usage(reply) -> dict:
    """Keep valid evidence even when a different model or a bad field prevents pricing."""
    usage = getattr(reply, "usage", None)
    model = getattr(reply, "model", None)
    fields = {"input_tokens": "input_tokens", "output_tokens": "output_tokens",
              "cache_read": "cache_read_input_tokens", "cache_created": "cache_creation_input_tokens"}
    data = {"usage_complete": True}
    if type(model) is str and re.fullmatch(r"claude-[a-z0-9.-]{1,80}", model):
        data["returned_model"] = model
    for key, name in fields.items():
        value = getattr(usage, name, None)
        if value is None and key in ("cache_read", "cache_created"):
            continue
        if type(value) is int and 0 <= value <= 1_000_000_000:
            data[key] = value
        else:
            data["usage_complete"] = False
    if not data.get("input_tokens") or not data.get("output_tokens"):
        data["usage_complete"] = False
    return data


def _text(reply, rates: Rates) -> str:
    # Current models think by default and put those blocks before the text.
    blocks = getattr(reply, "content", None)
    if isinstance(blocks, list):
        blocks = [block for block in blocks
                  if getattr(block, "type", None) not in ("thinking", "redacted_thinking")]
    if (getattr(reply, "type", None) != "message" or getattr(reply, "role", None) != "assistant"
            or getattr(reply, "stop_reason", None) != "end_turn"
            or getattr(reply, "model", None) != rates.model
            or not isinstance(blocks, list) or len(blocks) != 1
            or getattr(blocks[0], "type", None) != "text"):
        raise ValueError("Incomplete or unexpected Messages response.")
    text = getattr(blocks[0], "text", None)
    if not isinstance(text, str) or not text.strip() or len(text) > 8192:
        raise ValueError("Empty or oversized patch.")
    return text


def dispatch(repo: Path, branch: Branch, ledger: Ledger, *, client=None,
             rates: Rates | None = None, max_tokens: int | None = None,
             margin: Decimal | None = None, correction_of: int | None = None,
             correction_reason: str | None = None,
             catalog_path: Path = CATALOG) -> Draft:
    """Only a successful reservation can generate. Never retry a failed call."""
    gap = branch.gap
    reasons = _CARRIERS if isinstance(gap.request, CarrierRequest) else _DEPTH
    valid_reason = ((correction_of is None and correction_reason is None)
                    or (correction_of is not None and type(correction_reason) is str
                        and correction_reason in reasons))

    def checked_payload():
        return prepare(repo, gap, correction=correction_reason if valid_reason else None, catalog_path=catalog_path)

    try:
        payload = checked_payload()
    except UnsupportedBase as exc:
        _retain(ledger, gap)
        return Draft(Decision("unsupported_base", ledger.identify(gap)), "unsupported_base", reason=str(exc))
    _retain(ledger, gap)
    check = ledger.preflight(gap, correction_of)

    def stop(status: str):
        return Draft(Decision(status, check.request_id), status)

    if client is None:
        return stop("local_only")
    if check.status != "estimate":
        return Draft(check, check.status)
    if not valid_reason:
        return stop("correction_reason_required")
    if (branch.request_id or gap.key) != check.request_id:
        return stop("stale")
    if type(rates) is not Rates:
        return stop("rates_missing")
    if (type(max_tokens) is not int or not 0 < max_tokens <= 8192
            or not isinstance(margin, Decimal) or not margin.is_finite() or not 0 < margin <= 10
            or margin.as_tuple().exponent < -6):
        return stop("estimate_missing")
    parent = branch.tip()
    try:
        count = client.messages.count_tokens(model=rates.model, messages=_message(payload))
        inputs = count.input_tokens
    except Exception:
        return stop("count_unavailable")
    if type(inputs) is not int or not 0 < inputs <= 100_000:
        return stop("estimate_missing")
    # Repeat the trusted lookup after token counting. A changed base or stale
    # parent invalidates the request before there can be a generation charge.
    try:
        if branch.tip() != parent or checked_payload() != payload:
            return stop("stale")
    except UnsupportedBase as exc:
        return Draft(Decision("unsupported_base", check.request_id), "unsupported_base", reason=str(exc))
    except (BranchError, CatalogError, ValueError):
        return stop("stale")
    decision = ledger.reserve(gap, rates=rates, estimated_input=inputs, max_tokens=max_tokens,
                              margin=margin, correction_of=correction_of)
    if decision.call_id is None:
        return Draft(decision, decision.status)
    outcome, commit, usage = "failed", None, {}
    try:
        try:
            reply = client.messages.create(model=rates.model, max_tokens=max_tokens,
                                           messages=_message(payload))
        except Exception as exc:
            if isinstance(exc, TimeoutError) or type(exc).__name__ == "APITimeoutError":
                outcome = "timeout"
        else:
            outcome = "invalid"
            usage = _usage(reply)
            if not usage["usage_complete"]:
                raise ValueError("Incomplete token usage.")
            patch = _text(reply, rates)
            commit = branch.apply(patch, parent)
            outcome = "received"
    except (BranchError, ValueError, TypeError, OSError):
        # Even rejected responses may have incurred a charge.
        pass
    finally:
        ledger.finish(decision.call_id, outcome=outcome, **usage)
    return Draft(decision, outcome, commit)


def pending_branch(repo: Path, ledger: Ledger, key: str, *, directory: Path | None = None,
                   catalog_path: Path = CATALOG) -> Branch:
    """Open the same private branch on restart, including after documentation."""
    catalog = load_catalog(repo, catalog_path)
    home = ledger.path.parent
    gap = read_pending(directory or home / "pending", key, catalog)
    if directory is not None:
        _retain(ledger, gap)
    request_id = ledger.identify(gap)
    root = home / ("request-" + gap.key)
    root.mkdir(exist_ok=True, mode=0o700)
    if root.is_symlink() or root.stat().st_mode & 0o077:
        raise BranchError("Use a private request directory.")
    with (root / "open.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        name = root / "branch"
        if name.is_symlink():
            raise BranchError("Invalid local branch record.")
        if not name.exists():
            branch = Branch.create(root, catalog, gap, request_id=request_id)
            name.write_text(branch.git_dir.parent.name, encoding="ascii")
            return branch
        entry = name.read_text(encoding="ascii")
        if not re.fullmatch(r"review-[a-z0-9_]+", entry):
            raise BranchError("Invalid local branch record.")
        path = root / entry / "request.git"
        if path.is_symlink() or path.parent.is_symlink() or not path.is_dir():
            raise BranchError("Missing or invalid private repository.")
        branch = Branch(path.resolve(), gap, request_id)
        tip = branch.tip()
        if tip != gap.revision:
            branch.verify_history(tip)
        return branch
