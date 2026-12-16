import http.client
import json
import subprocess
import sys
from http.server import ThreadingHTTPServer
from threading import Thread

from src.demo import SOURCE, audit, demo
from src.policy import compile_policy
from src.server import Workbench


def cli(*args, data="", code=0):
    process = subprocess.run(
        [sys.executable, "-m", "src", *args],
        text=True,
        input=data,
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert process.returncode == code, process.stderr
    return json.loads(process.stdout)


def test_agent_stdin_and_operator_are_separate_across_processes(tmp_path):
    db = tmp_path / "refunds.db"
    body = '{"tool":"refund","order":"N-720","request_id":"r","amount_cents":12500,"destination":"card-A"}'
    for invalid in ("{", body.replace("12500", '100,"amount_cents":1'), "NaN", " " * 8193 + body):
        assert cli("call", "--db", db, data=invalid, code=3)["failed"] == ["INPUT"]
    held = cli("call", "--db", db, data=body, code=3)
    assert held["failed"] == ["REVIEW"]
    assert cli("approve", "--db", db, "--receipt", held["hash"])["decision"] == "approve"
    assert cli("call", "--db", db, data=body)["decision"] == "allow"
    assert cli("call", "--db", db, data=body, code=3)["failed"] == ["DUPLICATE"]
    export = cli("export", "--db", db)
    assert audit(export) == export["head"]
    assert len(export["payments"]) == 1


def test_cli_roundtrip_and_sensitive_edit(tmp_path):
    source = tmp_path / "rules.txt"
    source.write_text(SOURCE.read_text().replace("$100.00", "$125"))
    artifact = tmp_path / "controls.json"
    artifact.write_text(json.dumps(cli("compile", source)))
    bundle = cli("demo", artifact, "--json")
    assert bundle["first_change"] == 2
    assert bundle["events"][1]["after_cents"] == 11500
    assert bundle["events"][2]["failed"] == ["PENDING"]
    assert audit(bundle) == bundle["head"]


def test_workbench_isolated_replay_and_no_operator_route():
    with ThreadingHTTPServer(("127.0.0.1", 0), Workbench) as server:
        worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()

        def fetch(path, body=None, status=200):
            client = http.client.HTTPConnection(*server.server_address, timeout=5)
            try:
                client.request(
                    "GET" if body is None else "POST",
                    path,
                    body,
                    {"Content-Type": "application/json"},
                )
                response = client.getresponse()
                assert response.status == status
                return response.read()
            finally:
                client.close()

        try:
            for path in ("/", "/app.js", "/style.css", "/healthz"):
                assert fetch(path)
            text = json.loads(fetch("/api/source"))["source"]
            baseline = demo(compile_policy(text))
            assert [e["decision"] for e in baseline["events"]] == [
                "allow",
                "deny",
                "approve",
                "allow",
                "deny",
                "deny",
                "deny",
                "deny",
                "approve",
                "deny",
            ]
            for source in [text, text.replace("5 minutes", "6 minutes"), text]:
                bundle = json.loads(fetch("/api/replay", json.dumps({"source": source})))
                assert audit(bundle) == bundle["head"]
                if source == text:
                    assert bundle == baseline
                else:
                    assert bundle["first_change"] == 10
            for bad in ["{}", '{"source":""}', '{"source":"x","source":"y"}', "[" * 2000]:
                assert json.loads(fetch("/api/replay", bad, 400))["error"]
            fetch("/api/approve", "{}", 404)
            fetch("/../policies/refunds.txt", None, 404)
        finally:
            server.shutdown()
            worker.join()


def test_published_trace_and_tests_match_current_policy():
    from src.verify import verify

    folder = SOURCE.parents[1] / "experiments" / "data"
    artifact = compile_policy(SOURCE.read_text())
    assert json.loads((folder / "controls.json").read_bytes()) == artifact
    assert json.loads((folder / "checks.json").read_bytes()) == verify(artifact)
    bundle = json.loads((folder / "demo.json").read_bytes())
    assert bundle == demo(artifact)
    assert audit(bundle) == bundle["head"]


def test_cli_railway_registers_persist_across_review_and_audit(tmp_path):
    db = tmp_path / "railway.db"
    flags = ("--railway", "--db", db)
    raw = json.dumps(
        {
            "tool": "refund",
            "order": "N-720",
            "request_id": "r1",
            "amount_cents": 12_500,
            "destination": "card-A",
        }
    )
    assert cli("call", *flags, "--desk", "desk-b", data=raw, code=3)["failed"] == ["OWNER"]
    held = cli("call", *flags, "--desk", "desk-a", data=raw, code=3)
    assert held["failed"] == ["REVIEW"]
    assert cli("approve", *flags, "--receipt", held["hash"])["decision"] == "approve"
    assert cli("call", *flags, "--desk", "desk-a", data=raw)["decision"] == "allow"
    boarded = raw.replace("N-720", "N-900").replace("card-A", "card-C")
    assert cli("call", *flags, "--desk", "desk-c", data=boarded, code=3)["failed"] == ["ELIGIBLE"]
    bundle = cli("export", *flags)
    assert len(bundle["payments"]) == 1
    evidence = tmp_path / "railway.json"
    evidence.write_text(json.dumps(bundle))
    assert cli("audit", evidence, "--head", bundle["head"]) == {"verified_head": bundle["head"]}
