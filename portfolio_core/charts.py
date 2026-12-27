from __future__ import annotations

from collections import deque
from datetime import date, datetime, timedelta
from itertools import groupby

from .constants import MARKET_INDEXES
from .dates import parse_iso_date, shift_months, today_kst
from .db import connect, ensure_value_snapshot_table
from .indicators import rsi_series
from .market_calendar import change_session_note
from .paths import US_EASTERN
from .prices import build_market_snapshot, latest_prices, price_view, price_fields
from .queries import account_filter_clause, clean_account_ids, load_holding_rows
from .technical_stats import price_adjusted_rows
from .tickers import account_label, ticker_currency
from .performance_snapshots import twr_index
from .us_live_quotes import us_market_status


CHART_RANGE_DAYS = {"1w": 7}
PRICE_CHART_RANGE_MONTHS = {
    "1m": 1,
    "3m": 3,
    "6m": 6,
    "1y": 12,
    "3y": 36,
    "5y": 60,
    "10y": 120,
}


class _SlidingExtremum:
    """O(1)-amortized sliding window max/min for Ichimoku daily bars."""
    __slots__ = ("window", "is_max", "q")

    def __init__(self, window: int, is_max: bool) -> None:
        self.window = window
        self.is_max = is_max
        self.q: deque[tuple[int, float]] = deque()

    def push(self, idx: int, val: float) -> float:
        q = self.q
        cutoff = idx - self.window
        while q and q[0][0] <= cutoff:
            q.popleft()
        if self.is_max:
            while q and q[-1][1] <= val:
                q.pop()
        else:
            while q and q[-1][1] >= val:
                q.pop()
        q.append((idx, val))
        return q[0][1]


def _chart_interval_ichimoku_series(
    points,
    interval: str,
    projection=None,
    projection_only: bool = False,
) -> dict[str, dict[str, float]]:
    """Full-history weekly/monthly values as of each daily point, before trimming.

    Updating the current bucket in place avoids future-day leakage when a custom
    range ends midweek/month. Daily closes substitute only for missing H/L.
    """
    if projection_only and interval == "day" and len(points) > 78:
        points = points[-78:]
    highs, lows, raw_spans = [], [], []
    overlay = {}
    previous_key = None
    # Cache max/min of the preceding (W-1) completed buckets so intra-bucket daily
    # updates run in O(1) instead of rescanning up to 52 bars every day.
    prev_h9 = prev_l9 = prev_h26 = prev_l26 = prev_h52 = prev_l52 = 0.0
    prefix_tenkan = f"ichi_{interval}_tenkan"
    prefix_kijun = f"ichi_{interval}_kijun"
    prefix_span_a = f"ichi_{interval}_span_a"
    prefix_span_b = f"ichi_{interval}_span_b"
    is_month = interval == "month"
    is_week = interval == "week"

    for point in points:
        d_str = point["date"]
        if is_month:
            key = (int(d_str[0:4]), int(d_str[5:7]))
        elif is_week:
            day = parse_iso_date(d_str)
            key = day.toordinal() - day.weekday()
        else:
            key = d_str
        raw_h = point.get("high")
        raw_l = point.get("low")
        high = float(raw_h if raw_h is not None else point["close"])
        low = float(raw_l if raw_l is not None else point["close"])
        if key != previous_key:
            n_prev = len(highs)
            if n_prev >= 8:
                prev_h9 = max(highs[-8:])
                prev_l9 = min(lows[-8:])
            if n_prev >= 25:
                prev_h26 = max(highs[-25:])
                prev_l26 = min(lows[-25:])
            if n_prev >= 51:
                prev_h52 = max(highs[-51:])
                prev_l52 = min(lows[-51:])
            highs.append(high)
            lows.append(low)
            cur_h, cur_l = high, low
            new_bucket = True
            previous_key = key
        else:
            cur_h = highs[-1]
            if high > cur_h:
                cur_h = high
                highs[-1] = cur_h
            cur_l = lows[-1]
            if low < cur_l:
                cur_l = low
                lows[-1] = cur_l
            new_bucket = False

        n = len(highs)
        tenkan = ((prev_h9 if prev_h9 > cur_h else cur_h) + (prev_l9 if prev_l9 < cur_l else cur_l)) / 2 if n >= 9 else None
        kijun = ((prev_h26 if prev_h26 > cur_h else cur_h) + (prev_l26 if prev_l26 < cur_l else cur_l)) / 2 if n >= 26 else None
        span_a = (tenkan + kijun) / 2 if tenkan is not None and kijun is not None else None
        span_b = ((prev_h52 if prev_h52 > cur_h else cur_h) + (prev_l52 if prev_l52 < cur_l else cur_l)) / 2 if n >= 52 else None
        spans = (span_a, span_b)
        if new_bucket:
            raw_spans.append(spans)
        else:
            raw_spans[-1] = spans
        if not projection_only:
            item = {}
            if tenkan is not None:
                item[prefix_tenkan] = tenkan
            if kijun is not None:
                item[prefix_kijun] = kijun
            if n > 26:
                sa, sb = raw_spans[-27]
                if sa is not None:
                    item[prefix_span_a] = sa
                if sb is not None:
                    item[prefix_span_b] = sb
            overlay[d_str] = item
    if projection is not None and points:
        pending = [(None, None)] * max(0, 26 - len(raw_spans)) + raw_spans[-26:]
        projection.extend({key: value for key, value in zip(("ichi_span_a", "ichi_span_b"), spans)
                           if value is not None} for spans in pending)
        for step, value in enumerate(_kijun_flat_projection(highs, lows, float(points[-1]["close"]))):
            projection[step]["ichi_kijun_flat"] = value
    return overlay


