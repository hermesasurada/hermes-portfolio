// 차트를 실제로 그려 본다(2026-12-27). 다른 차트 테스트는 그리기 함수를 대역으로 바꾸거나 조각 함수만 불러서,
// 그리기 함수를 조각으로 나누다 값 전달을 빠뜨린 실수('points is not defined')가 전체 테스트를 통과했다.
// 여기서는 종목·비교·성과 차트를 선·캔들, 보조지표 켬·끔, 일·주 단위로 끝까지 그리고 SVG가 나오는지 본다.
const assert = require('node:assert/strict');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());

function pricePayload(ticker, days, base) {
  const points = [];
  const start = Date.UTC(2025, 0, 2);
  for (let i = 0, n = 0; n < days; i += 1) {
    const day = new Date(start + i * 86400000);
    if (day.getUTCDay() === 0 || day.getUTCDay() === 6) continue;
    const close = base + Math.sin(n / 9) * 8 + n * 0.05;
    points.push({
      date: day.toISOString().slice(0, 10), open: close - 1, high: close + 2, low: close - 2, close, volume: 1000 + n,
      rsi: 30 + (n % 40), sma_20: close - 1, sma_50: close - 2, sma_200: close - 3,
      bb_upper: close + 5, bb_mid: close, bb_lower: close - 5,
      ichi_tenkan: close - 1, ichi_kijun: close - 2, ichi_span_a: close - 3, ichi_span_b: close - 4,
      ichi_week_tenkan: close - 1, ichi_week_kijun: close - 2,
    });
    n += 1;
  }
  const last = points[points.length - 1];
  const projection = Array.from({ length: 26 }, (_, i) => ({
    date: `2027-01-${String(i + 1).padStart(2, '0')}`, ichi_span_a: last.close - 2, ichi_span_b: last.close - 3, ichi_kijun_flat: last.close - 1 + i * 0.05,
  }));
  return {
    ticker, name: `${ticker} Corp`, currency: 'USD', category: 'overseas', registered: true,
    current_price: last.close, previous_price: last.close - 1, change: 1, change_pct: 0.5, price_date: last.date,
    history_start: points[0].date, history_end: last.date, range: 'all', market: {},
    points, ichimoku_projection: { day: projection, week: projection, month: projection },
    transactions: [
      { date: points[40].date, side: 'BUY', qty: 3, price: points[40].close, currency: 'USD', member: 'A', account: 'A · 계좌' },
      { date: points[41].date, side: 'BUY', qty: 1, price: points[41].close, currency: 'USD', member: 'A', account: 'A · 계좌' },
      { date: points[90].date, side: 'SELL', qty: 2, price: points[90].close, currency: 'USD', member: 'A', account: 'A · 계좌' },
    ],
  };
}

// 화면이 받은 포트폴리오(빈 계좌) — 종목 머리·범례가 읽는다
h.evaluate(ctx, 'data = { members: [], tickers: [], fx: {}, totals: { value_krw: 0 }, us_market: {}, kr_market: {} };');
const canvas = ctx.document.getElementById('chartCanvas');
canvas.clientWidth = 1200;
const drawn = () => String(canvas.innerHTML);
const set = code => h.evaluate(ctx, code);

