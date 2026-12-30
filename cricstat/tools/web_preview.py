"""Local preview of the cricstat pages before anything goes public (P0.4).

    python3 cricstat/tools/web_preview.py            # http://127.0.0.1:8090/cricket/

Mirrors what Nginx will do, without touching the live site:
  /cricket/api/...            → the running cricstat-api on 127.0.0.1:8040 (prefix stripped)
  /cricket/players/<slug>/    → the API's /pages/players/<slug>/ (server-rendered head, P0.6), or the
                                plain shell if the API is down (same for countries); run a dev API
                                on the branch with CRICSTAT_WEB_DIR=cricstat/tools/staging/web and
                                point CRICSTAT_API at it
  /cricket/sitemap.xml        → the API's /pages/sitemap.xml
  /cricket/photos/<hash>.jpg  → CRICSTAT_PHOTO_DIR (default cricstat/data/photos)
  /cricket/...                → cricstat/tools/staging/web/... (else cricstat/web/...)
  /, /privacy/, /sitemap.xml, /feedback-widget.js → the STAGED copies in cricstat/tools/staging/ (not the live files)
  /admin-preview/cricket/     → a static snapshot of /admin/cricket rendered from local templates
  /cricket/ask/api/...        → canned replies, so the Ask page can be tried without a paid question. The
                                question picks the reply: "which" (a clarification), "bet" (a refusal),
                                "forecast" (with the estimate label), "limit" (the daily limit), "fast"
                                (Nginx's 429 page), "fail" (an error mid-stream), "drop" (cut off)
                                With CRICSTAT_AGENT=http://127.0.0.1:8041 the running agent answers
                                instead: real questions, which cost money
  /feedback/...               → 204 (the widget's endpoints are not needed for a preview)
  anything else               → website/ (vendor scripts, og image, …)
Binds to 127.0.0.1 only: open it from your laptop through VS Code's port forwarding (Ports panel).
"""
import http.server
import json
import mimetypes
import os
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STAGING = os.path.join(ROOT, "cricstat", "tools", "staging")
# cricstat/web is bind-mounted LIVE into nginx, so work in review is generated into staging/web
# (gen_pages.py default); the preview serves that copy when it exists.
WEB = os.path.join(STAGING, "web") if os.path.isdir(os.path.join(STAGING, "web")) else os.path.join(ROOT, "cricstat", "web")
SITE = os.path.join(ROOT, "website")
API = os.environ.get("CRICSTAT_API", "http://127.0.0.1:8040")
STAGED = {"/": "homepage.html", "/index.html": "homepage.html", "/privacy/": "privacy.html",
          "/sitemap.xml": "sitemap.xml", "/robots.txt": "robots.txt",
          "/admin-preview/cricket/": "admin-cricket.html",   # static snapshot, not the live admin
          "/feedback-widget.js": "feedback-widget.js"}        # staged widget (website/ is live)
