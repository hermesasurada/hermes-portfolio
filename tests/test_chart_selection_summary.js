// 구간 끌기 요약 상자(2026-12-14 사용자 지시): 날짜축 틈의 한 줄 대신 고른 구간 위(가격 칸 안)에 두 줄로.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());

const plot = { left: 14, top: 12, width: 900, height: 400 };
const box = { boxW: 200, boxH: 40 };
const place = extra => ctx.chartSelectionSummaryPlacement({ x1: 300, x2: 500, ...box, plot, ...extra });

// 기본: 구간 가운데, 가격 칸 위쪽
let at = place({});
assert.equal(at.side, 'top');
assert.equal(at.x, 300);            // (300+500)/2 − 100
assert.equal(at.y, 18);             // 위 12 + 여백 6

// 플롯 밖으로 나가지 않게 안쪽으로 당긴다
assert.equal(ctx.chartSelectionSummaryPlacement({ x1: 14, x2: 40, ...box, plot }).x, 20);
assert.equal(ctx.chartSelectionSummaryPlacement({ x1: 880, x2: 914, ...box, plot }).x, 708);   // 14+900−6−200

// 상자 밑에 가격선이 지나가면 아래쪽으로
at = place({ spans: [{ x: 400, top: 30, bottom: 30 }] });
assert.equal(at.side, 'bottom');
assert.equal(at.y, 366);            // 12+400−6−40
// 상자 가로 범위 밖의 봉은 따지지 않는다
assert.equal(place({ spans: [{ x: 100, top: 30, bottom: 30 }] }).side, 'top');
// 캔들은 고가~저가 범위로 본다
assert.equal(place({ spans: [{ x: 400, top: 10, bottom: 200 }] }).side, 'bottom');
// 다른 상자('선택 기간'·고점 표시)와 겹쳐도 아래쪽으로
assert.equal(place({ blocked: [{ x: 280, y: 20, width: 60, height: 30 }] }).side, 'bottom');
assert.equal(place({ blocked: [{ x: 600, y: 20, width: 60, height: 30 }] }).side, 'top');
// 위·아래 다 막히면 위쪽
assert.equal(place({ spans: [{ x: 400, top: 30, bottom: 30 }, { x: 410, top: 380, bottom: 380 }] }).side, 'top');
// 값 없는 봉은 건너뛴다
assert.equal(place({ spans: [{ x: 400, top: NaN, bottom: NaN }] }).side, 'top');

const root = path.join(__dirname, '..', 'portfolio_static');
const js = fs.readFileSync(path.join(root, 'app-line-chart.js'), 'utf8');
const css = fs.readFileSync(path.join(root, 'styles.css'), 'utf8');
// 두 줄(등락 / 기간·가격)이고 자리는 공용 함수가 정한다
assert.match(js, /id="chartSelectionSummaryChange"/);
assert.match(js, /id="chartSelectionSummaryRange"/);
assert.match(js, /chartSelectionSummaryPlacement\(\{/);
// 날짜축 틈에 두던 옛 자리와 그 때문에 비워 두던 아래 여백은 없앴다
assert.doesNotMatch(js, /selectionSummaryY/);
assert.match(js, /const pad = \{ top: 12, right: Math\.max\(58, [^;]*bottom: compactChart \? Math\.ceil\(numSize \+ 12\) : 22, left: 14 \};/);
// 등락 줄이 기간 줄보다 크다
const size = cls => Number(css.match(new RegExp(`\\.${cls} \\{[^}]*font-size: ([\\d.]+)px`))[1]);
assert.ok(size('chart-selection-summary-change') > size('chart-selection-summary-range'));

console.log('ok chart selection summary');
