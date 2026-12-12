from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from html import unescape
from pathlib import Path
from typing import Any

from .constants import KOREAN_SUFFIXES, BROWSER_USER_AGENT
from .dates import now_kst_text, positive_float, to_iso_text, today_kst
from .dividend_pipeline import normalize_dividend_events
from .dividend_schedule import previous_kr_business_day
from .opendart_dividends import fetch_opendart_dividends, is_opendart_candidate
from .paths import KST
from .tickers import normalize_yfinance_symbol, ticker_currency

# 일배치는 하루 한 번 같은 시각(07:17)에 돈다. 기준이 24시간이면 전날 찍은 시각이 '23시간 59분 전'이라
# 아직 신선하다고 걸러져 하루 걸러 한 번만 실제로 수집됐다(2026-11-17~12-12 로그: 07:19 종료와 08:45 종료가 번갈아).
# 실적일(collect_prices --earnings-max-age-hours, 2026-11-25)과 같은 12시간으로 맞춘다.
DIVIDEND_CACHE_HOURS = 12
NASDAQ_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
    "User-Agent": BROWSER_USER_AGENT,
}
KIND_USER_AGENT = BROWSER_USER_AGENT
STOCKANALYSIS_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "User-Agent": BROWSER_USER_AGENT,
}
CURRENCY_SYMBOLS = {
    "$": "USD",
    "€": "EUR",
    "¥": "JPY",
    "₩": "KRW",
}


# 공용 헬퍼 위임 (중복 제거). 사이트별 포맷 파서는 아래에 그대로 둔다.
_today = today_kst
_now_text = now_kst_text
_date_text = to_iso_text
_float_value = positive_float


def _date_from_us_text(value: str | None) -> str | None:
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%m/%d/%Y").strftime("%Y-%m-%d")
    except ValueError:
        return None


def _date_from_short_month_text(value: str | None) -> str | None:
    if not value:
        return None
    text = value.strip()
    if text.lower() in {"n/a", "na", "-", "—"}:
        return None
    for fmt in ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _date_from_kr_text(value: str | None) -> str | None:
    if not value:
        return None
    text = value.strip()
    for fmt in ("%Y/%m/%d", "%Y.%m.%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _amount_from_text(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value)
    text = re.sub(r"[^0-9.\-]", "", text)
    return _float_value(text)


def _currency_from_amount_text(value: Any, fallback: str) -> str:
    text = str(value or "").strip()
    return CURRENCY_SYMBOLS.get(text[:1], fallback)


def _fetch_text(url: str, headers: dict[str, str]) -> str:
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=12) as resp:
        return resp.read().decode("utf-8", "ignore")


