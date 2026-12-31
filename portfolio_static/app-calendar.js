// 일정 팝업(2026-11-08 사용자 지시로 개편): 격자 폐기, 월별 목록 하나.
// 유형 = 실적·배당기준·배당지급·촉매(제목만)·공통을 각각 켜고 끈다. 종목 = 시장(미국·일본·한국·기타) × 종류(전체·개별·ETF) × 보유만.
// 촉매는 증류 리포트(company-events)의 일 단위 날짜 촉매를 서버가 /api/schedule에 실어 준다.
// 공통(2026-11-22)은 증류의 '공통' 묶음(대상 기업이 없는 거시·정책 촉매·FOMC) — 종목이 아니라 시장·종류·보유 필터를 타지 않고 칩으로만 켜고 끈다.
const scheduleStorage = {
  types: "portfolio.schedule.types",          // 예전 '켠 유형' 목록 — hiddenTypes로 옮겨 읽는다
  hiddenTypes: "portfolio.schedule.hiddenTypes",   // 끈 유형만 저장해서 새 유형은 처음부터 켜져 보인다
  markets: "portfolio.schedule.markets",
  kind: "portfolio.schedule.kind",
  heldOnly: "portfolio.schedule.heldOnly",
};

const SCHEDULE_TYPES = [
  { key: "earnings", label: "실적" },
  { key: "dividend_base", label: "배당기준" },
  { key: "dividend_pay", label: "배당지급" },
  { key: "catalyst", label: "촉매" },
  { key: "general", label: "공통" },
];
const SCHEDULE_MARKETS = ["us", "jp", "kr", "other"];

let schedulePayload = null;
let scheduleLoadInFlight = null;
let scheduleReturn = null;   // 일정에서 종목 차트로 넘어갈 때 연 화면(hash)·보던 달·스크롤 — 그 화면이나 목록으로 돌아오면 이 자리로 다시 연다
let scheduleMonth = new Date(new Date().getFullYear(), new Date().getMonth(), 1);

function scheduleStoredSet(key, allowed) {
  try {
    const saved = JSON.parse(storageGet(key) || "null");
    if (Array.isArray(saved)) return new Set(saved.filter(value => allowed.includes(value)));
  } catch { /* 저장값이 깨졌으면 기본값 */ }
  return new Set(allowed);
}

// 유형은 끈 것만 저장한다(2026-11-22) — 켠 목록을 저장하면 나중에 생긴 유형(공통)이 저장해 둔 사람에게 꺼진 채로 나온다.
// 예전 켠 목록(types)이 있으면 그때 있던 네 유형 중 빠진 것을 끈 것으로 옮긴다.
function scheduleHiddenTypes() {
  const keys = SCHEDULE_TYPES.map(type => type.key);
  try {
    const hidden = JSON.parse(storageGet(scheduleStorage.hiddenTypes) || "null");
    if (Array.isArray(hidden)) return new Set(hidden.filter(value => keys.includes(value)));
    const shown = JSON.parse(storageGet(scheduleStorage.types) || "null");
    if (Array.isArray(shown)) return new Set(["earnings", "dividend_base", "dividend_pay", "catalyst"].filter(key => !shown.includes(key)));
  } catch { /* 저장값이 깨졌으면 모두 켬 */ }
  return new Set();
}

const scheduleTypeVisible = (hidden => new Set(SCHEDULE_TYPES.map(type => type.key).filter(key => !hidden.has(key))))(scheduleHiddenTypes());
const scheduleMarketVisible = scheduleStoredSet(scheduleStorage.markets, SCHEDULE_MARKETS);
let scheduleKind = ["all", "stock", "etf"].includes(storageGet(scheduleStorage.kind)) ? storageGet(scheduleStorage.kind) : "all";
let scheduleHeldOnly = storageGet(scheduleStorage.heldOnly) === "1";

function scheduleMonthIndex(value) {
  return value.getFullYear() * 12 + value.getMonth();
}

function scheduleMonthKey(value) {
  return `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, "0")}`;
}

