"""Private request history and a shared monthly balance with anonymous reservations."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import logging
from pathlib import Path
import re
import sqlite3
from uuid import uuid4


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
CREATE TABLE IF NOT EXISTS approvals (
    request_id TEXT NOT NULL, recorded TEXT NOT NULL, amount INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY,
    request_id TEXT NOT NULL REFERENCES requests(request_id),
    created TEXT NOT NULL, month TEXT NOT NULL, model TEXT NOT NULL,
    cap INTEGER NOT NULL, margin INTEGER NOT NULL,
    outcome TEXT NOT NULL DEFAULT 'pending',
    estimated INTEGER, billed INTEGER, input_tokens INTEGER, output_tokens INTEGER,
    input_rate INTEGER, output_rate INTEGER, estimated_input INTEGER,
    max_tokens INTEGER, correction_of INTEGER, returned_model TEXT,
    cache_read INTEGER, cache_created INTEGER
);
CREATE INDEX IF NOT EXISTS by_request ON calls(request_id);
CREATE INDEX IF NOT EXISTS by_month ON calls(month);
CREATE TABLE IF NOT EXISTS lab_links (
    call_id INTEGER PRIMARY KEY REFERENCES calls(id), token TEXT UNIQUE NOT NULL
);
"""
# An estimate can increase a hold. Only a confirmed bill can release it.
# Use the same expression for the request, UTC month and operator history.
_COMMITTED = "COALESCE(billed, MAX(cap + margin, COALESCE(estimated, 0)))"


def _utcnow():
    return datetime.now(timezone.utc)


