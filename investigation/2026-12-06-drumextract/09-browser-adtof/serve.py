"""Static server for the 09 browser tests. Root = data/09-browser-adtof/www (symlinks, see run_browser.py).
    python serve.py PORT [--coi]      # --coi adds COOP/COEP so WASM threads (SharedArrayBuffer) work
"""
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path.home() / "work/drumextract/data/09-browser-adtof/www"
COI = "--coi" in sys.argv


class H(SimpleHTTPRequestHandler):
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".mjs": "text/javascript", ".js": "text/javascript",
                      ".wasm": "application/wasm", ".onnx": "application/octet-stream"}

    def end_headers(self):
        if COI:
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), partial(H, directory=str(ROOT))).serve_forever()
