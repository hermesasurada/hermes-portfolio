// 종목 차트 매매 마커는 주·월 단위에서도 보인다(2026-12-10 사용자 지시).
// 거래를 그 주·달의 봉에 붙이고, 한 봉 안의 같은 방향 거래는 한 마커(수량 가중 평균가)로 묶는다.
const assert = require('node:assert/strict');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());
const run = code => h.plain(h.evaluate(ctx, code));

h.evaluate(ctx, `__payload = { transactions: [
  { date: "2026-11-02", side: "BUY", qty: 10, price: 100, account: "Ray · 해외주식", currency: "USD" },   // 월요일
  { date: "2026-11-04", side: "BUY", qty: 30, price: 120, account: "Claire · 해외주식", currency: "USD" },
  { date: "2026-11-05", side: "SELL", qty: 5, price: 130, account: "Ray · 해외주식", currency: "USD" },
  { date: "2026-11-10", side: "BUY", qty: 1, price: 140, account: "Ray · 해외주식", currency: "USD" },
  { date: "2026-10-01", side: "BUY", qty: 1, price: 90, account: "Ray · 해외주식", currency: "USD" },    // 봉이 없는 주
  { date: "2026-11-11", side: "BUY", qty: 1, price: "x", account: "Ray · 해외주식", currency: "USD" },   // 가격 없음
] };
// 주봉의 날짜는 그 주의 마지막 거래일(금요일)
__weekPoints = [{ date: "2026-11-06", close: 125 }, { date: "2026-11-13", close: 141 }];
__dayPoints = [{ date: "2026-11-03", close: 1 }, { date: "2026-11-04", close: 1 }, { date: "2026-11-05", close: 1 }];`);

// 일 단위: 예전 그대로 — 표시 구간 안의 거래를 한 건씩
const day = run('transactionsForChart(__payload, __dayPoints)');
assert.deepEqual(day.map(tx => [tx.date, tx.side, tx.qty]), [["2026-11-04", "BUY", 30], ["2026-11-05", "SELL", 5]]);
assert.equal(day[0].pointIndex, undefined);

// 주 단위: 첫 봉(11-06)에 주초(11-02) 거래까지 붙고, 같은 방향은 한 마커로 묶인다
const week = run('transactionsForChart(__payload, __weekPoints, "week")');
assert.equal(week.length, 3);
const [buy, sell, next] = week;
assert.deepEqual([buy.pointIndex, buy.side, buy.count, buy.qty], [0, "BUY", 2, 40]);
assert.equal(buy.price, (10 * 100 + 30 * 120) / 40);          // 수량 가중 평균
assert.deepEqual([buy.firstDate, buy.date], ["2026-11-02", "2026-11-04"]);
assert.equal(buy.account, "Ray · 해외주식, Claire · 해외주식");
assert.deepEqual([sell.pointIndex, sell.side, sell.count, sell.price], [0, "SELL", 1, 130]);
assert.deepEqual([next.pointIndex, next.count, next.price], [1, 1, 140]);

// 월 단위: 같은 달 거래는 한 봉으로
h.evaluate(ctx, '__monthPoints = [{ date: "2026-10-30", close: 1 }, { date: "2026-11-30", close: 1 }];');
const month = run('transactionsForChart(__payload, __monthPoints, "month")');
assert.deepEqual(month.map(tx => [tx.pointIndex, tx.side, tx.count]), [[0, "BUY", 1], [1, "BUY", 3], [1, "SELL", 1]]);

// 마커 버튼은 단위와 무관하게 켜고 끌 수 있다(예전엔 주·월에서 비활성 + '일 단위에서만 표시')
const js = h.readStatic('app-line-chart.js');
assert.doesNotMatch(js, /일 단위에서만 표시/);
assert.doesNotMatch(js, /data-marker-toggle="(buy|sell)"[^>]*disabled/);
assert.match(js, /transactionsForChart\(payload, points, chartInterval\)/);
assert.match(js, /tx\.pointIndex \?\? nearestPointIndex\(points, tx\.date\)/);
console.log('chart trade markers interval ok');