def _cache_due(fetched_at: str | None) -> bool:
    if not fetched_at:
        return True
    try:
        fetched = datetime.strptime(fetched_at, "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST)
    except ValueError:
        return True
    return datetime.now(KST) - fetched > timedelta(hours=DIVIDEND_CACHE_HOURS)


# ── Polygon.io (미국 배당 권위 소스) ────────────────────────────────────────
# 무료 티어 분당 5콜 제한이라 호출을 자체 스로틀링한다. 선언일·기준일·미래
# 확정분까지 제공해 yahoo/stockanalysis/nasdaq 조합보다 풍부.
POLYGON_ENV_PATH = Path.home() / ".hermes" / "polygon.env"
POLYGON_MAX_PER_MIN = 5
POLYGON_DIVIDENDS_URL = "https://api.polygon.io/v3/reference/dividends"
# 미국 종목 한 개에 12초(분당 5콜)라 417종목을 매일 다 물으면 84분이다(2026-12-13 실측 91분, 크론 한도 120분).
# 그래서 매일은 '최근 선언된 배당 전체'를 티커 조건 없이 한두 번에 받아(2026-12-13: 10일치 836건 = 1콜)
# 새 선언이 있는 종목만 종목별로 다시 받고, 나머지는 일주일에 한 번씩 요일을 나눠 전체 재수집한다(dividend_refresh).
POLYGON_FEED_DAYS = 14               # 선언일 기준 조회 창 — 며칠 빠진 실행이 있어도 겹치게
POLYGON_FEED_MAX_PAGES = 6           # 이보다 길면 조회 실패로 보고 종목별 전체 수집으로 물러난다
POLYGON_FULL_REFRESH_DAYS = 7        # 종목별 전체 재수집 주기(요일 나눔)
POLYGON_FULL_REFRESH_MAX_AGE_DAYS = 9   # 실행이 빠져 제 요일을 놓쳤을 때의 상한
_polygon_key_cache: str | None = None
_polygon_call_times: list[float] = []


def _polygon_api_key() -> str | None:
    global _polygon_key_cache
    if _polygon_key_cache is not None:
        return _polygon_key_cache or None
    key = os.environ.get("POLYGON_API_KEY", "").strip()
    if not key and POLYGON_ENV_PATH.exists():
        try:
            for line in POLYGON_ENV_PATH.read_text().splitlines():
                line = line.strip()
                if line.startswith("POLYGON_API_KEY="):
                    key = line.split("=", 1)[1].strip()
                    break
        except Exception:
            key = ""
    _polygon_key_cache = key
    return key or None


def _polygon_throttle() -> None:
    """분당 POLYGON_MAX_PER_MIN 콜을 넘지 않도록 필요한 만큼 대기 (배치 전용)."""
    now = time.monotonic()
    while _polygon_call_times and now - _polygon_call_times[0] >= 60:
        _polygon_call_times.pop(0)
    if len(_polygon_call_times) >= POLYGON_MAX_PER_MIN:
        wait = 60 - (now - _polygon_call_times[0]) + 0.5
        if wait > 0:
            time.sleep(wait)
        now = time.monotonic()
        while _polygon_call_times and now - _polygon_call_times[0] >= 60:
            _polygon_call_times.pop(0)
    _polygon_call_times.append(time.monotonic())


def _polygon_candidate(ticker: str) -> bool:
    return ticker_currency(ticker) == "USD" and "." not in ticker and ticker != "BTC"


def _source_attempt_due(source: str, status: str | None) -> bool:
    text = status or ""
    return source not in text or f"{source}_error" in text


def _polygon_attempt_due(ticker: str, status: str | None) -> bool:
    return bool(_polygon_api_key()) and _polygon_candidate(ticker) and _source_attempt_due("polygon", status)


def _fetch_polygon_dividends(ticker: str) -> list[dict]:
    key = _polygon_api_key()
    if not key:
        return []
    params = urllib.parse.urlencode({"ticker": ticker, "limit": 1000, "apiKey": key})
    req = urllib.request.Request(
        f"{POLYGON_DIVIDENDS_URL}?{params}",
        headers={"Accept": "application/json", "User-Agent": "portfolio-dividends/1.0"},
    )
    _polygon_throttle()
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [event for event in (_polygon_event(row, ticker) for row in data.get("results") or []) if event]


def _polygon_event(row: dict, ticker: str) -> dict | None:
    ex_date = row.get("ex_dividend_date")
    if not ex_date:
        return None
    return {
        "ticker": ticker,
        "ex_date": ex_date,
        "pay_date": row.get("pay_date"),
        "declaration_date": row.get("declaration_date"),
        "record_date": row.get("record_date"),
        "amount": _float_value(row.get("cash_amount")),
        "currency": row.get("currency") or "USD",
        "source": "polygon",
    }


def fetch_polygon_recent_declarations(days: int = POLYGON_FEED_DAYS) -> dict[str, list[dict]]:
    """최근 days일 안에 선언된 배당 전부 → {티커: [이벤트]}. 티커 조건 없는 조회라 한두 콜이면 끝난다.
    키가 없거나 응답이 이상하거나 쪽수가 상한을 넘으면 예외 — 호출부가 종목별 전체 수집으로 물러난다."""
    key = _polygon_api_key()
    if not key:
        raise RuntimeError("polygon api key missing")
    since = (today_kst() - timedelta(days=days)).isoformat()
    url = f"{POLYGON_DIVIDENDS_URL}?" + urllib.parse.urlencode({
        "declaration_date.gte": since, "limit": 1000, "order": "asc", "sort": "declaration_date", "apiKey": key,
    })
    by_ticker: dict[str, list[dict]] = {}
    for _page in range(POLYGON_FEED_MAX_PAGES):
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "portfolio-dividends/1.0"})
        _polygon_throttle()
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        results = data.get("results")
        if not isinstance(results, list):
            raise RuntimeError(f"polygon feed: unexpected response ({data.get('status')})")
        for row in results:
            ticker = str(row.get("ticker") or "").upper()
            event = _polygon_event(row, ticker) if ticker else None
            if event:
                by_ticker.setdefault(ticker, []).append(event)
        next_url = data.get("next_url")
        if not next_url:
            return by_ticker
        url = next_url + ("&" if "?" in next_url else "?") + urllib.parse.urlencode({"apiKey": key})
    raise RuntimeError(f"polygon feed: more than {POLYGON_FEED_MAX_PAGES} pages")


