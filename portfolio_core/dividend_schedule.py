from __future__ import annotations

from datetime import date, timedelta

from .constants import DIVIDEND_LOOKAHEAD_DAYS, DIVIDEND_LOOKBACK_DAYS
from .corporate_actions import dedupe_dividend_event_rows, entitlement_date
from .dates import parse_iso_date, positive_float, shift_months, today_kst
from .market_calendar import korea_equity_calendar_day

# 공용 헬퍼 위임 (중복 제거)
today = today_kst
parse_date = parse_iso_date
float_value = positive_float


def add_one_year(value: date) -> date:
    try:
        return value.replace(year=value.year + 1)
    except ValueError:
        return value.replace(year=value.year + 1, day=28)


def is_kr_business_day(value: date) -> bool:
    """KRX 영업일 — 휴장 달력은 market_calendar 하나만 쓴다(예전 자체 목록은 설·추석·대체공휴일이
    없었고 2026-05-04를 휴장으로 잘못 넣었다 — 그날 국내 시세 100종목이 정상 수집됐다)."""
    return korea_equity_calendar_day(value)["status"] == "open"


def previous_kr_business_day(value: date) -> date:
    current = value - timedelta(days=1)
    while not is_kr_business_day(current):
        current -= timedelta(days=1)
    return current


def previous_weekday(value: date) -> date:
    current = value - timedelta(days=1)
    while current.weekday() >= 5:
        current -= timedelta(days=1)
    return current


def last_day_of_month(year: int, month: int) -> date:
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


def nth_kr_business_day(year: int, month: int, nth: int) -> date:
    current = date(year, month, 1)
    count = 0
    while current.month == month:
        if is_kr_business_day(current):
            count += 1
            if count == nth:
                return current
        current += timedelta(days=1)
    return date(year, month, 1)


def next_month(value: date) -> tuple[int, int]:
    if value.month == 12:
        return value.year + 1, 1
    return value.year, value.month + 1


def estimated_kr_monthly_etf_pay_date(record_date: date) -> date:
    year, month = next_month(record_date)
    return nth_kr_business_day(year, month, 2)


def estimated_jp_pay_date(record_date: date) -> date:
    target = shift_months(record_date, 3)
    return previous_weekday(last_day_of_month(target.year, target.month))


def apply_jp_pay_date(candidate: dict) -> None:
    ticker = str(candidate.get("ticker") or "").upper()
    if not ticker.endswith(".T") or candidate.get("pay_date"):
        return
    record_date = parse_date(candidate.get("record_date") or candidate.get("ex_date"))
    if not record_date:
        return
    candidate["pay_date"] = estimated_jp_pay_date(record_date).isoformat()
    candidate["pay_date_estimated"] = True


def event_schedule_date(event) -> date | None:
    return parse_date(event["pay_date"] or event["ex_date"])


def closest_same_period_event(event, history_rows):
    target = parse_date(event.get("record_date") or event.get("ex_date") or event.get("pay_date"))
    if not target:
        return None
    candidates = []
    for row in history_rows:
        if row["ticker"] != event["ticker"] or float_value(row["amount"]) is None:
            continue
        row_date = event_schedule_date(row)
        if not row_date or row_date >= target:
            continue
        if row_date.month != target.month:
            continue
        year_distance = abs((target.year - 1) - row_date.year)
        day_distance = abs(min(target.day, 28) - min(row_date.day, 28))
        candidates.append((year_distance, day_distance, -row_date.toordinal(), row))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][3]


def monthly_distribution_tickers(history_rows) -> set[str]:
    months_by_ticker: dict[str, set[tuple[int, int]]] = {}
    cutoff = today() - timedelta(days=550)
    for row in history_rows:
        if row["source"] != "kr-history" or float_value(row["amount"]) is None:
            continue
        row_date = event_schedule_date(row)
        if not row_date or row_date < cutoff:
            continue
        months_by_ticker.setdefault(row["ticker"], set()).add((row_date.year, row_date.month))
    return {ticker for ticker, months in months_by_ticker.items() if len(months) >= 8}


def apply_monthly_kr_pay_date(candidate: dict, monthly_tickers: set[str]) -> None:
    if candidate.get("ticker") not in monthly_tickers:
        return
    source = str(candidate.get("source") or "")
    if not any(marker in source for marker in ("kr-history", "estimated-history")):
        return
    record_date = parse_date(candidate.get("record_date") or candidate.get("ex_date") or candidate.get("pay_date"))
    if not record_date:
        return
    candidate["pay_date"] = estimated_kr_monthly_etf_pay_date(record_date).isoformat()
    candidate["pay_date_estimated"] = True


ESTIMATE_DEDUP_WINDOW_DAYS = 45   # 확정 배당과 ±45일 내 추정은 같은 분기로 보고 제외


