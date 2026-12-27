// 단일 종목 가격차트 + 통계 패널 + 기간/모달 컨트롤. (공용=app-chart-scale.js, 비교=app-chart-compare.js)
let chartNameSaveInFlight = false;
function chartPayloadExtent(payloads, common = false) {
  const items = (Array.isArray(payloads) ? payloads : [payloads]).filter(Boolean);
  const extents = items.map(item => {
    const pts = aggregateChartPoints(item.points || [])
      .filter(point => point.date && Number.isFinite(Number(point.close)) && Number(point.close) > 0)
      .map(point => new Date(`${point.date}T00:00:00`).getTime())
      .filter(time => Number.isFinite(time))
      .sort((a, b) => a - b);
    const historyStart = new Date(`${item.history_start || ""}T00:00:00`).getTime();
    const historyEnd = new Date(`${item.history_end || ""}T00:00:00`).getTime();
    const start = Number.isFinite(historyStart) ? historyStart : pts[0];
    const end = Number.isFinite(historyEnd) ? historyEnd : pts[pts.length - 1];
    return Number.isFinite(start) && Number.isFinite(end) && end > start ? { start, end } : null;
  }).filter(Boolean);
  if (!extents.length) return null;
  const start = common ? Math.max(...extents.map(item => item.start)) : Math.min(...extents.map(item => item.start));
  const end = common ? Math.min(...extents.map(item => item.end)) : Math.max(...extents.map(item => item.end));
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return null;
  return {
    start,
    end,
    startDate: new Date(start),
    endDate: new Date(end),
    months: (end - start) / (1000 * 60 * 60 * 24 * 30.44),
  };
}

// 신규 상장 종목(전체 이력이 한 달 미만)은 봉을 플롯 폭에 늘려 그리지 않는다 — 한 달 거래일(22칸)
// 간격으로 왼쪽부터 채우고 남는 오른쪽은 비워 둔다(2026-12-01 사용자 지시). 이력이 한 달을 넘으면 평소처럼 늘린다.
const CHART_NEW_LISTING_SLOTS = 22;
function chartMinSlotCount(payload) {
  const extent = chartPayloadExtent([payload]);
  return !extent || extent.months < 1 ? CHART_NEW_LISTING_SLOTS : 0;
}

function chartRangeUnavailable(range, extent) {
  if (!range || !extent || range.all || range.key === "cmax" || range.key === "custom") return false;
  if (range.days) return false;   // 1주는 이력이 며칠뿐인 신규 상장 종목에서도 고를 수 있다
  if (range.months) return range.months > extent.months + 0.5;
  if (range.ytd) {
    const yearStart = new Date(extent.endDate.getFullYear(), 0, 1).getTime();
    return extent.start > yearStart;
  }
  return false;
}

function currentChartRangeExtent() {
  const isCompare = chartComparePayloads.length > 0;
  return chartPayloadExtent(
    isCompare ? [chartPayload, ...chartComparePayloads] : [chartPayload],
    isCompare
  );
}

function normalizeChartRangeForPayloads(payloads, common = false, fallback = "all") {
  const range = chartRanges.find(item => item.key === chartRange);
  const extent = chartPayloadExtent(payloads, common);
  if (chartRange !== "custom" && chartRangeUnavailable(range, extent)) {
    chartRange = fallback;
  }
}

function availableChartRangeChoices() {
  const isCompare = chartComparePayloads.length > 0;
  const ranges = isCompare ? chartRanges.filter(range => range.key !== "all") : chartRanges;
  const extent = currentChartRangeExtent();
  return [
    ...ranges.map(range => ({
      ...range,
      disabled: chartRangeUnavailable(range, extent),
    })),
    ...(isCompare ? [{ key: "cmax", label: "최대", disabled: false }] : []),
  ];
}

// 기간은 PC에서 구분 버튼으로 한 번에 고르고(2026-11-25 사용자 지시), 좁은 화면은 줄 폭 때문에 팝업 버튼을 둔다 —
// 둘 다 그려 두고 CSS(981px)가 하나만 보인다. '직접'은 날짜를 받아야 해서 PC도 팝업을 연다.
function renderChartRangeButtons() {
  const isCompare = chartComparePayloads.length > 0;
  const choices = availableChartRangeChoices();
  const currentChoice = choices.find(range => range.key === chartRange);
  const rangeLabel = chartRange === "custom" ? "직접" : (currentChoice?.label || "전체");
  return `
    <div class="chart-ranges" role="group" aria-label="차트 기간">
      <span class="chart-control-label">기간</span>
      <button class="chart-range-btn range-popup-btn active" type="button" data-chart-range-popup aria-haspopup="dialog" aria-label="현재 조회 기간 ${rangeLabel}, 기간 선택">${rangeLabel}</button>
      <div class="segmented chart-range-segments">
        ${choices.map(range => `<button class="seg-btn ${chartRange === range.key ? "active" : ""}" type="button" data-chart-range="${range.key}" aria-pressed="${chartRange === range.key}" ${range.disabled ? 'disabled title="이력이 이 기간보다 짧다"' : ""}>${range.label}</button>`).join("")}
        <button class="seg-btn ${chartRange === "custom" ? "active" : ""}" type="button" data-chart-custom aria-haspopup="dialog" aria-pressed="${chartRange === "custom"}" title="시작일·종료일 직접 설정">직접</button>
      </div>
      ${(!isCompare && !performanceChartOpen) ? `
        <span class="chart-marker-toggles" role="group" aria-label="거래 마커 표시">
          <span class="chart-control-label">거래</span>
          <button class="chart-range-btn marker-toggle buy ${chartShowBuys ? "active" : ""}" type="button" data-marker-toggle="buy" aria-label="매수 마커" title="매수 마커" aria-pressed="${chartShowBuys}"><i></i><span class="chart-marker-full">매수</span><span class="chart-marker-short">B</span></button>
          <button class="chart-range-btn marker-toggle sell ${chartShowSells ? "active" : ""}" type="button" data-marker-toggle="sell" aria-label="매도 마커" title="매도 마커" aria-pressed="${chartShowSells}"><i></i><span class="chart-marker-full">매도</span><span class="chart-marker-short">S</span></button>
        </span>
      ` : ""}
    </div>
  `;
}

function renderChartRangeControls() {
  const host = document.getElementById("chartRangeHost");
  if (!host) return;
  host.innerHTML = renderChartRangeButtons();
}

function syncChartBottomControls(visible = Boolean(chartTicker || performanceChartOpen)) {
  const control = document.getElementById("chartBottomControls");
  if (!control) return;
  control.classList.toggle("hidden", !visible);
}

// 표시 기간에 맞는 차트 단위(2026-10-24 사용자 지시): 주봉은 3년 이상, 월봉은 10년 이상 기간에서만.
const CHART_INTERVAL_ORDER = ["day", "week", "month"];
const CHART_INTERVAL_MIN_YEARS = { day: 0, week: 3, month: 10 };
// 사용자가 고른 단위 — 기간이 짧아 자동으로 내려가도 기억했다가 기간이 길어지면 되살린다.
let chartIntervalPreference = null;

function chartDisplayedYears() {
  const range = chartRanges.find(item => item.key === chartRange);
  if (range?.days) return range.days / 365.25;
  if (range?.months) return range.months / 12;
  if (range?.ytd) return 1;
  if (chartRange === "custom") {
    const start = chartDateObject(chartCustomRange.start);
    const end = chartDateObject(chartCustomRange.end) || new Date();
    return start ? (end - start) / (365.25 * 86400000) : 0;
  }
  const extent = currentChartRangeExtent();   // 전체·최대: 실제 이력 길이
  return extent ? extent.months / 12 : 0;
}

function allowedChartIntervals() {
  const years = chartDisplayedYears() + 0.01;   // 3Y·10Y 프리셋이 경계값에서 떨어지지 않게
  return CHART_INTERVAL_ORDER.filter(interval => years >= CHART_INTERVAL_MIN_YEARS[interval]);
}

function enforceChartInterval() {
  if (chartIntervalPreference == null) chartIntervalPreference = chartInterval;
  const allowed = allowedChartIntervals();
  chartInterval = allowed.includes(chartIntervalPreference) ? chartIntervalPreference : allowed[allowed.length - 1];
}

// PC 단위 구분 버튼(2026-11-25 사용자 지시): 일·주·월을 한 번에 고른다. 못 고르는 단위는 흐리게 남겨 조건을 알린다.
function renderChartIntervalSegments(options, current, disabledTitle) {
  const host = document.getElementById("chartIntervalSegments");
  if (!host) return;
  const labels = { day: "일", week: "주", month: "월" };
  host.innerHTML = options.map(option => `<button class="seg-btn ${option.key === current ? "active" : ""}" type="button" data-chart-interval="${option.key}" aria-pressed="${option.key === current}" ${option.disabled ? `disabled title="${disabledTitle}"` : ""}>${labels[option.key]}</button>`).join("");
}

function selectChartInterval(interval) {
  if (performanceChartOpen) {
    if (performanceWeeklyForced()) return;
    performanceIntervalPreference = interval === "week" ? "week" : "day";
    syncChartIntervalControl();
    if (performancePayload) renderPerformanceChart(performancePayload);
    return;
  }
  if (!allowedChartIntervals().includes(interval)) return;
  chartInterval = interval;
  chartIntervalPreference = chartInterval;
  storageSet(detailStorage.chartInterval, chartInterval);
  syncChartIntervalControl();
  if (chartPayload && !performanceChartOpen) renderLineChart(chartPayload);
}

function syncChartIntervalControl() {
  const toggle = document.getElementById("chartIntervalToggle");
  if (!toggle) return;
  const labels = { day: "일", week: "주", month: "월" };
  // 성과 화면도 단위를 보인다(2026-11-21 사용자 지시): 3년 이상은 주 고정, 그보다 짧으면 일 ↔ 주.
  if (performanceChartOpen) {
    const forced = performanceWeeklyForced();
    const current = performanceUsesWeekly() ? "week" : "day";
    toggle.classList.toggle("hidden", false);
    document.getElementById("chartUnitControls")?.classList.toggle("hidden", false);
    toggle.textContent = `단위:${labels[current]}`;   // 성과 화면은 버튼에 '단위:'를 붙인다(2026-11-21 사용자 지시)
    toggle.disabled = forced;
    toggle.setAttribute("aria-label", forced ? "주 단위 — 3년 이상 기간은 주 단위로 그린다" : `현재 ${labels[current]} 단위, 클릭하면 ${current === "day" ? "주" : "일"}`);
    toggle.title = forced ? "3년 이상 기간은 주 단위로 그린다" : `성과 단위: ${labels[current]} → ${current === "day" ? "주" : "일"}`;
    renderChartIntervalSegments([{ key: "day", disabled: forced }, { key: "week" }], current, "3년 이상 기간은 주 단위로 그린다");
    return;
  }
  const allowed = allowedChartIntervals();
  renderChartIntervalSegments(
    CHART_INTERVAL_ORDER.map(key => ({ key, disabled: !allowed.includes(key) })),
    chartInterval,
    "주 단위는 기간 3년 이상, 월 단위는 10년 이상에서 선택할 수 있다"
  );
  const next = allowed[(allowed.indexOf(chartInterval) + 1) % allowed.length];
  toggle.classList.toggle("hidden", !chartTicker);
  document.getElementById("chartUnitControls")?.classList.toggle("hidden", !chartTicker);
  toggle.textContent = labels[chartInterval] || "일";
  toggle.setAttribute("aria-pressed", "true");
  toggle.disabled = allowed.length < 2;
  toggle.setAttribute("aria-label", allowed.length < 2
    ? `현재 ${labels[chartInterval] || "일"} 단위 — 주 단위는 3년 이상, 월 단위는 10년 이상 기간에서 선택`
    : `현재 ${labels[chartInterval] || "일"} 단위, 클릭하면 ${labels[next]}`);
  toggle.title = allowed.length < 2
    ? "주 단위는 기간 3년 이상, 월 단위는 10년 이상에서 선택할 수 있다"
    : `차트 단위: ${labels[chartInterval] || "일"} → ${labels[next]}${allowed.includes("month") ? "" : " (월 단위는 10년 이상)"}`;
}

function initChartIntervalControl() {
  const toggle = document.getElementById("chartIntervalToggle");
  if (!toggle) return;
  syncChartIntervalControl();
  toggle.addEventListener("click", () => {
    if (performanceChartOpen) {
      selectChartInterval(performanceIntervalPreference === "week" ? "day" : "week");
      return;
    }
    const allowed = allowedChartIntervals();
    selectChartInterval(allowed[(allowed.indexOf(chartInterval) + 1) % allowed.length]);
  });
  document.getElementById("chartIntervalSegments")?.addEventListener("click", event => {
    const button = event.target.closest("[data-chart-interval]");
    if (button && !button.disabled) selectChartInterval(button.dataset.chartInterval);
  });
}

const CHART_MOVING_AVERAGES = [
  { key: "sma_20", period: 20, label: "단기 20일", color: "var(--chart-ma-short)" },
  { key: "sma_50", period: 50, label: "중기 50일", color: "var(--chart-ma-medium)" },
  { key: "sma_200", period: 200, label: "장기 200일", color: "var(--chart-ma-long)" },
];

function activeChartMovingAverages() {
  return CHART_MOVING_AVERAGES.filter(series => chartMovingAveragePeriods[series.period]);
}

// 환율은 통화쌍 가격이라 추세 오버레이(BB·일목·이동평균)를 쓰지 않는다
// (2026-09-17 사용자 지시). 저장된 선호는 건드리지 않고 이 차트에서만 끈다 —
// 종목 차트로 돌아가면 켜 두었던 상태가 그대로 살아난다.
function chartOverlaysApply(payload) {
  return String(payload?.category || "") !== "fx";
}

