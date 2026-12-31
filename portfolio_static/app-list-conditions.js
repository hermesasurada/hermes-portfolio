// 목록 도구 줄(2026-12-31 화면 점검): 적용 중인 정렬·필터를 표 위에 칩으로 보이고, 보기 설정·차트 더보기 패널을 여닫는다.
// 정렬은 열 묶음을 바꿔도 남아서(수익률로 정렬한 채 배당지표로 넘어가면) 무슨 순서인지 알 수 없었다.
// 기본 상태(기본 정렬·필터 없음)면 줄 자체를 숨긴다.
const LIST_SORT_LABELS = {
  ticker: "티커", name: "종목명", current_price: "현재단가", current_price_krw: "현재단가", qty: "수량",
  change_krw: "등락금액", value: "평가액", value_krw: "평가액", weight_pct: "비중", yield_on_cost: "평단 배당율",
  next_earnings_date: "실적일", target_price: "목표가", rating_rank: "투자의견", added_date: "수집 등록일",
  free_cash_flow: "잉여현금흐름", net_cash: "순현금", dividend_streak_years: "연속 지급", dividend_growth_streak_years: "연속 증액",
};
function listSortLabel(key) {
  const column = INTEREST_COLUMNS.find(item => item.key === key);
  return LIST_SORT_LABELS[key] || INTEREST_SCREEN_LABELS[key] || column?.ariaLabel
    || String(column?.label || key).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
}

// 지금 화면의 목록에 걸린 조건. 이 목록에서 쓰지 않는 필터(숨은 통화·섹터 등)는 넣지 않는다.
function activeListConditions() {
  if (chartTicker || performanceChartOpen) return [];
  const interest = interestModeActive();
  const items = [];
  const sort = interest ? interestSortState : sortState.detail;
  const defaultSort = interest ? { key: "display_change_pct", dir: -1 } : { key: "extended_change_pct", dir: -1 };
  const manualDefault = interest && interestGroupUsesManualDefault();
  const isDefault = manualDefault ? sort.manual : (sort.manual || (sort.key === defaultSort.key && sort.dir === defaultSort.dir));
  if (!isDefault) items.push({ id: "sort", label: `${listSortLabel(sort.key)} ${sort.dir < 0 ? "↓" : "↑"}`, title: `정렬: ${listSortLabel(sort.key)} ${sort.dir < 0 ? "내림차순" : "오름차순"}` });
  const fx = interest && interestGroupIsFx();
  if (interest && interestAssetType !== "all" && interestAssetFilterAvailable()) items.push({ id: "asset", label: interestAssetTypeLabels[interestAssetType] });
  if (interest) interestSectorSelection.forEach(sector => items.push({ id: "sector", value: sector, label: sectorLabel(sector) }));
  if (!fx) tagFilterSelection.forEach(tag => items.push({ id: "tag", value: tag, label: `#${tag}` }));
  if (interest && !fx && interestHeldOnlyEnabled()) items.push({ id: "held", label: "보유종목" });
  if (!fx && currencyFilterValue() !== "all") items.push({ id: "currency", label: currencyFilterValue() });
  if (interest && !fx && activeInterestScreenConditions().length) {
    items.push({ id: "screen", label: `스크리닝 ${activeInterestScreenConditions().length}`, title: interestScreenSummary(activeInterestScreenConditions()) });
  }
  return items;
}

function renderActiveConditions() {
  const host = document.getElementById("activeConditions");
  if (!host) return;
  const items = activeListConditions();
  host.classList.toggle("hidden", !items.length);
  const html = items.map(item => `<button class="condition-chip" type="button" data-condition="${item.id}"${item.value != null ? ` data-value="${esc(item.value)}"` : ""}
      title="${esc(item.title || item.label)}" aria-label="${esc(item.title || item.label)} 해제"><span>${esc(item.label)}</span><i aria-hidden="true">×</i></button>`).join("")
    + (items.length > 1 ? `<button class="condition-reset" type="button" data-condition="all">초기화</button>` : "");
  if (host.innerHTML !== html) host.innerHTML = html;
}

