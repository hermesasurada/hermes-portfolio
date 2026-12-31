let data = null;
let selectedAccounts = new Set();
let selectionMode = "all";
let accountSelectionRestored = false;
let sortState = {
  // 계좌 표 기본 정렬 = 등락/연장 내림차순(2026-12-03 사용자 지시): 연장가가 있으면 연장 등락, 없으면 정규장 등락.
  detail: { key: "extended_change_pct", dir: -1 },
  dividend: { key: "pay_date", dir: 1 },
};
let selectedTrade = { accountId: "", ticker: "" };
let autoRefreshTimer = null;
let loadInFlight = null;
let transactionsExpanded = false;
let statsData = {};
let statsLoadKey = "";
let statsInFlight = null;
let statsFetchedTickers = new Set();
let dividendData = null;
let dividendLoadKey = "";
let dividendInFlight = null;
// 배당 월 접힘 — 사용자가 직접 펼치거나 접은 달만 기억한다(키 → 접힘 여부). 나머지는 dividendMonthCollapsed의 기본 규칙.
let dividendMonthOverrides = new Map();
// 배당 팝업 필터(2026-12-05): 이름(배당 대상)·통화. 팝업을 닫아도 이 화면에서는 유지한다.
let dividendFilter = { owner: "all", currency: "all" };
let selectedCurrency = "all";   // 통화 필터의 지금 값(목록에 없는 통화를 저장해 둔 동안은 all)
let chartTicker = null;
let chartLoadInFlight = null;
let chartPayload = null;
const DEFAULT_CHART_RANGE = "6m";   // 종목차트·성과차트 진입 시 기본 기간
let chartRange = DEFAULT_CHART_RANGE;
let chartInterval = "day";
let chartType = "line";
let chartLogScale = false;
let chartSmoothLines = true;
let chartShowBollinger = false;
let chartMovingAveragePeriods = { 20: true, 50: true, 200: true };
let chartShowIchimoku = false;
let chartShowBuys = true;
let chartShowSells = true;
let chartCustomRange = { start: "", end: "" };
let chartComparePayloads = [];
let performanceChartOpen = false;
let performancePayload = null;
let performanceLoadInFlight = null;
let performanceLoadToken = 0;
// 처음에는 계좌·고정환율·S&P 500 세 선만(2026-12-31 — 일곱 선이 겹쳐 계좌 성과가 묻혔다). 범례에서 켜고 끈 것은 기억한다.
let performanceIndexes = { SP500: true, NIKKEI225: false, NASDAQ: false, KOSPI: false, BTC: false };
// 성과차트 고정환율(기준일 환율) 점선 — 범례 '환율' 칩으로 켜고 끈다. 기본 켜짐.
let performanceFixedFx = true;
function restorePerformanceLines() {
  let saved = null;
  try { saved = JSON.parse(storageGet(performanceStorage.lines) || "null"); } catch { /* 저장값이 깨졌으면 기본값 */ }
  if (!saved || typeof saved !== "object") return;
  Object.keys(performanceIndexes).forEach(key => { if (typeof saved[key] === "boolean") performanceIndexes[key] = saved[key]; });
  if (typeof saved.fixedFx === "boolean") performanceFixedFx = saved.fixedFx;
}
function savePerformanceLines() {
  storageSet(performanceStorage.lines, JSON.stringify({ ...performanceIndexes, fixedFx: performanceFixedFx }));
}
let mobileAccountsCollapsed = true;
let watchLookupResult = null;
let watchCandidates = [];   // 회사명으로 찾은 후보(티커로 못 찾았을 때)
let watchLookupSeq = 0;     // 조회 번호 — 가장 최근 조회의 응답만 화면에 반영한다
let watchPending = [];
let transactionRows = [];
let transactionPage = 1;
let editingTxId = null;
let showHiddenTransactions = false;
const transactionPageSize = 20;