def _kijun_flat_projection(highs: list[float], lows: list[float], close: float) -> list[float]:
    """신고가(신저가)가 더 안 나오고 가격이 지금 종가에 머문다고 볼 때 기준선의 앞으로 26봉 경로.

    기준선 = 최근 26봉 (최고가 + 최저가) / 2 라서, 오래된 봉이 창에서 하나씩 빠지는 날을
    미리 셀 수 있다. k봉 뒤의 창 = 최근 실제 (26 − k)봉 + 종가에 머문 k봉. 기준선이 지금 가격에
    닿는 날이 '시간 조정(횡보)으로 이격이 메워지는 날'의 대략적인 추정이다(2026-10-10 사용자 요청).
    """
    if len(highs) < 26 or len(lows) < 26:
        return []
    path = []
    for step in range(1, 27):
        keep = 26 - step
        window_highs = (highs[-keep:] if keep else []) + [close]
        window_lows = (lows[-keep:] if keep else []) + [close]
        path.append((max(window_highs) + min(window_lows)) / 2)
    return path


def _chart_overlay_series(rows) -> dict[str, dict[str, float | None]]:
    """일봉 OHLC rows → 날짜별 SMA/Bollinger/Ichimoku overlay 값.

    통계 탭용 RSI/BB 캐시는 최신값만 저장하므로, 차트용 시계열은 응답 생성 시
    daily_prices에서 계산한다. 차트 한 종목 단위라 비용은 작고 별도 DB 컬럼을 늘리지 않는다.
    """
    closes: list[float] = []
    overlay: dict[str, dict[str, float | None]] = {}
    raw_spans: list[tuple[float | None, float | None]] = []
    sma_sums = {20: 0.0, 50: 0.0, 200: 0.0}
    h9, l9 = _SlidingExtremum(9, True), _SlidingExtremum(9, False)
    h26, l26 = _SlidingExtremum(26, True), _SlidingExtremum(26, False)
    h52, l52 = _SlidingExtremum(52, True), _SlidingExtremum(52, False)

    for idx, row in enumerate(rows):
        close = float(row["close"])
        high = float(row["high"] if row["high"] is not None else close)
        low = float(row["low"] if row["low"] is not None else close)
        closes.append(close)
        n = idx + 1

        item: dict[str, float | None] = {}
        # Full daily history, before response-window trimming. Never invent a
        # partial-window average for newly listed stocks.
        for period in sma_sums:
            sma_sums[period] += close
            if n > period:
                sma_sums[period] -= closes[idx - period]
            if n >= period:
                item[f"sma_{period}"] = sma_sums[period] / period

        if n >= 20:
            window = closes[-20:]
            avg = sum(window) / 20
            variance = sum((value - avg) ** 2 for value in window) / 20
            deviation = variance ** 0.5
            item["bb_mid"] = avg
            item["bb_upper"] = avg + deviation * 2
            item["bb_lower"] = avg - deviation * 2

        mh9, ml9 = h9.push(idx, high), l9.push(idx, low)
        mh26, ml26 = h26.push(idx, high), l26.push(idx, low)
        mh52, ml52 = h52.push(idx, high), l52.push(idx, low)
        tenkan = (mh9 + ml9) / 2 if n >= 9 else None
        kijun = (mh26 + ml26) / 2 if n >= 26 else None
        if tenkan is not None:
            item["ichi_tenkan"] = tenkan
        if kijun is not None:
            item["ichi_kijun"] = kijun
        spans = (
            (tenkan + kijun) / 2 if tenkan is not None and kijun is not None else None,
            (mh52 + ml52) / 2 if n >= 52 else None,
        )
        raw_spans.append(spans)
        if n > 26:
            sa, sb = raw_spans[-27]
            if sa is not None:
                item["ichi_span_a"] = sa
            if sb is not None:
                item["ichi_span_b"] = sb

        overlay[row["date"]] = item

    return overlay


