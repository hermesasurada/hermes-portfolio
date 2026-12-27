// 가격은 종목 전광판과 같이 소수 첫째 자리(2026-11-30 사용자 지시). 원·엔은 정수.
// 배당금은 가격이 아니라 둘째 자리 그대로, 차트 눈금은 간격이 0.1 미만일 때만 둘째 자리.
const assert = require('node:assert/strict');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());
const run = code => h.evaluate(ctx, code);

assert.equal(run('unitMoney(2.65, "USD", "SATL")'), '$2.7');      // 예전 100 이하 둘째 자리 예외 없앰
assert.equal(run('unitMoney(45.678, "USD", "X")'), '$45.7');
assert.equal(run('unitMoney(1234.56, "USD", "X")'), '$1,234.6');
assert.equal(run('unitMoney(250, "EUR", "X")'), '€250.0');
assert.equal(run('unitMoney(61200, "KRW", "005930.KS")'), '61,200원');
assert.equal(run('unitMoney(85, "KRW", "X")'), '85원');
assert.equal(run('unitMoney(3456, "JPY", "X")'), '¥3,456');
assert.equal(run('consensusPriceText(45.678, "USD")'), '45.7');
assert.equal(run('consensusPriceText(88000, "KRW")'), '88,000');
assert.equal(run('chartAxisMoney(2.65, "USD", "X", 0.05)'), '$2.65');
assert.equal(run('chartAxisMoney(2.6, "USD", "X", 0.1)'), '$2.6');
assert.equal(run('dividendMoneyText(0.26, "USD")'), '$0.26');
assert.equal(run('dividendMoneyText(0.0505, "GBP")'), '£0.0505');   // 런던 배당은 펜스 단위라 둘째 자리에서 자르면 뜻을 잃는다
assert.equal(run('tradeQtyText(388.26139, "QLD")'), '388.3');
assert.equal(run('tradeQtyText(10, "AAPL")'), '10');
assert.equal(run('tradeQtyText(0.47419751, "BTC")'), '0.47419751');
console.log('qty 1 decimal (BTC exempt); price digits: 1 decimal, KRW/JPY whole, fine chart ticks, dividends untouched');