// 성과차트에도 '부드럽게'만 남겨 노출한다(선 종류·log·BB·MA·일목은 종목차트 전용).
function syncChartDisplayControls(visible = Boolean(chartTicker || performanceChartOpen)) {
  const control = document.getElementById("chartDisplayControls");
  if (!control) return;
  control.classList.toggle("hidden", !visible);
  const smoothToggle = document.getElementById("chartSmoothToggle");
  const logToggle = document.getElementById("chartLogToggle");
  const bollingerToggle = document.getElementById("chartBollingerToggle");
  const ichimokuToggle = document.getElementById("chartIchimokuToggle");
  const typeToggle = document.getElementById("chartTypeToggle");
  const nextTypeLabel = chartType === "line" ? "캔들" : "선";
  if (typeToggle) {
    typeToggle.textContent = chartType === "line" ? "선" : "캔들";
    typeToggle.setAttribute("aria-pressed", "true");
    typeToggle.setAttribute("aria-label", `현재 ${chartType === "line" ? "선" : "캔들"} 차트, 클릭하면 ${nextTypeLabel}`);
    typeToggle.title = `차트 종류: ${chartType === "line" ? "선" : "캔들"} → ${nextTypeLabel}`;
  }
  // 성과 화면은 아이콘 대신 글자 '부드럽게'(2026-11-21 사용자 지시), 종목 차트는 좁은 툴바라 아이콘 그대로.
  if (smoothToggle) {
    smoothToggle.textContent = performanceChartOpen ? "부드럽게" : "\u223F";
    smoothToggle.classList.toggle("icon-toggle", !performanceChartOpen);
  }
  smoothToggle?.classList.toggle("active", chartSmoothLines);
  smoothToggle?.setAttribute("aria-pressed", String(chartSmoothLines));
  smoothToggle?.classList.toggle("hidden", chartType === "candle" && !performanceChartOpen);
  typeToggle?.classList.toggle("hidden", performanceChartOpen);
  logToggle?.classList.toggle("active", chartLogScale);
  logToggle?.setAttribute("aria-pressed", String(chartLogScale));
  logToggle?.classList.toggle("hidden", performanceChartOpen);
  bollingerToggle?.classList.toggle("active", chartShowBollinger);
  bollingerToggle?.setAttribute("aria-pressed", String(chartShowBollinger));
  ichimokuToggle?.classList.toggle("active", chartShowIchimoku);
  ichimokuToggle?.setAttribute("aria-pressed", String(chartShowIchimoku));
  bollingerToggle?.classList.toggle("hidden", chartComparePayloads.length > 0 || performanceChartOpen);
  ichimokuToggle?.classList.toggle("hidden", chartComparePayloads.length > 0 || performanceChartOpen);
  document.getElementById("chartMaCaption")?.classList.toggle("hidden", chartComparePayloads.length > 0 || performanceChartOpen);
  // 비교 모드엔 보조지표 버튼이 없다 — 모바일 둘째 줄에 '보조지표' 꼬리표만 남지 않게 줄째 숨긴다(2026-12-24).
  control.querySelector?.(".chart-indicator-caption")?.classList.toggle("hidden", chartComparePayloads.length > 0);
  document.querySelector(".chart-controls-break")?.classList.toggle("hidden", chartComparePayloads.length > 0);
  // 환율 차트에서는 오버레이 버튼을 잠근다. 숨기지 않고 비활성으로 남겨
  // '이 화면에선 안 쓰는 기능'임이 보이게 한다.
  const overlaysApply = chartOverlaysApply(chartPayload);
  const overlayNote = "환율 차트에서는 사용하지 않습니다";
  [bollingerToggle, ichimokuToggle].forEach(toggle => {
    if (!toggle) return;
    toggle.disabled = !overlaysApply;
    if (!overlaysApply) {
      toggle.classList.remove("active");
      toggle.setAttribute("aria-pressed", "false");
      toggle.title = overlayNote;
    }
  });
  CHART_MOVING_AVERAGES.forEach(series => {
    const toggle = document.getElementById(`chartMa${series.period}Toggle`);
    const on = chartMovingAveragePeriods[series.period] && overlaysApply;
    toggle?.classList.toggle("active", on);
    toggle?.setAttribute("aria-pressed", String(on));
    toggle?.classList.toggle("hidden", chartComparePayloads.length > 0 || performanceChartOpen);
    if (toggle) {
      toggle.disabled = !overlaysApply;
      if (!overlaysApply) toggle.title = overlayNote;
    }
  });
}

function initChartDisplayControls() {
  CHART_MOVING_AVERAGES.forEach(series => {
    document.getElementById(`chartMa${series.period}Toggle`)?.addEventListener("click", () => {
      chartMovingAveragePeriods[series.period] = !chartMovingAveragePeriods[series.period];
      storageSet(`${detailStorage.chartMovingAveragePeriods}.${series.period}`, String(chartMovingAveragePeriods[series.period]));
      syncChartDisplayControls();
      if (chartPayload && !performanceChartOpen) renderLineChart(chartPayload);
    });
  });
  const helpModal = document.getElementById("chartHelpModal");
  document.getElementById("chartHelpButton")?.addEventListener("click", () => helpModal?.showModal());
  document.getElementById("chartHelpClose")?.addEventListener("click", () => helpModal?.close());
  // 바깥(배경) 클릭으로 닫기 — 카드 안 클릭은 무시
  helpModal?.addEventListener("click", event => { if (event.target === helpModal) helpModal.close(); });
  const smoothToggle = document.getElementById("chartSmoothToggle");
  const logToggle = document.getElementById("chartLogToggle");
  const bollingerToggle = document.getElementById("chartBollingerToggle");
  const ichimokuToggle = document.getElementById("chartIchimokuToggle");
  document.getElementById("chartTypeToggle")?.addEventListener("click", () => {
    chartType = chartType === "line" ? "candle" : "line";
    storageSet(detailStorage.chartType, chartType);
    syncChartDisplayControls();
    if (chartPayload && !performanceChartOpen) renderLineChart(chartPayload);
  });
  smoothToggle?.addEventListener("click", () => {
    chartSmoothLines = !chartSmoothLines;
    storageSet(detailStorage.chartSmoothLines, String(chartSmoothLines));
    syncChartDisplayControls();
    if (performanceChartOpen && performancePayload) renderPerformanceChart(performancePayload);
    else if (chartPayload) renderLineChart(chartPayload);
  });
  logToggle?.addEventListener("click", () => {
    chartLogScale = !chartLogScale;
    storageSet(detailStorage.chartLogScale, String(chartLogScale));
    syncChartDisplayControls();
    if (chartPayload && !performanceChartOpen) renderLineChart(chartPayload);
  });
  bollingerToggle?.addEventListener("click", () => {
    chartShowBollinger = !chartShowBollinger;
    storageSet(detailStorage.chartShowBollinger, String(chartShowBollinger));
    syncChartDisplayControls();
    if (chartPayload && !performanceChartOpen) renderLineChart(chartPayload);
  });
  ichimokuToggle?.addEventListener("click", () => {
    chartShowIchimoku = !chartShowIchimoku;
    storageSet(detailStorage.chartShowIchimoku, String(chartShowIchimoku));
    syncChartDisplayControls();
    if (chartPayload && !performanceChartOpen) renderLineChart(chartPayload);
  });
  syncChartDisplayControls();
}

function syncChartLogToggle(visible) {
  syncChartDisplayControls(visible);
}

function chartPointDatesForModal() {
  const rawPoints = performanceChartOpen
    ? (performancePayload?.points || []).map(point => ({ date: point.date, close: Number(point.value) }))
    : (chartPayload?.points || []).map(point => ({ date: point.date, close: Number(point.close) }));
  const points = rawPoints.filter(point => point.date && Number.isFinite(point.close));
  if (!points.length) return { start: "", end: "" };
  const visible = chartRange === "custom"
    ? points
    : filterChartPoints(points, chartRange);
  const selected = visible.length >= 2 ? visible : points;
  return {
    start: selected[0]?.date || "",
    end: selected[selected.length - 1]?.date || "",
  };
}

function setChartRangeStatus(message, error = false) {
  const el = document.getElementById("chartRangeStatus");
  if (!el) return;
  el.textContent = message || "";
  el.classList.toggle("error", error);
}

function renderChartRangeModalPresets() {
  const host = document.getElementById("chartRangePresets");
  if (!host) return;
  host.innerHTML = availableChartRangeChoices().map(range => `
    <button
      class="chart-range-preset ${chartRange === range.key ? "active" : ""}"
      type="button"
      data-chart-range-choice="${range.key}"
      aria-pressed="${chartRange === range.key}"
      ${range.disabled ? "disabled" : ""}
    >${range.label}</button>
  `).join("");
}

function openChartRangeModal() {
  const modal = document.getElementById("chartRangeModal");
  const startInput = document.getElementById("chartRangeStart");
  const endInput = document.getElementById("chartRangeEnd");
  const defaults = chartPointDatesForModal();
  startInput.value = chartCustomRange.start || defaults.start;
  endInput.value = chartCustomRange.end || defaults.end;
  renderChartRangeModalPresets();
  setChartRangeStatus("");
  modal.showModal();
  requestAnimationFrame(() => {
    modal.querySelector(".chart-range-preset.active:not(:disabled), .chart-range-preset:not(:disabled)")?.focus();
  });
}

function applyChartPresetRange(rangeKey) {
  const choice = availableChartRangeChoices().find(range => range.key === rangeKey);
  if (!choice || choice.disabled) return;
  chartRange = choice.key;
  document.getElementById("chartRangeModal").close();
  if (performanceChartOpen) reloadPerformanceChart();
  else if (chartPayload) reloadPriceChartForMarketMode({ skeleton: true });
}

function applyChartCustomRange() {
  const modal = document.getElementById("chartRangeModal");
  const start = document.getElementById("chartRangeStart").value;
  const end = document.getElementById("chartRangeEnd").value;
  const startDate = chartDateObject(start);
  const endDate = chartDateObject(end);
  if (!startDate || !endDate) {
    setChartRangeStatus("시작일과 종료일을 모두 입력하세요.", true);
    return;
  }
  if (startDate > endDate) {
    setChartRangeStatus("시작일은 종료일보다 늦을 수 없습니다.", true);
    return;
  }
  chartCustomRange = { start, end };
  chartRange = "custom";
  modal.close();
  if (performanceChartOpen) reloadPerformanceChart();
  else if (chartPayload) reloadPriceChartForMarketMode({ skeleton: true });
}

function initChartRangeModal() {
  const rangeModal = document.getElementById("chartRangeModal");
  document.getElementById("chartRangeClose").addEventListener("click", () => {
    rangeModal.close();
  });
  // 팝업 바깥(어두운 영역)을 누르면 닫는다(2026-11-25 사용자 지시) — 다른 팝업과 같은 방식.
  rangeModal.addEventListener("click", event => {
    if (event.target === rangeModal) rangeModal.close();
  });
  document.getElementById("chartRangeApply").addEventListener("click", applyChartCustomRange);
  document.getElementById("chartRangePresets").addEventListener("click", event => {
    const button = event.target.closest("[data-chart-range-choice]");
    if (!button || button.disabled) return;
    applyChartPresetRange(button.dataset.chartRangeChoice);
  });
  ["chartRangeStart", "chartRangeEnd"].forEach(id => {
    document.getElementById(id).addEventListener("keydown", event => {
      if (event.key === "Enter") {
        event.preventDefault();
        applyChartCustomRange();
      }
    });
  });
}

function chartLogoRow(payload) {
  const ticker = String(payload?.ticker || "").toUpperCase();
  const holding = flattenHoldings().find(row => String(row.ticker || "").toUpperCase() === ticker);
  const meta = findTickerMeta(ticker);
  return {
    ticker,
    name: payload?.name || holding?.name || meta?.name || ticker,
    logo: payload?.logo || holding?.logo || meta?.logo || null,
  };
}

function koreanTickerCode(ticker) {
  const match = String(ticker || "").match(/^([0-9A-Za-z]{6})\.(KS|KQ)$/);
  return match ? match[1].toUpperCase() : null;
}

function renderChartExternalLinks(payload) {
  // 한국 종목이면 상단 툴바(목록·관심목록 옆)의 네이버 증권 링크를 노출.
  const el = document.getElementById("chartNaverLink");
  if (!el) return;
  const code = koreanTickerCode(String(payload?.ticker || "").toUpperCase());
  if (!code) {
    el.classList.add("hidden");
    el.removeAttribute("href");
    return;
  }
  el.href = `https://finance.naver.com/item/main.naver?code=${code}`;
  el.classList.remove("hidden");
}

function clearChartExternalLinks() {
  syncChartEtfButton(null);
  syncChartExposureButton(null);
  syncChartEventsButton(null);
  const el = document.getElementById("chartNaverLink");
  if (el) {
    el.classList.add("hidden");
    el.removeAttribute("href");
  }
}

function closeChartNameEditor() {
  document.getElementById("chartIdText")?.classList.remove("editing");
  document.getElementById("chartNameEditForm")?.classList.add("hidden");
  const input = document.getElementById("chartNameInput");
  if (input) input.dataset.ticker = "";
  const status = document.getElementById("chartNameEditStatus");
  if (status) status.textContent = "";
}

function currentChartDisplayName(ticker = chartTicker) {
  const key = String(ticker || "").toUpperCase();
  if (String(chartPayload?.ticker || "").toUpperCase() === key && chartPayload?.name) return chartPayload.name;
  return findTickerMeta(key)?.name || key;
}

function openChartNameEditor() {
  const ticker = String(chartTicker || "").toUpperCase();
  if (!ticker || performanceChartOpen || chartNameSaveInFlight) return;
  const input = document.getElementById("chartNameInput");
  if (!input) return;
  input.value = currentChartDisplayName(ticker);
  input.dataset.ticker = ticker;
  document.getElementById("chartNameEditStatus").textContent = "";
  document.getElementById("chartIdText")?.classList.add("editing");
  document.getElementById("chartNameEditForm")?.classList.remove("hidden");
  input.focus();
  input.select();
}

function applyTickerDisplayNameLocally(ticker, name) {
  const key = String(ticker || "").toUpperCase();
  if (typeof transactionRows !== "undefined") {
    transactionRows.forEach(tx => {
      if (String(tx.ticker || "").toUpperCase() === key) tx.name = name;
    });
  }
  (data?.tickers || []).forEach(item => {
    if (String(item.ticker || "").toUpperCase() === key) item.name = name;
  });
  (data?.members || []).forEach(member => {
    (member.accounts || []).forEach(account => {
      (account.holdings || []).forEach(holding => {
        if (String(holding.ticker || "").toUpperCase() === key) holding.name = name;
      });
    });
  });
  if (typeof interestWatchlists !== "undefined") {
    interestWatchlists.forEach(group => {
      (group.items || []).forEach(item => {
        if (String(item.ticker || "").toUpperCase() === key) item.name = name;
      });
    });
  }
  if (typeof tickerSearchDirectory !== "undefined" && Array.isArray(tickerSearchDirectory)) {
    tickerSearchDirectory.forEach(item => {
      if (String(item.ticker || "").toUpperCase() === key) item.name = name;
    });
  }
  if (String(chartPayload?.ticker || "").toUpperCase() === key) chartPayload.name = name;
  chartComparePayloads.forEach(item => {
    if (String(item.ticker || "").toUpperCase() === key) item.name = name;
  });
}

async function saveChartDisplayName(event) {
  event.preventDefault();
  if (chartNameSaveInFlight) return;
  const input = document.getElementById("chartNameInput");
  const status = document.getElementById("chartNameEditStatus");
  const ticker = String(input?.dataset.ticker || chartTicker || "").toUpperCase();
  const name = String(input?.value || "").replace(/\s+/g, " ").trim();
  if (!ticker || !name) {
    if (status) status.textContent = "노출명칭을 입력하세요.";
    input?.focus();
    return;
  }
  if (name === currentChartDisplayName(ticker)) {
    closeChartNameEditor();
    return;
  }
  chartNameSaveInFlight = true;
  document.querySelectorAll("#chartNameEditForm input, #chartNameEditForm button").forEach(el => { el.disabled = true; });
  if (status) status.textContent = "저장 중...";
  try {
    const result = await apiUpdateTickerDisplayName(ticker, name);
    applyTickerDisplayNameLocally(result.ticker, result.name);
    if (String(chartTicker || "").toUpperCase() === ticker) {
      document.getElementById("tableTitle").textContent = result.name;
      closeChartNameEditor();
      renderChartIdentity(chartPayload || { ticker, name: result.name });
    }
    renderInterestWatchlists();
    // Keep a pending ledger edit intact; its next render uses the updated name.
    if (editingTxId == null) renderTransactions(transactionRows, false);
  } catch (err) {
    if (status) status.textContent = err.message || String(err);
  } finally {
    chartNameSaveInFlight = false;
    document.querySelectorAll("#chartNameEditForm input, #chartNameEditForm button").forEach(el => { el.disabled = false; });
  }
}