POLYGON_TICKER_URL = "https://api.polygon.io/v3/reference/tickers/{ticker}"


def fetch_polygon_list_date(ticker: str) -> tuple[str | None, str]:
    """(상장일, 상태). 상태: 'ok' 상장일 있음 · 'none' 응답에 상장일 없음/미등록(404) —
    둘 다 확정이라 다시 묻지 않는다 · 'error' 일시 실패(다음에 재시도) · 'nokey'."""
    key = _polygon_api_key()
    if not key:
        return None, "nokey"
    url = POLYGON_TICKER_URL.format(ticker=urllib.parse.quote(ticker)) + "?" + urllib.parse.urlencode({"apiKey": key})
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "portfolio-dividends/1.0"})
    _polygon_throttle()
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return None, "none" if exc.code == 404 else "error"
    except (OSError, ValueError):
        return None, "error"
    list_date = str((data.get("results") or {}).get("list_date") or "")[:10]
    return (list_date, "ok") if len(list_date) == 10 else (None, "none")


def _nasdaq_candidate(ticker: str) -> bool:
    return ticker_currency(ticker) == "USD" and "." not in ticker


# StockAnalysis는 해외 거래소도 /quote/{거래소}/{코드}/ 경로로 배당 이력을 준다.
# yfinance 이력이 주지 않는 **지급일**이 여기엔 들어 있다(닌텐도 중간배당 실측:
# 2025-09-29 배당락 → 2025-12-01 지급. 관례 추정(+3개월 말일)은 12-30으로 4주 틀렸다).
# 다만 **금액은 분할 미보정**이다(닌텐도 2022-09-29 630엔 = 10:1 분할 전 기준,
# yfinance는 63엔). 그래서 해외는 이벤트를 통째로 들이지 않고 **지급일만** 옮긴다.
# 한국도 포함한다(2026-09-17) — OpenDART/KIND가 주는 지급예정일은 최근분뿐이고
# 과거분(yfinance kr-history 1,024건)은 전부 비어 있었다. 지급일만 채우므로
# 권위 소스가 이미 넣은 값은 건드리지 않는다. 코스피는 krx, 코스닥은 kosdaq 경로.
STOCKANALYSIS_EXCHANGES = {
    ".T": "tyo", ".TW": "tpe", ".DE": "etr", ".PA": "epa", ".L": "lon",
    ".MI": "bit", ".ST": "sto", ".OL": "osl", ".MC": "bme", ".SS": "sha", ".SZ": "shz",
    ".KS": "krx", ".KQ": "kosdaq",
}


def _stockanalysis_exchange(ticker: str) -> str | None:
    symbol = str(ticker or "").upper()
    if "." not in symbol:
        return None
    return STOCKANALYSIS_EXCHANGES.get(symbol[symbol.rindex("."):])


_stockanalysis_candidate = _polygon_candidate     # 둘 다 '미국 상장 달러 종목'


def _kr_dividend_candidate(ticker: str) -> bool:
    return ticker_currency(ticker) == "KRW" and ticker.upper().endswith(KOREAN_SUFFIXES)


def _nasdaq_attempt_due(ticker: str, status: str | None) -> bool:
    return _nasdaq_candidate(ticker) and _source_attempt_due("nasdaq", status)


def _stockanalysis_attempt_due(ticker: str, status: str | None) -> bool:
    return _stockanalysis_candidate(ticker) and _source_attempt_due("stockanalysis", status)


def _opendart_attempt_due(ticker: str, status: str | None) -> bool:
    return is_opendart_candidate(ticker) and _source_attempt_due("opendart", status)


