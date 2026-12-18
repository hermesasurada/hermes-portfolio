// 목록 필터 드롭다운(섹터·태그) 위치(2026-12-18 사용자 지적): 목록 카드(.section)가 overflow: hidden이라
// absolute 패널은 행이 몇 개 없을 때 카드 아래 끝에서 잘렸다. 화면 기준(fixed)으로 필터 칸 바로 아래에 둔다.
const assert = require('node:assert/strict');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());

const anchor = rect => ({ getBoundingClientRect: () => ({ top: rect.top, bottom: rect.bottom, left: rect.left }) });
const panel = (scrollHeight, offsetWidth = 160) => h.element({ scrollHeight, offsetHeight: Math.min(scrollHeight, 300), offsetWidth });
ctx.window.innerHeight = 900;
ctx.document.documentElement.clientWidth = 1600;

// 아래 자리가 넉넉하면 필터 칸 바로 아래(6px), 높이 상한 300
{
  const p = panel(700);
  ctx.placeFilterPanel(p, anchor({ top: 172, bottom: 202, left: 1270 }));
  assert.equal(p.style.top, '208px');
  assert.equal(p.style.left, '1270px');
  assert.equal(p.style.maxHeight, '300px');
}
// 낮은 화면: 아래 끝(여백 8px)까지로 줄인다 — 위가 더 좁으면 아래로 연다
{
  ctx.window.innerHeight = 480;
  const p = panel(700);
  ctx.placeFilterPanel(p, anchor({ top: 172, bottom: 202, left: 100 }));
  assert.equal(p.style.top, '208px');
  assert.equal(p.style.maxHeight, '264px');
}
// 아래가 좁고 위가 더 넓으면 위로 연다
{
  ctx.window.innerHeight = 900;
  const p = panel(700);
  ctx.placeFilterPanel(p, anchor({ top: 800, bottom: 830, left: 100 }));
  assert.equal(p.style.maxHeight, '300px');
  assert.equal(p.style.top, `${800 - 6 - 300}px`);
}
// 오른쪽 끝을 넘지 않게 당긴다
{
  const p = panel(200, 160);
  ctx.placeFilterPanel(p, anchor({ top: 100, bottom: 130, left: 1500 }));
  assert.equal(p.style.left, `${1600 - 160 - 8}px`);
}
// 닫힌 패널은 건드리지 않는다
{
  const p = panel(200); p.classList.add('hidden');
  ctx.placeFilterPanel(p, anchor({ top: 100, bottom: 130, left: 10 }));
  assert.equal(p.style.top, undefined);
}
// CSS: 패널은 fixed(카드 overflow에 잘리지 않음), 위치를 CSS로 다시 정하지 않는다
const css = h.readStatic('styles.css');
const rule = css.match(/\n\.sector-filter-panel \{[^}]*\}/)[0];
assert.match(rule, /position: fixed/);
assert.doesNotMatch(rule, /\btop:|\bleft:/);
// 두 패널 모두 열 때 자리를 잡는다
assert.match(h.readStatic('app-ticker-tags.js'), /placeFilterPanel\(panel, document\.getElementById\("tagFilterControl"\)\)/);
assert.match(h.readStatic('app-interest-watchlists.js'), /placeFilterPanel\(panel, document\.getElementById\("interestSectorControl"\)\)/);
console.log('filter panel placement: fixed below control, fits viewport, flips up, clamps right ok');