def price_chart_date_bounds(
    points: list[dict],
    range_key: str | None,
    start: str | None = None,
    end: str | None = None,
) -> tuple[date | None, date | None]:
    """Resolve the requested chart window without changing legacy all-history calls."""
    clean_range = str(range_key or "").strip().lower()
    if clean_range == "custom":
        start_date = parse_iso_date(start)
        end_date = parse_iso_date(end)
        if start_date and end_date and start_date > end_date:
            raise ValueError("chart start must not be after end")
        return start_date, end_date
    if clean_range in {"", "all", "cmax"} or not points:
        return None, None
    last_date = parse_iso_date(points[-1].get("date"))
    if last_date is None:
        return None, None
    if clean_range == "ytd":
        return date(last_date.year, 1, 1), None
    days = CHART_RANGE_DAYS.get(clean_range)
    if days:
        return last_date - timedelta(days=days), None
    months = PRICE_CHART_RANGE_MONTHS.get(clean_range)
    return (shift_months(last_date, -months), None) if months else (None, None)


def price_chart_points_for_range(
    points: list[dict],
    range_key: str | None,
    start: str | None = None,
    end: str | None = None,
) -> tuple[list[dict], date | None, date | None]:
    start_date, end_date = price_chart_date_bounds(points, range_key, start, end)
    if start_date is None and end_date is None:
        return points, start_date, end_date
    filtered = [
        point
        for point in points
        if (point_date := parse_iso_date(point.get("date"))) is not None
        and (start_date is None or point_date >= start_date)
        and (end_date is None or point_date <= end_date)
    ]
    if str(range_key or "").lower() == "custom":
        return filtered, start_date, end_date
    return (filtered if len(filtered) >= 2 else points[-2:]), start_date, end_date


def date_in_chart_window(value: str | None, start: date | None, end: date | None) -> bool:
    if start is None and end is None:
        return bool(value)
    parsed = parse_iso_date(value)
    return parsed is not None and (start is None or parsed >= start) and (end is None or parsed <= end)


def _load_chart_rows(conn, clean_ticker: str, lite: bool):
    """종목 정보·일봉·거래(매매 마커)·최신가를 한 연결에서 읽는다. lite는 거래를 읽지 않는다."""
    meta = conn.execute(
        """
        SELECT ticker, COALESCE(NULLIF(display_name, ''), name) AS name, currency, category
        FROM tickers
        WHERE ticker = ?
        """,
        (clean_ticker,),
    ).fetchone()
    rows = conn.execute(
        """
        SELECT date, open, high, low, close, volume
        FROM daily_prices
        WHERE ticker = ? AND close IS NOT NULL
        ORDER BY date
        """,
        (clean_ticker,),
    ).fetchall()
    transaction_rows = [] if lite else conn.execute(
        """
        SELECT
            t.trade_date,
            t.side,
            t.qty,
            t.price,
            COALESCE(t.currency, tk.currency, '') AS currency,
            COALESCE(t.member, a.member, '') AS member,
            a.account_type,
            a.name AS account_name
        FROM transactions t
        LEFT JOIN accounts a ON a.id = t.account_id
        LEFT JOIN tickers tk ON tk.ticker = t.ticker
        WHERE upper(t.ticker) = ? AND COALESCE(t.hidden, 0) = 0
        ORDER BY t.trade_date, t.id
        """,
        (clean_ticker,),
    ).fetchall()
    return meta, rows, transaction_rows, latest_prices(conn, [clean_ticker])


