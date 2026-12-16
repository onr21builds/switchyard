import http.client
import json
import subprocess
import sys
from http.server import ThreadingHTTPServer
from threading import Thread

import pytest

from src.demo import CASES, SOURCE, audit, demo
from src.policy import compile_policy
from src.server import Workbench

TEXT = SOURCE.read_text(encoding="utf-8")
POLICY = compile_policy(TEXT)


def test_route_retries_the_same_fee_on_the_original_card():
    bundle = demo(POLICY, "route")
    wrong, right = bundle["events"]
    assert wrong["failed"] == ["ROUTE"] and wrong["after_cents"] == 0
    assert wrong["request_id"] == right["request_id"]
    assert wrong["destination"] == "card-C"
    assert right["destination"] == "card-B" and right["after_cents"] == 500
    assert [p["destination"] for p in bundle["payments"]] == ["card-B"]


def test_cap_is_rechecked_even_with_fresh_approval():
    bundle = demo(POLICY, "cap")
    held, approval, fee, retry = bundle["events"]
    assert held["failed"] == ["REVIEW"] and approval["ref"] == held["hash"]
    assert fee["agent"] != retry["agent"] and fee["order"] == retry["order"]
    assert approval["at"] < fee["at"] < retry["at"]
    assert retry["approval_age"] == 30 and retry["failed"] == ["CAP"]
    assert retry["amount_cents"] == 48000 and retry["after_cents"] == 2500
    assert [p["amount_cents"] for p in bundle["payments"]] == [2500]

    raised = demo(compile_policy(TEXT.replace("$500.00", "$505.00")), "cap")
    assert raised["baseline"] == ["deny", "approve", "allow", "deny"]
    assert raised["first_change"] == 4
    assert raised["events"][-1]["after_cents"] == 50500
    assert audit(raised) == raised["head"]


def test_first_change_includes_a_hold_becoming_a_hard_denial():
    bundle = demo(compile_policy(TEXT.replace("$500.00", "$110.00")))
    assert bundle["first_change"] == 2
    assert bundle["baseline"][1] == bundle["events"][1]["decision"] == "deny"
    assert bundle["events"][1]["failed"] == ["CAP", "REVIEW"]
    assert audit(bundle) == bundle["head"]


def test_unverified_claim_can_still_pass_the_rules():
    bundle = demo(POLICY, "claim")
    assert bundle["events"][0]["decision"] == "allow"
    assert [p["amount_cents"] for p in bundle["payments"]] == [4000]


@pytest.mark.parametrize("case", CASES)
def test_cli_roundtrip(case, tmp_path):
    command = [sys.executable, "-m", "src"]
    evidence = tmp_path / "case.json"
    evidence.write_bytes(subprocess.check_output([*command, "demo", "--case", case, "--json"]))
    bundle = json.loads(evidence.read_bytes())
    assert bundle == demo(POLICY, case)
    assert bundle["first_change"] is None
    if case == "storm":
        assert "case" not in bundle and bundle == demo(POLICY)
    else:
        assert bundle["case"] == case
    result = subprocess.check_output([*command, "audit", evidence, "--head", bundle["head"]])
    assert json.loads(result) == {"verified_head": bundle["head"]}


def test_audit_checks_the_case_and_its_own_baseline():
    bundle = demo(POLICY, "cap")
    for edit in ({"case": "route"}, {"case": []}, {"first_change": 2}, {"baseline": []}):
        with pytest.raises(ValueError):
            audit({**bundle, **edit})
    del bundle["case"]
    with pytest.raises(ValueError):
        audit(bundle)


def test_workbench_replays_only_named_cases():
    with ThreadingHTTPServer(("127.0.0.1", 0), Workbench) as server:
        worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()

        def replay(payload, status):
            client = http.client.HTTPConnection(*server.server_address, timeout=5)
            try:
                client.request(
                    "POST", "/api/replay", json.dumps(payload), {"Content-Type": "application/json"}
                )
                response = client.getresponse()
                assert response.status == status
                return json.loads(response.read())
            finally:
                client.close()

        try:
            for case in CASES:
                assert replay({"source": TEXT, "case": case}, 200) == demo(POLICY, case)
            for invalid in ["", "unknown", None, 1, False, [], {}]:
                assert replay({"source": TEXT, "case": invalid}, 400)["error"]
            assert replay({"source": TEXT, "case": "route", "db": "ledger"}, 400)["error"]
            assert replay({"case": "route"}, 400)["error"]
        finally:
            server.shutdown()
            worker.join()


def test_offline_audience_choices_match_replayed_receipts():
    from experiments.scenarios.record_shift import MARKER, PAGE, path_for, recordings

    runs = recordings()
    payload = PAGE.read_text(encoding="utf-8").split(MARKER)[1].split("</script>")[0]
    assert json.loads(payload) == runs
    for case in CASES:
        assert json.loads(path_for(case).read_bytes()) == runs[case]

    # The same two credits can conceal entirely different approval histories.
    assert runs["gt"]["payments"] == runs["ge"]["payments"] == runs["storm"]["payments"]
    assert runs["gt"]["events"][1]["decision"] == "allow"
    assert runs["ge"]["events"][1]["failed"] == ["REVIEW"]
    assert runs["cap505"]["events"][3]["after_cents"] == 50500
