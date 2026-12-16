"""Open the local stage on a loopback address. Press Ctrl+C in this terminal to stop."""

import sys
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path


def main():
    folder = Path(__file__).resolve().parent
    root = folder if (folder / "src" / "server.py").is_file() else folder.parents[1]
    if sys.version_info < (3, 11) or not (root / "src" / "server.py").is_file():
        print("Live mode needs Python 3.11+ and the project files. Opening recorded replay.")
        webbrowser.open((folder / "Play-Offline.html").as_uri())
        return
    sys.path.insert(0, str(root))
    from src.server import Workbench

    try:
        server = ThreadingHTTPServer(("127.0.0.1", 8091), Workbench)
    except OSError:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Workbench)
    with server:
        url = f"http://127.0.0.1:{server.server_port}/stage"
        print(f"{url}\nLeave this window open. Stop with Ctrl+C.", flush=True)
        if "--no-open" not in sys.argv:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
