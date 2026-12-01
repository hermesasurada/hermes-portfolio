const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const context = vm.createContext({ window: {}, Intl });
vm.runInContext(`function esc(s) { return String(s).replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;'); }`, context);
// 등락 방향 등 공용 서식은 실제 format.js를 쓴다 — 테스트가 심어 둔 스텁은 그 뒤에 다시 덮는다.
{
  const stubs = { ...context };
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../portfolio_static/format.js'), 'utf8'), context);
  Object.assign(context, stubs);
}
vm.runInContext(fs.readFileSync(path.join(__dirname, "../portfolio_static/app-cash-flows.js"), "utf8"), context);
const run = code => vm.runInContext(code, context);
assert.equal(run("cashFlowEntryPayload({accountId:'1',date:'2026-09-11',side:'deposit',amount:'6.2'}).amount"), 62000);
assert.equal(run("cashFlowEntryPayload({accountId:'1',date:'2026-09-11',side:'withdrawal',amount:'6.2'}).amount"), -62000);
assert.equal(run("cashFlowEntryPayload({accountId:'1',date:'2026-09-11',side:'deposit',amount:'0.0001'}).amount"), 1);
assert.equal(run("cashFlowEntryPayload({accountId:'1',date:'2026-09-11',side:'deposit',amount:'6.2'}).currency"), 'KRW');
for (const value of ['', '0', '-1', 'NaN', 'Infinity']) {
  assert.throws(() => run(`cashFlowEntryPayload({accountId:'1',date:'2026-09-11',side:'deposit',amount:${JSON.stringify(value)}})`));
}
assert.match(run("cashFlowsTableMarkup(buildCashFlowsMatrix([{id: 1, name: '해외주식'}], []))"), /<strong>해외주식<\/strong>/);
run(`
  const accounts = [{id: 1, memberName: 'Test', name: '<Account>'}, {id: 2, name: 'Empty'}];
  const flows = [
    {id: 1, account_id: 1, flow_date: '2024-01-01', amount: 100, currency: 'KRW'},
    {id: 2, account_id: 1, flow_date: '2024-01-01', amount: -100, currency: 'KRW'},
    {id: 3, account_id: 1, flow_date: '2024-02-01', amount: 12.34, currency: 'USD', note: '<note>'},
    {id: 4, account_id: 1, flow_date: '2024-02-01', amount: 500, currency: 'KRW'},
    {id: 5, account_id: 3, flow_date: '2024-01-15', amount: -10, currency: 'EUR', account_name: 'Archived'},
  ];
  const matrix = buildCashFlowsMatrix(accounts, flows);
`);
assert.equal(run("matrix.accounts.length"), 3); // includes empty and missing account
assert.equal(run("matrix.rows.length"), 3); // only dates with entries, no generated calendar
assert.equal(run("matrix.rows[0].date"), "2024-02-01");
assert.equal(run("matrix.rows[2].cells.get('1').length"), 2); // zero-net date is retained
assert.equal(run("matrix.totals.get('1').length"), 4); // original entries kept for later editing
assert.match(run("cashFlowsAmountMarkup(matrix.rows[2].cells.get('1'))"), /cash-flows-amount\">0/);
const mixed = run("cashFlowsAmountMarkup(matrix.rows[0].cells.get('1'))");
assert.match(mixed, /\+12.34<small>USD/);
assert.match(mixed, /\+0<\/span>/);
assert.match(run("cashFlowsAmountMarkup([{amount: 10000, currency: 'KRW'}])"), /\+1<\/span>/);
assert.match(run("cashFlowsAmountMarkup([{amount: -12345678, currency: 'KRW'}])"), /−1,235<\/span>/);
assert.match(run("cashFlowsAmountMarkup([{amount: 3000, currency: 'KRW'}, {amount: 3000, currency: 'KRW'}])"), /\+1<\/span>/); // sum before rounding
assert.match(run("cashFlowsAmountMarkup([{amount: -5000, currency: 'KRW'}])"), /−1<\/span>/);
assert.match(run("cashFlowsAmountMarkup(matrix.totals.get('3'))"), /cash-flows-amount\">−10/);
// 입출금은 +/− 부호로만 — 상승·하락 색 클래스를 붙이지 않는다(2026-11-20).
assert.doesNotMatch(run("cashFlowsAmountMarkup([{amount: 10000, currency: 'KRW'}, {amount: -5, currency: 'USD'}])"), /class="[^"]*\b(up|down|flat)\b/);
// 날짜순 목록 보기: 값이 있는 (일자, 계좌)만 한 줄씩, 맨 위에 합계.
{
  const list = run("cashFlowsListMarkup(matrix)");
  assert.equal((list.match(/<tr data-account-id=/g) || []).length, run("matrix.rows.reduce((n, row) => n + row.cells.size, 0)"));
  assert.match(list, /class="cash-flows-total"><th scope="row">순입금 합계<\/th>/);
  assert.doesNotMatch(list, /cash-flows-empty/);   // 빈 칸이 없다
  assert.ok(list.indexOf('2024-02-01') < list.indexOf('2024-01-15'), '최신 날짜가 위');
}
assert.match(run("cashFlowsAmountMarkup(undefined)"), /—/);
const html = run("cashFlowsTableMarkup(matrix)");
assert.match(html, /&lt;Account>/);
assert.doesNotMatch(html, /title=|&lt;note>/);
const special = run(`cashFlowsTableMarkup(buildCashFlowsMatrix(accounts, [
  {account_id: 1, flow_date: '2024-01-01', amount: 10000, currency: 'KRW', note: '일반 입금'},
  {account_id: 1, flow_date: '2024-01-01', amount: 20000, currency: 'KRW', note: '사용자 승인 추정 보정 <메모>'},
]))`);
assert.equal((special.match(/title=/g) || []).length, 1); // detail only, never annual total
assert.match(special, /title="20,000 KRW · 사용자 승인 추정 보정 &lt;메모>"/);
assert.doesNotMatch(special, /일반 입금/);
for (const note of ['현물 증여', '상장폐지 현금정산', '매수일 기준 추정 입금']) {
  assert.match(run(`cashFlowsTableMarkup(buildCashFlowsMatrix(accounts, [{account_id: 1, flow_date: '2024-01-01', amount: 10000, currency: 'KRW', note: ${JSON.stringify(note)}}]))`), /title=/);
}
assert.equal((html.match(/scope="col"/g) || []).length, 4);
assert.equal((html.match(/<td /g) || []).length, 12);
assert.match(html, /data-account-id="1" data-flow-date="2024-02-01"/);
assert.match(html, /<time datetime="2024-02-01">02-01<\/time>/);
assert.doesNotMatch(html, />2024-02-01<\/time>/);
const page = fs.readFileSync(path.join(__dirname, "../portfolio_static/index.html"), "utf8");
const popup = page.match(/<dialog[^>]*id="cashFlowsModal"[\s\S]*?<\/dialog>/)[0];
assert.doesNotMatch(popup, /cashFlowsRefresh|cashFlowsHelp|cash-flows-footnote|cash-flows-toolbar/);
const script = fs.readFileSync(path.join(__dirname, "../portfolio_static/app-cash-flows.js"), "utf8");
assert.doesNotMatch(script, /cashFlowsRefresh|data-cash-selection|cashSelection/);
assert.match(popup, /id="cashFlowsPrevYear"/);
assert.match(popup, /id="cashFlowsNextYear"/);
// Initialization must work with only the controls still present in the page.
const ids = [...page.matchAll(/id="([^"]+)"/g)].map(match => match[1]);
const elements = new Map();
const sideButtons = ['deposit', 'withdrawal'].map(side => ({
  dataset: { side }, attrs: {}, classes: new Set(side === 'deposit' ? ['active'] : []), handlers: {},
  classList: { toggle(name, on) { on ? this.owner.classes.add(name) : this.owner.classes.delete(name); } },
  setAttribute(name, value) { this.attrs[name] = value; },
  addEventListener(type, fn) { this.handlers[type] = fn; },
}));
sideButtons.forEach(btn => { btn.classList.owner = btn; });
context.document = {
  getElementById(id) {
    assert.ok(ids.includes(id), `Missing element: ${id}`);
    if (!elements.has(id)) elements.set(id, { value: '', addEventListener() {} });
    return elements.get(id);
  },
  querySelectorAll(selector) {
    assert.equal(selector, '.cash-flow-side-toggle .seg-btn');
    return sideButtons;
  },
};
run("initCashFlowsModal()");
// 입출금 구분 = 토글 버튼(2026-12-01 사용자 지시): 드롭다운 없이 hidden 값과 버튼 상태가 함께 바뀐다.
assert.doesNotMatch(page, /<select id="cashFlowSide"/);
assert.match(page, /<input id="cashFlowSide" type="hidden" value="deposit">/);
assert.match(page, /class="segmented cash-flow-side-toggle"[^>]*>\s*<button class="seg-btn active" type="button" data-side="deposit"/);
sideButtons[1].handlers.click();
assert.equal(elements.get('cashFlowSide').value, 'withdrawal');
assert.deepEqual([...sideButtons[1].classes], ['active']);
assert.equal(sideButtons[0].classes.size, 0);
assert.equal(sideButtons[1].attrs['aria-pressed'], 'true');
sideButtons[0].handlers.click();
assert.equal(elements.get('cashFlowSide').value, 'deposit');
assert.equal(run("buildCashFlowsMatrix(accounts, []).rows.length"), 0);
assert.equal(run("buildCashFlowsMatrix(accounts, []).accounts.length"), 2);
assert.equal(run("flows[0].amount"), 100); // no input mutation
assert.equal(run("filterCashFlowsMatrix(matrix, null) === matrix"), true);
assert.equal(run("filterCashFlowsMatrix(matrix, new Set(['3'])).accounts.length"), 1);
assert.equal(run("filterCashFlowsMatrix(matrix, new Set(['3'])).rows.length"), 1);
assert.equal(run("filterCashFlowsMatrix(matrix, new Set(['3'])).rows[0].date"), '2024-01-15');
assert.equal(run("filterCashFlowsMatrix(matrix, new Set(['1'])).count"), 4);
assert.equal(run("filterCashFlowsMatrix(matrix, new Set(['1'])).rows.map(r => r.date).join(',')"), '2024-02-01,2024-01-01');
assert.equal(run("filterCashFlowsMatrix(matrix, new Set(['2'])).rows.length"), 0);
assert.equal(run("filterCashFlowsMatrix(matrix, new Set()).accounts.length"), 0);
assert.equal(run("filterCashFlowsMatrix(matrix, new Set()).count"), 0);
run(`
  const annual = buildCashFlowsMatrix(accounts, [...flows,
    {account_id: 1, flow_date: '2023-12-31', amount: 30000, currency: 'KRW'},
    {account_id: 1, flow_date: '2025-01-01', amount: 50000, currency: 'KRW'},
  ]);
  const year2024 = filterCashFlowsMatrix(annual, new Set(['1']), 2024);
`);
assert.equal(run("year2024.count"), 4);
assert.equal(run("year2024.rows.map(r => r.date).join(',')"), '2024-02-01,2024-01-01');
assert.equal(run("year2024.totals.get('1').filter(e => e.currency === 'KRW').reduce((n,e) => n+e.amount,0)"), 500);
assert.equal(run("filterCashFlowsMatrix(annual, null, 2023).count"), 1);
assert.equal(run("filterCashFlowsMatrix(annual, null, 2026).count"), 0);
assert.equal(run("filterCashFlowsMatrix(annual, null, 2026).totals.size"), 0);
assert.equal(run("filterCashFlowsMatrix(annual, null, 2026).accounts.length"), 3);
assert.match(run("cashFlowsTableMarkup(year2024)"), /연간 순입금/);
console.log("cash flow matrix: grouping, totals, currencies, zero net, empty accounts and escaping passed");

// 계좌 켜기·끄기 = 종류 묶음 단위(2026-12-01 사용자 지시): 해외·국내·연금·퇴직·코인(+모르는 종류는 기타).
run(`
  const typed = [
    {id: 1, type: 'overseas'}, {id: 2, type: 'pension_kr'}, {id: 3, type: 'retirement_kr'}, {id: 4, type: 'overseas'},
    {id: 6, type: 'kr_individual'}, {id: 9, type: 'bitcoin'}, {id: 11},
  ];
`);
assert.equal(run("JSON.stringify(cashFlowGroups(typed).map(g => [g.label, g.ids.join(',')]))"),
  JSON.stringify([['해외', '1,4'], ['국내', '6'], ['연금', '2'], ['퇴직', '3'], ['코인', '9'], ['기타', '11']]));
assert.equal(run("sortCashFlowAccounts(typed).map(a => a.id).join(',')"), '1,4,6,2,3,9,11');
// 전체(null)에서 해외를 누르면 해외만 꺼지고, 다시 누르면 켜진다.
assert.equal(run("[...toggleCashFlowGroup(null, ['1','2','4'], ['1','4'])].join(',')"), '2');
assert.equal(run("[...toggleCashFlowGroup(new Set(['2']), ['1','2','4'], ['1','4'])].sort().join(',')"), '1,2,4');
// 일부만 켜진 묶음은 누르면 모두 켠다.
assert.equal(run("[...toggleCashFlowGroup(new Set(['1']), ['1','2','4'], ['1','4'])].sort().join(',')"), '1,4');
// 표는 값 길이에 맞춘다 — 계좌 수로 계산한 고정 폭(인라인 min-width)과 팝업 폭 변수를 쓰지 않는다.
assert.doesNotMatch(script, /min-width:\$\{86 \+ accounts\.length|--cash-flows-width/);
const css = fs.readFileSync(path.join(__dirname, "../portfolio_static/styles.css"), "utf8");
assert.match(css, /\.cash-flows-table \{ width: max-content; min-width: 0; table-layout: auto;/);
assert.match(css, /\.cash-flows-actions button \{ white-space: nowrap; \}|\.cash-flows-actions button \{ white-space: nowrap/);
console.log("cash flow groups: label, order and toggle passed");