function scheduleMarket(ticker) {
  const symbol = String(ticker || "").toUpperCase();
  if (/\.(KS|KQ)$/.test(symbol)) return "kr";
  if (/\.T$/.test(symbol)) return "jp";
  return symbol.includes(".") ? "other" : "us";
}

function scheduleMarketCapUsd(info) {
  const marketCapUsd = toUsd(info.market_cap, info.market_cap_currency);
  return marketCapUsd != null && Number.isFinite(Number(marketCapUsd)) ? Number(marketCapUsd) : null;
}

const SCHEDULE_TYPE_ORDER = Object.fromEntries(SCHEDULE_TYPES.map((type, index) => [type.key, index]));

// 하루 안에서는 보유 종목 → 중요도 별이 많은 순 → 예전 순서(유형·시총·티커)(2026-12-24)
const SCHEDULE_IMPORTANCE_RANK = { 상: 3, 중: 2, 하: 1 };
function compareScheduleEvents(a, b) {
  return a.date.localeCompare(b.date)
    || Number(Boolean(b.owned)) - Number(Boolean(a.owned))
    || (SCHEDULE_IMPORTANCE_RANK[b.importance] || 0) - (SCHEDULE_IMPORTANCE_RANK[a.importance] || 0)
    || SCHEDULE_TYPE_ORDER[a.type] - SCHEDULE_TYPE_ORDER[b.type]
    || (b.marketCapUsd ?? -1) - (a.marketCapUsd ?? -1)
    || String(a.ticker || "").localeCompare(String(b.ticker || ""));
}

function normalizedScheduleEvents(payload = schedulePayload) {
  if (!payload) return [];
  const today = String(payload.today || todayLocal()).slice(0, 10);
  // 종목 정보(이름·종류·시총·보유·로고)는 응답의 tickers에 한 번만 온다(2026-12-27) — 행의 ticker로 찾아 붙인다.
  const tickers = payload.tickers || {};
  const base = row => {
    const info = tickers[row.ticker] || {};
    return {
      ticker: row.ticker,
      name: info.name || row.ticker,
      kind: info.kind === "etf" ? "etf" : "stock",
      market: scheduleMarket(row.ticker),
      owned: Boolean(info.owned),
      logo: info.logo,
      marketCapUsd: scheduleMarketCapUsd(info),
    };
  };
  const events = [];
  for (const row of payload.earnings || []) {
    events.push({ ...base(row), type: "earnings", date: String(row.earnings_date || "").slice(0, 10), estimated: false });
  }
  for (const row of payload.dividends || []) {
    const money = { amount: row.amount, currency: row.currency };
    if (row.base_date) {
      events.push({ ...base(row), ...money, type: "dividend_base", date: row.base_date, estimated: Boolean(row.base_estimated), baseKind: row.base_kind });
    }
    const pay = row.pay_date || row.date;
    if (pay) events.push({ ...base(row), ...money, type: "dividend_pay", date: String(pay).slice(0, 10), estimated: Boolean(row.estimated) });
  }
  for (const row of payload.catalysts || []) {
    events.push({ ...base(row), type: "catalyst", date: String(row.date || "").slice(0, 10), title: row.title || "", importance: row.importance, estimated: false });
  }
  for (const row of payload.general || []) {
    events.push({ type: "general", ticker: "", name: row.cluster || "공통", market: null, owned: false, marketCapUsd: null,
      date: String(row.date || "").slice(0, 10), title: row.title || "", importance: row.importance, estimated: false });
  }
  return events
    .filter(event => /^\d{4}-\d{2}-\d{2}$/.test(event.date))
    .map(event => ({ ...event, past: event.date < today }))
    .sort(compareScheduleEvents);
}

// 중요도(상·중·하, 2026-12-13)는 증류가 촉매·공통 일정에만 매긴다 — 실적·배당 일정은 이 필터를 타지 않는다
// (유형 칩으로 켜고 끈다). 받은 촉매·공통에 등급이 하나도 없으면 필터를 감추고 거르지 않는다.
function scheduleImportanceGraded(payload = schedulePayload) {
  return [...(payload?.catalysts || []), ...(payload?.general || [])].some(eventImportanceOf);
}