def _kr_history_attempt_due(ticker: str, status: str | None) -> bool:
    return _kr_dividend_candidate(ticker) and _source_attempt_due("kr_history", status)


NASDAQ_NONCASH_MULTIPLE = 40


def _fetch_nasdaq_dividends(ticker: str) -> list[dict]:
    url = f"https://api.nasdaq.com/api/quote/{ticker}/dividends?assetclass=stocks"
    headers = {
        **NASDAQ_HEADERS,
        "Referer": f"https://www.nasdaq.com/market-activity/stocks/{ticker.lower()}/dividend-history",
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=12) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    rows = (((payload.get("data") or {}).get("dividends") or {}).get("rows") or [])
    events = []
    amounts = sorted(
        value for value in (_amount_from_text(row.get("amount")) for row in rows) if value and value > 0
    )
    typical = amounts[len(amounts) // 2] if amounts else None
    for row in rows:
        ex_date = _date_from_us_text(row.get("exOrEffDate"))
        amount = _amount_from_text(row.get("amount"))
        if not ex_date or amount is None:
            continue
        dividend_type = str(row.get("type") or "").lower()
        if dividend_type and "cash" not in dividend_type:
            continue
        # 분사 분배(HON 2026-06-29 110.505달러 = 항공 사업 주식 가치)를 'Cash'로 적어 준다 —
        # 통상 배당의 40배가 넘는 건은 현금배당이 아니다(2026-10-30). 특별배당은 그 안에 든다(COST 15×).
        if typical and amount > NASDAQ_NONCASH_MULTIPLE * typical:
            continue
        events.append(
            {
                "ticker": ticker,
                "ex_date": ex_date,
                "pay_date": _date_from_us_text(row.get("paymentDate")),
                "amount": amount,
                "currency": row.get("currency") or "USD",
                "source": "nasdaq",
            }
        )
    return events


# ── KRX KIND: 한국 ETF 분배금 (SEIBRO 대체) ──────────────────────────────────
# SEIBRO selectCompanySchedule.do가 더 이상 분배일정 테이블을 주지 않아(타임아웃/
# 랜딩 페이지) KIND 'ETF이익금분배신고(분배금안내)' 공시에서 기준일·지급일·주당
# 분배금을 확정값으로 받는다. 종목명으로 분배금 공시를 찾고 → 일괄공시 문서를 열어
# → ISIN에 6자리 코드가 들어간 해당 종목 행을 뽑는다. 일괄공시 1건이 다수 ETF를
# 담으므로 문서는 접수번호(acptno) 기준으로 메모이즈해 종목 간 재사용한다.
KIND_BASE = "https://kind.krx.co.kr"
KIND_DISCLOSURE_URL = f"{KIND_BASE}/disclosure/disclosurebystocktype.do"
KIND_VIEWER_URL = f"{KIND_BASE}/common/disclsviewer.do"
KIND_ETF_ENTRY = f"{KIND_DISCLOSURE_URL}?method=searchDisclosureByStockTypeEtf"
KIND_HISTORY_LOOKBACK_DAYS = 200   # 최근 ~6개월 확정분(기준일·지급일·금액)
KIND_LOOKAHEAD_DAYS = 20           # 공시는 기준일 ~3영업일 전 → 임박 확정분 포착

_kind_opener_cache: list = []
_kind_doc_cache: dict[str, list[dict]] = {}


def _kind_opener():
    if not _kind_opener_cache:
        import http.cookiejar

        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        opener.addheaders = [("User-Agent", KIND_USER_AGENT)]
        try:
            opener.open(KIND_ETF_ENTRY, timeout=12).read()   # JSESSIONID 적재
        except Exception:
            pass
        _kind_opener_cache.append(opener)
    return _kind_opener_cache[0]


def _kind_form_post(url: str, params: dict, referer: str, timeout: int = 15) -> str:
    data = urllib.parse.urlencode(params, encoding="utf-8").encode("utf-8")
    req = urllib.request.Request(
        url, data=data,
        headers={
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Referer": referer,
            "X-Requested-With": "XMLHttpRequest",
        },
    )
    with _kind_opener().open(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def _kind_cells(row_html: str) -> list[str]:
    return [
        unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", cell))).strip()
        for cell in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row_html, re.DOTALL)
    ]


def _kind_distribution_acptnos(name: str, start: str, end: str) -> list[str]:
    html = _kind_form_post(
        KIND_DISCLOSURE_URL,
        {
            "method": "searchDisclosureByStockTypeEtfSub",
            "forward": "disclosurebystocktype_etf_sub",
            "etfIsuSrtNm": name,        # 정확한 종목명 단독 필터가 유일하게 동작(코드 필터는 0건)
            "reportNm": "분배금",
            "fromDate": start,
            "toDate": end,
            "currentPageSize": "100",
            "pageIndex": "1",
            "orderMode": "1",
            "orderStat": "D",
        },
        referer=KIND_ETF_ENTRY,
    )
    acptnos: list[str] = []
    for match in re.finditer(r"openDisclsViewer\('(\d{14})'", html):
        if match.group(1) not in acptnos:
            acptnos.append(match.group(1))
    return acptnos


def _kind_document_rows(acptno: str) -> list[dict]:
    """일괄공시 문서 → [{isin,name,record_date,pay_date,amount}]. acptno 기준 메모이즈."""
    if acptno in _kind_doc_cache:
        return _kind_doc_cache[acptno]
    rows: list[dict] = []
    try:
        opener = _kind_opener()
        viewer = opener.open(
            f"{KIND_VIEWER_URL}?method=search&acptno={acptno}&docno=&viewerhost=&viewerport=",
            timeout=15,
        ).read().decode("utf-8", "replace")
        doc_nos = [n for n in dict.fromkeys(re.findall(r"\d{14}", viewer)) if n != acptno]
        for doc_no in doc_nos:
            stub = _kind_form_post(
                KIND_VIEWER_URL,
                {"method": "searchContents", "docNo": doc_no, "acptNo": acptno, "viewerHost": "", "viewerPort": ""},
                referer=KIND_VIEWER_URL,
            )
            path = re.search(r"setPath\('[^']*','([^']+\.html?)'", stub)
            if not path:
                continue
            doc_url = path.group(1)
            if doc_url.startswith("/"):
                doc_url = KIND_BASE + doc_url
            raw = opener.open(
                urllib.request.Request(doc_url, headers={"Referer": KIND_VIEWER_URL}), timeout=15
            ).read()
            text = None
            for enc in ("utf-8", "euc-kr", "cp949"):
                try:
                    text = raw.decode(enc)
                    break
                except Exception:
                    continue
            if text is None:
                continue
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.DOTALL):
                cells = _kind_cells(tr)
                # 행 구조: ISIN · 종목약명 · 지급기준일 · 지급예정일 · 분배금(원) · 기타
                if len(cells) >= 5 and re.match(r"KR[0-9A-Z]{10}", cells[0]):
                    rows.append({
                        "isin": cells[0],
                        "name": cells[1],
                        "record_date": _date_from_kr_text(cells[2]),
                        "pay_date": _date_from_kr_text(cells[3]),
                        "amount": _amount_from_text(cells[4]),
                    })
    except Exception as exc:
        print(f"[dividends] {acptno} kind-doc failed: {type(exc).__name__}: {exc}")
        return rows
    _kind_doc_cache[acptno] = rows
    return rows


