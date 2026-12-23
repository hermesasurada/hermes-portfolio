// 좁은 화면 차트 숫자 크기(2026-12-24): 화면에서 9px이 되게 배율로 거꾸로 계산하고, 여백·상자가 글자를 따라간다.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());
const read = name => fs.readFileSync(path.join(__dirname, '../portfolio_static', name), 'utf8');

for (const px of [320, 340, 393]) {
  const size = ctx.compactChartNumSize({ clientWidth: px });
  assert.ok(Math.abs(size * px / 980 - 9) < 0.5, `${px}px: ${size}`);
}
assert.equal(ctx.compactChartNumSize({ clientWidth: 940 }), 11.5);        // 태블릿 폭은 예전 크기
assert.equal(ctx.compactChartNumSize(null), ctx.compactChartNumSize({ clientWidth: 340 }));
assert.equal(ctx.chartNumTextWidth('1,234', 10), 30);
assert.equal(ctx.chartNumTextWidth('12원', 10), 22);                      // 한글은 전각

// '선택 기간' 상자: 넷째 줄 글자까지 상자 안에 들고, 고점 표시를 덮으면 오른쪽에서 시작한다(끌어 둔 자리는 유지)
const size = 26;
const box = ctx.chartMetricsOverlaySize(size);
assert.ok(box.height > size * 2.95 + size * 1.4 * 3 + size * .3);
const store = new Map();
ctx.storageGet = key => store.get(key) ?? null;
ctx.storageSet = (key, value) => store.set(key, value);
const draw = (compact, avoid) => ctx.renderDraggableChartMetricsOverlay([['등락', { text: '1.0%', cls: 'up' }]],
  { left: 14, top: 12 }, 800, 600, compact, avoid);
assert.match(draw(size, { x: 40, y: 60 }), /data-default-x="1"[\s\S]*?translate\((?!0\.00)[\d.]+, 0\.00\)/);
assert.match(draw(size, { x: 700, y: 60 }), /data-default-x="0"[\s\S]*?translate\(0\.00, 0\.00\)/);
assert.match(draw(0, { x: 40, y: 60 }), /data-default-x="0"/);            // PC는 그대로
ctx.saveChartOverlayPosition('price', { x: 0, y: 0 });
assert.match(draw(size, { x: 40, y: 60 }), /translate\(0\.00, 0\.00\)/);

// 크기는 그릴 때 SVG에 넣는다 — 좁은 화면 고정값을 CSS에 다시 두지 않는다
for (const name of ['app-line-chart.js', 'app-chart-compare.js', 'app-charts.js']) {
  assert.match(read(name), /style="--chart-num-size:\$\{numSize\}px"/, name);
}
for (const block of h.mediaBlocks(read('styles.css'), '(max-width: 980px)')) assert.doesNotMatch(block.text, /--chart-num-size:\s*\d/);
console.log('ok mobile chart text size');

// 날짜 라벨: 좁은 화면은 글자 폭으로 겹치는 것을 최근 쪽부터 남기고 뺀다, PC는 준 대로 그린다
const labels = [20, 60, 200, 340].map(x => ({ x, text: '26.07' }));
const count = markup => (markup.match(/<text/g) || []).length;
const box2 = { left: 14, right: 340, y: 100 };
assert.equal(count(ctx.chartXLabelsMarkup(labels, { ...box2, numSize: 26 })), 3);
assert.doesNotMatch(ctx.chartXLabelsMarkup(labels, { ...box2, numSize: 26 }), /x="20.00"/);
assert.equal(count(ctx.chartXLabelsMarkup(labels, box2)), 4);