def _chart_quote_fields(clean_ticker: str, meta, currency: str, market_view: dict, market_status: dict) -> dict:
    """차트·시세 팝오버 공통의 시세 필드(전체·lite 응답의 머리)."""
    price_record = market_view["price_record"]
    return {
        "ticker": clean_ticker,
        "name": (meta["name"] if meta and meta["name"] else clean_ticker),
        "currency": currency,
        "category": (meta["category"] if meta else None),
        # 관리종목(tickers 행) 여부 — 다른 서비스의 종목 전광판이 미등록 종목에 '포트폴리오에 추가'를 띄운다(2026-11-30).
        "registered": meta is not None,
        "current_price": market_view["current_price"],
        "price_date": price_record.get("date"),
        "previous_price": market_view["previous_price"],
        "change_session_note": change_session_note(
            clean_ticker, price_record.get("date")
        ),
        "change": market_view["change"],
        "change_pct": market_view["change_pct"],
        **price_fields(price_record),
        "market": market_status,
    }


def _lite_history_bounds(rows, price_record: dict, market_status: dict) -> tuple[str | None, str | None]:
    """lite 응답의 history_start·history_end — 전체 경로에서 라이브 점이 붙는 경우와 같게."""
    last = rows[-1] if rows else None
    history_end = last["date"] if last else None
    live_date = _live_chart_date(price_record, market_status, float(last["close"]) if last else None)
    if live_date and (history_end is None or live_date > history_end):
        history_end = live_date
    return (rows[0]["date"] if rows else history_end), history_end


def _chart_points(rows) -> list[dict]:
    """일봉 행 → 차트 점(종가·OHLCV·RSI·BB·이평·일 단위 일목)."""
    overlays = _chart_overlay_series(rows)
    rsi_values = rsi_series([float(row["close"]) for row in rows])
    points = []
    for row, rsi in zip(rows, rsi_values):
        if not row["date"] or row["close"] is None:
            continue
        point = {"date": row["date"], "close": float(row["close"])}
        for key in ("open", "high", "low", "volume"):
            if row[key] is not None:
                point[key] = float(row[key])
        if rsi is not None:
            point["rsi"] = rsi
        overlay = overlays.get(row["date"]) or {}
        if any(value is not None for value in overlay.values()):
            point.update({key: value for key, value in overlay.items() if value is not None})
        points.append(point)
    return points


def _attach_interval_ichimoku(points: list[dict], calculation_end: date | None) -> dict[str, list]:
    """주·월 단위 일목 값을 점에 붙이고, 단위별 선행 예상경로를 돌려준다(계산은 calculation_end까지의 점으로)."""
    calculation_points = [p for p in points if calculation_end is None or p["date"] <= calculation_end.isoformat()]
    ichimoku_projection = {}
    for interval in ("day", "week", "month"):
        projection = []
        interval_overlay = _chart_interval_ichimoku_series(
            calculation_points, interval, projection, projection_only=(interval == "day")
        )
        ichimoku_projection[interval] = projection
        if interval != "day":
            for point in points:
                point.update(interval_overlay.get(point["date"], {}))
    return ichimoku_projection


def _chart_transactions(transaction_rows, fallback_currency: str, window_start: date | None, window_end: date | None) -> list[dict]:
    """표시 구간 안의 매수·매도(매매 마커)."""
    return [
        {
            "date": row["trade_date"],
            "side": row["side"],
            "qty": float(row["qty"]),
            "price": float(row["price"]),
            "currency": row["currency"] or fallback_currency,
            "member": row["member"],
            "account": account_label(row["member"], row["account_type"] or "", row["account_name"]),
        }
        for row in transaction_rows
        if row["trade_date"] and row["side"] in {"BUY", "SELL"}
        and date_in_chart_window(row["trade_date"], window_start, window_end)
    ]


