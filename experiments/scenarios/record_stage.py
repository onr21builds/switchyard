"""Build the offline judge presentation from the live UI and verified synthetic ledgers."""

import base64
import json

from src.demo import SOURCE, audit, demo
from src.entitlement import entitlement_demo
from src.impact import compare
from src.policy import compile_policy
from src.rehearsal import rehearse
from src.server import WEB

PAGE = SOURCE.parents[1] / "demo" / "stage" / "Play-Offline.html"


def recordings() -> dict:
    source = SOURCE.read_text(encoding="utf-8")
    policy = compile_policy(source)
    first = rehearse("storm", 0, 30, "")
    runs = {"4": first}
    for i in range(1, 4):
        runs[str(4 + i)] = rehearse("storm", i, 30, first["head"])
    runs["9"] = compare(
        source.replace("exceed $100.00", "exceed $115.00"),
        source.replace("exceed $100.00", "be at least $115.00"),
    )
    runs["10"] = compare(source, source.replace("5 minutes", "299 seconds"))
    runs["11"] = demo(policy, "claim")
    runs["12"] = entitlement_demo(policy)
    for evidence in runs.values():
        audit(evidence)
    return runs


def build() -> str:
    html = (WEB / "stage.html").read_text(encoding="utf-8")
    style = (WEB / "stage.css").read_text(encoding="utf-8")
    script = (WEB / "stage.js").read_text(encoding="utf-8")
    for image in ("card-b.jpg", "maya.jpg", "northline.jpg"):
        encoded = base64.b64encode((WEB / image).read_bytes()).decode("ascii")
        script = script.replace(f'"/{image}"', f'"data:image/jpeg;base64,{encoded}"')
    saved = json.dumps(recordings(), sort_keys=True, separators=(",", ":")).replace("<", r"\u003c")
    html = html.replace('<link rel="stylesheet" href="/stage.css">', f"<style>{style}</style>")
    html = html.replace(
        "<!--captured-->", f'<script type="application/json" id="captured">{saved}</script>'
    )
    html = html.replace("Switchyard live", "Switchyard offline replay")
    return html.replace('<script src="/stage.js"></script>', f"<script>{script}</script>")


if __name__ == "__main__":
    PAGE.write_text(build(), encoding="utf-8")
