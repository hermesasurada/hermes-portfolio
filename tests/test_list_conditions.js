// 2026-12-31 화면 점검: 적용 조건 칩, 보기 설정·종목 추가 분리, 전광판 표시, 일정 묶음·복귀, 성과 기본 선.
const assert = require('node:assert/strict');
const h = require('./harness');
const ctx = h.loadScripts(h.createContext());
const run = code => h.evaluate(ctx, code);
const html = h.readStatic('index.html');

// ── 관리 기능은 목록 도구 줄에서 버튼 하나씩: 행 수·환율 적용은 보기 설정 안, 종목 추가 칸은 팝업 안
const panel = html.slice(html.indexOf('id="viewSettingsPanel"'), html.indexOf('</div>', html.indexOf('id="viewSettingsPanel"')));
for (const id of ['visibleRowsAuto', 'visibleRowsInput', 'fxAdjustedToggle']) assert.ok(panel.includes(`id="${id}"`), id);
const dialog = html.slice(html.indexOf('id="interestAddModal"'), html.indexOf('</dialog>', html.indexOf('id="interestAddModal"')));
for (const id of ['interestMainItemForm', 'interestMainTicker', 'interestBulkList', 'interestBulkApply']) {
  assert.ok(dialog.includes(`id="${id}"`), id);
  assert.equal(html.split(`id="${id}"`).length, 2, `${id}는 한 곳에만`);
}

// ── 적용 조건: 기본 상태는 비고, 정렬·필터마다 하나씩, 따로 지울 수 있다
run('chartTicker = ""; performanceChartOpen = false; interestModeActive = () => false; currencyFilterValue = () => "all"; render = () => {}');
run('sortState.detail = { key: "extended_change_pct", dir: -1 }; tagFilterSelection.clear()');
assert.equal(run('activeListConditions().length'), 0);
run('renderActiveConditions()');
assert.ok(run('document.getElementById("activeConditions").classList.contains("hidden")'));
run('sortState.detail = { key: "perf_1w", dir: -1 }; tagFilterSelection.add("미국전력")');
assert.deepEqual([...run('activeListConditions().map(c => c.label)')], ['수익률 1주 ↓', '#미국전력']);
run('renderActiveConditions()');
assert.match(run('document.getElementById("activeConditions").innerHTML'), /data-condition="tag" data-value="미국전력"[\s\S]*data-condition="all"/);
run('clearListCondition("sort")');
assert.deepEqual([...run('activeListConditions().map(c => c.id)')], ['tag'], '정렬만 되돌린다');
run('clearListCondition("tag", "미국전력")');
assert.equal(run('activeListConditions().length'), 0);

// 관심목록: 유형·섹터·보유·스크리닝까지. '초기화'는 스크리닝 조건을 지우지 않고 적용만 끈다
run(`interestModeActive = () => true; interestGroupIsFx = () => false; interestGroupUsesManualDefault = () => false; interestAssetFilterAvailable = () => true;
  interestSortState.manual = false; interestSortState.key = "display_change_pct"; interestSortState.dir = -1;`);
assert.equal(run('activeListConditions().length'), 0);
run(`interestAssetType = "etf"; interestSectorSelection.add("Industrials"); interestScreenEnabled = true;
  interestScreenConditions = [{ key: "rsi_day", op: "lte", value: 30 }]; interestHeldOnlyEnabled = () => document.getElementById("interestHeldToggle").checked;
  document.getElementById("interestHeldToggle").checked = true;`);
assert.deepEqual([...run('activeListConditions().map(c => c.label)')], ['ETF', '산업재', '보유종목', '스크리닝 1']);
run('clearListCondition("all")');
assert.equal(run('activeListConditions().length'), 0);
assert.equal(run('interestScreenConditions.length'), 1);
// 손으로 놓은 순서가 기본인 그룹(지수)은 그 순서가 기본 상태다
run('interestGroupUsesManualDefault = () => true; syncInterestDefaultSortForGroup({ key: "x" })');
assert.equal(run('activeListConditions().length'), 0);
run('interestSortState.manual = false; interestSortState.key = "perf_ytd"; interestSortState.dir = 1');
assert.deepEqual([...run('activeListConditions().map(c => c.label)')], ['수익률 YTD ↑']);

