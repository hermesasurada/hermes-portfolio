// 촉매·일정 팝업(2026-11-08, 지식증류 연동): 상단 툴바 버튼 → 증류 리포트의 기업별 촉매·일정.
// 데이터는 증류가 만드는 company-events.latest.json뿐이다. 버튼은 차트 응답의 company_events 요약을 따른다.
// 표시는 날짜·상태·제목·확인조건까지만(출처·근거·가설·추정 라벨은 넣지 않는다, 2026-11-08 사용자 지시).
let companyEventsRequest = 0;
let companyEventsData = null;   // 열려 있는 팝업의 응답 — 중요도 필터를 바꾸면 다시 그린다

// ── 일정 중요도 상·중·하(2026-12-13 사용자 지시, 증류 event_importance 단계가 매긴다) ──────────────
// 일정 팝업(촉매·공통)과 이 팝업이 같은 필터 하나를 쓴다. 셋 다 켜면 거르지 않아 등급 없는 일정도 보이고,
// 일부만 켜면 그 등급만 남는다(등급 없는 일정은 숨김) — 8768 리포트 표와 같은 동작. 끈 것만 이 브라우저에 저장.
// 보이는 일정에 등급이 하나도 없으면(옛 사본·판정 끝난 일정뿐) 필터를 감추고 거르지도 않는다.
// 표시는 별 개수(같은 날 사용자 지시 '별 1개~3개'): 상 ★★★ · 중 ★★ · 하 ★. 값은 그대로 상·중·하이고 설명·낭독 글자에 남긴다.
// 찐관심 별(--favorite 호박색)과 헷갈리지 않게 본문색을 쓰고, 두 팝업 어디에도 찐관심 별과 같은 줄에 놓이지 않는다.
const EVENT_IMPORTANCE = ["상", "중", "하"];
const EVENT_IMPORTANCE_STARS = { 상: "★★★", 중: "★★", 하: "★" };
const eventImportanceStorageKey = "portfolio.events.importanceHidden";
const eventImportanceVisible = (() => {
  try {
    const hidden = JSON.parse(storageGet(eventImportanceStorageKey) || "null");
    if (Array.isArray(hidden)) return new Set(EVENT_IMPORTANCE.filter(grade => !hidden.includes(grade)));
  } catch { /* 저장값이 깨졌으면 모두 켬 */ }
  return new Set(EVENT_IMPORTANCE);
})();

function eventImportanceOf(event) {
  return EVENT_IMPORTANCE.includes(event?.importance) ? event.importance : "";
}
function eventImportanceFiltering() {
  return eventImportanceVisible.size < EVENT_IMPORTANCE.length;
}
// graded = 지금 보는 목록에 등급 있는 일정이 하나라도 있는가(없으면 필터를 적용하지 않는다)
function eventImportancePasses(event, graded = true) {
  if (!graded || !eventImportanceFiltering()) return true;
  return eventImportanceVisible.has(eventImportanceOf(event));
}
// placeholder: 등급 없는 일정에도 같은 폭의 빈 자리를 둬 제목 시작 위치를 맞춘다(일정 팝업 목록용)
function eventImportanceChipMarkup(event, placeholder = false) {
  const grade = eventImportanceOf(event);
  if (!grade) return placeholder ? `<span class="event-importance" aria-hidden="true"></span>` : "";
  return `<span class="event-importance" role="img" aria-label="중요도 ${grade}" title="중요도 ${grade} · 결과가 주가·가설 판정을 바꿀 수 있는 정도(증류 LLM 판정)">${EVENT_IMPORTANCE_STARS[grade]}</span>`;
}
function eventImportanceFilterMarkup() {
  return `<span class="event-importance-filter" role="group" aria-label="중요도"><span class="event-importance-label">중요도</span>${
    EVENT_IMPORTANCE.map(grade => {
      const active = eventImportanceVisible.has(grade);
      return `<button class="schedule-chip importance${active ? " active" : ""}" type="button" data-event-importance="${grade}" aria-pressed="${active}" aria-label="중요도 ${grade}" title="중요도 ${grade}">${EVENT_IMPORTANCE_STARS[grade]}</button>`;
    }).join("")}</span>`;
}
function toggleEventImportance(grade) {
  if (!EVENT_IMPORTANCE.includes(grade)) return;
  if (eventImportanceVisible.has(grade)) eventImportanceVisible.delete(grade); else eventImportanceVisible.add(grade);
  storageSet(eventImportanceStorageKey, JSON.stringify(EVENT_IMPORTANCE.filter(item => !eventImportanceVisible.has(item))));
}

