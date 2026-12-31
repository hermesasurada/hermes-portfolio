// 배당 팝업(2026-11-26 사용자 지시): 계좌 화면의 '세부내역/배당' 탭을 없애고, 거래내역 옆 '배당' 버튼으로 팝업을 연다.
const assert = require('node:assert/strict');
const h = require('./harness');

// ── 마크업: 탭은 없고, 버튼은 거래내역 버튼 바로 오른쪽, 배당 표는 팝업 안에 있다 ──
const html = h.readStatic('index.html');
const css = h.readStatic('styles.css');
assert.doesNotMatch(html, /detail-tabs|tab-btn|data-tab=/);
assert.match(html, /id="transactionsPopupOpen"[^>]*>거래내역<\/button>\s*(<!--[^>]*-->\s*)?<button[^>]*id="dividendsPopupOpen"[^>]*>배당내역<\/button>/);
assert.match(html, /<dialog[^>]*id="dividendsModal"[\s\S]*?id="dividendsPopupClose"[\s\S]*?id="dividendTableWrap"[\s\S]*?id="dividendRows"[\s\S]*?<\/dialog>/);
assert.doesNotMatch(html, /id="dividendTableWrap"[^>]*class="[^"]*hidden|class="table-wrap hidden" id="dividendTableWrap"/);
// 모바일에서도 배당 버튼은 보인다(거래내역 버튼만 PC 전용)
for (const block of h.mediaBlocks(css, '(max-width: 980px)')) assert.doesNotMatch(block.text, /#dividendsPopupOpen[^{]*\{[^}]*display:\s*none/);
assert.doesNotMatch(css, /\.detail-tabs|\.tab-btn/);
// 열 순서(2026-11-26): 배당율은 종목 바로 다음, 대상은 '계좌'(이름·계좌명 두 줄). 팝업 폭은 표 폭에 맞춘다.
const heads = [...html.match(/<table class="dividend-list">[\s\S]*?<\/thead>/)[0].matchAll(/<th[^>]*>([\s\S]*?)<\/th>/g)].map(m => m[1].replace(/<[^>]+>/g, '').trim());
assert.deepEqual(heads.slice(0, 5), ['지급일자', '계좌', '종목·계좌', '배당율', '주당배당금']);   // '·계좌'는 좁은 화면에서만 보인다
assert.equal(heads.length, 15);
assert.match(css, /\.watch-modal\.dividends-modal \{[^}]*width: fit-content;/);
assert.match(css, /\.dividends-modal \.dividend-list \{ width: 0; min-width: 0; \}/);
// 항목 구분: 계좌 칸 한 줄(block 금지), 실지급액 강조, 열 묶음 세로선
assert.doesNotMatch(css, /\.dividend-owner, \.dividend-account \{ display: block/);
assert.match(css, /td\.net-krw \{\s*font-weight: 700;/);
assert.match(css, /:is\(\[data-dcol="yield"\], \[data-dcol="gross"\], \[data-dcol="net-krw"\], \[data-dcol="growth"\]\) \{\s*border-left: 1px solid var\(--line\);/);
// 세로선 앞 칸(수량·환율·실지급액)은 숫자가 선에 붙지 않게 오른쪽 여백을 더 준다
assert.match(css, /#dividendTableWrap \.dividend-list :is\(th, td\):is\(\[data-dcol="qty"\], \[data-dcol="fx"\], \[data-dcol="net-krw"\]\) \{\s*padding-right: 10px;/);

// 모바일 고정 영역(2026-11-26): 지급일자·종목만 고정, 계좌는 흘려보낸다. 종목 칸도 좁힌다.
assert.match(h.readStatic('app-holdings.js'), /\["#dividendTableWrap table", narrow \? \[0, 1\] : \[0, 1, 2\]\]/);
assert.ok(h.mediaBlocks(css, '(max-width: 980px)').some(block => /\.dividend-list td\[data-dcol="name"\] \{\s*width: 116px;/.test(block.text)));
// 계좌 칸은 이름만(2026-12-05) — 가장 긴 이름에 맞춘 폭. 넓히면 종목명과 벌어진다
assert.match(h.withoutMediaBlocks(css, '(max-width: 980px)'), /\.dividend-list td\[data-dcol="target"\] \{\s*text-align: left;\s*width: 52px;/);
assert.ok(h.mediaBlocks(css, '(max-width: 980px)').some(block => /\.dividend-list \[data-dcol="target"\] \{ display: none; \}/.test(block.text)));
assert.doesNotMatch(css, /\.dividend-account/);
// 필터(2026-12-05): 팝업 머리에 이름·통화 버튼 묶음
assert.match(html, /id="dividendsPopupClose"/);
assert.match(html, /id="dividendFilters"[\s\S]*?id="dividendOwnerSegments"[\s\S]*?id="dividendCurrencySegments"/);

// 항목 줄무늬: 같은 회차(대상별 줄)는 같은 바탕, 다음 회차는 번갈아, 달이 바뀌면 처음부터
{
  const c = h.loadScripts(h.createContext());
  const body = h.element();
  const others = new Map();
  c.document.getElementById = id => (id === 'dividendRows' ? body : (others.get(id) || others.set(id, h.element()).get(id)));
  c.todayLocal = () => '2026-11-26';
  c.schedulePcFrozenColumns = () => {};
  const r = (ticker, pay, target) => ({ticker, name: ticker, pay_date: pay, ex_date: pay, amount: 1, qty: 1, gross: 1, net: 1, net_krw: 1, currency: 'USD', target});
  c.__rows = [r('A', '2026-12-01', 'Ray'), r('A', '2026-12-01', 'Claire'), r('B', '2026-12-02', 'Ray'), r('C', '2026-12-03', 'Ray'), r('D', '2027-01-05', 'Ray')];
  h.evaluate(c, "dividendLoadKey = dividendSelectionKey(); dividendData = {rows: __rows}; sortState.dividend = {key: 'pay_date', dir: 1}; dividendMonthOverrides = new Map([['2027-01', false]]);");
  c.renderDividendTable();
  const bands = body.innerHTML.split('<tr').filter(tr => /dividend-(paid|upcoming)-row/.test(tr))
    .map(tr => (tr.match(/<td[^>]*>[\s\S]*?data-chart-ticker="(\w)"/)?.[1] || '+') + (tr.includes('dividend-band') ? '*' : ''));
  assert.deepEqual(bands, ['A', '+', 'B*', 'C', 'D']);
  // 모든 줄의 칸 이름표가 PC 열 순서와 같아야 좁은 화면에서 옮길 수 있다. 좁은 화면은 지급일·종목·실지급액·주당배당이 먼저.
  const order = [...h.evaluate(c, 'DIVIDEND_COLUMNS')];
  body.innerHTML.split('<tr').filter(tr => /dividend-(paid|upcoming)-row/.test(tr))
    .forEach(tr => assert.deepEqual([...tr.matchAll(/data-dcol="([^"]+)"/g)].map(m => m[1]), order));
  assert.deepEqual([...html.slice(html.indexOf('<table class="dividend-list">')).matchAll(/<th data-dcol="([^"]+)"/g)].map(m => m[1]), order);
  const mobile = [...h.evaluate(c, 'DIVIDEND_MOBILE_COLUMNS')];
  assert.deepEqual(mobile.slice(0, 4), ['pay', 'name', 'net-krw', 'amount']);
  assert.deepEqual([...mobile].sort(), [...order].sort());
}

// 수량은 소수점 없이 반올림, 금액·세율·환율은 자릿수 고정(2026-12-05 사용자 지시 — 소수점이 세로로 맞게)
{
  const c = h.loadScripts(h.createContext());
  assert.equal(c.dividendQtyText(388.6), '389');
  assert.equal(c.dividendQtyText(1202), '1,202');
  assert.equal(c.dividendTableMoneyText(51.9, 'USD'), '$51.90');
  assert.equal(c.dividendTableMoneyText(48694, 'KRW'), '₩48,694');
  assert.equal(c.dividendTableFxText(1316.4), '1,316.4');
  assert.equal(c.dividendTableFxText(1318), '1,318.0');
  assert.match(css, /\.dividend-list th\[data-dcol="amount"\],[\s\S]*?\.dividend-list th\[data-dcol="fx"\] \{\s*text-align: right;/);
}

// ── 동작 ──
const ctx = h.loadScripts(h.createContext());
const els = new Map();
const el = id => els.get(id) || els.set(id, h.element({id})).get(id);
const modal = Object.assign(h.element({id: 'dividendsModal'}), {open: false, showModal() { this.open = true; }, close() { this.open = false; }});
els.set('dividendsModal', modal);
ctx.document.getElementById = el;
let loads = 0;
ctx.todayLocal = () => '2026-12-20';   // 고정하지 않으면 해가 바뀐 뒤 12월이 지난달로 접힌다
ctx.apiFetchDividends = async () => { loads += 1; return {rows: [{ticker: 'QLD', name: 'QLD', pay_date: '2026-12-30', net_krw: 1000, currency: 'USD', target: 'Ray', account_id: '2', dividend_yield: 0.5}]}; };
h.evaluate(ctx, "data = {members: [{name: 'Ray', accounts: [{id: '2', name: '연금저축'}]}]}");
ctx.visibleAccounts = () => [{id: 'a1'}];
ctx.schedulePcFrozenColumns = () => {};
ctx.scheduleTableViewportRows = () => {};

(async () => {
  // 계좌 데이터가 오기 전에 누르면 불러오기를 미룬다 — 키를 잡아 두면 팝업이 끝까지 빈 채로 남았다
  h.evaluate(ctx, "__saved = data; data = null; dividendLoadKey = ''; dividendData = null;");
  ctx.loadDividendsForSelection();
  assert.equal(loads, 0);
  assert.equal(h.evaluate(ctx, 'dividendLoadKey'), '');
  h.evaluate(ctx, "data = __saved;");

  // 열면 새로 받아 그리고, 건수는 팝업 머리에 쓴다(계좌 표의 행 수는 건드리지 않는다)
  el('rowCountValue').textContent = '37';
  ctx.openDividendsPopup();
  assert.ok(modal.open);
  await h.evaluate(ctx, 'dividendInFlight');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(loads, 1);
  assert.match(el('dividendRows').innerHTML, /data-chart-ticker="QLD"/);
  assert.equal(el('dividendsCount').textContent, '1건');
  assert.equal(el('rowCountValue').textContent, '37');
  // 계좌 칸: 이름만(계좌명은 title 설명으로만), 종목 앞 로고, 배당율은 종목 다음 칸의 둥근 칩
  const dataRow = el('dividendRows').innerHTML.split('<tr').find(tr => tr.includes('data-chart-ticker="QLD"'));
  const cells = dataRow.match(/<td[\s\S]*?<\/td>/g);
  assert.match(cells[1], /title="Ray · 연금저축"><span class="dividend-owner">Ray<\/span><\/td>/);
  assert.match(cells[2], /class="asset-icon[^"]*"[\s\S]*data-chart-ticker="QLD"/);
  assert.match(cells[3], /class="dividend-yield"><span class="change-cell pct-chip up dividend-yield-chip">0.50%<\/span>/);
  // 이름·통화 필터: 버튼 묶음을 그리고, 고르면 그 행만 남긴다. 하나뿐인 묶음은 숨긴다
  assert.match(el('dividendOwnerSegments').innerHTML, /data-dividend-owner="all"[\s\S]*data-dividend-owner="Ray"/);
  assert.ok(el('dividendOwnerFilter').classList.contains('hidden'), '이름이 하나면 숨김');
  {
    const rr = (target, currency) => ({ticker: target + currency, name: target, pay_date: '2026-12-30', currency, target});
    const rows = [rr('Ray', 'USD'), rr('Ray', 'KRW'), rr('Claire', 'USD')];
    h.evaluate(ctx, "dividendFilter = {owner: 'Claire', currency: 'all'}");
    assert.deepEqual(ctx.renderDividendFilters(rows).map(r => r.ticker), ['ClaireUSD']);
    h.evaluate(ctx, "dividendFilter = {owner: 'all', currency: 'KRW'}");
    assert.deepEqual(ctx.renderDividendFilters(rows).map(r => r.ticker), ['RayKRW']);
    assert.match(el('dividendCurrencySegments').innerHTML, /data-dividend-currency="KRW"[\s\S]*data-dividend-currency="USD"/, '원화가 먼저');
    h.evaluate(ctx, "dividendFilter = {owner: 'Henry', currency: 'all'}");   // 사라진 값은 전체로
    assert.equal(ctx.renderDividendFilters(rows).length, 3);
    assert.equal(h.evaluate(ctx, 'dividendFilter.owner'), 'all');
  }
  // 다시 열면 다시 받는다(거래를 고친 뒤 바로 반영)
  ctx.closeDividendsPopup();
  assert.ok(!modal.open);
  ctx.openDividendsPopup();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(loads, 2);

  // 차트·관심목록으로 가면 버튼을 숨기고 열린 팝업은 닫는다
  ctx.syncDividendsPopup(true);
  assert.ok(el('dividendsPopupOpen').classList.contains('hidden'));
  assert.ok(!modal.open);
  ctx.syncDividendsPopup(false);
  assert.ok(!el('dividendsPopupOpen').classList.contains('hidden'));

  // 정렬은 표마다 따로: 배당 표 머리글은 sortState.dividend, 계좌 표는 sortState.detail
  const inDividend = {closest: sel => (sel === '#dividendTableWrap' ? {} : null)};
  const inDetail = {closest: () => null};
  assert.equal(ctx.sortTableOf(inDividend), 'dividend');
  assert.equal(ctx.sortTableOf(inDetail), 'detail');
  h.evaluate(ctx, "sortState.detail = {key: 'value_krw', dir: -1}; sortState.dividend = {key: 'pay_date', dir: 1};");
  ctx.setCurrentSort('net_krw', 'dividend');
  assert.equal(h.evaluate(ctx, 'sortState.dividend.key'), 'net_krw');
  assert.equal(h.evaluate(ctx, 'sortState.detail.key'), 'value_krw');
  ctx.setCurrentSort('qty');
  assert.equal(h.evaluate(ctx, 'sortState.detail.key'), 'qty');
  assert.equal(h.evaluate(ctx, 'sortState.dividend.key'), 'net_krw');
  console.log('dividends popup ok');
})().catch(err => { console.error(err); process.exit(1); });