const chartRanges = [
  { key: "1w", label: "1W", days: 7 },
  { key: "1m", label: "1M", months: 1 },
  { key: "3m", label: "3M", months: 3 },
  { key: "6m", label: "6M", months: 6 },
  { key: "1y", label: "1Y", months: 12 },
  { key: "ytd", label: "YTD", ytd: true },
  { key: "3y", label: "3Y", months: 36 },
  { key: "5y", label: "5Y", months: 60 },
  { key: "10y", label: "10Y", months: 120 },
  { key: "all", label: "전체", all: true },
];
const chartCompareLimit = 10;
// 비교선 색: 1번은 브랜드(메인), 이후는 빨강(상승)·파랑(하락)으로 오인되지 않는 중립 hue
const chartCompareColors = ["var(--chart-price)", "#7c3aed", "#0d9488", "#d97706", "#db2777", "#0891b2", "#65a30d", "#9333ea", "#b45309", "#0f766e", "#64748b"];
const detailSortKeys = new Set(["ticker", "name", "display_change_pct", "extended_change_pct", "change_krw", "qty", "current_price", "current_price_krw", "value", "value_krw", "weight_pct", "market_cap_usd", "dividend_yield", "dividend_growth_5y", "yield_on_cost", "next_earnings_date", "drawdown_52w", "trend_return", "trend_deviation", "trend_strength", "trend10_return", "trend10_deviation", "trend10_strength", "beta", "beta_adj", "rsi_day", "rsi_week", "rsi_month", "bb_day", "bb_week", "bb_month", "ma20_pct", "ma50_pct", "ma200_pct", "trailing_pe", "forward_pe", "price_to_book", "ev_to_ebitda", "price_to_sales", "peg_ratio", "current_ratio", "net_cash", "expense_ratio", "perf_1w", "perf_1m", "perf_3m", "perf_6m", "perf_ytd", "perf_1y", "perf_3y", "perf_5y", "perf_10y",
  // 관심목록과 같은 열(수익성·성장·재무·공매도·보유율·컨센서스, 2026-11-20~)도 정렬된다 — 열 정의에서 그대로 가져온다.
  ...INTEREST_COLUMNS.map(column => column.key).filter(key => !["logo", "name", "delete"].includes(key))]);
const dividendSortKeys = new Set(["pay_date", "target", "name", "amount", "qty", "gross", "tax", "tax_rate", "net", "fx_rate", "net_krw", "dividend_yield", "dividend_growth_5y", "ex_date"]);

// app-holdings.js loaded separately.
// app-line-chart.js loaded separately.
// app-transactions.js loaded separately.
const THEME_KEY = "theme";
const THEME_ORDER = ["auto", "light", "dark"];
const THEME_META = {
  auto: { label: "자동", icon: "◐" },
  light: { label: "라이트", icon: "☀" },
  dark: { label: "다크", icon: "☾" },
};

function currentThemePref() {
  const pref = storageGet(THEME_KEY);
  return THEME_ORDER.includes(pref) ? pref : "auto";
}

function prefersDark() {
  return Boolean(window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches);
}

function applyTheme(pref) {
  const dark = pref === "dark" || (pref === "auto" && prefersDark());
  document.documentElement.setAttribute("data-theme", dark ? "dark" : "light");
  const btn = document.getElementById("themeToggle");
  if (btn) {
    const meta = THEME_META[pref] || THEME_META.auto;
    btn.innerHTML = `<span class="theme-icon" aria-hidden="true">${meta.icon}</span><span class="theme-label">${meta.label}</span>`;
    btn.title = `테마: ${meta.label}${pref === "auto" ? ` (현재 ${dark ? "다크" : "라이트"})` : ""}`;
    btn.setAttribute("aria-label", btn.title);
  }
}

function initThemeControl() {
  applyTheme(currentThemePref());
  const btn = document.getElementById("themeToggle");
  if (btn) {
    btn.addEventListener("click", () => {
      const next = THEME_ORDER[(THEME_ORDER.indexOf(currentThemePref()) + 1) % THEME_ORDER.length];
      storageSet(THEME_KEY, next);
      applyTheme(next);
    });
  }
  if (window.matchMedia) {
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
      if (currentThemePref() === "auto") applyTheme("auto");
    });
  }
}

