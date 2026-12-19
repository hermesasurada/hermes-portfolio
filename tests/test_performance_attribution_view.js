// 성과 손익 분해 표(2026-12-18 사용자 지시): 계좌별 손익·주가 효과·환율 효과, 사람별 합계, ETF 추정 열은 값이 있을 때만.
const assert = require('node:assert/strict');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());

const row = (member, name, pnl, price, fxEtf = 0) => ({
  member, name, start_value: 100000000, end_value: 0, pnl, price, fx: pnl - price, fx_direct: pnl - price - fxEtf, fx_etf: fxEtf,
  pnl_pct: pnl / 1e8, price_pct: price / 1e8, fx_pct: (pnl - price) / 1e8,
});
const sum = (rows, extra = {}) => ({
  ...extra, start_value: rows.length * 1e8, pnl: rows.reduce((s, r) => s + r.pnl, 0), price: rows.reduce((s, r) => s + r.price, 0),
  fx: rows.reduce((s, r) => s + r.fx, 0), fx_etf: rows.reduce((s, r) => s + r.fx_etf, 0), pnl_pct: null, price_pct: null, fx_pct: null,
});
const render = data => {
  h.evaluate(ctx, `performanceAttribution = ${JSON.stringify({ key: 'k', data, error: '' })}`);
  return ctx.performanceAttributionHtml();
};

// 원화 계좌의 환율 효과 0은 '-' (→0원 금지), ETF 열은 숨김, 사람이 하나면 합계 줄은 전체 합계만
{
  const rows = [row('Ray', '해외주식', -226420000, -116270000), row('Ray', '한국개별주', -44390000, -44390000)];
  const html = render({ start: '2026-06-02', end: '2026-12-18', fx: [{ currency: 'EUR', change: -0.183 }, { currency: 'USD', change: -0.111 }],
    accounts: rows, members: [sum(rows, { member: 'Ray', count: 2 })], total: sum(rows), etf_exposure: false });
  assert.match(html, /2026-06-02 → 2026-12-18 · 환율 달러 −11\.1% · 유로 −18\.3%/);   // 달러 먼저
  assert.doesNotMatch(html, /→0원/);
  assert.match(html, /<span class="flat">-<\/span>/);
  assert.doesNotMatch(html, /ETF 추정/);
  assert.doesNotMatch(html, /perf-attr-subtotal/);
  assert.match(html, /perf-attr-total/);
  assert.match(html, /class="down">▼2\.26억<\/span><small class="down">▼226\.4%<\/small>/);   // 시작 평가액(1억) 대비, 소수 첫째 자리
}
// 사람이 둘 이상이면 계좌가 둘 이상인 사람에게 합계 줄, ETF 추정 값이 있으면 열을 보인다
{
  const ray = [row('Ray', '해외주식', -1e8, -5e7), row('Ray', '연금저축', -5e7, -3.5e7, -1.4e7)];
  const henry = [row('Henry', '해외주식', -4e7, -2.8e7)];
  const html = render({ start: '2026-06-02', end: '2026-12-18', fx: [], accounts: [...ray, ...henry],
    members: [sum(ray, { member: 'Ray', count: 2 }), sum(henry, { member: 'Henry', count: 1 })], total: sum([...ray, ...henry]), etf_exposure: true });
  assert.equal((html.match(/perf-attr-subtotal/g) || []).length, 1);
  assert.match(html, /Ray 합계/);
  assert.doesNotMatch(html, /Henry 합계/);
  assert.match(html, /환율 중 ETF 추정/);
  assert.match(html, /ETF 추정 = /);
}
// 계산 중·오류·빈 데이터
assert.match(render(null), /손익 분해 계산 중/);
h.evaluate(ctx, `performanceAttribution = { key: 'k', data: null, error: '실패' }`);
assert.match(ctx.performanceAttributionHtml(), /chart-empty">실패/);
// 기준 선택(기간 시작|고점)은 요청 키에 들어가 바꾸면 다시 받는다
assert.notEqual(
  ctx.performanceAttributionKey({ allAccounts: true, accountIds: [], options: { range: '1y', base: 'start' } }),
  ctx.performanceAttributionKey({ allAccounts: true, accountIds: [], options: { range: '1y', base: 'peak' } }),
);
// 성과 차트를 그릴 때 지표판 자리에 분해 표를 그린다
assert.match(h.readStatic('app-charts.js'), /renderPerformanceAttribution\(\);\s*\n\s*loadPerformanceAttribution\(\);/);
console.log('performance attribution view: dash for zero, subtotals, ETF column, loading/error, base key ok');