def load_dividend_plans(conn, tickers=None) -> dict[str, list[dict]]:
    """회사가 밝힌 배당 인상 계획(`dividend_plans`, wm 보도자료) → 종목별 목록(적용 시작 달 순). 표가 없으면 빈 사전."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dividend_plans'").fetchone():
        return {}
    wanted = {str(t) for t in tickers} if tickers is not None else None
    plans: dict[str, list[dict]] = {}
    for row in conn.execute(
        "SELECT ticker, effective_from, amount, announced_date, source, ref FROM dividend_plans ORDER BY ticker, effective_from"
    ):
        if wanted is None or row["ticker"] in wanted:
            plans.setdefault(row["ticker"], []).append(dict(row))
    return plans


def _planned_amount(plans: list[dict] | None, pay_date: date, latest_date: date) -> dict | None:
    """추정 지급일에 적용할 계획 — 적용 시작 달이 지급일 이전이고, 그 달 이후의 실제 배당이 아직 없는 것 중 가장 늦은 것.
    실제 배당이 적용 달 이후로 들어오면 그 금액이 '최근 배당'이라 계획을 더 읽지 않는다."""
    best = None
    for plan in plans or ():
        effective = parse_date(plan.get("effective_from"))
        if effective and latest_date < effective <= pay_date and float_value(plan.get("amount")) is not None:
            best = plan
    return best


def estimated_events(history_rows, start: date, end: date, actual_rows, plans: dict | None = None) -> list[dict]:
    # 확정 이벤트의 실제 날짜 목록(종목별). 추정 지급일이 확정분과 ±45일 내면
    # 같은 분기 배당으로 보고 추정을 만들지 않는다(연도별로 지급월이 6월↔7월처럼
    # 경계를 넘나드는 경우까지 잡기 위해 월 단위가 아닌 날짜 근접으로 판정).
    actual_dates_by_ticker: dict[str, list[date]] = {}
    for event in actual_rows:
        actual = dict(event)
        apply_jp_pay_date(actual)
        for text in (actual["pay_date"], actual["ex_date"]):
            actual_date = parse_date(text)
            if actual_date:
                actual_dates_by_ticker.setdefault(actual["ticker"], []).append(actual_date)

    estimates = []
    seen: set[tuple[str, str]] = set()
    today_value = today()
    latest_amount_by_ticker: dict[str, tuple[date, float, str]] = {}
    for row in history_rows:
        row = dict(row)
        apply_jp_pay_date(row)
        row_date = event_schedule_date(row)
        amount = float_value(row["amount"])
        if not row_date or row_date > end or amount is None:
            continue
        ticker = row["ticker"]
        current = latest_amount_by_ticker.get(ticker)
        if current is None or row_date > current[0]:
            latest_amount_by_ticker[ticker] = (row_date, amount, row["currency"])

    for event in history_rows:
        event = dict(event)
        apply_jp_pay_date(event)
        base_date = event_schedule_date(event)
        if not base_date or base_date > today_value:
            continue
        estimated_pay_date = add_one_year(base_date)
        if estimated_pay_date < start or estimated_pay_date > end:
            continue
        actual_dates = actual_dates_by_ticker.get(event["ticker"], [])
        if any(abs((estimated_pay_date - actual_date).days) <= ESTIMATE_DEDUP_WINDOW_DAYS for actual_date in actual_dates):
            continue
        key = (event["ticker"], estimated_pay_date.isoformat())
        if key in seen:
            continue
        latest = latest_amount_by_ticker.get(event["ticker"])
        if latest is None:
            continue
        latest_date, amount, currency = latest
        seen.add(key)
        historical_ex_date = parse_date(event.get("ex_date"))
        # 회사가 밝힌 인상 계획이 있으면 최근 배당 대신 그 금액(2026-12-15, WM 2027년 분기 $1.0325) — 날짜는 여전히 추정이다.
        plan = _planned_amount((plans or {}).get(event["ticker"]), estimated_pay_date, latest_date)
        planned = (
            {"plan": {"previous_amount": amount, "announced_date": plan.get("announced_date"),
                      "source": plan.get("source"), "ref": plan.get("ref")}}
            if plan else {}
        )
        if plan:
            amount = float(plan["amount"])
        estimates.append(
            {
                **planned,
                "ticker": event["ticker"],
                "ex_date": add_one_year(historical_ex_date).isoformat() if historical_ex_date else None,
                "pay_date": estimated_pay_date.isoformat(),
                "ex_date_estimated": historical_ex_date is not None,
                "pay_date_estimated": True,
                "amount": amount,
                "currency": currency,
                "source": "estimated-history",
            }
        )
    return estimates


def _distinct_actual_events(event_rows) -> list[dict]:
    """종목별로 같은 배당의 이중 저장(교차통화·같은 출처 복제·분할 미반영 사본·출처 간 같은 금액)을 먼저 걷어 낸다.
    남은 같은 출처의 행은 서로 다른 지급(정기+특별 등)이다 — consolidated_dividend_events가 이를 나눠 둔다."""
    by_ticker: dict[str, list[dict]] = {}
    for row in event_rows:
        event = {"record_date": None, "declaration_date": None, **dict(row)}
        by_ticker.setdefault(event["ticker"], []).append(event)
    result: list[dict] = []
    for events in by_ticker.values():
        events.sort(key=lambda event: entitlement_date(event) or date.min)
        result.extend(dedupe_dividend_event_rows(events))
    # 예전 입력 순서(지급일·없으면 배당락일, 종목)를 지킨다 — 같은 달에서는 먼저 온 행이 기준이 된다.
    result.sort(key=lambda event: (str(event.get("pay_date") or event.get("ex_date") or "")[:10], event["ticker"]))
    return result


def _month_slot(slots: list[dict], candidate: dict) -> dict | None:
    """같은 종목·같은 달에서 candidate가 합쳐질 칸. None이면 별도 지급으로 새 칸을 만든다.

    - 추정(estimated-*)·금액 없는 행은 첫 칸을 보충한다(예전과 같다).
    - 실제 금액이 있는 행은 그 출처가 아직 없는 칸 중 금액이 가장 가까운 칸에 합친다(출처 간 금액이 조금 다른 같은 배당).
      모든 칸에 같은 출처가 이미 있으면 그 출처가 같은 달에 따로 준 배당(정기+특별, 2026-11-11 사용자 지시로 분리)이다."""
    if not slots:
        return None
    amount = float_value(candidate.get("amount"))
    source = str(candidate.get("source") or "")
    if amount is None or source.startswith("estimated"):
        return slots[0]
    open_slots = [slot for slot in slots if source not in slot["_sources"]]
    if not open_slots:
        return None

    def distance(slot: dict) -> float:
        current = float_value(slot.get("amount"))
        return abs(current - amount) / max(abs(current), abs(amount), 1e-9) if current is not None else 0.0

    return min(open_slots, key=distance)


def consolidated_dividend_events(event_rows, history_rows, plans: dict | None = None) -> list[dict]:
    start = today() - timedelta(days=DIVIDEND_LOOKBACK_DAYS)
    end = today() + timedelta(days=DIVIDEND_LOOKAHEAD_DAYS)
    grouped: dict[tuple[str, int, int], list[dict]] = {}
    monthly_tickers = monthly_distribution_tickers(history_rows)
    actual_events = _distinct_actual_events(event_rows)
    for event in [*actual_events, *estimated_events(history_rows, start, end, event_rows, plans)]:
        candidate = dict(event)
        apply_jp_pay_date(candidate)
        candidate_amount = float_value(candidate.get("amount"))
        if candidate_amount is None:
            reference = closest_same_period_event(candidate, history_rows)
            if reference:
                candidate["amount"] = reference["amount"]
                candidate["currency"] = candidate["currency"] or reference["currency"]
                candidate["pay_date_estimated"] = True
                candidate["source"] = f"{candidate['source']}+history"
        if candidate.get("pay_date") is None and float_value(candidate.get("amount")) is not None:
            candidate["pay_date"] = candidate.get("ex_date")
            candidate["pay_date_estimated"] = True
        if str(candidate.get("source") or "").startswith("estimated-history"):
            candidate["pay_date_estimated"] = True
        apply_monthly_kr_pay_date(candidate, monthly_tickers)
        schedule_date = event_schedule_date(candidate)
        if not schedule_date:
            continue
        key = (candidate["ticker"], schedule_date.year, schedule_date.month)
        slots = grouped.setdefault(key, [])
        current = _month_slot(slots, candidate)
        if current is None:
            candidate["_sources"] = {str(candidate.get("source") or "")}
            slots.append(candidate)
            continue
        current["_sources"].add(str(candidate.get("source") or ""))
        current_amount = float_value(current.get("amount"))
        next_amount = float_value(candidate.get("amount"))
        if current_amount is None and next_amount is not None:
            current["amount"] = candidate["amount"]
            current["currency"] = current["currency"] or candidate["currency"]
            current["pay_date"] = current.get("pay_date") or candidate.get("pay_date")
            current["pay_date_estimated"] = current.get("pay_date_estimated") or candidate.get("pay_date_estimated")
            current["source"] = f"{current['source']}+history" if "history" not in str(current.get("source")) else current["source"]
        if not current.get("ex_date") and candidate.get("ex_date"):
            current["ex_date"] = candidate["ex_date"]
            current["ex_date_estimated"] = bool(candidate.get("ex_date_estimated"))
    events = [slot for slots in grouped.values() for slot in slots]
    for event in events:
        event.pop("_sources", None)
    return events
