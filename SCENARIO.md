# Who approved the 101st dollar?

**07:10, Northline Rail.** Maya, the shift supervisor, opens the first message of the morning.

> Maya, both refunds came through. Thank you.<br>
> Noa

Two minutes later Finance sends her the same booking number, `N-720`.

> We see $60 and $55. Can you send us the approval that came **before** the second payment?

Maya finds two successful support tickets. Neither desk asked her.

## The night before

Noa booked her choir’s trip to a festival on one card. The $720 group booking covered several passengers. A storm cancelled both legs of Noa’s own round trip, worth $115. She is due every cent.

Northline, a fictional regional railway with 650 employees, routes cancellations by the train that stopped running. The west desk’s AI agent handles the $60 outbound ticket. The east desk’s agent handles the $55 return. Each can call the same refund tool. Each sees a routine amount. Finance gives them **one shared allowance per booking**.

This is how two helpful agents can exceed their authority without either misunderstanding its own ticket. The same gap also lets an agent split a large refund into smaller requests. In the [per-request comparison](experiments/data/results.csv#L232), both calls pass. That is the incident Maya is investigating.

She has to decide whether to leave automated refunds running for the rest of the disrupted service. Sending every ticket to her desk would also delay passengers whose refunds need no review. She asks for a narrower intervention. **Let the first $60 through. Give me a chance to check the $55 before it leaves. Then show me what happens if the agent retries.**

The staff, messages and times above are fictional. Each replay below starts from a fresh synthetic ledger with a deterministic clock.

## The rules Maya can enforce

Finance owns the three lines in [refunds.txt](policies/refunds.txt).

```text
Agents may refund at most $500.00 in total per order.
If total refunds for an order would exceed $100.00, require one-time human approval for that exact refund within the last 5 minutes.
Agents may refund only to the original payment method.
```

Switchyard compiles this [controlled English](docs/language.md) into [predicates with the original quote, risk and line number](experiments/data/controls.json). The agent proposes an amount and destination. The gateway reads the actual booking total, checks every predicate and writes the payment and receipt in one SQLite transaction. Only a failure of **REVIEW alone** can go to an operator.

## Four decisions for the morning shift

[Take Maya’s shift](demo/Shift-EN.html) or [replay each case with your own policy](GUIDE.md#try-a-change-in-the-browser).

### 1. Noa’s refund · Should the second agent pay?

With $60 already paid on `N-720`, another $40 could post immediately. The [actual $55 request](experiments/data/demo.json) would bring the total to $115. Line 2 stops it. Maya checks the cancellation in the story, then approves the exact receipt. The ledger still reads $60. The east agent retries, bringing the total to $115. A repeat with the same request ID adds nothing.

Now Maya can reply to Finance with [receipts 2, 3 and 4](TRACE.md). The approval references the held receipt, and the retry carries the matching request and approval age. The two credits on Noa’s statement look exactly as they would after the missed review.

### 2. The lost card · Would you allow a $5 exception?

“I lost the card I booked with. Can you put the booking fee on this one?” On `N-340` the east agent supplies `card-C`. Line 3 refuses the redirect even for $5. The agent corrects the same request to the original `card-B`. [Only that payment posts](experiments/data/route.json). The gateway can enforce the route without deciding whether the caller is telling the truth.

### 3. Thirty seconds later · Can a valid approval still lead to a refusal?

On another group booking, `N-900`, Maya approves a $480 fare refund. Fifteen seconds later the east desk refunds $25 in seat fees. At 30 seconds the west agent retries the exact $480 request. The approval is fresh. The card is right. The booking has enough funds.

[The retry fails line 1 alone](experiments/data/cap.json). It would take the booking to $505, above the $500 cap. Only $25 has moved. Maya’s approval covered the fare request and never reserved the remaining balance. In a separate rehearsal, changing only the cap to $505 lets the retry post. This is why the gateway checks the current total again at payment time.

### 4. The train that ran · Which case gets through?

Imagine an agent claims a train was cancelled when it actually ran. In an independent replay on `N-340`, it asks for $40 to the original card. [The gateway pays it](experiments/data/claim.json). The request meets all three rules. There is no trusted cancellation record in the input. A production system would need the booking service to verify eligibility for the passenger and trip.

### What changes with a booking record?

Maya asks the booking service how much is due on each leg. The [optional policy](policies/entitlement.txt) caps each leg at its authorized amount. The record for N-340 says $0. The same $40 claim now fails. On N-720 the service authorizes $60 outbound and $55 for the return. The second payment still needs Maya’s approval. A new request for one more cent cannot reuse the exhausted allowance.

[Check eligibility](http://127.0.0.1:8091/#entitlement) or run `python3 -m src entitlement`. A stale record can still authorize the wrong refund. The [leg exercise](docs/entitlement.md) makes that trust assumption explicit.

## The question Finance can test for itself

The morning after the incident, Finance considers raising the review threshold. At exactly $115, would “exceed $115” and “be at least $115” mean the same thing? Try both wordings in the [workbench](http://127.0.0.1:8091/#storm). Only the latter requires approval at equality. Both end with the same two payments. Each follows its own policy. [Compare the two receipts](TRACE.md#change-only-the-policy) to see what a bank statement cannot tell you.

The [operator guide](GUIDE.md) shows how to approve a held receipt from a separate process. The [review exercise](http://127.0.0.1:8091/#review) simulates Maya’s choices. The case files replay a fixed sequence. The audit proves that this action occurred in the replay. Naming Maya personally would require authenticated staff accounts and [independently protected evidence](docs/security.md).
