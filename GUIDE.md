# Switchyard operator guide

Run these commands from the project root with Python 3.11 or newer. The core uses only the standard library. [Northline’s scenario](SCENARIO.md) explains the refund rules. The [language reference](docs/language.md) lists supported wording and units.

## Check the full path

Run `python3 -m experiments.scenarios.judge` for a self-check. To keep the evidence, give the command a new directory. Existing directories are protected.

```sh
work=$(mktemp -d)
python3 -m experiments.scenarios.judge --out "$work/proof"
for file in "$work"/proof/*.json; do
  python3 -m src audit "$file"
done
```

The six files cover the operator sequence, two concurrent desks, two different review thresholds at equality, the false claim and the optional leg allowance. The script inspects the SQLite rows and edits one cent in a temporary copy. Only the intact evidence is saved. The operator clock and the winning desk in the race can change between runs.

## Compile and replay

Use the same shell for all examples. Files stay in a private temporary directory.

```sh
work=$(mktemp -d)
policy="$work/controls.json"
python3 -m src compile policies/refunds.txt > "$policy"
python3 -m src demo "$policy"
python3 -m src verify "$policy"
python3 -m src demo "$policy" --json > "$work/demo.json"
python3 -m src audit "$work/demo.json"
```

Passing the JSON file loads the compiled controls and checks every field against a fresh compilation of the embedded English. Omitting it uses the default policy. In the default demo, event 2 leaves the ledger at $60. Event 4 posts the approved $55. The `verify` report lists boundary tests and replayed payment counts. Check `unreachable_in_ledger` when custom limits exceed the synthetic bookings.

With the optional Z3 dependency already installed, `python3 -m src witnesses "$policy"` finds pairs of inputs that isolate one rule at a time. The solver checks the compiled predicates against their numeric limits. Its scope excludes the English parser and SQLite transactions.

## Compare drafts without deploying them

```sh
python3 -m src compare
python3 -m src compare --json > "$work/report.json"
python3 -m src audit "$work/report.json"
sed 's/5 minutes/299 seconds/' policies/refunds.txt > "$work/shorter.txt"
python3 -m src compare policies/refunds.txt "$work/shorter.txt"
```