function renderDiagnostics(diag) {
  const box = document.getElementById("diagnosticsBox");
  if (!box) return;
  const chips = (items, cls) => items.map(t => `<span class="diag-chip ${cls}">${esc(t)}</span>`).join("");
  const divErrors = (diag.dividend_errors || []).map(d => d.ticker);
  const stale = (diag.stale_prices || []).map(d => `${d.ticker}(${(d.last_date || "").slice(5)})`);
  const run = diag.price_run;
  const runText = run?.updated_at
    ? `${new Date(run.updated_at).toLocaleString("ko-KR", { dateStyle: "short", timeStyle: "short" })} · ${run.item_count}종목`
    : "기록 없음";
  const ok = divErrors.length === 0 && stale.length === 0;
  box.innerHTML = `
    <div class="diag-row"><span class="diag-key">마지막 가격 수집</span><span class="diag-val">${esc(runText)}</span></div>
    <div class="diag-row"><span class="diag-key">배당 수집 실패</span><span class="diag-val">${divErrors.length ? chips(divErrors, "bad") : '<span class="diag-ok">없음</span>'}</span></div>
    <div class="diag-row"><span class="diag-key">가격 지연(4일+)</span><span class="diag-val">${stale.length ? chips(stale, "warn") : '<span class="diag-ok">없음</span>'}</span></div>
    ${ok ? "" : '<div class="diag-note">실패/지연 종목은 다음 수집에서 자동 재시도됩니다. 계속되면 티커 유효성·소스 상태를 확인하세요.</div>'}
  `;
  box.classList.toggle("has-issue", !ok);
}

function initDataHelpModal() {
  const modal = document.getElementById("dataHelpModal");
  const open = document.getElementById("dataHelpOpen");
  const close = document.getElementById("dataHelpClose");
  if (!modal || !open || !close) return;
  open.addEventListener("click", () => {
    modal.showModal();
    const box = document.getElementById("diagnosticsBox");
    if (box) box.textContent = "수집 상태 확인 중…";
    apiFetchDiagnostics().then(renderDiagnostics).catch(() => {
      if (box) box.textContent = "수집 상태를 불러오지 못했습니다.";
    });
  });
  close.addEventListener("click", () => modal.close());
}

function render() {
  renderAccounts();
  renderInterestWatchlists();
  // 전광판은 계좌·관심목록·성과 어느 탭에서나 보인다(2026-11-20 사용자 지시 — 예전엔 관심목록에서 숨김).
  renderCurrencyFilter();   // 계좌·관심그룹이 바뀌면 통화 선택지도 따라간다
  renderSummary();
  renderTable();
  renderTradeControls();
  syncMobileCollapsePanels();
  syncTableScrollNudges();   // 표 폭·표시 탭이 바뀌면 화살표 필요 여부 재판정
  syncColumnPresetNavActive();   // 표가 다시 그려지면 열 위치가 바뀐다
}

function portfolioRefreshTickers() {
  const tickers = new Set();
  if (interestModeActive()) {
    (activeInterestGroup()?.items || []).forEach(item => {
      if (item.ticker) tickers.add(item.ticker);
    });
  }
  if (chartTicker) tickers.add(chartTicker);
  return Array.from(tickers);
}

function mergePortfolioRefresh(payload) {
  if (!data || !payload?.compact) {
    data = payload;
    return;
  }
  const updates = new Map((payload.tickers || []).map(row => [row.ticker, row]));
  const tickers = (data.tickers || []).map(row => {
    const update = updates.get(row.ticker);
    return update ? { ...row, ...update } : row;
  });
  data = { ...data, ...payload, tickers, compact: false };
}

function renderPortfolioRefresh() {
  renderAccounts();
  renderSummary();
  renderTable();
}

// 가진 값으로 먼저 그린 뒤(nowait) 덜 온 시세를 한 번 더 받는다(2026-12-24 사용자 승인 — 시세 캐시가 묵으면 첫 화면이
// 최대 6초 기다렸다). 그 사이 더 새로 받았거나 연장 설정이 바뀌었으면 버린다. 실패하면 먼저 그린 값이 남는다.
async function loadPendingQuotes(payload, options) {
  if (!payload?.quotes_pending) return;
  const loadedAt = portfolioLoadedAt;
  const extended = usExtendedEnabled();
  const update = await apiFetchPortfolio(extended, options).catch(() => null);
  if (!update || loadInFlight || portfolioLoadedAt !== loadedAt || usExtendedEnabled() !== extended) return;
  applyPortfolioRefresh(update);
}

function applyPortfolioRefresh(payload) {
  if (usExtendedEnabled() && payload?.us_market?.include_extended) {
    resetStatsForPriceMode();
  }
  mergePortfolioRefresh(payload);
  portfolioLoadedAt = Date.now();
  if (!document.getElementById("tradeModal")?.open) syncTradeDateDefault();
  renderPortfolioRefresh();
}