_KRX_SHORT_CODE = re.compile(r"[0-9A-Z]{6}")   # 신규 ETF는 0167Z0처럼 영숫자 단축코드


def _kind_candidate(ticker: str) -> bool:
    return _kr_dividend_candidate(ticker) and bool(_KRX_SHORT_CODE.fullmatch(ticker.split(".", 1)[0].upper()))


def _kind_attempt_due(ticker: str, status: str | None) -> bool:
    return _kind_candidate(ticker) and _source_attempt_due("kind", status)


def _fetch_kind_etf_dividends(ticker: str, name: str | None) -> list[dict]:
    code = ticker.split(".", 1)[0].upper()
    if not name or not _KRX_SHORT_CODE.fullmatch(code):
        return []
    today = _today()
    start = (today - timedelta(days=KIND_HISTORY_LOOKBACK_DAYS)).isoformat()
    end = (today + timedelta(days=KIND_LOOKAHEAD_DAYS)).isoformat()
    events: dict[str, dict] = {}
    for acptno in _kind_distribution_acptnos(name, start, end):
        for row in _kind_document_rows(acptno):
            if code not in row["isin"] or row["amount"] is None or not row["record_date"]:
                continue
            record = date.fromisoformat(row["record_date"])
            # yfinance 관례에 맞춰 ex_date = 배당기준일 직전 영업일 (병합 시 정렬·중복억제).
            ex = previous_kr_business_day(record)
            ex_text = ex.isoformat()
            events[ex_text] = {
                "ticker": ticker,
                "ex_date": ex_text,
                "record_date": row["record_date"],
                "pay_date": row["pay_date"],
                "amount": row["amount"],
                "currency": "KRW",
                "source": "kind",
            }
    return sorted(events.values(), key=lambda event: event["ex_date"])


