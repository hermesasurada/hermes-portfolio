from __future__ import annotations

from .dates import positive_float

import json
import random
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from .collectors import CollectedPrice, fetch_crypto_krw, fx_yahoo_symbol
from .constants import MARKET_INDEXES
from .db import (
    connect,
    ensure_live_quote_cache_table,
    ensure_quote_source_misses_table,
    ensure_quote_source_state_table,
)
from .market_calendar import korea_equity_calendar_day
from .paths import KST
from .price_store import load_watch
from .tickers import kr_ticker_code, normalize_yfinance_symbol, ticker_currency
from .us_live_quotes import yahoo_quote_batch

YAHOO_BATCH_SIZE = 120
# 대기 시간은 실패 성격으로 나눈다(2026-12-13). 차단(403·418·429)만 5분~1시간으로 길게 물러나고,
# 그 밖의 일시 오류(DNS·타임아웃·5xx·null 응답)는 첫 실패 뒤 다음 분 실행이 바로 다시 묻고 최대 5분만 쉰다.
# 예전엔 모든 실패가 60초→1시간으로 배로 늘어, 몇 분짜리 장애 뒤에도 복구가 최대 19분 늦었다(2026-12-10).
RATE_LIMIT_STATUSES = (403, 418, 429)
RATE_LIMIT_BACKOFF_MIN_SECONDS = 5 * 60
BACKOFF_MAX_SECONDS = 60 * 60
TRANSIENT_BACKOFF_FIRST_SECONDS = 30
TRANSIENT_BACKOFF_MAX_SECONDS = 5 * 60
# 한 실행에서 묶음이 연달아 이만큼 실패하면 네트워크 장애로 보고 남은 묶음은 묻지 않는다(묶음마다 8초 타임아웃).
YAHOO_CHUNK_ABORT_AFTER = 2
# 코인 시세도 연달아 이만큼 연결에 실패하면 남은 종목은 묻지 않는다. 2026-12-21 새벽 외부 연결이 끊겼을 때 다섯 종목을
# 차례로 기다리느라 실행 하나가 5분씩 걸렸고(그동안 매분 실행은 잠금에 걸려 건너뜀), 55분 동안 12번 연속 그랬다.
# 세는 것은 답이 없는 실패(시간 초과·연결 불가)뿐이다 — 서버가 답한 오류(없는 종목 404, 요청 제한 429)는 곧바로 돌아오고
# 그 종목만의 일이라, 세면 멀쩡한 뒤 종목까지 건너뛴다.
CRYPTO_ABORT_AFTER = 2
SOURCE_MISS_KEEP_DAYS = 14
# 이번 실행에서 통째로 또는 일부 묶음이 실패한 소스. collect_snapshots가 비우고, collect_quotes가 종료 코드에 쓴다.
_SOURCE_FAILURES: list[str] = []
NAVER_HEADERS = {
    "Accept": "*/*",
    "Referer": "https://finance.naver.com/",
    "User-Agent": "Mozilla/5.0",
}


def chunks(items: list[str], size: int) -> list[list[str]]:
    return [items[index:index + size] for index in range(0, len(items), size)]


def source_ready(source: str) -> tuple[bool, int]:
    now = time.time()
    with connect() as conn:
        ensure_quote_source_state_table(conn)
        row = conn.execute(
            "SELECT blocked_until FROM quote_source_state WHERE source = ?",
            (source,),
        ).fetchone()
    blocked_until = float(row["blocked_until"] or 0) if row else 0
    return blocked_until <= now, max(0, round(blocked_until - now))


