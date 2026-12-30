# Check a writer charge

Use the [dispatcher ledger](../ai_buddy/budget.py) on private, persistent
local storage. The [operator handoff](handoff.md#reserving-and-settling-a-call)
describes the full sequence. These checks use the original billing ID,
including after a rebase.

## What stays committed?

| Call state | Amount counted against both limits |
|---|---|
| Pending, timed out or missing trustworthy usage | Full reservation, including the safety margin |
| Valid usage returned, awaiting final billing | The larger of the reservation and the estimated cost |
| Final charge confirmed by the operator | The billed amount, including a confirmed zero or an overage |

With $96 already committed this month, a $4 reservation leaves $0 for
another request. A $3 usage estimate keeps the full $4 committed. If
the provider confirms a $3 bill, $1 becomes available. A $4 bill leaves
no spare funds.

For the same request, a $4 hold and a proposed $1.01 correction need
approval for $5.01. If the first bill settles at $3, that correction
would bring the total to $4.01. Always repeat the balance check before
dispatch. A new UTC month starts a new monthly balance and keeps the
request's cumulative cost intact. The limits remain $10 per request
and $100 for the whole lab per month.

## Investigate a hold or warning

In the private dispatcher, inspect `ledger.history(request_id)`.
Each call records its `cap`, `margin`, `estimated` and `billed` amounts in
USD. Its `committed` amount is the current contribution to the balances.
`overage` is the part of that contribution above the original reservation.
The ledger logs a local warning with the call number and excess if an
estimate or final bill exceeds the reservation. Check both the request's
authorization and the remaining monthly balance before further dispatch.

Zero input or output tokens on a nonempty generation require a billing
check. The ledger preserves returned counts and holds the reservation.
It blocks corrections until the operator reconciles the charge, including
for older ledgers that incorrectly estimated zero. Never retry automatically.

Use `ledger.reconcile(call_id, billed)` once per completed attempt with
the verified charge as a nonnegative `Decimal` in USD. An unconfirmed
charge stays outstanding. Never infer a zero charge from a rejected patch,
a timeout or missing usage. Keep provider records and call history private.