function initChartNameEditor() {
  document.getElementById("chartNameEdit")?.addEventListener("click", openChartNameEditor);
  document.getElementById("chartNameEditForm")?.addEventListener("submit", saveChartDisplayName);
  document.getElementById("chartNameEditCancel")?.addEventListener("click", closeChartNameEditor);
  document.getElementById("chartNameInput")?.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeChartNameEditor();
    }
  });
}

function renderChartIdentity(payload) {
  const row = chartLogoRow(payload);
  const editingTicker = String(document.getElementById("chartNameInput")?.dataset.ticker || "").toUpperCase();
  if (editingTicker && editingTicker !== String(row.ticker || "").toUpperCase()) closeChartNameEditor();
  const tagEditingTicker = String(document.getElementById("chartTagInput")?.dataset.ticker || "").toUpperCase();
  if (tagEditingTicker && tagEditingTicker !== String(row.ticker || "").toUpperCase()) closeChartTagEditor();
  renderChartTags();
  document.getElementById("chartIcon").innerHTML = companyProfileLogo(row);
  document.getElementById("chartTicker").textContent = row.ticker || "";
  document.getElementById("chartName").textContent = row.name || row.ticker || "";
  document.getElementById("chartNameEdit")?.classList.toggle("hidden", !row.ticker || performanceChartOpen);
  document.getElementById("chartInterestOpen")?.classList.toggle("hidden", !row.ticker);
  renderChartFavorite();
  syncChartEtfButton(payload);
  syncChartExposureButton(payload);
  syncChartEventsButton(payload);
  renderChartExternalLinks(row);
  renderChartPriceSummary(payload);
}

// 값 없음(null·undefined·"")은 null — Number(null)은 0이라 연장가가 없는 종목의 헤더가 "$0.0"으로 보였다.
function finiteChartNumber(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function chartSummaryMeta(payload) {
  const ticker = String(payload?.ticker || "").toUpperCase();
  const meta = findTickerMeta(ticker) || {};
  const holding = flattenHoldings().find(row => String(row.ticker || "").toUpperCase() === ticker) || {};
  return { ...holding, ...meta, ...payload, ticker, currency: payload?.currency || meta.currency || holding.currency || "USD" };
}

function chartPriceChangeMetric(price, previous, change, changePct) {
  const cleanPrice = finiteChartNumber(price);
  const cleanPrevious = finiteChartNumber(previous);
  let cleanChange = finiteChartNumber(change);
  let cleanChangePct = finiteChartNumber(changePct);
  if (cleanChange == null && cleanPrice != null && cleanPrevious != null && cleanPrevious !== 0) {
    cleanChange = cleanPrice - cleanPrevious;
  }
  if (cleanChangePct == null && cleanChange != null && cleanPrevious) {
    cleanChangePct = cleanChange / cleanPrevious * 100;
  }
  return { price: cleanPrice, change: cleanChange, changePct: cleanChangePct };
}

function chartPriceClass(change) {
  return changeDirection(change).cls;
}

function chartPriceDirectionSymbol(cls) {
  return changeDirection(cls === "up" ? 1 : cls === "down" ? -1 : 0).arrow;   // 목록과 같은 ▲▼→
}

function chartPricePctPill(metric) {
  if (metric.changePct == null) return "";
  const cls = chartPriceClass(metric.changePct);
  return `<span class="chart-price-pill ${cls}">${chartPriceDirectionSymbol(cls)} ${pctFmt.format(Math.abs(metric.changePct))}%</span>`;
}

function chartExtendedLabel(meta) {
  const source = String(meta.extended_source || "").toLowerCase();
  const state = String(meta.extended_market_state || "").toUpperCase();
  // 한국은 거래소명을 붙여 KRX 종가와 구분한다
  if (source.startsWith("nxt")) return source.includes("pre") ? "NXT 프리" : "NXT 애프터";
  if (source.includes("pre") || state === "PRE") return "프리";
  if (source.includes("after") || state.includes("POST")) return "애프터";
  return "연장";
}

function chartShouldShowExtendedLine(meta, metric, hasExtendedMarket) {
  if (!hasExtendedMarket || metric.price == null) return false;
  if (meta.category === "index") return false;
  const state = String(meta.extended_market_state || meta.market_state || "").toUpperCase();
  if (state === "REGULAR" || state === "REGULAR_MARKET") return false;
  return true;
}

// 차트 헤더는 자리가 있어 표의 칩 모양 표시 대신 읽히는 말로 쓴다 — '10.13 종가', '휴장'
function chartSessionNoteText(note) {
  if (note?.kind !== "session_closed") return "휴장";
  const date = String(note?.price_date || "").slice(5).replace("-", ".");
  return date ? `${date} 종가` : "직전 종가";
}

function renderChartPriceQuote(dayMetric, extendedMetric, currency, ticker, hasExtendedMarket, extendedLabel, sessionNote = null) {
  const extendedLine = hasExtendedMarket && extendedMetric.price != null
    ? `
      <div class="chart-price-row extended">
        <span class="chart-price-row-label">${esc(extendedLabel)}</span>
        <strong class="chart-price-current">${esc(chartMoney(extendedMetric.price, currency, ticker))}</strong>
        ${chartPricePctPill(extendedMetric)}
      </div>
    `
    : "";
  return `
    <div class="chart-price-quote">
      <div class="chart-price-row regular">
        <span class="chart-price-row-label">정규</span>
        <strong class="chart-price-current">${dayMetric.price == null ? "-" : esc(chartMoney(dayMetric.price, currency, ticker))}</strong>
        ${chartPricePctPill(dayMetric)}
        ${sessionNote?.label ? `<span class="chart-session-note" title="${esc(sessionNoteTitle(sessionNote))}">${esc(chartSessionNoteText(sessionNote))}</span>` : ""}
      </div>
      ${extendedLine}
    </div>
  `;
}

function renderChartPriceSummary(payload) {
  const el = document.getElementById("chartPriceSummary");
  if (!el) return;
  const ticker = String(payload?.ticker || "").toUpperCase();
  if (!ticker || performanceChartOpen) {
    el.innerHTML = "";
    return;
  }
  const meta = chartSummaryMeta(payload);
  const currency = meta.currency || payload?.currency || "USD";
  const dayMetric = chartPriceChangeMetric(
    meta.regular_price ?? meta.current_price,
    meta.regular_previous_price ?? meta.previous_price,
    meta.regular_change ?? meta.change,
    meta.regular_change_pct ?? meta.change_pct
  );
  const extendedMetric = chartPriceChangeMetric(
    meta.extended_price,
    meta.extended_base_price,
    meta.extended_change,
    meta.extended_change_pct
  );
  // 미국(장외) 또는 한국 NXT(프리·애프터) — 연장가가 실제로 온 종목이면 표기한다
  const isUsTicker = currency === "USD" && !ticker.includes(".");
  const hasExtendedMarket = isUsTicker || meta.extended_price != null;
  const showExtended = chartShouldShowExtendedLine(meta, extendedMetric, hasExtendedMarket);
  el.innerHTML = renderChartPriceQuote(dayMetric, showExtended ? extendedMetric : {}, currency, ticker, hasExtendedMarket, chartExtendedLabel(meta), meta.change_session_note);
}

function chartInterestGroups(ticker) {
  const key = String(ticker || "").toUpperCase();
  const meta = findTickerMeta(key) || {};
  const category = String(meta.category || "").toLowerCase();
  return (interestWatchlists || [])
    // 찐관심은 이름 옆 별로만 넣고 뺀다 — 팝업에서는 뺀다
    .filter(group => !group.fixed && !group.favorite && group.id > 0)
    .map(group => ({
      ...group,
      checked: group.items?.some(item => String(item.ticker || "").toUpperCase() === key) || false,
      disabled: (group.name === "주요 지수" && category !== "index")
        || (group.name === "환율" && category !== "fx"),
    }));
}

function setChartInterestStatus(message = "", error = false) {
  const el = document.getElementById("chartInterestStatus");
  if (!el) return;
  el.textContent = message;
  el.classList.toggle("error", error);
}

function renderChartInterestModal(ticker) {
  const key = String(ticker || "").toUpperCase();
  const list = document.getElementById("chartInterestList");
  const title = document.getElementById("chartInterestTicker");
  if (title) title.textContent = key || "-";
  if (!list) return;
  const groups = chartInterestGroups(key);
  if (!groups.length) {
    list.innerHTML = `<div class="ticker-search-empty">생성된 관심목록 그룹이 없습니다.</div>`;
    return;
  }
  list.innerHTML = groups.map(group => `
    <label class="chart-interest-row">
      <input type="checkbox" data-chart-interest-group="${group.id}" ${group.checked ? "checked" : ""} ${group.disabled ? "disabled" : ""}>
      <span class="chart-interest-check" aria-hidden="true"></span>
      <span class="chart-interest-name">${esc(group.name)}</span>
      <span class="chart-interest-count">${(group.items || []).length}</span>
    </label>
  `).join("");
}

async function openChartInterestModal() {
  const ticker = String(chartTicker || chartPayload?.ticker || "").toUpperCase();
  if (!ticker) return;
  const modal = document.getElementById("chartInterestModal");
  const list = document.getElementById("chartInterestList");
  if (!modal || !list) return;
  setChartInterestStatus("");
  if (!interestWatchlistsLoaded) {
    list.innerHTML = `<div class="ticker-search-empty">관심목록을 불러오는 중...</div>`;
    modal.showModal();
    try {
      await loadInterestWatchlists();
    } catch (err) {
      setChartInterestStatus(err.message || String(err), true);
      return;
    }
  } else if (!modal.open) {
    modal.showModal();
  }
  renderChartInterestModal(ticker);
}

function initChartInterestModal() {
  const modal = document.getElementById("chartInterestModal");
  const open = document.getElementById("chartInterestOpen");
  const close = document.getElementById("chartInterestClose");
  const list = document.getElementById("chartInterestList");
  if (!modal || !open || !close || !list) return;
  open.addEventListener("click", openChartInterestModal);
  close.addEventListener("click", () => modal.close());
  modal.addEventListener("click", event => {
    if (event.target === modal) modal.close();
  });
  list.addEventListener("change", async event => {
    const input = event.target.closest?.("[data-chart-interest-group]");
    if (!input) return;
    const ticker = String(chartTicker || chartPayload?.ticker || "").toUpperCase();
    const groupId = Number(input.dataset.chartInterestGroup);
    if (!ticker || !groupId) return;
    input.disabled = true;
    setChartInterestStatus(input.checked ? "추가 중..." : "삭제 중...");
    try {
      const payload = input.checked
        ? await apiAddInterestItem(groupId, ticker)
        : await apiDeleteInterestItem(groupId, ticker);
      applyInterestWatchlistPayload(payload);
      renderChartInterestModal(ticker);
      setChartInterestStatus("");
    } catch (err) {
      input.checked = !input.checked;
      input.disabled = false;
      setChartInterestStatus(err.message || String(err), true);
    }
  });
}

function bindLineChartControls(payload) {
  document.querySelectorAll(".chart-range-btn, .chart-range-segments .seg-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      if (btn.disabled) return;
      if (btn.dataset.chartOverlayToggle != null) {
        if (!chartOverlaysApply(payload)) return;   // 환율 차트에서는 오버레이를 켜지 않는다
        if (btn.dataset.chartOverlayToggle === "bollinger") {
          chartShowBollinger = !chartShowBollinger;
          storageSet(detailStorage.chartShowBollinger, String(chartShowBollinger));
        } else if (btn.dataset.chartOverlayToggle === "ichimoku") {
          chartShowIchimoku = !chartShowIchimoku;
          storageSet(detailStorage.chartShowIchimoku, String(chartShowIchimoku));
        }
        renderLineChart(payload);
        return;
      }
      if (btn.dataset.markerToggle != null) {
        if (btn.dataset.markerToggle === "buy") {
          chartShowBuys = !chartShowBuys;
          storageSet(detailStorage.chartShowBuys, String(chartShowBuys));
        } else {
          chartShowSells = !chartShowSells;
          storageSet(detailStorage.chartShowSells, String(chartShowSells));
        }
        renderLineChart(payload);
        return;
      }
      if (btn.dataset.chartRangePopup != null || btn.dataset.chartCustom != null) {
        openChartRangeModal();
        return;
      }
      chartRange = btn.dataset.chartRange || "1y";
      reloadPriceChartForMarketMode({ skeleton: true });
    });
  });
}

function chartNumericValue(point, key) {
  if (point?.[key] == null || point[key] === "") return null;
  const value = Number(point?.[key]);
  return Number.isFinite(value) ? value : null;
}

function chartCandleValues(point) {
  if (!chartPointHasCandle(point)) return null;
  const open = Number(point.open);
  const close = chartCandleClose(point);
  const high = Math.max(Number(point.high), open, close);
  const low = Math.min(Number(point.low), open, close);
  return { open, high, low, close };
}

function chartCandleExtremes(points) {
  const samples = points.map((point, index) => {
    const candle = chartCandleValues(point);
    const close = Number(point.close);
    return {
      index,
      high: candle?.high ?? close,
      low: candle?.low ?? close,
    };
  }).filter(item => Number.isFinite(item.high) && Number.isFinite(item.low));
  if (!samples.length) return [];
  const high = samples.reduce((best, item) => item.high > best.high ? item : best, samples[0]);
  const low = samples.reduce((best, item) => item.low < best.low ? item : best, samples[0]);
  return [
    { kind: "high", label: "고점", index: high.index, value: high.high },
    { kind: "low", label: "저점", index: low.index, value: low.low },
  ].filter((item, index, items) => index === 0 || item.index !== items[0].index);
}

// 툴팁 한 줄은 문자열(매매 마커) 또는 [라벨, 값] 쌍의 배열이다. 쌍으로 주면
// 라벨은 흐리게, 값은 고정폭으로 그려 항목 경계가 눈에 들어온다.
// 한 봉의 등락 — 직전 봉 종가 대비. 주·월 간격이면 그 간격의 직전 봉이 기준이 된다.
function chartPointChangePct(point, previous) {
  const current = Number(point?.close);
  const base = Number(previous?.close);
  if (!Number.isFinite(current) || !Number.isFinite(base) || base === 0) return null;
  return (current - base) / base * 100;
}
function chartPointTooltipLines(point, payload, previous = null) {
  const money = value => chartMoney(value, payload.currency, payload.ticker);
  const lines = [chartFullDateLabel(point.date)];
  const candle = chartType === "candle" ? chartCandleValues(point) : null;
  if (candle) {
    lines.push([["시", money(candle.open)], ["고", money(candle.high)]]);
    lines.push([["저", money(candle.low)], ["종", money(candle.close)]]);
    const current = Number(point.close);
    if (point.live && Number.isFinite(current) && Math.abs(current - candle.close) > 1e-9) {
      lines.push([[point.extended ? "장외" : "현재", money(current)]]);
    }
    if (point.provisional) lines.push([["잠정", point.extended ? "직전 종가→장외가" : "직전 종가→현재가"]]);
  } else {
    lines.push([["가격", money(Number(point.close))]]);
  }
  // 표의 등락 칩과 같은 표기(changePercentParts) — 첫 봉은 기준이 없어 생략한다.
  const change = changePercentParts(chartPointChangePct(point, previous));
  if (change) lines.push([["등락", `${change.arrow}${change.text}`, change.cls]]);
  const rsiValue = Number(point.rsi);
  if (Number.isFinite(rsiValue)) lines.push([["RSI", rsiValue.toFixed(1)]]);
  activeChartMovingAverages().forEach(series => {
    const value = chartNumericValue(point, series.key);
    if (value != null) lines.push([[`MA ${series.period}`, money(value)]]);
  });
  return lines;
}