def _stockanalysis_urls(ticker: str) -> tuple[str, ...]:
    exchange = _stockanalysis_exchange(ticker)
    if exchange:
        # 종목코드에서 접미사를 떼고 거래소 경로에 붙인다(7974.T → tyo/7974).
        # 스웨덴 등 복수 종류주는 야후가 하이픈, StockAnalysis는 점을 쓴다
        # (SAAB-B.ST → sto/SAAB.B). 하이픈 그대로 두면 404.
        code = ticker[:ticker.rindex(".")].replace("-", ".")
        return (f"https://stockanalysis.com/quote/{exchange}/{code}/dividend/",)
    symbol = ticker.lower()
    return (
        f"https://stockanalysis.com/stocks/{symbol}/dividend/",
        f"https://stockanalysis.com/etf/{symbol}/dividend/",
    )


def _js_string_field(text: str, key: str) -> str | None:
    match = re.search(rf"{re.escape(key)}:\"((?:\\.|[^\"])*)\"", text)
    if not match:
        return None
    return bytes(match.group(1), "utf-8").decode("unicode_escape")


def _fetch_stockanalysis_dividends(ticker: str) -> list[dict]:
    fallback_currency = ticker_currency(ticker)
    html = ""
    last_error: Exception | None = None
    for url in _stockanalysis_urls(ticker):
        try:
            html = _fetch_text(url, STOCKANALYSIS_HEADERS)
            if "history:[" in html:
                break
        except urllib.error.HTTPError as exc:
            # 배당 내역 페이지가 없는 무배당주·미지원 티커는 StockAnalysis가
            # 404를 반환한다. 이는 수집 장애가 아니라 빈 결과다. 두 후보
            # (주식/ETF)가 모두 404인 경우 stockanalysis0으로 기록한다.
            if exc.code == 404:
                continue
            last_error = exc
        except Exception as exc:
            last_error = exc
            continue
    if "history:[" not in html:
        if last_error is not None:
            raise last_error
        return []

    block_match = re.search(r"history:\[(.*?)\],chartData:", html, re.DOTALL)
    if not block_match:
        return []
    events = []
    for row_match in re.finditer(r"\{([^{}]+)\}", block_match.group(1)):
        row = row_match.group(1)
        ex_date = _date_from_short_month_text(_js_string_field(row, "dt"))
        amount_text = _js_string_field(row, "amt")
        amount = _amount_from_text(amount_text)
        if not ex_date or amount is None:
            continue
        events.append(
            {
                "ticker": ticker,
                "ex_date": ex_date,
                "pay_date": _date_from_short_month_text(_js_string_field(row, "pay")),
                "amount": amount,
                "currency": _currency_from_amount_text(amount_text, fallback_currency),
                "source": "stockanalysis",
            }
        )
    return events


