// 회사명으로 새 종목 찾기(2026-12-27): 티커로 못 찾으면 서버가 준 후보를 보여 주고, 고르면 그 티커로 다시 조회한다.
// 'AstraZeneca'·'Astra' 입력이 "찾지 못했습니다"로 끝나던 것(12-26)의 화면 쪽.
const assert = require('node:assert/strict');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());

const byId = id => ctx.document.getElementById(id);
const asked = [];
const answers = {
  AstraZeneca: { ticker: null, message: 'ASTRAZENECA 종목명을 찾지 못했습니다.', candidates: [
    { ticker: 'AZN', name: 'AstraZeneca PLC', exchange: 'NYSE', type: '주식', registered: true },
    { ticker: 'AZN.L', name: 'ASTRAZENECA <PLC>', exchange: 'London', type: '주식', registered: false },
  ] },
  'AZN.L': { ticker: { ticker: 'AZN.L', name: 'AstraZeneca PLC', currency: 'GBp', category: 'overseas', registered: false } },
};
ctx.apiLookupTicker = async query => {
  asked.push(query);
  if (!answers[query]) throw new Error(`${query} 종목명을 찾지 못했습니다.`);
  return answers[query];
};

(async () => {
  // 후보가 오면 목록을 펼치고 안내한다 — 조회 결과 칸은 비운다
  await ctx.lookupWatchTicker('AstraZeneca');
  const box = byId('watchCandidates');
  assert.equal(h.evaluate(ctx, 'watchCandidates.length'), 2);
  assert.equal(box.classList.contains('hidden'), false);
  // 이름과 거래소·종류는 줄을 나눈다 — 한 줄이면 좁은 화면에서 거래소가 말줄임으로 잘린다
  assert.match(box.innerHTML, /data-watch-candidate="0"[\s\S]*<strong>AZN<\/strong>\s*<span>AstraZeneca PLC<\/span>\s*<small>NYSE · 주식 · 등록됨<\/small>/);
  assert.match(box.innerHTML, /data-watch-candidate="1"[\s\S]*<span>ASTRAZENECA &lt;PLC&gt;<\/span>\s*<small>London · 주식<\/small>/);   // 이름은 이스케이프
  assert.match(byId('watchStatus').textContent, /이름이 비슷한 종목 2개/);
  assert.equal(byId('watchResult').textContent, '-');
  assert.equal(byId('watchAdd').disabled, true);

  // 후보를 고르면 그 티커로 다시 조회하고 후보는 접는다
  await ctx.lookupWatchTicker('AZN.L');
  assert.deepEqual(asked, ['AstraZeneca', 'AZN.L']);
  assert.equal(h.evaluate(ctx, 'watchCandidates.length'), 0);
  assert.equal(box.classList.contains('hidden'), true);
  assert.match(byId('watchResult').textContent, /^AZN\.L · AstraZeneca PLC/);
  assert.equal(byId('watchAdd').disabled, false);

  // 후보도 없으면 예전처럼 오류 문구
  await ctx.lookupWatchTicker('zzzz');
  assert.match(byId('watchStatus').textContent, /찾지 못했습니다/);
  assert.equal(box.classList.contains('hidden'), true);

  // 입력을 고치면(검색 창의 input 처리기가 부르는 초기화) 후보도 지운다
  h.evaluate(ctx, 'renderWatchCandidates([{ ticker: "X", name: "x" }])');
  ctx.resetWatchLookup();
  assert.equal(h.evaluate(ctx, 'watchCandidates.length'), 0);

  // 조회 응답은 순서가 뒤바뀌어 올 수 있다(야후 조회는 종목마다 걸리는 시간이 다르다). 늦게 온 옛 응답이 화면을 덮으면
  // 보이는 종목과 '추가하기'로 들어가는 종목이 달라진다 — 가장 최근에 시작한 조회만 반영한다.
  const waiting = {};
  ctx.apiLookupTicker = query => new Promise((resolve, reject) => { waiting[query] = { resolve, reject }; });
  const item = ticker => ({ ticker: { ticker, name: `${ticker} Corp`, currency: 'USD', category: 'overseas', registered: false } });
  const slow = ctx.lookupWatchTicker('SLOW');
  const fast = ctx.lookupWatchTicker('FAST');
  waiting.FAST.resolve(item('FAST')); await fast;
  waiting.SLOW.resolve(item('SLOW')); await slow;
  assert.match(byId('watchResult').textContent, /^FAST · /, '늦게 온 옛 응답이 새 결과를 덮으면 안 된다');
  assert.equal(h.evaluate(ctx, 'watchLookupResult.ticker'), 'FAST');
  // 옛 조회가 늦게 실패해도 새 결과와 안내를 지우지 않는다
  const failing = ctx.lookupWatchTicker('GONE');
  const kept = ctx.lookupWatchTicker('KEPT');
  waiting.KEPT.resolve(item('KEPT')); await kept;
  waiting.GONE.reject(new Error('GONE 종목명을 찾지 못했습니다.')); await failing;
  assert.match(byId('watchResult').textContent, /^KEPT · /);
  assert.equal(byId('watchStatus').textContent, '');
  // 조회 중에 입력을 고치거나(초기화) 결과를 추가하면, 날아가 있던 응답은 버린다
  const stale = ctx.lookupWatchTicker('STALE');
  ctx.resetWatchLookup();
  waiting.STALE.resolve(item('STALE')); await stale;
  assert.equal(byId('watchResult').textContent, '-');
  assert.equal(h.evaluate(ctx, 'watchLookupResult'), null);
  assert.equal(byId('watchAdd').disabled, true);
  // 늦게 온 후보 목록도 마찬가지
  const lateList = ctx.lookupWatchTicker('Astra');
  const pick = ctx.lookupWatchTicker('AZN');
  waiting.AZN.resolve(item('AZN')); await pick;
  waiting.Astra.resolve({ ticker: null, candidates: [{ ticker: 'ASII.JK', name: 'Astra International' }] }); await lateList;
  assert.equal(h.evaluate(ctx, 'watchCandidates.length'), 0);
  assert.match(byId('watchResult').textContent, /^AZN · /);

  // 후보 줄의 클릭은 묶음에서 한 번만 받는다(렌더마다 다시 묶지 않는다)
  const js = h.readStatic('app-watchlist.js');
  assert.equal(js.match(/getElementById\("watchCandidates"\)\?\.addEventListener\("click"/g).length, 1);
  assert.match(h.readStatic('index.html'), /id="watchResult">-<\/div>\s*<div class="watch-candidates hidden" id="watchCandidates"/);
  console.log('ok watch candidates');
})().catch(error => { console.error(error); process.exit(1); });