function clearListCondition(id, value) {
  const all = id === "all";
  if (all || id === "sort") {
    if (interestModeActive()) syncInterestDefaultSortForGroup();
    else sortState.detail = { key: "extended_change_pct", dir: -1 };
  }
  if (all) interestSectorSelection.clear();
  else if (id === "sector") interestSectorSelection.delete(value);
  if (all || id === "tag") {
    if (all) tagFilterSelection.clear();
    else tagFilterSelection.delete(value);
    saveTagFilterSelection();
  }
  if ((all || id === "held") && interestHeldOnlyEnabled()) {
    document.getElementById("interestHeldToggle").checked = false;
    storageSet(detailStorage.interestHeldOnly, "false");
  }
  if (all || id === "currency") {
    selectedCurrency = "all";
    storageSet(detailStorage.currencyFilter, "all");
  }
  // 스크리닝은 조건을 지우지 않고 적용만 끈다(스크리닝 팝업의 '적용 해제'와 같다)
  if ((all || id === "screen") && activeInterestScreenConditions().length) setInterestScreenEnabled(false);
  if ((all || id === "asset") && interestAssetType !== "all") {
    interestAssetType = "all";
    storageSet(detailStorage.interestAssetType, "all");
    syncInterestAssetTypeControl();
  }
  syncFilterToggleControls();
  render();
}

// ── 버튼에서 펼치는 패널: 보기 설정(#viewSettingsPanel)과 종목 차트의 ⋯(#chartExtra, 좁은 화면만) ──
// 자리는 섹터·태그 필터와 같은 placeFilterPanel이 화면 기준으로 정한다.
const LIST_PANELS = [
  { button: "viewSettingsButton", panel: "viewSettingsPanel", show: (panel, on) => panel.classList.toggle("hidden", !on), shown: panel => !panel.classList.contains("hidden") },
  { button: "chartMoreButton", panel: "chartExtra", show: (panel, on) => panel.classList.toggle("open", on), shown: panel => panel.classList.contains("open") },
];
function setListPanel(item, on) {
  const panel = document.getElementById(item.panel);
  const button = document.getElementById(item.button);
  if (!panel || !button || item.shown(panel) === on) return;
  item.show(panel, on);
  button.setAttribute("aria-expanded", String(on));
  if (on) placeFilterPanel(panel, button);
}
function closeListPanels() {
  LIST_PANELS.forEach(item => setListPanel(item, false));
}
function placeOpenListPanels() {
  LIST_PANELS.forEach(item => {
    const panel = document.getElementById(item.panel);
    if (panel && item.shown(panel)) placeFilterPanel(panel, document.getElementById(item.button));
  });
}

function initListConditions() {
  document.getElementById("activeConditions")?.addEventListener("click", event => {
    const chip = event.target.closest?.("[data-condition]");
    if (chip) clearListCondition(chip.dataset.condition, chip.dataset.value);
  });
  LIST_PANELS.forEach(item => {
    document.getElementById(item.button)?.addEventListener("click", () => {
      const panel = document.getElementById(item.panel);
      const open = panel && !item.shown(panel);
      closeListPanels();
      setListPanel(item, open);
    });
  });
  document.addEventListener("click", event => {
    if (!event.target.isConnected) return;   // 다시 그려져 떨어져 나간 요소는 안쪽 클릭으로 본다
    LIST_PANELS.forEach(item => {
      if (event.target.closest?.(`#${item.button}`)) return;
      // 보기 설정은 안에서 여러 값을 바꾸니 바깥을 눌러야 닫히고, ⋯ 메뉴는 고르면 닫힌다
      if (item.panel === "viewSettingsPanel" && event.target.closest?.(`#${item.panel}`)) return;
      setListPanel(item, false);
    });
  });
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") closeListPanels();
  });
  window.addEventListener?.("resize", placeOpenListPanels);
  window.addEventListener?.("scroll", placeOpenListPanels, true);
}

(window.__loaded = window.__loaded || new Set()).add("app-list-conditions");
