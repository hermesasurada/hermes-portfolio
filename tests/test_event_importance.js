// 일정 중요도 상·중·하(2026-12-13 사용자 지시): 증류가 매긴 등급을 일정 팝업(촉매·공통)과 촉매·일정 팝업에 보이고 거른다.
// 셋 다 켜면 거르지 않고, 일부만 켜면 그 등급만 남는다(등급 없는 일정은 숨김). 등급이 하나도 없으면 필터를 감추고 거르지 않는다.
const assert = require('node:assert/strict');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());
const run = code => h.plain(h.evaluate(ctx, code));
const reset = () => run('["상","중","하"].forEach(g => eventImportanceVisible.add(g))');

// 등급 읽기·칩
assert.equal(run('eventImportanceOf({importance: "상"})'), '상');
assert.equal(run('eventImportanceOf({importance: "high"})'), '');
assert.equal(run('eventImportanceOf({})'), '');
// 표시는 별 개수(상 3·중 2·하 1), 글자는 설명·낭독에 남긴다
assert.match(run('eventImportanceChipMarkup({importance: "상"})'), /class="event-importance"[^>]*aria-label="중요도 상"[^>]*>★★★</);
assert.match(run('eventImportanceChipMarkup({importance: "중"})'), />★★</);
assert.match(run('eventImportanceChipMarkup({importance: "하"})'), /aria-label="중요도 하"[^>]*>★</);
assert.equal(run('eventImportanceChipMarkup({})'), '');
assert.match(run('eventImportanceChipMarkup({}, true)'), /^<span class="event-importance" aria-hidden="true"><\/span>$/);   // 자리만

// 필터: 셋 다 켬 = 전부 통과(등급 없음 포함)
assert.equal(run('eventImportancePasses({})'), true);
assert.equal(run('eventImportancePasses({importance: "하"})'), true);
// 일부만 켬 = 그 등급만, 등급 없는 일정은 숨김. 끈 것만 저장한다.
run('toggleEventImportance("하"); toggleEventImportance("중")');
assert.equal(run('eventImportancePasses({importance: "상"})'), true);
assert.equal(run('eventImportancePasses({importance: "중"})'), false);
assert.equal(run('eventImportancePasses({})'), false);
assert.equal(run('storageGet(eventImportanceStorageKey)'), JSON.stringify(['중', '하']));
// 보는 목록에 등급이 하나도 없으면 거르지 않는다(옛 사본에서 화면이 비지 않게)
assert.equal(run('eventImportancePasses({}, false)'), true);