def record_source_success(source: str) -> None:
    with connect() as conn:
        ensure_quote_source_state_table(conn)
        conn.execute(
            """
            INSERT INTO quote_source_state
              (source, failure_count, blocked_until, last_error, updated_at)
            VALUES (?, 0, NULL, NULL, ?)
            ON CONFLICT(source) DO UPDATE SET
              failure_count = 0,
              blocked_until = NULL,
              last_error = NULL,
              updated_at = excluded.updated_at
            """,
            (source, datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()


def source_failures() -> list[str]:
    """직전 collect_snapshots 실행에서 실패한 소스 설명(없으면 빈 목록)."""
    return list(_SOURCE_FAILURES)


def backoff_seconds(failure_count: int, status: object = None) -> int:
    """연속 실패 횟수 → 다음 시도까지 쉴 시간(지터 제외)."""
    step = 60 * (2 ** min(max(failure_count, 1) - 1, 6))
    if status in RATE_LIMIT_STATUSES:
        return min(BACKOFF_MAX_SECONDS, max(RATE_LIMIT_BACKOFF_MIN_SECONDS, step))
    if failure_count <= 1:
        return TRANSIENT_BACKOFF_FIRST_SECONDS
    return min(TRANSIENT_BACKOFF_MAX_SECONDS, step)


def record_source_miss(source: str, error: object) -> None:
    """수집을 못 한 실행을 시간대별로 센다 — 08:45 점검이 '하루에 몇 분이나 못 받았나'를 읽는다.
    성공 실행이 실패 흔적(quote_source_state)을 지우므로 따로 남긴다. 기록 실패가 수집을 막지 않는다."""
    try:
        now = datetime.now(KST)
        with connect() as conn:
            ensure_quote_source_misses_table(conn)
            conn.execute(
                """
                INSERT INTO quote_source_misses (source, hour, misses, last_error)
                VALUES (?, ?, 1, ?)
                ON CONFLICT(source, hour) DO UPDATE SET
                  misses = misses + 1,
                  last_error = excluded.last_error
                """,
                (source, now.strftime("%Y-%m-%d %H"), str(error)[:300]),
            )
            conn.execute(
                "DELETE FROM quote_source_misses WHERE hour < ?",
                ((now - timedelta(days=SOURCE_MISS_KEEP_DAYS)).strftime("%Y-%m-%d %H"),),
            )
            conn.commit()
    except Exception as exc:
        print(f"  x source miss log skipped: {exc}")


def _backoff_reason(source: str, wait_seconds: int) -> str:
    """쉬는 중인 실행의 실패 설명 — 물러나게 만든 원래 오류를 함께 적는다."""
    try:
        with connect() as conn:
            row = conn.execute("SELECT last_error FROM quote_source_state WHERE source = ?", (source,)).fetchone()
        cause = str(row["last_error"] or "") if row else ""
    except Exception:
        cause = ""
    return f"backoff active ({wait_seconds}s remaining)" + (f" after: {cause}" if cause else "")


def _source_failed(source: str, error: object) -> None:
    _SOURCE_FAILURES.append(f"{source}: {str(error)[:160]}")
    record_source_miss(source, error)


def record_source_failure(source: str, error: Exception) -> int:
    with connect() as conn:
        ensure_quote_source_state_table(conn)
        row = conn.execute(
            "SELECT failure_count FROM quote_source_state WHERE source = ?",
            (source,),
        ).fetchone()
        failure_count = int(row["failure_count"] or 0) + 1 if row else 1
        delay = backoff_seconds(failure_count, getattr(error, "code", None))
        delay += random.randint(0, min(30, max(1, delay // 10)))
        conn.execute(
            """
            INSERT INTO quote_source_state
              (source, failure_count, blocked_until, last_error, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source) DO UPDATE SET
              failure_count = excluded.failure_count,
              blocked_until = excluded.blocked_until,
              last_error = excluded.last_error,
              updated_at = excluded.updated_at
            """,
            (
                source,
                failure_count,
                time.time() + delay,
                str(error)[:500],
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()
    return delay


def save_live_quote_rows(rows: dict[str, dict]) -> None:
    if not rows:
        return
    fetched_ts = time.time()
    with connect() as conn:
        ensure_live_quote_cache_table(conn)
        conn.executemany(
            """
            INSERT INTO ticker_live_quotes (ticker, fetched_ts, payload_json)
            VALUES (?, ?, ?)
            ON CONFLICT(ticker) DO UPDATE SET
              fetched_ts = excluded.fetched_ts,
              payload_json = excluded.payload_json
            """,
            [
                (symbol.upper(), fetched_ts, json.dumps(payload, ensure_ascii=False))
                for symbol, payload in rows.items()
            ],
        )
        conn.commit()


def quote_date(row: dict) -> str:
    timestamp = row.get("regularMarketTime")
    if timestamp:
        return datetime.fromtimestamp(float(timestamp), timezone.utc).strftime("%Y-%m-%d")
    return datetime.now(KST).strftime("%Y-%m-%d")


def candle_row(date_text: str, close: float, ohlc: dict, scale: float = 1.0) -> dict | tuple:
    """진행 중인 세션도 캔들로 남기기 위한 일봉 행.

    시세 응답(야후 quote·네이버 폴링)은 그날의 시·고·저를 함께 준다. 종가만
    저장하면 장중 내내 그 종목의 오늘 봉이 캔들 차트에서 빠진다. 세 값이 다
    있을 때만 OHLC 행을 만들고, 하나라도 없으면 종가 행으로 물러난다 —
    가짜 시·고·저는 만들지 않는다(daily_prices upsert의 COALESCE 규약과 동일).
    """
    open_value = positive_float(ohlc.get("open"))
    high = positive_float(ohlc.get("high"))
    low = positive_float(ohlc.get("low"))
    if open_value is None or high is None or low is None:
        return (date_text, close)
    row = {
        "date": date_text,
        "open": open_value * scale,
        "high": high * scale,
        "low": low * scale,
        "close": close,
    }
    volume = positive_float(ohlc.get("volume"))
    if volume is not None:
        row["volume"] = volume
    return row


def kr_market_date(timestamp_ms: float | int | None) -> str:
    """네이버 시세를 기록할 거래일.

    휴장일에도 시세 API는 직전 종가를 그대로 돌려준다. 주말만 되감고 공휴일을
    넘기면 그날짜로 '거래일 아닌 행'이 생겨(직전 종가 복사·시고저 없음) 캔들이
    빠지고 지표 창까지 하루씩 밀린다(실측: 2026-08-17 광복절 대체휴일 96종목).
    """
    observed = datetime.fromtimestamp(float(timestamp_ms or time.time() * 1000) / 1000, KST)
    market_date = observed.date()
    if observed.weekday() >= 5 or observed.hour < 9:
        market_date -= timedelta(days=1)
    while korea_equity_calendar_day(market_date)["status"] != "open":
        market_date -= timedelta(days=1)
    return market_date.isoformat()


def previous_session_opens(pairs: list[tuple[str, str]]) -> dict[str, float]:
    """(티커, 오늘 날짜) → 그 날짜 직전 거래일의 시가. 시가가 그대로 복사돼 온 시세를 가려내는 데 쓴다."""
    if not pairs:
        return {}
    opens: dict[str, float] = {}
    with connect() as conn:
        for ticker, day in pairs:
            row = conn.execute(
                "SELECT open FROM daily_prices WHERE ticker = ? AND date < ? AND open IS NOT NULL "
                "ORDER BY date DESC LIMIT 1",
                (ticker, day),
            ).fetchone()
            if row and row["open"] is not None:
                opens[ticker] = float(row["open"])
    return opens


def stale_session_open(ohlc: dict, previous_open: float | None) -> bool:
    """야후 시세의 '오늘 시가'가 아직 지난 거래일 시가 그대로인가.

    장 시작 후 약 15분 동안 NYSE 종목(DE·CAT·XOM·BX·C …)은 regularMarketOpen이 직전 거래일 시가를
    그대로 준다(2026-10-12 실측: DE 651.87 = 10/9 시가, 같은 응답의 오늘 고가 628.28보다도 높다).
    그 값으로 캔들을 만들면 오늘 봉이 어제 시가에서 시작하는 긴 음봉·양봉이 된다. 시가가 직전 시가와
    같거나(소수 넷째 자리까지) 오늘 고가·저가 범위를 벗어나면 믿지 않는다 — 그동안은 종가만 기록하고,
    야후가 시가를 바로잡으면 다음 수집이 COALESCE로 채운다.
    """
    open_value = positive_float(ohlc.get("open"))
    if open_value is None:
        return False
    if previous_open is not None and abs(open_value - previous_open) < 1e-4:
        return True
    high = positive_float(ohlc.get("high"))
    low = positive_float(ohlc.get("low"))
    if high is not None and low is not None and not (low * 0.9999 <= open_value <= high * 1.0001):
        return True
    return False


def _yahoo_requests(watch: dict[str, list[str]]) -> dict[str, tuple[str, str]]:
    """야후 심볼 → (우리 티커, 통화). 해외 종목·환율·지수(코스피는 네이버가 맡는다)."""
    requests: dict[str, tuple[str, str]] = {}
    for ticker in watch.get("overseas", []):
        symbol = normalize_yfinance_symbol(ticker) or ticker
        requests[symbol.upper()] = (ticker, ticker_currency(ticker))
    for ticker in watch.get("fx", []):
        symbol = fx_yahoo_symbol(ticker)
        requests[symbol.upper()] = (ticker, "FX")
    for ticker in watch.get("index", []):
        if ticker == "KOSPI":
            continue
        meta = MARKET_INDEXES.get(ticker)
        if meta:
            requests[str(meta["symbol"]).upper()] = (ticker, str(meta["currency"]))
    return requests


def _yahoo_quote_rows(symbols: list[str]) -> dict[str, dict] | None:
    """묶음(120종목)마다 따로 받은 시세 행. 전부 실패하면 물러날 시간을 기록하고 None.

    한 묶음이 실패해도 받은 묶음은 저장한다 — 예전엔 다섯 묶음 중 하나만 터져도 전부 버리고 전 종목을
    누락으로 돌렸다(2026-11-29 이후 '전 종목 누락' 50회)."""
    rows: dict[str, dict] = {}
    batches = chunks(symbols, YAHOO_BATCH_SIZE)
    chunk_errors: list[tuple[int, Exception]] = []
    succeeded = 0
    failed_in_row = 0
    for index, batch in enumerate(batches):
        if failed_in_row >= YAHOO_CHUNK_ABORT_AFTER:
            break
        try:
            rows.update(yahoo_quote_batch(batch))
            succeeded += 1
            failed_in_row = 0
        except Exception as exc:
            chunk_errors.append((index, exc))
            failed_in_row += 1
    if chunk_errors and not succeeded:
        last_error = chunk_errors[-1][1]
        try:
            delay = record_source_failure("yahoo", last_error)
        except Exception:
            delay = 60
        print(f"  x yahoo batch: {last_error} (backoff {delay}s)")
        _source_failed("yahoo", last_error)
        return None
    try:
        record_source_success("yahoo")
    except Exception as exc:
        print(f"  x Yahoo source state write skipped: {exc}")
    if chunk_errors:
        # 일부만 실패: 물러나지 않고 다음 분 실행이 다시 받는다. 실패한 묶음의 종목은 호출한 쪽에서 누락으로 잡힌다.
        for index, exc in chunk_errors:
            print(f"  x yahoo chunk {index + 1}/{len(batches)}: {exc}")
        _source_failed("yahoo", f"{len(batches) - succeeded}/{len(batches)} chunks failed: {chunk_errors[-1][1]}")
    return rows


def _yahoo_collected(requests: dict[str, tuple[str, str]], rows: dict[str, dict]) -> tuple[list[CollectedPrice], list[str]]:
    """시세 행 → 저장할 일봉(받은 것)과 누락 티커."""
    fetched: list[CollectedPrice] = []
    missing: list[str] = []
    quoted = [
        (ticker, quote_date(rows[symbol]))
        for symbol, (ticker, _currency) in requests.items()
        if rows.get(symbol, {}).get("regularMarketPrice") not in (None, 0)
    ]
    try:
        previous_opens = previous_session_opens(quoted)
    except Exception as exc:   # 비교값을 못 읽어도 수집은 계속한다 — 범위 검사만 남는다
        print(f"  x previous opens skipped: {exc}")
        previous_opens = {}
    for symbol, (ticker, currency) in requests.items():
        row = rows.get(symbol, {})
        price = row.get("regularMarketPrice")
        if price in (None, 0):
            missing.append(ticker)
            continue
        date_text = quote_date(row)
        ohlc = {
            "open": row.get("regularMarketOpen"),
            "high": row.get("regularMarketDayHigh"),
            "low": row.get("regularMarketDayLow"),
            "volume": row.get("regularMarketVolume"),
        }
        if stale_session_open(ohlc, previous_opens.get(ticker)):
            ohlc["open"] = None   # → 종가만 기록(candle_row가 종가 행으로 물러난다)
        fetched.append(
            CollectedPrice(
                ticker=ticker,
                price=float(price),
                currency=currency,
                source="yf-batch",
                price_date=date_text,
                recent=[candle_row(date_text, float(price), ohlc)],
            )
        )
    return fetched, missing


def fetch_yahoo_snapshots(watch: dict[str, list[str]]) -> tuple[list[CollectedPrice], list[str]]:
    requests = _yahoo_requests(watch)
    if not requests:
        return [], []

    ready, wait_seconds = source_ready("yahoo")
    if not ready:
        print(f"  - yahoo backoff active ({wait_seconds}s remaining)")
        _source_failed("yahoo", _backoff_reason("yahoo", wait_seconds))
        return [], [ticker for ticker, _ in requests.values()]

    rows = _yahoo_quote_rows(list(requests))
    if rows is None:
        return [], [ticker for ticker, _ in requests.values()]
    try:
        save_live_quote_rows(rows)
    except Exception as exc:
        print(f"  x shared Yahoo cache write skipped: {exc}")
    return _yahoo_collected(requests, rows)


def naver_realtime(query: str) -> dict:
    url = f"https://polling.finance.naver.com/api/realtime?query={quote(query, safe=':,')}"
    request = urllib.request.Request(url, headers=NAVER_HEADERS)
    with urllib.request.urlopen(request, timeout=10) as response:
        raw = response.read()
        charset = response.headers.get_content_charset()
        if charset:
            return json.loads(raw.decode(charset))
        try:
            return json.loads(raw.decode("utf-8"))
        except UnicodeDecodeError:
            return json.loads(raw.decode("cp949"))


def _naver_rows(query: str) -> tuple[str, list[dict]]:
    """네이버 폴링 응답의 (기록할 거래일, 시세 행들)."""
    result = naver_realtime(query).get("result") or {}
    return kr_market_date(result.get("time")), [
        row for area in result.get("areas") or [] for row in area.get("datas") or []
    ]


def _naver_stock_snapshots(ticker_by_code: dict[str, str], in_session: bool) -> list[CollectedPrice]:
    date_text, rows = _naver_rows(f"SERVICE_ITEM:{','.join(ticker_by_code)}")
    fetched: list[CollectedPrice] = []
    for row in rows:
        ticker = ticker_by_code.get(str(row.get("cd") or ""))
        price = row.get("nv")
        if not ticker or price in (None, 0):
            continue
        fetched.append(
            CollectedPrice(
                ticker,
                float(price),
                "KRW",
                "naver-realtime",
                date_text,
                [candle_row(date_text, float(price), {
                    "open": row.get("ov"),
                    "high": row.get("hv"),
                    "low": row.get("lv"),
                    "volume": row.get("aq"),
                })] if in_session else [],
            )
        )
    return fetched


def _naver_kospi_snapshots() -> list[CollectedPrice]:
    date_text, rows = _naver_rows("SERVICE_INDEX:KOSPI")
    fetched: list[CollectedPrice] = []
    for row in rows:
        if row.get("cd") != "KOSPI" or row.get("nv") in (None, 0):
            continue
        price = float(row["nv"]) / 100
        fetched.append(
            CollectedPrice(
                "KOSPI", price, "KRW", "naver-index", date_text,
                # 지수는 폴링 응답이 100배 정수 — 시·고·저도 같은 배율.
                [candle_row(date_text, price, {
                    "open": row.get("ov"),
                    "high": row.get("hv"),
                    "low": row.get("lv"),
                }, scale=0.01)],
            )
        )
    return fetched


def fetch_naver_snapshots(watch: dict[str, list[str]]) -> tuple[list[CollectedPrice], list[str]]:
    now_kst = datetime.now(KST)
    # 평일 09시 이전(개장 전)에는 기록하지 않는다. 이 시간의 값은 kr_market_date가 '전 거래일'로
    # 되감아 저장하는데, 코스피는 08~09시에 네이버가 개장 전 예상지수를 줘서 매일 아침 전날 종가를
    # 다음 날 예상 시가로 덮어썼다(2026-09-18·21·22 행, 2026-09-28 확인). 개장 전엔 새 체결이 없으니
    # 전날 종가는 이미 DB에 있고 잃는 것이 없다. NXT 프리마켓 표시는 kr_live_quotes가 따로 맡는다.
    if now_kst.weekday() < 5 and now_kst.hour < 9:
        return [], []
    # 16시부터는 애프터마켓(2026-09-14 개장) 가격이 와서 정규장 종가를 덮는다. 휴장일에도 마지막 저녁 가격이 와서 직전
    # 거래일 종가를 덮는다. 그때는 받기만 하고(소스 점검·실행 기록 유지) 일봉 행은 남기지 않는다. 15:30~15:59에 받은 값이
    # 정규장 종가이고, 놓치면 20시 일배치가 분봉에서 다시 받는다(kr_raw_prices). 저녁 가격 표시는 kr_live_quotes가 맡는다.
    in_session = korea_equity_calendar_day(now_kst.date())["status"] == "open" and now_kst.hour < 16
    ticker_by_code = {kr_ticker_code(ticker): ticker for ticker in watch.get("kr", [])}
    wants_kospi = (
        "KOSPI" in watch.get("index", [])
        and now_kst.weekday() < 5
        and 9 <= now_kst.hour <= 18
    )
    if not ticker_by_code and not wants_kospi:
        return [], []
    wanted = [*ticker_by_code.values(), *(["KOSPI"] if wants_kospi else [])]

    ready, wait_seconds = source_ready("naver-realtime")
    if not ready:
        print(f"  - naver backoff active ({wait_seconds}s remaining)")
        _source_failed("naver-realtime", _backoff_reason("naver-realtime", wait_seconds))
        return [], wanted

    fetched: list[CollectedPrice] = []
    try:
        if ticker_by_code:
            fetched.extend(_naver_stock_snapshots(ticker_by_code, in_session))
        if wants_kospi:
            fetched.extend(_naver_kospi_snapshots())
    except Exception as exc:
        try:
            delay = record_source_failure("naver-realtime", exc)
        except Exception:
            delay = 60
        print(f"  x naver batch: {exc} (backoff {delay}s)")
        _source_failed("naver-realtime", exc)
        return [], wanted
    try:
        record_source_success("naver-realtime")
    except Exception as exc:
        print(f"  x Naver source state write skipped: {exc}")
    return fetched, sorted(set(wanted) - {item.ticker for item in fetched})


def collect_snapshots(categories: list[str], tickers: list[str] | None = None) -> tuple[list[CollectedPrice], list[str]]:
    watch = load_watch(categories=categories, tickers=tickers)
    fetched: list[CollectedPrice] = []
    errors: list[str] = []
    _SOURCE_FAILURES.clear()

    yahoo_rows, yahoo_errors = fetch_yahoo_snapshots(watch)
    fetched.extend(yahoo_rows)
    errors.extend(yahoo_errors)

    naver_rows, naver_errors = fetch_naver_snapshots(watch)
    fetched.extend(naver_rows)
    errors.extend(naver_errors)

    crypto_tickers = watch.get("crypto", [])
    failed_in_row = 0
    for index, ticker in enumerate(crypto_tickers):
        if failed_in_row >= CRYPTO_ABORT_AFTER:
            skipped = crypto_tickers[index:]
            print(f"  x crypto: {failed_in_row} failures in a row, skipped {len(skipped)} tickers this run")
            errors.extend(skipped)
            break
        try:
            crypto = fetch_crypto_krw(ticker)
        except urllib.error.HTTPError as exc:   # URLError의 하위 — 먼저 받는다
            print(f"  x {ticker}: {exc}")
            errors.append(ticker)
            failed_in_row = 0
        except (urllib.error.URLError, TimeoutError) as exc:
            print(f"  x {ticker}: {exc}")
            errors.append(ticker)
            failed_in_row += 1
        else:
            failed_in_row = 0
            if crypto:
                fetched.append(crypto)
            else:
                errors.append(ticker)
    return fetched, sorted(set(errors))
