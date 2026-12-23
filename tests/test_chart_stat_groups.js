// 개별종목 지표판 묶음 제목(2026-11-20 디자인 재검토 03): 묶음이 바뀌는 자리에 제목 줄, 제목이 열 끝에 홀로 남지 않게 나눈다.
const assert = require('node:assert/strict');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());

const item = () => ({ item: [] });
const head = name => ({ head: name });
const shape = (items, columns) => {
  const result = ctx.splitStatColumns(items, columns);
  return { size: result.size, lengths: h.plain(result.columns.map(column => column.length)) };
};

// 딱 맞게 나뉘면 그대로.
assert.deepEqual(shape([head('a'), item(), item(), head('b'), item(), item()], 2), { size: 3, lengths: [3, 3] });
// 제목이 첫 열의 마지막 칸에 오면 그 칸을 비우고 다음 열로 넘긴다.
assert.deepEqual(shape([head('a'), item(), item(), head('b'), item(), item(), item()], 2), { size: 4, lengths: [3, 4] });
// 어떤 열도 제목으로 끝나지 않는다.
const many = [];
[5, 5, 9, 7, 6, 9, 11].forEach((count, index) => { many.push(head(`g${index}`)); for (let i = 0; i < count; i += 1) many.push(item()); });
for (const columns of [2, 4]) {
  const result = ctx.splitStatColumns(many, columns);
  assert.equal(result.columns.length, columns);
  assert.equal(result.columns.flat().filter(entry => !entry.cont).length, many.length);
  // 묶음 중간에서 시작하는 열은 그 묶음 제목을 '(이어서)'로 다시 단다(2026-12-24)
  let group = '';
  result.columns.forEach(column => {
    assert.ok(!column.length || column[0].head, '모든 열은 제목으로 시작한다');
    if (column[0]?.cont) assert.equal(column[0].head, `${group} (이어서)`);
    column.forEach(entry => { if (entry.head && !entry.cont) group = entry.head; });
  });
  result.columns.forEach(column => {
    assert.ok(column.length <= result.size);
    if (column.length) assert.ok(!column[column.length - 1].head, '열이 제목으로 끝나면 안 된다');
  });
}
assert.deepEqual(shape(many, 4), { size: 16, lengths: [16, 15, 16, 14] });
assert.deepEqual(shape(many, 2), { size: 30, lengths: [30, 29] });

// 묶음 일곱 개. 순서는 묶음끼리 이어진다.
const rows = h.plain(ctx.chartStatMetricRows({ ticker: 'TEST', currency: 'USD' }).map(row => row[0]));
assert.equal(rows.length, 57);   // 2026-11-21: 6개 추가, 2026-11-22: 변동성 손익비 삭제
const groups = rows.filter((name, index) => index === 0 || rows[index - 1] !== name);
assert.deepEqual(groups, ['밸류에이션', '배당', '수익성·성장', '재무·수급', '기술 지표', '기간 수익률', '추세·위험']);

// 비교 지표판 빈 행 숨김(2026-11-30): 값이 없을 때 모든 지표 서식이 내는 글자를 '빈 칸'으로 알아봐야 한다.
const emptyRows = ctx.chartStatMetricRows({ ticker: 'TEST', currency: 'USD' })
  .filter(row => !ctx.compareStatCellEmpty(row[2])).map(row => row[1]);
assert.deepEqual(h.plain(emptyRows), [], '통계가 없는 종목은 모든 지표가 빈 칸');
assert.equal(ctx.compareStatCellEmpty('<button>0.55%</button>'), false);
assert.equal(ctx.compareStatCellEmpty(' - '), true);

const css = h.readStatic('styles.css');
assert.doesNotMatch(css, /#chartStats \.cstat-row:nth-(last-)?child/, '끝 칸은 클래스(pc-col-end·pc-row-end)로 가린다');
assert.match(css, /\.cstat-row\.cstat-head \{/);
console.log('chart stat groups ok');
