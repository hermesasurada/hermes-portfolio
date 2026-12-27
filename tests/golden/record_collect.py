"""수집·쓰기 경로 전후 대조용 기록. DB 사본·고정 시각·가짜 외부 응답으로 분 단위 수집, 일배치, 점검, 가격 보정,
쓰기 API를 차례로 돌리고 단계마다 결과·출력·전 테이블 체크섬을 남긴다.
usage: record_collect.py <repo_dir> <home_dir> <out_file> <frozen_iso>

대역으로 바꾸는 이름(리팩토링해도 이 이름은 남겨야 대조가 된다):
  us_live_quotes.yahoo_quote_batch · schedule_us_live_fallback, snapshot_collector.yahoo_quote_batch · naver_realtime ·
  fetch_crypto_krw, kr_live_quotes._fetch_one, collect_prices.fetch_yahoo_prices_batch · fetch_price ·
  fetch_kr_earnings_date · fetch_yahoo_earnings_date · fetch_new_ticker_history · collector_lock, collect_quotes.collector_lock,
  fundamentals.fetch_naver_fundamentals · fetch_naver_etf_total_fee, corporate_actions.fetch_yahoo_stock_splits,
  dividend_refresh._fetch_dividends · _polygon_api_key · ensure_listing_dates · fetch_polygon_recent_declarations,
  dividend_streaks._yearly_dividends · fetch_sa_growth_years, portfolio_healthcheck.kr_close_problems의 기본 인자, yfinance 모듈(.info)."""
import contextlib
import hashlib
import io
import json
import os
import random
import sqlite3
import sys
import types
import urllib.error

repo, home, out_file, frozen_iso = sys.argv[1:5]
os.environ["HOME"] = home          # 서비스 코드가 ~/.hermes를 사본에서 찾게 한다(import 전에)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import freeze
import fakes
from fakes import H, bump as _bump

FROZEN = freeze.REAL_DATETIME.fromisoformat(frozen_iso)
freeze.freeze(FROZEN)
freeze.block_network()
sys.path.insert(0, repo)
os.chdir(repo)
random.seed(20261228)   # 물러나는 시간에 섞는 난수까지 같게
_real_date = freeze.REAL_DATE
_frozen_ts = FROZEN.timestamp()
D = lambda offset: freeze.day(FROZEN, offset)
mask_ts = lambda text: freeze.mask_real_timestamps(text, FROZEN)

# 가짜 yfinance — .info는 DB에 저장된 실제 응답(raw_json)을 그대로 돌려준다.
DB = os.path.join(home, ".hermes/data/stock_history.db")
_c = sqlite3.connect(DB); _c.row_factory = sqlite3.Row
_INFO, _NAVER = {}, {}
for row in _c.execute("SELECT ticker, source, raw_json FROM ticker_stats_cache WHERE raw_json IS NOT NULL"):
    try: raw = json.loads(row["raw_json"])
    except Exception: continue
    if row["source"] == "yfinance" and isinstance(raw, dict): _INFO[row["ticker"].upper()] = raw.get("info") or {}
    if row["source"] == "naver" and isinstance(raw, dict): _NAVER[row["ticker"].upper()] = raw
_LAST = fakes.last_closes(DB)
_RECENT = {}
for t, d, o, h, l, c, v in _c.execute("SELECT ticker, date, open, high, low, close, volume FROM daily_prices WHERE date >= ? AND close IS NOT NULL ORDER BY ticker, date", (D(-20),)):
    _RECENT.setdefault(str(t).upper(), []).append({"date": d, "open": o, "high": h, "low": l, "close": c, "volume": v})
_SPLITS = {}
for t, d, r in _c.execute("SELECT ticker, split_date, ratio FROM stock_splits ORDER BY ticker, split_date"):
    _SPLITS.setdefault(str(t).upper(), []).append((d, float(r)))
_DIVS = {}
for row in _c.execute("SELECT ticker, ex_date, pay_date, amount, currency, source, declaration_date, record_date FROM dividend_events ORDER BY ticker, ex_date"):
    _DIVS.setdefault(str(row["ticker"]).upper(), []).append(dict(row))