async function refreshPortfolio({ shouldApply = () => true, nowait = false } = {}) {
  if (loadInFlight) return loadInFlight;
  loadInFlight = (async () => {
    const options = { compact: true, tickers: portfolioRefreshTickers() };
    const payload = await apiFetchPortfolio(usExtendedEnabled(), { ...options, nowait });
    // OFF/주기 변경 전에 시작된 자동 요청은 완료돼도 화면에 적용하지 않는다.
    // 연장 토글 등 사용자가 직접 요청한 갱신은 기본값으로 정상 적용한다.
    if (!shouldApply()) return;
    applyPortfolioRefresh(payload);
    if (transactionsExpanded) loadTransactions().catch(() => {});
    setTimeout(loadPendingQuotes, 0, payload, options);   // loadInFlight가 풀린 뒤에
  })();
  try {
    await loadInFlight;
  } finally {
    loadInFlight = null;
  }
}

async function load() {
  if (loadInFlight) return loadInFlight;
  loadInFlight = (async () => {
    data = await apiFetchPortfolio(usExtendedEnabled(), { nowait: true });
    portfolioLoadedAt = Date.now();
    restoreAccountSelection();
    if (!document.getElementById("tradeModal")?.open) syncTradeDateDefault();
    renderCurrencyFilter();
    render();
    if (transactionsExpanded) loadTransactions().catch(() => {});
    setTimeout(loadPendingQuotes, 0, data, {});
  })();
  try {
    await loadInFlight;
  } finally {
    loadInFlight = null;
  }
}

// 화면으로 돌아왔을 때 마지막으로 받은 지 5분이 넘었으면 한 번 새로 받는다(2026-12-24). 자동갱신 설정과는 무관하다.
// 휴대폰은 깨어난 직후 연결이 없을 수 있다 — 실패는 알리지 않고(전광판의 기준 시각이 그대로 남는다) 다음 복귀 때 다시 받는다.
const RETURN_REFRESH_MS = 5 * 60 * 1000;
let portfolioLoadedAt = 0;
function refreshOnReturn() {
  if (document.visibilityState !== "visible" || !portfolioLoadedAt) return;
  if (Date.now() - portfolioLoadedAt <= RETURN_REFRESH_MS) return;
  refreshPortfolio({ nowait: true }).catch(() => {});
}

function normalizeAutoRefreshMode(value) {
  return value === "1" || value === "5" ? value : "off";
}

function autoRefreshMode() {
  return normalizeAutoRefreshMode(document.getElementById("autoRefreshCycle")?.dataset.interval);
}

function setAutoRefreshMode(mode) {
  const btn = document.getElementById("autoRefreshCycle");
  if (!btn) return;
  const normalized = normalizeAutoRefreshMode(mode);
  btn.dataset.interval = normalized;
  btn.textContent = normalized === "off" ? "갱신 OFF" : `갱신 ${normalized}분`;
  btn.setAttribute("aria-label", `자동갱신 ${normalized === "off" ? "OFF" : `${normalized}분`}`);
}

function saveAutoRefreshSettings() {
  const mode = autoRefreshMode();
  storageSet(autoRefreshStorage.enabled, String(mode !== "off"));
  storageSet(autoRefreshStorage.interval, mode === "off" ? "5" : mode);
}

function renderAutoRefreshControl() {
  document.querySelector(".auto-refresh-control").classList.toggle("enabled", autoRefreshMode() !== "off");
}

function scheduleAutoRefresh() {
  if (autoRefreshTimer !== null) {
    clearInterval(autoRefreshTimer);
    autoRefreshTimer = null;
  }
  const mode = autoRefreshMode();
  if (mode === "off") return;
  const intervalMs = Number(mode) * 60 * 1000;
  const isCurrent = () => autoRefreshTimer === timer && autoRefreshMode() === mode;
  const timer = setInterval(() => {
    if (!isCurrent()) return;
    refreshPortfolio({ shouldApply: isCurrent }).catch(err => {
      if (isCurrent()) showTradeStatus(err.message || String(err), true);
    });
  }, intervalMs);
  autoRefreshTimer = timer;
}

function initAutoRefreshControls() {
  const btn = document.getElementById("autoRefreshCycle");
  const storedEnabled = storageGet(autoRefreshStorage.enabled) === "true";
  const storedInterval = Number(storageGet(autoRefreshStorage.interval));
  // 주말 정적 구간(토 06시~월 08시 KST)엔 시장이 닫혀 자동갱신을 기본 OFF로.
  // 저장된 선호는 그대로 두므로 평일 복귀 시 원래 설정이 되살아난다.
  const initialMode = isWeekendQuietWindow()
    ? "off"
    : (storedEnabled ? (storedInterval <= 1 ? "1" : "5") : "off");
  setAutoRefreshMode(initialMode);
  const apply = () => {
    saveAutoRefreshSettings();
    renderAutoRefreshControl();
    scheduleAutoRefresh();
  };
  btn.addEventListener("click", () => {
    const current = autoRefreshMode();
    setAutoRefreshMode(current === "off" ? "1" : current === "1" ? "5" : "off");
    apply();
  });
  renderAutoRefreshControl();
  scheduleAutoRefresh();
}

