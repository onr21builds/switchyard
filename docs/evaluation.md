# Does the compiled rule match the intended decision?

Two correct cumulative checks should agree. To test that, we wrote down the intended limits in
[a CSV](../experiments/data/language_cases.csv) separately from the English clauses and compared
a short [handwritten rule](../experiments/scenarios/language_eval.py) with the gateway. The rule
reads the labels and keeps its own list of expected payments. It never calls the compiler to
discover the threshold, cap or approval window.

From the repository root, run the following with Python 3.11 or newer. Only the standard library
is needed.

```sh
python3 -m experiments.scenarios.language_eval
```

The command checks the measurements against the [published results](../experiments/data/language_results.json).
It stops at the first discrepancy. After deliberately revising the fixtures, inspect the changes
and run the command with `--write` to refresh the measurements and the SHA-256 of the CSV.

## Check a conflict in the editor

With the shipped $500 cap, change line 2 from `would exceed $100.00` to
`would exceed $500.00`. The first total requiring approval would be $500.01.
The cap blocks that total even with approval. Compilation stops and the message identifies
both lines. If Finance wants a review exactly at the cap, use `would be at least $500.00`.
The compiler leaves that choice to the author. The CSV includes this distinction at $100
in `cap-equality` and at $500 in `redundant-review`.

## Give the gateway a policy and a booking

Each row has three lines of input, in the stated order. The labels for a supported document are
the maximum total in cents, the largest total allowed without approval in cents and the first
expired second. For example, `strict-115` labels $115 as automatic. The next row,
`inclusive-115`, labels $114.99 as the last automatic total.

| Kind of document | Accepted | Rejected |
| --- | ---: | ---: |
| Same meaning as the shipped policy | 10 | 0 |
| Different limit, equality condition or duration | 10 | 0 |
| Ambiguous wording | 0 | 3 |
| Clear intent outside the supported language | 0 | 3 |
| Invalid or incomplete | 0 | 4 |

The 20 supported documents each ran against three fresh SQLite ledgers for N-720.

1. One desk pays exactly the automatic limit. Another asks for one more cent. The gateway
   holds the cent, then pays it on an approved retry one second before expiry.
2. A penny sent to another card fails. A request at the cap needs approval. Its retry exactly
   at expiry fails. Approving the new hold lets the exact request through.
3. After approval for the cap, another desk pays a penny. The retry with a fresh grant would
   exceed the cap by one cent and fails.

The run checked 200 refund decisions and 80 approvals. After each action the harness read the
actual payment rows, including request ID, agent, booking, amount and destination. The 80 payments
matched the reference, and all 60 histories replayed. The [sensitivity tests](../tests/test_language_eval.py)
also check that moving a reference boundary by one cent or one second or dropping a payment
causes a discrepancy.

## Change the words, keep the meaning

A separate generated set uses a $500 cap, review above $100 and **one hour** for approval.
Three cap wordings, 36 review wordings, five route wordings and six clause orders produce
3,240 distinct documents. The harness checks the quotation and line number of every control.

For each document, six totals in cents (1, 10000, 10001, 49999, 50000, 50001), two destination
conditions and five approval ages (absent, −1, 0, 3599, 3600 seconds) yield 60 comparisons.
All 194,400 lists of failed controls matched the handwritten rule. This part exercises the
interpreter directly. The SQLite runs are counted separately above.

## What the evidence supports

The [original grid](../experiments/scenarios/run_bench.py) measures the effect of accumulating
refunds. The new comparison asks whether compiling controlled English preserves the decisions
of a correct cumulative check. Matching that check lets Finance revise the text and trace each
decision back to the relevant clause.

The labeled set is a curated regression suite built with knowledge of the [grammar](language.md).
It includes a clear paraphrase in words that the compiler rejects. It cannot estimate accuracy
on unseen prose, measure general fraud prevention or determine eligibility for a particular trip.
The generated set explores a finite subset of the language. The optional Z3 check has a separate
scope and checks the predicates against the normalized values in the compiled artifact.

For an additional blind trial, have someone outside the implementation team label fresh policies
before running them. Keep recognizable but unsupported wording separate from unsafe acceptance.
