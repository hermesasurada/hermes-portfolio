from __future__ import annotations

import http.cookiejar
import json
import logging
import sqlite3
import threading
import urllib.error
import urllib.request
from datetime import datetime
from urllib.parse import quote

from .extended_quote_store import restore_extended_quotes, save_extended_quotes
from .db import connect
from .market_calendar import us_equity_market_status
from .single_flight import SingleFlight
from .paths import US_EASTERN
from .tickers import is_us_stock_ticker, ticker_currency, yahoo_price_divisor

# 배치 1회로 전 종목 시세를 받으므로(크럼 인증) 짧게 잡아도 외부 요청은 분당 1회 수준.
US_LIVE_CACHE_SECONDS = 60
SHARED_LIVE_CACHE_SECONDS = 90
# 캐시가 만료돼도 이 시간 안이면 그 값을 바로 쓰고 갱신은 백그라운드로 넘긴다(stale-while-revalidate).
# 예전엔 만료될 때마다 요청 안에서 Yahoo를 기다려 /api/portfolio가 ~1.1초 걸렸다(평소 30ms).
# 1분 자동 갱신이면 거의 매번 만료 상태였다. 이보다 오래 묵었으면 예전처럼 기다려 받는다.
US_LIVE_MAX_STALE_SECONDS = 600
# 캐시가 없거나 너무 묵었을 때도 웹 요청은 이만큼만 기다린다(평소 배치 ~1초). 넘기면 받는 일은 뒤에서
# 계속하고 요청은 캐시·DB 값으로 답한다. 2026-10-21 DNS 장애 때 요청 안에서 30초 타임아웃이 겹쳐
# /api/portfolio가 90~180초 걸렸다.
US_LIVE_WAIT_SECONDS = 3.0
# Yahoo 배치가 실패하면 이 시간 동안 외부 조회를 쉰다(장애 중 요청마다 다시 두드리지 않게).
US_LIVE_FAILURE_COOLDOWN_SECONDS = 120
# 배치도 yfinance도 시세를 못 준 종목은 이 시간 동안 yfinance를 다시 부르지 않는다.
US_LIVE_UNRESOLVED_SECONDS = 1800
# yfinance 폴백이 연달아 이만큼 예외를 내면 네트워크 장애로 보고 나머지를 건너뛴다.
US_LIVE_FALLBACK_MAX_ERRORS = 2
US_LIVE_REFRESH = SingleFlight("us-live")
US_LIVE_QUOTE_CACHE: dict[tuple[str, str], dict] = {}
US_LIVE_QUOTE_LOCK = threading.Lock()
US_LIVE_FALLBACK_IN_FLIGHT: set[tuple[str, str]] = set()
US_LIVE_UNRESOLVED_UNTIL: dict[tuple[str, str], float] = {}
_NETWORK_PAUSED_UNTIL = 0.0


def network_paused(now_ts: float | None = None) -> bool:
    return (now_ts if now_ts is not None else datetime.now().timestamp()) < _NETWORK_PAUSED_UNTIL


def pause_network(seconds: float = US_LIVE_FAILURE_COOLDOWN_SECONDS) -> None:
    global _NETWORK_PAUSED_UNTIL
    _NETWORK_PAUSED_UNTIL = max(_NETWORK_PAUSED_UNTIL, datetime.now().timestamp() + seconds)


def same_market_day(fetched_ts: float, now_ts: float) -> bool:
    """묵은 캐시를 오늘 시세로 내보내도 되는지 — 미국 동부 날짜가 같을 때만."""
    return datetime.fromtimestamp(fetched_ts, US_EASTERN).date() == datetime.fromtimestamp(now_ts, US_EASTERN).date()

# Yahoo 크럼+쿠키 세션 (yfinance 내부 방식). 발급 비용이 있으니 캐시·재사용.
YAHOO_CRUMB_LOCK = threading.Lock()
_YAHOO_OPENER: urllib.request.OpenerDirector | None = None
_YAHOO_CRUMB: str | None = None


