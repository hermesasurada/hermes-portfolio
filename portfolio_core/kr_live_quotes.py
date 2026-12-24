"""NXT(넥스트레이드) 시세 — 한국 개별주의 프리·애프터마켓 연장가격.

KRX 정규장(09:00~15:30) 밖에서도 NXT는 08:00~08:50(프리)·15:30~20:00(애프터)에
거래된다. 미국 연장가격과 같은 필드(extended_price/extended_base_price/...)로
채워 화면 코드를 그대로 쓴다.

제약(2026-08 실측):
- NXT는 ETF를 취급하지 않는다. 우선주·일부 중소형주도 미상장(HTTP 404).
  개별주 커버리지는 약 93%.
- 전용 배치 API가 없다. 폴링 API(SERVICE_ITEM)는 codeType=NXT를 무시하고
  KRX를 돌려주므로 종목별 호출을 병렬로 묶는다(45종목 0.3초 실측).
- NXT 메인마켓(09:00~15:20)은 KRX와 '병행' 거래라 연장이 아니다 — 그 시간대는
  연장으로 취급하지 않는다.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from .extended_quote_store import restore_extended_quotes, save_extended_quotes
from .market_calendar import korea_equity_calendar_day
from .paths import KST
from .single_flight import SingleFlight
from .tickers import asset_class, is_korean_stock_ticker, kr_ticker_code

NXT_DETAIL_URL = "https://stock.naver.com/api/domestic/detail/{code}/detail?codeType=NXT"
NXT_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://m.stock.naver.com/"}
NXT_TIMEOUT = 8
NXT_MAX_WORKERS = 8
NXT_CACHE_SECONDS = 30
# 이 시간 안의 묵은 값은 바로 쓰고 갱신은 백그라운드로(us_live_quotes와 같은 방식).
NXT_MAX_STALE_SECONDS = 300
# 캐시가 없거나 너무 묵었을 때 웹 요청이 기다리는 최대 시간(평소 0.3초). 넘기면 뒤에서 계속 받고
# 요청은 저장된 직전 연장가(restore_extended_quotes)로 답한다 — us_live_quotes와 같은 원칙.
NXT_WAIT_SECONDS = 3.0
# 404가 아닌 실패(타임아웃·DNS·5xx)는 이 시간 동안 그 종목을 다시 묻지 않는다.
NXT_FAILURE_COOLDOWN_SECONDS = 120

# 세션 경계(KST 분). 프리·애프터만 '연장'이고 메인은 KRX와 병행이라 제외한다.
NXT_PRE_OPEN = 8 * 60
NXT_PRE_CLOSE = 8 * 60 + 50
NXT_AFTER_OPEN = 15 * 60 + 30
NXT_AFTER_CLOSE = 20 * 60

# 미상장(404) 종목은 되묻지 않는다. 상장 종목 편입은 드물어 프로세스 수명 캐시로 충분.
_UNLISTED: set[str] = set()
_FAILED_UNTIL: dict[str, float] = {}
_QUOTE_CACHE: dict[str, tuple[float, dict]] = {}
NXT_REFRESH = SingleFlight("kr-nxt")
_CACHE_LOCK = threading.Lock()


def nxt_session_state(now: datetime | None = None) -> dict:
    """NXT 연장 세션 상태. 주말·한국 공휴일은 닫힘."""
    current = now.astimezone(KST) if now else datetime.now(KST)
    minutes = current.hour * 60 + current.minute
    calendar = korea_equity_calendar_day(current.date())
    open_day = calendar["status"] != "closed"
    phase = "closed"
    if open_day:
        if NXT_PRE_OPEN <= minutes < NXT_PRE_CLOSE:
            phase = "pre"
        elif NXT_AFTER_OPEN <= minutes < NXT_AFTER_CLOSE:
            phase = "after"
        elif NXT_PRE_CLOSE <= minutes < NXT_AFTER_OPEN:
            phase = "main"   # KRX 정규장과 병행 — 연장 아님
    return {
        "market": "NXT",
        "phase": phase,
        "is_extended": phase in {"pre", "after"},
        "label": {"pre": "프리마켓", "after": "애프터마켓", "main": "정규장", "closed": "장 마감"}[phase],
        "closed_reason": calendar["reason"] if not open_day else None,
    }


def _fetch_one(code: str) -> dict | None:
    request = urllib.request.Request(NXT_DETAIL_URL.format(code=code), headers=NXT_HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=NXT_TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            _UNLISTED.add(code)   # NXT 미상장 — ETF·우선주·일부 중소형주
        else:
            print(f"[nxt] {code} http {exc.code}")
            _FAILED_UNTIL[code] = datetime.now().timestamp() + NXT_FAILURE_COOLDOWN_SECONDS
        return None
    except Exception as exc:
        print(f"[nxt] {code} failed: {type(exc).__name__}")
        _FAILED_UNTIL[code] = datetime.now().timestamp() + NXT_FAILURE_COOLDOWN_SECONDS
        return None


def _number(value) -> float | None:
    if value is None:
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _fetch_nxt_now(targets: list[tuple[str, str]], now_ts: float) -> dict[str, dict]:
    """(ticker, code) 목록을 지금 받아 캐시에 넣는다."""
    result: dict[str, dict] = {}
    if not targets:
        return result
    with ThreadPoolExecutor(max_workers=min(NXT_MAX_WORKERS, len(targets))) as pool:
        payloads = list(pool.map(lambda item: _fetch_one(item[1]), targets))
    for (ticker, _code), payload in zip(targets, payloads):
        if not payload:
            continue
        price = _number(payload.get("nowPrice"))
        if not price:
            continue
        # 체결시각이 오늘(KST)이 아니면 묵은 값이다. 공휴일 달력이 틀리거나
        # 거래정지 종목이어도 옛 가격이 연장가로 새어나가지 않게 막는다.
        trade_time = str(payload.get("tradeTime") or "")
        if len(trade_time) >= 8 and trade_time[:8] != datetime.now(KST).strftime("%Y%m%d"):
            continue
        item = {
            "price": price,
            "market_state": payload.get("marketStatus"),
            "trade_time": payload.get("tradeTime"),
        }
        with _CACHE_LOCK:
            _QUOTE_CACHE[ticker] = (now_ts, item)
        result[ticker] = item
    return result


def fetch_nxt_quotes(
    tickers: list[str], now_ts: float | None = None, pending: list[str] | None = None,
) -> dict[str, dict]:
    """{ticker: {price, market_state, trade_time}} — 미상장·실패 종목은 빠진다.

    캐시가 만료돼도 NXT_MAX_STALE_SECONDS 안이면 그 값을 바로 쓰고 갱신은 백그라운드로 넘긴다
    (미국 시세와 같은 stale-while-revalidate). 30초마다 요청이 종목별 조회를 기다리지 않게.
    pending을 주면 fetch_us_live_quotes처럼 기다리지 않고 받는 중인 종목을 담는다."""
    now_ts = now_ts if now_ts is not None else datetime.now(KST).timestamp()
    targets: list[tuple[str, str]] = []
    refresh_later: list[tuple[str, str]] = []
    result: dict[str, dict] = {}
    seen_ts: dict[str, float] = {}
    for ticker in tickers:
        code = kr_ticker_code(ticker)
        if not code or code in _UNLISTED:
            continue
        with _CACHE_LOCK:
            cached = _QUOTE_CACHE.get(ticker)
        age = now_ts - cached[0] if cached else None
        if cached and age < NXT_CACHE_SECONDS:
            result[ticker] = cached[1]
        elif cached and age < NXT_MAX_STALE_SECONDS:
            result[ticker] = cached[1]
            refresh_later.append((ticker, code))
        elif _FAILED_UNTIL.get(code, 0) > now_ts:
            continue   # 방금 실패한 종목 — 직전 연장가 복원에 맡긴다
        else:
            if cached:
                seen_ts[ticker] = cached[0]
            targets.append((ticker, code))

    def work(items: list[tuple[str, str]]) -> None:
        _fetch_nxt_now(items, datetime.now(KST).timestamp())

    if refresh_later:
        NXT_REFRESH.run(refresh_later, work)
    if targets:
        NXT_REFRESH.run_and_wait(targets, work, NXT_WAIT_SECONDS if pending is None else 0)
        if pending is not None:
            pending.extend(target[0] for target in targets if NXT_REFRESH.in_flight(target))
        with _CACHE_LOCK:
            for ticker, _code in targets:
                cached = _QUOTE_CACHE.get(ticker)
                if cached and cached[0] > seen_ts.get(ticker, float("-inf")):
                    result[ticker] = cached[1]
    return result


def _nxt_candidate(ticker: str, name: str) -> bool:
    """NXT 대상 후보 — 한국 상장 '개별주'만(ETF는 NXT 미취급)."""
    return is_korean_stock_ticker(ticker) and asset_class(ticker, name or "") == "stock"


def apply_kr_live_prices(
    prices: dict[str, dict],
    ticker_rows: list[sqlite3.Row],
    include_extended: bool,
    now: datetime | None = None,
    pending: list[str] | None = None,
) -> dict:
    """KRX 종가 위에 NXT 연장가격을 얹는다. prices[ticker]를 제자리 갱신."""
    session = nxt_session_state(now)
    candidates = [
        row["ticker"] for row in ticker_rows
        if _nxt_candidate(row["ticker"], (row["name"] if "name" in row.keys() else "") or "")
    ]
    meta = {
        **session,
        # include_extended는 '잔고 반영' 여부일 뿐이다. 연장가 표시는 토글과
        # 무관하게 항상 채운다(미국이 '표시만' 모드로 동작하는 것과 동일).
        "include_extended": bool(include_extended and session["is_extended"]),
        "live_count": 0,
        "candidate_count": len(candidates),
    }
    if not candidates:
        return meta
    if not session["is_extended"]:
        # 세션 밖 — 마지막 연장가를 되살려 계속 보여준다(같은 거래일 한정).
        # 단 정규장(main) 중에는 제외: 실시간 KRX 시세가 이미 직전 프리마켓 값을
        # 대체했으므로 되살리면 지나간 값이 연장 열에 남는다.
        if session["phase"] != "main":
            meta["restored_count"] = restore_extended_quotes(prices, candidates)
        meta["applied_count"] = _apply_to_valuation(prices, candidates, include_extended)
        meta["include_extended"] = bool(include_extended and meta["applied_count"])
        return meta

    quotes = fetch_nxt_quotes(candidates, pending=pending)
    for ticker, quote in quotes.items():
        current = prices.get(ticker)
        # 기준가는 오늘 KRX 종가 — 미국판의 regularMarketPrice와 같은 역할
        base = current.get("price") if current else None
        base_price = _number(base)
        extended_price = _number(quote.get("price"))
        if not current or not base_price or not extended_price:
            continue
        change = extended_price - base_price
        current["extended_price"] = extended_price
        current["extended_base_price"] = base_price
        current["extended_change"] = change
        current["extended_change_pct"] = change / base_price * 100
        current["extended_source"] = f"nxt-{session['phase']}"
        current["extended_market_state"] = quote.get("market_state")
        meta["live_count"] += 1
    save_extended_quotes(prices, candidates)
    # 미상장·조회 실패 종목은 직전 세션 값이라도 유지한다.
    meta["restored_count"] = restore_extended_quotes(prices, candidates)
    meta["applied_count"] = _apply_to_valuation(prices, candidates, include_extended)
    meta["include_extended"] = bool(include_extended and meta["applied_count"])
    return meta


def _apply_to_valuation(prices: dict[str, dict], tickers: list[str], include_extended: bool) -> int:
    """토글이 켜져 있으면 평가액 계산 가격을 연장가로 바꾼다(미국 장외와 동일).

    등락 열이 정규장 기준을 유지하도록 regular_price/regular_previous_price에
    KRX 종가와 전일 종가를 남긴다 — price만 바꾸면 등락률까지 연장가 기준이 된다.
    """
    if not include_extended:
        return 0
    applied = 0
    for ticker in tickers:
        record = prices.get(ticker)
        if not record:
            continue
        extended_price = record.get("extended_price")
        base_price = record.get("extended_base_price")
        if extended_price is None or not base_price:
            continue
        record.setdefault("regular_price", base_price)
        record.setdefault("regular_previous_price", record.get("previous_price"))
        record["price"] = extended_price
        applied += 1
    return applied