AGENT = os.environ.get("CRICSTAT_AGENT")     # unset: canned Ask replies
PHOTOS = os.environ.get("CRICSTAT_PHOTO_DIR", os.path.join(ROOT, "cricstat", "data", "photos"))
PHOTO = re.compile(r"^/cricket/photos/([0-9a-f]{16}\.(?:jpg|png|webp))$")
DYNAMIC = re.compile(r"^/cricket/(players|countries)/[a-z0-9-]+/$")


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path.startswith("/cricket/api/"):
            return self.proxy(self.path[len("/cricket/api"):])
        if path.startswith("/feedback/"):
            self.send_response(204)
            self.end_headers()
            return None
        if path == "/cricket/ask/api/v1/quota":
            if AGENT:
                return self.agent("/v1/quota")
            return self.json(200, {"remaining_today": 20, "limit_today": 20})
        if path == "/cricket":
            return self.redirect("/cricket/")
        if path in STAGED:
            return self.file(os.path.join(STAGING, STAGED[path]))
        m = DYNAMIC.match(path)
        if m:                                   # like Nginx since P0.6: the API renders the head
            return self.page(path[len("/cricket"):], os.path.join(WEB, m.group(1), "index.html"))
        if path == "/cricket/predictor/":       # like Nginx: the API writes the live forecast in
            return self.page("/predictor/", os.path.join(WEB, "predictor", "index.html"))
        if path == "/cricket/sitemap.xml":
            return self.page("/sitemap.xml", "")
        m = PHOTO.match(path)
        if m:                                   # player photos (P0.5), like Nginx's regex location
            return self.file(os.path.join(PHOTOS, m.group(1)))
        if path.startswith("/cricket/"):
            return self.file(self.safe(WEB, path[len("/cricket/"):]))
        return self.file(self.safe(SITE, path.lstrip("/")))

    def do_POST(self):
        if self.path != "/cricket/ask/api/v1/ask/stream":
            return self.send_error(404)
        sent = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if AGENT:
            return self.agent("/v1/ask/stream", sent)
        asked = json.loads(sent)["question"].lower()
        if "fast" in asked:
            return self.send_error(429)
        if "limit" in asked:
            return self.json(429, {"detail": "You have asked today's 20 questions; please come back tomorrow."})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        for step in ("Reading your question", "Looking up the team", "Getting the statistics",
                     "Checking the answer"):
            self.event("progress", {"text": step})
            time.sleep(0.8)
        if "drop" in asked:
            return None
        if "fail" in asked:
            return self.event("error", {"status": 502, "detail": "No answer came back; please ask again."})
        outcome = "clarify" if "which" in asked else "refusal" if "bet" in asked else "answer"
        text = {"clarify": "Which player do you mean: Rohit Sharma (India) or Rohit Paudel (Nepal)?",
                "refusal": "This is a site for cricket lovers, not a betting site.",
                "answer": "A made-up preview reply: no statistics were looked up."}[outcome]
        return self.event("answer", {
            "conversation_id": "0" * 32, "outcome": outcome, "text": text, "values": [],
            "interpreted_as": "" if outcome == "refusal" else "India (men) · ODI",
            "forecast": "forecast" in asked, "remaining_today": 19})

    def agent(self, path, body=None):
        """The running agent's reply, passed on as it arrives. The visitor's Content-Type goes with
        it: the agent takes only JSON, so another website can't post a question through here."""
        headers = {"Content-Type": self.headers.get("Content-Type") or ""} if body else {}
        try:
            r = urllib.request.urlopen(urllib.request.Request(AGENT + path, body, headers), timeout=60)
        except urllib.error.HTTPError as e:
            r = e
        except OSError:
            return self.send_error(502)
        with r:
            self.send_response(r.getcode())
            self.send_header("Content-Type", r.headers.get("Content-Type") or "application/json")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            while chunk := r.read1(4096):
                self.wfile.write(chunk)
                self.wfile.flush()

    def event(self, name, data):
        self.wfile.write(("event: %s\ndata: %s\n\n" % (name, json.dumps(data))).encode())
        self.wfile.flush()

    def json(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def safe(self, base, rel):
        full = os.path.realpath(os.path.join(base, rel))
        if not full.startswith(os.path.realpath(base)):
            return ""
        if os.path.isdir(full):
            full = os.path.join(full, "index.html")
        return full

    def file(self, full):
        if not full or not os.path.isfile(full):
            self.send_error(404)
            return
        with open(full, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(full)[0] or "application/octet-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def proxy(self, rest):
        try:
            with urllib.request.urlopen(API + rest, timeout=30) as r:
                status, body, ctype = r.status, r.read(), r.headers.get("Content-Type")
        except urllib.error.HTTPError as e:
            status, body, ctype = e.code, e.read(), e.headers.get("Content-Type")
        except OSError as e:
            status, body, ctype = 502, str(e).encode(), "text/plain"
        self.send_response(status)
        self.send_header("Content-Type", ctype or "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def page(self, rest, shell):
        """/pages<rest> from the API, passing 301s and 404s through; the plain shell if the API
        is down (Nginx's error_page fallback)."""
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        try:
            with urllib.request.build_opener(NoRedirect).open(API + "/pages" + rest, timeout=30) as r:
                status, body, headers = r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            status, body, headers = e.code, e.read(), e.headers
        except OSError:
            status, body, headers = 502, b"", {}
        if status in (502, 503, 504):
            return self.file(shell)
        if status in (301, 302):
            return self.redirect(headers.get("Location"))
        self.send_response(status)
        self.send_header("Content-Type", headers.get("Content-Type") or "text/html")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, to):
        self.send_response(301)
        self.send_header("Location", to)
        self.end_headers()

    def log_message(self, fmt, *args):
        sys.stderr.write("preview: " + fmt % args + "\n")


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8090
    print("cricstat preview on http://127.0.0.1:%d/cricket/ (Ctrl-C to stop)" % port, flush=True)
    http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