def _build_yahoo_session() -> tuple[urllib.request.OpenerDirector, str]:
    """fc.yahoo.com에서 A1 쿠키를 받고 getcrumb로 크럼 토큰을 발급한다.
    v7/quote가 인증을 요구하도록 바뀐 뒤 배치를 되살리는 유일한 방법."""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [("User-Agent", "Mozilla/5.0")]
    try:  # 404를 내지만 Set-Cookie(A1/A3)는 응답 헤더에서 적재됨
        opener.open("https://fc.yahoo.com", timeout=8).read()
    except urllib.error.HTTPError:
        pass
    with opener.open("https://query1.finance.yahoo.com/v1/test/getcrumb", timeout=8) as resp:
        crumb = resp.read().decode("utf-8").strip()
    if not crumb or "<" in crumb:
        raise RuntimeError("failed to obtain Yahoo crumb")
    return opener, crumb


def _yahoo_session(force: bool = False) -> tuple[urllib.request.OpenerDirector, str]:
    global _YAHOO_OPENER, _YAHOO_CRUMB
    with YAHOO_CRUMB_LOCK:
        if force or _YAHOO_OPENER is None or not _YAHOO_CRUMB:
            _YAHOO_OPENER, _YAHOO_CRUMB = _build_yahoo_session()
        return _YAHOO_OPENER, _YAHOO_CRUMB


def us_market_status() -> dict:
    return us_equity_market_status()


YAHOO_BATCH_SIZE = 120


class YahooQuoteUnavailable(RuntimeError):
    """야후 시세 응답에 결과 목록이 없다(`quoteResponse.result`가 null이거나 응답 틀이 다름)."""


def _quote_results(payload: object) -> list | None:
    """시세 응답의 결과 목록. 목록이 아니면(null·틀 다름) None — 빈 목록 []은 '해당 종목 없음'으로 정상이다."""
    response = payload.get("quoteResponse") if isinstance(payload, dict) else None
    results = response.get("result") if isinstance(response, dict) else None
    return results if isinstance(results, list) else None


def _quote_error_text(payload: object) -> str:
    error = None
    if isinstance(payload, dict):
        for key in ("quoteResponse", "finance"):
            block = payload.get(key)
            if isinstance(block, dict) and block.get("error"):
                error = block["error"]
                break
    if isinstance(error, dict):
        detail = " ".join(str(error.get(key) or "") for key in ("code", "description")).strip()
    else:
        detail = str(error or "").strip()
    return f"Yahoo quote result is null{': ' + detail[:200] if detail else ''}"


QUOTE_PRICE_FIELDS = (
    "regularMarketPrice", "regularMarketPreviousClose", "regularMarketOpen", "regularMarketDayHigh",
    "regularMarketDayLow", "preMarketPrice", "postMarketPrice",
)


def in_major_unit(symbol: str, row: dict) -> dict:
    """펜스로 온 시세 행을 파운드로 바꾼다. 단위를 알 수 없으면 가격을 비워 '못 받은 종목'으로 만든다."""
    try:
        divisor = yahoo_price_divisor(symbol, row.get("currency"))
    except ValueError as exc:
        logging.warning("[yahoo] %s", exc)
        return {key: value for key, value in row.items() if key not in QUOTE_PRICE_FIELDS}
    if divisor == 1.0:
        return row
    scaled = {key: float(row[key]) / divisor for key in QUOTE_PRICE_FIELDS if row.get(key) is not None}
    return {**row, **scaled, "currency": "GBP"}


def _yahoo_quote_chunk(symbols: list[str], fields: str) -> dict[str, dict]:
    base = (
        "https://query1.finance.yahoo.com/v7/finance/quote"
        f"?symbols={quote(','.join(symbols))}&fields={quote(fields)}"
    )

    def _call(opener: urllib.request.OpenerDirector, crumb: str) -> dict:
        with opener.open(f"{base}&crumb={quote(crumb)}", timeout=8) as resp:
            return json.loads(resp.read().decode("utf-8"))

    opener, crumb = _yahoo_session()
    try:
        payload = _call(opener, crumb)
    except urllib.error.HTTPError as exc:
        if exc.code not in (401, 403):
            raise
        opener, crumb = _yahoo_session(force=True)  # 크럼 만료 → 1회만 재발급 후 재시도
        payload = _call(opener, crumb)
    results = _quote_results(payload)
    if results is None:
        # 야후가 200으로 `"result": null`을 줄 때가 있다(서버 쪽 일시 오류, 2026-12-08~10에 10회).
        # 예전엔 None을 그대로 돌다가 TypeError로 터졌다. 한 번만 바로 다시 묻고, 그래도 없으면 이름 붙은 오류로 올린다.
        payload = _call(opener, crumb)
        results = _quote_results(payload)
        if results is None:
            raise YahooQuoteUnavailable(_quote_error_text(payload))
    rows = {str(item.get("symbol", "")).upper(): item for item in results if isinstance(item, dict) and item.get("symbol")}
    return {symbol: in_major_unit(symbol, row) for symbol, row in rows.items()}


