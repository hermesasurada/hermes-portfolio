// 화면 전후 대조 드라이버. replay_server.py가 /__driver.html로 내준다. iframe에 앱을 띄워 폭을 바꿔 가며
// 화면 상태마다 DOM(과 계산된 스타일·위치)을 서버로 보낸다. 리팩토링 전·후 서버에서 같은 시나리오를 돌려 diff_screens.py로 대조한다.
// 시나리오의 티커(NVDA, 005930.KS 등)는 운영 DB에 있는 종목이어야 한다 — 없어지면 CHART_TICKERS를 바꾼다.
const frame = document.getElementById("app");
const statusEl = document.getElementById("status");
const sleep = ms => new Promise(r => setTimeout(r, ms));
let inflight = 0;
let lastActivity = 0;
window.__run = { state: "idle", done: [], errors: [] };

function hookFetch(win) {
  const orig = win.fetch.bind(win);
  win.fetch = (...a) => {
    inflight++; lastActivity = Date.now();
    return orig(...a).finally(() => { inflight--; lastActivity = Date.now(); });
  };
  // 자동 갱신·시계가 끼어들지 않게: 주기 타이머는 막는다(1회 타이머는 그대로).
  win.setInterval = () => 0;
}

async function idle(win, quiet = 350, max = 15000) {
  const t0 = Date.now();
  for (;;) {
    await sleep(60);
    await new Promise(r => win.requestAnimationFrame(() => win.requestAnimationFrame(r)));
    if (inflight === 0 && Date.now() - lastActivity >= quiet) break;
    if (Date.now() - t0 > max) { window.__run.errors.push("idle timeout"); break; }
  }
  await settle(win);
}

// 전환·열림 애니메이션과 스크립트로 미는 스크롤이 끝날 때까지 기다린다(중간에 찍으면 실행마다 값이 달라진다).
async function settle(win) {
  const doc = win.document;
  const runningAnimations = () => doc.getAnimations().filter(a => a.playState === "running"
    && a.effect && a.effect.getComputedTiming().iterations !== Infinity);
  // 스크롤이 끝난 뒤에 색 전환이 시작되기도 한다 — 전환도 스크롤도 멈출 때까지 번갈아 확인한다.
  for (let round = 0; round < 12; round++) {
    for (let i = 0; i < 40; i++) {
      const running = runningAnimations();
      if (!running.length) break;
      await Promise.race([Promise.allSettled(running.map(a => a.finished)), sleep(500)]);
    }
    let previous = null;
    for (let i = 0; i < 40; i++) {
      let signature = win.scrollX + "," + win.scrollY;
      for (const el of doc.querySelectorAll("*")) {
        if (el.scrollLeft || el.scrollTop) signature += "|" + el.scrollLeft + "," + el.scrollTop;
      }
      if (signature === previous) break;
      previous = signature;
      await sleep(90);
    }
    await sleep(120);
    await new Promise(r => win.requestAnimationFrame(() => win.requestAnimationFrame(r)));
    if (!runningAnimations().length) break;
  }
}

async function loadApp(width, height, theme, hash = "") {
  frame.width = width; frame.height = height;
  await new Promise(resolve => {
    frame.onload = resolve;
    frame.src = "about:blank";
  });
  // 저장된 화면 설정이 양쪽에서 같도록 매번 비운다(포트가 달라 저장소도 따로다).
  try { localStorage.clear(); sessionStorage.clear(); } catch (e) {}
  localStorage.setItem("theme", theme);
  await new Promise(resolve => {
    frame.onload = resolve;
    frame.src = "/" + (hash ? "#" + hash : "") ;
  });
  const win = frame.contentWindow;
  hookFetch(win);
  lastActivity = Date.now();
  await idle(win, 600);
  return win;
}

function hashStr(s) {
  let h1 = 0xdeadbeef, h2 = 0x41c6ce57;
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    h1 = Math.imul(h1 ^ c, 2654435761); h2 = Math.imul(h2 ^ c, 1597334677);
  }
  h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
  h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
  return (h2 >>> 0).toString(36) + (h1 >>> 0).toString(36);
}

// 사용자 정의 속성(--x)은 나열 순서가 실행마다 달라 이름순으로 맞춘다.
function styleText(cs) {
  let out = "";
  const custom = [];
  for (let i = 0; i < cs.length; i++) {
    const name = cs[i];
    if (name.charCodeAt(0) === 45 && name.charCodeAt(1) === 45) custom.push(name + ":" + cs.getPropertyValue(name) + ";");
    else out += name + ":" + cs.getPropertyValue(name) + ";";
  }
  return out + custom.sort().join("");
}

function elPath(el) {
  const parts = [];
  for (let n = el; n && n.nodeType === 1 && parts.length < 7; n = n.parentElement) {
    let p = n.tagName.toLowerCase();
    if (n.id) p += "#" + n.id;
    else if (n.classList.length) p += "." + Array.from(n.classList).slice(0, 3).join(".");
    const sibs = n.parentElement ? Array.from(n.parentElement.children).filter(x => x.tagName === n.tagName) : [];
    if (sibs.length > 1) p += ":" + (sibs.indexOf(n) + 1);
    parts.unshift(p);
  }
  return parts.join(">");
}