// ── 전광판 표시: 연장은 해당 종목이 있고 토글이 살아 있을 때만, 환율은 외화가 있을 때만
run('isExtendedCandidateRow = row => Boolean(row.ext); usExtendedEnabled = () => true; fxAdjustedEnabled = () => false; document.getElementById("usExtendedToggle").disabled = false');
assert.deepEqual([...run('heroBasisItems([{ currency: "USD", ext: true }]).map(i => i.text)')], ['연장 반영', '환율 제외']);
assert.equal(run('heroBasisItems([{ currency: "KRW" }]).length'), 0);
run('usExtendedEnabled = () => false; fxAdjustedEnabled = () => true');
assert.deepEqual([...run('heroBasisItems([{ currency: "USD", ext: true }]).map(i => i.text)')], ['연장 표시만', '환율 반영']);
run('document.getElementById("usExtendedToggle").disabled = true');
assert.deepEqual([...run('heroBasisItems([{ currency: "USD", ext: true }]).map(i => i.text)')], ['환율 반영']);

// ── 일정: 같은 날 같은 제목 촉매만 묶고 실적·배당은 그대로. 별은 묶음에서 가장 높은 등급
ctx.__events = [
  { type: 'catalyst', date: '2026-12-31', title: '중국 허가 만료', ticker: '005930.KS', name: '삼성전자', importance: '중' },
  { type: 'earnings', date: '2026-12-31', ticker: 'MU', name: 'Micron' },
  { type: 'catalyst', date: '2026-12-31', title: '중국 허가 만료', ticker: '000660.KS', name: 'SK하이닉스', importance: '상', owned: true },
  { type: 'catalyst', date: '2027-01-01', title: '중국 허가 만료', ticker: 'X', name: 'X' },
  { type: 'dividend-pay', date: '2026-12-31', title: '배당', ticker: 'A', name: 'A' },
  { type: 'dividend-pay', date: '2026-12-31', title: '배당', ticker: 'B', name: 'B' },
];
const grouped = run('groupScheduleCatalysts(__events)');
assert.equal(grouped.length, 5);
assert.deepEqual([...grouped[0].members].map(m => m.ticker), ['005930.KS', '000660.KS']);
assert.equal(grouped[0].importance, '상');
const row = run('scheduleRowMarkup(groupScheduleCatalysts(__events)[0])');
assert.match(row, /data-chart-ticker="005930\.KS"[\s\S]*data-chart-ticker="000660\.KS"/);
assert.equal(row.split('중국 허가 만료').length, 2, '사건 제목은 한 번만');

// ── 일정에서 연 차트는 '목록'으로 나오면 보던 달·위치로, 탭 전환(closeChart 직접 호출)이면 되살리지 않는다
run('restoreChartControlsHome = syncDetailTabs = renderTable = () => {}');
run('reopened = null; reopenScheduleModal = saved => { reopened = saved; }; scheduleReturn = { month: 1, scrollTop: 700 }; returnToList(false)');
assert.equal(run('reopened.scrollTop'), 700);
assert.equal(run('scheduleReturn'), null);
run('reopened = null; scheduleReturn = { month: 1, scrollTop: 700 }; closeChart(false); returnToList(false)');
assert.equal(run('reopened'), null);

// ── 성과: 처음에는 계좌·고정환율·S&P 500만. 켜고 끈 것은 기억하고, 깨진 저장값은 무시한다
assert.deepEqual({ ...run('performanceIndexes') }, { SP500: true, NIKKEI225: false, NASDAQ: false, KOSPI: false, BTC: false });
assert.equal(run('performanceFixedFx'), true);
run('store = {}; storageGet = key => store[key] ?? null; storageSet = (key, value) => { store[key] = value; }');
run('performanceIndexes.KOSPI = true; performanceFixedFx = false; savePerformanceLines(); performanceIndexes.KOSPI = false; performanceFixedFx = true; restorePerformanceLines()');
assert.equal(run('performanceIndexes.KOSPI'), true);
assert.equal(run('performanceFixedFx'), false);
run('store[performanceStorage.lines] = "{broken"; restorePerformanceLines()');
assert.equal(run('performanceIndexes.KOSPI'), true);
console.log('list condition checks passed');