// ── 종목 차트: 선·캔들 × 보조지표 × 로그 × 기간·단위 ──
const payload = pricePayload('TEST', 520, 100);
set('chartTicker = "TEST"; chartComparePayloads = [];');
for (const type of ['line', 'candle']) {
  for (const overlays of [false, true]) {
    for (const [range, interval] of [['6m', 'day'], ['1y', 'day'], ['all', 'day'], ['all', 'week']]) {
      set(`chartType = ${JSON.stringify(type)}; chartShowBollinger = ${overlays}; chartShowIchimoku = ${overlays}; chartLogScale = ${overlays};
           chartRange = ${JSON.stringify(range)}; chartInterval = ${JSON.stringify(interval)};`);
      canvas.innerHTML = '';
      ctx.renderLineChart(payload);
      const label = `${type} overlays=${overlays} ${range}/${interval}`;
      assert.match(drawn(), /<svg class="line-chart single-price-chart/, label);
      assert.match(drawn(), /id="chartHoverLayer"/, label);
      assert.match(drawn(), type === 'candle' ? /class="chart-candles"/ : /class="chart-line"/, label);
      assert.equal(/class="chart-ichi-line tenkan"/.test(drawn()), overlays, label);
      assert.equal(/class="chart-bb-line outer"/.test(drawn()), overlays, label);
      if (range === 'all') assert.match(drawn(), /class="trade-marker (buy|sell)"/, label);   // 매매는 이력 앞쪽에 있다
      assert.doesNotMatch(drawn(), /NaN|undefined/, label);
    }
  }
}

// 봉이 모자라면 빈 안내
set('chartType = "line"; chartRange = "all"; chartInterval = "day"; chartShowBollinger = false; chartShowIchimoku = false; chartLogScale = false;');
ctx.renderLineChart({ ...payload, points: payload.points.slice(0, 1), transactions: [] });
assert.match(drawn(), /chart-empty/);

// ── 비교 차트 ──
const other = pricePayload('OTHER', 520, 50);
set('chartComparePayloads = [];');
h.evaluate(ctx, 'chartComparePayloads')
  .push({ ...other, transactions: [] });
set('chartRange = "1y"; chartInterval = "day";');
canvas.innerHTML = '';
ctx.renderLineChart(payload);
assert.match(drawn(), /<svg class="line-chart/);
assert.match(drawn(), /compareDot-/);
assert.doesNotMatch(drawn(), /NaN|undefined/);
set('chartComparePayloads = [];');

// ── 성과 차트 ──
const perfPoints = payload.points.slice(-260).map((point, index) => ({
  date: point.date, value: 1e8 + index * 1e5, value_fixed: 1e8 + index * 9e4, trade_cash: 0, flow: 0, dividend: index * 10,
  twr: 1 + index * 0.001, twr_fixed: 1 + index * 0.0009,
}));
const perfPayload = {
  accounts: [{ id: '1', member: 'A', name: '계좌' }], holdings_count: 3, basis: 'snapshot', twr_basis: 'securities',
  dividends_included: true, coverage_start: perfPoints[0].date, points: perfPoints,
  account_series: [{ id: '1', name: 'A · 계좌', points: perfPoints }],
  indexes: { SP500: { ticker: 'SP500', name: 'S&P 500', points: perfPoints.map((p, i) => ({ date: p.date, value: 5000 + i })) } },
};
ctx.document.bySelector.set('#chartView .chart-stage', h.element({ insertBefore() {} }));   // 컨트롤을 범례 줄로 옮겼다 돌려놓는 자리
set('performanceChartOpen = true; chartTicker = null; chartRange = "1y";');
canvas.innerHTML = '';
// 차트 높이는 '화면에서 차트 위를 뺀 나머지'로 잰다. 범례 줄에 같이 놓이는 기간 버튼이 그 전에 채워져 있어야 한다 —
// 재고 나서 채우면 범례가 두 줄로 넘어가, 화면을 연 첫 그림만 38px 높았다(2026-12-27).
const rangeHost = ctx.document.getElementById('chartRangeHost');
rangeHost.innerHTML = '';
const measure = ctx.performanceChartLayout;
let rangeButtonsWhenMeasured = null;
ctx.performanceChartLayout = layoutCtx => {
  rangeButtonsWhenMeasured = String(rangeHost.innerHTML);
  return measure(layoutCtx);
};
ctx.renderPerformanceChart(perfPayload);
ctx.performanceChartLayout = measure;
assert.match(rangeButtonsWhenMeasured, /data-chart-range=/, '기간 버튼은 높이를 재기 전에 그려져 있어야 한다');
assert.match(drawn(), /<svg class="line-chart/);
assert.match(drawn(), /perfDot-/);
assert.doesNotMatch(drawn(), /NaN|undefined/);

console.log('ok chart render smoke');