def _fetch_yahoo_dividends(ticker: str) -> list[dict]:
    import yfinance as yf

    symbol = normalize_yfinance_symbol(ticker) or ticker
    stock = yf.Ticker(symbol)
    currency = ticker_currency(ticker)
    events: dict[str, dict] = {}

    # 배당 상세 팝업은 최근 10년 이력만 보여준다. 18개월은 너무 짧고,
    # max는 불필요하게 오래된 분할/배당 이력을 끌어온다.
    hist = stock.history(period="10y", actions=True)
    if hist is not None and not hist.empty and "Dividends" in hist:
        dividends = hist[hist["Dividends"].fillna(0) > 0]["Dividends"]
        for idx, amount in dividends.items():
            ex_date = _date_text(idx)
            amount_value = _float_value(amount)
            if ex_date and amount_value:
                events[ex_date] = {
                    "ticker": ticker,
                    "ex_date": ex_date,
                    "pay_date": None,
                    "amount": amount_value,
                    "currency": currency,
                    "source": "yf-history",
                }

    try:
        calendar = stock.calendar or {}
    except Exception:
        calendar = {}
    ex_date = _date_text(calendar.get("Ex-Dividend Date"))
    pay_date = _date_text(calendar.get("Dividend Date"))
    if ex_date:
        last_amount = None
        if events:
            last_amount = events[sorted(events)[-1]].get("amount")
        event = events.get(ex_date) or {
            "ticker": ticker,
            "ex_date": ex_date,
            "amount": last_amount,
            "currency": currency,
            "source": "yf-calendar",
        }
        # 캘린더의 'Dividend Date'가 지난 회차 지급일인 채 남아 있을 때가 있다(RO.SW 2026-03-12 배당락에
        # 2025-03-31 지급) — 배당락일보다 앞선 지급일은 버린다(2026-10-30).
        if pay_date and pay_date < ex_date:
            pay_date = None
        event["pay_date"] = pay_date or event.get("pay_date")
        event["source"] = "yf-calendar"
        events[ex_date] = event

    return list(events.values())


def _source_error(source: str, ticker: str, exc: Exception) -> str:
    """소스별 수집 실패를 상태문자열+로그 한 줄로 남긴다 (launchd 로그로 추적 가능).
    상태는 'xxx_error(TypeName)' 형태 — 진단의 LIKE '%_error%' 매칭 유지."""
    print(f"[dividends] {ticker} {source} failed: {type(exc).__name__}: {exc}")
    return f"{source}_error({type(exc).__name__})"


def _collect_source(
    ticker: str,
    label: str,
    fetcher,
    events: dict[str, dict],
    sources: list[str],
) -> None:
    try:
        fetched = fetcher(ticker)
        sources.append(label if fetched else f"{label}0")
        for event in fetched:
            if event.get("ex_date"):
                events[event["ex_date"]] = event
    except Exception as exc:
        sources.append(_source_error(label, ticker, exc))


def _apply_stockanalysis_pay_dates(
    ticker: str, events: dict[str, dict], sources: list[str],
) -> None:
    """해외 종목의 빈 지급일을 StockAnalysis 값으로 채운다(금액·기준일은 손대지 않는다).

    배당락일이 하루씩 어긋나는 원천 차이를 감안해 ±3일까지 같은 회차로 본다.
    이미 지급일이 있는 회차(야후 캘린더가 준 다가올 1건 등)는 덮어쓰지 않는다.
    """
    try:
        fetched = _fetch_stockanalysis_dividends(ticker)
    except Exception as exc:
        sources.append(_source_error("sa_paydate", ticker, exc))
        return
    pay_dates: list[tuple[date, str]] = []
    for event in fetched:
        ex_text, pay_text = event.get("ex_date"), event.get("pay_date")
        if not ex_text or not pay_text:
            continue
        try:
            pay_dates.append((date.fromisoformat(ex_text), pay_text))
        except ValueError:
            continue
    if not pay_dates:
        sources.append("sa_paydate0")
        return
    filled = 0
    for ex_text, event in events.items():
        if event.get("pay_date"):
            continue
        try:
            ex_date = date.fromisoformat(ex_text)
        except ValueError:
            continue
        match = min(pay_dates, key=lambda item: abs((item[0] - ex_date).days))
        if abs((match[0] - ex_date).days) <= 3:
            event["pay_date"] = match[1]
            filled += 1
    sources.append("sa_paydate" if filled else "sa_paydate0")


def _near_dates(known: list[date], ex_date_text: str, days: int = 4) -> bool:
    """ex_date가 이미 확보한 권위 소스 배당락일과 ±days일 안인가 — 소스별 관례차로 생기는 근접 중복 판정."""
    if not known:
        return False
    try:
        day = date.fromisoformat(ex_date_text)
    except ValueError:
        return False
    return any(abs((day - other).days) <= days for other in known)