function syncChartEventsButton(payload) {
  const button = document.getElementById("chartCompanyEvents");
  if (!button) return;
  const summary = payload?.company_events;
  const visible = Boolean(summary?.count) && !performanceChartOpen && !chartComparePayloads.length;
  button.classList.toggle("hidden", !visible);
  button.dataset.ticker = visible ? payload.ticker : "";
  button.dataset.name = visible ? (payload.name || payload.ticker) : "";
  const upcoming = visible ? Number(summary.upcoming || 0) : 0;
  button.innerHTML = `촉매·일정${upcoming ? ` <span class="company-events-badge">${upcoming}</span>` : ""}`;
  button.title = upcoming ? `증류 리포트의 촉매·일정 · 다가오는 일정 ${upcoming}건` : "증류 리포트의 촉매·일정";
}

// 볼트 위키링크 [[대상|표시]] → 표시, [[대상]] → 대상
function companyEventPlain(text) {
  return String(text || "").replace(/\[\[([^\]|]*)\|([^\]]*)\]\]/g, "$2").replace(/\[\[([^\]]*)\]\]/g, "$1").trim();
}

// 정렬(2026-11-08 사용자 지시): 묶음 없이 다가오는 일정(가까운 순) → 날짜 미정 → 지난 일정(최근 것부터, 흐리게).
// '다가오는'은 서버가 오늘 기준으로 다시 나눈 bucket을 따른다(파일의 bucket은 게시 때 값이라 최대 1주 어긋남).
function companyEventPhase(event) {
  if (!event.date) return "undated";
  return event.bucket === "upcoming" ? "upcoming" : "past";
}

function sortCompanyEvents(events) {
  const rank = { upcoming: 0, undated: 1, past: 2 };
  return [...events].sort((a, b) => {
    const pa = companyEventPhase(a);
    const pb = companyEventPhase(b);
    if (pa !== pb) return rank[pa] - rank[pb];
    if (pa === "upcoming") return a.date.localeCompare(b.date);
    if (pa === "past") return b.date.localeCompare(a.date);
    return String(a.date_text || "").localeCompare(String(b.date_text || ""));
  });
}

function companyEventDateMarkup(event) {
  if (!event.date || event.date_precision !== "day") {
    return `<span class="company-event-day text">${esc(event.date_text || event.date || "미정")}</span>`;
  }
  const [year, month, day] = event.date.split("-");
  return `<span class="company-event-day">${esc(`${Number(month)}.${day}`)}</span><span class="company-event-year">${esc(year)}</span>`;
}

function companyEventChipMarkup(event) {
  if (event.attribution === "portfolio_db") return `<span class="company-event-chip earnings">실적</span>`;
  // 지난 일정에 판정이 없으면 '예정' 대신 '지남'(회색). 판정·지연 같은 상태가 있으면 그대로 보인다.
  if (!event.verdict?.value && companyEventPhase(event) === "past" && (!event.status || event.status === "예정")) {
    return `<span class="company-event-chip passed">지남</span>`;
  }
  const label = event.verdict?.value || event.status || "예정";
  const tone = /무산|미충족/.test(label) ? "bad" : /충족/.test(label) ? "good" : /지연|보류/.test(label) ? "warn" : "";
  return `<span class="company-event-chip${tone ? ` ${tone}` : ""}">${esc(label)}</span>`;
}

function companyEventItemMarkup(event) {
  const condition = companyEventPlain(event.success_condition);
  return `<li class="company-event-item${companyEventPhase(event) === "past" ? " past" : ""}">
    <div class="company-event-date">${companyEventDateMarkup(event)}</div>
    <div class="company-event-body">
      <div class="company-event-head">${eventImportanceChipMarkup(event)}${companyEventChipMarkup(event)}<strong class="company-event-title">${esc(companyEventPlain(event.title))}</strong></div>
      ${condition ? `<div class="company-event-condition">${esc(condition)}</div>` : ""}
    </div>
  </li>`;
}

