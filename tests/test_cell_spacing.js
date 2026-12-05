// 계좌표·관심목록 칸 정렬·여백 통일(2026-12-05 사용자 지시 '값의 길이를 고려해 최소 여백 확보, 세로선에 붙지 않게').
const assert = require('node:assert/strict');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());
const run = code => h.plain(h.evaluate(ctx, code));
const strip = s => String(s).replace(/<[^>]+>/g, '');

// 음수 금액도 조·억으로 줄인다 — 예전엔 '-1,283,050.91억'이 칸을 넘쳤다. 부호는 통화 기호 앞.
assert.equal(run('marketCapText(-128305091000000, "KRW")'), '-128.3조');
assert.equal(run('marketCapText(-672877000000, "KRW")'), '-6,729억');
assert.equal(run('marketCapText(1312797800000000, "KRW")'), '1312.8조');
assert.equal(run('marketCapText(-527250000000, "JPY")'), '-¥527.25B');
assert.equal(run('marketCapText(4520000000000, "USD")'), '$4.52T');

// 네 자리 이상 값은 소수를 뗀다. 1,000 미만은 자릿수 그대로.
assert.equal(strip(run('signedPercentText(2744.4, 1)')), '▲2,744%');
assert.equal(strip(run('signedPercentText(113.7, 1)')), '▲113.7%');
assert.equal(run('fractionPercentText(-1205.156)'), '-120,516%');
assert.equal(run('fractionPercentText(-0.105)'), '-10.5%');
assert.equal(run('rawPercentText(1645.2)'), '1,645%');
assert.equal(run('peText(-20712.5)'), '-20,713');
assert.equal(run('peText(115.94)'), '115.9');
assert.equal(run('trendDeviationText(133.04)'), '±133.0%');

// 여백 규칙: 세 표 공통으로 칸 6px · 세로선 앞 10px · 세로선 뒤 8px, 좁은 화면은 4·6·6.
const css = h.readStatic('styles.css');
const desktop = h.withoutMediaBlocks(css, '(max-width: 980px)');
assert.match(desktop, /\.interest-detail-list th,\n\.interest-detail-list td \{\n  padding: 9px 6px;/);
assert.match(desktop, /#interestTableWrap \.interest-detail-list td:has\(\+ \.hidden \+ \.group-start\) \{\n  padding-right: 10px;/);
assert.match(desktop, /#detailTableWrap td:not\(\.hidden\):has\(\+ \.hidden \+ \.group-start\) \{ padding-right: 10px; \}/);
assert.match(desktop, /#detailTableWrap td\.group-start \{ padding-left: 8px; \}/);
// RSI·BB·이격 칸만 따로 좁힌 여백(1~2px)은 없앴다 — 틴트 칩이 옆 칸·세로선에 붙었다.
assert.doesNotMatch(desktop, /padding-left: 1px;\n  padding-right: 1px;/);
assert.doesNotMatch(css, /td\[data-interest-group="momentum"\] \{[^}]*padding-left: 2px/);
assert.match(css, /\.indicator-tone \{[^}]*margin: -1px -3px;/);
// 숫자 열 머리글은 값과 같이 오른쪽 정렬(묶음 이름 칸은 가운데 그대로)
assert.match(desktop, /#detailTableWrap thead \.detail-col-head th,[\s\S]*?\.interest-col-head th:not\(\.interest-delete-col\) \{\n  text-align: right;/);
const mobile = h.mediaBlocks(css, '(max-width: 980px)').map(b => b.text).join('\n');
assert.match(mobile, /--col-scale: \.9;/);
assert.match(mobile, /#detailTableWrap :is\(th, td\):not\(\.hidden\):has\(\+ \.hidden \+ \.group-start\) \{\n    padding-right: 6px;/);

// 관심목록 열 폭: 값이 긴 열은 넓혔다(실측 2026-12-05, 675종목 + 지수·환율 그룹에서 넘치는 칸 0).
const width = key => run(`INTEREST_COLUMNS.find(c => c.key === "${key}").width`);
assert.equal(width('net_cash'), 94);
assert.equal(width('free_cash_flow'), 90);
assert.equal(width('market_cap_usd'), 92);
assert.equal(width('current_price'), 94);
assert.equal(width('ma200_pct'), 66);
console.log('cell spacing ok');
