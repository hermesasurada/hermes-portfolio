// 매수 저장 확인창의 현금·매수 후 줄(2026-12-30): 모자라면 경고만 하고, 매도에는 나오지 않는다.
const assert = require('node:assert/strict');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());
const run = code => h.evaluate(ctx, code);
ctx.tradeAccountLabel = () => '계좌';
run('data = {fx: {USD: 1400, JPY: 10}}');
const rows = (over, balance) => run(`tradeConfirmRows(${JSON.stringify({
  trade_date: '2026-12-30', account_id: 1, ticker: 'AAPL', name: 'Apple', side: 'BUY', qty: '2', price: '100',
  currency: 'USD', apply_to_holdings: true, memo: '', ...over })}, ${JSON.stringify(balance)})`);
const usd = cash => ({ account_id: 1, currency: 'USD', cash });

let html = rows({}, usd(250));
assert.match(html, />현금<[\s\S]*\$250[\s\S]*배당 포함[\s\S]*>매수 후<[\s\S]*\$50/);
assert.doesNotMatch(html, /trade-cash-short/);
assert.doesNotMatch(rows({}, usd(200)), /trade-cash-short/);   // 딱 맞으면 경고하지 않는다
assert.match(rows({}, usd(150)), /trade-cash-short">-\$50[\s\S]*\$50 부족합니다/);
assert.match(rows({}, usd(-10)), /trade-cash-short[\s\S]*이 매수 전부터 마이너스/);

// 계좌통화와 다른 종목은 지금 환율로 바꿔 뺀다: ¥14,000 × 2 = $200
assert.match(rows({ price: '14000', currency: 'JPY' }, usd(250)), />매수 후<[\s\S]*\$50/);
// 환율을 모르면 '매수 후'를 지어내지 않는다
assert.doesNotMatch(rows({ currency: 'SEK' }, usd(250)), />매수 후</);

assert.doesNotMatch(rows({ side: 'SELL' }, usd(1)), />현금<|>매수 후</);
assert.match(rows({}, null), />현금<[\s\S]*계산하지 못함/);
assert.match(rows({}, usd(null)), />현금<[\s\S]*입출금 기록 없음/);
console.log('trade cash warning ok');