// 중요도 필터를 거친 일정. 이 종목에 등급 있는 일정이 없으면 거르지 않는다.
function companyEventsFiltered(company) {
  const events = company?.events || [];
  const graded = events.some(eventImportanceOf);
  return { graded, events: events.filter(event => eventImportancePasses(event, graded)) };
}

function companyEventsListMarkup(company) {
  const { events } = companyEventsFiltered(company);
  if (!events.length) return `<div class="ticker-tx-empty flat">고른 중요도의 일정이 없습니다.</div>`;
  return `<div class="dividend-history-table-wrap company-events-wrap"><ol class="company-events-list">${
    sortCompanyEvents(events).map(companyEventItemMarkup).join("")
  }</ol></div>`;
}

function companyEventsSummaryMarkup(company) {
  const { graded, events } = companyEventsFiltered(company);
  const counts = { upcoming: 0, undated: 0, past: 0 };
  for (const event of events) counts[companyEventPhase(event)] += 1;
  const stats = [
    counts.upcoming ? `다가오는 ${counts.upcoming}` : "",
    counts.undated ? `미정 ${counts.undated}` : "",
    counts.past ? `지난 ${counts.past}` : "",
  ].filter(Boolean).map(text => `<span class="ticker-tx-stat">${esc(text)}</span>`).join(" · ");
  return `${stats}${graded ? eventImportanceFilterMarkup() : ""}`;
}

function renderCompanyEvents() {
  const company = companyEventsData?.company;
  if (!company?.events?.length) return;
  document.getElementById("companyEventsSummary").innerHTML = companyEventsSummaryMarkup(company);
  document.getElementById("companyEventsBody").innerHTML = companyEventsListMarkup(company);
}

async function openCompanyEvents(ticker, name) {
  const modal = document.getElementById("companyEventsModal");
  if (!modal || !ticker) return;
  const request = ++companyEventsRequest;
  const summary = document.getElementById("companyEventsSummary");
  const body = document.getElementById("companyEventsBody");
  const foot = document.getElementById("companyEventsFoot");
  document.getElementById("companyEventsTitle").textContent = `${name || ticker} 촉매·일정`;
  document.getElementById("companyEventsTicker").textContent = ticker;
  companyEventsData = null;
  summary.innerHTML = "";
  foot.textContent = "";
  body.innerHTML = `<div class="ticker-tx-empty flat">불러오는 중…</div>`;
  if (!modal.open) modal.showModal();
  try {
    const data = await apiFetchCompanyEvents(ticker);
    if (request !== companyEventsRequest) return;
    foot.textContent = `증류 리포트(기준일 ${data.as_of || "미상"}) · LLM 추출, 사실검증 아님`;
    if (!data.company?.events?.length) {
      body.innerHTML = `<div class="ticker-tx-empty flat">증류 리포트에 이 종목의 촉매·일정이 없습니다.</div>`;
      return;
    }
    companyEventsData = data;
    renderCompanyEvents();
  } catch (err) {
    if (request === companyEventsRequest) body.innerHTML = `<div class="ticker-tx-empty error">${esc(err.message || String(err))}</div>`;
  }
}

document.getElementById("chartCompanyEvents")?.addEventListener("click", event => {
  const { ticker, name } = event.currentTarget.dataset;
  openCompanyEvents(ticker, name);
});
document.getElementById("companyEventsSummary")?.addEventListener("click", event => {
  const grade = event.target.closest?.("[data-event-importance]")?.dataset.eventImportance;
  if (!grade) return;
  toggleEventImportance(grade);
  renderCompanyEvents();
});
document.getElementById("companyEventsClose")?.addEventListener("click", () => document.getElementById("companyEventsModal")?.close());
// 팝업 밖(백드롭) 클릭으로 닫기 — 다른 팝업과 같은 방식
document.getElementById("companyEventsModal")?.addEventListener("click", event => {
  if (event.target === event.currentTarget) event.currentTarget.close();
});
(window.__loaded = window.__loaded || new Set()).add("app-company-events");