function chartOverlayScaleValues(points) {
  // Visibility affects drawing only. Reserve room for every available overlay
  // so toggling indicators never moves the price line or changes log eligibility.
  const values = [];
  const keys = [
    ...CHART_MOVING_AVERAGES.map(series => series.key),
    "bb_upper", "bb_mid", "bb_lower",
    "ichi_tenkan", "ichi_kijun", "ichi_span_a", "ichi_span_b",
  ];
  points.forEach(point => keys.forEach(key => {
    const value = chartNumericValue(point, key);
    if (value != null) values.push(value);
  }));
  return values;
}

function chartSeriesPaths(points, key, xFor, yFor) {
  const paths = [];
  let run = [];
  points.forEach((point, index) => {
    const value = chartNumericValue(point, key);
    if (value == null) {
      if (run.length >= 2) paths.push(chartLinePath(run));
      run = [];
      return;
    }
    run.push({ x: xFor(index), y: yFor(value) });
  });
  if (run.length >= 2) paths.push(chartLinePath(run));
  return paths;
}

// 전환선·기준선은 9·26봉 고저 중간값이라 값이 계단처럼 바뀐다 — 다음 봉까지 수평으로 유지하다
// 그 봉에서 수직으로 바뀌는 계단선으로 그린다. 매끈한 이평선과 색이 아니라 모양으로도 구분되고,
// 기준선이 평평한 구간(횡보 신호)이 그대로 보인다(2026-10-10 사용자 요청).
function chartStepSeriesPaths(points, key, xFor, yFor) {
  const paths = [];
  let run = [];
  const flush = () => {
    if (run.length >= 2) {
      paths.push(run.map((item, index) => index === 0
        ? `M${item.x.toFixed(2)},${item.y.toFixed(2)}`
        : `H${item.x.toFixed(2)} V${item.y.toFixed(2)}`).join(" "));
    }
    run = [];
  };
  points.forEach((point, index) => {
    const value = chartNumericValue(point, key);
    if (value == null) {
      flush();
      return;
    }
    run.push({ x: xFor(index), y: yFor(value) });
  });
  flush();
  return paths;
}

// 선 끝 이름표 — 마지막 값 오른쪽에 붙이고, 세로로 겹치면 위아래로 밀어 최소 간격을 둔다.
function chartLineEndLabels(items, minGap, top, bottom) {
  const sorted = items.filter(item => Number.isFinite(item.y)).sort((a, b) => a.y - b.y);
  for (let i = 1; i < sorted.length; i += 1) {
    sorted[i].y = Math.max(sorted[i].y, sorted[i - 1].y + minGap);
  }
  // 아래 경계를 넘은 것만 경계로 끌어올리고, 그 위는 겹치는 만큼만 따라 올린다(전부 밀면 멀쩡한 이름표가 선에서 떨어진다).
  sorted.forEach(item => { item.y = Math.min(item.y, bottom); });
  for (let i = sorted.length - 2; i >= 0; i -= 1) {
    sorted[i].y = Math.min(sorted[i].y, sorted[i + 1].y - minGap);
  }
  sorted.forEach(item => { item.y = Math.max(top, item.y); });
  return sorted;
}

function ichimokuCloudPaths(points, xFor, yFor) {
  const paths = [];
  let run = [];
  let runBullish = null;
  const flush = () => {
    if (run.length >= 2) {
      const top = run.map(item => ({ x: item.x, y: yFor(Math.max(item.a, item.b)) }));
      const bottom = [...run].reverse().map(item => ({ x: item.x, y: yFor(Math.min(item.a, item.b)) }));
      const d = `${straightLinePath(top)} L${bottom.map(item => `${item.x.toFixed(2)},${item.y.toFixed(2)}`).join(" L")} Z`;
      paths.push({ d, bullish: runBullish });
    }
    run = [];
    runBullish = null;
  };

  points.forEach((point, index) => {
    const a = chartNumericValue(point, "ichi_span_a");
    const b = chartNumericValue(point, "ichi_span_b");
    if (a == null || b == null) {
      flush();
      return;
    }
    const bullish = a >= b;
    const item = { x: xFor(index), a, b };
    if (run.length && bullish !== runBullish) {
      // 양운/음운이 바뀌는 봉을 양쪽 구름이 교차점으로 나눠 갖게 한다. 이전에는
      // 끝난 구름이 직전 봉에서 멈추고 새 구름이 이 봉에서 시작해, 그 사이에
      // 한 봉짜리 빈 세로 틈이 남았다(2026-09-15 보고).
      const previous = run[run.length - 1];
      const before = previous.a - previous.b;
      const after = a - b;
      const ratio = before === after ? 1 : Math.min(1, Math.max(0, before / (before - after)));
      const cross = {
        x: previous.x + (item.x - previous.x) * ratio,
        a: previous.a + (a - previous.a) * ratio,
        b: previous.b + (b - previous.b) * ratio,
      };
      run.push(cross);
      flush();
      run = [cross];
      runBullish = bullish;
    }
    if (!run.length) runBullish = bullish;
    run.push(item);
  });
  flush();
  return paths;
}

function rsiThresholdAreaPaths(points, threshold, direction, xFor, yFor) {
  const samples = points
    .map((point, index) => ({ x: xFor(index), value: Number(point.rsi) }))
    .filter(point => Number.isFinite(point.value));
  if (samples.length < 2) return [];

  const inside = value => direction === "above" ? value > threshold : value < threshold;
  const thresholdY = yFor(threshold);
  const runs = [];
  let run = [];

  const crossing = (left, right) => {
    const ratio = (threshold - left.value) / (right.value - left.value);
    return {
      x: left.x + (right.x - left.x) * ratio,
      y: thresholdY,
      value: threshold,
    };
  };

  for (let index = 0; index < samples.length - 1; index += 1) {
    const left = samples[index];
    const right = samples[index + 1];
    const leftInside = inside(left.value);
    const rightInside = inside(right.value);

    if (leftInside && !run.length) run.push({ ...left, y: yFor(left.value) });
    if (leftInside && rightInside) {
      run.push({ ...right, y: yFor(right.value) });
    } else if (leftInside && !rightInside) {
      run.push(crossing(left, right));
      runs.push(run);
      run = [];
    } else if (!leftInside && rightInside) {
      run = [crossing(left, right), { ...right, y: yFor(right.value) }];
    }
  }
  if (run.length) runs.push(run);

  return runs
    .filter(items => items.length >= 2)
    .map(items => {
      const curve = chartLinePath(items);
      const first = items[0];
      const last = items[items.length - 1];
      return `${curve} L${last.x.toFixed(2)},${thresholdY.toFixed(2)} L${first.x.toFixed(2)},${thresholdY.toFixed(2)} Z`;
    });
}


// Price inspection requires a 450ms hold; trade markers opt into immediate display.
// Keep the result after release; the next touch anywhere dismisses it.
function bindChartLongPress(target, show, hide, delay = 450) {
  let timer = null;
  let press = null;
  let suppressUntil = 0;
  const dismissOnTouch = event => {
    if (event.pointerType === "touch") stop();
  };
  const stop = () => {
    clearTimeout(timer);
    timer = null;
    press = null;
    document.removeEventListener("pointerdown", dismissOnTouch, true);
    hide();
  };
  const suppressHover = () => Date.now() < suppressUntil;
  target.addEventListener("pointerdown", event => {
    if (event.pointerType !== "touch") return;
    suppressUntil = Date.now() + 1000;
    const wasPressing = press != null;
    stop();
    if (wasPressing || event.isPrimary === false) return;
    press = {id: event.pointerId, x: event.clientX, y: event.clientY, active: false};
    const activate = () => {
      timer = null;
      if (!press || !target.isConnected) return;
      press.active = true;
      show(press.x, press.y);
      document.addEventListener("pointerdown", dismissOnTouch, true);
    };
    if (delay === 0) activate();
    else timer = setTimeout(activate, delay);
  });
  target.addEventListener("pointermove", event => {
    if (event.pointerType !== "touch" || press?.id !== event.pointerId) return;
    suppressUntil = Date.now() + 1000;
    if (!press.active && Math.hypot(event.clientX - press.x, event.clientY - press.y) > 10) {
      stop();
    } else if (press.active) {
      show(event.clientX, event.clientY);
    }
  });
  ["pointerup", "pointercancel", "pointerleave"].forEach(name => {
    target.addEventListener(name, event => {
      if (event.pointerType !== "touch") return;
      suppressUntil = Date.now() + 1000;
      if (name === "pointerup" && press?.active) {
        press = null;
        return;
      }
      // Touch pointerleave follows pointerup on release; keep the pinned result.
      if (name === "pointerleave" && !press) return;
      stop();
    });
  });
  target.addEventListener("contextmenu", event => {
    if (press || suppressHover()) event.preventDefault();
  });
  // 길게 누르는 동안 글자 선택이 시작되지 않게 — CSS user-select가 안 먹는 브라우저 대비
  target.ownerSVGElement?.addEventListener("selectstart", event => {
    if (press || suppressHover()) event.preventDefault();
  });
  return suppressHover;
}

// 종목 차트의 SVG 툴팁(날짜·값 줄)을 쓰고 상자 크기를 맞추는 함수 묶음.
function chartTooltipWriter(tooltip, tooltipBox, geometry) {
  const tooltipScale = geometry.numSize ? geometry.numSize / 11.5 : 1;   // 좁은 화면은 툴팁 글자가 큰 만큼 자리도 키운다
  // 줄바꿈은 직계 tspan만 담당한다 — 줄 안의 라벨·값 tspan에 x를 다시 박으면 겹친다
  const setTooltipX = value => {
    const formatted = Number(value).toFixed(2);
    tooltip.setAttribute("x", formatted);
    tooltip.querySelectorAll(":scope > tspan").forEach(line => line.setAttribute("x", formatted));
  };

  const tooltipSpan = (cls, text, dx) => {
    const span = document.createElementNS("http://www.w3.org/2000/svg", "tspan");
    span.setAttribute("class", cls);
    if (dx) span.setAttribute("dx", String(dx));
    span.textContent = text;
    return span;
  };

  // 문자열 줄(매매 마커)은 숫자 토큰만 골라 고정폭으로 감싼다
  const appendPlainTooltipLine = (parent, text) => {
    String(text).split(/([0-9][0-9.,]*)/).forEach(part => {
      if (!part) return;
      if (/^[0-9]/.test(part)) parent.appendChild(tooltipSpan("chart-tooltip-num", part));
      else parent.appendChild(document.createTextNode(part));
    });
  };

  const setTooltipLines = (lines, x, y) => {
    tooltip.replaceChildren();
    tooltip.setAttribute("y", Number(y).toFixed(2));
    lines.filter(Boolean).forEach((line, index) => {
      const span = document.createElementNS("http://www.w3.org/2000/svg", "tspan");
      // 날짜(첫 줄)와 본문 사이는 한 번 더 벌려 머리글처럼 보이게 한다
      span.setAttribute("dy", index === 0 ? "0" : index === 1 ? "1.6em" : "1.4em");
      if (index === 0) span.classList.add("chart-tooltip-date");
      if (Array.isArray(line)) {
        line.forEach(([label, value, valueClass], segment) => {
          span.appendChild(tooltipSpan("chart-tooltip-label", label, segment ? 12 * tooltipScale : 0));
          // 세 번째 요소는 등락 방향 색(up/down/flat) — 표의 등락 칩과 같은 토큰을 쓴다.
          if (value != null) span.appendChild(tooltipSpan(`chart-tooltip-num${valueClass ? ` ${valueClass}` : ""}`, String(value), 4 * tooltipScale));
        });
      } else {
        appendPlainTooltipLine(span, line);
      }
      tooltip.appendChild(span);
    });
    setTooltipX(x);
  };

  const updateTooltipBox = () => {
    if (!tooltipBox) return;
    let bbox = tooltip.getBBox();
    let x = Number(tooltip.getAttribute("x") || 0);
    let y = Number(tooltip.getAttribute("y") || 0);
    if (bbox.x < 6) x += 6 - bbox.x;
    if (bbox.x + bbox.width > geometry.width - 6) x -= bbox.x + bbox.width - (geometry.width - 6);
    if (bbox.y < 6) y += 6 - bbox.y;
    if (bbox.y + bbox.height > geometry.height - 6) y -= bbox.y + bbox.height - (geometry.height - 6);
    setTooltipX(x);
    tooltip.setAttribute("y", y.toFixed(2));
    bbox = tooltip.getBBox();
    tooltipBox.setAttribute("x", (bbox.x - 8).toFixed(2));
    tooltipBox.setAttribute("y", (bbox.y - 5).toFixed(2));
    tooltipBox.setAttribute("width", (bbox.width + 16).toFixed(2));
    tooltipBox.setAttribute("height", (bbox.height + 10).toFixed(2));
  };
  return { tooltipScale, setTooltipLines, updateTooltipBox };
}

  // 가로선은 커서 높이를 따르고, 오른쪽 축에 그 높이의 가격(RSI 칸이면 RSI 값)을 띄운다
function chartCrosshairY(payload, geometry) {
  const hoverHLine = document.getElementById("chartHoverHLine");
  const hoverAxis = document.getElementById("chartHoverAxis");
  const hoverAxisBox = document.getElementById("chartHoverAxisBox");
  const hoverAxisText = document.getElementById("chartHoverAxisText");
  return function showCrosshairY(svgY) {
    if (!hoverHLine || !hoverAxis || !geometry.valueForY) return;
    const priceBottom = geometry.pad.top + geometry.plotH;
    let label = null;
    if (svgY != null && svgY >= geometry.pad.top && svgY <= priceBottom) {
      const value = geometry.valueForY(svgY);
      if (Number.isFinite(value)) label = chartMoney(value, payload.currency, payload.ticker);
    } else if (svgY != null && geometry.rsiTop != null && svgY >= geometry.rsiTop && svgY <= geometry.rsiBottom) {
      const value = geometry.rsiValueForY(svgY);
      if (Number.isFinite(value)) label = String(Math.round(value));
    }
    hoverHLine.classList.toggle("hidden", label == null);
    hoverAxis.classList.toggle("hidden", label == null);
    if (label == null) return;
    hoverHLine.setAttribute("y1", svgY.toFixed(2));
    hoverHLine.setAttribute("y2", svgY.toFixed(2));
    hoverAxisText.textContent = label;
    hoverAxisText.setAttribute("y", (svgY + geometry.numBase).toFixed(2));
    const box = hoverAxisText.getBBox();
    hoverAxisBox.setAttribute("x", (box.x - 4).toFixed(2));
    hoverAxisBox.setAttribute("y", (box.y - 2).toFixed(2));
    hoverAxisBox.setAttribute("width", (box.width + 8).toFixed(2));
    hoverAxisBox.setAttribute("height", (box.height + 4).toFixed(2));
  };
}