function scheduleEventVisible(event, graded = scheduleImportanceGraded()) {
  if ((event.type === "catalyst" || event.type === "general") && !eventImportancePasses(event, graded)) return false;
  if (event.type === "general") return scheduleTypeVisible.has("general");
  return scheduleTypeVisible.has(event.type)
    && scheduleMarketVisible.has(event.market)
    && (scheduleKind === "all" || event.kind === scheduleKind)
    && (!scheduleHeldOnly || event.owned);
}

let scheduleGradedNow = false;   // 지금 그리는 사본에 등급이 있는가 — visibleScheduleEvents가 갱신
function visibleScheduleEvents() {
  const monthKey = scheduleMonthKey(scheduleMonth);
  const graded = scheduleGradedNow = scheduleImportanceGraded();
  return normalizedScheduleEvents().filter(event => event.date.startsWith(monthKey) && scheduleEventVisible(event, graded));
}

function scheduleEventDetail(event) {
  // 등급이 있는 사본이면 등급 없는 행에도 별 자리를 비워 제목 시작 위치를 맞춘다
  if (event.type === "catalyst" || event.type === "general") return `${eventImportanceChipMarkup(event, scheduleGradedNow)}<span class="schedule-row-title">${esc(event.title)}</span>`;
  if (event.type === "earnings") return event.past ? "발표" : "발표 예정";
  // 주당 배당금은 가격이 아니다 — 소수 첫째 자리로 자르면 $0.26이 $0.3이 된다(2026-11-30 가격 자릿수 변경 때 분리).
  const amount = event.amount == null ? "금액 미정" : `주당 ${dividendMoneyText(event.amount, event.currency)}`;
  if (event.type === "dividend_base") return `${event.baseKind === "ex" ? "배당락" : "기준일"} · ${amount}`;
  return `${event.past ? "지급" : "지급 예정"} · ${amount}`;
}

// 같은 날 같은 제목의 촉매가 기업마다 한 줄씩 되풀이되지 않게 관련 종목을 한 줄에 묶는다(2026-12-31).
// 실적·배당은 종목마다 다른 일정이라 묶지 않는다. 자리는 그날 순서에서 가장 앞선 종목의 자리, 별은 가장 높은 등급.
function groupScheduleCatalysts(events) {
  const groups = new Map();
  const out = [];
  for (const event of events) {
    const key = event.type === "catalyst" && event.title ? `${event.date}\n${event.title.trim()}` : "";
    const found = key && groups.get(key);
    if (found) {
      if (!found.members.some(member => member.ticker === event.ticker)) found.members.push(event);
      if ((SCHEDULE_IMPORTANCE_RANK[event.importance] || 0) > (SCHEDULE_IMPORTANCE_RANK[found.importance] || 0)) found.importance = event.importance;
      continue;
    }
    const item = key ? { ...event, members: [event] } : event;
    if (key) groups.set(key, item);
    out.push(item);
  }
  return out;
}

function scheduleGroupMarkup(event) {
  return `<div class="schedule-row catalyst grouped">
    <span class="schedule-row-names">${event.members.map(member => `<button class="schedule-member" type="button" data-chart-ticker="${esc(member.ticker)}" title="${esc(`${member.name} (${member.ticker})${member.owned ? " · 보유" : ""}`)}">
      <span class="schedule-row-logo">${logoMarkup(member)}</span><strong>${esc(member.name)}</strong></button>`).join("")}</span>
    <span class="schedule-row-type">촉매</span>
    <span class="schedule-row-detail">${scheduleEventDetail(event)}</span>
    ${event.members.some(member => member.owned) ? '<span class="schedule-row-owned">보유</span>' : "<span></span>"}
  </div>`;
}