def load_price_chart(
    ticker: str,
    us_extended: bool = False,
    range_key: str | None = None,
    start: str | None = None,
    end: str | None = None,
    lite: bool = False,
) -> dict:
    """lite=True(시세 팝오버, /api/chart?lite=1)는 봉·지표·일목·거래 마커를 계산하지 않고
    시세 필드와 history_start/end만 낸다. 다른 서비스 여섯 곳이 쓰는 경로라 전체 계산(~40ms)을 건너뛴다."""
    clean_ticker = (ticker or "").strip().upper()
    if not clean_ticker:
        raise ValueError("ticker is required")

    with connect() as conn:
        meta, rows, transaction_rows, base_prices = _load_chart_rows(conn, clean_ticker, lite)

    currency = meta["currency"] if meta and meta["currency"] else ticker_currency(clean_ticker)
    snapshot = build_market_snapshot(
        base_prices,
        [meta] if meta else [],
        include_extended=us_extended,
        market_status=us_market_status(),
    )
    market_status = snapshot["market_status"]
    market_view = price_view(clean_ticker, currency, snapshot)
    price_record = market_view["price_record"]
    quote_fields = _chart_quote_fields(clean_ticker, meta, currency, market_view, market_status)
    range_text = str(range_key or "all").lower()
    if lite:
        history_start, history_end = _lite_history_bounds(rows, price_record, market_status)
        return {**quote_fields, "history_start": history_start, "history_end": history_end, "range": range_text}

    points = _chart_points(rows)
    _append_market_chart_point(price_record, market_status, points, rows)
    _, calculation_end = price_chart_date_bounds(points, range_key, start, end)
    ichimoku_projection = _attach_interval_ichimoku(points, calculation_end)
    history_start = points[0]["date"] if points else None
    history_end = points[-1]["date"] if points else None
    points, window_start, window_end = price_chart_points_for_range(points, range_key, start, end)
    return {
        **quote_fields,
        "history_start": history_start,
        "history_end": history_end,
        "range": range_text,
        "ichimoku_projection": ichimoku_projection,
        "points": points,
        "transactions": _chart_transactions(transaction_rows, currency, window_start, window_end),
    }


def _live_chart_date(price_record: dict, market_status: dict, last_close: float | None) -> str | None:
    """라이브 가격이 차트에 점을 더하거나 고칠 날짜. 그럴 일이 없으면 None(전체·lite 경로 공용)."""
    if not market_status.get("use_live"):
        return None
    value = price_record.get("price")
    if value is None:
        return None
    if last_close is not None and abs(float(value) - last_close) <= 1e-9:
        return None
    return datetime.now(US_EASTERN).strftime("%Y-%m-%d")


def _append_market_chart_point(
    price_record: dict,
    market_status: dict,
    points: list[dict],
    rows,
) -> None:
    """공용 시장 스냅샷이 선택한 라이브 가격을 차트 마지막 점으로 추가한다."""
    last_close = points[-1]["close"] if points else None
    today = _live_chart_date(price_record, market_status, last_close)
    if today is not None:
        value = price_record["price"]
        adjusted_rows = price_adjusted_rows(rows, float(value), today)
        adjusted_rsi = rsi_series([float(row["close"]) for row in adjusted_rows])
        adjusted_overlays = _chart_overlay_series(adjusted_rows)
        existing = next((item for item in reversed(points) if item.get("date") == today), None)
        if existing is not None:
            point = existing
            if market_status.get("include_extended"):
                # 장외가는 현재가·지표에는 반영하되 확정된 정규장 캔들 몸통은 보존한다.
                point["candle_close"] = point["close"]
            else:
                if point.get("high") is not None:
                    point["high"] = max(float(point["high"]), float(value))
                if point.get("low") is not None:
                    point["low"] = min(float(point["low"]), float(value))
            point.update(
                {
                    "close": float(value),
                    "live": True,
                    "extended": bool(market_status.get("include_extended")),
                }
            )
        else:
            point = {
                "date": today,
                "close": float(value),
                "live": True,
                "extended": bool(market_status.get("include_extended")),
            }
            # 당일 정규장 봉이 아직 없다(미국 장전, 또는 수집 전). 종가 하나뿐이면 캔들이 빠져
            # '오늘 캔들이 안 보였다'(2026-10-16 보고) — 직전 종가→라이브 가격으로 잠정 봉을 만든다.
            # provisional 표시로 화면은 속 빈 몸통으로 구분하고, 실제 일봉이 수집되면 위 existing 경로가 대신한다.
            confirmed_close = last_close
            if confirmed_close is not None:
                point.update(
                    {
                        "open": confirmed_close,
                        "high": max(confirmed_close, float(value)),
                        "low": min(confirmed_close, float(value)),
                        "provisional": True,
                    }
                )
        latest_rsi = next((item for item in reversed(adjusted_rsi) if item is not None), None)
        if latest_rsi is not None:
            point["rsi"] = latest_rsi
        overlay = adjusted_overlays.get(today) or {}
        # 일목(ichi_*)도 함께 옮긴다. 빠뜨리면 당일 일봉이 아직 없는 장중에
        # 마지막 점만 전환선·기준선·구름 값이 비어, 주가가 끝나는 자리에
        # 한 봉짜리 빈 세로 틈이 생긴다(2026-09-15 보고). 주·월 값은 뒤에서
        # _chart_interval_ichimoku_series가 날짜로 채운다.
        point.update(
            {
                key: item
                for key, item in overlay.items()
                if key.startswith(("bb_", "sma_", "ichi_")) and item is not None
            }
        )
        if existing is None:
            points.append(point)


