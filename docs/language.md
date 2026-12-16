# Refund policy language

Switchyard accepts controlled English. A policy contains one clause for each of the three controls. Start with [the finance team's policy](../policies/refunds.txt) or this equivalent version.

```text
Total refunds per order must not exceed $500.
When total refunds for an order would be at least $100.01, require single-use human approval for that exact refund within the last 300 seconds.
All refunds must go to the original payment method.
```

Both versions allow exactly $100 without review. Change **at least $100.01** to **at least $100** here and the gateway requires approval one cent earlier.

## Accepted wording

In the grammar below, parentheses group alternatives, a vertical bar separates choices and square brackets mark optional words. Each clause must fit on one line.

```text
Agents (may refund at most | must not refund more than) MONEY in total per order
    or
Total refunds per order must not exceed MONEY

(If | When) total refunds for an order would (exceed | reach at least | be at least) MONEY, require (one-time | single-use) human approval for that exact refund within the last DURATION

Agents may refund only to the original payment method
    or
[All] refunds must go [only] to the original payment method
```

- **MONEY** uses a dollar sign and up to six whole digits, with an optional decimal point and one or two fractional digits. Use `$0.50` for fifty cents. All calculations use integer cents. Grouping marks, leading zeroes on multi-digit amounts, exponents and rounding are unsupported.
- **DURATION** uses a positive integer without leading zeroes and a unit in seconds, minutes or hours. Use singular for one. The maximum is 24 hours.
- Order, capitalization, blank lines, extra spaces or tabs and a single final period have no effect on evaluation. Input is limited to 8,192 printable ASCII characters including tabs and line breaks.
- An unknown phrase, extra exception, duplicate clause or missing clause rejects the entire document. At least one cent must be eligible without review and at least one amount under or at the cap must require review. This catches redundant review thresholds during compilation.

## Reading the compiled artifact

The [compiler](../src/policy.py) emits JSON with a source line, exact quotation, risk and executable predicate for each rule. All three predicates must pass. The gateway also enforces independent invariants, including the original amount paid.

| Rule | Meaning of the predicate |
| --- | --- |
| CAP | `lte` allows the projected order total up to and including the cap. |
| REVIEW | `or` takes either a total below the review trigger or a fresh approval. “Exceed” compiles to `lte` on the unreviewed branch. “At least” compiles to `lt`. |
| ROUTE | `eq` requires the destination to match the order’s original payment method. |

The gateway supplies the projected total across agents and checks the payment destination itself. The `fresh` predicate accepts ages from zero up to, but excluding, `ttl_seconds`. Only the gateway can supply the age of a matching, unspent human approval. The `bind` fields describe the exact request the operator reviewed. Consuming the approval is a transaction responsibility of the gateway.

The SHA-256 digest covers the entire artifact except the digest field, serialized as compact JSON with sorted object keys. Even a spelling change that preserves behavior changes the digest. Loading recompiles the embedded source and checks every field, including JSON types. This detects inconsistent artifacts. An operator must still trust the source and pin the approved version because anyone can compile a new policy and compute its digest.

## Where two rules disagree

If the cap is $500 and review starts above $500, the compiler reports the first impossible amount, $500.01, and points to both clauses. The author can choose whether to change the cap or the trigger. Run `python3 -m src compare` for an equality example and `python3 -m experiments.scenarios.language_eval` to [reproduce the language checks](evaluation.md).

## Optional leg policy

The [leg rule](../policies/entitlement.txt) has its own compiler and a trusted per-leg allowance register. It accepts a whole percentage from 1 to 100. Fractional cents round down. See the [worked example](entitlement.md#change-the-policy). The three finance clauses still apply.

## Optional ticket policy

The [ticket file](../policies/tickets.txt) has its own compiler, `compile_ticket_policy`, and schema, `northline.tickets/v1`. It uses the same quoting and normalization rules. The compiler accepts any nonempty subset of these clauses so the [scan experiment](../sim/scanlag.py) can compare them individually. Repeated or unknown clauses fail compilation.

| Rule | Supported wording | When it runs |
| --- | --- | --- |
| VOID | A pre-departure refund (invalidates &#124; voids) the ticket. | Any payment before departure, including a partial refund, voids the ticket. A pending review leaves it valid. |
| WAIT | Post-departure refunds are paid only after all scans for the (trip &#124; train) are final. | From departure up to, but excluding, the final scan time. A recorded boarding still blocks payment after that time. |
| CONSENT | A pre-departure refund requested by a service channel requires the passenger's confirmation. | A desk needs trusted passenger confirmation on the payment attempt. The passenger's own authenticated channel already supplies consent. |

Pass the compiled artifact to `Gateway` with a booking-to-train map and one pair of integer timestamps per train. The [gateway](../src/gateway.py) checks both registers and recompiles the policy before opening the ledger. The three finance controls still apply to every eligible payment.
