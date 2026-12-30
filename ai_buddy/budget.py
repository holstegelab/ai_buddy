"""One local dispatcher database. No credentials, paths, prompts or raw logs."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import logging
from pathlib import Path
import re
import sqlite3

from .catalog import Catalog
from .carriers import CarrierRequest
from .pilot import DepthRequest


# Integer millionths keep SQLite sums exact. External money values are Decimal.
SCALE = 1_000_000
AUTO = 5 * SCALE
LIMIT = 10 * SCALE
LAB_LIMIT = 100 * SCALE


def _units(value: Decimal) -> int:
    if (not isinstance(value, Decimal) or not value.is_finite() or value < 0
            or value > Decimal("1000000000") or value.as_tuple().exponent < -6):
        raise ValueError("Use finite, non-negative Decimal USD with at most six fractional digits.")
    # Multiplication on Decimal can round under a caller's low-precision context.
    numerator, denominator = value.as_integer_ratio()
    return numerator * SCALE // denominator


def _usd(units: int) -> Decimal:
    return Decimal(f"{units // SCALE}.{units % SCALE:06d}")


@dataclass(frozen=True)
class Rates:
    """Operator-verified USD per million tokens for one exact model."""

    model: str
    input_usd: Decimal
    output_usd: Decimal

    def __post_init__(self):
        if not isinstance(self.model, str) or not re.fullmatch(r"claude-[a-z0-9.-]{1,80}", self.model):
            raise ValueError("Supply the approved model ID.")
        if not _units(self.input_usd) or not _units(self.output_usd):
            raise ValueError("Both model rates must be positive.")

    def price(self, inputs: int, outputs: int) -> Decimal:
        if any(type(n) is not int or not 0 <= n <= 1_000_000_000 for n in (inputs, outputs)):
            raise ValueError("Invalid token counts.")
        # Round the combined charge up once, even with a low Decimal precision.
        total = _units(self.input_usd) * inputs + _units(self.output_usd) * outputs
        return _usd((total + SCALE - 1) // SCALE)


@dataclass(frozen=True)
class Gap:
    revision: str
    request: DepthRequest | CarrierRequest
    empty: str | None

    @classmethod
    def confirm(cls, catalog: Catalog, request: DepthRequest | CarrierRequest, *, empty: str | None = None):
        """Called only after explicit scope confirmation and a successful lookup."""
        differences = (request.differences(catalog, empty=empty) if isinstance(request, DepthRequest)
                       else request.differences(catalog))
        if not differences:
            raise ValueError("Reuse the reviewed command. No coding request is needed.")
        return cls(catalog.revision, request, empty)

    def __post_init__(self):
        if not re.fullmatch("[0-9a-f]{40}", self.revision):
            raise ValueError("Require a reviewed base commit.")
        if type(self.request) is CarrierRequest:
            if self.empty is not None:
                raise ValueError("Carrier counts have no percentage denominator.")
            return
        if type(self.request) is not DepthRequest:
            raise ValueError("Unsupported request.")
        if self.request == DepthRequest(10, "ignore", "all"):
            raise ValueError("Reuse the reviewed workflow. No coding request is needed.")
        if self.request.denominator == "observed":
            if self.empty not in ("NA", "skip", "zero"):
                raise ValueError("Confirm the all-missing policy first (NA, skip or zero).")
        elif self.empty is not None:
            raise ValueError("The all-sample denominator does not need an empty-site policy.")

    def spec(self) -> dict:
        """A closed, path-free specification. Never include a user's question."""
        if isinstance(self.request, CarrierRequest):
            return {"base": self.revision, **self.request.spec()}
        return {"task": "low-depth", "base": self.revision, "input": "multi-sample VCF",
                "unit": "one row per record", "scope": "whole", "filters": "none",
                "field": "FORMAT/DP", "comparison": "<", "threshold": self.request.threshold,
                "missing": self.request.missing, "denominator": self.request.denominator,
                "empty": self.empty, "output": "CHROM POS count percentage (2 decimals)"}

    @property
    def biology(self) -> str:
        # The matching key changes on rebase, the billing record must not.
        data = self.spec()
        del data["base"]
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    @property
    def key(self) -> str:
        # Fixed scope is part of the key. Neither filenames nor the current
        # month, branch, correction number or costs identify a biological task.
        if isinstance(self.request, CarrierRequest):
            return hashlib.sha256(json.dumps(self.spec(), sort_keys=True).encode()).hexdigest()
        fields = ["VCF", "whole", "per-record", "FORMAT/DP", "<", self.request.threshold,
                  self.request.missing, self.request.denominator, self.empty,
                  "count+percentage-2dp-tsv", self.revision]
        return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


