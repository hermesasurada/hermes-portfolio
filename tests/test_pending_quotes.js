// 첫 화면은 외부 시세를 기다리지 않고 그린 뒤, 덜 온 시세가 있으면 한 번만 더 받는다(2026-12-24).
const assert = require('node:assert/strict');
const h = require('./harness');
const flush = () => new Promise(resolve => setImmediate(() => setTimeout(resolve, 5)));

async function scenario({ pending, during = () => {}, call = 'load' }) {
  const ctx = h.loadScripts(h.createContext());
  h.evaluate(ctx, 'loadInFlight = null; transactionsExpanded = false;');   // 로드 때 부트스트랩이 건 요청
  const calls = [];
  const drawn = [];
  ctx.setTimeout = (fn, _ms, ...args) => setImmediate(() => fn(...args));
  let extended = false;
  Object.assign(ctx, {
    usExtendedEnabled: () => extended,
    apiFetchPortfolio: async (ext, options) => {
      calls.push(options);
      if (calls.length === 2) during({ ctx, setExtended: value => { extended = value; } });
      return { quotes_pending: pending && calls.length === 1, compact: Boolean(options.compact), n: calls.length, tickers: [] };
    },
    restoreAccountSelection() {}, syncTradeDateDefault() {}, renderCurrencyFilter() {}, render() { drawn.push('render'); },
    renderPortfolioRefresh() { drawn.push('refresh'); }, resetStatsForPriceMode() {}, portfolioRefreshTickers: () => ['TSM'],
  });
  await (call === 'load' ? ctx.load() : ctx.refreshPortfolio({ nowait: true }));
  await flush();
  return { calls, drawn };
}

let finished = false;
process.on('exit', () => assert.ok(finished, '끝까지 돌지 않았다'));
(async () => {
  let r = await scenario({ pending: true });
  assert.equal(r.calls[0].nowait, true);
  assert.equal(r.calls[1].nowait, undefined);          // 두 번째는 시세를 기다려 받는다
  assert.equal(r.calls.length, 2);
  assert.deepEqual(r.drawn, ['render', 'refresh']);
  r = await scenario({ pending: false });
  assert.equal(r.calls.length, 1);                     // 다 왔으면 더 부르지 않는다
  r = await scenario({ pending: true, during: ({ setExtended }) => setExtended(true) });
  assert.deepEqual(r.drawn, ['render']);               // 그 사이 연장 설정이 바뀌었으면 버린다
  r = await scenario({ pending: true, call: 'refresh' });
  assert.equal(r.calls.length, 2);
  assert.equal(r.calls[1].compact, true);
  assert.deepEqual(r.drawn, ['refresh', 'refresh']);
  finished = true;
  console.log('ok pending quotes');
})();