// 표의 본문 행은 앞 4줄·끝 1줄만 스타일을 잰다(같은 규칙의 반복). 안 보이는 묶음(display:none — 닫힌 팝업 등)은
// 그 요소만 재고 안으로 들어가지 않는다. DOM 문자열은 전체를 비교한다.
function styleTargets(win, doc) {
  const skip = new Set();
  doc.querySelectorAll("tbody").forEach(tb => {
    const rows = Array.from(tb.children);
    rows.slice(4, -1).forEach(r => { skip.add(r); });
  });
  const out = [];
  const walk = el => {
    if (skip.has(el)) return;
    const tag = el.tagName;
    if (tag === "SCRIPT" || tag === "STYLE" || tag === "LINK" || tag === "META" || tag === "TITLE" || tag === "HEAD" || tag === "OPTION") return;
    const cs = win.getComputedStyle(el);
    out.push([el, cs]);
    if (cs.display === "none") return;
    for (const c of el.children) walk(c);
  };
  walk(doc.documentElement);
  return out;
}

function snapshot(win, withStyles = true) {
  const doc = win.document;
  const html = doc.body.outerHTML
    .replace(/\?v=\d+/g, "")
    .replace(/(id|for|aria-labelledby|aria-controls|clip-path|href)="([^"]*?)-\d{6,}"/g, '$1="$2-N"');
  const snap = { html, paths: [], styles: [], rects: [], detail: withStyles === "detail" ? [] : undefined };
  if (!withStyles) return snap;
  for (const [el, cs] of styleTargets(win, doc)) {
    let text = styleText(cs);
    if (cs.display !== "none") {
      for (const pseudo of ["::before", "::after"]) {
        const ps = win.getComputedStyle(el, pseudo);
        const content = ps.getPropertyValue("content");
        if (content && content !== "none" && content !== "normal") text += "|" + pseudo + "{" + styleText(ps) + "}";
      }
    }
    const r = el.getBoundingClientRect();
    snap.paths.push(elPath(el));
    snap.styles.push(hashStr(text));
    snap.rects.push([r.x, r.y, r.width, r.height].map(v => Math.round(v * 10) / 10).join(","));
    if (snap.detail) snap.detail.push(text);
  }
  return snap;
}

async function post(name, snap) {
  const plan = encodeURIComponent(window.__run.plan || "");
  await fetch("/__snap?name=" + encodeURIComponent(name) + "&plan=" + plan, { method: "POST", body: JSON.stringify(snap) });
  window.__run.done.push(name);
  statusEl.textContent = window.__run.done.length + " " + name;
}

function click(win, selector) {
  const el = typeof selector === "string" ? win.document.querySelector(selector) : selector;
  if (!el) { window.__run.errors.push("no element " + selector); return false; }
  el.click();
  return true;
}

function closeDialogs(win) {
  win.document.querySelectorAll("dialog[open]").forEach(d => d.close());
}

function pointer(win, target, type, x, y, extra = {}) {
  const r = target.getBoundingClientRect();
  target.dispatchEvent(new win.PointerEvent(type, {
    bubbles: true, cancelable: true, pointerId: 1, pointerType: extra.pointerType || "mouse", isPrimary: true,
    clientX: r.left + r.width * x, clientY: r.top + r.height * y, buttons: type === "pointerup" ? 0 : (extra.buttons ?? 0), button: 0,
  }));
}

window.__scenarios = {};
window.__start = async function (planName, opts = {}) {
  const run = window.__run = { state: "running", done: [], errors: [], plan: planName };
  await fetch("/__start?plan=" + encodeURIComponent(planName), { method: "POST" });   // 이 묶음의 지난 기록을 지운다
  try {
    await window.__scenarios[planName](opts);
    run.state = "finished";
  } catch (e) {
    run.errors.push(String(e && e.stack || e));
    run.state = "failed";
  }
  statusEl.textContent = run.state + " " + run.done.length + " snaps, errors " + run.errors.length;
};

// ───────────── 시나리오 ─────────────
function stepper(win, tag, styles) {
  const d = win.document;
  const api = {
    d,
    async snap(name, withStyles = styles) {
      const t0 = performance.now(); await idle(win);
      const t1 = performance.now(); const snapData = snapshot(win, withStyles);
      const t2 = performance.now(); await post(`${tag}__${name}`, snapData);
      (window.__run.timing = window.__run.timing || []).push([name, Math.round(t1 - t0), Math.round(t2 - t1), Math.round(performance.now() - t2), snapData.styles.length]);
    },
    async act(name, fn, withStyles = styles) {
      const before = window.__run.errors.length;
      try { await fn(); } catch (e) { window.__run.errors.push(`${e}`); }
      for (let i = before; i < window.__run.errors.length; i++) window.__run.errors[i] = `${tag} ${name}: ${window.__run.errors[i]}`;
      await api.snap(name, withStyles);
    },
    click: sel => click(win, sel),
    q: sel => d.querySelector(sel),
    qa: sel => Array.from(d.querySelectorAll(sel)),
    close: () => closeDialogs(win),
    type(sel, value) {
      const el = d.querySelector(sel);
      if (!el) { window.__run.errors.push("no input " + sel); return; }
      el.value = value;
      el.dispatchEvent(new win.Event("input", { bubbles: true }));
      el.dispatchEvent(new win.Event("change", { bubbles: true }));
    },
    async hash(value) { win.location.hash = value; await idle(win, 500); },
  };
  return api;
}

