// 신규 상장 종목(전체 이력 한 달 미만)은 봉을 플롯 폭에 늘리지 않고 22칸 간격으로 왼쪽부터 채운다(2026-12-01 사용자 지시).
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const h = require('./harness');
const ctx = h.loadScripts(h.createContext());
const run = code => vm.runInContext(code, ctx);

const pts = dates => dates.map((date, i) => ({ date, close: 90 + i }));
ctx.newListing = { history_start: '2026-11-19', history_end: '2026-11-30',
  points: pts(['2026-11-19', '2026-11-20', '2026-11-23', '2026-11-24', '2026-11-25', '2026-11-27', '2026-11-30']) };
ctx.seasoned = { history_start: '2025-01-02', history_end: '2026-11-30', points: pts(['2026-11-24', '2026-11-25', '2026-11-30']) };
ctx.oneDay = { points: pts(['2026-11-30']) };
assert.equal(run('chartMinSlotCount(newListing)'), 22, '이력 11일 → 22칸');
assert.equal(run('chartMinSlotCount(oneDay)'), 22, '상장 당일(이력 1점)도 왼쪽부터');
assert.equal(run('chartMinSlotCount(seasoned)'), 0, '이력이 긴 종목의 1W는 평소처럼 늘린다');

// 배치식: 봉 수가 칸 수보다 적으면 칸 간격을 유지한다(늘어나지 않음).
const src = fs.readFileSync('portfolio_static/app-line-chart.js', 'utf8');
assert.match(src, /const slotCount = Math\.max\(points\.length \+ futureCount, chartMinSlotCount\(payload\)\);/);
const xSpanExpr = src.match(/const xSpan = (Math\.max\(1, plotW[^;]+);/)[1];
const span = (n, slotCount) => vm.runInNewContext(xSpanExpr, { Math, plotW: 1000, candleInset: 0, points: { length: n }, slotCount });
assert.equal(span(5, 5), 1000, '봉 수 = 칸 수면 폭 전체');
assert.ok(Math.abs(span(5, 22) - 4 * 1000 / 21) < 1e-9, '5봉 / 22칸 → 왼쪽 4칸 간격만');
console.log('new listing left fill ok');

// 날짜 라벨 간격도 봉이 차지한 비율만큼 성기게(좁은 화면에서 11/23·11/24가 겹치던 문제).
assert.match(src, /const usedSlotShare = \(points\.length \+ futureCount\) \/ slotCount;/);
const everyExpr = src.match(/const labelEvery = ([^;]+);/)[1];
const every = (ticks, share) => vm.runInNewContext(everyExpr, { Math, vGrid: { ticks: { length: ticks } }, usedSlotShare: share });
assert.equal(every(60, 1), 8, '평소(칸 = 봉) 규칙 그대로');
assert.equal(every(5, 5 / 22), 3, '5봉 / 22칸 → 세 칸마다');