// 구간 끌기: 고른 두 봉 사이를 칠하고 등락 요약 상자를 띄운다. 요소가 하나라도 없으면 아무것도 하지 않는다.
function chartSelectionPainter(svg, points, payload, geometry) {
  const selectionGroup = document.getElementById("chartSelectionGroup");
  const selectionRect = document.getElementById("chartSelectionRect");
  const selectionStartLine = document.getElementById("chartSelectionStartLine");
  const selectionEndLine = document.getElementById("chartSelectionEndLine");
  const selectionSummary = document.getElementById("chartSelectionSummary");
  const selectionSummaryBox = document.getElementById("chartSelectionSummaryBox");
  const selectionSummaryText = document.getElementById("chartSelectionSummaryText");
  const selectionSummaryChange = document.getElementById("chartSelectionSummaryChange");
  const selectionSummaryRange = document.getElementById("chartSelectionSummaryRange");
  function updateSelection(fromIndex, toIndex) {
    if (
      !selectionGroup
      || !selectionRect
      || !selectionStartLine
      || !selectionEndLine
      || !selectionSummary
      || !selectionSummaryBox
      || !selectionSummaryText
      || !selectionSummaryChange
      || !selectionSummaryRange
    ) return;
    const startIndex = Math.min(fromIndex, toIndex);
    const endIndex = Math.max(fromIndex, toIndex);
    if (startIndex === endIndex) return;

    const start = points[startIndex];
    const end = points[endIndex];
    const startPrice = Number(start.close);
    const endPrice = Number(end.close);
    const change = endPrice - startPrice;
    const changePct = startPrice ? change / startPrice * 100 : 0;
    const { cls, arrow } = changeDirection(change);
    const x1 = geometry.xFor(startIndex);
    const x2 = geometry.xFor(endIndex);

    selectionGroup.classList.remove("hidden", "up", "down", "flat");
    selectionGroup.classList.add(cls);
    selectionRect.setAttribute("x", x1.toFixed(2));
    selectionRect.setAttribute("width", Math.max(1, x2 - x1).toFixed(2));
    [selectionStartLine, selectionEndLine].forEach((line, index) => {
      const x = index === 0 ? x1 : x2;
      line.setAttribute("x1", x.toFixed(2));
      line.setAttribute("x2", x.toFixed(2));
    });
    selectionSummary.classList.remove("hidden", "up", "down", "flat");
    selectionSummary.classList.add(cls);
    selectionSummaryChange.textContent =
      `${arrow} ${pctFmt.format(Math.abs(changePct))}% (${signedChartMoney(change, payload.currency, payload.ticker)})`;
    selectionSummaryRange.textContent = [
      `${shortDateText(start.date)}–${shortDateText(end.date)}`,
      `${chartMoney(startPrice, payload.currency, payload.ticker)} → ${chartMoney(endPrice, payload.currency, payload.ticker)}`,
    ].join(" · ");

    // 상자는 고른 구간 바로 위(가격 칸 안)에 띄운다. 그 자리에 가격선이나 '선택 기간' 상자가 있으면 아래로.
    const padX = 12;
    const padY = 7;
    const setSummaryX = x => [selectionSummaryChange, selectionSummaryRange]
      .forEach(span => span.setAttribute("x", x.toFixed(2)));
    setSummaryX(0);
    selectionSummaryText.setAttribute("y", "0");
    let textBox = selectionSummaryText.getBBox();
    const place = chartSelectionSummaryPlacement({
      x1,
      x2,
      boxW: textBox.width + padX * 2,
      boxH: textBox.height + padY * 2,
      plot: { left: geometry.pad.left, top: geometry.pad.top, width: geometry.plotW, height: geometry.plotH },
      spans: points.map((point, index) => selectionPriceSpan(point, index)),
      blocked: selectionBlockedRects(),
    });
    setSummaryX(place.x + place.width / 2);
    selectionSummaryText.setAttribute("y", (place.y + padY - textBox.y).toFixed(2));
    selectionSummaryBox.setAttribute("x", place.x.toFixed(2));
    selectionSummaryBox.setAttribute("y", place.y.toFixed(2));
    selectionSummaryBox.setAttribute("width", place.width.toFixed(2));
    selectionSummaryBox.setAttribute("height", place.height.toFixed(2));
  }

  // 그 봉이 가격 칸에서 차지하는 세로 범위: 캔들은 고가~저가, 선은 종가 한 점.
  function selectionPriceSpan(point, index) {
    const candle = chartType === "candle" && chartPointHasCandle(point);
    const high = candle ? Number(point.high) : Number(point.close);
    const low = candle ? Number(point.low) : Number(point.close);
    return { x: geometry.xFor(index), top: geometry.yFor(high), bottom: geometry.yFor(low) };
  }

  // 요약 상자가 가리면 안 되는 것들의 지금 자리(viewBox 단위): 끌어 옮기는 '선택 기간' 상자, 고점·저점 표시.
  function selectionBlockedRects() {
    const frame = svg.getBoundingClientRect();
    if (!frame.width) return [];
    const scale = geometry.width / frame.width;
    return [...svg.querySelectorAll("#chartMetricDrag, .chart-extreme")]
      .map(node => node.getBoundingClientRect())
      .filter(box => box.width && box.height)
      .map(box => ({
        x: (box.left - frame.left) * scale,
        y: (box.top - frame.top) * scale,
        width: box.width * scale,
        height: box.height * scale,
      }));
  }
  return {
    update: updateSelection,
    hide() {
      selectionGroup?.classList.add("hidden");
      selectionSummary?.classList.add("hidden");
    },
  };
}

function bindChartInteractions(points, payload, geometry) {
  const svg = document.querySelector("#chartCanvas svg");
  const hoverLayer = document.getElementById("chartHoverLayer");
  const hoverGroup = document.getElementById("chartHoverGroup");
  const hoverLine = document.getElementById("chartHoverLine");
  const hoverDot = document.getElementById("chartHoverDot");
  const tooltip = document.getElementById("chartTooltip");
  const tooltipBox = document.getElementById("chartTooltipBox");
  let dragStartIndex = null;
  let isDragging = false;
  if (!svg || !hoverLayer || !hoverGroup || !hoverLine || !hoverDot || !tooltip) return;

  const { tooltipScale, setTooltipLines, updateTooltipBox } = chartTooltipWriter(tooltip, tooltipBox, geometry);
  const showCrosshairY = chartCrosshairY(payload, geometry);
  const selection = chartSelectionPainter(svg, points, payload, geometry);

  function showMarker(marker) {
    const x = Number(marker.dataset.x);
    const y = Number(marker.dataset.y);
    const hoverRsiDot = document.getElementById("chartHoverRsiDot");
    hoverRsiDot?.classList.add("hidden");
    const tooltipY = y < geometry.pad.top + geometry.plotH / 2 ? y + 38 * tooltipScale : y - 70 * tooltipScale;
    const tooltipLines = String(marker.dataset.tooltip || "").split(/\s*·\s*/).filter(Boolean);
    hoverGroup.classList.remove("hidden");
    hoverLine.setAttribute("x1", x.toFixed(2));
    hoverLine.setAttribute("x2", x.toFixed(2));
    hoverDot.setAttribute("cx", x.toFixed(2));
    hoverDot.setAttribute("cy", y.toFixed(2));
    setTooltipLines(tooltipLines, x > geometry.width - 190 * tooltipScale ? x - 160 * tooltipScale : x + 14, tooltipY);
    updateTooltipBox();
    showCrosshairY(y);
  }

  function showPoint(clientX, clientY) {
    const rect = svg.getBoundingClientRect();
    const svgX = (clientX - rect.left) / rect.width * geometry.width;
    const svgY = clientY == null ? null : (clientY - rect.top) / rect.height * geometry.height;
    const marker = svgY == null ? null : Array.from(document.querySelectorAll(".trade-marker")).find(item => {
      const dx = Number(item.dataset.x) - svgX;
      const dy = Number(item.dataset.y) - svgY;
      return Math.hypot(dx, dy) <= 13;
    });
    if (marker) {
      showMarker(marker);
      return;
    }
    const xStart = geometry.xStart ?? geometry.pad.left;
    const xSpan = geometry.xSpan ?? geometry.plotW;
    if (svgX > xStart + xSpan + 6) {
      hoverGroup.classList.add("hidden");
      return; // Leading cloud contains no future execution prices or RSI samples.
    }
    const ratio = Math.min(1, Math.max(0, (svgX - xStart) / xSpan));
    const index = Math.min(points.length - 1, Math.max(0, Math.round(ratio * (points.length - 1))));
    const point = points[index];
    const x = geometry.xFor(index);
    const y = geometry.yFor(Number(point.close));
    const rsiValue = Number(point.rsi);
    const hoverRsiDot = document.getElementById("chartHoverRsiDot");
    const tooltipLines = chartPointTooltipLines(point, payload, points[index - 1] || null);
    const tooltipX = x > geometry.width - 190 * tooltipScale ? x - 160 * tooltipScale : x + 12;
    const tooltipY = y < geometry.pad.top + geometry.plotH / 2 ? y + 38 * tooltipScale : y - (tooltipLines.length > 3 ? 76 : 60) * tooltipScale;
    hoverGroup.classList.remove("hidden");
    hoverLine.setAttribute("x1", x.toFixed(2));
    hoverLine.setAttribute("x2", x.toFixed(2));
    hoverDot.setAttribute("cx", x.toFixed(2));
    hoverDot.setAttribute("cy", y.toFixed(2));
    if (hoverRsiDot && Number.isFinite(rsiValue) && geometry.rsiYFor) {
      hoverRsiDot.classList.remove("hidden");
      hoverRsiDot.setAttribute("cx", x.toFixed(2));
      hoverRsiDot.setAttribute("cy", geometry.rsiYFor(rsiValue).toFixed(2));
    } else {
      hoverRsiDot?.classList.add("hidden");
    }
    setTooltipLines(tooltipLines, tooltipX, tooltipY);
    updateTooltipBox();
    showCrosshairY(svgY);
  }

  function pointIndexFromClientX(clientX) {
    const rect = svg.getBoundingClientRect();
    const svgX = (clientX - rect.left) / rect.width * geometry.width;
    const xStart = geometry.xStart ?? geometry.pad.left;
    const xSpan = geometry.xSpan ?? geometry.plotW;
    const ratio = Math.min(1, Math.max(0, (svgX - xStart) / xSpan));
    return Math.min(points.length - 1, Math.max(0, Math.round(ratio * (points.length - 1))));
  }

  const suppressTouchHover = bindChartLongPress(hoverLayer, showPoint,
    () => hoverGroup.classList.add("hidden"));
  hoverLayer.addEventListener("pointerdown", event => {
    if (event.pointerType === "touch" || suppressTouchHover()) return;
    dragStartIndex = pointIndexFromClientX(event.clientX);
    isDragging = true;
    selection.hide();
    hoverGroup.classList.add("hidden");
    hoverLayer.setPointerCapture?.(event.pointerId);
    event.preventDefault();
  });
  hoverLayer.addEventListener("pointermove", event => {
    if (event.pointerType === "touch" || suppressTouchHover()) return;
    if (isDragging && dragStartIndex != null) {
      selection.update(dragStartIndex, pointIndexFromClientX(event.clientX));
      return;
    }
    showPoint(event.clientX, event.clientY);
  });
  hoverLayer.addEventListener("pointerup", event => {
    if (event.pointerType === "touch" || suppressTouchHover()) return;
    if (isDragging && dragStartIndex != null) {
      selection.update(dragStartIndex, pointIndexFromClientX(event.clientX));
    }
    isDragging = false;
    dragStartIndex = null;
    hoverLayer.releasePointerCapture?.(event.pointerId);
  });
  hoverLayer.addEventListener("pointercancel", () => {
    isDragging = false;
    dragStartIndex = null;
  });
  hoverLayer.addEventListener("pointerenter", event => {
    if (event.pointerType !== "touch" && !suppressTouchHover()) showPoint(event.clientX, event.clientY);
  });
  hoverLayer.addEventListener("pointerleave", event => {
    if (event.pointerType !== "touch" && !suppressTouchHover()) hoverGroup.classList.add("hidden");
  });

  document.querySelectorAll(".trade-marker").forEach(marker => {
    const suppressMarkerHover = bindChartLongPress(marker, () => showMarker(marker),
      () => hoverGroup.classList.add("hidden"), 0);
    ["pointerenter", "mouseenter", "mouseover", "focus", "click"].forEach(eventName => {
      marker.addEventListener(eventName, event => {
        if (event.pointerType === "touch" || event.sourceCapabilities?.firesTouchEvents || suppressMarkerHover()) return;
        showMarker(marker);
      });
    });
  });
}

// ── PC 차트 크기·배치(2026-11-15 사용자 지시) ──
// 예전엔 980 단위 그림을 화면 폭만큼 그대로 늘려서, 전체 폭(2,000px대)에서는 축 글자·선·오버레이가 2배로 커지고
// 높이도 커져 지표가 화면 밖으로 밀렸다. 화면 배율은 기본 폭 최대치(본문 1760px일 때 약 1.4배)에서 멈추고,
// 남는 폭은 viewBox를 넓혀 같은 기간을 더 촘촘히 그린다. 모바일(≤980px)은 예전 그대로 980 단위.
const CHART_BASE_WIDTH = 980;
const CHART_MAX_SCALE = 1.4;
// 차트 화면이 이 폭 이상이면 오른쪽에 지표 레일(기본 440px)을 둔다. 레일을 둬도 차트가 기본 폭 최대치(약 1,340px)
// 아래로 줄지 않는 폭이다 — 1920px 모니터의 전체 폭(약 1,540px)에서는 레일 없이 차트만 넓어진다.
const CHART_RAIL_MIN_WIDTH = 1840;
const CHART_RAIL_WIDTH = 440;
const CHART_RAIL_GAP = 16;

// 레일 폭(px). 비교 지표표가 440px보다 넓으면(종목 3개부터) 표가 가로로 밀리지 않게 표 폭까지 넓힌다
// (2026-12-18 사용자 지시). 차트는 기본 그림 폭(980px) 아래로 줄이지 않아, 그 한도를 넘는 종목 수부터는 표 안쪽을 민다.
function chartRailWidth(viewWidth, tableWidth) {
  const limit = Math.max(CHART_RAIL_WIDTH, (Number(viewWidth) || 0) - CHART_RAIL_GAP - CHART_BASE_WIDTH);
  return Math.min(limit, Math.max(CHART_RAIL_WIDTH, Math.ceil(Number(tableWidth) || 0)));
}

// 지금 그려진 비교 지표표의 바깥 폭: 표 + 테두리 + 세로 스크롤바 자리.
function chartCompareTableWidth() {
  const wrap = document.querySelector?.("#chartStats .cstat-compare-wrap");
  const board = wrap?.firstElementChild;
  if (!board) return 0;
  return (board.offsetWidth || 0) + Math.max(0, (wrap.offsetWidth || 0) - (wrap.clientWidth || 0));
}

// 차트 아래로 쓸 수 있는 화면 높이(px) — 아래 비교 검색 줄과 여백 64px을 남긴다. reserve는 차트별로 더 남길 높이.
function chartAvailableHeight(canvasEl, reserve = 0) {
  const top = (canvasEl?.getBoundingClientRect?.().top || 0) + (window.scrollY || 0);
  return (window.innerHeight || 0) - top - 64 - reserve;
}