// 목록·팝업 화면(스타일 포함) — CSS 검증의 주력
async function listsScenario(width, height, theme, styles = true) {
  const tag = `L${width}${theme[0]}`;
  const win = await loadApp(width, height, theme);
  const s = stepper(win, tag, styles);
  await s.snap("accounts-all");
  await s.act("account-one", () => s.click(s.qa("#accounts button.account").filter(b => b.dataset.account !== "all")[0]));
  await s.act("account-all-again", () => s.click('#accounts button.account[data-account="all"]'));
  await s.act("sort-name", () => s.click('#detailTableWrap thead [data-key="ticker"]'));
  await s.act("sort-change", () => s.click(s.qa("#detailTableWrap thead th[data-key]")[0]));
  await s.act("filter-name", () => s.type("#nameFilter", "삼성"));
  await s.act("filter-clear", () => s.type("#nameFilter", ""));
  await s.act("mobile-filters", () => s.click("#mobileFiltersToggle"));
  await s.act("tag-panel", () => s.click("#tagFilterButton"));
  await s.act("tag-pick", () => s.click(s.q("#tagFilterPanel [data-tag-filter]")));
  await s.act("tag-panel-close", () => { s.click("#tagFilterButton"); });
  await s.act("sector-panel", () => s.click("#interestSectorButton"));
  await s.act("sector-panel-close", () => s.click("#interestSectorButton"));
  await s.act("tag-clear", () => { s.click("#tagFilterButton"); s.click(s.q("#tagFilterPanel [data-tag-filter]")); s.click("#tagFilterButton"); });
  await s.act("currency-2", () => s.click(s.qa("#currencySegments button")[1]));
  await s.act("currency-0", () => s.click(s.qa("#currencySegments button")[0]));
  await s.act("preset-mobile", () => { const sel = s.q("#columnPresetSelect"); sel.value = "dividend"; sel.dispatchEvent(new win.Event("change", { bubbles: true })); });
  await s.act("preset-pc", () => s.click(s.qa("#columnPresetSegments button")[3]));
  await s.act("rows-auto", () => s.click("#visibleRowsAuto"));
  await s.act("rows-auto-off", () => s.click("#visibleRowsAuto"));
  await s.act("hero-next", () => s.click("#heroNext"));
  await s.act("profile-popover", () => s.click(s.q("#holdings .company-profile-logo")));
  await s.act("profile-close", () => s.click(s.q("[data-company-profile-close]")));
  await s.act("dividends-popup", () => s.click("#dividendsPopupOpen"));
  await s.act("dividend-history", () => s.click(s.q("#dividendRows [data-dividend-history], #holdings [data-dividend-history]")));
  await s.act("dividend-history-year", () => s.click(s.q("#dividendHistoryBody [data-dividend-history-year]")));
  await s.act("dialogs-closed-1", () => s.close());
  await s.act("transactions-popup", () => s.click("#transactionsPopupOpen"));
  await s.act("transactions-expand", () => s.click("#transactionToggle"));
  await s.act("tx-more", () => s.click(s.q("#transactions details.tx-more > summary")));
  await s.act("dialogs-closed-2", () => s.close());
  await s.act("trade-modal", () => s.click(s.q("#holdings .tx-pick")));
  await s.act("dialogs-closed-3", () => s.close());
  await s.act("schedule", () => s.click("#scheduleOpen"));
  await s.act("schedule-next", () => s.click("#scheduleNext"));
  await s.act("schedule-importance", () => s.click(s.qa("#scheduleImportanceFilter button")[1]));
  await s.act("schedule-view", () => s.click(s.q("#scheduleModal [data-schedule-view]:not(.active)")));
  await s.act("dialogs-closed-4", () => s.close());
  await s.act("cashflows", () => s.click("#cashFlowsOpen"));
  await s.act("cashflows-view", () => s.click("#cashFlowsView"));
  await s.act("cashflows-prev", () => s.click("#cashFlowsPrevYear"));
  await s.act("cashflows-group", () => s.click(s.q("#cashFlowsAccounts button")));
  await s.act("cashflows-add", () => s.click("#cashFlowsAdd"));
  await s.act("dialogs-closed-5", () => s.close());
  await s.act("data-help", () => s.click("#dataHelpOpen"));
  await s.act("dialogs-closed-6", () => s.close());
  await s.act("ticker-search", () => s.click("#tickerSearchOpen"));
  await s.act("ticker-search-typed", () => s.type("#tickerSearchInput", "nv"));
  await s.act("dialogs-closed-7", () => s.close());
  // 관심목록
  await s.act("interest-tab", () => s.click("#interestSidebarTab"));
  await s.act("interest-all", () => s.click('[data-interest-select="-1"]'));
  await s.act("interest-all-scrolled", () => { const w = s.q("#interestTableWrap .table-scroll, #interestTableWrap"); const sc = s.qa("#interestTableWrap *").find(e => e.scrollHeight > e.clientHeight + 50 && win.getComputedStyle(e).overflowY !== "visible") || w; sc.scrollTop = 4000; sc.dispatchEvent(new win.Event("scroll")); });
  await s.act("interest-sort", () => s.click(s.qa("#interestTableWrap [data-interest-sort-key]")[5]));
  for (const index of [0, 3, 5, 12]) {
    await s.act("interest-group-" + index, () => s.click(s.qa("#interestGroups [data-interest-select]")[index]));
  }
  await s.act("interest-asset", () => s.click(s.qa("#interestAssetTypeSegments button")[1]));
  await s.act("interest-asset-mobile", () => s.click("#interestAssetTypeToggle"));
  await s.act("interest-held", () => s.click("#interestHeldToggle"));
  await s.act("interest-screen", () => s.click("#interestScreenButton"));
  await s.act("interest-screen-add", () => s.click("#interestScreenAdd"));
  await s.act("dialogs-closed-8", () => s.close());
  await s.act("interest-bulk", () => s.click("#interestBulkOpen"));
  await s.act("dialogs-closed-9", () => s.close());
  await s.act("interest-rename", () => s.click(s.q("[data-interest-rename]")));
  await s.act("interest-rename-cancel", () => s.click(s.q("[data-interest-rename-cancel]")));
  // 성과
  await s.act("performance", () => s.hash("#performance"));
  await s.act("performance-detail", () => s.click("#performanceDetailToggle"));
  await s.act("performance-rate", () => s.click(s.q("#performanceReturnMode [data-perf-return]:not(.active)")));
  await s.act("performance-range-1y", () => s.click('#chartRangeHost [data-chart-range="1y"]'));
  await s.act("performance-range-all", () => s.click(s.qa("#chartRangeHost [data-chart-range]").slice(-1)[0]));
  await s.act("performance-attribution-base", () => s.click(s.q("#chartStats button:not(.active)")));
  await s.act("performance-legend", () => s.click(s.q("#perfLegendHost button")));
  // 종목 차트
  await s.act("chart-nvda", () => s.hash("#chart=NVDA"));
  await s.act("chart-candle", () => s.click("#chartTypeToggle"));
  await s.act("chart-bb-ichi", () => { s.click("#chartBollingerToggle"); s.click("#chartIchimokuToggle"); });
  await s.act("chart-help", () => s.click("#chartHelpButton"));
  await s.act("dialogs-closed-10", () => s.close());
  await s.act("chart-range-modal", () => s.click(s.q("#chartRangeHost [data-chart-range-popup]")));
  await s.act("dialogs-closed-11", () => s.close());
  await s.act("chart-interest", () => s.click("#chartInterestOpen"));
  await s.act("dialogs-closed-12", () => s.close());
  await s.act("chart-tx", () => s.click("#chartTxHistoryOpen"));
  await s.act("dialogs-closed-13", () => s.close());
  await s.act("chart-events", () => s.click("#chartCompanyEvents"));
  await s.act("dialogs-closed-14", () => s.close());
  await s.act("chart-exposure", () => s.click("#chartEtfExposure"));
  await s.act("dialogs-closed-15", () => s.close());
  await s.act("chart-tag-edit", () => s.click("#chartTagEdit"));
  await s.act("chart-tag-cancel", () => s.click("#chartTagCancel"));
  await s.act("chart-name-edit", () => s.click("#chartNameEdit"));
  await s.act("chart-name-cancel", () => s.click("#chartNameEditCancel"));
  await s.act("chart-consensus", () => s.click(s.q(".consensus-report-link")));
  await s.act("chart-compare", async () => { await win.addChartCompareTicker("AMD"); await win.addChartCompareTicker("TSM"); });
  await s.act("chart-etf", () => s.hash("#chart=SCHD"));
  await s.act("chart-etf-holdings", () => s.click("#chartEtfHoldings"));
  await s.act("dialogs-closed-16", () => s.close());
  await s.act("chart-back", () => s.click("#chartBack"));
}