function initUsPriceControls() {
  const toggle = document.getElementById("usExtendedToggle");
  toggle.checked = storageGet(usPriceStorage.extended) === "true";
  toggle.addEventListener("change", () => {
    storageSet(usPriceStorage.extended, String(toggle.checked));
    resetStatsForPriceMode();
    const activeChartTicker = chartTicker;
    refreshPortfolio().then(() => {
      if (activeChartTicker && chartTicker === activeChartTicker && !performanceChartOpen) {
        reloadPriceChartForMarketMode();
      }
    }).catch(err => showTradeStatus(err.message || String(err), true));
  });
}

// app-trade-controls.js loaded separately.
// app-watchlist.js loaded separately.
document.getElementById("chartBack").addEventListener("click", () => returnToList());
initCashFlowsModal();
document.getElementById("performanceDetailToggle").addEventListener("change", () => {
  syncFilterToggleControls();
  if (performanceChartOpen) reloadPerformanceChart();
});
document.getElementById("performanceReturnMode")?.addEventListener("click", event => {
  const button = event.target.closest("[data-perf-return]");
  if (button) setPerformanceReturnMode(button.dataset.perfReturn);
});
document.getElementById("transactionToggle").addEventListener("click", () => {
  setTransactionsExpanded(!transactionsExpanded, true);
});
document.getElementById("transactionHiddenToggle").addEventListener("click", () => {
  setShowHiddenTransactions(!showHiddenTransactions);
});
document.getElementById("transactionNameFilter").addEventListener("input", () => {
  renderTransactions(transactionRows, true);
});
showHiddenTransactions = storageGet(transactionStorage.showHidden) === "1";
syncHiddenTransactionsToggle();
document.querySelector(".transaction-panel > .toolbar").addEventListener("click", event => {
  if (event.target.closest("button, a, input, select, label")) return;
  if (event.currentTarget.closest(".in-popup")) return;   // 팝업 안에서는 늘 펼친 상태
  setTransactionsExpanded(!transactionsExpanded, true);
});
document.getElementById("transactionsPopupOpen").addEventListener("click", openTransactionsPopup);
// 종목 차트 툴바의 '내역' — 그 종목의 전 계좌 거래. 차트에 보이는 현재가 기준.
document.getElementById("chartTxHistoryOpen").addEventListener("click", () => {
  if (chartPayload) openTickerTransactions(chartPayload.ticker, chartPayload.name, chartPayload.current_price);
});
// 종목 페이지 '거래' — 이 종목을 가진 계좌(선택 중인 계좌 우선)를 미리 고르고, 없으면 거래 창 기본 계좌.
document.getElementById("chartTradeOpen").addEventListener("click", () => {
  const ticker = String(chartPayload?.ticker || "").toUpperCase();
  if (!ticker) return;
  const holders = flattenAccounts().filter(a =>
    holdingsForAccount(a.id).some(h => String(h.ticker).toUpperCase() === ticker && Number(h.qty) > 0)
  );
  const selected = selectionMode !== "all" ? new Set(Array.from(selectedAccounts, String)) : null;
  const account = (selected && holders.find(a => selected.has(String(a.id)))) || holders[0];
  selectTradeTarget(account ? account.id : "", ticker);
});
document.getElementById("transactionsPopupClose").addEventListener("click", closeTransactionsPopup);
document.getElementById("dividendsPopupOpen").addEventListener("click", openDividendsPopup);
document.getElementById("dividendsPopupClose").addEventListener("click", closeDividendsPopup);
document.getElementById("dividendFilters").addEventListener("click", event => {
  const button = event.target.closest?.(".seg-btn");
  if (!button) return;
  if (button.dataset.dividendOwner != null) dividendFilter.owner = button.dataset.dividendOwner;
  else if (button.dataset.dividendCurrency != null) dividendFilter.currency = button.dataset.dividendCurrency;
  else return;
  renderDividendTable();
});
document.getElementById("dividendsModal").addEventListener("click", event => {
  if (event.target === event.currentTarget) closeDividendsPopup();
});
// 닫으면 접는다 — 펼친 채로 두면 계좌를 바꿀 때마다 보이지 않는 거래내역을 다시 받는다.
document.getElementById("transactionsModal").addEventListener("close", () => setTransactionsExpanded(false));
document.getElementById("transactionsModal").addEventListener("click", event => {
  if (event.target === event.currentTarget) closeTransactionsPopup();
});
window.matchMedia?.("(min-width: 981px)")?.addEventListener?.("change", placeTransactionPanel);
placeTransactionPanel();