@dataclass(frozen=True)
class Decision:
    status: str
    request_id: str
    projected: Decimal | None = None
    call_id: int | None = None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS months (
    month TEXT PRIMARY KEY, allowance INTEGER NOT NULL, other INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
    request_id TEXT PRIMARY KEY, approved INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS bindings (
    match_key TEXT PRIMARY KEY, biology TEXT NOT NULL, request_id TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS by_biology ON bindings(biology);
CREATE TABLE IF NOT EXISTS approvals (
    request_id TEXT NOT NULL, recorded TEXT NOT NULL, amount INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY,
    request_id TEXT NOT NULL REFERENCES requests(request_id),
    created TEXT NOT NULL, month TEXT NOT NULL, model TEXT NOT NULL,
    cap INTEGER NOT NULL, margin INTEGER NOT NULL,
    outcome TEXT NOT NULL DEFAULT 'pending',
    estimated INTEGER, billed INTEGER, input_tokens INTEGER, output_tokens INTEGER
);
CREATE INDEX IF NOT EXISTS by_request ON calls(request_id);
CREATE INDEX IF NOT EXISTS by_month ON calls(month);
"""
# An estimate can increase a hold. Only a confirmed bill can release it.
# Use the same expression for the request, UTC month and operator history.
_COMMITTED = "COALESCE(billed, MAX(cap + margin, COALESCE(estimated, 0)))"


# Upgrade pilot ledgers without resetting outstanding reservations.
_EXTRA_COLUMNS = {"match_key": "TEXT", "input_rate": "INTEGER", "output_rate": "INTEGER",
                  "estimated_input": "INTEGER", "max_tokens": "INTEGER",
                  "correction_of": "INTEGER", "returned_model": "TEXT",
                  "cache_read": "INTEGER", "cache_created": "INTEGER"}


def _utcnow():
    return datetime.now(timezone.utc)


def _warn_overage(call_id: int, kind: str, amount: int, reserved: int):
    if amount > reserved:
        logging.getLogger(__name__).warning(
            "Call %d %s exceeds its reservation by $%s. Check both spending limits.",
            call_id, kind, _usd(amount - reserved))


class Ledger:
    """Use one database on the dispatcher's private local disk, never on a shared mount."""

    def __init__(self, path: Path, clock=_utcnow):
        self.path = path
        self.clock = clock
        if path.parent.stat().st_mode & 0o077 or path.is_symlink():
            raise ValueError("Use a private local ledger directory with permissions 0700.")
        with self._connect() as db:
            db.executescript(_SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            columns = {row["name"] for row in db.execute("PRAGMA table_info(calls)")}
            for name, kind in _EXTRA_COLUMNS.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE calls ADD COLUMN {name} {kind}")

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def set_month(self, month: str, *, allowance: Decimal, other: Decimal):
        """Trusted billing input. Other spend excludes every call tracked here."""
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month):
            raise ValueError("Use a UTC billing month YYYY-MM.")
        with self._connect() as db:
            db.execute("INSERT OR REPLACE INTO months VALUES (?,?,?)",
                       (month, min(_units(allowance), LAB_LIMIT), _units(other)))

    def record_approval(self, request_id: str, total: Decimal):
        """Trusted operator input from a bioinformatician. Zero revokes approval."""
        amount = _units(total)
        if amount > LIMIT:
            raise ValueError("Approval cannot exceed $10.")
        with self._connect() as db:
            if not db.execute("UPDATE requests SET approved=? WHERE request_id=?",
                              (amount, request_id)).rowcount:
                raise ValueError("Unknown request.")
            db.execute("INSERT INTO approvals VALUES (?,?,?)",
                       (request_id, self.clock().astimezone(timezone.utc).isoformat(), amount))

    @staticmethod
    def _bind(db, gap: Gap) -> str | None:
        # Only the canonical biological specification can link a new base to a
        # previous request. Neither applicants nor models supply a billing ID.
        row = db.execute("SELECT request_id FROM bindings WHERE biology=? LIMIT 1",
                         (gap.biology,)).fetchone()
        if row is None:
            # Pilot rows stored only a hash. Until their original specifications
            # are identified we cannot tell whether a new base is a paid rebase.
            unbound = db.execute(
                "SELECT DISTINCT c.request_id FROM calls c LEFT JOIN bindings b "
                "ON c.request_id=b.request_id WHERE b.request_id IS NULL"
            ).fetchall()
            if unbound and not any(item[0] == gap.key for item in unbound):
                return None
        key = row[0] if row else gap.key
        db.execute("INSERT OR IGNORE INTO requests(request_id) VALUES (?)", (key,))
        db.execute("INSERT OR IGNORE INTO bindings VALUES (?,?,?)", (gap.key, gap.biology, key))
        return key

    @staticmethod
    def _migration_pending(db):
        return db.execute(
            "SELECT 1 FROM calls c LEFT JOIN bindings b ON c.request_id=b.request_id "
            "WHERE b.request_id IS NULL LIMIT 1"
        ).fetchone() is not None

    def identify(self, gap: Gap) -> str:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            key = self._bind(db, gap)
            if key is None:
                raise ValueError("Identify the charged pre-upgrade requests using their original specifications.")
            return key

    def preflight(self, gap: Gap, correction_of: int | None = None) -> Decision:
        """Check reuse and unavailable funds before contacting the token counter."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            key = self._bind(db, gap)
            if key is None or self._migration_pending(db):
                return Decision("migration_required", gap.key)
            reason = self._prior(db, key, correction_of)
            if reason:
                return Decision(reason, key)
            month = self.clock().astimezone(timezone.utc).strftime("%Y-%m")
            left = self._remaining(db, month)
            if left is None:
                return Decision("balance_unknown", key)
            return Decision("monthly_limit" if left <= 0 else "estimate", key)

    @staticmethod
    def _prior(db, key, correction_of):
        # Older ledgers may have priced a nonempty generation at zero tokens.
        # Keep its evidence intact and require a final bill before correcting.
        if db.execute(
            "SELECT 1 FROM calls WHERE request_id=? AND billed IS NULL AND "
            "(estimated IS NULL OR (input_rate IS NOT NULL AND "
            "(COALESCE(input_tokens, 0) = 0 OR COALESCE(output_tokens, 0) = 0))) LIMIT 1",
            (key,)).fetchone():
            return "held"
        if correction_of is None:
            # Confirmed free failures produced nothing to correct, so the original can be sent
            # again. Any other earlier call needs an explicit correction.
            return "duplicate" if db.execute(
                "SELECT 1 FROM calls WHERE request_id=? AND NOT (billed IS 0 AND "
                "outcome IN ('failed', 'timeout', 'interrupted')) LIMIT 1", (key,)).fetchone() else None
        last = db.execute("SELECT id FROM calls WHERE request_id=? ORDER BY id DESC LIMIT 1", (key,)).fetchone()
        if type(correction_of) is not int or not last or correction_of != last["id"]:
            return "stale_correction"
        return None

    @staticmethod
    def _remaining(db, month):
        # Clamp on read too, including months created by older clients.
        funds = db.execute("SELECT MIN(allowance,?)-other FROM months WHERE month=?",
                           (LAB_LIMIT, month)).fetchone()
        if funds is None:
            return None
        used = db.execute(f"SELECT COALESCE(SUM({_COMMITTED}), 0) FROM calls WHERE month=?",
                          (month,)).fetchone()[0]
        return funds[0] - used

    def reserve(self, gap: Gap, *, cap: Decimal | None = None, margin: Decimal | None,
                correction_of: int | None = None, rates: Rates | None = None,
                estimated_input: int | None = None, max_tokens: int | None = None) -> Decision:
        """Generation uses rated tokens. A flat cap is for offline accounting tests."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now = self.clock().astimezone(timezone.utc)
            month = now.strftime("%Y-%m")
            key = self._bind(db, gap)
            if key is None or self._migration_pending(db):
                return Decision("migration_required", gap.key)
            reason = self._prior(db, key, correction_of)
            if reason:
                return Decision(reason, key)
            if rates is not None:
                if not estimated_input or not max_tokens:
                    return Decision("estimate_missing", key)
                cap = rates.price(estimated_input, max_tokens)
            elif estimated_input is not None or max_tokens is not None:
                return Decision("rates_missing", key)
            if cap is None or margin is None:
                return Decision("estimate_missing", key)
            maximum, extra = _units(cap), _units(margin)
            if maximum == 0 or extra == 0:
                return Decision("estimate_missing", key)
            spent = db.execute(f"SELECT COALESCE(SUM({_COMMITTED}), 0) FROM calls WHERE request_id=?",
                               (key,)).fetchone()[0]
            projected = spent + maximum + extra
            usd = _usd(projected)
            if projected > LIMIT:
                return Decision("request_limit", key, usd)
            approved = db.execute("SELECT approved FROM requests WHERE request_id=?", (key,)).fetchone()[0]
            if projected > AUTO and approved < projected:
                return Decision("approval_required", key, usd)
            left = self._remaining(db, month)
            if left is None:
                return Decision("balance_unknown", key, usd)
            if maximum + extra > left:
                return Decision("monthly_limit", key, usd)
            row = db.execute(
                "INSERT INTO calls(request_id,created,month,model,cap,margin,match_key,"
                "input_rate,output_rate,estimated_input,max_tokens,correction_of) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (key, now.isoformat(), month, rates.model if rates else "offline-estimate",
                 maximum, extra, gap.key, _units(rates.input_usd) if rates else None,
                 _units(rates.output_usd) if rates else None, estimated_input, max_tokens, correction_of))
            return Decision("reserved", key, usd, row.lastrowid)

    def finish(self, call_id: int, *, outcome: str, cost: Decimal | None = None,
               input_tokens: int | None = None, output_tokens: int | None = None,
               returned_model: str | None = None, cache_read: int | None = None,
               cache_created: int | None = None, usage_complete: bool = True):
        """Record evidence and estimates without releasing the original reservation."""
        if type(call_id) is not int or call_id < 1:
            raise ValueError("Invalid call ID.")
        if outcome not in ("received", "invalid", "failed", "timeout", "interrupted"):
            raise ValueError("Unknown call outcome.")
        if returned_model is not None and not re.fullmatch(r"claude-[a-z0-9.-]{1,80}", returned_model):
            raise ValueError("Unexpected returned model.")
        for count in (input_tokens, output_tokens, cache_read, cache_created):
            if count is not None and (type(count) is not int or not 0 <= count <= 1_000_000_000):
                raise ValueError("Token counts must be non-negative integers.")
        estimate = None if cost is None or outcome in ("timeout", "interrupted") else _units(cost)
        with self._connect() as db:
            reserved = db.execute("SELECT model,input_rate,output_rate,cap+margin AS total FROM calls WHERE id=?",
                                  (call_id,)).fetchone()
            if reserved and reserved["input_rate"] is not None:
                # A rated call is always settled from the locked rates, never a
                # caller-supplied cost. Unknown model or cache fees require billing.
                estimate = None
                if (usage_complete is True and returned_model == reserved["model"]
                        and not cache_read and not cache_created
                        and input_tokens and output_tokens
                        and outcome not in ("timeout", "interrupted")):
                    rates = Rates(returned_model, _usd(reserved["input_rate"]), _usd(reserved["output_rate"]))
                    estimate = _units(rates.price(input_tokens, output_tokens))
            result = db.execute(
                "UPDATE calls SET outcome=?, estimated=?, input_tokens=?, output_tokens=?, "
                "returned_model=?, cache_read=?, cache_created=? "
                "WHERE id=? AND outcome='pending' AND billed IS NULL",
                (outcome, estimate, input_tokens, output_tokens, returned_model,
                 cache_read, cache_created, call_id))
            if not result.rowcount:
                raise ValueError("Unknown or already settled call.")
        if estimate is not None:
            _warn_overage(call_id, "estimate", estimate, reserved["total"])

    def reconcile(self, call_id: int, billed: Decimal):
        """Operator confirms the final charge, including any overshoot or a zero charge."""
        if type(call_id) is not int or call_id < 1:
            raise ValueError("Invalid call ID.")
        amount = _units(billed)
        with self._connect() as db:
            if not db.execute("UPDATE calls SET billed=? WHERE id=? AND billed IS NULL AND outcome!='pending'",
                              (amount, call_id)).rowcount:
                raise ValueError("Unknown, still pending or already reconciled call.")
            reserved = db.execute("SELECT cap+margin FROM calls WHERE id=?", (call_id,)).fetchone()[0]
        _warn_overage(call_id, "final charge", amount, reserved)

    def history(self, request_id: str) -> list[dict]:
        with self._connect() as db:
            rows = db.execute(f"SELECT *, {_COMMITTED} AS committed FROM calls WHERE request_id=? ORDER BY id",
                              (request_id,))
            records = [dict(row) for row in rows]
        for record in records:
            record["overage"] = max(0, record["committed"] - record["cap"] - record["margin"])
            for field in ("cap", "margin", "estimated", "billed", "input_rate", "output_rate",
                          "committed", "overage"):
                if record[field] is not None:
                    record[field] = _usd(record[field])
        return records