function chartSvg(s) { return s.q("#chartCanvas svg"); }

// 차트 조작(DOM만) — 그리기·조작 함수 검증
async function chartScenario(width, height, tickers) {
  const tag = `C${width}`;
  const win = await loadApp(width, height, "light");
  const s = stepper(win, tag, false);
  for (const ticker of tickers) {
    const t = ticker.replace(/[^A-Za-z0-9]/g, "_");
    await s.act(`${t}-open`, () => s.hash("#chart=" + ticker));
    const hover = async name => {
      for (const [i, x] of [0.12, 0.5, 0.83, 0.985].entries()) {
        await s.act(`${t}-${name}-hover${i}`, () => { const svg = chartSvg(s); pointer(win, svg, "pointermove", x, 0.3); });
      }
      await s.act(`${t}-${name}-hover-rsi`, () => { const svg = chartSvg(s); pointer(win, svg, "pointermove", 0.4, 0.93); });
      await s.act(`${t}-${name}-leave`, () => { const svg = chartSvg(s); svg.dispatchEvent(new win.PointerEvent("pointerleave", { bubbles: true })); svg.dispatchEvent(new win.MouseEvent("mouseleave", { bubbles: true })); });
      await s.act(`${t}-${name}-drag`, () => { const svg = chartSvg(s); pointer(win, svg, "pointerdown", 0.3, 0.4, { buttons: 1 }); pointer(win, svg, "pointermove", 0.45, 0.4, { buttons: 1 }); pointer(win, svg, "pointermove", 0.7, 0.35, { buttons: 1 }); pointer(win, svg, "pointerup", 0.7, 0.35); });
      await s.act(`${t}-${name}-click-clear`, () => { const svg = chartSvg(s); pointer(win, svg, "pointerdown", 0.2, 0.2, { buttons: 1 }); pointer(win, svg, "pointerup", 0.2, 0.2); svg.dispatchEvent(new win.MouseEvent("click", { bubbles: true })); });
      await s.act(`${t}-${name}-touch`, () => { const svg = chartSvg(s); pointer(win, svg, "pointerdown", 0.6, 0.4, { pointerType: "touch", buttons: 1 }); pointer(win, svg, "pointerup", 0.6, 0.4, { pointerType: "touch" }); });
      await s.act(`${t}-${name}-dblclick`, () => { const svg = chartSvg(s); svg.dispatchEvent(new win.MouseEvent("dblclick", { bubbles: true })); });
    };
    await hover("line");
    await s.act(`${t}-candle`, () => s.click("#chartTypeToggle"));
    await hover("candle");
    await s.act(`${t}-log`, () => s.click("#chartLogToggle"));
    await s.act(`${t}-bb`, () => s.click("#chartBollingerToggle"));
    await s.act(`${t}-ichi`, () => s.click("#chartIchimokuToggle"));
    await hover("full");
    for (const range of ["1w", "1m", "3m", "1y", "ytd", "3y", "5y", "10y", "all"]) {
      await s.act(`${t}-range-${range}`, () => s.click(`#chartRangeHost .chart-range-segments [data-chart-range="${range}"]`));
      if (["3y", "10y", "all"].includes(range)) {
        for (const interval of ["week", "month", "day"]) {
          await s.act(`${t}-range-${range}-${interval}`, () => s.click(`#chartIntervalSegments [data-chart-interval="${interval}"]`));
          if (interval === "week" && range === "3y") await hover("week3y");
        }
        await s.act(`${t}-range-${range}-cycle`, () => s.click("#chartIntervalToggle"));
      }
    }
    await s.act(`${t}-markers-off`, () => s.qa("#chartRangeHost .marker-toggle, .marker-toggle").forEach(b => b.click()));
    await s.act(`${t}-ma-off`, () => { s.click("#chartMa20Toggle"); s.click("#chartMa50Toggle"); s.click("#chartMa200Toggle"); });
    await s.act(`${t}-smooth`, () => { s.click("#chartTypeToggle"); s.click("#chartSmoothToggle"); });
    await s.act(`${t}-reset`, () => { s.click("#chartSmoothToggle"); s.click("#chartLogToggle"); s.click("#chartBollingerToggle"); s.click("#chartIchimokuToggle"); s.click("#chartMa20Toggle"); s.click("#chartMa50Toggle"); s.click("#chartMa200Toggle"); s.qa(".marker-toggle").forEach(b => b.click()); s.click('#chartRangeHost .chart-range-segments [data-chart-range="6m"]'); });
  }
  // 비교 차트
  await s.act("cmp-open", () => s.hash("#chart=NVDA"));
  await s.act("cmp-2", () => win.addChartCompareTicker("AMD"));
  await s.act("cmp-3", () => win.addChartCompareTicker("005930.KS"));
  for (const [i, x] of [0.15, 0.55, 0.9].entries()) {
    await s.act(`cmp-hover${i}`, () => { const svg = chartSvg(s); pointer(win, svg, "pointermove", x, 0.4); });
  }
  await s.act("cmp-touch", () => { const svg = chartSvg(s); pointer(win, svg, "pointerdown", 0.6, 0.4, { pointerType: "touch", buttons: 1 }); pointer(win, svg, "pointerup", 0.6, 0.4, { pointerType: "touch" }); });
  for (const range of ["1m", "1y", "5y", "all"]) {
    await s.act(`cmp-range-${range}`, () => s.click(`#chartRangeHost .chart-range-segments [data-chart-range="${range}"]`));
  }
  await s.act("cmp-log", () => s.click("#chartLogToggle"));
  await s.act("cmp-remove", () => s.click(s.q("#chartView [data-compare-remove], .chart-compare-chip button")));
  // 성과 차트
  await s.act("perf-open", () => s.hash("#performance"));
  for (const range of ["1w", "1m", "3m", "6m", "1y", "ytd", "3y", "5y", "all"]) {
    await s.act(`perf-range-${range}`, () => s.click(`#chartRangeHost [data-chart-range="${range}"]`));
  }
  await s.act("perf-detail", () => s.click("#performanceDetailToggle"));
  for (const [i, x] of [0.15, 0.55, 0.9].entries()) {
    await s.act(`perf-hover${i}`, () => { const svg = chartSvg(s); pointer(win, svg, "pointermove", x, 0.4); });
  }
  await s.act("perf-touch", () => { const svg = chartSvg(s); pointer(win, svg, "pointerdown", 0.6, 0.4, { pointerType: "touch", buttons: 1 }); pointer(win, svg, "pointerup", 0.6, 0.4, { pointerType: "touch" }); });
  await s.act("perf-interval", () => s.click("#chartIntervalToggle"));
  await s.act("perf-smooth", () => s.click("#chartSmoothToggle"));
  await s.act("perf-rate", () => s.click(s.q("#performanceReturnMode [data-perf-return]:not(.active)")));
  await s.act("perf-legend-account", () => s.click(s.qa("#perfLegendHost button")[1]));
  await s.act("perf-legend-index", () => s.click(s.qa("#perfLegendHost .perf-legend-index button, #perfCompareHost button, #perfLegendHost button").slice(-2)[0]));
  await s.act("perf-account", () => s.click(s.qa("#accounts button.account").filter(b => b.dataset.account !== "all")[1]));
  await s.act("perf-attr-base", () => s.click(s.q("#chartStats button:not(.active)")));
}