def yahoo_quote_batch(symbols: list[str], chunk_size: int = YAHOO_BATCH_SIZE) -> dict[str, dict]:
    if not symbols:
        return {}
    fields = ",".join(
        [
            "symbol",
            "currency",   # 런던의 펜스(GBp) 판별
            "marketState",
            "regularMarketPrice",
            "regularMarketPreviousClose",
            # 진행 중인 세션의 시·고·저 — 스냅샷 수집기가 당일 봉을 캔들로 저장하는 근거.
            "regularMarketOpen",
            "regularMarketDayHigh",
            "regularMarketDayLow",
            "regularMarketVolume",
            "preMarketPrice",
            "postMarketPrice",
            "regularMarketTime",
            "preMarketTime",
            "postMarketTime",
        ]
    )
    size = max(1, int(chunk_size or YAHOO_BATCH_SIZE))
    ordered = list(dict.fromkeys(symbols))
    merged: dict[str, dict] = {}
    for offset in range(0, len(ordered), size):
        merged.update(_yahoo_quote_chunk(ordered[offset : offset + size], fields))
    return merged


def extended_quote_pick(quote_row: dict) -> tuple[float | None, str | None]:
    market_state = str(quote_row.get("marketState") or "").upper()
    pre = quote_row.get("preMarketPrice")
    post = quote_row.get("postMarketPrice")
    if market_state == "PRE" and pre:
        return float(pre), "yf-pre"
    if market_state in {"POST", "POSTPOST"} and post:
        return float(post), "yf-after"
    if pre:
        return float(pre), "yf-pre"
    if post:
        return float(post), "yf-after"
    return None, None


def live_price_from_quote(quote_row: dict, include_extended: bool, regular_hours: bool) -> tuple[float | None, str | None]:
    if include_extended and not regular_hours:
        price, source = extended_quote_pick(quote_row)
        if price is not None:
            return price, source
    if quote_row.get("regularMarketPrice"):
        return float(quote_row["regularMarketPrice"]), "yf-live"
    return None, None


def extended_change_from_quote(quote_row: dict, regular_hours: bool) -> dict:
    if regular_hours:
        return {}
    extended_price, source = extended_quote_pick(quote_row)
    base_price = quote_row.get("regularMarketPrice") or quote_row.get("regularMarketPreviousClose")
    if extended_price is None or not base_price:
        return {}
    base_price = float(base_price)
    if base_price == 0:
        return {}
    change = extended_price - base_price
    return {
        "extended_price": extended_price,
        "extended_base_price": base_price,
        "extended_change": change,
        "extended_change_pct": change / base_price * 100,
        "extended_source": source,
    }


def regular_change_from_quote(quote_row: dict) -> dict:
    regular_price = quote_row.get("regularMarketPrice")
    previous_close = quote_row.get("regularMarketPreviousClose")
    if regular_price in (None, 0) or previous_close in (None, 0):
        return {}
    regular_price = float(regular_price)
    previous_close = float(previous_close)
    change = regular_price - previous_close
    return {
        "regular_price": regular_price,
        "regular_previous_price": previous_close,
        "regular_change": change,
        "regular_change_pct": change / previous_close * 100,
    }


def live_quote_item_from_row(
    quote_row: dict,
    include_extended: bool,
    regular_hours: bool,
    fetched_ts: float,
) -> dict | None:
    price, source = live_price_from_quote(quote_row, include_extended, regular_hours)
    if price is None:
        return None
    return {
        "price": price,
        "source": source or "yf-live",
        "market_state": quote_row.get("marketState"),
        "fetched_ts": fetched_ts,
        **regular_change_from_quote(quote_row),
        **extended_change_from_quote(quote_row, regular_hours),
    }