# 비교군 — 비트코인(BTC, 원화 시세)은 2026-11-21 사용자 지시로 추가. 주말에도 시세가 있어 점이 더 촘촘하다.
PERFORMANCE_INDEXES = ("SP500", "NASDAQ", "KOSPI", "NIKKEI225", "BTC")
PERFORMANCE_RANGE_MONTHS = {
    "1m": 1,
    "6m": 6,
    "1y": 12,
    "3y": 36,
    "5y": 60,
}


def performance_date_bounds(
    range_key: str | None,
    start: str | None = None,
    end: str | None = None,
) -> tuple[str | None, str | None]:
    if range_key == "custom":
        start_date = parse_iso_date(start)
        end_date = parse_iso_date(end)
        if not start_date or not end_date or start_date > end_date:
            raise ValueError("invalid performance date range")
        return start_date.isoformat(), end_date.isoformat()
    today = today_kst()
    if range_key == "ytd":
        return f"{today.year:04d}-01-01", None
    clean_range = str(range_key or "").lower()
    days = CHART_RANGE_DAYS.get(clean_range)
    if days:
        return (today - timedelta(days=days)).isoformat(), None
    months = PERFORMANCE_RANGE_MONTHS.get(clean_range)
    return (shift_months(today, -months).isoformat(), None) if months else (None, None)


def _attach_twr(points: list[dict], basis: str) -> None:
    """실제 환율 체인(twr)과 고정환율 체인(twr_fixed)을 같은 basis로 함께 붙인다."""
    for point, growth in zip(points, twr_index(points, basis)):
        point["twr"] = growth
    fixed_view = [{"value": p.get("value_fixed", p.get("value")),
                   "trade_cash": p.get("trade_cash_fixed", p.get("trade_cash")),
                   "flow": p.get("flow_fixed", p.get("flow")),
                   "dividend": p.get("dividend_fixed", p.get("dividend"))} for p in points]
    for point, growth in zip(points, twr_index(fixed_view, basis)):
        point["twr_fixed"] = growth


def _rebase_twr(points: list[dict]) -> None:
    """구간 첫 점의 twr(및 twr_fixed)을 1.0으로 맞춘다."""
    if not points:
        return
    for key in ("twr", "twr_fixed"):
        base = float(points[0].get(key) or 1.0) or 1.0
        for point in points:
            point[key] = float(point.get(key) or 1.0) / base


# 스냅샷 한 행의 구성요소 순서(_snapshot_components의 튜플) = 응답 point의 키 순서.
# 3~5는 고정환율(기준일 환율), 6·7은 누적 세후 배당 수입(실제·고정환율).
_POINT_KEYS = ("value", "trade_cash", "flow", "value_fixed", "trade_cash_fixed", "flow_fixed",
               "dividend", "dividend_fixed")