// ── 일정 팝업: 촉매·공통만 거르고 실적·배당은 그대로 ──
ctx.__payload = {
  today: '2026-12-13', start: '2026-01-01', end: '2027-12-31',
  tickers: { MU: { name: 'Micron', kind: 'stock' }, NVDA: { name: 'NVIDIA', kind: 'stock' }, AMD: { name: 'AMD', kind: 'stock' }, TSM: { name: 'TSMC', kind: 'stock' } },
  earnings: [{ ticker: 'MU', earnings_date: '2026-12-17' }],
  catalysts: [
    { ticker: 'NVDA', date: '2026-12-15', title: '상 촉매', importance: '상' },
    { ticker: 'AMD', date: '2026-12-16', title: '하 촉매', importance: '하' },
    { ticker: 'TSM', date: '2026-12-18', title: '등급 없음', importance: null },
  ],
  general: [{ date: '2026-12-16', title: 'FOMC', cluster: '연준', importance: '상' }],
};
run('schedulePayload = __payload; scheduleMonth = new Date(2026, 11, 1)');
const titles = () => run('visibleScheduleEvents().map(e => e.title || e.type)');
assert.deepEqual(titles(), ['상 촉매', 'FOMC', 'earnings']);          // '상'만 켠 상태: 하·등급 없음 촉매는 숨고 실적은 남는다
assert.equal(run('scheduleImportanceGraded()'), true);
reset();
assert.deepEqual(titles(), ['상 촉매', 'FOMC', '하 촉매', 'earnings', '등급 없음']);   // 하루 안은 별이 많은 순(2026-12-24)
const listHtml = run('renderScheduleList(visibleScheduleEvents(), "2026-12-13")');
assert.match(listHtml, /event-importance"[^>]*>★★★<\/span><span class="schedule-row-title">상 촉매/);
assert.match(listHtml, /<span class="event-importance" aria-hidden="true"><\/span><span class="schedule-row-title">등급 없음/);   // 등급 없는 행은 별 자리만
// 등급이 하나도 없는 사본: 필터가 일부만 켜져 있어도 전부 보인다
run('toggleEventImportance("하")');
ctx.__plain = { ...ctx.__payload, general: [], catalysts: ctx.__payload.catalysts.map(row => ({ ...row, importance: null })) };
run('schedulePayload = __plain');
assert.equal(run('scheduleImportanceGraded()'), false);
assert.deepEqual(titles(), ['상 촉매', '하 촉매', 'earnings', '등급 없음']);
reset();

// ── 촉매·일정 팝업: 목록·건수 모두 거른 결과로, 필터는 등급이 있을 때만 ──
ctx.__company = { events: [
  { event_id: 'a', date: '2026-12-20', date_precision: 'day', bucket: 'upcoming', title: '상 일정', importance: '상' },
  { event_id: 'b', date: '2026-12-21', date_precision: 'day', bucket: 'upcoming', title: '중 일정', importance: '중' },
  { event_id: 'c', date: '2026-11-01', date_precision: 'day', bucket: 'resolved', title: '옛 일정' },
] };
assert.match(run('companyEventsSummaryMarkup(__company)'), /다가오는 2[\s\S]*지난 1[\s\S]*data-event-importance="상"[^>]*aria-pressed="true"/);
assert.match(run('companyEventsListMarkup(__company)'), /★★★<\/span>[\s\S]*상 일정[\s\S]*★★<\/span>[\s\S]*중 일정[\s\S]*옛 일정/);
assert.match(run('eventImportanceFilterMarkup()'), /data-event-importance="상"[^>]*aria-label="중요도 상"[^>]*>★★★<[\s\S]*>★★<[\s\S]*>★</);
run('toggleEventImportance("중")');
const list = run('companyEventsListMarkup(__company)');
assert.match(list, /상 일정/);
assert.doesNotMatch(list, /중 일정|옛 일정/);
assert.match(run('companyEventsSummaryMarkup(__company)'), /다가오는 1[\s\S]*data-event-importance="중"[^>]*aria-pressed="false"/);
run('toggleEventImportance("상"); toggleEventImportance("하")');   // 셋 다 끔 → 안내 문구
assert.match(run('companyEventsListMarkup(__company)'), /고른 중요도의 일정이 없습니다/);
// 등급 없는 종목: 필터를 그리지 않고 거르지도 않는다
ctx.__old = { events: [{ event_id: 'x', date: '2026-12-20', date_precision: 'day', bucket: 'upcoming', title: '옛 사본 일정' }] };
assert.doesNotMatch(run('companyEventsSummaryMarkup(__old)'), /data-event-importance/);
assert.match(run('companyEventsListMarkup(__old)'), /옛 사본 일정/);

// 마크업: 일정 팝업에 중요도 필터 묶음(처음엔 숨김)
const html = h.readStatic('index.html');
assert.match(html, /id="scheduleImportanceFilter"[^>]*>[\s\S]*?data-event-importance="상"[^>]*>★★★<[\s\S]*?data-event-importance="중"[^>]*>★★<[\s\S]*?data-event-importance="하"[^>]*>★</);
assert.match(html, /class="event-importance-filter hidden" id="scheduleImportanceFilter"/);
console.log('event importance ok');