def cache_us_live_quote(symbol: str, mode: str, item: dict) -> None:
    with US_LIVE_QUOTE_LOCK:
        US_LIVE_QUOTE_CACHE[(symbol, mode)] = item


def load_shared_quote_rows(symbols: list[str], max_age_seconds: int = SHARED_LIVE_CACHE_SECONDS) -> dict[str, dict]:
    clean = sorted({symbol.upper() for symbol in symbols if symbol})
    if not clean:
        return {}
    placeholders = ",".join("?" for _ in clean)
    cutoff = datetime.now().timestamp() - max_age_seconds
    with connect() as conn:
        rows = conn.execute(
            f"""
            SELECT ticker, fetched_ts, payload_json
            FROM ticker_live_quotes
            WHERE ticker IN ({placeholders}) AND fetched_ts >= ?
            """,
            [*clean, cutoff],
        ).fetchall()
    result: dict[str, dict] = {}
    for row in rows:
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, json.JSONDecodeError):
            continue
        payload["_shared_fetched_ts"] = float(row["fetched_ts"])
        result[row["ticker"].upper()] = payload
    return result


def schedule_us_live_fallback(symbols: list[str], mode: str, include_extended: bool, regular_hours: bool) -> None:
    unique_symbols = sorted({symbol.upper() for symbol in symbols if symbol})
    if not unique_symbols:
        return
    todo: list[str] = []
    now_ts = datetime.now().timestamp()
    with US_LIVE_QUOTE_LOCK:
        for symbol in unique_symbols:
            key = (symbol, mode)
            if key in US_LIVE_FALLBACK_IN_FLIGHT or US_LIVE_UNRESOLVED_UNTIL.get(key, 0) > now_ts:
                continue
            US_LIVE_FALLBACK_IN_FLIGHT.add(key)
            todo.append(symbol)
    if not todo:
        return
    threading.Thread(
        target=fetch_us_live_fallback_worker,
        args=(todo, mode, include_extended, regular_hours),
        daemon=True,
    ).start()


def fetch_us_live_fallback_worker(symbols: list[str], mode: str, include_extended: bool, regular_hours: bool) -> None:
    updated = 0
    errors_in_row = 0
    try:
        import yfinance as yf

        for symbol in symbols:
            if errors_in_row >= US_LIVE_FALLBACK_MAX_ERRORS:
                # 종목마다 30초 DNS 타임아웃을 줄줄이 기다리지 않는다(2026-10-21 장애).
                pause_network()
                logging.warning("[us-live] yfinance fallback stopped after %d errors; skipped %d symbols",
                                errors_in_row, len(symbols) - symbols.index(symbol))
                break
            try:
                info = in_major_unit(symbol, yf.Ticker(symbol).info or {})
                errors_in_row = 0
                item = live_quote_item_from_row(info, include_extended, regular_hours, datetime.now().timestamp())
                if not item:
                    with US_LIVE_QUOTE_LOCK:
                        US_LIVE_UNRESOLVED_UNTIL[(symbol, mode)] = datetime.now().timestamp() + US_LIVE_UNRESOLVED_SECONDS
                    continue
                cache_us_live_quote(symbol, mode, item)
                updated += 1
            except Exception as exc:
                errors_in_row += 1
                logging.warning("[us-live] yfinance fallback failed for %s: %s", symbol, exc)
        logging.info("[us-live] yfinance fallback refreshed %d/%d symbols", updated, len(symbols))
    except Exception as exc:
        logging.warning("[us-live] yfinance fallback worker failed: %s", exc)
    finally:
        with US_LIVE_QUOTE_LOCK:
            for symbol in symbols:
                US_LIVE_FALLBACK_IN_FLIGHT.discard((symbol, mode))


