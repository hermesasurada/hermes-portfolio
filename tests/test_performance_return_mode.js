// 성과 '누적 | 연평균'(2026-12-01 사용자 지시): 요약 띠·선 끝 라벨만 바꾸고, 1년 미만은 연환산하지 않는다.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const h = require('./harness');
const root = path.join(__dirname, '../portfolio_static');
const ctx = h.loadScripts(h.createContext());
Object.assign(ctx, {storageGet: () => null, storageSet: () => {}});
h.evaluate(ctx, 'performanceIndexes = {SP500:true}; performanceFixedFx = true; chartRange = "3y";');

const day = d => new Date(`${d}T00:00:00`).getTime();
const pts = (start, end, close) => [{date: start, close: 0, time: day(start)}, {date: end, close, time: day(end)}];
// 정확히 2년(731일) 누적 +44% → 연평균 (1.44)^(365.25/731) − 1 ≈ +19.98%
const twoYears = pts('2024-12-01', '2026-12-01', 44);
const series = [
  {key: 'portfolio', primary: true, name: '선택 계좌', color: 'var(--brand)', points: twoYears},
  {key: 'portfolio-fixed', base: 'portfolio', fixed: true, name: '선택 계좌 · 고정환율', color: 'var(--brand)', points: pts('2024-12-01', '2026-12-01', 21)},
  {key: 'SP500', name: 'S&P 500', color: '#c026d3', points: pts('2024-12-01', '2026-12-01', 21)},
];

// 기본은 누적
assert.equal(h.evaluate(ctx, 'performanceReturnMode'), 'cumulative');
let summary = ctx.performanceSummary({twr_basis: 'full'}, series);
assert.match(summary, /3Y 수익률 · 선택 계좌<\/span><strong class="perf-summary-value up">\+44\.0%/);

// 연평균: 본 수치·고정환율·지수 모두 같은 방식으로 연환산하고 차이(%p)도 연환산끼리 뺀다
h.evaluate(ctx, 'performanceReturnMode = "annual";');
const annual = v => (Math.pow(1 + v / 100, 365.25 / 730) - 1) * 100;
assert.ok(Math.abs(ctx.performanceDisplayReturn(twoYears) - annual(44)) < 1e-9);
summary = ctx.performanceSummary({twr_basis: 'full'}, series);
assert.match(summary, /3Y 연평균 수익률 · 선택 계좌<\/span><strong class="perf-summary-value up">\+20\.0%/);
assert.match(summary, /S&amp;P 500 대비<\/span><b class="up">\+10\.0%p<\/b><small>지수 \+10\.0%<\/small>/);
assert.match(summary, /고정환율<\/span><b class="up">\+10\.0%<\/b><small>환율 효과 \+10\.0%p<\/small>/);

// 1년 미만은 연환산하지 않는다 — 누적을 보이고 캡션에 밝힌다
h.evaluate(ctx, 'chartRange = "6m";');
const half = [{...series[0], points: pts('2026-06-01', '2026-12-01', 10)}];
assert.equal(ctx.performanceDisplayReturn(half[0].points), 10);
summary = ctx.performanceSummary({twr_basis: 'full'}, half);
assert.match(summary, /6M 수익률\(1년 미만 · 누적\) · 선택 계좌<\/span><strong class="perf-summary-value up">\+10\.0%/);

// 손실 −100% 이하·점 부족은 누적 그대로/없음
assert.equal(ctx.performanceDisplayReturn(pts('2023-01-01', '2026-01-01', -100)), -100);
assert.equal(ctx.performanceDisplayReturn([]), null);

// 화면: 상세 옆 버튼 묶음, 선 끝 라벨은 연평균 값(shown), 선·툴팁은 누적 그대로
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf8');
assert.ok(html.indexOf('id="performanceReturnMode"') > html.indexOf('id="performanceDetailControl"'));
assert.match(html, /data-perf-return="cumulative"[^>]*>누적<\/button>\s*<button[^>]*data-perf-return="annual"[^>]*>연평균<\/button>/);
const js = fs.readFileSync(path.join(root, 'app-charts.js'), 'utf8');
assert.match(js, /esc\(pctChartLabel1\(label\.shown\)\)/);
assert.match(js, /ct-pct \$\{cls\}">\$\{esc\(pctChartLabel1\(point\.close\)\)\}/);
console.log('performance return mode: cumulative/annual summary, short-period fallback passed');
