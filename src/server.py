"""Loopback workbench. Every POST gets its own disposable ledger."""

import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore, BrokenBarrierError

from .demo import SOURCE, demo
from .entitlement import entitlement_demo
from .impact import compare, pair_evidence
from .io_utils import canonical, decode
from .policy import compile_policy
from .rehearsal import rehearse

WEB = Path(__file__).with_name("web")
FILES = {
    "/": ("index.html", "text/html"),
    "/stage": ("stage.html", "text/html"),
    "/stage.css": ("stage.css", "text/css"),
    "/stage.js": ("stage.js", "text/javascript"),
    "/northline.jpg": ("northline.jpg", "image/jpeg"),
    "/maya.jpg": ("maya.jpg", "image/jpeg"),
    "/card-b.jpg": ("card-b.jpg", "image/jpeg"),
    "/app.js": ("app.js", "text/javascript"),
    "/lab.js": ("lab.js", "text/javascript"),
    "/lab.css": ("lab.css", "text/css"),
    "/style.css": ("style.css", "text/css"),
}


# Bounded, read-only exercises. Keep the persistent operator commands off HTTP.
ROUTES = {
    "/api/replay": ({"source"}, {"source", "case"}),
    "/api/entitlement": ({"source"},),
    "/api/compare": ({"before", "after"},),
    "/api/pair": ({"before", "after", "first", "second"},),
    "/api/rehearse": ({"case", "step", "age", "receipt"},),
}
SLOTS = BoundedSemaphore(2)


def exercise(path, data):
    if type(data) is not dict or set(data) not in ROUTES[path]:
        raise ValueError("Unexpected exercise fields.")
    if path == "/api/compare":
        return compare(**data)
    if path == "/api/pair":
        return pair_evidence(**data)
    if path == "/api/rehearse":
        return rehearse(**data)
    artifact = compile_policy(data["source"])
    if path == "/api/entitlement":
        return entitlement_demo(artifact)
    return demo(artifact, data.get("case", "storm"))


class Workbench(BaseHTTPRequestHandler):
    def send(self, code: int, data: dict | list | bytes, mime: str = "application/json") -> None:
        body = data if isinstance(data, bytes) else canonical(data).encode()
        self.send_response(code)
        self.send_header(
            "Content-Type", mime if mime.startswith("image/") else mime + "; charset=utf-8"
        )
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path in FILES:
            name, mime = FILES[self.path]
            self.send(200, (WEB / name).read_bytes(), mime)
        elif self.path == "/api/source":
            self.send(200, {"source": SOURCE.read_text(encoding="utf-8")})
        elif self.path == "/healthz":
            self.send(200, {"ok": True})
        else:
            self.send(404, {"error": "Unknown resource"})

    def do_POST(self) -> None:
        if self.path not in ROUTES:
            self.send(404, {"error": "Unknown resource"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536 or self.headers.get_content_type() != "application/json":
                raise ValueError("Expected a JSON request of at most 64 KiB")
            obj = decode(self.rfile.read(length))
            if not SLOTS.acquire(blocking=False):
                self.send(503, {"error": "The lab is busy. Please retry."})
                return
            try:
                result = exercise(self.path, obj)
            finally:
                SLOTS.release()
            self.send(200, result)
        except (sqlite3.Error, BrokenBarrierError, OSError):
            self.send(503, {"error": "Could not open or complete the temporary exercise."})
        except ValueError as error:
            self.send(400, {"error": str(error)})

    def log_message(self, *args) -> None:
        pass  # Don't retain browser paths or headers.


def serve(host: str = "127.0.0.1", port: int = 8091) -> None:
    with ThreadingHTTPServer((host, port), Workbench) as server:
        print(f"Switchyard lab on http://127.0.0.1:{port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
