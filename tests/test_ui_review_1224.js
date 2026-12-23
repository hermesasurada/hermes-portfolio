// 2026-12-24 UI/UX 개선: 지수 표기·빈 검색 결과·일정 순서·기준 시각·화면 복귀 갱신·자동 행 수·컨센서스 표기.
const assert = require('node:assert/strict');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());
const run = code => h.evaluate(ctx, code);

// 지수는 통화 기호·단위 없이, 코스피·코스닥만 둘째 자리
run(`data = { tickers: [
  { ticker: 'SP500', category: 'index', currency: 'USD' }, { ticker: 'KOSPI', category: 'index', currency: 'KRW' },
  { ticker: 'SHANGHAI', category: 'index', currency: 'CNY' }, { ticker: 'AAPL', category: 'stock', currency: 'USD' }] }`);
const price = (ticker, value, currency) => ctx.currentPriceMarkup({ ticker, current_price: value, currency, category: 'x' });
assert.equal(price('SP500', 7378.44, 'USD'), '7,378.4');
assert.equal(price('KOSPI', 5223.4, 'KRW'), '5,223.40');
assert.equal(price('SHANGHAI', 3578.6267, 'CNY'), '3,578.6');
assert.equal(price('AAPL', 250, 'USD'), '$250.0');
assert.equal(ctx.chartAxisMoney(5200, 'KRW', 'KOSPI', 200), '5,200');
assert.equal(ctx.chartAxisMoney(657.5, 'EUR', 'SP500', 0.5), '657.5');

// 계좌 표: 검색·태그로 비면 안내, 검색이면 지우기 버튼
const nameInput = ctx.document.getElementById('nameFilter');
nameInput.value = '';
assert.equal(ctx.detailEmptyRow(), '');
nameInput.value = 'zzzz';
assert.match(ctx.detailEmptyRow(), /명칭 검색 결과가 없습니다\.<button[^>]*data-clear-name-filter/);
nameInput.value = '';
run('tagFilterSelection.add("반도체")');
assert.match(ctx.detailEmptyRow(), /선택한 태그의 보유 종목이 없습니다/);
assert.doesNotMatch(ctx.detailEmptyRow(), /data-clear-name-filter/);
run('tagFilterSelection.clear()');

// 일정: 날짜 → 보유 → 별 → 시총
const event = (ticker, extra) => ({ date: '2026-12-24', type: 'earnings', ticker, owned: false, marketCapUsd: 1, ...extra });
const sorted = [
  event('BIG', { marketCapUsd: 900 }), event('LOW', { type: 'catalyst', importance: '하' }),
  event('TOP', { type: 'catalyst', importance: '상' }), event('MINE', { owned: true }),
  event('PREV', { date: '2026-12-23' }),
].sort(ctx.compareScheduleEvents).map(item => item.ticker);
assert.deepEqual(h.plain(sorted), ['PREV', 'MINE', 'TOP', 'LOW', 'BIG']);

// 전광판 기준 시각
assert.equal(ctx.priceAsOfText('2026-12-24 07:38 KST', '2026-12-24'), '07:38 기준');
assert.equal(ctx.priceAsOfText('2026-12-23 20:05 KST', '2026-12-24'), '12/23 20:05 기준');
assert.equal(ctx.priceAsOfText(null), '');

// 컨센서스: 업사이드는 ▲▼
assert.match(ctx.upsideText(34.7), /▲<\/span>34\.7%/);
assert.match(ctx.upsideText(-5), /▼<\/span>5\.0%/);

// 화면 복귀: 5분이 지났을 때만 한 번
let calls = 0;
ctx.refreshPortfolio = () => { calls += 1; return Promise.resolve(); };
run('portfolioLoadedAt = Date.now() - 4 * 60 * 1000'); ctx.refreshOnReturn();
assert.equal(calls, 0);
run('portfolioLoadedAt = Date.now() - 6 * 60 * 1000'); ctx.refreshOnReturn();
assert.equal(calls, 1);
ctx.document.visibilityState = 'hidden'; ctx.refreshOnReturn();
assert.equal(calls, 1);

// 행 수 '자동': 화면 높이에 맞추고, 숫자를 넣으면 꺼진다. 기본은 꺼짐
assert.equal(run('listRowsAuto'), false);
ctx.window.innerHeight = 1080; ctx.window.scrollY = 0;
const wrap = { getBoundingClientRect: () => ({ top: 286 }) };
assert.equal(ctx.autoListRows(wrap, 42, 70), 16);                      // (1080 − 286 − 70 − 2 − 50) ÷ 42
ctx.window.innerHeight = 400;
assert.equal(ctx.autoListRows(wrap, 42, 70), 5);                       // 낮은 화면도 다섯 행은 보인다
ctx.document.querySelectorAll = () => [];
ctx.setListRowsAuto(true);
assert.equal(ctx.localStorage.getItem('portfolio.detail.visibleRowsAuto'), 'true');
ctx.setListVisibleRows(15);
assert.equal(run('listRowsAuto'), false);
assert.equal(ctx.localStorage.getItem('portfolio.detail.visibleRowsAuto'), 'false');
assert.equal(ctx.document.getElementById('visibleRowsInput').value, '15');
console.log('ui review 2026-12-24 checks passed');