def _load_performance_rows(conn, cleaned_account_ids: list[int], start_date: str | None, end_date: str | None):
    """계좌·보유·저장 스냅샷·비교지수 행을 한 연결에서 읽는다."""
    account_filter, params = account_filter_clause(cleaned_account_ids)
    account_rows = conn.execute(
        f"""
        SELECT a.id, a.member, a.account_type, a.name
        FROM accounts a
        {account_filter}
        ORDER BY a.id
        """,
        params,
    ).fetchall()
    holding_rows = load_holding_rows(conn, cleaned_account_ids, positive_only=True)
    selected = [int(row["id"]) for row in account_rows]
    snapshot_rows = []
    if selected:
        ensure_value_snapshot_table(conn)   # 배당 컬럼이 없는 옛 DB도 읽을 수 있게
        placeholders = ",".join("?" for _ in selected)
        snapshot_rows = conn.execute(
            f"""
            SELECT account_id, date, holdings_value_krw, trade_cash_krw, flow_krw,
                   holdings_value_fixed_krw, trade_cash_fixed_krw, flow_fixed_krw,
                   dividend_krw, dividend_fixed_krw
            FROM account_value_snapshots
            WHERE account_id IN ({placeholders})
            ORDER BY account_id, date
            """,
            selected,
        ).fetchall()

    index_tickers = list(PERFORMANCE_INDEXES)
    placeholders = ",".join("?" for _ in index_tickers)
    index_conditions = []
    index_params: list[object] = []
    if start_date:
        index_conditions.append("date >= ?")
        index_params.append(start_date)
    if end_date:
        index_conditions.append("date <= ?")
        index_params.append(end_date)
    index_date_sql = f"AND {' AND '.join(index_conditions)}" if index_conditions else ""
    index_rows = conn.execute(
        f"""
        SELECT date, ticker, close
        FROM daily_prices
        WHERE ticker IN ({placeholders})
          AND close IS NOT NULL
          {index_date_sql}
        ORDER BY ticker, date
        """,
        [*index_tickers, *index_params],
    ).fetchall()
    return account_rows, holding_rows, snapshot_rows, index_rows


def _snapshot_components(snapshot_rows) -> dict[str, dict[str, tuple[float, ...]]]:
    """계좌별 날짜→구성요소(_POINT_KEYS 순서). 고정환율 컬럼이 비어 있으면(재계산 전) 실제값으로,
    배당이 비어 있으면 0(가격 수익률)으로 채운다."""
    per_account: dict[str, dict[str, tuple[float, ...]]] = {}
    for row in snapshot_rows:
        value = float(row["holdings_value_krw"] or 0.0)
        trade_cash = float(row["trade_cash_krw"] or 0.0)
        flow = float(row["flow_krw"] or 0.0)
        per_account.setdefault(str(row["account_id"]), {})[row["date"]] = (
            value, trade_cash, flow,
            float(row["holdings_value_fixed_krw"]) if row["holdings_value_fixed_krw"] is not None else value,
            float(row["trade_cash_fixed_krw"]) if row["trade_cash_fixed_krw"] is not None else trade_cash,
            float(row["flow_fixed_krw"]) if row["flow_fixed_krw"] is not None else flow,
            float(row["dividend_krw"] or 0.0),
            float(row["dividend_fixed_krw"] or 0.0),
        )
    return per_account


def _merged_performance_points(
    per_account: dict[str, dict[str, tuple[float, ...]]],
    coverage_start: str | None,
    start_date: str | None,
    end_date: str | None,
    detail: bool,
) -> tuple[list[dict], dict[str, list[dict]]]:
    """날짜 합집합 위에서 각 계좌의 마지막 값을 이월해 더한 합산 점과, detail이면 계좌별 점(전체 이력)."""
    carried: dict[str, tuple[float, ...]] = {}
    points: list[dict] = []
    account_points: dict[str, list[dict]] = {aid: [] for aid in per_account} if detail else {}
    for day in sorted({d for series in per_account.values() for d in series}):
        for aid, series in per_account.items():
            if day in series:
                carried[aid] = series[day]
                if detail:
                    # 시간가중 체인이 흐름(trade_cash·flow)을 알아야 매수가 수익으로 잡히지 않는다.
                    # 배당은 수익이라 체인의 분자에 들어간다(외부 흐름 아님).
                    account_points[aid].append({"date": day, **dict(zip(_POINT_KEYS, series[day]))})
        if coverage_start and day < coverage_start:
            continue
        if start_date and day < start_date:
            continue
        if end_date and day > end_date:
            continue
        if len(carried) < len(per_account):
            continue
        value = sum(item[0] for item in carried.values())
        if value > 0:
            points.append({
                "date": day,
                "value": value,
                **{key: sum(item[index] for item in carried.values())
                   for index, key in enumerate(_POINT_KEYS) if index},
            })
    return points, account_points


def _index_series(index_rows, chart_start: str | None) -> dict[str, dict]:
    """비교지수는 계좌 선이 그려지는 구간으로 자른다. 지수는 daily_prices 전체를
    들고 있어서(2016~) 기간 '전체'에선 X축이 계좌 이력보다 훨씬 앞에서 시작하고,
    프런트가 첫 점 기준으로 리베이스하므로 지수만 다른 출발선에서 그려진다."""
    indexes: dict[str, dict] = {}
    for ticker, rows_iter in groupby(index_rows, key=lambda row: row["ticker"]):
        indexes[ticker] = {
            "ticker": ticker,
            "name": MARKET_INDEXES.get(ticker, {}).get("name", ticker),
            "points": [
                {"date": row["date"], "value": float(row["close"])}
                for row in rows_iter
                if not chart_start or row["date"] >= chart_start
            ],
        }
    return indexes


