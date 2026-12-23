const fmt = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 0 });
const fmt2 = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 2 });
const fmt1 = new Intl.NumberFormat("ko-KR", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
// 가격 자릿수(2026-11-30 사용자 지시 — 종목 전광판과 같게): 원·엔은 정수, 그 밖의 통화는 값 크기와 무관하게 소수 첫째 자리.
// 예전엔 100 이하 가격만 둘째 자리였다. 둘째 자리는 촘촘한 차트 눈금(간격 0.1 미만)에만 쓴다(`chartAxisMoney`).
const priceFineFmt = new Intl.NumberFormat("ko-KR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
// 퍼센트 자릿수 규칙(2026-11-20 사용자 승인 — 디자인 재검토 01): 끝자리 0을 자르지 않는다. 등락률·배당율은 소수 둘째 자리,
// 열마다 정한 자릿수(기간 수익률 0~1자리 등)는 값과 무관하게 그대로 — 3.3%·2.43%가 한 열에 섞여 소수점이 어긋나던 것을 막는다.
// 방향은 어디서나 ▲▼(보합 →) + 색. 부호(−/+)·↑↓로 방향을 적지 않는다(툴팁 문장은 예외).
const pctFmt = new Intl.NumberFormat("ko-KR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
function fixedDigits(value, digits) {
  return Number(value).toLocaleString("ko-KR", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
// 네 자리 이상 값은 소수를 떼어 칸 폭을 지킨다(2026-12-05 사용자 지시 '값의 길이를 고려해 최소 여백 확보') —
// 영업이익률 -120,515.6%·EV/EBITDA -20,712.5 같은 극단값이 칸을 넘쳐 잘렸다. 1,000 미만은 자릿수 그대로.
function compactDigits(value, digits) {
  return Math.abs(Number(value)) >= 1000 ? 0 : digits;
}
const btcQtyFmt = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 8 });
// 수량은 소수 첫째 자리까지(2026-11-30 사용자 지시, 소수 주식 QLD 388.26139 → 388.3). 정수 주식은 끝자리 0을 붙이지 않는다.
// 비트코인만 예외(0.47 BTC가 0.5가 된다) — 거래 화면은 8자리, 보유 표는 둘째 자리 그대로.
const qtyFmt = new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 1 });

// Display-only conversion: keep API cumulative price returns untouched.
function priceReturnCagr(value, years) {
  if (value == null || value === "" || typeof value === "boolean") return null;
  const total = Number(value);
  if (!Number.isFinite(total) || total < -100 || !Number.isFinite(years) || years <= 0) return null;
  return total === -100 ? -100 : Math.expm1(Math.log1p(total / 100) / years) * 100;
}

function esc(v) {
  return String(v ?? "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}
function todayLocal() {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 10);
}
function localDateFromIso(dateText) {
  const text = String(dateText || "");
  if (!/^\d{4}-\d{2}-\d{2}/.test(text)) return null;
  const [year, month, day] = text.slice(0, 10).split("-").map(Number);
  const value = new Date(year, month - 1, day);
  return Number.isNaN(value.getTime()) ? null : value;
}
function earningsDisplayDate(dateText) {
  const date = localDateFromIso(dateText);
  if (!date) return null;
  const today = localDateFromIso(todayLocal());
  const daysPast = today ? Math.floor((today - date) / 86400000) : 0;
  if (daysPast < 3) return { date, estimated: false };
  const estimated = new Date(date);
  while (today && Math.floor((today - estimated) / 86400000) >= 3) {
    estimated.setMonth(estimated.getMonth() + 3);
  }
  return { date: estimated, estimated: true, source: date };
}
function monthDayText(date) {
  return `${String(date.getMonth() + 1).padStart(2, "0")}/${String(date.getDate()).padStart(2, "0")}`;
}
function krw(v) { return krwShort(v); }
function krwShort(v) {
  if (v == null) return "-";
  const abs = Math.abs(v);
  if (abs >= 100000000) return fmt2.format(v / 100000000) + "억";
  if (abs >= 10000) return fmt.format(v / 10000) + "만";
  return fmt.format(v) + "원";
}
function krwRoundedMan(v) {
  if (v == null) return "-";
  const abs = Math.abs(v);
  if (abs >= 100000000) return fmt2.format(v / 100000000) + "억";
  return fmt.format(v / 10000) + "만";
}
function money(v, cur) {
  if (v == null) return '<span class="missing">조회불가</span>';
  if (cur === "KRW") return krwShort(v);
  const prefix = {
    USD: "$",
    EUR: "€",
    JPY: "¥",
    GBP: "£",
    CHF: "CHF ",
    CAD: "C$",
    AUD: "A$",
    SGD: "S$",
    HKD: "HK$",
    TWD: "NT$",
    INR: "₹",
  }[cur] || "";
  return prefix + fmt.format(v);
}
function unitPriceNumberText(v, formatter) {
  const number = Number(v);
  if (!Number.isFinite(number)) return "-";
  return formatter.format(number);
}
// 지수는 통화가 아니라 포인트 — 기호·단위를 붙이지 않는다(2026-12-24). 코스피·코스닥은 둘째 자리, 그 밖은 첫째 자리.
function indexPriceText(ticker, v, formatter = null) {
  const krx = ["KOSPI", "KOSDAQ"].includes(String(ticker).toUpperCase());
  return unitPriceNumberText(v, formatter || (krx ? priceFineFmt : fmt1));
}
function unitMoney(v, cur, ticker = "", formatter = null) {
  if (v == null) return '<span class="missing">조회불가</span>';
  if (ticker && isIndexRow(findTickerMeta(ticker))) return indexPriceText(ticker, v, formatter);
  if (String(ticker).toUpperCase() === "BTC") return `₩${fmt.format(Number(v) / 1000)}K`;
  const text = unitPriceNumberText(v, formatter || (cur === "KRW" || cur === "JPY" ? fmt : fmt1));
  if (cur === "KRW") return text + "원";
  if (cur === "USD") return "$" + text;
  if (cur === "EUR") return "€" + text;
  if (cur === "JPY") return "¥" + text;
  if (cur === "GBP") return "£" + text;
  if (cur === "CHF") return "CHF " + text;
  if (cur === "CAD") return "C$" + text;
  if (cur === "AUD") return "A$" + text;
  if (cur === "SGD") return "S$" + text;
  if (cur === "HKD") return "HK$" + text;
  if (cur === "TWD") return "NT$" + text;
  if (cur === "INR") return "₹" + text;
  return text + " " + cur;
}
function tradeQtyText(qty, ticker = "") {
  const n = Number(qty);
  if (!Number.isFinite(n)) return "-";
  return String(ticker).toUpperCase() === "BTC" ? btcQtyFmt.format(n) : qtyFmt.format(n);
}
// 환율 행: 시세가 곧 "원/외화 1단위" → 통화기호·KRW환산 없이 원 단위로만 표기.
function fxRateText(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return '<span class="missing">조회불가</span>';
  return `${(Math.abs(n) < 100 ? fmt2 : fmt1).format(n)}원`;
}
function currentPriceMarkup(row) {
  if (row.current_price == null) return '<span class="missing">조회불가</span>';
  if (row.category === "fx") return fxRateText(row.current_price);
  return unitMoney(row.current_price, row.currency, row.ticker);
}
function valueMarkup(row) {
  if (row.value == null) return '<span class="missing">조회불가</span>';
  const local = money(row.value, row.currency);
  if (row.currency === "KRW" || !Number.isFinite(row.value_krw)) return local;
  return `<span class="price-cell"><span>${local}</span><span class="krw-sub">(${krw(row.value_krw)})</span></span>`;
}
// 등락 방향의 단일 정의 — 부호로 방향 클래스(up/down/flat)와 화살표(▲/▼/→)를 정한다.
// 0·빈 값·숫자 아님은 모두 보합(flat/→). 색은 CSS 토큰(--up 빨강·--down 파랑)이 맡는다.
// 표·전광판·차트·배당 이력 등 등락을 그리는 모든 곳이 이걸 부른다 — 따로 삼항식을 쓰지 말 것.
function changeDirection(value) {
  const number = Number(value);
  if (!Number.isFinite(number) || number === 0) return { cls: "flat", arrow: "→" };
  return number > 0 ? { cls: "up", arrow: "▲" } : { cls: "down", arrow: "▼" };
}
// 등락률 표기 — 표의 등락 칩과 차트 툴팁이 같은 화살표·자릿수를 쓴다.
// 마크업을 못 쓰는 SVG 툴팁은 parts만 받아 tspan으로 조립한다.
function changePercentParts(pct) {
  if (!Number.isFinite(pct)) return null;
  return { ...changeDirection(pct), text: `${pctFmt.format(Math.abs(pct))}%` };
}
// 기간 수익률 열(perf_*) ↔ 서버 기간 키. 배당 반영 품질 표시에 쓴다.
const PERF_COLUMN_PERIODS = {
  perf_1w: "one_week", perf_1m: "one_month", perf_3m: "three_month", perf_6m: "six_month", perf_ytd: "ytd",
  perf_1y: "one_year", perf_3y: "three_year", perf_5y: "five_year", perf_10y: "ten_year",
};
const PERF_PERIOD_KEYS = Object.values(PERF_COLUMN_PERIODS);
const PERF_PARTIAL_TITLE = "배당 일부만 반영 — 수집된 배당 이력이 이 기간을 다 덮지 못해 실제보다 낮을 수 있음";
// 기간 수익률 칸. 배당 이력이 기간을 덮지 못한 값(품질 P)은 흐리게 하고 이유를 툴팁으로.
function perfText(row, key, digits) {
  const text = signedPercentText(row?.[key], digits);
  if (row?.perf_quality?.[key] !== "P" || text === "-") return text;
  return `<span class="perf-partial" title="${esc(PERF_PARTIAL_TITLE)}">${text}</span>`;
}
function changePercentText(pct, chip = false) {
  const parts = changePercentParts(pct);
  if (!parts) return "-";
  return `<span class="change-cell ${chip ? "pct-chip " : ""}${parts.cls}"><span aria-hidden="true">${parts.arrow}</span>${parts.text}</span>`;
}
// 등락 칩 장 상태 툴팁 — 휴장과 장 종료·개장 전을 같은 문구 규칙으로.
// 차트 시세 표기(app-line-chart.js)도 이 함수를 공유한다.
function sessionNoteTitle(note) {
  const dateText = String(note?.price_date || "").replaceAll("-", ".");
  if (note?.kind === "session_closed") {
    return [dateText ? `${dateText} 종가 기준 등락` : "직전 세션 등락", note.reason || "장 종료"].join(" · ");
  }
  return [dateText ? `${dateText} 기준 등락` : "직전 거래일 등락", note?.reason ? `${note.reason} 휴장` : "휴장"].join(" · ");
}
// 연속 배당 지급·증액 연수 — 미국 상장 전용, 값 없으면 컬럼 자동 숨김.
// floor는 yfinance 이력 한계(1962)에 닿아 실제로는 더 길다는 표시.
// 단위는 '년' 대신 'Y'(2026-09-16 사용자 지시) — 한글 한 글자보다 좁아 열이 덜 밀리고
// 숫자와 같은 라틴 글자라 톤이 고르다. '+'는 이력 한계(1962)로 실제는 더 길다는 표시.
function dividendStreakText(years, floor) {
  const n = Number(years);
  if (years == null || !Number.isFinite(n)) return "-";
  return `${Math.round(n)}Y${floor ? "+" : ""}`;
}

// 등락 칩의 장 상태는 글자 배지 대신 칩 모양으로 보인다(2026-11-20 사용자 지시 — 위첨자 '휴'·'종' 폐지).
// 정규장 진행 중 = 채운 칩(그대로), 장 종료·개장 전 = 테두리만(실선), 휴장 = 테두리만(점선).
// 테두리는 inset 그림자라 칩 크기가 같고 폭도 늘지 않는다. 뜻은 툴팁과 화면낭독용 글자로 남긴다.
function changeMarkup(row) {
  const note = row?.change_session_note;
  const parts = changePercentParts(row?.display_change_pct);
  if (!parts || !note?.label) return changePercentText(row?.display_change_pct, true);
  const closed = note.kind === "session_closed";
  return `<span class="change-cell pct-chip ${parts.cls} ${closed ? "session-closed" : "session-holiday"}" title="${esc(sessionNoteTitle(note))}"><span aria-hidden="true">${parts.arrow}</span>${parts.text}<span class="sr-only"> · ${closed ? "장 종료" : "휴장"}</span></span>`;
}
// 표 로딩 스켈레톤 — colspan 한 셀에 폭 다른 바를 여러 행 깔아 형태를 암시
function skeletonRows(colspan, rows = 8) {
  const widths = [62, 80, 48, 72, 55, 88, 66];
  return Array.from({ length: rows }, (_, i) =>
    `<tr class="skeleton-row"><td colspan="${colspan}"><span class="skeleton-bar" style="width:${widths[i % widths.length]}%"></span></td></tr>`
  ).join("");
}
function extendedChangeText(row) {
  return changePercentText(row.extended_change_pct);
}
// 휴장이라 체결가가 없으면 등락금액은 '없음(-)'이 아니라 확정된 0이다.
// 환율 적용 중이라면 그날 환율이 만든 변동분이 남으므로 그건 평소대로 표기한다.
function changeKrwText(v, { zeroWhenFlat = false } = {}) {
  if (zeroWhenFlat && Number.isFinite(v) && Math.abs(v) <= 10000) {
    return '<span class="change-cell flat"><span aria-hidden="true">\u2192</span>0</span>';
  }
  if (!Number.isFinite(v) || Math.abs(v) <= 10000) return "-";
  const { cls, arrow } = changeDirection(v);
  return `<span class="change-cell ${cls}"><span aria-hidden="true">${arrow}</span>${krwRoundedMan(Math.abs(v))}</span>`;
}
// 계좌표 비중은 소수 첫째 자리까지 고정(2026-11-03 사용자 지시) — 4.3%·12.0%처럼 자릿수를 맞춘다.
function weightText(pct) {
  return Number.isFinite(pct) ? `${fmt1.format(pct)}%` : "-";
}
function earningsText(dateText) {
  const display = earningsDisplayDate(dateText);
  if (!display) return "-";
  const text = monthDayText(display.date);
  if (!display.estimated) return text;
  return `<span class="earnings-estimated" title="분기 예상 실적일 · 원 데이터 ${monthDayText(display.source)}">${text}</span>`;
}
function shortDateText(dateText) {
  if (!dateText) return "-";
  const text = String(dateText);
  if (!/^\d{4}-\d{2}-\d{2}/.test(text)) return "-";
  return text.slice(2, 10).replaceAll("-", ".");
}
function numberText(v, digits = 2) {
  return v != null && Number.isFinite(Number(v)) ? Number(v).toLocaleString("ko-KR", { maximumFractionDigits: digits }) : "-";
}
function signedPercentText(v, digits = 2) {
  if (v == null) return "-";
  const n = Number(v);
  if (!Number.isFinite(n)) return "-";
  const { cls, arrow } = changeDirection(n);
  return `<span class="${cls}"><span aria-hidden="true">${arrow}</span>${fixedDigits(Math.abs(n), compactDigits(n, digits))}%</span>`;
}
// 값 없음(null·undefined·"")은 null — Number(null)이 0이라 그대로 넘기면 ETF·코인의 배당성향이 "0%"로 보인다.
function optionalNumber(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}
function fractionPercentText(v, digits = 1) {
  const n = optionalNumber(v);
  if (n === null) return "-";
  return `${fixedDigits(n * 100, compactDigits(n * 100, digits))}%`;
}
function fractionSignedPercentText(v, digits = 1) {
  const n = optionalNumber(v);
  return n === null ? "-" : signedPercentText(n * 100, digits);
}
function rawPercentText(v, digits = 1) {
  const n = optionalNumber(v);
  if (n === null) return "-";
  return `${fixedDigits(n, compactDigits(n, digits))}%`;
}
function freeCashFlowText(v, currency) {
  return marketCapText(v, currency);
}
function dividendYieldText(v) {
  if (v == null || !Number.isFinite(Number(v)) || Number(v) === 0) return "-";
  return `${pctFmt.format(Number(v))}%`;
}
// 분기배당 기업 증액 표시(2026-10-28, 판정은 서버 dividend_raise.py): 공시된 배당 증액은 빨강 굵게,
// 공시 전 다음 회차 증액 예상(작년 같은 분기 증액)은 주황 굵게. 배당 탭 주당배당금과 목록 배당율이 같이 쓴다.
function dividendRaisePctText(value) {
  const n = Number(value);
  return Number.isFinite(n) ? `${n >= 0 ? "+" : ""}${n.toLocaleString("ko-KR", { maximumFractionDigits: 1 })}%` : "";
}
function dividendRaiseClass(marker) {
  if (marker?.kind === "confirmed") return "dividend-raise-confirmed";
  if (marker?.kind === "expected" || marker?.kind === "planned") return "dividend-raise-expected";
  return "";
}
function dividendRaiseTitle(marker) {
  if (marker?.kind === "confirmed") {
    const parts = [`직전 회차(${dividendDateText(marker.previous_date)}) 대비 ${dividendRaisePctText(marker.pct)}`];
    if (marker.yoy_pct != null) parts.push(`작년 같은 분기 대비 ${dividendRaisePctText(marker.yoy_pct)}`);
    return `배당 증액 확정 — ${parts.join(", ")}`;
  }
  if (marker?.kind === "expected") {
    const raised = String(marker.raised_date || "").slice(0, 7).replace("-", ".");
    return `다음 회차 증액 예상 — 작년 같은 분기(${raised})에 ${dividendRaisePctText(marker.pct)} 증액, 아직 공시 전`;
  }
  // 회사가 인상 계획을 미리 밝힌 회차(2026-12-15, WM) — 금액은 계획 금액, 날짜는 작년 일정으로 추정
  if (marker?.kind === "planned") {
    const announced = String(marker.announced_date || "").slice(0, 7).replace("-", ".");
    return `배당 인상 계획 — 회사 발표(${announced}), 직전 회차 대비 ${dividendRaisePctText(marker.pct)} · 회차별 선언 전이라 날짜는 추정`;
  }
  return "";
}
// 목록(세부내역·관심목록) 배당율 칸 — 배당율이 있으면 배당이력 팝업 링크, 증액 표시는 색·툴팁으로.
function dividendYieldMarkup(row) {
  const text = dividendYieldText(row.dividend_yield);
  if (!(Number(row.dividend_yield) > 0)) return text;
  const note = dividendRaiseTitle(row.dividend_raise);
  const cls = dividendRaiseClass(row.dividend_raise);
  return `<button class="stat-yield-link${cls ? ` ${cls}` : ""}" type="button" data-dividend-history="${esc(row.ticker)}" title="${esc(note ? `${note} · 배당 이력 보기` : "배당 이력 보기")}">${text}</button>`;
}
// 계좌표 '평단 배당율(추정)': 현재 배당율로 되짚은 연간 주당배당금(배당율 × 현재가)을 내 평단가에 댄다.
// 평단가는 원가 ÷ 수량이라 여러 계좌를 합친 행은 수량 가중 평단가가 된다. 배당율이 0이면 0.
function yieldOnCost(dividendYield, currentPrice, costBasis, qty) {
  if (dividendYield == null || costBasis == null || qty == null) return null;
  const y = Number(dividendYield), price = Number(currentPrice), cost = Number(costBasis), q = Number(qty);
  if (!Number.isFinite(y) || !(price > 0) || !(cost > 0) || !(q > 0)) return null;
  return y * price / (cost / q);
}
function yieldOnCostMarkup(row) {
  const text = dividendYieldText(row.yield_on_cost);
  if (text === "-") return text;
  const avg = Number(row.cost_basis) / Number(row.qty);
  return `<span title="${esc(`평단가 ${dividendAmountText(avg, row.currency)} 기준 · 현재가 기준 배당율 ${dividendYieldText(row.dividend_yield)}`)}">${text}</span>`;
}
function dividendCurrencyPrefix(currency) {
  return {
    USD: "$",
    EUR: "€",
    JPY: "¥",
    KRW: "₩",
    GBP: "£",
    CHF: "CHF ",
    CAD: "C$",
    AUD: "A$",
    SGD: "S$",
    HKD: "HK$",
    TWD: "NT$",
  }[currency] || (currency ? `${currency} ` : "");
}
function dividendAmountText(v, currency) {
  if (v == null || !Number.isFinite(Number(v))) return "-";
  const digits = currency === "KRW" || currency === "JPY" ? 0 : 4;
  return `${dividendCurrencyPrefix(currency)}${Number(v).toLocaleString("ko-KR", { maximumFractionDigits: digits })}`;
}
function dividendMoneyText(v, currency) {
  if (v == null || !Number.isFinite(Number(v))) return "-";
  const digits = currency === "KRW" || currency === "JPY" ? 0 : 2;
  return `${dividendCurrencyPrefix(currency)}${Number(v).toLocaleString("ko-KR", { maximumFractionDigits: digits })}`;
}
function dividendFxText(v) {
  return v != null && Number.isFinite(Number(v)) ? Number(v).toLocaleString("ko-KR", { maximumFractionDigits: 1 }) : "-";
}
function dividendKrwText(v) {
  return v != null && Number.isFinite(Number(v)) ? `₩${fmt.format(Math.round(Number(v)))}` : "-";
}
function peText(v) {
  return v != null && Number.isFinite(Number(v)) ? fixedDigits(Number(v), compactDigits(v, 1)) : "-";
}
// 2026-11-21 추가 지표: 유동비율·PEG(배, 소수 둘째 자리 — PEG는 0.18처럼 1 아래가 흔하다), ETF 운용보수(%) — 자릿수 고정.
function ratioText(v) {
  const n = optionalNumber(v);
  return n === null ? "-" : fixedDigits(n, 2);
}
function expenseRatioText(v) {
  const n = optionalNumber(v);
  return n === null ? "-" : `${fixedDigits(n, 2)}%`;
}
function betaText(v) {
  return v != null && Number.isFinite(Number(v)) ? Number(v).toFixed(2) : "-";
}
/* β·β″ 설명은 여기 한 곳에서만 쓴다 — 관심목록 헤더, 계좌표 헤더, 종목 상세 지표가
   같은 문구를 공유한다. 산식의 단일 진실은 서버(technical_stats.py::beta_stats). */
const BETA_BENCHMARK_NOTE = "기준지수: 한국 KODEX 200TR(278530.KS) · 일본 Nikkei 225 · 대만 Taiwan Weighted · 홍콩 Hang Seng · 중국 Shanghai · 영국 FTSE 100 · 유럽 Euro Stoxx 50 · 그 외 S&P 500 (같은 시간대 지수끼리 비교)";
const BETA_TOOLTIP = [
  "지수와 같이 움직인 정도 · 최근 252거래일(약 1년) 일간 수익률",
  "공분산(종목, 지수) ÷ 지수 분산",
  BETA_BENCHMARK_NOTE,
  "1이면 지수와 같은 폭, 1.5면 1.5배, 0.5면 절반, 음수면 반대 방향",
  "두 계열의 공통 거래일만 쓰고, 30일 미만이면 표시하지 않는다",
].join("\n");
const BETA_ADJ_TOOLTIP = [
  "지수 대비 변동폭 배수 · 최근 252거래일(약 1년) 일간 수익률",
  "종목 표준편차 ÷ 지수 표준편차",
  BETA_BENCHMARK_NOTE + " — β와 같은 지수라 β = 상관계수 × β″, 항상 |β| ≤ β″",
  "방향이 달라 β가 낮아도 β″가 크면 그 자체로 많이 흔들리는 종목",
].join("\n");
// 기간 수익률 뒤에 5년 → 10년 → 추세 수익률 → 이탈폭 → 강도 순서(2026-11-07 사용자 지시). 꾸준함 열은 R²에서 이탈폭으로 교체.
function trendReturnText(value) {
  if (value == null || value === "") return "-";
  return signedPercentText(value, 1);
}
function trendDeviationText(value) {
  if (value == null || value === "") return "-";
  const n = Number(value);
  return Number.isFinite(n) ? `±${fixedDigits(n, compactDigits(n, 1))}%` : "-";
}
// kind("trend"·"trend10")를 주면 RSI·BB처럼 바탕 틴트 칸으로 그린다(2026-12-03 사용자 지시). 차트 지표 패널은 kind 없이 숫자만.
function trendStrengthText(value, kind = "") {
  if (value == null || value === "") return "-";
  const n = Number(value);
  if (!Number.isFinite(n)) return "-";
  return kind ? `<span class="indicator-tone" ${indicatorToneAttr(n, kind)}>${n.toFixed(2)}</span>` : n.toFixed(2);
}
// 틴트 기준: RSI는 50±20, BB는 50±50. 추세 강도는 0(추세 없음)이 중심이고 끝은 수집 종목 상위 5% 근처 —
// 5년 강도 ±3(95%=2.86), 10년 강도 ±1.5(95%=1.49), 2026-12-03 702종목 실측.
const INDICATOR_TONE_SCALE = { rsi: [50, 20], bb: [50, 50], trend: [0, 3], trend10: [0, 1.5] };
function indicatorToneAttr(v, kind) {
  const n = Number(v);
  if (!Number.isFinite(n)) return "";
  const [center, span] = INDICATOR_TONE_SCALE[kind] || INDICATOR_TONE_SCALE.bb;
  const intensity = Math.max(0, Math.min(1, Math.abs(n - center) / span));
  // 과매도·과매수는 글자색이 아니라 옅은 바탕으로 알린다(2026-11-20 디자인 재검토 02) — 파란 글자는 하락 표시와 헷갈린다.
  // 50에서 멀수록 바탕이 짙어지고 글자가 굵어진다. 낮으면 하락색, 높으면 상승색 계열의 틴트.
  const tone = n < center ? "var(--down)" : n > center ? "var(--up)" : "transparent";
  const pct = Math.round(intensity * 26);
  const weight = intensity >= 0.72 ? 700 : intensity >= 0.36 ? 600 : 500;
  return `style="--tone: color-mix(in srgb, ${tone} ${pct}%, transparent); font-weight: ${weight}"`;
}
function indicatorText(v, kind) {
  if (v == null || !Number.isFinite(Number(v))) return "-";
  const n = Number(v);
  return `<span class="indicator-tone" ${indicatorToneAttr(n, kind)}>${fmt.format(Math.round(n))}</span>`;
}
function fxRateForCurrency(currency) {
  return Number(data.fx?.[currency] || 1);
}
function toUsd(v, currency) {
  if (v == null) return null;
  const n = Number(v);
  const usdKrw = Number(data.fx?.USD || 0);
  if (!Number.isFinite(n) || !Number.isFinite(usdKrw) || usdKrw === 0) return null;
  if (currency === "USD") return n;
  if (currency === "KRW") return n / usdKrw;
  return n * fxRateForCurrency(currency) / usdKrw;
}
// GICS 섹터 한글 라벨 (yfinance info.sector 명칭 기준)
const SECTOR_LABELS = {
  "Technology": "기술",
  "Financial Services": "금융",
  "Healthcare": "헬스케어",
  "Consumer Cyclical": "경기소비재",
  "Consumer Defensive": "필수소비재",
  "Industrials": "산업재",
  "Energy": "에너지",
  "Utilities": "유틸리티",
  "Real Estate": "부동산",
  "Basic Materials": "소재",
  "Communication Services": "통신",
};
function sectorLabel(sector) {
  const key = String(sector || "").trim();
  if (!key) return "";
  return SECTOR_LABELS[key] || key;
}

function marketCapText(v, currency) {
  const n = optionalNumber(v);
  if (n === null) return "-";
  if (currency === "KRW") {
    // 음수(순현금·잉여현금흐름 적자)도 조·억으로 줄인다 — 예전엔 양수만 줄여 '-1,283,050.91억'이 칸을 넘쳤다(2026-12-05)
    if (n < 0) return `-${marketCapText(-n, currency)}`;
    const jo = n / 1_0000_0000_0000;
    // 조 단위는 소수 1자리 반올림·콤마 없이 짧게 — "1,312조 7,978억" → "1312.8조"
    if (jo >= 1) {
      // toFixed는 FP 오차로 1.95→"1.9"가 되므로 Math.round 기반 반올림
      const rounded = Math.round(jo * 10) / 10;
      const text = Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
      return `${text}조`;
    }
    const eok = Math.round(n / 1_0000_0000);
    if (eok > 0) return `${fmt.format(eok)}억`;
    return krwShort(n);
  }
  const prefix = {
    USD: "$",
    EUR: "€",
    JPY: "¥",
    GBP: "£",
    CHF: "CHF ",
    CAD: "C$",
    AUD: "A$",
    SGD: "S$",
    HKD: "HK$",
    TWD: "NT$",
  }[currency] || "";
  if (n < 0) return `-${marketCapText(-n, currency)}`;   // 부호는 통화 기호 앞(¥-527B → -¥527B)
  const abs = Math.abs(n);
  if (abs >= 1_000_000_000_000) return `${prefix}${fmt2.format(n / 1_000_000_000_000)}T`;
  if (abs >= 1_000_000_000) return `${prefix}${fmt2.format(n / 1_000_000_000)}B`;
  if (abs >= 1_000_000) return `${prefix}${fmt2.format(n / 1_000_000)}M`;
  return `${prefix}${fmt.format(n)}`;
}
function marketCapMarkup(row) {
  if (row.market_cap == null || !Number.isFinite(Number(row.market_cap))) return "-";
  const local = marketCapText(row.market_cap, row.currency);
  if (row.currency === "USD") return local;
  const usd = marketCapText(row.market_cap_usd, "USD");
  return `<span class="price-cell"><span>${local}</span><span class="krw-sub">(${usd})</span></span>`;
}
function logoMarkup(row) {
  const text = row.logo?.text || String(row.ticker || "").slice(0, 2).toUpperCase();
  const url = row.logo?.url;
  // 흰색/연한 로고는 서버가 logo.dark 플래그로 표시 (detect_dark_logos.py 자동 감지)
  const darkLogo = row.logo?.dark ? " dark-logo" : "";
  if (url) {
    return `<span class="asset-icon has-image" title="${esc(row.name)}"><span class="fallback-text">${esc(text)}</span><img class="${darkLogo.trim()}" src="${esc(url)}" alt="" referrerpolicy="no-referrer" onerror="this.parentElement.classList.remove('has-image');this.remove()"></span>`;
  }
  return `<span class="asset-icon" title="${esc(row.name)}"><span class="fallback-text">${esc(text)}</span></span>`;
}

// 파일 끝 로드 마커 — 파스 에러·태그 미닫힘 시 이 줄이 실행되지 않아 부트 검사에 걸린다
(window.__loaded = window.__loaded || new Set()).add("format");