// PC 본문 폭 전환(2026-11-15 사용자 지시): 기본(최대 1760px) ↔ 전체. 사이드바 폭(300~320px)은 그대로.
function applyLayoutWidth(wide) {
  document.documentElement.classList.toggle("layout-wide", wide);
  const btn = document.getElementById("layoutWidthToggle");
  if (!btn) return;
  btn.setAttribute("aria-pressed", String(wide));
  btn.title = wide ? "본문 폭: 전체 → 기본" : "본문 폭: 기본 → 전체(사이드바 폭은 그대로)";
}
function toggleLayoutWidth() {
  const wide = !document.documentElement.classList.contains("layout-wide");
  storageSet(layoutStorage.wide, wide ? "1" : "0");
  applyLayoutWidth(wide);
  // 폭에 맞춰 재는 것들(틀고정 열·행 수·전광판 배치·차트)을 다시 잡는다.
  window.dispatchEvent(new Event("resize"));
  if (data) render();
  if (chartTicker && chartPayload && !performanceChartOpen) renderLineChart(chartPayload);
  else if (performanceChartOpen && performancePayload) renderPerformanceChart(performancePayload);
}
applyLayoutWidth(storageGet(layoutStorage.wide) === "1");
document.getElementById("layoutWidthToggle").addEventListener("click", toggleLayoutWidth);
document.getElementById("tradeAccount").addEventListener("change", () => {
  selectedTrade.accountId = document.getElementById("tradeAccount").value;
  renderTradeControls();
});
document.getElementById("tradeTicker").addEventListener("change", updateTradeTickerDefaults);
document.getElementById("tradeTicker").addEventListener("input", previewTradeTickerDefaults);
document.getElementById("tradeDate")?.addEventListener("input", () => markTradeDateManual());
document.getElementById("tradeDate")?.addEventListener("change", () => markTradeDateManual());
document.getElementById("tradeModalClose")?.addEventListener("click", closeTradeModal);
document.getElementById("tradeModalCancel")?.addEventListener("click", closeTradeModal);
document.getElementById("tradeModal")?.addEventListener("click", event => {
  if (event.target === event.currentTarget) closeTradeModal();
});
// 저장이 끝나기 전에 다시 누르면 같은 거래가 두 번 들어간다(2026-11-11 SKT 매수 1주가 4초 저장 중 두 번 기록).
let tradeSaveInFlight = false;
document.getElementById("tradeForm").addEventListener("submit", async event => {
  event.preventDefault();
  if (tradeSaveInFlight) return;
  tradeSaveInFlight = true;
  const submitButtons = [...event.currentTarget.querySelectorAll('button[type="submit"], input[type="submit"]')];
  submitButtons.forEach(button => { button.disabled = true; });
  try {
    await submitTradeForm();
  } finally {
    tradeSaveInFlight = false;
    submitButtons.forEach(button => { button.disabled = false; });
  }
});