// 차트 조작(가리킴·구간 끌기·마커·터치) — 이벤트는 #chartHoverLayer가 받는다
async function interactionScenario(width, height, tickers) {
  const tag = `X${width}`;
  const win = await loadApp(width, height, "light");
  const s = stepper(win, tag, false);
  const layer = () => s.q("#chartHoverLayer");
  const at = (type, x, y, extra) => pointer(win, layer(), type, x, y, extra);
  const hoverSet = async name => {
    for (const [i, [x, y]] of [[0.02, 0.2], [0.25, 0.4], [0.5, 0.1], [0.75, 0.6], [0.995, 0.3], [0.4, 0.95], [0.9, 0.9]].entries()) {
      await s.act(`${name}-hover${i}`, () => at("pointermove", x, y));
    }
    await s.act(`${name}-leave`, () => layer().dispatchEvent(new win.PointerEvent("pointerleave", { bubbles: false, pointerType: "mouse" })));
    await s.act(`${name}-enter`, () => { const r = layer().getBoundingClientRect(); layer().dispatchEvent(new win.PointerEvent("pointerenter", { bubbles: false, pointerType: "mouse", clientX: r.left + r.width * 0.6, clientY: r.top + r.height * 0.3 })); });
    for (const [i, [a, b]] of [[0.3, 0.6], [0.8, 0.2], [0.05, 0.98], [0.5, 0.52], [0.4, 0.4]].entries()) {
      await s.act(`${name}-drag${i}`, () => {
        at("pointerdown", a, 0.4, { buttons: 1 });
        at("pointermove", (a + b) / 2, 0.35, { buttons: 1 });
        at("pointermove", b, 0.3, { buttons: 1 });
        at("pointerup", b, 0.3);
      });
      await s.act(`${name}-drag${i}-hover`, () => at("pointermove", 0.6, 0.5));
    }
    await s.act(`${name}-cancel`, () => { at("pointerdown", 0.2, 0.4, { buttons: 1 }); layer().dispatchEvent(new win.PointerEvent("pointercancel", { bubbles: true })); at("pointermove", 0.3, 0.3); });
    const marker = () => s.q(".trade-marker");
    await s.act(`${name}-marker-enter`, () => marker()?.dispatchEvent(new win.MouseEvent("mouseenter", { bubbles: false })));
    await s.act(`${name}-marker-near`, () => { const m = marker(); if (!m) return; const r = m.getBoundingClientRect(); layer().dispatchEvent(new win.PointerEvent("pointermove", { bubbles: true, pointerType: "mouse", clientX: r.left + r.width / 2 + 3, clientY: r.top + r.height / 2 + 2 })); });
    await s.act(`${name}-touch-press`, async () => { at("pointerdown", 0.55, 0.4, { pointerType: "touch", buttons: 1 }); await sleep(700); });
    await s.act(`${name}-touch-move`, async () => { at("pointermove", 0.65, 0.45, { pointerType: "touch", buttons: 1 }); await sleep(100); });
    await s.act(`${name}-touch-up`, async () => { at("pointerup", 0.65, 0.45, { pointerType: "touch" }); await sleep(100); });
    await s.act(`${name}-touch-dismiss`, async () => { win.document.body.dispatchEvent(new win.PointerEvent("pointerdown", { bubbles: true, pointerType: "touch", pointerId: 7, isPrimary: true })); await sleep(1200); });
    await s.act(`${name}-touch-tap`, async () => { at("pointerdown", 0.3, 0.4, { pointerType: "touch", buttons: 1 }); at("pointerup", 0.3, 0.4, { pointerType: "touch" }); await sleep(1200); });
    await s.act(`${name}-marker-touch`, async () => { const m = marker(); if (m) { pointer(win, m, "pointerdown", 0.5, 0.5, { pointerType: "touch", buttons: 1 }); pointer(win, m, "pointerup", 0.5, 0.5, { pointerType: "touch" }); } await sleep(1200); });
    await s.act(`${name}-after-touch-hover`, () => at("pointermove", 0.45, 0.35));
  };
  for (const ticker of tickers) {
    const t = ticker.replace(/[^A-Za-z0-9]/g, "_");
    await s.act(`${t}-open`, () => s.hash("#chart=" + ticker));
    await s.act(`${t}-1y`, () => s.click('#chartRangeHost .chart-range-segments [data-chart-range="1y"]'));
    await hoverSet(`${t}-line`);
    await s.act(`${t}-candle-ichi`, () => { s.click("#chartTypeToggle"); s.click("#chartIchimokuToggle"); s.click("#chartLogToggle"); });
    await hoverSet(`${t}-candle`);
    await s.act(`${t}-week`, () => { s.click('#chartRangeHost .chart-range-segments [data-chart-range="5y"]'); });
    await s.act(`${t}-week2`, () => { s.click('#chartIntervalSegments [data-chart-interval="week"]'); });
    await hoverSet(`${t}-week`);
    await s.act(`${t}-metric-drag`, () => { const box = s.q("#chartMetricDrag"); if (!box) return; pointer(win, box, "pointerdown", 0.5, 0.5, { buttons: 1 }); pointer(win, box, "pointermove", 3, 2, { buttons: 1 }); pointer(win, box, "pointerup", 3, 2); });
    await s.act(`${t}-metric-reset`, () => s.q("#chartMetricDrag")?.dispatchEvent(new win.MouseEvent("dblclick", { bubbles: true })));
    await s.act(`${t}-reset`, () => { s.click('#chartIntervalSegments [data-chart-interval="day"]'); s.click("#chartTypeToggle"); s.click("#chartIchimokuToggle"); s.click("#chartLogToggle"); s.click('#chartRangeHost .chart-range-segments [data-chart-range="6m"]'); });
  }
  await s.act("cmp-open", () => s.hash("#chart=NVDA"));
  await s.act("cmp-2", () => win.addChartCompareTicker("AMD"));
  await s.act("cmp-3", () => win.addChartCompareTicker("005930.KS"));
  await hoverSet("cmp");
  await s.act("perf-open", () => s.hash("#performance"));
  await hoverSet("perf");
  await s.act("perf-detail", () => s.click("#performanceDetailToggle"));
  await hoverSet("perf-detail");
}