function scheduleRowMarkup(event) {
  if (event.members?.length > 1) return scheduleGroupMarkup(event);
  const typeLabel = SCHEDULE_TYPES.find(type => type.key === event.type)?.label || "";
  if (event.type === "general") {
    // 종목이 없어 차트로 가지 않는다 — 버튼이 아니라 줄. 이름 칸은 출처 장(미국·금융·자본시장 등)
    return `<div class="schedule-row general" title="${esc(`${typeLabel} · ${event.name}`)}">
    <span class="schedule-row-logo" aria-hidden="true"></span>
    <span class="schedule-row-name"><strong>${esc(event.name)}</strong></span>
    <span class="schedule-row-type">${typeLabel}</span>
    <span class="schedule-row-detail">${scheduleEventDetail(event)}</span>
    <span></span>
  </div>`;
  }
  const label = event.market === "kr" ? event.name : event.ticker;
  const title = `${typeLabel} · ${event.name} (${event.ticker})${event.estimated ? " · 예상일" : ""}`;
  return `<button class="schedule-row ${event.type.replace("_", "-")}${event.estimated ? " estimated" : ""}" type="button"
      data-chart-ticker="${esc(event.ticker)}" title="${esc(title)}">
    <span class="schedule-row-logo">${logoMarkup(event)}</span>
    <span class="schedule-row-name"><strong>${esc(event.name)}</strong>${label !== event.name ? `<small>${esc(label)}</small>` : ""}</span>
    <span class="schedule-row-type">${typeLabel}</span>
    <span class="schedule-row-detail">${scheduleEventDetail(event)}</span>
    ${event.owned ? '<span class="schedule-row-owned">보유</span>' : "<span></span>"}
  </button>`;
}

function renderScheduleList(events, today) {
  if (!events.length) return `<div class="schedule-empty">선택한 조건의 일정이 없습니다.</div>`;
  const grouped = new Map();
  for (const event of events) {
    if (!grouped.has(event.date)) grouped.set(event.date, []);
    grouped.get(event.date).push(event);
  }
  return `<div class="schedule-list">${[...grouped].map(([dateText, rows]) => {
    const date = localDateFromIso(dateText);
    const weekday = date?.getDay();
    const weekdayLabel = date?.toLocaleDateString("ko-KR", { weekday: "short" }) || "";
    const classes = ["schedule-day",
      dateText < today ? "past" : "",
      dateText === today ? "today" : "",
      weekday === 0 ? "sunday" : weekday === 6 ? "saturday" : ""].filter(Boolean).join(" ");
    return `<section class="${classes}" data-schedule-date="${dateText}">
      <div class="schedule-day-head"><strong>${Number(dateText.slice(8, 10))}</strong><span>${weekdayLabel}</span>${dateText === today ? "<em>오늘</em>" : ""}</div>
      <div class="schedule-day-rows">${rows.map(scheduleRowMarkup).join("")}</div>
    </section>`;
  }).join("")}</div>`;
}

function syncScheduleControls(events) {
  document.getElementById("scheduleMonthLabel").textContent = `${scheduleMonth.getFullYear()}년 ${scheduleMonth.getMonth() + 1}월`;
  // 달 전체 건수와 오늘 건수를 나눠 보인다 — 오늘은 이번 달을 볼 때만
  const today = String(schedulePayload?.today || todayLocal()).slice(0, 10);
  const todayCount = events.filter(event => event.date === today).length;
  document.getElementById("scheduleCount").innerHTML = `<span>${scheduleMonth.getMonth() + 1}월 전체 ${events.length}건</span>`
    + (scheduleMonthKey(scheduleMonth) === today.slice(0, 7) ? `<strong>오늘 ${todayCount}건</strong>` : "");
  const press = (button, active) => {
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  };
  document.querySelectorAll("[data-schedule-type]").forEach(button => press(button, scheduleTypeVisible.has(button.dataset.scheduleType)));
  document.querySelectorAll("[data-schedule-market]").forEach(button => press(button, scheduleMarketVisible.has(button.dataset.scheduleMarket)));
  document.querySelectorAll("[data-schedule-kind]").forEach(button => press(button, button.dataset.scheduleKind === scheduleKind));
  document.querySelectorAll("[data-schedule-held]").forEach(button => press(button, scheduleHeldOnly));
  document.querySelectorAll("#scheduleImportanceFilter [data-event-importance]").forEach(button =>
    press(button, eventImportanceVisible.has(button.dataset.eventImportance)));
  document.getElementById("scheduleImportanceFilter")?.classList.toggle("hidden", !scheduleImportanceGraded());
  const minDate = localDateFromIso(schedulePayload?.start);
  const maxDate = localDateFromIso(schedulePayload?.end);
  const currentIndex = scheduleMonthIndex(scheduleMonth);
  document.getElementById("schedulePrev").disabled = Boolean(minDate && currentIndex <= scheduleMonthIndex(minDate));
  document.getElementById("scheduleNext").disabled = Boolean(maxDate && currentIndex >= scheduleMonthIndex(maxDate));
}