async function submitTradeForm() {
  selectedTrade.ticker = document.getElementById("tradeTicker").value.trim().toUpperCase();
  document.getElementById("tradeTicker").value = selectedTrade.ticker;
  applyTradeHoldingDefaults(true);
  await resolveTradeName();
  const payload = {
    account_id: document.getElementById("tradeAccount").value,
    ticker: document.getElementById("tradeTicker").value.trim().toUpperCase(),
    name: document.getElementById("tradeName").value.trim(),
    side: document.getElementById("tradeSide").value,
    qty: document.getElementById("tradeQty").value,
    price: document.getElementById("tradePrice").value,
    currency: document.getElementById("tradeCurrency").value,
    trade_date: document.getElementById("tradeDate").value,
    apply_to_holdings: document.getElementById("tradeApply").checked,
    note: "",
    memo: document.getElementById("tradeMemo").value.trim()
  };
  const balance = payload.side === "BUY" ? await apiFetchCashBalance(payload.account_id).catch(() => null) : null;
  const confirmed = await confirmTradeSave(payload, balance);
  if (!confirmed) {
    showTradeStatus("저장 취소");
    return;
  }
  try {
    showTradeStatus("저장 중...");
    const result = await apiSaveTransaction(payload);
    data = result.portfolio;
    selectedTrade = { accountId: String(payload.account_id), ticker: payload.ticker };
    document.getElementById("tradeQty").value = "";
    document.getElementById("tradeMemo").value = "";
    setTradeApply(true);
    closeTradeModal();
    render();
    await loadTransactions();
    showTradeStatus("저장됨");
  } catch (err) {
    showTradeError(err);
  }
}
chartLogScale = storageGet(detailStorage.chartLogScale) === "true";
chartType = storageGet(detailStorage.chartType) === "candle" ? "candle" : "line";
chartSmoothLines = storageGet(detailStorage.chartSmoothLines) !== "false";
chartShowBollinger = storageGet(detailStorage.chartShowBollinger) === "true";
Object.keys(chartMovingAveragePeriods).forEach(period => {
  const saved = storageGet(`${detailStorage.chartMovingAveragePeriods}.${period}`);
  chartMovingAveragePeriods[period] = (saved ?? storageGet(detailStorage.chartShowMovingAverages)) !== "false";
});
chartShowIchimoku = storageGet(detailStorage.chartShowIchimoku) === "true";
chartInterval = ["day", "week", "month"].includes(storageGet(detailStorage.chartInterval))
  ? storageGet(detailStorage.chartInterval)
  : "day";