def _fetch_us_live_quotes_now(
    symbols: list[str],
    include_extended: bool,
    regular_hours: bool,
) -> dict[str, dict]:
    """공유 DB 시세 → Yahoo 배치 → yfinance 폴백 순으로 지금 받아 캐시에 넣는다.
    백그라운드(SingleFlight)에서만 부른다 — 웹 요청 스레드가 외부 응답을 직접 기다리지 않게."""
    mode = "regular" if regular_hours else "extended"
    now_ts = datetime.now().timestamp()
    fresh: dict[str, dict] = {}
    missing = list(symbols)
    shared_rows = load_shared_quote_rows(missing)
    still_missing: list[str] = []
    for symbol in missing:
        quote_row = shared_rows.get(symbol.upper())
        if not quote_row:
            still_missing.append(symbol)
            continue
        item = live_quote_item_from_row(
            quote_row,
            include_extended,
            regular_hours,
            float(quote_row.get("_shared_fetched_ts") or now_ts),
        )
        if not item:
            still_missing.append(symbol)
            continue
        cache_us_live_quote(symbol, mode, item)
        fresh[symbol] = item
    missing = still_missing

    if missing and network_paused():
        return fresh   # 직전 배치 실패로 쉬는 중 — 공유 DB 값까지만
    if missing:
        try:
            quote_rows = yahoo_quote_batch(missing)
            unresolved: list[str] = []
            for symbol in missing:
                quote_row = quote_rows.get(symbol.upper(), {})
                item = live_quote_item_from_row(quote_row, include_extended, regular_hours, now_ts)
                if not item:
                    unresolved.append(symbol)
                    continue
                cache_us_live_quote(symbol, mode, item)
                fresh[symbol] = item
            schedule_us_live_fallback(unresolved, mode, include_extended, regular_hours)
        except Exception as exc:
            pause_network()
            logging.warning(
                "[us-live] batch quote failed for %d symbols; using cache/db prices, Yahoo paused %ds: %s",
                len(missing),
                US_LIVE_FAILURE_COOLDOWN_SECONDS,
                exc,
            )
            schedule_us_live_fallback(missing, mode, include_extended, regular_hours)
    return fresh


def fetch_us_live_quotes(
    symbols: list[str], include_extended: bool, regular_hours: bool, pending: list[str] | None = None,
) -> dict[str, dict]:
    """미국 시세 {종목: 값}. 캐시가 없거나 너무 묵은 종목은 US_LIVE_WAIT_SECONDS까지 기다려 받는다.
    pending을 주면 기다리지 않는다 — 지금 쓸 수 있는 값으로 답하고 아직 받는 중인 종목을 pending에 담는다."""
    mode = "regular" if regular_hours else "extended"
    now_ts = datetime.now().timestamp()
    fresh: dict[str, dict] = {}
    stale: dict[str, dict] = {}
    refresh_later: list[str] = []
    missing: list[str] = []
    with US_LIVE_QUOTE_LOCK:
        for symbol in symbols:
            cached = US_LIVE_QUOTE_CACHE.get((symbol, mode))
            age = now_ts - cached.get("fetched_ts", 0) if cached else None
            if cached and age < US_LIVE_CACHE_SECONDS:
                fresh[symbol] = cached
            elif cached and age < US_LIVE_MAX_STALE_SECONDS:
                # 조금 묵었다 — 지금은 이 값을 쓰고 갱신은 뒤에서(요청을 기다리게 하지 않는다).
                fresh[symbol] = cached
                refresh_later.append(symbol)
            else:
                if cached:
                    stale[symbol] = cached
                missing.append(symbol)

    def work(keys: list[tuple[str, str]]) -> None:
        _fetch_us_live_quotes_now([symbol for symbol, _ in keys], include_extended, regular_hours)

    if refresh_later:
        US_LIVE_REFRESH.run([(symbol, mode) for symbol in refresh_later], work)
    if missing:
        # 받는 일은 늘 백그라운드에서 한다. 요청은 US_LIVE_WAIT_SECONDS만 기다리고, 그 안에 못 받으면
        # 같은 미국 거래일의 묵은 캐시로 답한다(없으면 DB 종가 — apply_us_live_prices가 그대로 둔다).
        keys = [(symbol, mode) for symbol in missing]
        US_LIVE_REFRESH.run_and_wait(keys, work, US_LIVE_WAIT_SECONDS if pending is None else 0)
        if pending is not None:
            pending.extend(symbol for symbol, _ in keys if US_LIVE_REFRESH.in_flight((symbol, mode)))
        with US_LIVE_QUOTE_LOCK:
            for symbol in missing:
                cached = US_LIVE_QUOTE_CACHE.get((symbol, mode))
                if cached is None:
                    continue
                if cached is stale.get(symbol) and not same_market_day(cached.get("fetched_ts", 0), now_ts):
                    continue
                fresh[symbol] = cached
    return fresh