// fitHeight(기본 높이)를 주면 배율을 화면 높이에도 맞춘다(2026-11-20 디자인 재검토 04): 넓지만 낮은 화면에서
// 폭만 보고 키우면 글자·RSI 칸만 커지고 가격 칸이 납작해진다. 그때는 배율을 낮추고(최소 1) viewBox를 넓혀 더 촘촘히 그린다.
function chartViewBoxWidth(canvasEl, compact = false, fitHeight = 0, reserve = 0) {
  const px = Number(canvasEl?.clientWidth) || 0;
  if (compact || px <= CHART_BASE_WIDTH) return CHART_BASE_WIDTH;
  let scale = Math.min(CHART_MAX_SCALE, px / CHART_BASE_WIDTH);
  if (fitHeight > 0) scale = Math.min(scale, Math.max(1, chartAvailableHeight(canvasEl, reserve) / fitHeight));
  return Math.round(px / scale);
}

// PC 종목 차트는 화면 아래까지 채운다. 레일 배치는 기본 높이 ~ 1.6배(레일의 지표판이 그 높이를 나눠 쓴다),
// 한 단 배치는 0.75 ~ 1.6배 — 사이드바를 접어 넓어진 차트가 같은 배율로 커져 화면 아래로 넘치지 않게 낮출 수 있다
// (2026-11-20 디자인 재검토 04). 모바일은 기본 높이 그대로.
const CHART_ONE_COLUMN_MIN_HEIGHT_RATIO = 0.75;
function chartViewBoxHeight(canvasEl, width, baseHeight, compact = false, reserve = 0) {
  if (compact) return baseHeight;
  const view = document.getElementById("chartView");
  const px = Number(canvasEl?.clientWidth) || 0;
  if (!px || !width) return baseHeight;
  const scale = px / width;
  const available = chartAvailableHeight(canvasEl, reserve);
  const floor = view?.classList?.contains("chart-rail") ? baseHeight : baseHeight * CHART_ONE_COLUMN_MIN_HEIGHT_RATIO;
  return Math.round(Math.min(baseHeight * 1.6, Math.max(floor, available / scale)));
}

// 개별종목 화면에서만, 넓을 때 2단(차트 | 지표 레일). 그리기 전에 불러야 캔버스 폭을 제대로 잰다.
function syncChartRailLayout() {
  const view = document.getElementById("chartView");
  if (!view?.classList) return false;
  const compact = Boolean(window.matchMedia?.("(max-width: 980px)")?.matches);
  view.classList.remove("chart-rail");
  const on = !compact && Boolean(chartTicker) && !performanceChartOpen && (view.clientWidth || 0) >= CHART_RAIL_MIN_WIDTH;
  view.classList.toggle("chart-rail", on);
  // 비교를 벗어나면(표가 없으면) 속성을 지워 기본 폭으로 돌아간다.
  const railWidth = on && chartComparePayloads.length ? chartRailWidth(view.clientWidth, chartCompareTableWidth()) : CHART_RAIL_WIDTH;
  if (railWidth > CHART_RAIL_WIDTH) view.style?.setProperty?.("--chart-rail-width", `${railWidth}px`);
  else view.style?.removeProperty?.("--chart-rail-width");
  return on;
}

let renderedChartBox = { width: 0, height: 0 };

// ── 종목 차트 그리기 ──
// 조각 함수는 지금까지 계산한 값 묶음(ctx)을 받아 새로 구한 값을 돌려주고, renderLineChart가 차례로 합친다.
// 표시 구간의 봉과 매매 마커(가려 둔 쪽도 축 범위에는 들어간다).
function priceChartSeries(ctx) {
  const { payload } = ctx;
  const allPoints = aggregateChartPoints(payload.points || [])
    .filter(point => Number.isFinite(Number(point.close)));
  normalizeChartRangeForPayloads([payload], false, "all");
  const points = filterChartPoints(allPoints, chartRange);
  // All eligible markers contribute to the scale, including hidden buy/sell sides.
  // 주·월 단위도 그린다(2026-12-10 사용자 지시) — 그 주·달 봉에 붙이고 같은 방향은 한 마커로 묶는다.
  const allChartTransactions = transactionsForChart(payload, points, chartInterval);
  const chartTransactions = allChartTransactions.filter(tx => (tx.side === "BUY" ? chartShowBuys : chartShowSells));
  return { points, allChartTransactions, chartTransactions };
}

// 보조지표 표시 여부와 일목 선행 구간.
function priceChartOverlayState(ctx) {
  const { payload, points } = ctx;
  // 환율이면 오버레이를 이 차트에 한해 끈다(저장된 선호는 유지).
  const overlaysApply = chartOverlaysApply(payload);
  const showBollinger = chartShowBollinger && overlaysApply;
  const showIchimoku = chartShowIchimoku && overlaysApply;
  const projection = (payload.ichimoku_projection?.[chartInterval] || []).slice(0, 26);
  const hasProjection = projection.some(p => chartNumericValue(p, "ichi_span_a") != null
    || chartNumericValue(p, "ichi_span_b") != null);
  // 선행 26봉 자리는 구름을 실제로 그릴 때만 비워 둔다. 일목을 끈 상태에서도 자리를
  // 예약하면 주가선이 오른쪽 축에 닿지 못하고 그만큼 빈 공간만 남는다.
  const futureCount = hasProjection && showIchimoku ? projection.length : 0;
  const cloudPoints = [...points, ...projection.slice(0, futureCount)];
  return { overlaysApply, showBollinger, showIchimoku, projection, hasProjection, futureCount, cloudPoints };
}

// 세로 축 범위·눈금(선형 또는 로그).
function priceChartScale(ctx) {
  const { points, allChartTransactions, hasProjection, projection } = ctx;
  const values = points.map(point => Number(point.close));
  const candleScaleValues = chartType === "candle"
    ? points.flatMap(point => {
        const candle = chartCandleValues(point);
        return candle ? [candle.open, candle.high, candle.low, candle.close] : [];
      })
    : [];
  // 세로 축은 토글과 무관하게 고정 — 선행 구름 값까지 항상 범위에 넣는다.
  const overlayValues = chartOverlayScaleValues(hasProjection ? [...points, ...projection] : points);
  const markerValues = allChartTransactions.map(tx => tx.price);
  // 로그 스케일은 모든 값이 양수일 때만 적용 (아니면 선형 폴백)
  const scaleValues = [...values, ...candleScaleValues, ...markerValues, ...overlayValues];
  const useLog = chartLogScale && scaleValues.every(value => value > 0);
  const compactChart = window.matchMedia?.("(max-width: 980px)")?.matches;
  // 좁은 화면은 같은 플롯 높이가 픽셀로는 훨씬 작다 — 목표·상한을 한 단계 낮춘다.
  const scale = useLog
    ? logChartScale(scaleValues)
    : denseLowerChartScale(scaleValues, compactChart ? 7 : 9, compactChart ? 8 : 11);
  const min = scale.min;
  const max = scale.max;
  return { values, useLog, compactChart, scale, min, max };
}

// 그림 크기·여백과 봉→x, 가격→y 변환. 레일 배치를 맞춘 뒤 잰다.
function priceChartLayout(ctx) {
  const { payload, points, futureCount, values, useLog, compactChart, scale, min, max } = ctx;
  syncChartRailLayout();
  const sizingCanvas = document.getElementById("chartCanvas");
  const baseHeight = compactChart ? 900 : 530;
  const width = chartViewBoxWidth(sizingCanvas, compactChart, baseHeight);
  const height = chartViewBoxHeight(sizingCanvas, width, baseHeight, compactChart);
  renderedChartBox = { width: document.getElementById("chartView")?.clientWidth || 0, height: window.innerHeight || 0 };
  const last = values[values.length - 1];
  const overlayMetrics = chartOverlayMetrics(values);
  const extremeRadius = compactChart ? 7 : 4;
  const tradeMarkerRadius = compactChart ? 10 : 5;
  document.getElementById("chartMeta").textContent = "";

  // 컨트롤은 차트 밖 상단 한 줄. 플롯에는 고점 라벨 여유만 남긴다.
  // 화면 픽셀을 viewBox 단위로 환산하는 규칙은 유지한다.
  const headroomPx = 16;
  const canvasEl = document.getElementById("chartCanvas");
  const pxToView = width / Math.max(1, canvasEl?.clientWidth || width);
  const dataHeadroom = Math.ceil(headroomPx * pxToView);
  // 좁은 화면은 숫자가 크므로(compactChartNumSize) 오른쪽·아래 여백과 라벨 간격을 글자 크기에 맞춘다.
  const numSize = compactChart ? compactChartNumSize(sizingCanvas) : 0;
  const numBase = compactChart ? numSize * .35 : 4;   // 글자 세로 가운데 보정
  const yTickStep = scale.ticks.slice(1).reduce((min, value, i) => Math.min(min, Math.abs(value - scale.ticks[i])), Infinity);
  const axisText = value => chartAxisMoney(value, payload.currency, payload.ticker, yTickStep);
  const currentPriceLabel = chartMoney(last, payload.currency, payload.ticker);
  const axisLabelWidth = compactChart
    ? Math.max(...[...scale.ticks.map(axisText), currentPriceLabel].map(text => chartNumTextWidth(text, numSize))) : 0;
  const pad = { top: 12, right: Math.max(58, Math.ceil(axisLabelWidth + 26)), bottom: compactChart ? Math.ceil(numSize + 12) : 22, left: 14 };
  const axisX = width - (compactChart ? 14 : 6);   // 축 숫자 오른쪽 끝 — 좁은 화면은 테두리에 붙지 않게
  const plotW = width - pad.left - pad.right;
  const rsiGap = compactChart ? 24 : 18;
  const rsiH = compactChart ? 126 : 67;   // RSI 칸 — 2026-10-10 사용자 지시로 70%(180·96 → 126·67), 남는 높이는 가격 칸으로
  const plotH = height - pad.top - pad.bottom - rsiGap - rsiH;
  const rsiTop = pad.top + plotH + rsiGap;
  const rsiBottom = rsiTop + rsiH;
  const range = max - min || Math.max(1, Math.abs(max));
  const logMax = useLog ? Math.log10(max) : 0;
  const logSpan = useLog ? ((Math.log10(max) - Math.log10(min)) || 1) : 1;
  const slotCount = Math.max(points.length + futureCount, chartMinSlotCount(payload));
  const candleWidth = Math.max(.75, Math.min(compactChart ? 10 : 8, plotW / Math.max(1, slotCount) * .68));
  // 캔들 중심을 플롯 경계에 두면 clipPath가 몸통 절반을 잘라낸다. 캔들
  // 모드에서만 몸통 바깥으로 약 8 viewBox 단위의 숨 쉴 여백을 확보한다.
  const candleInset = chartType === "candle" ? Math.max(10, candleWidth / 2 + 8) : 0;
  const xStart = pad.left + candleInset;
  // Reserve future space even while hidden: visibility toggles never move price.
  // 신규 상장은 slotCount가 봉 수보다 커서 봉이 왼쪽부터 한 칸씩 놓인다(chartMinSlotCount).
  const xSpan = Math.max(1, plotW - candleInset * 2) * (points.length - 1) / Math.max(1, slotCount - 1);
  const xFor = index => points.length === 1
    ? (slotCount > 1 ? xStart : pad.left + plotW / 2)
    : xStart + index / (points.length - 1) * xSpan;
  // Preserve the original body width unless neighbors would touch. Account for
  // the non-scaling .65px outline and leave only a .2px visible gap.
  const candleSpacing = points.length > 1 ? xSpan / (points.length - 1) : Infinity;
  const candleBodyWidth = Math.max(.1, Math.min(candleWidth, candleSpacing - .85 * pxToView));
  // 데이터는 플롯 상단 헤드룸(컨트롤 오버레이 영역) 아래에서 시작
  const dataTop = pad.top + dataHeadroom;
  const dataH = Math.max(40, plotH - dataHeadroom);
  const yFor = useLog
    ? (value => dataTop + (logMax - Math.log10(value)) / logSpan * dataH)
    : (value => dataTop + (max - value) / range * dataH);
  return { width, height, last, overlayMetrics, extremeRadius, tradeMarkerRadius, numSize, numBase, axisText, currentPriceLabel, pad, axisX, plotW, rsiH, plotH, rsiTop, rsiBottom, range, logMax, logSpan, slotCount, xStart, xSpan, xFor, candleBodyWidth, dataTop, dataH, yFor };
}

// 캔들 몸통·꼬리.
function priceChartCandleMarkup(ctx) {
  const { points, xFor, candleBodyWidth, yFor } = ctx;
  const candleMarkup = chartType === "candle" ? points.map((point, index) => {
    const candle = chartCandleValues(point);
    if (!candle) return "";
    const x = xFor(index);
    const openY = yFor(candle.open);
    const closeY = yFor(candle.close);
    const bodyY = Math.min(openY, closeY);
    const bodyH = Math.max(1.15, Math.abs(closeY - openY));
    const { cls } = changeDirection(candle.close - candle.open);
    // 잠정 봉(당일 정규장 봉 수집 전, 직전 종가→라이브 가격)은 속 빈 몸통으로 구분한다.
    return `
      <g class="chart-candle ${cls}${point.provisional ? " provisional" : ""}">
        <line class="chart-candle-wick" x1="${x.toFixed(2)}" x2="${x.toFixed(2)}" y1="${yFor(candle.high).toFixed(2)}" y2="${yFor(candle.low).toFixed(2)}"></line>
        <rect class="chart-candle-body" x="${(x - candleBodyWidth / 2).toFixed(2)}" y="${bodyY.toFixed(2)}" width="${candleBodyWidth.toFixed(2)}" height="${bodyH.toFixed(2)}"></rect>
      </g>
    `;
  }).join("") : "";
  return { candleMarkup };
}

// RSI 칸 축과 커서 높이 → 가격·RSI 역변환.
function priceChartRsiScale(ctx) {
  const { points, useLog, max, rsiH, rsiTop, range, logMax, logSpan, dataTop, dataH } = ctx;
  const rsiValues = points
    .map(point => Number(point.rsi))
    .filter(value => Number.isFinite(value));
  const rsiScale = dynamicRsiChartScale(rsiValues);
  const rsiSpan = rsiScale.max - rsiScale.min || 1;
  const rsiYFor = value => {
    const bounded = Math.max(rsiScale.min, Math.min(rsiScale.max, value));
    return rsiTop + (rsiScale.max - bounded) / rsiSpan * rsiH;
  };
  // 마우스 십자선(2026-11-08 사용자 지시): 커서 높이 → 가격·RSI 값(오른쪽 축 라벨)
  const valueForY = useLog
    ? (y => 10 ** (logMax - (y - dataTop) / dataH * logSpan))
    : (y => max - (y - dataTop) / dataH * range);
  const rsiValueForY = y => rsiScale.max - (y - rsiTop) / rsiH * rsiSpan;
  return { rsiScale, rsiYFor, valueForY, rsiValueForY };
}