// 지금 목록 맨 위에 걸쳐 보이는 날짜와, 그 날짜 칸이 목록 위 끝에서 떨어진 거리(위로 넘어갔으면 음수)
function scheduleTopAnchor(body) {
  const top = body.getBoundingClientRect().top;
  const section = [...body.querySelectorAll("[data-schedule-date]")].find(item => item.getBoundingClientRect().bottom > top + 1);
  return section ? { date: section.dataset.scheduleDate, offset: section.getBoundingClientRect().top - top } : null;
}

// keepPosition(2026-12-13 사용자 지시): 조건(유형·시장·종류·보유·중요도)을 바꿔도 보던 날짜에 머문다 — 예전엔
// 다시 그릴 때마다 그 달 첫 날로 올라갔다. 보던 날짜가 조건에서 빠지면 그다음 날짜(없으면 마지막 날짜)로 간다.
function renderSchedule({ scrollToToday = false, keepPosition = false } = {}) {
  const body = document.getElementById("scheduleBody");
  if (!body) return;
  if (!schedulePayload) {
    body.innerHTML = '<div class="schedule-loading"><span class="skeleton-bar"></span><span class="skeleton-bar"></span><span class="skeleton-bar"></span></div>';
    return;
  }
  const today = String(schedulePayload.today || todayLocal()).slice(0, 10);
  const anchor = keepPosition ? scheduleTopAnchor(body) : null;
  const events = groupScheduleCatalysts(visibleScheduleEvents());
  syncScheduleControls(events);
  body.innerHTML = renderScheduleList(events, today);
  body.scrollTop = 0;
  const sections = [...body.querySelectorAll("[data-schedule-date]")];
  const scrollToSection = (section, offset = 0) => {
    body.scrollTop += section.getBoundingClientRect().top - body.getBoundingClientRect().top - offset;
  };
  if (anchor && sections.length) {
    const target = sections.find(section => section.dataset.scheduleDate >= anchor.date) || sections[sections.length - 1];
    // 같은 날짜가 남아 있으면 그 칸 안에서 보던 위치까지 되살린다
    scrollToSection(target, target.dataset.scheduleDate === anchor.date ? anchor.offset : 0);
    return;
  }
  // 이번 달을 열면 오늘(없으면 다음 일정)로 스크롤 — 지난 날은 위로 올려 보면 된다
  if (scrollToToday) {
    const target = sections.find(section => section.dataset.scheduleDate >= today);
    if (target) scrollToSection(target);
  }
}

function moveScheduleMonth(offset) {
  scheduleMonth = offset == null
    ? new Date(new Date().getFullYear(), new Date().getMonth(), 1)
    : new Date(scheduleMonth.getFullYear(), scheduleMonth.getMonth() + offset, 1);
  renderSchedule({ scrollToToday: scheduleMonthKey(scheduleMonth) === scheduleMonthKey(new Date()) });
}

