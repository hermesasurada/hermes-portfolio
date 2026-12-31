const autoRefreshStorage = {
  enabled: "portfolio.autoRefresh.enabled",
  interval: "portfolio.autoRefresh.intervalMinutes"
};
const usPriceStorage = {
  extended: "portfolio.usPrice.extendedHours"
};
const detailStorage = {
  visibleRows: "portfolio.detail.visibleRows",
  visibleRowsAuto: "portfolio.detail.visibleRowsAuto",
  fxAdjusted: "portfolio.detail.fxAdjusted",
  interestHeldOnly: "portfolio.detail.interestHeldOnly",
  interestAssetType: "portfolio.detail.interestAssetType",
  interestScreen: "portfolio.detail.interestScreen",   // 관심목록 스크리닝 조건(2026-10-07)
  interestScreenEnabled: "portfolio.detail.interestScreenEnabled",   // 조건은 둔 채 적용만 끄기(2026-10-24)
  tagFilter: "portfolio.detail.tagFilter",             // 목록 태그 필터 선택(2026-10-12)
  currencyFilter: "portfolio.detail.currencyFilter",
  columnPreset: "portfolio.detail.columnPreset",       // 표에 보일 열 묶음(2026-11-20) — {"detail":"summary","interest":"all"}
  chartInterval: "portfolio.chart.interval",
  chartType: "portfolio.chart.type",
  chartLogScale: "portfolio.chart.logScale",
  chartSmoothLines: "portfolio.chart.smoothLines",
  chartShowBollinger: "portfolio.chart.showBollinger",
  chartShowMovingAverages: "portfolio.chart.showMovingAverages",
  chartMovingAveragePeriods: "portfolio.chart.movingAveragePeriods",
  chartShowIchimoku: "portfolio.chart.showIchimoku",
  chartShowBuys: "portfolio.chart.showBuys",
  chartShowSells: "portfolio.chart.showSells"
};
const sidebarStorage = {
  activeTab: "portfolio.sidebar.activeTab",
  interestGroupId: "portfolio.sidebar.interestGroupId"
};
const accountSelectionStorage = {
  state: "portfolio.accounts.selection"
};
const layoutStorage = {
  wide: "portfolio.layout.wide"   // PC 본문 폭 기본(최대 1760px) ↔ 전체(2026-11-15)
};
const transactionStorage = {
  showHidden: "portfolio.transactions.showHidden"
};
const performanceStorage = {
  lines: "portfolio.performance.lines"   // 켜 둔 비교선(지수 키 + fixedFx, 2026-12-31)
};
const heroSummaryStorage = {
  page: "portfolio.heroSummary.page"
};
const defaultSortDir = {
  name: 1,
  sector: 1,
  display_change_pct: -1,
  extended_change_pct: -1,
  change_krw: -1,
  qty: -1,
  current_price: -1,
  current_price_krw: -1,
  value: -1,
  value_krw: -1,
  weight_pct: -1,
  next_earnings_date: 1,
  pay_date: 1,
  ex_date: 1,
  member: 1,
  ticker: 1,
  amount: -1,
  gross: -1,
  tax: -1,
  tax_rate: -1,
  net: -1,
  fx_rate: -1,
  net_krw: -1,
  market_cap_usd: -1,
  dividend_yield: -1,
  dividend_growth_5y: -1,
  dividend_streak_years: -1,
  dividend_growth_streak_years: -1,
  rsi_day: -1,
  rsi_week: -1,
  rsi_month: -1,
  bb_day: -1,
  bb_week: -1,
  bb_month: -1,
  ma20_pct: -1,
  ma50_pct: -1,
  ma200_pct: -1,
  trailing_pe: -1,
  forward_pe: -1,
  price_to_book: -1,
  gross_margin: -1,
  operating_margin: -1,
  ebitda_margin: -1,
  profit_margin: -1,
  return_on_assets: -1,
  return_on_equity: -1,
  revenue_growth: -1,
  earnings_growth: -1,
  earnings_quarterly_growth: -1,
  debt_to_equity: -1,
  free_cash_flow: -1,
  payout_ratio: -1,
  short_percent_float: -1,
  short_percent_shares: -1,
  short_ratio: -1,
  insider_ownership: -1,
  institutional_ownership: -1,
  trend_return: -1,
  trend_deviation: 1,   // 작을수록 꾸준 — 첫 클릭에 꾸준한 종목이 위로
  trend_strength: -1,
  trend10_return: -1,
  trend10_deviation: 1,
  trend10_strength: -1,
  beta: -1,
  beta_adj: -1,
  drawdown_52w: -1,
  perf_1w: -1,
  perf_1m: -1,
  perf_3m: -1,
  perf_6m: -1,
  perf_ytd: -1,
  perf_1y: -1,
  perf_3y: -1,
  perf_5y: -1,
  perf_10y: -1
};
function storageGet(key) {
  try {
    return window.localStorage?.getItem(key) ?? null;
  } catch {
    return null;
  }
}

function storageSet(key, value) {
  try {
    window.localStorage?.setItem(key, value);
  } catch {
    // 자동갱신 자체는 저장소 없이도 현재 화면에서 동작한다.
  }
}

function isIndexRow(row) {
  return (row?.category || row?.assetClass || row?.asset_class) === "index";
}

function tableRowClass(row) {
  return isIndexRow(row) ? "index-row" : "";
}

// 파일 끝 로드 마커 — 파스 에러·태그 미닫힘 시 이 줄이 실행되지 않아 부트 검사에 걸린다
(window.__loaded = window.__loaded || new Set()).add("state");
