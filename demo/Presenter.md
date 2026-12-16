# Switchyard on stage

This 4 minute 40 second talk follows the [11 slides](Switchyard.pdf). The [PowerPoint](Switchyard.pptx) includes the same speaker notes. Leave the last 20 seconds for a question. Northline Rail, the people and the payments are fictional.

The slides work offline. For a live demonstration, run `python3 -m src serve` from the project root. Open [Review a refund](http://127.0.0.1:8091/#review) and [Compare policies](http://127.0.0.1:8091/#impact) in separate tabs. Use the [live script](Pitch-EN.md) if you want the panel to make the decisions. For a screening, the [English player](Present-EN.html) can pause the 4:26 film at four questions.

## 00:00–00:18 / 1. The morning shift

“Maya, both refunds came through. Thank you.” It’s 7:10 at Northline Rail. Two minutes later, Finance asks Maya, “Who approved the 101st dollar?” Noa got exactly what the railway owed her. What went wrong?

*Give the room a moment to guess. Maya supervises the morning shift.*

Source material comes from `SCENARIO.md`.

## 00:18–00:40 / 2. One booking

A storm cancelled both legs of Noa’s trip to a choir festival. Two AI agents worked the refunds. West checked $60. East checked $55. Each saw a routine payment and paid it. But Finance requires approval above $100 on the whole booking. Neither desk asked Maya.

*Point to the plus sign. Ask what the second agent would need to know.*

The booking appears in `SCENARIO.md` and the illustration comes from the English film.

## 00:40–01:07 / 3. From English to a payment check

Finance writes this rule in controlled English. Our compiler keeps the original sentence and rejects wording it can’t interpret. “Total refunds for an order” tells the gateway to add the new request to the ledger balance. Switchyard checks the result and writes any payment in one database transaction. The agent can’t supply its own balance.

*In Case files, open Noa’s refund and follow REVIEW on receipt 02 to line 2. Only a review failure on its own can go to Maya.*

See `policies/refunds.txt`, `experiments/data/controls.json` and `src/gateway.py`.

## 01:07–01:38 / 4. The five receipts

Let’s run that night again. West pays $60. Switchyard holds East’s $55. Maya checks the cancellation and approves the exact request. How much money did that click move? Zero. The agent retries and spends the approval once. Now Noa has $115. Suppose East loses the confirmation. The same request ID comes back. Nothing more goes out.

*In Review a refund, choose Approve receipt 02, Retry at 30s and Repeat request. The clicks simulate the supervisor. Before advancing, ask which phrase includes exactly $115, “exceed” or “be at least.”*

Reproduce the first five receipts with `python3 -m src demo --case storm`. The interactive rehearsal uses `src/rehearsal.py`.

## 01:38–02:02 / 5. The wording vote

Finance is considering a new threshold of $115. Which wording still sends Noa’s refund to Maya? “Exceed” lets exactly $115 through. With “at least,” the automatic limit drops by one cent. Look at the operator the compiler generated. Both rules read the same booking total.

*Read lte as “less than or equal to” and lt as “less than.” These operators specify what may pass without approval. Both use 11500 cents.*

Inspect the REVIEW predicates with `python3 -m src compare --json`.

## 02:02–02:30 / 6. The effect of a single cent

What else would change? We replayed 400 pairs of refunds. Every gold square adds up to exactly $115. That’s 18 more bookings waiting for review. Now change “at least $115” to “at least $115.01.” Because our amounts come in whole cents, that means exactly the same as “over $115.” All 400 pairs agree.

*In Compare policies, choose At the threshold. Point to Noa’s outlined square. Choose Same meaning, then restore At the threshold. Both drafts use the same card rule and cap.*

The map comes from the local workbench. Run `python3 -m src compare` for the first comparison. The presets live in `src/web/lab.js`.

## 02:30–02:59 / 7. A moving balance

You’re Maya. On another booking, you approve $480. Fifteen seconds later, East refunds $25 in seat fees. West retries at thirty seconds. The approval lasts five minutes and the cap is $500. Would you pay? The approval is fresh, but it reserved nothing. The new total would be $505. Only the $25 posts.

*Ask the question before showing slide 7. In Review a refund, use A moving balance, Approve receipt 01 and Post fee & retry at 30s.*

Run `python3 -m src demo --case cap` and inspect receipt 04. Maya’s illustration comes from the English film.

## 02:59–03:23 / 8. The original $100 policy

Back to the original $100 rule. Could we pass by holding everything? Checking each request alone missed all 210 reviews. Switchyard held all 210. On the other 190 bookings, Switchyard paid both refunds. We checked the actual payment rows against independent arithmetic.

*This is a separate comparison. It uses sequential synthetic pairs without a supervisor. It cannot predict real incident rates or staff workload.*

See `experiments/scenarios/run_bench.py` and `experiments/data/results.csv`.

## 03:23–03:49 / 9. Testing the compiler

How do we know the compiler read the rule correctly? We labeled 30 documents. It rejected ten policies with ambiguous, invalid or unsupported wording. For the other twenty, we checked the payments against a handwritten reference. Separately, we generated 3,240 ways to express one policy. Those checks cover our grammar. Unseen prose is still an open question.

*The 20 supported documents include 10 equivalent policies and 10 deliberate changes. The generated set uses a one-hour approval window and tests the interpreter directly.*

Run `python3 -m experiments.scenarios.language_eval`. See `docs/evaluation.md` and `experiments/data/language_results.json`.

## 03:49–04:18 / 10. The train that ran

An agent claims a cancellation on another booking. The train ran. Would our three finance rules stop a $40 refund to the original card? They let it through. Now we add a rule that checks how much the booking service authorized for that leg. Zero. Switchyard blocks the same claim. A stale record could still fool it.

*In Case files, compare The false claim with Check eligibility. Receipt 01 shows ENTITLEMENT. Under the same leg policy, Noa still gets her full $115 after review.*

Run `python3 -m src demo --case claim` and `python3 -m src entitlement`. The synthetic booking data is described in `docs/entitlement.md`. The card illustration comes from the English film.

## 04:18–04:40 / 11. Maya’s answer

Back to 7:12. The prototype doesn’t authenticate staff, so the reviewer’s identity is still an open question. But Maya can show Finance the order of events. “Here’s the hold. Here’s the approval. Here’s the payment that followed.” Noa sends exactly the same thank-you note.

*Finish on the train. If asked, explain how to export receipts and replay the ledger independently.*

See `TRACE.md`, `GUIDE.md` and `docs/security.md`. The closing train comes from the English film.
