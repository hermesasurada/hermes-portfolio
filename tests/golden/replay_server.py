"""화면 전후 대조용 서버. 정적 파일은 지정 폴더에서, API GET은 기록·재생(처음 보는 요청만 운영 서버에서 받아 기록),
쓰기(POST)는 막는다. 리팩토링 전·후 정적 파일을 두 포트로 띄우고 같은 기록을 나눠 쓰면 두 화면이 같은 데이터를 받는다.
응답 모양을 화면과 함께 바꾼 API는 기록을 나눠 쓸 수 없다 — GOLDEN_OWN에 그 경로를 쉼표로 적으면 그 요청만 이 서버 몫으로
따로 기록한다(새 화면 서버에만 주면 옛 화면은 옛 응답, 새 화면은 지금 운영 서버의 새 응답을 받는다).
usage: replay_server.py <static_dir> <port> <work_dir> <label>"""
import hashlib
import mimetypes
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

static_dir, port, work, label = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
HERE = os.path.dirname(os.path.abspath(__file__))
cache_dir = os.path.join(work, "api_cache")
snap_dir = os.path.join(work, "snap_" + label)
os.makedirs(cache_dir, exist_ok=True)
os.makedirs(snap_dir, exist_ok=True)
LOGOS = os.path.expanduser("~/.hermes/data/portfolio_v2/logos")
UPSTREAM = os.environ.get("GOLDEN_UPSTREAM", "http://127.0.0.1:8765")
OWN = tuple(prefix for prefix in os.environ.get("GOLDEN_OWN", "").split(",") if prefix)
lock = threading.Lock()
fetching = {}   # 기록 파일 → 잠금. 같은 요청이 동시에 처음 오면 한 번만 받아 온다
log_path = os.path.join(work, f"requests_{label}.log")


def note(line):
    with lock, open(log_path, "a", encoding="utf-8") as f:
        f.write(line + "\n")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def send(self, body, content_type="application/json; charset=utf-8", status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def file(self, path):
        if not os.path.isfile(path):
            return self.send(b"Not found", "text/plain", 404)
        content_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if content_type.startswith("text/") or "javascript" in content_type:
            content_type += "; charset=utf-8"
        self.send(open(path, "rb").read(), content_type)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            return self.file(os.path.join(static_dir, "index.html"))
        if parsed.path in ("/__driver.html", "/__driver.js"):
            return self.file(os.path.join(HERE, parsed.path[3:]))
        if parsed.path.startswith("/static/"):
            return self.file(os.path.join(static_dir, os.path.basename(parsed.path)))
        if parsed.path.startswith("/logos/"):
            return self.file(os.path.join(LOGOS, os.path.basename(parsed.path)))
        if parsed.path.startswith("/api/"):
            key = hashlib.sha1(self.path.encode()).hexdigest()[:20]
            own = f".{label}" if OWN and parsed.path.startswith(OWN) else ""
            cached = os.path.join(cache_dir, key + own + ".json")
            with lock:
                once = fetching.setdefault(cached, threading.Lock())
            # 동시에 온 같은 요청이 저마다 운영 서버에 물으면 그 사이 값이 바뀐 응답을 서로 다르게 받는다
            # (ETF 구성종목의 등락 한 칸이 한 폭에서만 '-'였다, 2026-12-27) — 먼저 온 요청만 받아 적고 나머지는 그 기록을 읽는다.
            with once:
                if not os.path.exists(cached):
                    note("MISS " + self.path)
                    try:
                        with urlopen(Request(UPSTREAM + self.path), timeout=30) as response:
                            body, status = response.read(), response.status
                    except Exception as exc:
                        status = getattr(exc, "code", 502)
                        body = getattr(exc, "read", lambda: b"{}")() or b"{}"
                    with open(cached + ".tmp", "wb") as f:
                        f.write(bytes([status // 100]) + body)
                    os.replace(cached + ".tmp", cached)
            raw = open(cached, "rb").read()
            return self.send(raw[1:], status=200 if raw[0] == 2 else 400)
        return self.send(b"Not found", "text/plain", 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        query = parse_qs(parsed.query)
        plan = query.get("plan", [""])[0].replace("/", "_")
        listing = os.path.join(snap_dir, f"__plan_{plan}.txt")   # 이 묶음이 찍은 스냅샷 이름
        if parsed.path == "/__start":
            # 묶음을 다시 돌리기 전에 그 묶음의 지난 기록을 지운다. 남겨 두면 이번 실행이 중간에 죽었을 때
            # 지난 실행의 스냅샷이 대조에 섞여 "차이 없음"으로 보인다.
            with lock:
                names = open(listing, encoding="utf-8").read().split("\n") if os.path.exists(listing) else []
                for name in [*names, "__done_" + plan]:
                    path = os.path.join(snap_dir, name + ".json")
                    if name and os.path.exists(path):
                        os.remove(path)
                open(listing, "w", encoding="utf-8").close()
            return self.send(b"{}")
        if parsed.path == "/__snap":
            name = query.get("name", ["x"])[0].replace("/", "_")
            with open(os.path.join(snap_dir, name + ".json"), "wb") as f:
                f.write(body)
            if plan and not name.startswith("__"):
                with lock, open(listing, "a", encoding="utf-8") as f:
                    f.write(name + "\n")
            return self.send(b"{}")
        note("POST-BLOCKED " + self.path + " " + body[:200].decode("utf-8", "replace"))
        return self.send(b'{"error":"replay server: writes are blocked"}', status=400)


ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