# 실시간 응답에서 일봉 기록(prices)으로 옮기는 정규장·장외 필드
LIVE_QUOTE_FIELDS = (
    "regular_price",
    "regular_previous_price",
    "regular_change",
    "regular_change_pct",
    "extended_price",
    "extended_base_price",
    "extended_change",
    "extended_change_pct",
    "extended_source",
)


def _merge_live_fields(prices: dict[str, dict], ticker: str, live: dict, market_today: str) -> dict | None:
    """실시간 응답의 정규장·장외 필드를 prices[ticker]에 옮긴다. DB에 가격이 없는 종목은 장외가가 있을 때만
    빈 기록을 새로 만든다. 돌려주는 값은 그 종목의 기록(없으면 None)."""
    current = prices.get(ticker)
    if current:
        for key in LIVE_QUOTE_FIELDS:
            if live.get(key) is not None:
                current[key] = live.get(key)
        if live.get("market_state") is not None:
            current["extended_market_state"] = live.get("market_state")
    elif live.get("extended_price") is not None:
        prices[ticker] = {
            "price": None,
            "date": market_today,
            "source": None,
            "market_state": live.get("market_state"),
            "previous_price": None,
            "previous_date": None,
            **{key: live.get(key) for key in LIVE_QUOTE_FIELDS},
            "extended_market_state": live.get("market_state"),
        }
        current = prices[ticker]
    return current


def _apply_live_price(prices: dict[str, dict], ticker: str, current: dict | None, live: dict, market_today: str) -> None:
    """실시간 가격을 현재가로 올리고, 그날 일봉이 없으면 DB 종가를 직전가로 내린다."""
    live_price = live["price"]
    if current:
        regular_close = current.get("price")
        regular_date = current.get("date")
        if regular_date == market_today and current.get("previous_price") is not None:
            previous_price = current.get("previous_price")
            previous_date = current.get("previous_date")
        else:
            previous_price = regular_close
            previous_date = regular_date
        current["previous_price"] = previous_price
        current["previous_date"] = previous_date
        current["price"] = live_price
        current["date"] = market_today
        current["source"] = live.get("source") or "yf-live"
        current["market_state"] = live.get("market_state")
    else:
        prices[ticker] = {
            "price": live_price,
            "date": market_today,
            "source": live.get("source") or "yf-live",
            "market_state": live.get("market_state"),
            "previous_price": None,
            "previous_date": None,
        }


def apply_us_live_prices(
    prices: dict[str, dict],
    ticker_rows: list[sqlite3.Row],
    include_extended: bool,
    market_status: dict,
    pending: list[str] | None = None,
) -> dict:
    regular_hours = bool(market_status.get("is_regular"))
    is_closed = bool(market_status.get("is_closed"))
    use_live = (regular_hours or include_extended) and not is_closed
    us_tickers = [
        row["ticker"]
        for row in ticker_rows
        if is_us_stock_ticker(row["ticker"], row["currency"] or ticker_currency(row["ticker"]))
    ]
    meta = {
        "is_regular": regular_hours,
        "is_closed": is_closed,
        "include_extended": bool(include_extended and not regular_hours and not is_closed),
        "use_live": use_live,
        "live_count": 0,
    }
    if not us_tickers:
        return meta
    if is_closed:
        # 휴장(주말·공휴일) — 직전 장외 세션의 마지막 값을 되살린다.
        meta["restored_count"] = restore_extended_quotes(prices, us_tickers)
        return meta
    live_quotes = fetch_us_live_quotes(us_tickers, include_extended or not regular_hours, regular_hours, pending=pending)
    market_today = datetime.now(US_EASTERN).strftime("%Y-%m-%d")
    for ticker, live in live_quotes.items():
        current = _merge_live_fields(prices, ticker, live, market_today)
        if not use_live or live.get("price") is None:
            continue
        _apply_live_price(prices, ticker, current, live, market_today)
        meta["live_count"] += 1
    save_extended_quotes(prices, us_tickers)
    # 정규장이 돌아가는 동안에는 되살리지 않는다 — 실시간 정규장 시세가 이미
    # 직전 프리마켓 값을 대체했으므로, 되살리면 지나간 값이 연장 열에 남는다.
    if not regular_hours:
        meta["restored_count"] = restore_extended_quotes(prices, us_tickers)
    return meta
