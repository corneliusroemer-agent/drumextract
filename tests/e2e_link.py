"""The "paste a link" loader: one specific message per failure, progress while it downloads.
Runs the site behind a local HTTPS proxy (mixed content only exists on an https page) with the isolation service
worker active (COEP credentialless), and serves test links from a second origin over http and https:
  /cors.ogg      audio with CORS (no CORP)          -> loads, progress shown
  /nocors.ogg    audio without CORS                 -> "doesn't allow other pages"
  /redirect      https 302 -> http://audio.test/... -> "redirects ... usually insecure http://" (audio.test maps to
                 127.0.0.1 but, unlike 127.0.0.1 itself, is not a trustworthy origin, so it is mixed content)
  http://...     an http link on the https page     -> "insecure http://"
  /stream        audio/mpeg, chunked, never ends    -> "live stream" (after the 60 MB cap)
  /icy           audio/mpeg with icy-* headers      -> "live stream" at once
  /page          an HTML page with CORS             -> "a web page"
  /missing       404 with CORS                      -> "The server answered 404"
Usage: .venv/bin/python tests/e2e_link.py [base_url]   (default http://127.0.0.1:8796/)"""
import http.server, ssl, subprocess, sys, tempfile, threading, time, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8796/"
fails = 0
def check(name, ok, info=""):
    global fails
    print(("PASS " if ok else "FAIL ") + name + (f" {info}" if info else ""), flush=True)
    if not ok: fails += 1

tmp = Path(tempfile.mkdtemp(prefix="e2e_link_"))
subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1",
                "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", tmp / "k.pem", "-out", tmp / "c.pem"], check=True, capture_output=True)
sslctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); sslctx.load_cert_chain(tmp / "c.pem", tmp / "k.pem")

class Proxy(http.server.BaseHTTPRequestHandler):
    """the site, over https"""
    def log_message(self, *a): pass
    def do_GET(self):
        try:
            with urllib.request.urlopen(BASE.rstrip("/") + self.path) as r:
                body = r.read(); self.send_response(r.status)
                for k, v in r.getheaders():
                    if k.lower() not in ("transfer-encoding", "connection", "content-length"): self.send_header(k, v)
        except urllib.error.HTTPError as e:
            body = b""; self.send_response(e.code)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

PORTS, SENT = {}, {}
class Links(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def send(self, code, body, ctype, cors=True, extra=()):
        self.send_response(code)
        self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))
        if cors: self.send_header("Access-Control-Allow-Origin", "*")
        for k, v in extra: self.send_header(k, v)
        self.end_headers(); self.wfile.write(body)
    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/cors.ogg": return self.send(200, AUDIO, "audio/ogg")
        if p == "/nocors.ogg": return self.send(200, AUDIO, "audio/ogg", cors=False)
        if p == "/page": return self.send(200, b"<!doctype html><title>x</title><p>hello", "text/html; charset=utf-8")
        if p == "/missing": return self.send(404, b"not found", "text/plain")
        if p == "/redirect":
            return self.send(302, b"", "text/plain", extra=[("Location", f"http://audio.test:{PORTS['http']}/cors.ogg")])
        if p in ("/stream", "/icy"):
            self.send_response(200); self.send_header("Content-Type", "audio/mpeg"); self.send_header("Access-Control-Allow-Origin", "*")
            if p == "/icy": self.send_header("icy-name", "Test Radio"); self.send_header("Access-Control-Expose-Headers", "icy-name")
            self.send_header("Transfer-Encoding", "chunked"); self.end_headers()
            chunk = b"\xff\xfb\x90\x00" * 16384   # 64 KB of MPEG frame headers, forever
            try:
                for _ in range(4000):
                    self.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n"); SENT[p] = SENT.get(p, 0) + len(chunk)
            except (BrokenPipeError, ConnectionResetError, ssl.SSLError): pass
            self.close_connection = True; return
        self.send(404, b"", "text/plain")

def serve(handler, tls):
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    if tls: s.socket = sslctx.wrap_socket(s.socket, server_side=True)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s.server_address[1]

import json
demos = json.loads(urllib.request.urlopen(BASE + "demos/index.json").read())