def open_lab_month(path: Path, month: str, *, available: Decimal):
    """Operator setup only. Record the verified budget left after outside charges and holds, once per UTC month."""
    if not path.is_absolute():
        raise ValueError("Give the absolute path of the shared lab ledger.")
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month) or _units(available) > LAB_LIMIT:
        raise ValueError("Give a UTC month YYYY-MM and a verified balance of at most $100.")
    db = sqlite3.connect(path)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS balances (month TEXT PRIMARY KEY, available INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS holds (token TEXT PRIMARY KEY, month TEXT NOT NULL, "
                       "amount INTEGER NOT NULL CHECK(amount >= 0))")
            db.execute("INSERT INTO balances VALUES (?, ?)", (month, _units(available)))
    finally:
        db.close()


def _warn_overage(call_id: int, kind: str, amount: int, reserved: int):
    if amount > reserved:
        logging.getLogger(__name__).warning(
            "Call %d %s exceeds its reservation by $%s. Check both spending limits.",
            call_id, kind, _usd(amount - reserved))


class Ledger:
    """Every call for one request ID adds to the same total. Keep the database in a private folder."""

    def __init__(self, path: Path, clock=_utcnow, *, shared: Path | None = None):
        self.path = path
        self.shared = shared
        self.clock = clock
        if path.parent.stat().st_mode & 0o077 or path.is_symlink():
            raise ValueError("Use a private local ledger directory with permissions 0700.")
        with self._connect() as db:
            db.executescript(_SCHEMA)

    @contextmanager
    def _connect(self, *, balances=False):
        db = sqlite3.connect(self.path.absolute().as_uri(), uri=True, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            if balances and self.shared is not None:
                # Never create a missing lab ledger. Both files need rollback journals for atomic commit.
                db.execute("ATTACH DATABASE ? AS lab", (self.shared.as_uri() + "?mode=rw",))
                for schema in ("main", "lab"):
                    if db.execute(f"PRAGMA {schema}.journal_mode").fetchone()[0] not in ("delete", "truncate", "persist"):
                        raise ValueError("The spending ledgers require SQLite rollback journals.")
            with db:
                yield db
        finally:
            db.close()

    def set_month(self, month: str, *, allowance: Decimal, other: Decimal | None = None):
        """Trusted billing input. Other spend excludes every call tracked here. None keeps the recorded value."""
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", month):
            raise ValueError("Use a UTC billing month YYYY-MM.")
        with self._connect() as db:
            db.execute("INSERT INTO months VALUES (:month, :allowance, COALESCE(:other, 0)) "
                       "ON CONFLICT(month) DO UPDATE SET allowance=:allowance, other=COALESCE(:other, other)",
                       {"month": month, "allowance": min(_units(allowance), LAB_LIMIT),
                        "other": None if other is None else _units(other)})

    def record_approval(self, request_id: str, total: Decimal):
        """After a bioinformatician agreed. The start of a request ID is enough. Zero revokes approval."""
        amount = _units(total)
        if amount > LIMIT:
            raise ValueError("Approval cannot exceed $10.")
        with self._connect() as db:
            found = db.execute("SELECT request_id FROM requests WHERE request_id=?1 OR length(?1) >= 8 AND "
                               "substr(request_id, 1, length(?1))=?1 ORDER BY request_id!=?1", (request_id,)).fetchall()
            if not found or len(found) > 1 and found[0][0] != request_id:
                raise ValueError("Unknown request. Give the 8 characters that ai_buddy costs shows.")
            request_id = found[0][0]
            db.execute("UPDATE requests SET approved=? WHERE request_id=?", (amount, request_id))
            db.execute("INSERT INTO approvals VALUES (?,?,?)",
                       (request_id, self.clock().astimezone(timezone.utc).isoformat(), amount))

    def preflight(self, key: str, correction_of: int | None = None) -> Decision:
        """Check reuse and unavailable funds before contacting the token counter."""
        with self._connect(balances=True) as db:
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
        # A nonempty generation reported at zero tokens needs a final bill first.
        if db.execute(
            "SELECT 1 FROM calls WHERE request_id=? AND billed IS NULL AND "
            "(estimated IS NULL OR COALESCE(input_tokens, 0) = 0 OR COALESCE(output_tokens, 0) = 0) LIMIT 1",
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

    def _remaining(self, db, month):
        # Clamp on read too, in case a stored allowance is higher.
        funds = db.execute("SELECT MIN(allowance,?)-other FROM months WHERE month=?",
                           (LAB_LIMIT, month)).fetchone()
        if funds is None:
            return None
        used = db.execute(f"SELECT COALESCE(SUM({_COMMITTED}), 0) FROM calls WHERE month=?",
                          (month,)).fetchone()[0]
        left = funds[0] - used
        if self.shared is None:
            return left
        lab = db.execute("SELECT available FROM lab.balances WHERE month=?", (month,)).fetchone()
        if not lab or type(lab[0]) is not int or not 0 <= lab[0] <= LAB_LIMIT:
            return None
        held = db.execute("SELECT COALESCE(SUM(amount),0) FROM lab.holds WHERE month=?", (month,)).fetchone()[0]
        return min(left, lab[0] - held)

    def reserve(self, key: str, *, rates: Rates, estimated_input: int, max_tokens: int,
                margin: Decimal, correction_of: int | None = None) -> Decision:
        """Hold the highest possible price of one call before it is sent."""
        with self._connect(balances=True) as db:
            db.execute("BEGIN IMMEDIATE")
            now = self.clock().astimezone(timezone.utc)
            month = now.strftime("%Y-%m")
            db.execute("INSERT OR IGNORE INTO requests(request_id) VALUES (?)", (key,))
            reason = self._prior(db, key, correction_of)
            if reason:
                return Decision(reason, key)
            maximum, extra = _units(rates.price(estimated_input, max_tokens)), _units(margin)
            if not (estimated_input and max_tokens and extra):
                raise ValueError("Estimate the input, output and margin of a call first.")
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
                "INSERT INTO calls(request_id,created,month,model,cap,margin,"
                "input_rate,output_rate,estimated_input,max_tokens,correction_of) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (key, now.isoformat(), month, rates.model, maximum, extra, _units(rates.input_usd),
                 _units(rates.output_usd), estimated_input, max_tokens, correction_of))
            if self.shared is not None:
                token = uuid4().hex
                db.execute("INSERT INTO lab.holds VALUES (?,?,?)", (token, month, maximum + extra))
                db.execute("INSERT INTO lab_links VALUES (?,?)", (row.lastrowid, token))
            return Decision("reserved", key, usd, row.lastrowid)

    def _sync_hold(self, db, call_id):
        link = db.execute("SELECT token FROM lab_links WHERE call_id=?", (call_id,)).fetchone()
        if link is None:  # Older calls have only a private entry.
            return
        amount = db.execute(f"SELECT {_COMMITTED} FROM calls WHERE id=?", (call_id,)).fetchone()[0]
        if self.shared is None or not db.execute("UPDATE lab.holds SET amount=? WHERE token=?",
                                                 (amount, link[0])).rowcount:
            raise ValueError("Cannot update the shared reservation. Check AI_BUDDY_LAB_LEDGER.")

    def finish(self, call_id: int, *, outcome: str, input_tokens: int | None = None,
               output_tokens: int | None = None, returned_model: str | None = None,
               cache_read: int | None = None, cache_created: int | None = None, usage_complete: bool = True):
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
        estimate = None
        with self._connect(balances=True) as db:
            reserved = db.execute("SELECT model,input_rate,output_rate,cap+margin AS total FROM calls WHERE id=?",
                                  (call_id,)).fetchone()
            # Settle from the locked rates. An unknown model or cache fees need the final bill.
            if (reserved and usage_complete is True and returned_model == reserved["model"]
                    and not cache_read and not cache_created and input_tokens and output_tokens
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
            self._sync_hold(db, call_id)
        if estimate is not None:
            _warn_overage(call_id, "estimate", estimate, reserved["total"])

    def reconcile(self, call_id: int, billed: Decimal):
        """Operator confirms the final charge, including any overshoot or a zero charge."""
        if type(call_id) is not int or call_id < 1:
            raise ValueError("Invalid call ID.")
        amount = _units(billed)
        with self._connect(balances=True) as db:
            if not db.execute("UPDATE calls SET billed=? WHERE id=? AND billed IS NULL AND outcome!='pending'",
                              (amount, call_id)).rowcount:
                raise ValueError("Unknown, still pending or already reconciled call.")
            reserved = db.execute("SELECT cap+margin FROM calls WHERE id=?", (call_id,)).fetchone()[0]
            self._sync_hold(db, call_id)
        _warn_overage(call_id, "final charge", amount, reserved)

    def overview(self) -> str:
        """What every request cost, and what the user has to do about a call or a limit."""
        with self._connect() as db:
            months = db.execute(f"SELECT c.month, SUM({_COMMITTED}) AS used, MAX(m.allowance) AS allowance FROM calls c "
                                "LEFT JOIN months m USING (month) GROUP BY c.month ORDER BY c.month").fetchall()
            requests = db.execute(
                f"SELECT c.request_id, MIN(c.created) AS first, COUNT(*) AS calls, SUM({_COMMITTED}) AS used, r.approved, "
                "GROUP_CONCAT(CASE WHEN c.billed IS NULL AND c.outcome != 'pending' THEN c.id END) AS open "
                "FROM calls c JOIN requests r USING (request_id) GROUP BY c.request_id ORDER BY first").fetchall()
        lines = [f"{row['month']}  ${_usd(row['used']):.2f}" + (f" of ${_usd(row['allowance']):.2f} for the month"
                                                               if row["allowance"] is not None else "") for row in months]
        for row in requests:
            lines.append(f"Request {row['request_id'][:8]}, {row['first'][:10]}, {row['calls']} calls, ${_usd(row['used']):.2f}"
                         + (f", allowed up to ${_usd(row['approved']):.2f}" if row["approved"] else ""))
            for call in (row["open"] or "").split(","):
                if call:
                    lines.append(f"  Call {call} has no confirmed cost, so the highest possible price is counted. Look up the "
                                 f"real amount in the Claude Console and run: ai_buddy costs --charged {call} AMOUNT")
            if row["used"] > AUTO - SCALE and row["approved"] < LIMIT:
                lines.append("  This request is close to its limit. If a bioinformatician agrees to more, run: "
                             f"ai_buddy costs --approve {row['request_id'][:8]} 10")
        return "\n".join(lines) or "No request was sent to Claude from this account, so nothing was charged."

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