chartShowBuys = storageGet(detailStorage.chartShowBuys) !== "false";   // 기본 ON
chartShowSells = storageGet(detailStorage.chartShowSells) !== "false"; // 기본 ON
document.getElementById("fxAdjustedToggle").checked = storageGet(detailStorage.fxAdjusted) === "true";
document.getElementById("fxAdjustedToggle").addEventListener("change", () => {
  storageSet(detailStorage.fxAdjusted, String(document.getElementById("fxAdjustedToggle").checked));
  syncFilterToggleControls();
  render();
});
// '보유만' — 기본값 미체크
document.getElementById("interestHeldToggle").checked = storageGet(detailStorage.interestHeldOnly) === "true";
document.getElementById("interestHeldToggle").addEventListener("change", () => {
  storageSet(detailStorage.interestHeldOnly, String(document.getElementById("interestHeldToggle").checked));
  syncFilterToggleControls();
  render();
});
restorePerformanceLines();
initListVisibleRowsControl();
initListConditions();
initColumnPresetControl();
initInterestAssetTypeControl();
initInterestScreen();
initTickerTags();
document.getElementById("nameFilter").addEventListener("input", () => {
  syncFilterToggleControls();
  render();
});
document.getElementById("currencySegments").addEventListener("click", event => {
  const value = event.target.closest?.(".seg-btn")?.dataset.currency;
  if (!value || value === selectedCurrency) return;
  selectedCurrency = value;
  storageSet(detailStorage.currencyFilter, value);
  syncFilterToggleControls();
  render();
});
// 티커 링크·배당이력 버튼은 문서 위임 한 곳에서만 처리한다.
// (렌더마다 개별 addEventListener를 다시 붙이면 교체되지 않은 영역에
//  리스너가 누적되어 클릭 1회에 open*가 N회 호출되는 버그가 있었다)
// 거래 줄의 ⋯ 메뉴: 바깥·메뉴 안 버튼을 누르거나 Esc를 누르면 닫는다(app-transactions.js).
document.addEventListener("click", handleTransactionMoreMenuClick);
document.addEventListener("keydown", event => {
  if (event.key !== "Escape" || !document.querySelector("details.tx-more[open]")) return;
  event.preventDefault();   // 메뉴만 닫고 거래내역 팝업은 그대로 둔다
  closeTransactionMoreMenus();
});
document.addEventListener("click", event => {
  const profileBtn = event.target.closest?.("[data-company-profile]");
  if (profileBtn) {
    event.preventDefault();
    toggleCompanyProfile(profileBtn);
    return;
  }
  if (event.target.closest?.("[data-company-profile-close]")) {
    closeCompanyProfile(true);
    return;
  }
  if (companyProfileAnchor && !event.target.closest?.("#companyProfilePopover")) closeCompanyProfile();
  const dividendBtn = event.target.closest?.("[data-dividend-history]");
  if (dividendBtn) {
    openDividendHistory(dividendBtn.dataset.dividendHistory);
    return;
  }
  if (event.target.closest?.("[data-clear-name-filter]")) {
    const input = document.getElementById("nameFilter");
    input.value = "";
    syncFilterToggleControls();
    render();
    input.focus();
    return;
  }
  const reportBtn = event.target.closest?.("[data-report-ticker]");
  if (reportBtn) {
    openReportModal(reportBtn.dataset.reportTicker);
    return;
  }
  const btn = event.target.closest?.(".ticker-link");
  if (!btn) return;
  event.preventDefault();
  history.pushState(null, "", chartHref(btn.dataset.chartTicker));
  openChart(btn.dataset.chartTicker);
});
document.addEventListener("visibilitychange", refreshOnReturn);
window.addEventListener("hashchange", syncChartRoute);
window.addEventListener("resize", schedulePcFrozenColumns);
// 차트는 화면 폭·높이에 맞춰 viewBox를 정하므로(2026-11-15, 높이는 11-20부터 PC 전체) 폭이나 높이가 바뀌면 다시 그린다.
let chartResizeTimer = 0;
window.addEventListener("resize", () => {
  clearTimeout(chartResizeTimer);
  chartResizeTimer = setTimeout(() => {
    const view = document.getElementById("chartView");
    if (performanceChartOpen && performancePayload) {
      const changed = Math.abs((view?.clientWidth || 0) - performanceRenderedBox.width) >= 8
        || (!window.matchMedia?.("(max-width: 980px)")?.matches && Math.abs((window.innerHeight || 0) - performanceRenderedBox.height) >= 24);
      if (changed) renderPerformanceChart(performancePayload);
      return;
    }
    if (!chartTicker || performanceChartOpen || !chartPayload) return;
    const widthChanged = Math.abs((view?.clientWidth || 0) - renderedChartBox.width) >= 8;
    // 높이는 PC에서만 따라간다 — 모바일은 주소창이 접힐 때마다 창 높이가 바뀐다.
    const desktop = !window.matchMedia?.("(max-width: 980px)")?.matches;
    const heightChanged = desktop && Math.abs((window.innerHeight || 0) - renderedChartBox.height) >= 24;
    if (widthChanged || heightChanged) renderLineChart(chartPayload);
  }, 150);
});
// 창 높이가 바뀌면 10행 뷰포트도 다시 잡는다(낮은 화면은 뷰포트가 상한).
window.addEventListener("resize", scheduleTableViewportRows);
// th[data-key] 헤더 + .name-head 안의 티커/종목 미니 정렬 라벨 — 배당 팝업 표는 따로 정렬한다
document.querySelectorAll("th[data-key], .name-head .sort-mini[data-key]").forEach(el => {
  el.addEventListener("click", () => {
    const table = sortTableOf(el);
    setCurrentSort(el.dataset.key, table);
    if (table === "dividend") renderDividendTable();
    else renderTable();
  });
});
// 첫 렌더 전에 URL의 차트 상태를 세팅한다. 기존에는 목록을 먼저 그린 뒤
// syncChartRoute가 실행되어, 차트 진입인데도 숨겨질 관심목록 전체 통계가 조회됐다.
if (performanceChartFromHash()) {
  performanceChartOpen = true;
} else {
  const initialChartTicker = chartTickerFromHash();
  if (initialChartTicker) chartTicker = initialChartTicker;
}
initAutoRefreshControls();
initUsPriceControls();
initThemeControl();
initDataHelpModal();
initHeroSummaryCarousel();
initScheduleModal();
initDividendHistoryModal();
initWatchlistControls();
initTickerSearch();
initChartRangeModal();
initChartInterestModal();
initChartDisplayControls();
initChartIntervalControl();
initChartNameEditor();
initTradeSideToggle();
initTxMemoEditor();
initTickerTransactionsModal();
initTradeApplyToggle();
initInterestWatchlists();
initTableScrollNudges();
setTransactionsExpanded(false);
load().then(syncChartRoute).catch(err => showTradeStatus(err.message || String(err), true));

// 파일 끝 로드 마커 — 파스 에러·태그 미닫힘 시 이 줄이 실행되지 않아 부트 검사에 걸린다
(window.__loaded = window.__loaded || new Set()).add("app");
