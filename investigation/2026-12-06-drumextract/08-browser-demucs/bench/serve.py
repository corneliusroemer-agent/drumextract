"""Static server for the bench page. Optional COOP/COEP (cross-origin isolation -> WASM threads).
POST /save/<name> writes the body to <root>/results/<name>.

Usage: python serve.py ROOT PORT [--coi]
"""
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT, PORT, COI = Path(sys.argv[1]).resolve(), int(sys.argv[2]), "--coi" in sys.argv


class H(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".mjs": "text/javascript",
                      ".js": "text/javascript", ".wasm": "application/wasm"}

    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(ROOT), **k)

    def end_headers(self):
        if COI:
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_POST(self):
        if not self.path.startswith("/save/"):
            return self.send_error(404)
        name = Path(self.path[len("/save/"):]).name
        n = int(self.headers["Content-Length"])
        out = ROOT / "results"
        out.mkdir(exist_ok=True)
        (out / name).write_bytes(self.rfile.read(n))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