def load_account_performance(
    account_ids: list[str] | None = None,
    *,
    detail: bool = False,
    range_key: str | None = None,
    start: str | None = None,
    end: str | None = None,
) -> dict:
    """성과차트 데이터 — account_value_snapshots(역산 포지션·거래 재생·일별 환율) 기준.

    예전에는 현재 잔고를 과거에 그대로 고정하고 현재 환율을 곱했다. 이제는
    계좌별 스냅샷을 그대로 읽어 합산한다(조회 시 재계산 없음). 계좌마다 거래
    캘린더가 달라(한국·미국 휴장일) 날짜 합집합 위에서 각 계좌의 마지막 값을
    이월해 더한다. 값은 보유 증권 평가액(KRW). 거래 현금·외부 입출금 누계는
    points에 함께 실어 두어 나중에 현금 포함 성과·TWR을 프런트가 조합할 수 있다.
    """
    cleaned_account_ids = clean_account_ids(account_ids)
    start_date, end_date = performance_date_bounds(range_key, start, end)
    with connect() as conn:
        account_rows, holding_rows, snapshot_rows, index_rows = _load_performance_rows(
            conn, cleaned_account_ids, start_date, end_date)

    per_account = _snapshot_components(snapshot_rows)
    # 모든 선택 계좌에 값이 생긴 날부터 — 그 전엔 합계가 계좌 일부만 담아 왜곡된다
    coverage_start = max((min(series) for series in per_account.values() if series), default=None)
    points, account_points = _merged_performance_points(per_account, coverage_start, start_date, end_date, detail)
    # 시간가중 지수 — 선택 계좌 전부에 현금 입출금이 있으면 정식(외부 흐름만),
    # 아니면 증권 기준(매수·매도를 외부 흐름으로). 체인은 전체 이력에서 잇고
    # 표시 구간 첫 점을 1.0으로 다시 맞춘다(구간 밖 수익률이 안으로 새지 않게).
    has_flows = {aid: any(abs(item[2]) > 1e-9 for item in series.values()) for aid, series in per_account.items()}
    twr_basis = "full" if per_account and all(has_flows.values()) else "securities"
    if points:
        _attach_twr(points, twr_basis)
        _rebase_twr(points)
    for aid, series in account_points.items():
        _attach_twr(series, "full" if has_flows.get(aid) else "securities")
        # 보유가 생기기 전(입금만 있고 종목은 없던 구간)은 선으로 그리지 않는다 —
        # 합산 points가 value>0부터 시작하는 것과 같은 기준
        held_start = next((p["date"] for p in series if p["value"] > 0), None)
        account_points[aid] = [
            p for p in series
            if (not held_start or p["date"] >= held_start)
            and (not start_date or p["date"] >= start_date)
            and (not end_date or p["date"] <= end_date)
        ]
        _rebase_twr(account_points[aid])

    account_names = {
        str(row["id"]): f"{row['member']} · {account_label(row['member'], row['account_type'], row['name'])}"
        for row in account_rows
    }
    series_starts = [points[0]["date"]] if points else []
    series_starts += [pts[0]["date"] for pts in account_points.values() if pts]
    return {
        "accounts": [
            {
                "id": str(row["id"]),
                "member": row["member"],
                "name": account_label(row["member"], row["account_type"], row["name"]),
            }
            for row in account_rows
        ],
        "holdings_count": sum(1 for row in holding_rows if row["ticker"] and float(row["qty"] or 0) > 0),
        "basis": "snapshot",
        "twr_basis": twr_basis,
        # 계좌 선은 세후 배당을 지급일의 수익으로 넣은 수익률이다(2026-12-01). 비교지수는 가격 지수 그대로.
        "dividends_included": True,
        "coverage_start": coverage_start,
        "points": points,
        "account_series": [
            {
                "id": account_id,
                "name": account_names.get(account_id, account_id),
                "points": account_points[account_id],
            }
            for account_id in account_names
            if len(account_points.get(account_id, [])) >= 2
        ] if detail else [],
        "indexes": _index_series(index_rows, min(series_starts) if series_starts else None),
    }