def _fetch_dividends(ticker: str, name: str | None = None) -> tuple[list[dict], str]:
    events: dict[str, dict] = {}
    sources = []
    if _kr_dividend_candidate(ticker):
        # OpenDART(현금배당결정 공시) = 한국 배당 권위 소스. 확정 주당배당금·
        # 배당기준일·지급예정일을 먼저 깔고(미래 확정분 포함), KIND/yfinance는
        # OpenDART와 ±4일 내 겹치지 않는 ex_date만 보강(중복 방지).
        opendart_ex_dates: list[date] = []
        if is_opendart_candidate(ticker):
            try:
                opendart_events = fetch_opendart_dividends(ticker)
                sources.append("opendart" if opendart_events else "opendart0")
                for event in opendart_events:
                    if event.get("ex_date"):
                        events[event["ex_date"]] = event
                        try:
                            opendart_ex_dates.append(date.fromisoformat(event["ex_date"]))
                        except ValueError:
                            pass
            except Exception as exc:
                sources.append(_source_error("opendart", ticker, exc))

        # KIND ETF 분배금 공시 = ETF 권위 소스(기준일·지급일·주당분배금 확정값).
        # opendart와 ±4일 내 겹치지 않는 ex_date만 덮어쓴다.
        kind_ex_dates: list[date] = []
        try:
            kind_events = _fetch_kind_etf_dividends(ticker, name)
            sources.append("kind" if kind_events else "kind0")
            for event in kind_events:
                ex = event.get("ex_date")
                if ex and not _near_dates(opendart_ex_dates, ex):
                    events[ex] = event
                    try:
                        kind_ex_dates.append(date.fromisoformat(ex))
                    except ValueError:
                        pass
        except Exception as exc:
            sources.append(_source_error("kind", ticker, exc))

        try:
            history_events = [
                event for event in _fetch_yahoo_dividends(ticker)
                if event.get("source") == "yf-history" and event.get("amount") is not None
            ]
            sources.append("kr_history" if history_events else "kr_history0")
            for event in history_events:
                ex = event.get("ex_date")
                # KIND 윈도 밖(과거)만 yfinance로 보강 — 최근분은 KIND가 권위.
                if ex and not _near_dates(opendart_ex_dates, ex) and not _near_dates(kind_ex_dates, ex):
                    events.setdefault(ex, {
                        **event,
                        "source": "kr-history",
                    })
        except Exception as exc:
            sources.append(_source_error("kr_history", ticker, exc))
    else:
        _collect_source(ticker, "yahoo", _fetch_yahoo_dividends, events, sources)

    if _stockanalysis_candidate(ticker):
        _collect_source(ticker, "stockanalysis", _fetch_stockanalysis_dividends, events, sources)
    elif _stockanalysis_exchange(ticker):
        _apply_stockanalysis_pay_dates(ticker, events, sources)

    if _nasdaq_candidate(ticker):
        _collect_source(ticker, "nasdaq", _fetch_nasdaq_dividends, events, sources)

    # Polygon: 권위 소스이므로 마지막에 같은 ex_date를 덮어써 선언일/기준일/미래
    # 확정분까지 채운다. (분당 5콜 스로틀은 _fetch_polygon_dividends 내부 처리)
    if _polygon_candidate(ticker) and _polygon_api_key():
        _collect_source(ticker, "polygon", _fetch_polygon_dividends, events, sources)

    return normalize_dividend_events(ticker, _drop_shadowed_calendar_events(events)), "+".join(sources) or "none"


def _drop_shadowed_calendar_events(events: dict[str, dict]) -> list[dict]:
    """야후 캘린더가 폴리곤과 하루 다른 배당락일로 같은 배당을 또 주면(TGT·PCAR 2026-11) 캘린더 행을 버린다.
    캘린더 행은 지급일이 지난 회차 것일 때도 있어(TGT 11-11 배당락에 09-01 지급) 남기면 해로울 뿐이다."""
    confirmed: list[date] = []
    for event in events.values():
        if event.get("source") != "yf-calendar":
            try:
                confirmed.append(date.fromisoformat(str(event.get("ex_date"))))
            except (TypeError, ValueError):
                pass
    kept = []
    for event in events.values():
        if event.get("source") == "yf-calendar" and confirmed:
            try:
                ex = date.fromisoformat(str(event.get("ex_date")))
            except (TypeError, ValueError):
                ex = None
            if ex is not None and any(abs((ex - day).days) <= 3 for day in confirmed):
                continue
        kept.append(event)
    return kept