async function openScheduleModal() {
  const modal = document.getElementById("scheduleModal");
  if (!modal) return;
  scheduleMonth = new Date(new Date().getFullYear(), new Date().getMonth(), 1);
  schedulePayload = null;
  renderSchedule();
  modal.showModal();
  if (!scheduleLoadInFlight) scheduleLoadInFlight = apiFetchSchedule();
  try {
    schedulePayload = await scheduleLoadInFlight;
    renderSchedule({ scrollToToday: true });
  } catch (error) {
    const body = document.getElementById("scheduleBody");
    if (body) body.innerHTML = `<div class="schedule-empty error">${esc(error.message || "일정을 불러오지 못했습니다.")}</div>`;
  } finally {
    scheduleLoadInFlight = null;
  }
}

// 차트에서 돌아왔을 때: 받아 둔 일정으로 보던 달·스크롤 위치를 그대로 되살린다.
function reopenScheduleModal(saved) {
  const modal = document.getElementById("scheduleModal");
  if (!modal || modal.open || !schedulePayload) return;
  scheduleMonth = saved.month;
  modal.showModal();
  renderSchedule();
  document.getElementById("scheduleBody").scrollTop = saved.scrollTop;
}

function toggleScheduleSetValue(set, value, storageKey) {
  if (set.has(value)) set.delete(value); else set.add(value);
  storageSet(storageKey, JSON.stringify([...set]));
  renderSchedule({ keepPosition: true });
}

function toggleScheduleType(value) {
  if (scheduleTypeVisible.has(value)) scheduleTypeVisible.delete(value); else scheduleTypeVisible.add(value);
  storageSet(scheduleStorage.hiddenTypes, JSON.stringify(SCHEDULE_TYPES.map(type => type.key).filter(key => !scheduleTypeVisible.has(key))));
  renderSchedule({ keepPosition: true });
}

function initScheduleModal() {
  const modal = document.getElementById("scheduleModal");
  if (!modal) return;
  document.getElementById("scheduleOpen")?.addEventListener("click", openScheduleModal);
  document.getElementById("scheduleClose")?.addEventListener("click", () => modal.close());
  document.getElementById("schedulePrev")?.addEventListener("click", () => moveScheduleMonth(-1));
  document.getElementById("scheduleNext")?.addEventListener("click", () => moveScheduleMonth(1));
  document.getElementById("scheduleToday")?.addEventListener("click", () => moveScheduleMonth(null));
  document.querySelectorAll("[data-schedule-type]").forEach(button => button.addEventListener("click", () =>
    toggleScheduleType(button.dataset.scheduleType)));
  document.querySelectorAll("[data-schedule-market]").forEach(button => button.addEventListener("click", () =>
    toggleScheduleSetValue(scheduleMarketVisible, button.dataset.scheduleMarket, scheduleStorage.markets)));
  document.querySelectorAll("[data-schedule-kind]").forEach(button => button.addEventListener("click", () => {
    scheduleKind = button.dataset.scheduleKind;
    storageSet(scheduleStorage.kind, scheduleKind);
    renderSchedule({ keepPosition: true });
  }));
  document.querySelectorAll("[data-schedule-held]").forEach(button => button.addEventListener("click", () => {
    scheduleHeldOnly = !scheduleHeldOnly;
    storageSet(scheduleStorage.heldOnly, scheduleHeldOnly ? "1" : "0");
    renderSchedule({ keepPosition: true });
  }));
  document.querySelectorAll("#scheduleImportanceFilter [data-event-importance]").forEach(button => button.addEventListener("click", () => {
    toggleEventImportance(button.dataset.eventImportance);
    renderSchedule({ keepPosition: true });
  }));
  document.getElementById("scheduleBody")?.addEventListener("click", event => {
    const ticker = event.target.closest?.("[data-chart-ticker]")?.dataset.chartTicker;
    if (!ticker) return;
    const saved = { hash: location.hash, month: scheduleMonth, scrollTop: document.getElementById("scheduleBody").scrollTop };
    modal.close();
    history.pushState(null, "", chartHref(ticker));
    openChart(ticker);
    scheduleReturn = saved;
  });
  modal.addEventListener("click", event => {
    if (event.target === modal) modal.close();
  });
}

(window.__loaded = window.__loaded || new Set()).add("app-calendar");
