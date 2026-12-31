// 모바일 개별종목 툴바 한 줄(2026-11-16): '목록'은 아이콘,
// 거래까지 늘 보이고 부가 기능은 ⋯ 메뉴로(2026-12-31). PC는 그대로 한 줄.
const assert = require('node:assert/strict');
const h = require('./harness');
const html = h.readStatic('index.html');
const css = h.readStatic('styles.css');
const back = html.slice(html.indexOf('id="chartBack"') - 60, html.indexOf('</button>', html.indexOf('id="chartBack"')));
assert.match(back, /aria-label="목록"/, '아이콘만 보일 때 접근성 이름');
assert.match(back, /<svg class="nav-icon"/);
assert.match(back, /<span>목록<\/span>/, 'PC는 글자 그대로');
const mobile = h.mediaBlocks(css, '(max-width: 980px)').map(b => b.text).join('\n');
assert.match(mobile, /#chartBack\.chart-back-btn > span \{ display: none; \}/);
assert.match(mobile, /#chartBack\.chart-back-btn \.nav-icon \{ display: block; \}/);
const extra = html.slice(html.indexOf('id="chartExtra"'), html.indexOf('</div>', html.indexOf('id="chartExtra"')));
for (const id of ['chartEtfHoldings', 'chartEtfExposure', 'chartCompanyEvents', 'chartNaverLink']) assert.ok(extra.includes(`id="${id}"`), id);
for (const id of ['chartBack', 'chartInterestOpen', 'chartTxHistoryOpen', 'chartTradeOpen']) assert.ok(!extra.includes(`id="${id}"`), `${id}는 늘 보인다`);
assert.match(h.withoutMediaBlocks(css, '(max-width: 980px)'), /\.chart-extra \{ display: contents; \}\s*\.chart-more-btn \{ display: none; \}/);
assert.match(mobile, /\.chart-extra \{ display: none; \}/);
assert.doesNotMatch(mobile, /title-tools:has\(> #chartBack:not\(\.hidden\)\) \{[^}]*overflow-x/, '가로로 밀어야 보이는 버튼이 없어야 한다');
assert.match(mobile, /title-tools:has\(> #chartBack:not\(\.hidden\)\) \{[^}]*flex-wrap: nowrap/);
// 스크롤바 정책: 표준 scrollbar-width 선언 금지
assert.doesNotMatch(mobile.slice(mobile.indexOf('title-tools:has(> #chartBack')), /scrollbar-width\s*:/);
console.log('mobile chart toolbar checks passed');