ACCOUNTS = [dict(r) for r in _c.execute("SELECT * FROM accounts ORDER BY id")]
HOLDINGS = [dict(r) for r in _c.execute("SELECT account_id, ticker, qty, avg_price, currency FROM holdings WHERE qty > 0 ORDER BY account_id, ticker")]
ALL_TICKERS = [r[0] for r in _c.execute("SELECT ticker FROM tickers ORDER BY ticker")]
STOCK_TICKERS = [r[0] for r in _c.execute("SELECT ticker FROM tickers WHERE category IN ('kr','overseas') ORDER BY ticker")]
GROUPS = [dict(r) for r in _c.execute("SELECT * FROM interest_watchlist_groups ORDER BY id")]
_GROUPED = {str(r[0]).upper() for r in _c.execute("SELECT ticker FROM interest_watchlist_items")}
_TRADED = {str(r[0]).upper() for r in _c.execute("SELECT DISTINCT ticker FROM transactions")} | {str(r[0]).upper() for r in _c.execute("SELECT DISTINCT ticker FROM holdings")}
TABLES = [r[0] for r in _c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
_c.close()

class _FakeTicker:
    def __init__(self, symbol): self.symbol = str(symbol).upper()
    @property
    def info(self):
        if H(self.symbol + "info", 2) % 23 == 0: raise RuntimeError("fake yahoo info failure")
        return dict(_INFO.get(self.symbol) or _INFO.get(self.symbol.replace("-", ".")) or {})
_fake_yf = types.ModuleType("yfinance"); _fake_yf.Ticker = _FakeTicker
def _no_download(*a, **k): raise RuntimeError("fake yfinance: download unavailable")
_fake_yf.download = _no_download
sys.modules["yfinance"] = _fake_yf

import portfolio_web_server as web
import collect_quotes, collect_prices, portfolio_healthcheck
from portfolio_core import (snapshot_collector, dividend_refresh, corporate_actions, dividend_streaks, fundamentals,
                            technical_stats, price_store, performance_snapshots, dividend_history)
from portfolio_core.collectors import CollectedPrice
web.initialize_schema()

@contextlib.contextmanager
def _no_lock(name): yield True
collect_quotes.collector_lock = _no_lock; collect_prices.collector_lock = _no_lock

YAHOO_MODE = {"mode": "ok"}
fakes.install_live_quotes(FROZEN, _LAST, YAHOO_MODE)
_KST_NOW = FROZEN.astimezone(freeze.KST)
NAVER_MODE = {"mode": "ok"}
def _fake_naver_realtime(query):
    if NAVER_MODE["mode"] == "fail": raise TimeoutError("fake naver timeout")
    kind, _, body = query.partition(":")
    datas = []
    if kind == "SERVICE_ITEM":
        for code in body.split(","):
            close = _LAST.get(code + ".KS") or _LAST.get(code + ".KQ")
            if close is None or H(code + "nv", 2) % 19 == 0: continue
            price = round(close * _bump(code, "k"))
            row = {"cd": code, "nv": price, "ov": round(close), "hv": max(price, round(close)) + 10, "lv": min(price, round(close)) - 10, "aq": 1234 + H(code) % 1000}
            if H(code + "z", 2) % 15 == 0: row["ov"] = None
            datas.append(row)
    else:
        datas.append({"cd": "KOSPI", "nv": 412345, "ov": 410000, "hv": 413000, "lv": 409000})
    return {"result": {"time": int(_frozen_ts * 1000), "areas": [{"datas": datas}]}}
snapshot_collector.naver_realtime = _fake_naver_realtime
def _fake_crypto(ticker):
    close = _LAST.get(ticker.upper())
    if close is None: return None
    price = round(close * _bump(ticker, "c"))
    day = _KST_NOW.strftime("%Y-%m-%d")
    return CollectedPrice(ticker, float(price), "KRW", "upbit", day, [{"date": day, "open": close, "high": max(price, close) + 1000, "low": min(price, close) - 1000, "close": float(price), "volume": 12.5}])
snapshot_collector.fetch_crypto_krw = _fake_crypto

def _recent_rows(ticker, extra_day=None):
    rows = [dict(r) for r in _RECENT.get(ticker.upper(), [])[-6:]]
    if rows and H(ticker + "mod", 2) % 3 == 0: rows[-1]["close"] = round(rows[-1]["close"] * 1.01, 4)
    if rows and extra_day and extra_day > rows[-1]["date"]:
        last = rows[-1]["close"]; c = round(last * _bump(ticker, "d"), 4)
        rows.append({"date": extra_day, "open": last, "high": max(last, c) * 1.002, "low": min(last, c) * 0.998, "close": c, "volume": 777})
    return rows
_TODAY_KST = _KST_NOW.strftime("%Y-%m-%d")
def _fake_prices_batch(targets, chunk_size=100):
    fetched, errors = [], []
    for cache_ticker, symbol, currency in dict.fromkeys(targets):
        rows = _recent_rows(cache_ticker, _TODAY_KST)
        if not rows or H(cache_ticker + "b", 2) % 21 == 0: errors.append(cache_ticker); continue
        fetched.append(CollectedPrice(cache_ticker, rows[-1]["close"], currency, "yf-batch", rows[-1]["date"], rows))
    return fetched, errors
def _fake_price(category, ticker, history_start=None):
    if H(ticker + "pe", 2) % 29 == 0: raise RuntimeError("fake fetch failure")
    rows = _recent_rows(ticker, _TODAY_KST)
    if not rows or H(ticker + "pn", 2) % 31 == 0: return None
    source = "fdr" if category == "kr" else "upbit" if category == "crypto" else "yf"
    return CollectedPrice(ticker, rows[-1]["close"], "KRW" if category == "kr" else "USD", source, rows[-1]["date"], rows)
def _fake_kr_earnings(ticker):
    if H(ticker + "ke", 2) % 37 == 0: raise urllib.error.HTTPError("https://fake", 500, "err", {}, None)
    return None if H(ticker + "kn", 2) % 3 == 0 else D(30 + H(ticker + "kd", 2) % 27)
def _fake_us_earnings(ticker):
    if H(ticker + "ue", 2) % 41 == 0: raise RuntimeError("fake calendar failure")
    return None if H(ticker + "un", 2) % 5 == 0 else D(20 + H(ticker + "ud", 2) % 30)
def _fake_history(ticker, category, period="10y"):
    return ([{"date": D(-360 + 30 * m), "open": 10.0 + m, "high": 11.0 + m, "low": 9.0 + m, "close": 10.5 + m, "volume": 100 * m} for m in range(1, 12)],
            "fake dividend error" if H(ticker + "he", 2) % 2 == 0 else None)
collect_prices.fetch_yahoo_prices_batch = _fake_prices_batch
collect_prices.fetch_price = _fake_price
collect_prices.fetch_kr_earnings_date = _fake_kr_earnings
collect_prices.fetch_yahoo_earnings_date = _fake_us_earnings
collect_prices.fetch_new_ticker_history = _fake_history
def _fake_naver_fund(ticker):
    obj = _NAVER.get(ticker.upper())
    if obj is None or H(ticker + "nf", 2) % 27 == 0: raise RuntimeError("fake naver fundamentals failure")
    obj = {k: v for k, v in obj.items() if k not in (getattr(fundamentals, "NAVER_RAW_YAHOO_KEY", "yahoo_info"), getattr(fundamentals, "NAVER_RAW_ETF_FEE_KEY", "etf_total_fee"))}
    real = fundamentals.__dict__["_gm_real_fetch_naver"]
    import urllib.request as _ur
    class _Resp:
        def __init__(self, body): self._b = body
        def read(self): return self._b
        def __enter__(self): return self
        def __exit__(self, *a): return False
    saved = _ur.urlopen
    _ur.urlopen = lambda req, timeout=None: _Resp(json.dumps(obj).encode())
    try: return real(ticker)
    finally: _ur.urlopen = saved
fundamentals._gm_real_fetch_naver = fundamentals.fetch_naver_fundamentals
fundamentals.fetch_naver_fundamentals = _fake_naver_fund
fundamentals.fetch_naver_etf_total_fee = lambda ticker: None if H(ticker + "fee", 2) % 4 == 0 else round(0.05 + H(ticker + "f") % 60 / 100, 2)
def _fake_splits(ticker):
    rows = list(_SPLITS.get(ticker.upper(), []))
    if H(ticker + "se", 2) % 43 == 0: raise RuntimeError("fake splits failure")
    if H(ticker + "sn", 2) % 47 == 0: rows.append((D(-7), 2.0))
    return rows
corporate_actions.fetch_yahoo_stock_splits = _fake_splits
def _fake_fetch_dividends(ticker, name=None):
    events = [dict(e) for e in _DIVS.get(ticker.upper(), [])]
    k = H(ticker + "dv", 2)
    if k % 19 == 0: return [], "yf_error"
    if events and k % 5 == 0: events[-1]["amount"] = round(float(events[-1]["amount"] or 0) * 1.05, 6)
    if events and k % 7 == 0:
        last = events[-1]
        events.append({**last, "ex_date": D(8 + k % 20), "pay_date": D(35 + k % 25), "record_date": None, "declaration_date": D(-8), "source": "polygon" if not ticker.endswith((".KS", ".KQ")) else "opendart"})
    for e in events: e.setdefault("ticker", ticker)
    return events, ("polygon" if not ticker.endswith((".KS", ".KQ", ".T")) else "yf")
dividend_refresh._fetch_dividends = _fake_fetch_dividends
dividend_refresh._polygon_api_key = lambda: "fake-key"
dividend_refresh.ensure_listing_dates = lambda tickers: None
def _fake_feed():
    feed = {}
    for ticker, events in _DIVS.items():
        if ticker.endswith((".KS", ".KQ", ".T")) or not events: continue
        k = H(ticker + "fd", 2)
        if k % 6 == 0:
            last = dict(events[-1])
            if k % 12 == 0: last["amount"] = round(float(last["amount"] or 0) * 1.1, 6)
            feed[ticker] = [last]
    return feed
dividend_refresh.fetch_polygon_recent_declarations = _fake_feed
dividend_streaks._yearly_dividends = lambda ticker: {y: [0.2 + (H(ticker + "y") % 50) / 100 + 0.01 * (y - 2010)] * (4 if H(ticker + "q", 2) % 2 else 1) for y in range(2012 + H(ticker + "s", 2) % 8, 2027)}
dividend_streaks.fetch_sa_growth_years = lambda ticker: None if H(ticker + "g", 2) % 4 == 0 else float(H(ticker + "gy", 2) % 30)
_kc = portfolio_healthcheck.kr_close_problems
def _fake_kr_closes(tickers, period="max", chunk_size=40):
    out = {}
    for t in tickers:
        rows = _RECENT.get(t.upper(), [])
        out[t] = {r["date"]: (r["close"] * (1.02 if H(t + r["date"], 2) % 50 == 0 else 1.0)) for r in rows}
    return out
if _kc.__defaults__: _kc.__defaults__ = (_fake_kr_closes,)

steps = []
BIG = {"daily_prices": ("ticker, date, open, high, low, close, volume, adj_close", f"date >= '{D(-30)}' OR ticker LIKE 'GM%'"),
       "account_value_snapshots": ("*", f"date >= '{D(-60)}'")}
def dump():
    conn = sqlite3.connect(DB); out = {}
    names = TABLES + [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'") if r[0] not in TABLES]
    for table in names:
        if table in BIG:
            # 큰 표는 열 합계(전체) + 최근 행 전체 해시
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info([{table}])") if r[2].upper() in ("REAL", "INTEGER", "NUMERIC", "")]
            sums = conn.execute(f"SELECT COUNT(*), {', '.join('TOTAL([' + c + '])' for c in cols)}, MIN(date), MAX(date) FROM [{table}]").fetchone()
            recent = conn.execute(f"SELECT {BIG[table][0]} FROM [{table}] WHERE {BIG[table][1]} ORDER BY rowid").fetchall()
            out[table] = [sums[0], hashlib.sha1((repr(sums) + repr(recent)).encode()).hexdigest()[:16]]
        else:
            rows = conn.execute(f"SELECT * FROM [{table}] ORDER BY rowid").fetchall()
            out[table] = [len(rows), hashlib.sha1(mask_ts(repr(rows)).encode()).hexdigest()[:16]]
    conn.close(); return out
last_dump = {}
def step(name, fn):
    global last_dump
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            result = fn()
        try: result_text = json.dumps(web.json_safe(result), ensure_ascii=False, sort_keys=False, default=str)
        except Exception: result_text = repr(result)
    except SystemExit as exc:
        result_text = f"EXIT {exc.code}"
    except Exception as exc:
        result_text = "EXC " + type(exc).__name__ + ": " + str(exc)[:400]
    current = dump()
    changed = {t: v for t, v in current.items() if last_dump.get(t) != v}
    last_dump = current
    steps.append({"step": name, "result": mask_ts(result_text[:200000]), "stdout": mask_ts(buf.getvalue()), "changed": changed})

def run_main(module, argv):
    def go():
        sys.argv = [module.__name__ + ".py", *argv]
        return module.main()
    return go

fake_handler = web.Handler.__new__(web.Handler)
def post(path, payload):
    def go():
        fake_handler.read_json = lambda: payload
        return web.Handler.POST_ROUTES[path](fake_handler)
    return go
def get(url):
    from urllib.parse import urlparse, parse_qs
    def go():
        p = urlparse(url); return web.Handler.GET_ROUTES[p.path](fake_handler, parse_qs(p.query))
    return go

# 보정 분기를 태우는 시험용 종목(운영 DB 사본에는 깨진 구간이 없다)
def _seed_synthetic():
    conn = sqlite3.connect(DB)
    import datetime as _d
    def days(start, n):
        out = []; day = _real_date(*start)
        while len(out) < n:
            if day.weekday() < 5: out.append(day.isoformat())
            day += _d.timedelta(days=1)
        return out
    series = {}
    ds = days((2024, 1, 2), 420)
    # GMSPLIT: 4:1 분할 — 앞 300행은 옛 스케일(400대), 그 뒤는 새 스케일(100대)
    series["GMSPLIT"] = [(d, (400 + i * 0.1) if i < 300 else (100 + (i - 300) * 0.05)) for i, d in enumerate(ds)]
    # GMPART: 이미 보정된 과거 + 옛 스케일이 부분 재유입된 구간(행 200~259) + 정상
    series["GMPART"] = [(d, (50 + i * 0.01) * (2 if 200 <= i < 260 else 1)) for i, d in enumerate(ds)]
    # GMSPIKE: 단발 튐(1일·3일), 맨 앞 2행 다른 스케일, 복귀 없는 스케일 변화, 분할일 근처 튐
    spike = []
    for i, d in enumerate(ds):
        v = 20 + i * 0.01
        if i < 2: v *= 30
        if i == 50: v *= 12
        if 120 <= i < 123: v /= 15
        if i >= 300: v *= 3
        if i == 350: v *= 9
        spike.append((d, v))
    series["GMSPIKE"] = spike
    series["GMFLAT"] = [(d, 10.0) for d in ds[:2]]
    for ticker, rows in series.items():
        conn.execute("INSERT OR REPLACE INTO tickers (ticker, name, currency, category) VALUES (?, ?, 'USD', 'overseas')", (ticker, ticker + " Synthetic Corp"))
        conn.executemany("INSERT OR REPLACE INTO daily_prices (ticker, date, open, high, low, close, volume, adj_close, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'gm')",
                         [(ticker, d, v * 0.99, v * 1.01, v * 0.98, v, 1000.0, v, ) for d, v in rows])
    conn.execute("INSERT OR REPLACE INTO stock_splits (ticker, split_date, ratio, source, fetched_at) VALUES ('GMSPLIT', ?, 4.0, 'yf', '2026-12-01 00:00:00')", (ds[300],))
    conn.execute("INSERT OR REPLACE INTO stock_splits (ticker, split_date, ratio, source, fetched_at) VALUES ('GMPART', ?, 2.0, 'yf', '2026-12-01 00:00:00')", (ds[260],))
    conn.execute("INSERT OR REPLACE INTO stock_splits (ticker, split_date, ratio, source, fetched_at) VALUES ('GMSPIKE', ?, 9.0, 'yf', '2026-12-01 00:00:00')", (ds[350],))
    conn.commit(); conn.close()
    return {k: len(v) for k, v in series.items()}
SYN = ["GMSPLIT", "GMPART", "GMSPIKE", "GMFLAT"]
step("initial", lambda: None)
step("seed-synthetic", _seed_synthetic)
step("syn-split-since", lambda: price_store.repair_split_adjusted_daily_prices(SYN, since="2025-01-01"))
step("syn-spike-since", lambda: price_store.sanitize_price_spikes(SYN, since="2025-01-01"))
step("syn-split", lambda: price_store.repair_split_adjusted_daily_prices(SYN))
step("syn-spike", lambda: price_store.sanitize_price_spikes(SYN))
step("syn-split-again", lambda: price_store.repair_split_adjusted_daily_prices(SYN))
step("syn-spike-again", lambda: price_store.sanitize_price_spikes(SYN + ["", None, "nope"]))
step("syn-technicals", lambda: technical_stats.refresh_technical_stats_cache(SYN))
step("syn-chart", get("/api/chart?ticker=GMSPIKE&range=all"))
# ── 분 단위 시세 수집 ──
step("quotes-overseas", run_main(collect_quotes, ["--category", "fx,overseas,index"]))
step("quotes-kr", run_main(collect_quotes, ["--category", "kr"]))
step("quotes-crypto", run_main(collect_quotes, ["--category", "crypto"]))
step("quotes-ticker", run_main(collect_quotes, ["--category", "overseas", "--ticker", "NVDA", "--ticker", "AAPL"]))
step("quotes-skip-tech", run_main(collect_quotes, ["--category", "fx,overseas,index", "--skip-technicals"]))
YAHOO_MODE["mode"] = "transient"; NAVER_MODE["mode"] = "fail"
step("quotes-overseas-transient", run_main(collect_quotes, ["--category", "fx,overseas,index", "--skip-technicals"]))
step("quotes-overseas-transient-2", run_main(collect_quotes, ["--category", "fx,overseas,index", "--skip-technicals"]))
step("quotes-kr-fail", run_main(collect_quotes, ["--category", "kr", "--skip-technicals"]))
step("quotes-kr-backoff", run_main(collect_quotes, ["--category", "kr", "--skip-technicals"]))
YAHOO_MODE["mode"] = "blocked"
step("quotes-overseas-blocked", run_main(collect_quotes, ["--category", "fx,overseas,index", "--skip-technicals"]))
step("quotes-overseas-backoff", run_main(collect_quotes, ["--category", "fx,overseas,index", "--skip-technicals"]))
YAHOO_MODE["mode"] = "ok"; NAVER_MODE["mode"] = "ok"
step("diagnostics-1", get("/api/diagnostics"))
step("health-1", lambda: portfolio_healthcheck.check())
# ── 일배치 ──
step("daily-kr", run_main(collect_prices, ["--category", "kr", "--skip-dividends", "--skip-splits"]))
step("daily-overseas", run_main(collect_prices, ["--category", "fx,crypto,overseas,index", "--skip-dividends", "--skip-splits"]))
step("daily-ticker", run_main(collect_prices, ["--category", "overseas", "--ticker", "NVDA", "--force-earnings"]))
step("dividends-only", run_main(collect_prices, ["--dividends-only"]))
step("dividends-only-again", run_main(collect_prices, ["--dividends-only"]))
step("dividends-ticker", run_main(collect_prices, ["--dividends-only", "--ticker", "KO", "--ticker", "005930.KS"]))
step("daily-all-with-dividends", run_main(collect_prices, ["--category", "overseas", "--ticker", "MSFT", "--ticker", "SCHD"]))
step("health-2", lambda: portfolio_healthcheck.check())
step("health-main", lambda: portfolio_healthcheck.main(["--heartbeat"]))
step("diagnostics-2", get("/api/diagnostics"))
# ── DB만 쓰는 계산 ──
step("technicals-all", lambda: technical_stats.refresh_technical_stats_cache(ALL_TICKERS))
step("split-repair", lambda: price_store.repair_split_adjusted_daily_prices(STOCK_TICKERS))
step("spike-sanitize", lambda: price_store.sanitize_price_spikes(ALL_TICKERS))
step("growth-cache", lambda: dividend_history.refresh_dividend_growth_cache(STOCK_TICKERS))
step("snapshots", lambda: performance_snapshots.rebuild_account_snapshots())
step("save-prices-odd", lambda: [price_store.save_daily_prices("NVDA", rows, "yf") for rows in (
    [(D(1), 150.0)], [{"date": D(1), "open": 149, "high": 148, "low": 151, "close": 150.5, "volume": 5}],
    [{"date": D(2), "open": None, "high": 152, "low": 149, "close": 151}], [("bad-date", 1.0)], [(D(3), None)], [])])
step("earnings-dates", lambda: [price_store.update_earnings_dates([("NVDA", D(58)), ("AAPL", None), ("NOPE", D(4)), ("005930.KS", D(32))]),
                                 price_store.earnings_update_due_tickers(STOCK_TICKERS[:80], max_age_hours=12)[:40],
                                 price_store.history_backfill_status(ALL_TICKERS[:60])])
step("watch", lambda: [price_store.load_watch(categories=["kr", "overseas", "fx", "index", "crypto"]), price_store.load_watch(categories=["overseas"], tickers=["nvda", "AAPL", "NOPE"]),
                       price_store.load_ticker_profiles(ALL_TICKERS[:50])])
# ── 쓰기 API ──
acct = HOLDINGS[0]["account_id"]; hold = HOLDINGS[0]; hold2 = HOLDINGS[min(3, len(HOLDINGS) - 1)]
step("tx-add-buy", post("/api/transactions", {"account_id": acct, "ticker": hold["ticker"], "side": "BUY", "qty": 3, "price": 101.5, "trade_date": D(-6), "currency": hold["currency"], "memo": "골든 매수", "apply_to_holdings": True}))
step("tx-add-sell", post("/api/transactions", {"account_id": hold2["account_id"], "ticker": hold2["ticker"], "side": "SELL", "qty": 1, "price": 55.25, "trade_date": D(-5), "currency": hold2["currency"], "apply_to_holdings": True}))
step("tx-add-ledger-only", post("/api/transactions", {"account_id": acct, "ticker": hold["ticker"], "side": "BUY", "qty": 2, "price": 90, "trade_date": D(-660), "currency": hold["currency"], "apply_to_holdings": False}))
step("tx-add-bad", post("/api/transactions", {"account_id": acct, "ticker": hold["ticker"], "side": "BUY", "qty": -1, "price": 90, "trade_date": D(-6)}))
step("tx-add-oversell", post("/api/transactions", {"account_id": acct, "ticker": hold["ticker"], "side": "SELL", "qty": 99999999, "price": 90, "trade_date": D(-6), "apply_to_holdings": True}))
def _last_tx_ids(n=3):
    conn = sqlite3.connect(DB); ids = [r[0] for r in conn.execute("SELECT id FROM transactions ORDER BY id DESC LIMIT ?", (n,))]; conn.close(); return ids
ids = _last_tx_ids()
step("tx-memo", post("/api/transactions/memo", {"id": ids[0], "memo": "메모 수정"}))
step("tx-update-fields", post("/api/transactions/update", {"id": ids[1], "account_id": hold2["account_id"], "ticker": hold2["ticker"], "side": "SELL", "qty": 2, "price": 56, "trade_date": D(-5), "currency": hold2["currency"], "apply_to_holdings": True}))
step("tx-update-ledger", post("/api/transactions/update", {"id": ids[2], "account_id": acct, "ticker": hold["ticker"], "side": "BUY", "qty": 4, "price": 100, "trade_date": D(-7), "currency": hold["currency"], "apply_to_holdings": False, "hidden": True}))
step("tx-update-missing", post("/api/transactions/update", {"id": 987654321, "qty": 1}))
step("tx-delete-ledger", post("/api/transactions/delete", {"id": ids[0]}))
step("tx-delete-revert", post("/api/transactions/delete", {"id": ids[2], "apply_to_holdings": True}))
step("tx-list", get(f"/api/transactions?account_id={acct}"))
step("cash-add", post("/api/cash-flows", {"account_id": acct, "flow_date": D(-6), "amount": 150, "currency": "KRW", "note": "골든 입금"}))
step("cash-add-out", post("/api/cash-flows", {"account_id": ACCOUNTS[-1]["id"], "flow_date": D(-5), "amount": -30, "note": "골든 출금"}))
step("cash-add-bad", post("/api/cash-flows", {"account_id": acct, "flow_date": "nope", "amount": "x"}))
def _last_flow():
    conn = sqlite3.connect(DB); i = conn.execute("SELECT MAX(id) FROM account_cash_flows").fetchone()[0]; conn.close(); return i
step("cash-delete", lambda: post("/api/cash-flows/delete", {"id": _last_flow()})())
step("cash-list", get("/api/cash-flows"))
step("perf-rebuild", post("/api/performance/rebuild", {"account_ids": [acct]}))
step("perf-rebuild-bad", post("/api/performance/rebuild", {"account_ids": "1"}))
step("group-create", post("/api/interest-watchlists/groups", {"name": "골든 그룹"}))
step("group-create-dup", post("/api/interest-watchlists/groups", {"name": "골든 그룹"}))
def _group_id(name):
    conn = sqlite3.connect(DB); row = conn.execute("SELECT id FROM interest_watchlist_groups WHERE name = ?", (name,)).fetchone(); conn.close(); return row[0] if row else None
step("group-rename", lambda: post("/api/interest-watchlists/groups/rename", {"group_id": _group_id("골든 그룹"), "name": "골든 묶음"})())
step("item-add", lambda: post("/api/interest-watchlists/items", {"group_id": _group_id("골든 묶음"), "ticker": "nvda"})())
step("item-add-2", lambda: post("/api/interest-watchlists/items", {"group_id": _group_id("골든 묶음"), "ticker": "005930.KS"})())
step("item-add-dup", lambda: post("/api/interest-watchlists/items", {"group_id": _group_id("골든 묶음"), "ticker": "NVDA"})())
step("item-add-unknown", lambda: post("/api/interest-watchlists/items", {"group_id": _group_id("골든 묶음"), "ticker": "NOPE123"})())
step("favorite-on", post("/api/interest-watchlists/favorite", {"ticker": "KO", "favorite": True}))
step("favorite-off", post("/api/interest-watchlists/favorite", {"ticker": "KO", "favorite": False}))
step("group-reorder", lambda: post("/api/interest-watchlists/groups/reorder", {"group_ids": [g["id"] for g in reversed(GROUPS)] + [_group_id("골든 묶음")]})())
step("item-delete", lambda: post("/api/interest-watchlists/items/delete", {"group_id": _group_id("골든 묶음"), "ticker": "NVDA"})())
step("group-delete", lambda: post("/api/interest-watchlists/groups/delete", {"group_id": _group_id("골든 묶음")})())
step("group-delete-fixed", post("/api/interest-watchlists/groups/delete", {"group_id": GROUPS[0]["id"] if GROUPS else 1}))
step("watchlists", get("/api/interest-watchlists"))
step("tags-set", post("/api/tags", {"ticker": "NVDA", "tags": ["#골든", "반도체", " GPU "]}))
step("tags-set-many", post("/api/tags", {"ticker": "KO", "tags": [f"t{i}" for i in range(14)] + ["가" * 30]}))
step("tags-clear", post("/api/tags", {"ticker": "NVDA", "tags": []}))
step("tags", get("/api/tags"))
step("display-name", post("/api/tickers/display-name", {"ticker": "NVDA", "display_name": "엔비디아 골든"}))
step("display-name-clear", post("/api/tickers/display-name", {"ticker": "NVDA", "display_name": ""}))
step("unregister-check-held", post("/api/watchlist/delete", {"ticker": hold["ticker"], "check": True}))
step("unregister-check-index", post("/api/watchlist/delete", {"ticker": "SP500", "check": True}))
_free = next((t for t in STOCK_TICKERS if t.upper() not in _GROUPED and t.upper() not in _TRADED), STOCK_TICKERS[-1])
step("unregister-check-free", post("/api/watchlist/delete", {"ticker": _free, "check": True}))
step("unregister-free", post("/api/watchlist/delete", {"ticker": _free}))
step("portfolio-after", get("/api/portfolio?us_extended=1&compact=1"))
step("performance-after", get("/api/account-performance?detail=1&range=1y"))
step("dividends-after", get("/api/dividends"))
step("schedule-after", get("/api/schedule"))

with open(out_file, "w", encoding="utf-8") as f: json.dump(steps, f, ensure_ascii=False, indent=0)
print("steps", len(steps), "exc", sum(1 for s in steps if s["result"].startswith("EXC")))