// 가격선·볼린저·이평·일목·RSI 선의 경로.
function priceChartPaths(ctx) {
  const { points, overlaysApply, showBollinger, showIchimoku, cloudPoints, pad, plotH, xFor, yFor, rsiYFor } = ctx;
  const line = chartLinePath(points.map((point, index) => ({ x: xFor(index), y: yFor(Number(point.close)) })));
  const area = `${line} L${xFor(points.length - 1)},${pad.top + plotH} L${xFor(0)},${pad.top + plotH} Z`;
  const bbUpperPaths = showBollinger ? chartSeriesPaths(points, "bb_upper", xFor, yFor) : [];
  const maSeries = (overlaysApply ? activeChartMovingAverages() : []).map(series => ({
    ...series, paths: chartSeriesPaths(points, series.key, xFor, yFor),
  }));
  const bbMidPaths = showBollinger ? chartSeriesPaths(points, "bb_mid", xFor, yFor) : [];
  const bbLowerPaths = showBollinger ? chartSeriesPaths(points, "bb_lower", xFor, yFor) : [];
  const bbRuns = showBollinger ? points.reduce((runs, point, index) => {
    const upper = chartNumericValue(point, "bb_upper");
    const lower = chartNumericValue(point, "bb_lower");
    if (upper == null || lower == null) {
      if (runs.current.length >= 2) runs.items.push(runs.current);
      runs.current = [];
      return runs;
    }
    runs.current.push({ x: xFor(index), upper: yFor(upper), lower: yFor(lower) });
    return runs;
  }, { current: [], items: [] }) : { current: [], items: [] };
  if (bbRuns.current.length >= 2) bbRuns.items.push(bbRuns.current);
  const bbFillAreas = bbRuns.items.map(run => {
    const top = run.map(item => ({ x: item.x, y: item.upper }));
    const bottom = [...run].reverse().map(item => ({ x: item.x, y: item.lower }));
    return `${straightLinePath(top)} L${bottom.map(item => `${item.x.toFixed(2)},${item.y.toFixed(2)}`).join(" L")} Z`;
  });
  const ichiTenkanPaths = showIchimoku ? chartStepSeriesPaths(points, "ichi_tenkan", xFor, yFor) : [];
  const ichiKijunPaths = showIchimoku ? chartStepSeriesPaths(points, "ichi_kijun", xFor, yFor) : [];
  const ichiSpanAPaths = showIchimoku ? chartSeriesPaths(cloudPoints, "ichi_span_a", xFor, yFor) : [];
  const ichiSpanBPaths = showIchimoku ? chartSeriesPaths(cloudPoints, "ichi_span_b", xFor, yFor) : [];
  const ichiCloudAreas = showIchimoku ? ichimokuCloudPaths(cloudPoints, xFor, yFor) : [];
  const rsiLine = chartLinePath(
    points
      .map((point, index) => ({ x: xFor(index), y: rsiYFor(Number(point.rsi)), value: Number(point.rsi) }))
      .filter(point => Number.isFinite(point.value))
  );
  const rsiOverboughtAreas = rsiThresholdAreaPaths(points, 70, "above", xFor, rsiYFor);
  const rsiOversoldAreas = rsiThresholdAreaPaths(points, 30, "below", xFor, rsiYFor);
  return { line, area, bbUpperPaths, maSeries, bbMidPaths, bbLowerPaths, bbFillAreas, ichiTenkanPaths, ichiKijunPaths, ichiSpanAPaths, ichiSpanBPaths, ichiCloudAreas, rsiLine, rsiOverboughtAreas, rsiOversoldAreas };
}

// RSI 눈금선과 현재값 표시 자리.
function priceChartRsiGuides(ctx) {
  const { numSize, rsiScale, rsiYFor, points } = ctx;
  const rsiGuides = rsiScale.ticks.map(value => {
    const boundary = value === rsiScale.min || value === rsiScale.max;
    return {
      value,
      y: rsiYFor(value),
      boundary,
      // 칸 위·아래 끝 눈금(예: 80·20)은 30·50·70과 15 미만으로 붙으면 숫자를 빼고 선만 남긴다
      // — 칸 높이를 70%로 줄인 뒤 70과 80이 겹쳤다(2026-10-10 사용자 지시).
      label: !boundary || [30, 50, 70].includes(value)
        || [30, 50, 70].every(level => Math.abs(level - value) >= 15 && Math.abs(rsiYFor(level) - rsiYFor(value)) >= numSize),
    };
  });
  const latestRsi = [...points].reverse().map(point => Number(point.rsi)).find(value => Number.isFinite(value));
  const currentRsiY = Number.isFinite(latestRsi) ? rsiYFor(latestRsi) : null;
  return { rsiGuides, latestRsi, currentRsiY };
}

// 가격 눈금과 선 끝 이름표 후보.
function priceChartEndLabelSetup(ctx) {
  const { points, showIchimoku, compactChart, scale, last, numSize, pad, plotW, xFor, yFor, maSeries } = ctx;
  const yTicks = scale.ticks.map(value => ({ value, y: yFor(value) }));
  const currentPriceY = yFor(last);
  // 선 끝 이름표: 마지막 봉 오른쪽에 자리가 있을 때만(일목 선행 26봉 자리가 있으면 생긴다).
  // 자리가 없으면 오른쪽 가격축과 겹치므로 붙이지 않는다 — 그땐 위 범례 칩으로 구분한다.
  const lastPointX = xFor(points.length - 1);
  const endLabelRoom = pad.left + plotW - lastPointX;
  const lastValueOf = key => {
    for (let index = points.length - 1; index >= Math.max(0, points.length - 3); index -= 1) {
      const value = chartNumericValue(points[index], key);
      if (value != null) return value;
    }
    return null;
  };
  const endLabelCandidates = endLabelRoom >= (compactChart ? numSize * 2.4 : 30) ? [
    ...(showIchimoku ? [
      { key: "ichi_tenkan", text: "전환", color: "var(--chart-ichi-tenkan)", cls: "ichi" },
      { key: "ichi_kijun", text: "기준", color: "var(--chart-ichi-kijun)", cls: "ichi" },
    ] : []),
    ...maSeries.map(series => ({ key: series.key, text: String(series.period), color: series.color })),
  ] : [];
  return { yTicks, currentPriceY, lastPointX, endLabelRoom, lastValueOf, endLabelCandidates };
}

// 기준선 예상경로와 현재가에 닿는 봉.
function priceChartKijunProjection(ctx) {
  const { points, showIchimoku, projection, futureCount, last, xFor, yFor, lastValueOf } = ctx;
  // 기준선 예상경로: 신고가가 안 나오고 가격이 지금에 머문다고 볼 때(서버 ichi_kijun_flat).
  // 기준선이 현재가에 닿는 첫 봉 = 시간 조정(횡보)으로 이격이 메워지는 대략의 시점.
  const kijunNow = lastValueOf("ichi_kijun");
  const kijunFlat = showIchimoku && futureCount
    ? projection.slice(0, futureCount).map(item => chartNumericValue(item, "ichi_kijun_flat"))
    : [];
  let kijunProjection = null;
  if (kijunNow != null && kijunFlat.length && kijunFlat.every(value => value != null)) {
    const lastIndex = points.length - 1;
    const steps = [{ x: xFor(lastIndex), y: yFor(kijunNow) },
      ...kijunFlat.map((value, step) => ({ x: xFor(lastIndex + step + 1), y: yFor(value) }))];
    const above = last >= kijunNow;
    const meetStep = kijunFlat.findIndex(value => (above ? value >= last : value <= last));
    kijunProjection = {
      d: steps.map((item, index) => index === 0
        ? `M${item.x.toFixed(2)},${item.y.toFixed(2)}`
        : `H${item.x.toFixed(2)} V${item.y.toFixed(2)}`).join(" "),
      meet: meetStep >= 0 ? {
        bars: meetStep + 1,
        x: xFor(lastIndex + meetStep + 1),
        y: yFor(kijunFlat[meetStep]),
        unit: { day: "거래일", week: "주", month: "개월" }[chartInterval] || "봉",
      } : null,
    };
  }
  return { kijunProjection };
}

// 선 끝 이름표 배치와 날짜 격자.
function priceChartEndLabelsAndGrid(ctx) {
  const { points, futureCount, compactChart, numSize, numBase, pad, plotH, slotCount, xFor, yFor, lastValueOf, endLabelCandidates } = ctx;
  const lineEndLabels = chartLineEndLabels(
    endLabelCandidates
      .map(item => ({ ...item, value: lastValueOf(item.key) }))
      .filter(item => item.value != null)
      .map(item => ({ ...item, y: yFor(item.value) + (compactChart ? numBase : 3.5) })),
    compactChart ? numSize * 1.05 : 11, pad.top + 9, pad.top + plotH - 3,
  );
  const vGrid = indexedChartVerticalGrid(points, xFor, chartRange);
  // 날짜 라벨은 플롯 폭에 8개 안팎 — 신규 상장으로 봉이 왼쪽 일부만 차지하면 그 비율만큼 줄인다(겹침 방지).
  const usedSlotShare = (points.length + futureCount) / slotCount;
  const labelEvery = Math.max(1, Math.ceil(vGrid.ticks.length / Math.max(1, 8 * usedSlotShare)));
  return { lineEndLabels, vGrid, labelEvery };
}

// 매수·매도 마커와 툴팁 문구.
function priceChartTradeMarkers(ctx) {
  const { payload, points, chartTransactions, xFor, yFor } = ctx;
  const markers = chartTransactions.map((tx, index) => {
    const pointIndex = tx.pointIndex ?? nearestPointIndex(points, tx.date);
    const x = xFor(pointIndex);
    const y = yFor(tx.price);
    const isBuy = tx.side === "BUY";
    const sideText = isBuy ? "매수" : "매도";
    const qtyText = `${tradeQtyText(tx.qty, payload.ticker)}주`;
    const priceText = chartMoney(tx.price, tx.currency || payload.currency, payload.ticker);
    // 주·월 봉에서 여러 건을 묶은 마커는 기간·건수·평균가를 보인다. 한 건이면 일 단위와 같은 문구.
    const grouped = (tx.count || 1) > 1;
    const dateText = grouped && tx.firstDate !== tx.date
      ? `${chartFullDateLabel(tx.firstDate)}~${chartFullDateLabel(tx.date).slice(5)}`
      : chartFullDateLabel(tx.date);
    return {
      ...tx,
      key: `${tx.date}-${tx.side}-${index}`,
      label: isBuy ? "B" : "S",
      cls: isBuy ? "buy" : "sell",
      x,
      y,
      tooltip: grouped
        ? `${dateText} · ${sideText} ${tx.count}건 ${qtyText} · 평균 ${priceText} · ${tx.account || "-"}`
        : `${dateText} · ${sideText} ${qtyText} · ${priceText} · ${tx.account || tx.member || "-"}`,
    };
  });
  return { markers };
}

// 표시 구간 고점·저점 표시.
function priceChartExtremes(ctx) {
  const { payload, points, values, compactChart, width, numSize, pad, plotW, plotH, xFor, yFor, lastPointX, lineEndLabels } = ctx;
  const extremes = (chartType === "candle" ? chartCandleExtremes(points) : chartExtremes(values)).map(item => {
    const x = xFor(item.index);
    const y = yFor(item.value);
    const text = `${item.label} ${chartMoney(item.value, payload.currency, payload.ticker)}`;
    // 좁은 화면은 글자 폭으로 판단 — 선 끝 이름표가 있으면 마지막 봉을 넘지 않게
    const leftSide = compactChart
      ? x + 10 + chartNumTextWidth(text, numSize) > (lineEndLabels.length ? lastPointX : pad.left + plotW)
      : x > width - 180;
    const below = compactChart ? 14 + numSize * .8 : 24;
    const tooHigh = y < pad.top + below;
    const tooLow = y > pad.top + plotH - (compactChart ? below + 4 : 20);
    const labelY = item.kind === "high"
      ? (tooHigh ? y + below : y - 12)
      : (tooLow ? y - 12 : y + below);
    return {
      ...item,
      x,
      y,
      labelX: leftSide ? x - 10 : x + 10,
      labelY,
      anchor: leftSide ? "end" : "start",
      text,
    };
  });
  return { extremes };
}

// 'N거래일 뒤' 글자 자리(좁은 화면은 다른 라벨을 피한다).
function priceChartKijunMeetText(ctx) {
  const { compactChart, numSize, pad, plotW, plotH, lastPointX, kijunProjection, extremes, lineEndLabels } = ctx;
  // 기준선이 현재가에 닿는 봉의 'N거래일 뒤' — 좁은 화면은 글자가 커서 다른 라벨과 겹치면 위아래 빈 높이로 옮긴다.
  const meet = kijunProjection?.meet;
  let meetTextX = meet?.x;
  let meetTextY = meet ? meet.y - (compactChart ? 12 : 7) : 0;
  if (compactChart && meet) {
    const textWidth = (text, size = numSize) => chartNumTextWidth(text, size);
    const halfWidth = textWidth(`${meet.bars}${meet.unit} 뒤`, numSize * .82) / 2;
    meetTextX = Math.min(meet.x, pad.left + plotW - halfWidth - 2);
    const taken = [
      ...lineEndLabels.map(item => ({ y: item.y, left: lastPointX + 10, right: lastPointX + 10 + textWidth(item.text) })),
      ...extremes.map(item => ({
        y: item.labelY,
        left: item.anchor === "end" ? item.labelX - textWidth(item.text) : item.labelX,
        right: item.anchor === "end" ? item.labelX : item.labelX + textWidth(item.text),
      })),
    ].filter(item => item.left < meetTextX + halfWidth + 4 && item.right > meetTextX - halfWidth - 4);
    const free = y => y > pad.top + numSize && y < pad.top + plotH - 3 && taken.every(item => Math.abs(item.y - y) >= numSize);
    const base = meetTextY;
    for (let step = 0; step <= 16 && !free(meetTextY); step += 1) {
      const next = [-1, 1].map(sign => base + sign * step * numSize * .5).find(free);
      if (next != null) meetTextY = next;
    }
  }
  return { meetTextX, meetTextY };
}