Omit both filenames for the $115 wording experiment. To compare your own drafts, supply two complete [controlled English](docs/language.md) files. The second example changes the lifetime of an approval. None of the 400 pairs has an approval, so the grid stays unchanged. A separate retry at 299 seconds pays under the original rule and fails under the shorter one. See [how the report is audited](TRACE.md#compare-the-two-115-rules).

## Try a change in the browser

Start `python3 -m src serve`. In [Compare policies](http://127.0.0.1:8091/#impact), try **Next change** or use the arrow keys on a cell. **Edit policies** accepts both complete texts. **Compile & compare** refreshes the map. Open a predicate to see the quote and line number. **Save comparison JSON** exports the grid and probes. **Save** on a policy card exports just that pair’s ledger.

In [Review a refund](http://127.0.0.1:8091/#review), inspect the hold, select **Approve receipt 02**, try **At 299s** and repeat the request. **Start over** and retry at 300 seconds. The approval has expired. **A moving balance** adds $25 after the approval. **Simultaneous desks** races two SQLite connections against one disposable file. Either desk can post first. The second must wait for review. Use `python3 -m src race --json` for an independent run.

The browser simulates the operator. Each step rebuilds a bounded exercise. For a persistent database and separate operator invocation, use [the shell procedure below](#review-a-persistent-request).

### Inspect a case file

Open [Noa’s refund](http://127.0.0.1:8091/#storm). Expand event 2 and follow **REVIEW · line 2** to its source and predicate. Choose **Exceed $115** and **At least $115** in turn. Only the latter needs approval at exactly $115. In the former, event 3 fails with `PENDING` because the scripted supervisor has nothing left to approve.

Select **Reset**, then [30 seconds later](http://127.0.0.1:8091/#cap). Event 4 shows a 30-second-old approval and only $25 paid. **Raise the cap to $505** and replay. The same request now posts. Inspect both the receipt and the payment rows with **Export evidence**.

Compare [The false claim](http://127.0.0.1:8091/#claim) and [Check eligibility](http://127.0.0.1:8091/#entitlement) with the original rules. Run `python3 -m src entitlement` to see the same $0 allowance and both eligible payments. The [leg policy guide](docs/entitlement.md) shows how to change the authorized percentage.

Switching between case files carries the English text to the next case. Each preset starts from the shipped policy and each replay gets a new database. Use **Reset** to restore the original rules in the current case. Stop the server with Ctrl+C.

## Reproduce the audience exercise

The [offline voting exercise](demo/Shift-EN.html) stores four default runs and three policy variations. A vote reveals the saved decision. The exercise uses recorded operator actions. To rerun the default cases from the same shell as above, use

```sh
for scenario in storm route cap claim; do
  python3 -m src demo "$policy" --case "$scenario" --json > "$work/$scenario.json"
  python3 -m src audit "$work/$scenario.json"
done
```

Audit also accepts JSON downloaded from the exercise or the live workbench. Use `--head` with a value retained independently if you want to verify a specific history. See the [case traces](TRACE.md#three-more-decisions) for the expected amounts and failed controls.

## Review a persistent request

The operator owns the shell, policy path, clock and database. Give the agent access only to the JSON input of a fixed `call` invocation. The CLI assigns the agent identity `desk`. Anyone with this shell can act as the supervisor. All payments are synthetic SQLite rows.

```sh
db="$work/refunds.sqlite"
request='{"tool":"refund","order":"N-720","request_id":"desk-1","amount_cents":11500,"destination":"card-A"}'
printf '%s\n' "$request" | python3 -m src call "$policy" --db "$db" > "$work/held.json" || test "$?" -eq 3
cat "$work/held.json"
```

Pause here. Check the order, destination, amount and identity against the requested refund. Continue only if `failed` contains just `REVIEW` and you intend to authorize this exact call. The operator uses the latest held receipt’s full hash. Approval permits one payment and expires after 300 seconds. The gateway rechecks every rule on the retry.

```sh
receipt=$(python3 -c 'import json, sys; print(json.load(sys.stdin)["hash"])' < "$work/held.json")
python3 -m src approve "$policy" --db "$db" --receipt "$receipt"
printf '%s\n' "$request" | python3 -m src call "$policy" --db "$db" > "$work/paid.json"
cat "$work/paid.json"
trusted_head=$(python3 -c 'import json, sys; print(json.load(sys.stdin)["hash"])' < "$work/paid.json")
python3 -m src export "$policy" --db "$db" > "$work/ledger.json"
python3 -m src audit "$work/ledger.json" --head "$trusted_head"
```

Expect `approve`, then `allow` with `after_cents` equal to 11500. Retain the final receipt hash separately from the export. Audit replays decisions and payments. A trusted `--head` also detects replacement with a valid shorter history. A changed policy needs a new database.

## Check desk assignments and trip status

Use a fresh ledger for the optional railway fixtures. The trusted launcher chooses the desk and passes only the JSON request from the agent. The shell itself has operator privileges. The CLI does no authentication.

```sh
work=$(mktemp -d)
db="$work/railway.sqlite"
request='{"tool":"refund","order":"N-900","request_id":"fare","amount_cents":4000,"destination":"card-C"}'
for desk in desk-a desk-c; do
  printf '%s\n' "$request" | python3 -m src call --railway --desk "$desk" --db "$db" || test "$?" -eq 3
done
python3 -m src export --railway --db "$db" > "$work/railway.json"
python3 -m src audit "$work/railway.json"
```

Expect two denials and no payments. The first desk gets `OWNER`. The assigned desk gets `ELIGIBLE` because the passenger boarded. In the [fixtures](src/registers.py), desk-a owns N-720 (cancelled), desk-b owns N-340 (delayed) and desk-c owns N-900 (boarded). The original `claim` case deliberately runs without these registers.

For a registered ledger, include `--railway` on every `call`, `approve` and `export`. Only `call` takes `--desk`. Changing or dropping the registers prevents reopening the ledger. Audit gets them from the export. See the [simulation guide](sim/README.md) for the ticket and scoring experiments.

## Exit status

| Exit status | Meaning |
| --- | --- |
| 0 | Command succeeded. A completed demo can include denials. |
| 3 | Individual call or approval denied. Inspect the receipt on stdout. |
| 2 | Invalid invocation, compilation, storage or verification error. Read stderr. |