const CHART_TICKERS = ["NVDA", "005930.KS", "USDKRW", "SP500", "BTC", "SCHD", "ANT", "7974.T", "458730.KS"];
// 사용성 점검: 잘린 글자, 작은 터치 영역, 작은 글자, 가로 넘침을 화면 상태마다 모은다(대조용이 아니라 조사용).
function auditPage(win, width) {
  const doc = win.document;
  const visible = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0 && r.bottom > 0 && r.top < win.innerHeight * 3; };
  const out = { clipped: [], small: [], tiny: [], overflowX: doc.documentElement.scrollWidth - doc.documentElement.clientWidth };
  const seenClip = new Set();
  for (const el of doc.querySelectorAll("body *")) {
    if (!visible(el)) continue;
    const cs = win.getComputedStyle(el);
    if (cs.visibility === "hidden") continue;
    const ownText = Array.from(el.childNodes).filter(n => n.nodeType === 3).map(n => n.textContent.trim()).join("");
    if (ownText && (cs.overflowX === "hidden" || cs.textOverflow === "ellipsis") && el.scrollWidth > el.clientWidth + 1) {
      const key = elPath(el).replace(/:\d+/g, "");
      if (!seenClip.has(key)) { seenClip.add(key); out.clipped.push([key.split(">").slice(-3).join(">"), ownText.slice(0, 40), el.clientWidth, el.scrollWidth]); }
    }
    if (ownText) {
      const size = parseFloat(cs.fontSize);
      if (size < 10) out.tiny.push([el.className && String(el.className).slice(0, 40) || el.tagName, size, ownText.slice(0, 20)]);
    }
  }
  if (width <= 480) {
    const seen = new Set();
    for (const el of doc.querySelectorAll("button, a[href], input, select, summary, [role=button], [data-chart-ticker]")) {
      if (!visible(el) || el.disabled) continue;
      const r = el.getBoundingClientRect();
      // 눌리는 영역은 ::before로 넓힌 것까지 센다
      const before = win.getComputedStyle(el, "::before");
      let w = r.width, hgt = r.height;
      if (before.content !== "none" && before.position === "absolute") {
        const bw = parseFloat(before.width), bh = parseFloat(before.height);
        if (Number.isFinite(bw)) w = Math.max(w, bw); if (Number.isFinite(bh)) hgt = Math.max(hgt, bh);
      }
      if (Math.min(w, hgt) < 28) {
        const key = (el.id || String(el.className).split(" ").slice(0, 2).join(".") || el.tagName);
        if (!seen.has(key)) { seen.add(key); out.small.push([key, Math.round(w), Math.round(hgt), (el.textContent || el.getAttribute("aria-label") || "").trim().slice(0, 16)]); }
      }
    }
  }
  const tinyCount = {};
  for (const [cls, size] of out.tiny) tinyCount[cls + "@" + size] = (tinyCount[cls + "@" + size] || 0) + 1;
  out.tiny = Object.entries(tinyCount).sort((a, b) => b[1] - a[1]).slice(0, 25);
  return out;
}
async function auditScenario(width, height) {
  const win = await loadApp(width, height, "light");
  const s = stepper(win, `A${width}`, false);
  const results = {};
  const mark = async (name, fn) => { try { await fn(); } catch (e) { window.__run.errors.push(`${name}: ${e}`); } await idle(win); results[name] = auditPage(win, width); };
  await mark("accounts", () => {});
  await mark("account-one", () => s.click(s.qa("#accounts button.account").filter(b => b.dataset.account !== "all")[0]));
  await mark("dividends", () => s.click("#dividendsPopupOpen"));
  await mark("dividend-history", () => s.click(s.q("#dividendRows [data-dividend-history]")));
  s.close();
  await mark("transactions", () => { s.click("#transactionsPopupOpen"); s.click("#transactionToggle"); });
  s.close();
  await mark("schedule", () => s.click("#scheduleOpen"));
  s.close();
  await mark("cashflows", () => s.click("#cashFlowsOpen"));
  s.close();
  await mark("search", () => { s.click("#tickerSearchOpen"); s.type("#tickerSearchInput", "nv"); });
  s.close();
  await mark("interest", () => s.click("#interestSidebarTab"));
  await mark("interest-all", () => s.click('[data-interest-select="-1"]'));
  await mark("performance", () => s.hash("#performance"));
  await mark("performance-detail", () => s.click("#performanceDetailToggle"));
  await mark("chart", () => s.hash("#chart=NVDA"));
  await mark("chart-compare", async () => { await win.addChartCompareTicker("AMD"); await win.addChartCompareTicker("TSM"); });
  await mark("chart-kr", () => s.hash("#chart=005930.KS"));
  await fetch("/__snap?name=__audit_" + width, { method: "POST", body: JSON.stringify(results) });
  window.__run.done.push("audit" + width);
}
// ── 실행 묶음(screens.sh가 이름으로 고른다) ──
// lists-a·lists-b: 목록·팝업 화면을 폭 8종 + 다크로(스타일 포함). 둘로 나눠 동시에 돌린다.
window.__scenarios["lists-a"] = async () => {
  for (const [w, h] of [[1920, 1080], [1100, 800], [700, 900], [375, 812]]) await listsScenario(w, h, "light");
  await listsScenario(1440, 900, "dark");
};
window.__scenarios["lists-b"] = async () => {
  for (const [w, h] of [[1440, 900], [980, 800], [480, 850], [345, 760]]) await listsScenario(w, h, "light");
  await listsScenario(375, 812, "dark");
};
// charts: 종목 차트의 종류·보조지표·기간·단위 조합, 비교·성과 차트(DOM만)
window.__scenarios.charts = async () => {
  await chartScenario(1440, 900, CHART_TICKERS);
  await chartScenario(1920, 1080, CHART_TICKERS.slice(0, 2));
  await chartScenario(375, 812, CHART_TICKERS.slice(0, 5));
};
// touch: 차트 가리킴·구간 끌기·매매 마커·터치(DOM만)
window.__scenarios.touch = async () => {
  await interactionScenario(1440, 900, ["NVDA", "005930.KS", "USDKRW"]);
  await interactionScenario(375, 812, ["NVDA", "005930.KS"]);
};
// smoke: 한 폭만 빠르게
window.__scenarios.smoke = async () => { await listsScenario(1440, 900, "light"); };
// audit: 대조가 아니라 조사 — 잘린 글자·작은 터치 영역·작은 글자·가로 넘침을 __audit_<폭>.json으로 남긴다
window.__scenarios.audit = async () => {
  for (const [w, hgt] of [[375, 812], [1440, 900], [1920, 1080]]) await auditScenario(w, hgt);
};

// 머리 없는 브라우저용: /__driver.html?plan=charts 로 열면 바로 돌리고, 끝나면 결과 요약을 남긴다.
(async () => {
  const plan = new URLSearchParams(location.search).get("plan");
  if (!plan) return;
  await window.__start(plan);
  const run = window.__run;
  await fetch("/__snap?name=__done_" + plan, { method: "POST", body: JSON.stringify({ state: run.state, count: run.done.length, errors: run.errors, timing: run.timing }) });
})();