AUDIO = urllib.request.urlopen(BASE + f"demos/{demos[0]['slug']}/preview-drums.ogg").read()
site = f"https://127.0.0.1:{serve(Proxy, True)}/"
PORTS["http"], PORTS["https"] = serve(Links, False), serve(Links, True)
H, S = f"http://127.0.0.1:{PORTS['http']}", f"https://127.0.0.1:{PORTS['https']}"

with sync_playwright() as pw:
    b = pw.chromium.launch(args=["--autoplay-policy=no-user-gesture-required", "--mute-audio", "--ignore-certificate-errors", "--host-resolver-rules=MAP audio.test 127.0.0.1"])
    ctx = b.new_context(ignore_https_errors=True, viewport={"width": 1280, "height": 900})
    pg = ctx.new_page(); errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.goto(site + "?prefetch=0")
    try: pg.wait_for_function("window.crossOriginIsolated === true", timeout=20000)
    except Exception: pass
    coi = pg.evaluate("window.crossOriginIsolated")
    check("the https page is cross-origin isolated by the service worker (COEP)", coi is True, str(coi))

    def load(url, expect_start, timeout=30000):
        pg.evaluate("document.querySelector('#url-msg').textContent = ''")
        pg.fill("#url", url); pg.click("#url-go")
        try:
            pg.wait_for_function("(s) => { const t = document.querySelector('#url-msg').textContent; return t && !t.startsWith('Loading') && t.startsWith(s) || document.querySelector('#picked:not([hidden])') && s === '' }", arg=expect_start, timeout=timeout)
        except Exception:
            print("     timed out; inert:", pg.evaluate("document.querySelector('#urlform').inert"))
        return pg.text_content("#url-msg")

    msgs = []
    pg.evaluate("""() => { window.__msgs = []; new MutationObserver(() => __msgs.push(document.querySelector('#url-msg').textContent))
      .observe(document.querySelector('#url-msg'), { childList: true, characterData: true, subtree: true }); }""")
    load(S + "/cors.ogg", "")
    check("a link with CORS and no CORP loads under COEP", pg.is_visible("#picked") and "cors.ogg" in (pg.text_content("#pk-name") or ""), pg.text_content("#pk-name"))
    check("... showing the start of the download", any(m.startswith("Loading") for m in pg.evaluate("__msgs")), str(pg.evaluate("__msgs"))[:200])
    t = load(S + "/nocors.ogg", "That site")
    check("no CORS: the site doesn't allow other pages", t == "That site doesn't allow other pages to load its files. Download it and drop it here instead.", t)
    t = load(S + "/redirect", "This link redirects")
    check("https link redirected to http: says so", t == "This link redirects somewhere browsers block on this page, usually insecure http://. Download it and drop it here instead.", t)
    t = load(H + "/cors.ogg", "This link uses")
    check("an http link on the https page: insecure http://", t.startswith("This link uses insecure http://"), t)
    t = load(S + "/icy", "This looks")
    check("icy headers: a live stream", t == "This looks like a live stream, not a file.", t)
    pg.evaluate("window.__msgs.length = 0")
    t0 = time.time(); t = load(S + "/stream", "This looks", timeout=60000)
    check("an endless stream stops at the 60 MB cap: a live stream", t == "This looks like a live stream, not a file." and 60e6 < SENT.get("/stream", 0) < 250e6, f"{t} after {time.time() - t0:.1f} s, {SENT.get('/stream', 0) / 1e6:.0f} MB sent")
    check("... with the downloaded size shown meanwhile", any(" MB" in m for m in pg.evaluate("__msgs")), str(pg.evaluate("__msgs"))[-200:])
    t = load(S + "/page", "That link")
    check("an HTML page: not an audio file", t == "That link is a web page, not an audio file.", t)
    t = load(S + "/missing", "The server")
    check("a 404 says so", t.startswith("The server answered 404"), t)
    # COEP require-corp (what Safari ends up with): a CORS response without CORP still loads
    pg.goto(site + "?prefetch=0&coep=corp")
    pg.wait_for_function("window.crossOriginIsolated === true", timeout=20000)
    load(S + "/cors.ogg", "")
    check("under COEP require-corp a link with CORS and no CORP loads too", pg.is_visible("#picked"), pg.text_content("#url-msg"))
    check("no page errors", not errors, str(errors[:3]))
    b.close()
print("OK" if not fails else f"FAILED {fails}")
sys.exit(1 if fails else 0)
