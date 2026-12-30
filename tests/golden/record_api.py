"""조회 API 전후 대조용 기록. DB 사본·고정 시각·가짜 실시간 시세로 GET 경로를 전부 불러 응답을 파일로 남긴다.
usage: record_api.py <repo_dir> <home_dir> <out_dir> <frozen_iso>
환경변수: GOLDEN_ONLY(이 글자가 든 URL만), GOLDEN_LIGHT(가벼운 묶음), GOLDEN_NOWAIT(기다리지 않는 요청 포함 — 휴장 시각에서만)."""
import hashlib
import json
import os
import re
import sqlite3
import sys
import time

repo, home, out, frozen_iso = sys.argv[1:5]
os.environ["HOME"] = home          # 서비스 코드가 ~/.hermes를 사본에서 찾게 한다(import 전에)
os.makedirs(out, exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import freeze
import fakes

FROZEN = freeze.REAL_DATETIME.fromisoformat(frozen_iso)
freeze.freeze(FROZEN)
freeze.block_network()
sys.path.insert(0, repo)
os.chdir(repo)

from urllib.parse import parse_qs, urlparse

import portfolio_web_server as web

web.initialize_schema()
DB = os.path.join(home, ".hermes/data/stock_history.db")
fakes.install_live_quotes(FROZEN, fakes.last_closes(DB))
handler = web.Handler.__new__(web.Handler)


def call(url):
    parsed = urlparse(url)
    return web.json_safe(web.Handler.GET_ROUTES[parsed.path](handler, parse_qs(parsed.query)))


conn = sqlite3.connect(DB)
accounts = [r[0] for r in conn.execute("SELECT id FROM accounts ORDER BY id")]
tickers = [r[0] for r in conn.execute("SELECT ticker FROM tickers ORDER BY ticker")]
held = [r[0] for r in conn.execute("SELECT DISTINCT ticker FROM holdings WHERE qty > 0 ORDER BY 1")]
traded = [r[0] for r in conn.execute("SELECT DISTINCT ticker FROM transactions ORDER BY 1")]
conn.close()
acc_all = ",".join(str(a) for a in accounts)
D = lambda offset: freeze.day(FROZEN, offset)

urls = []
for query in ("", "us_extended=1", "compact=1", "us_extended=1&compact=1", "us_extended=1&compact=1&nowait=1",
              "tickers=" + ",".join(held[:5])):
    urls.append("/api/portfolio?" + query)
urls += ["/api/health", "/api/tickers", "/api/held-tickers", "/api/diagnostics", "/api/etf-universe",
         "/api/interest-watchlists", "/api/tags", "/api/schedule", "/api/cash-flows"]
urls += [f"/api/cash-flows?account_id={a}" for a in accounts]
urls += [f"/api/cash-balance?account_id={a}" for a in accounts]
for i in range(0, len(tickers), 80):
    chunk = ",".join(tickers[i:i + 80])
    urls.append("/api/stats?tickers=" + chunk)
    urls.append("/api/stats?us_extended=1&tickers=" + chunk)
    urls.append(f"/api/price-since?since={D(-27)}T09:00:00%2B09:00&tickers=" + chunk)
RANGES = ["1w", "1m", "3m", "6m", "ytd", "1y", "3y", "5y", "10y", "all", "cmax"]
for t in tickers:
    urls.append(f"/api/chart?ticker={t}")
    urls.append(f"/api/chart?ticker={t}&lite=1&us_extended=1")
    urls.append(f"/api/dividend-history?ticker={t}")
    urls.append(f"/api/company-profile?ticker={t}")
    urls.append(f"/api/etf-holdings?ticker={t}")
    urls.append(f"/api/etf-exposure?ticker={t}")
    urls.append(f"/api/company-events?ticker={t}")
for t in sorted(set(held + traded))[:400]:
    for r in RANGES:
        urls.append(f"/api/chart?ticker={t}&range={r}&us_extended=1")
    urls.append(f"/api/chart?ticker={t}&range=custom&start={D(-300)}&end={D(-90)}")
    urls.append(f"/api/transactions?ticker={t}&account_ids={acc_all}")
account_sets = [acc_all] + [str(a) for a in accounts] + [",".join(str(a) for a in accounts[:2]), ",".join(str(a) for a in accounts[2:])]
for s in account_sets:
    urls.append(f"/api/dividends?account_ids={s}")
    urls.append(f"/api/transactions?account_ids={s}")
    for r in RANGES[:-1] + [None]:
        rq = f"&range={r}" if r else ""
        urls.append(f"/api/account-performance?account_ids={s}{rq}")
        urls.append(f"/api/account-performance?account_ids={s}{rq}&detail=1")
        for base in ("start", "peak"):
            urls.append(f"/api/performance/attribution?account_ids={s}{rq}&base={base}")
    urls.append(f"/api/account-performance?account_ids={s}&range=custom&start={D(-210)}&end={D(-28)}&detail=1")
    urls.append(f"/api/performance/attribution?account_ids={s}&range=custom&start={D(-210)}&end={D(-28)}")
urls += [f"/api/transactions?account_id={a}" for a in accounts]
urls += ["/api/account-performance", "/api/dividends", "/api/transactions", "/api/chart?ticker=", "/api/chart?ticker=NOPE",
         "/api/dividend-history?ticker=NOPE", "/api/watchlist/lookup?q=", "/api/quote?ticker=AAPL"]

if os.environ.get("GOLDEN_LIGHT"):
    urls = [u for u in urls
            if re.match(r"/api/(portfolio|stats|dividends|schedule|health|diagnostics|interest-watchlists)", u)
            or (u.startswith("/api/chart?ticker=") and "range=" not in u)
            or u.startswith("/api/account-performance?account_ids=" + acc_all)
            or u.startswith("/api/performance/attribution?account_ids=" + acc_all)]
if not os.environ.get("GOLDEN_NOWAIT"):
    # 기다리지 않는 요청은 백그라운드 스레드와 경합한다 — 시세를 받지 않는 휴장 시각에서만 기록한다
    urls = [u for u in urls if "nowait=1" not in u]
only = os.environ.get("GOLDEN_ONLY")

index = {}
started = time.perf_counter()
for url in urls:
    if only and only not in url:
        continue
    try:
        body = json.dumps(call(url), ensure_ascii=False, sort_keys=False, indent=0)
    except Exception as exc:
        body = "EXC " + type(exc).__name__ + ": " + str(exc)[:300]
    key = hashlib.sha1(url.encode()).hexdigest()[:16]
    with open(os.path.join(out, key + ".json"), "w", encoding="utf-8") as f:
        f.write(body)
    index[key] = url
with open(os.path.join(out, "_index.json"), "w", encoding="utf-8") as f:
    json.dump(index, f, ensure_ascii=False, indent=0)
print("urls", len(index), "sec", round(time.perf_counter() - started, 1))