function priceChartSvg(ctx) {
  const { payload, points, futureCount, compactChart, width, height, last, overlayMetrics, extremeRadius, tradeMarkerRadius, numSize, numBase, axisText, currentPriceLabel, pad, axisX, plotW, rsiH, plotH, rsiTop, rsiBottom, xFor, yFor, candleMarkup, line, area, bbUpperPaths, maSeries, bbMidPaths, bbLowerPaths, bbFillAreas, ichiTenkanPaths, ichiKijunPaths, ichiSpanAPaths, ichiSpanBPaths, ichiCloudAreas, rsiLine, rsiOverboughtAreas, rsiOversoldAreas, rsiGuides, latestRsi, currentRsiY, yTicks, currentPriceY, lastPointX, endLabelRoom, kijunProjection, lineEndLabels, vGrid, labelEvery, markers, extremes, meetTextX, meetTextY } = ctx;
  return `
    <svg class="line-chart single-price-chart ${chartType === "candle" ? "candle-chart" : "price-line-chart"}"${compactChart ? ` style="--chart-num-size:${numSize}px"` : ""} viewBox="0 0 ${width} ${height}" role="img" aria-label="${esc(payload.name)} ${chartType === "candle" ? "캔들" : "종가"} 및 RSI 차트">
      <defs>
        <pattern id="ichiBullHatch" width="5" height="5" patternUnits="userSpaceOnUse"><path d="M2.5,0 V5" stroke="var(--up)" stroke-width="1" opacity=".4"/></pattern>
        <pattern id="ichiBearHatch" width="5" height="5" patternUnits="userSpaceOnUse"><path d="M2.5,0 V5" stroke="var(--down)" stroke-width="1" opacity=".4"/></pattern>
        <linearGradient id="chartFill" x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stop-color="var(--chart-price)" stop-opacity=".18"></stop>
          <stop offset="72%" stop-color="var(--chart-price)" stop-opacity=".045"></stop>
          <stop offset="100%" stop-color="var(--chart-price)" stop-opacity="0"></stop>
        </linearGradient>
        <clipPath id="chartPlotClip">
          <rect x="${pad.left}" y="${pad.top}" width="${plotW}" height="${plotH}"></rect>
        </clipPath>
        <clipPath id="chartRsiClip">
          <rect x="${pad.left}" y="${rsiTop}" width="${plotW}" height="${rsiH}"></rect>
        </clipPath>
      </defs>
      <rect class="chart-bg" x="0" y="0" width="${width}" height="${height}"></rect>
      <rect class="chart-plot-border" x="${pad.left}" y="${pad.top}" width="${plotW}" height="${plotH}"></rect>
      <rect class="chart-rsi-border" x="${pad.left}" y="${rsiTop}" width="${plotW}" height="${rsiH}"></rect>
      ${futureCount && (!compactChart || endLabelRoom >= chartNumTextWidth("선행 26봉", numSize)) ? `<text class="chart-x-label" x="${xFor(points.length - 1 + futureCount / 2).toFixed(2)}" y="${pad.top + (compactChart ? numSize : 14)}" text-anchor="middle">선행 26봉</text>` : ""}
      ${yTicks.map(tick => `
        <line class="chart-grid" x1="${pad.left}" x2="${pad.left + plotW}" y1="${tick.y.toFixed(2)}" y2="${tick.y.toFixed(2)}"></line>
        ${compactChart && Math.abs(tick.y - currentPriceY) < numSize ? "" : `<text class="chart-y-label" x="${axisX}" y="${(tick.y + numBase).toFixed(2)}">${esc(axisText(tick.value))}</text>`}
      `).join("")}
      ${vGrid.ticks.map(tick => `
        <line class="chart-grid perf-vgrid" x1="${tick.x.toFixed(2)}" x2="${tick.x.toFixed(2)}" y1="${pad.top}" y2="${(pad.top + plotH).toFixed(2)}"></line>
        <line class="chart-grid perf-vgrid" x1="${tick.x.toFixed(2)}" x2="${tick.x.toFixed(2)}" y1="${rsiTop}" y2="${rsiBottom}"></line>
      `).join("")}
      ${chartXLabelsMarkup(vGrid.ticks.filter((tick, index) => index % labelEvery === 0)
        .map(tick => ({ x: tick.x, text: perfGridLabel(tick.time, vGrid.unit) })),
        { left: pad.left, right: pad.left + plotW, y: height - 6, numSize })}
      ${chartType === "line" ? `<path class="chart-area" d="${area}"></path>` : ""}
      <g class="chart-price-overlays" clip-path="url(#chartPlotClip)">
        ${ichiCloudAreas.map(item => `<path class="chart-ichi-cloud ${item.bullish ? "bullish" : "bearish"}" d="${item.d}"></path>`).join("")}
        ${ichiSpanAPaths.map(path => `<path class="chart-ichi-line span-a" d="${path}"></path>`).join("")}
        ${ichiSpanBPaths.map(path => `<path class="chart-ichi-line span-b" d="${path}"></path>`).join("")}
        ${ichiTenkanPaths.map(path => `<path class="chart-ichi-line tenkan" d="${path}"></path>`).join("")}
        ${ichiKijunPaths.map(path => `<path class="chart-ichi-line kijun" d="${path}"></path>`).join("")}
        ${kijunProjection ? `<path class="chart-ichi-line kijun-projection" d="${kijunProjection.d}"><title>기준선 예상경로 — 신고가가 안 나오고 가격이 지금에 머문다고 볼 때</title></path>` : ""}
        ${bbFillAreas.map(path => `<path class="chart-bb-fill" d="${path}"></path>`).join("")}
        ${bbUpperPaths.map(path => `<path class="chart-bb-line outer" d="${path}"></path>`).join("")}
        ${bbMidPaths.map(path => `<path class="chart-bb-line mid" d="${path}"></path>`).join("")}
        ${bbLowerPaths.map(path => `<path class="chart-bb-line outer" d="${path}"></path>`).join("")}
      </g>
      ${chartType === "candle"
        ? `<g class="chart-candles" clip-path="url(#chartPlotClip)">${candleMarkup}</g>`
        : `<path class="chart-line" d="${line}"></path>`}
      <g class="chart-moving-averages" clip-path="url(#chartPlotClip)">
        ${maSeries.map(series => series.paths.map(path => `<path class="chart-ma-line ma-${series.period}" style="stroke:${series.color}" data-ma-period="${series.period}" d="${path}"></path>`).join("")).join("")}
      </g>
      ${kijunProjection?.meet ? `
        <g class="chart-kijun-meet">
          <title>가격이 지금에 머물면 기준선이 ${kijunProjection.meet.bars}${kijunProjection.meet.unit} 뒤 현재가에 닿습니다(시간 조정 완료 추정)</title>
          <circle cx="${kijunProjection.meet.x.toFixed(2)}" cy="${kijunProjection.meet.y.toFixed(2)}" r="${compactChart ? 5 : 3}"></circle>
          <text x="${meetTextX.toFixed(2)}" y="${meetTextY.toFixed(2)}" text-anchor="middle">${kijunProjection.meet.bars}${esc(kijunProjection.meet.unit)} 뒤</text>
        </g>` : ""}
      ${lineEndLabels.map(item => `<text class="chart-line-end-label${item.cls ? ` ${item.cls}` : ""}" x="${(lastPointX + (compactChart ? 10 : 7)).toFixed(2)}" y="${item.y.toFixed(2)}" style="fill:${item.color}">${esc(item.text)}</text>`).join("")}
      <line class="chart-current-price-tick" x1="${(pad.left + plotW).toFixed(2)}" x2="${(width - 8).toFixed(2)}" y1="${currentPriceY.toFixed(2)}" y2="${currentPriceY.toFixed(2)}"></line>
      <text class="chart-current-price-label" x="${axisX}" y="${(currentPriceY + numBase).toFixed(2)}">${esc(currentPriceLabel)}</text>
      <g class="chart-rsi-series" clip-path="url(#chartRsiClip)">
        ${rsiOverboughtAreas.map(path => `<path class="chart-rsi-zone overbought" d="${path}"></path>`).join("")}
        ${rsiOversoldAreas.map(path => `<path class="chart-rsi-zone oversold" d="${path}"></path>`).join("")}
      </g>
      ${rsiGuides.map(guide => `
        <line class="chart-rsi-guide ${guide.boundary ? "boundary" : `level-${guide.value}`}" x1="${pad.left}" x2="${pad.left + plotW}" y1="${guide.y.toFixed(2)}" y2="${guide.y.toFixed(2)}"></line>
        ${guide.label && !(currentRsiY != null && Math.abs(guide.y - currentRsiY) < (compactChart ? numSize : 9)) ? `<text class="chart-rsi-axis" x="${axisX}" y="${(guide.y + numBase).toFixed(2)}">${guide.value}</text>` : ""}
      `).join("")}
      <text class="chart-rsi-title" x="${pad.left + 7}" y="${rsiTop + (compactChart ? numSize : 14)}">RSI (14)</text>
      <g class="chart-rsi-line-series" clip-path="url(#chartRsiClip)">
        ${rsiLine ? `<path class="chart-rsi-line" d="${rsiLine}"></path>` : ""}
      </g>
      ${currentRsiY != null ? `
        <line class="chart-rsi-current-tick" x1="${(pad.left + plotW).toFixed(2)}" x2="${(width - 8).toFixed(2)}" y1="${currentRsiY.toFixed(2)}" y2="${currentRsiY.toFixed(2)}"></line>
        <text class="chart-rsi-current-label" x="${axisX}" y="${(currentRsiY + numBase).toFixed(2)}">${Math.round(latestRsi)}</text>
      ` : ""}
      ${extremes.map(item => `
        <g class="chart-extreme ${item.kind}">
          <circle cx="${item.x.toFixed(2)}" cy="${item.y.toFixed(2)}" r="${extremeRadius}"></circle>
          <text x="${item.labelX.toFixed(2)}" y="${item.labelY.toFixed(2)}" text-anchor="${item.anchor}">${esc(item.text)}</text>
        </g>
      `).join("")}
      <g id="chartSelectionGroup" class="chart-selection hidden">
        <rect id="chartSelectionRect" class="chart-selection-range" x="0" y="${pad.top}" width="0" height="${plotH}"></rect>
        <line id="chartSelectionStartLine" class="chart-selection-line" x1="0" x2="0" y1="${pad.top}" y2="${rsiBottom}"></line>
        <line id="chartSelectionEndLine" class="chart-selection-line" x1="0" x2="0" y1="${pad.top}" y2="${rsiBottom}"></line>
      </g>
      <rect id="chartHoverLayer" class="chart-hover-layer" x="${pad.left}" y="${pad.top}" width="${plotW}" height="${rsiBottom - pad.top}"></rect>
      ${markers.map(marker => `
        <g class="trade-marker ${marker.cls}" data-x="${marker.x.toFixed(2)}" data-y="${marker.y.toFixed(2)}" data-tooltip="${esc(marker.tooltip)}" tabindex="0" role="img" aria-label="${esc(marker.tooltip)}">
          <circle cx="${marker.x.toFixed(2)}" cy="${marker.y.toFixed(2)}" r="${tradeMarkerRadius}"></circle>
          <text x="${marker.x.toFixed(2)}" y="${(marker.y + (compactChart ? 4.5 : 3)).toFixed(2)}" text-anchor="middle">${marker.label}</text>
        </g>
      `).join("")}
      ${(chartType === "line" || !chartPointHasCandle(points[points.length - 1]) || Math.abs(last - chartCandleClose(points[points.length - 1])) > 1e-9)
        ? `<circle class="chart-last-dot" cx="${xFor(points.length - 1).toFixed(2)}" cy="${yFor(last).toFixed(2)}" r="4"></circle>`
        : ""}
      ${renderDraggableChartMetricsOverlay(overlayMetrics, pad, plotW, plotH, numSize, extremes.find(item => item.kind === "high"))}
      <g id="chartHoverGroup" class="chart-hover hidden">
        <line id="chartHoverLine" class="chart-hover-line" x1="0" x2="0" y1="${pad.top}" y2="${rsiBottom}"></line>
        <line id="chartHoverHLine" class="chart-hover-line horizontal hidden" x1="${pad.left}" x2="${(pad.left + plotW).toFixed(2)}" y1="0" y2="0"></line>
        <g id="chartHoverAxis" class="chart-hover-axis hidden">
          <rect id="chartHoverAxisBox" class="chart-hover-axis-box" x="0" y="0" width="0" height="0" rx="3"></rect>
          <text id="chartHoverAxisText" class="chart-hover-axis-text" x="${axisX}" y="0"></text>
        </g>
        <circle id="chartHoverDot" class="chart-hover-dot" cx="0" cy="0" r="4"></circle>
        <circle id="chartHoverRsiDot" class="chart-hover-rsi-dot hidden" cx="0" cy="0" r="3.5"></circle>
        <rect id="chartTooltipBox" class="chart-tooltip-box" x="0" y="0" width="0" height="0" rx="6"></rect>
        <text id="chartTooltip" class="chart-tooltip" x="0" y="0">-</text>
      </g>
      <g id="chartSelectionSummary" class="chart-selection-summary hidden" aria-live="polite">
        <rect id="chartSelectionSummaryBox" class="chart-selection-summary-box" x="0" y="0" width="0" height="0" rx="6"></rect>
        <text id="chartSelectionSummaryText" class="chart-selection-summary-text" x="0" y="0" text-anchor="middle"><tspan id="chartSelectionSummaryChange" class="chart-selection-summary-change" x="0"></tspan><tspan id="chartSelectionSummaryRange" class="chart-selection-summary-range" x="0" dy="1.6em"></tspan></text>
      </g>
    </svg>
    ${renderChartCompareControls()}
  `;
}

// 이평선 토글의 안내 문구 — 렌더가 sync보다 뒤라 여기서도 환율 안내를 유지해야 한다(덮어쓰기 주의).
function syncChartMaToggleTitles(points, overlaysApply) {
  CHART_MOVING_AVERAGES.forEach(series => {
    const available = points.some(point => chartNumericValue(point, series.key) != null);
    const toggle = document.getElementById(`chartMa${series.period}Toggle`);
    if (toggle) {
      toggle.title = overlaysApply
        ? `${series.label} · ${series.period} 거래일 단순이동평균${available ? "" : " · 표시 구간의 데이터 부족"}`
        : "환율 차트에서는 사용하지 않습니다";
    }
  });
}

function renderLineChart(payload) {
  syncChartBottomControls(true);
  // 기간이 정해진 뒤 단위를 맞춘다 — 전체 기간이 10년 미만이면 월봉→주봉 등으로 자동 하향.
  if (!chartComparePayloads.length) normalizeChartRangeForPayloads([payload], false, "all");
  enforceChartInterval();
  syncChartIntervalControl();
  if (chartComparePayloads.length) {
    renderCompareLineChart(payload);
    return;
  }
  const ctx = { payload };
  Object.assign(ctx, priceChartSeries(ctx));
  const { points } = ctx;
  renderChartIdentity(payload);
  if (points.length < 2) {
    syncChartLogToggle(false);
    document.getElementById("chartMeta").textContent = `${points.length} points`;
    document.getElementById("chartCanvas").innerHTML = `<div class="chart-empty">차트 데이터 없음</div>${renderChartCompareControls()}`;
    renderChartRangeControls();
    bindChartCompareControls(payload);
    bindLineChartControls(payload);
    renderChartStats(payload);
    ensureChartStats(payload.ticker);
    return;
  }
  syncChartLogToggle(true);
  for (const part of [priceChartOverlayState, priceChartScale, priceChartLayout, priceChartCandleMarkup, priceChartRsiScale,
    priceChartPaths, priceChartRsiGuides, priceChartEndLabelSetup, priceChartKijunProjection, priceChartEndLabelsAndGrid,
    priceChartTradeMarkers, priceChartExtremes, priceChartKijunMeetText]) {
    Object.assign(ctx, part(ctx));
  }
  syncChartMaToggleTitles(points, ctx.overlaysApply);
  document.getElementById("chartCanvas").innerHTML = priceChartSvg(ctx);
  const { width, height, numSize, numBase, pad, plotW, plotH, rsiTop, rsiBottom, xStart, xSpan, xFor, dataTop, yFor, rsiYFor, valueForY, rsiValueForY } = ctx;
  renderChartRangeControls();
  bindChartInteractions(points, payload, { width, height, pad, plotW, plotH, xStart, xSpan, xFor, yFor, rsiYFor,
    dataTop, rsiTop, rsiBottom, valueForY, rsiValueForY, numSize, numBase });
  bindChartCompareControls(payload);
  bindLineChartControls(payload);
  bindChartMetricsOverlayDrag();
  renderChartStats(payload);
  ensureChartStats(payload.ticker);
  ensureChartQuote(payload.ticker);
}

// 파일 끝 로드 마커 — 파스 에러·태그 미닫힘 시 이 줄이 실행되지 않아 부트 검사에 걸린다
(window.__loaded = window.__loaded || new Set()).add("app-line-chart");
