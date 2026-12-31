function ensureTabSortKey(tab) {
  const currentSet = tab === "dividend" ? dividendSortKeys : detailSortKeys;
  const state = sortState[tab] || sortState.detail;
  if (currentSet.has(state.key)) return;
  state.key = tab === "dividend" ? "pay_date" : "extended_change_pct";
  state.dir = defaultSortDir[state.key] || -1;
}

// 정렬 머리글이 어느 표의 것인지 — 배당 팝업 표(#dividendTableWrap)만 따로, 나머지는 계좌 표
function sortTableOf(el) {
  return el?.closest?.("#dividendTableWrap") ? "dividend" : "detail";
}

function setCurrentSort(key, tab = "detail") {
  ensureTabSortKey(tab);
  const state = sortState[tab] || sortState.detail;
  if (state.key === key) state.dir *= -1;
  else {
    state.key = key;
    state.dir = defaultSortDir[key] || -1;
  }
}

function flattenAccounts() {
  return data.members.flatMap(m => m.accounts.map(a => ({...a, memberName: m.name})));
}
function accountGroupKey(account) {
  const type = account.type || "other";
  // 연금저축(pension_kr)·퇴직연금(retirement_kr)을 하나의 "연금" 카테고리로 통합
  if (type === "pension_kr" || type === "retirement_kr") return "pension";
  return type;
}
// 실제 현재 KST 요일·시각 — 자동갱신의 주말 정적 구간 판정에만 사용한다.
function kstWeekdayHour() {
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: "Asia/Seoul",
    weekday: "short",
    hour: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date());
  return {
    weekday: parts.find(part => part.type === "weekday")?.value || "",
    hour: Number(parts.find(part => part.type === "hour")?.value || 0),
  };
}
function isWeekendQuietWindow() {
  const { weekday, hour } = kstWeekdayHour();
  if (weekday === "Sat") return hour >= 6;
  if (weekday === "Sun") return true;
  if (weekday === "Mon") return hour < 8;
  return false;
}
function saveAccountSelection() {
  storageSet(accountSelectionStorage.state, JSON.stringify({
    mode: selectionMode,
    accountIds: selectionMode === "all" ? [] : Array.from(selectedAccounts).sort(),
  }));
}
function restoreAccountSelection() {
  if (accountSelectionRestored || !data) return;
  accountSelectionRestored = true;
  const saved = storageGet(accountSelectionStorage.state);
  if (!saved) return;
  try {
    const parsed = JSON.parse(saved);
    if (parsed?.mode !== "custom" || !Array.isArray(parsed.accountIds)) {
      selectionMode = "all";
      selectedAccounts.clear();
      return;
    }
    const validIds = new Set(flattenAccounts().map(account => String(account.id)));
    selectedAccounts = new Set(
      parsed.accountIds
        .map(id => String(id))
        .filter(id => validIds.has(id))
    );
    selectionMode = "custom";
  } catch {
    selectionMode = "all";
    selectedAccounts.clear();
  }
}
function isAccountSelected(id) {
  return selectionMode === "all" || selectedAccounts.has(id);
}
function accountTotal(account, byAccount) {
  return (byAccount.get(account.id) || account).value_krw || account.value_krw || 0;
}
function krwRate(row) {
  const value = Number(row.value);
  const valueKrw = Number(row.value_krw);
  return Number.isFinite(value) && value !== 0 && Number.isFinite(valueKrw)
    ? valueKrw / value
    : Number(data.fx?.[row.currency] || 1);
}
function fxAdjustedEnabled() {
  return document.getElementById("fxAdjustedToggle")?.checked || false;
}
function interestHeldOnlyEnabled() {
  return document.getElementById("interestHeldToggle")?.checked || false;
}
function heldTickerSet() {
  const set = new Set();
  flattenHoldings().forEach(h => {
    if (Number(h.qty) > 0) set.add(String(h.ticker).toUpperCase());
  });
  return set;
}
function performanceDetailEnabled() {
  return document.getElementById("performanceDetailToggle")?.checked || false;
}
function currencyFilterValue() {
  return selectedCurrency;
}
function nameFilterValue() {
  return String(document.getElementById("nameFilter")?.value || "").trim();
}
function normalizeListName(value) {
  return String(value || "").toLocaleLowerCase().replace(/\s+/g, "");
}
function matchesNameFilter(row, query = nameFilterValue()) {
  const needle = normalizeListName(query);
  if (!needle) return true;
  return [row?.name, row?.ticker].some(value => normalizeListName(value).includes(needle));
}
function holdingChangePct(row) {
  return Number.isFinite(row.change_pct) ? row.change_pct : null;
}
// 연장 정렬은 실제 연장가가 온 종목과 그렇지 않은 종목을 먼저 두 묶음으로 나눈다.
// listSortValue는 연장가가 없으면 정규장 등락으로 대신하므로 그 값만으로는 구분되지 않는다.
function hasExtendedQuote(row) {
  return optionalNumber(row?.extended_change_pct) !== null;
}
// 연장 정렬의 묶음 순서(정렬 방향과 무관): 연장가 있음 → 연장가 없이 정규장 진행 중(유럽 등)
// → 연장가 없고 정규장이 끝났거나 휴장(일본 등). 장 상태는 서버가 붙인 등락 배지
// (change_session_note: 진행 중이면 없음, '종'·'휴'면 있음)로 판단한다(2026-10-06 사용자 지시).
function extendedSortTier(row) {
  if (hasExtendedQuote(row)) return 0;
  return row?.change_session_note ? 2 : 1;
}
function listSortValue(row, key) {
  if (key === "extended_change_pct") {
    // The extended column is a percentage, not a currency-denominated unit price.
    // Missing extended quotes still participate using their regular-session move.
    return optionalNumber(row?.extended_change_pct)
      ?? optionalNumber(row?.regular_change_pct)
      ?? optionalNumber(row?.display_change_pct)
      ?? optionalNumber(row?.change_pct);
  }
  return row?.[key];
}
function holdingChangeBasePrice(row) {
  const currentPrice = optionalNumber(row.current_price);
  const extendedPrice = optionalNumber(row.extended_price);
  const extendedBasePrice = optionalNumber(row.extended_base_price);
  // 연장가가 평가액에 반영된 상태면 등락 기준가를 정규장 종가로 잡는다.
  // 미국·한국(NXT) 어느 쪽이 반영됐든 동일하게 처리한다.
  const extendedApplied = data?.us_market?.include_extended || data?.kr_market?.include_extended;
  if (
    extendedApplied &&
    currentPrice !== null &&
    extendedPrice !== null &&
    extendedBasePrice !== null &&
    currentPrice === extendedPrice
  ) {
    return extendedBasePrice;
  }
  return optionalNumber(row.regular_previous_price) ?? optionalNumber(row.previous_price);
}
function isHolidayPreviousSession(row) {
  return row?.change_session_note?.kind === "holiday_previous_session";
}
function holdingChangeKrw(row, fxAdjusted = fxAdjustedEnabled()) {
  const qty = optionalNumber(row.qty);
  const currentPrice = optionalNumber(row.current_price);
  // 휴장일에는 신규 체결가가 없으므로 현지통화 가격 손익은 0이다.
  // 환율 적용 시에만 같은 수량·가격에 대한 당일 환율 변동분을 남긴다.
  const previousPrice = isHolidayPreviousSession(row) ? currentPrice : holdingChangeBasePrice(row);
  if (
    qty === null ||
    currentPrice === null ||
    previousPrice === null
  ) return null;
  const rate = krwRate(row);
  if (fxAdjusted && row.currency !== "KRW") {
    const previousFxRate = optionalNumber(row.previous_fx_rate);
    if (previousFxRate !== null) {
      return qty * (currentPrice * rate - previousPrice * previousFxRate);
    }
  }
  return qty * (currentPrice - previousPrice) * rate;
}
function holdingUnitKrw(row) {
  const price = Number(row.current_price);
  if (!Number.isFinite(price)) return null;
  return price * krwRate(row);
}
function hasPosition(row) {
  return Number(row?.qty) > 0;
}
function accountChangeMarkup(stats) {
  if (!stats || !Number.isFinite(stats.change_krw) || !Number.isFinite(stats.previous_krw) || stats.previous_krw === 0) return "";
  const change = stats.change_krw;
  const pct = change / stats.previous_krw * 100;
  const { cls, arrow } = changeDirection(change);
  return `<span class="account-change ${cls}" title="전일 대비"><span aria-hidden="true">${arrow}</span>${krwShort(Math.abs(change))} · ${pctFmt.format(Math.abs(pct))}%</span>`;
}
function normalizeSelection(accounts) {
  if (selectionMode !== "all" && selectedAccounts.size === accounts.length && accounts.length > 0) {
    selectedAccounts.clear();
    selectionMode = "all";
  }
}
function flattenHoldings() {
  return flattenAccounts().flatMap(a => a.holdings.map(h => ({
    ...h,
    accountId: a.id,
    accountName: a.name,
    accountKind: h.account_kind || a.kind,
    assetClass: h.asset_class,
    memberName: a.memberName
  })));
}
function tickerAssetClass(ticker, name, category) {
  const upperName = String(name || "").toUpperCase();
  const upperTicker = String(ticker || "").toUpperCase();
  const nameTokens = new Set(upperName.split(/[^A-Z0-9]+/).filter(Boolean));
  if (category === "crypto" || upperTicker === "BTC") return "crypto";
  if (category === "index") return "index";
  if (["ARKG", "ARKK", "QLD", "TQQQ", "SQQQ", "SOXL", "SOXS", "SPY", "VOO", "VTI", "IVV", "QQQ", "DIA", "IWM", "SCHD", "1629.T", "200A.T"].includes(upperTicker)) return "etf";
  if (["KODEX", "TIGER", "ACE", "SOL", "ETF", "ISHARES", "PROSHARES", "DIREXION"].some(token => nameTokens.has(token))) return "etf";
  return "stock";
}

function watchlistRowForAccount(tickerMeta, account) {
  const price = Number(tickerMeta.current_price);
  const currentPrice = Number.isFinite(price) ? price : null;
  const previous = Number(tickerMeta.previous_price);
  const previousPrice = Number.isFinite(previous) ? previous : null;
  const fallbackChange = currentPrice != null && previousPrice ? currentPrice - previousPrice : null;
  const serverChange = Number(tickerMeta.change);
  const serverChangePct = Number(tickerMeta.change_pct);
  const change = Number.isFinite(serverChange) ? serverChange : fallbackChange;
  const changePct = Number.isFinite(serverChangePct)
    ? serverChangePct
    : fallbackChange != null && previousPrice ? fallbackChange / previousPrice * 100 : null;
  const currency = tickerMeta.currency || "USD";
  const fxRate = Number(data?.fx?.[currency] || 1);
  const assetClass = tickerAssetClass(tickerMeta.ticker, tickerMeta.name, tickerMeta.category);
  return {
    is_watchlist: true,
    ticker: tickerMeta.ticker,
    name: tickerMeta.name || tickerMeta.ticker,
    category: tickerMeta.category || null,
    sector: tickerMeta.sector || null,
    qty: null,
    avg_price: null,
    invested: null,
    currency,
    accountId: account?.id || "__watch",
    accountName: account?.name || "관리종목",
    accountKind: account?.kind || "watch",
    assetClass,
    memberName: account?.memberName || "Watchlist",
    current_price: currentPrice,
    price_date: tickerMeta.price_date || null,
    previous_price: previousPrice,
    previous_date: tickerMeta.previous_date || null,
    change_session_note: tickerMeta.change_session_note || null,
    change,
    change_pct: changePct,
    change_krw_pct: Number.isFinite(Number(tickerMeta.change_krw_pct)) ? Number(tickerMeta.change_krw_pct) : null,
    extended_change_pct: tickerMeta.extended_change_pct ?? null,
    fx_rate: fxRate,
    previous_fx_rate: Number.isFinite(Number(tickerMeta.previous_fx_rate)) ? Number(tickerMeta.previous_fx_rate) : fxRate,
    value: null,
    value_krw: null,
    price_source: tickerMeta.price_source || null,
    next_earnings_date: tickerMeta.next_earnings_date || null,
    logo: tickerMeta.logo || { kind: assetClass, text: String(tickerMeta.ticker).slice(0, 2).toUpperCase(), url: null },
  };
}

function visibleAccounts() {
  const accounts = flattenAccounts();
  return selectionMode === "all" ? accounts : accounts.filter(a => selectedAccounts.has(a.id));
}
function holdingsForAccount(accountId) {
  const account = flattenAccounts().find(a => a.id === accountId);
  return account ? account.holdings.map(h => ({ ...h, accountId: account.id, accountName: account.name, memberName: account.memberName })) : [];
}
function findTradeHolding() {
  const accountId = document.getElementById("tradeAccount")?.value || selectedTrade.accountId;
  const ticker = (document.getElementById("tradeTicker")?.value || selectedTrade.ticker || "").trim().toUpperCase();
  return holdingsForAccount(accountId).find(h => h.ticker.toUpperCase() === ticker);
}
let tickerMetaSource = null;
let tickerMetaIndex = new Map();

function findTickerMeta(ticker) {
  const key = String(ticker || "").trim().toUpperCase();
  const source = data?.tickers;
  if (tickerMetaSource !== source) {
    tickerMetaSource = source;
    tickerMetaIndex = new Map((source || []).map(row => [String(row.ticker || "").toUpperCase(), row]));
  }
  return tickerMetaIndex.get(key);
}
function currentPriceForTicker(ticker) {
  const key = String(ticker || "").trim().toUpperCase();
  const holding = flattenHoldings().find(h => String(h.ticker || "").toUpperCase() === key);
  const meta = findTickerMeta(key);
  const row = holding || meta || {};
  const includeExtended = Boolean(data?.us_market?.include_extended || data?.kr_market?.include_extended);
  if (includeExtended && row.extended_price != null) return Number(row.extended_price);
  if (row.current_price != null) return Number(row.current_price);
  return null;
}

function aggregateRows(rows) {
  const grouped = new Map();
  rows.forEach(r => {
    const key = `${r.ticker}|${r.currency}`;
    if (!grouped.has(key)) {
      grouped.set(key, {
        ...r,
        qty: 0,
        value: 0,
        value_krw: 0,
        change_krw: 0,
        change: r.change,
        change_pct: r.change_pct,
        current_price_krw: r.current_price_krw,
        cost_basis: null,
        has_position: false,
        memberSet: new Set(),
        accountSet: new Set()
      });
    }
    const g = grouped.get(key);
    if (hasPosition(r)) {
      g.qty += r.qty || 0;
      g.value += r.value || 0;
      g.value_krw += r.value_krw || 0;
      g.change_krw += r.change_krw || 0;
      if (r.cost_basis != null) g.cost_basis = (g.cost_basis || 0) + r.cost_basis;
      g.has_position = true;
    }
    g.memberSet.add(r.memberName);
    g.accountSet.add(r.accountName);
  });
  return Array.from(grouped.values()).map(r => {
    const members = Array.from(r.memberSet);
    const accounts = Array.from(r.accountSet);
    delete r.memberSet;
    delete r.accountSet;
    const positionFields = r.has_position ? {} : {
      qty: null,
      cost_basis: null,
      value: null,
      value_krw: null,
      change_krw: null,
      weight_pct: null,
    };
    return {
      ...r,
      ...positionFields,
      memberName: members.length > 2 ? `${members.length}명` : members.join(", "),
      accountName: accounts.length > 2 ? `여러 계좌 ${accounts.length}개` : accounts.join(", ")
    };
  });
}

function renderSummary() {
  renderUsPriceControl();
  renderHeroSummaryPage();
}

function usExtendedEnabled() {
  return document.getElementById("usExtendedToggle").checked;
}

function krExtendedActive() {
  // NXT 프리(08:00~08:50)·애프터(15:30~20:00)마켓 — 서버가 세션을 판정한다.
  return Boolean(data?.kr_market?.is_extended);
}

function isExtendedCandidateRow(row) {
  // 연장(프리·애프터) 시세가 존재할 수 있는 행인가.
  if (isIndexRow(row)) return false;
  // 세션이 끝난 뒤에도 직전 세션의 확정 연장가가 남아 있으면 계속 노출한다.
  if (row?.extended_change_pct != null) return true;
  const ticker = String(row?.ticker || "");
  // 미국: 거래통화 USD + 접미사 없는 티커(.DE/.T/.KS 등이 아닌)
  if (String(row?.currency || "") === "USD" && !ticker.includes(".")) return true;
  // 한국 개별주: NXT 연장 세션에만. ETF는 NXT 미상장이라 제외한다.
  if (krExtendedActive() && /\.(KS|KQ)$/.test(ticker)) {
    return (row.assetClass || row.asset_class) !== "etf";
  }
  return false;
}

function hasExtendedRows() {
  // 현재 화면(계좌 선택분 또는 관심그룹)에 연장 대상이 하나도 없으면
  // 연장 토글은 아무것도 바꾸지 못하므로 감춘다.
  // 차트를 보는 중이면 목록이 아니라 그 종목이 기준이다.
  if (chartTicker) {
    const meta = findTickerMeta(chartTicker);
    return Boolean(meta) && isExtendedCandidateRow(meta);
  }
  const rows = interestModeActive() ? interestBaseRows() : filteredRows();
  return rows.some(isExtendedCandidateRow);
}

function renderUsPriceControl() {
  const market = data?.us_market || {};
  const krMarket = data?.kr_market || {};
  const control = document.getElementById("usPriceControl");
  const toggle = document.getElementById("usExtendedToggle");
  const status = document.getElementById("usMarketStatus");
  // 시장 상태 표시는 갱신 타이머와 분리한다. 주기적 조회는 상단 설정 한 곳에서만 관리.
  // 토글 체크 상태는 보존 — 대상이 다시 보이면 그대로 복귀한다.
  control.classList.toggle("hidden", !hasExtendedRows());
  const regular = Boolean(market.is_regular);
  const closed = Boolean(market.is_closed);
  const krActive = Boolean(krMarket.is_extended);
  // 미국이 정규장·휴장이어도 NXT 연장이 열려 있으면 토글은 살아 있어야 한다.
  const usInactive = regular || closed;
  const inactive = usInactive && !krActive;
  toggle.disabled = inactive;
  control.classList.toggle("disabled", inactive);
  control.classList.toggle("enabled", !inactive && toggle.checked);
  control.classList.toggle("market-closed", closed && !krActive);
  if (inactive && closed) {
    toggle.checked = false;
    control.classList.remove("enabled");
    status.textContent = `휴장 · ${market.reason || "전 거래일 종가"}`;
  } else if (inactive && regular) {
    toggle.checked = false;
    control.classList.remove("enabled");
    status.textContent = market.is_early_close ? `조기폐장 · 실시간 반영` : `정규장 · 실시간 반영`;
  } else if (usInactive && krActive) {
    // 한국만 연장 중 — 미국은 정규장이거나 휴장
    status.textContent = `NXT ${krMarket.label || "연장"} · ${toggle.checked ? "잔고 반영" : "표시만"}`;
  } else {
    const krNote = krActive ? ` + NXT ${krMarket.label || ""}`.trimEnd() : "";
    status.textContent = `장외${krNote} · ${toggle.checked ? "잔고 반영" : "표시만"}`;
  }
  renderHeroBasis();   // 위에서 토글이 잠기거나 풀리면 전광판 표시도 바뀐다
}

function renderCurrencyFilter() {
  if (!data) return;
  const saved = storageGet(detailStorage.currencyFilter) || "all";
  // 지금 보고 있는 목록(선택 계좌 또는 관심그룹)에 실제로 있는 통화만 노출한다.
  // 전 종목 기준으로 만들면 국내 계좌만 선택해도 USD·EUR가 남았다.
  const scopeRows = interestModeActive()
    ? interestBaseRows({ ignoreCurrency: true })
    : filteredRows({ ignoreCurrency: true });
  const currencies = Array.from(new Set(scopeRows.map(row => row.currency).filter(Boolean)))
    .sort((a, b) => {
    const order = { KRW: 0, USD: 1, JPY: 2, EUR: 3 };
    return (order[a] ?? 99) - (order[b] ?? 99) || String(a).localeCompare(String(b));
  });
  selectedCurrency = currencies.includes(saved) ? saved : "all";
  renderCurrencySegments(currencies, selectedCurrency);
  syncFilterToggleControls();
}

// PC·모바일 모두 바로 고르는 버튼으로 보인다(모바일은 '필터'를 펼쳤을 때). 통화가 하나뿐이면 고를 것이 없어 숨긴다(CSS).
function renderCurrencySegments(currencies, selected) {
  const segments = document.getElementById("currencySegments");
  if (!segments) return;
  segments.innerHTML = ["all", ...currencies].map(value => {
    const active = value === selected;
    return `<button class="seg-btn${active ? " active" : ""}" type="button" data-currency="${esc(value)}" aria-pressed="${active}">${value === "all" ? "전체" : esc(value)}</button>`;
  }).join("");
  segments.classList.toggle("single-option", currencies.length < 2);
}

// ── 가로 스크롤 오버레이 화살표 (PC 전용, CSS가 모바일에서 숨김) ──────────
// .table-wrap은 스크롤 컨테이너라 그 안에 absolute를 두면 내용과 함께 밀린다.
// 바깥에 .table-scroll-shell을 씌우고 화살표를 그 위에 얹는다.
function initTableScrollNudges() {
  document.querySelectorAll(".table-wrap").forEach(wrap => {
    if (wrap.parentElement?.classList.contains("table-scroll-shell")) return;
    const shell = document.createElement("div");
    shell.className = "table-scroll-shell";
    wrap.parentElement.insertBefore(shell, wrap);
    shell.appendChild(wrap);
    shell.insertAdjacentHTML("beforeend", `
      <button type="button" class="table-scroll-nudge left hidden" data-scroll-nudge="-1" aria-label="왼쪽으로 스크롤" tabindex="-1">‹</button>
      <button type="button" class="table-scroll-nudge right hidden" data-scroll-nudge="1" aria-label="오른쪽으로 스크롤" tabindex="-1">›</button>
    `);
    wrap.addEventListener("scroll", () => syncTableScrollNudge(shell), { passive: true });
    if (typeof ResizeObserver === "function") {
      // 컬럼 숨김·정렬로 표 폭이 바뀌면 화살표 필요 여부도 달라진다
      new ResizeObserver(() => syncTableScrollNudge(shell)).observe(wrap);
    }
  });
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-scroll-nudge]");
    if (!button) return;
    const shell = button.closest(".table-scroll-shell");
    const wrap = shell?.querySelector(".table-wrap");
    if (!wrap) return;
    const step = Math.max(200, Math.round(wrap.clientWidth * 0.8));
    nudgeScrollLeft(wrap, wrap.scrollLeft + step * Number(button.dataset.scrollNudge));
    // scroll 이벤트는 프레임 구동에 묶여 있어 창이 비활성이면 발화하지 않는다.
    // 클릭 경로에서는 곧바로 화살표 상태를 맞춘다.
    syncTableScrollNudge(shell);
  });
  window.addEventListener("resize", syncTableScrollNudges);
  syncTableScrollNudges();
}

// 스크롤 이동은 scrollLeft 동기 할당으로만 한다. CSS scroll-behavior:smooth,
// scrollBy({behavior:"smooth"}), rAF 보간은 모두 프레임 구동에 의존해 창이
// 백그라운드·숨김 상태면 이동이 아예 일어나지 않는다(실측). 버튼이 조용히
// 먹지 않는 것보다 즉시 이동이 낫다.
function nudgeScrollLeft(wrap, target) {
  wrap.scrollLeft = Math.max(0, Math.min(target, wrap.scrollWidth - wrap.clientWidth));
}

function syncTableScrollNudge(shell) {
  const wrap = shell.querySelector(".table-wrap");
  const left = shell.querySelector(".table-scroll-nudge.left");
  const right = shell.querySelector(".table-scroll-nudge.right");
  if (!wrap || !left || !right) return;
  // 탭 전환으로 숨겨진 표(hidden)에는 화살표를 남기지 않는다
  const visible = !wrap.classList.contains("hidden") && Boolean(wrap.offsetParent);
  const max = wrap.scrollWidth - wrap.clientWidth;
  const scrollable = visible && max > 4;
  left.classList.toggle("hidden", !scrollable || wrap.scrollLeft <= 2);
  right.classList.toggle("hidden", !scrollable || wrap.scrollLeft >= max - 2);
}

function syncTableScrollNudges() {
  document.querySelectorAll(".table-scroll-shell").forEach(syncTableScrollNudge);
}

function syncMobileCollapsePanels() {
  document.getElementById("accountPanel")?.classList.toggle("mobile-collapsed", mobileAccountsCollapsed);
}

// 종목별 직전 렌더 현재가 — 가격 변동 셀 펄스 판정용
const priceFlashMap = new Map();

// ── 히어로 요약 (총 평가액 + 오늘 손익) ──
const heroSummaryPages = ["portfolio", "indexes", "fx"];
let heroSummaryPage = heroSummaryPages.includes(storageGet(heroSummaryStorage.page))
  ? storageGet(heroSummaryStorage.page) : "portfolio";

// 전광판에 일곱 칸(계좌 요약 · 지수 3 · 환율 3)이 한 줄로 들어가면 세 면을 모두 펼친다
// (2026-09-26 사용자 지시). 고정 폭이 아니라 '실제로 들어가는가'로 판정한다 — 합친 모드의
// 칸은 내용 폭 아래로 줄지 않으므로(minmax(max-content, 1fr)) 모자라면 가로로 넘친다.
// 값 자릿수·글꼴·사이드바 유무가 달라도 같은 기준이 맞는다. 모자라면 기존 캐러셀.
// 일곱 칸은 안 들어가도 계좌 요약 + 지수 3칸(또는 환율 3칸)이 들어가면 '부분 펼침'(2026-11-20 디자인 재검토 06):
// 계좌 요약은 늘 보이고 그 옆 묶음만 지수 ↔ 환율로 넘긴다. 클래스는 hero-combined(칸 배치 공유) + hero-partial,
// 환율을 보는 중이면 hero-partial-fx. 어느 묶음도 안 들어가면 예전 캐러셀.
function heroCombined() {
  const classes = document.getElementById("heroStrip")?.classList;
  return Boolean(classes?.contains("hero-combined") && !classes.contains("hero-partial"));
}
function heroPartial() {
  return Boolean(document.getElementById("heroStrip")?.classList.contains("hero-partial"));
}
const HERO_LAYOUT_CLASSES = ["hero-combined", "hero-partial", "hero-partial-fx"];
// 클래스를 잠깐 바꿔 넘침을 재고 원래대로 돌려놓는다. 같은 프레임 안의 동기 측정이라 화면에 깜빡이지 않는다.
function heroFitsWith(strip, classes) {
  const shell = document.getElementById("heroPageShell");
  if (!shell) return false;
  const saved = HERO_LAYOUT_CLASSES.filter(name => strip.classList.contains(name));
  HERO_LAYOUT_CLASSES.forEach(name => strip.classList.toggle(name, classes.includes(name)));
  const fits = shell.scrollWidth <= shell.clientWidth + 1;
  HERO_LAYOUT_CLASSES.forEach(name => strip.classList.toggle(name, saved.includes(name)));
  return fits;
}
function heroFitsPartial(strip) {
  return heroFitsWith(strip, ["hero-combined", "hero-partial"])
    && heroFitsWith(strip, ["hero-combined", "hero-partial", "hero-partial-fx"]);
}
function heroFitsCombined(strip) {
  return heroFitsWith(strip, ["hero-combined"]);
}
function syncHeroLayout() {
  const strip = document.getElementById("heroStrip");
  if (!strip) return;
  const combined = heroFitsCombined(strip);
  // 부분 펼침은 PC 배치에서만 — 980px 이하는 지수·환율 칸이 세 줄 배치라 합친 칸 규칙과 섞이지 않게 한다.
  const desktop = !window.matchMedia?.("(max-width: 980px)")?.matches;
  const partial = desktop && !combined && heroFitsPartial(strip);
  if (heroCombined() === combined && heroPartial() === partial) return;
  strip.classList.toggle("hero-combined", combined || partial);
  strip.classList.toggle("hero-partial", partial);
  applyHeroPageVisibility();
}

// step: +1 다음 면, -1 이전 면. 스와이프·가로 휠은 방향대로(2026-11-16 사용자 지시 — 예전엔 어느 쪽으로 밀어도 다음),
// 다음 버튼은 늘 +1. 끝에서는 반대쪽 끝으로 돈다.
function toggleHeroSummaryPage(step = 1) {
  if (heroCombined()) return; // 한 줄에 다 보이면 넘길 면이 없다
  // 부분 펼침은 계좌 요약이 늘 보이므로 지수 ↔ 환율 두 면만 돈다(저장된 '계좌' 면은 지수로 본다).
  const pages = heroPartial() ? ["indexes", "fx"] : heroSummaryPages;
  const current = Math.max(0, pages.indexOf(heroSummaryPage));
  const n = pages.length;
  const move = step < 0 ? -1 : 1;
  heroSummaryPage = pages[(current + move + n) % n];
  storageSet(heroSummaryStorage.page, heroSummaryPage);
  renderHeroSummaryPage();
}

function applyHeroPageVisibility() {
  const portfolioPage = document.getElementById("heroPortfolioPage");
  const indexPage = document.getElementById("heroIndexPage");
  if (!portfolioPage || !indexPage) return;
  const fxPage = document.getElementById("heroFxPage");
  const combined = heroCombined();
  const partial = heroPartial();
  const partialFx = partial && heroSummaryPage === "fx";
  document.getElementById("heroStrip")?.classList.toggle("hero-partial-fx", partialFx);
  [["portfolio", portfolioPage], ["indexes", indexPage], ["fx", fxPage]].forEach(([key, page]) => {
    if (!page) return;
    // 합친 모드에서 숨김이 남으면 inert가 지수·환율 링크 클릭까지 막는다.
    // 부분 펼침: 계좌 요약은 늘 보이고 지수·환율 중 하나만 보인다.
    const hidden = partial
      ? (key === "fx" ? !partialFx : key === "indexes" ? partialFx : false)
      : !combined && heroSummaryPage !== key;
    page.classList.toggle("hidden", hidden);
    page.setAttribute("aria-hidden", String(hidden));
    page.inert = hidden;
  });

  const nextLabel = partial
    ? (partialFx ? "주요 지수 보기" : "환율 보기")
    : {portfolio: "주요 지수 보기", indexes: "환율 보기", fx: "계좌 요약 보기"}[heroSummaryPage];
  const nextButton = document.getElementById("heroNext");
  if (nextButton) {
    nextButton.title = nextLabel;
    nextButton.setAttribute("aria-label", nextLabel);
  }
  // 페이지 점 — 현재 면 표시. 세 면이 있다는 걸 알리고 바로 이동도 한다.
  document.querySelectorAll("#heroDots .hero-summary-dot").forEach(dot => {
    const current = partial ? (partialFx ? "fx" : "indexes") : heroSummaryPage;
    dot.setAttribute("aria-current", String(dot.dataset.heroPage === current));
  });
}

const HERO_FX_UNITS = { JPY: 100 };   // 전광판 환율 표시 단위(기본 1) — 엔화는 100엔 관례

function renderHeroSummaryPage() {
  if (!document.getElementById("heroPortfolioPage") || !document.getElementById("heroIndexPage")) return;
  applyHeroPageVisibility();

  // Keep inactive pages populated too: their real height reserves space
  // before the user switches, including wrapping and font changes.
  document.querySelectorAll("[data-hero-index]").forEach(item => {
    const ticker = item.dataset.heroIndex;
    const meta = findTickerMeta(ticker);
    const price = meta?.current_price == null ? null : Number(meta.current_price);
    const changePct = meta?.change_pct == null ? null : Number(meta.change_pct);
    const valueEl = item.querySelector(".hero-index-value");
    const changeEl = item.querySelector(".hero-index-change");
    if (valueEl) valueEl.textContent = Number.isFinite(price) ? indexPriceText(ticker, price) : "조회불가";
    if (!changeEl) return;
    const { cls, arrow } = changeDirection(changePct);
    changeEl.className = `hero-index-change pct-chip ${cls}`;
    changeEl.textContent = Number.isFinite(changePct)
      ? `${arrow} ${pctFmt.format(Math.abs(changePct))}%`
      : "-";
  });
  document.querySelectorAll("[data-hero-fx]").forEach(item => {
    const currency = item.dataset.heroFx;
    // 엔화는 100엔 기준으로 보인다(2026-09-30 사용자 지시 — 1엔 기준이면 등락이 ▼ 0.03처럼 너무 작다).
    // 값·등락 금액 모두 같은 배율. 차트와 데이터는 1엔 기준 그대로다.
    const unit = HERO_FX_UNITS[currency] || 1;
    const rawPrice = data?.fx?.[currency];
    const price = rawPrice == null ? NaN : Number(rawPrice) * unit;
    const meta = findTickerMeta(`${currency}KRW`);
    // 환율 칸은 등락률이 아니라 전일 대비 '원' 금액으로 보인다(2026-09-30 사용자 지시 — 환율은
    // 몇 원 움직였는지가 읽기 쉽다). 등락률은 칸 툴팁에 함께 둔다. 지수 칸은 등락률 그대로.
    const changeAmount = meta?.change == null ? NaN : Number(meta.change) * unit;
    const changePct = meta?.change_pct == null ? NaN : Number(meta.change_pct);
    const valueEl = item.querySelector(".hero-index-value");
    const changeEl = item.querySelector(".hero-index-change");
    if (valueEl) valueEl.textContent = Number.isFinite(price) && price > 0 ? fmt2.format(price) : "조회불가";
    const pctNote = Number.isFinite(changePct) ? ` · 전일 대비 ${changePct > 0 ? "+" : changePct < 0 ? "−" : ""}${pctFmt.format(Math.abs(changePct))}%` : "";
    item.title = `${unit} ${currency} 기준 원화${pctNote}${data?.fx_updated ? ` · ${data.fx_updated} 갱신` : ""}`;
    if (!changeEl) return;
    const { cls, arrow } = changeDirection(changeAmount);
    changeEl.className = `hero-index-change pct-chip ${cls}`;
    changeEl.textContent = Number.isFinite(price) && price > 0 && Number.isFinite(changeAmount)
      ? `${arrow} ${fmt2.format(Math.abs(changeAmount))}` : "-";
  });
  syncHeroLayout();
}

function initHeroSummaryCarousel() {
  document.getElementById("heroNext")?.addEventListener("click", () => toggleHeroSummaryPage(1));
  document.getElementById("heroDots")?.addEventListener("click", event => {
    const page = event.target.closest?.(".hero-summary-dot")?.dataset.heroPage;
    if (!page || page === heroSummaryPage) return;
    heroSummaryPage = page;
    storageSet(heroSummaryStorage.page, heroSummaryPage);
    renderHeroSummaryPage();
  });

  const shell = document.getElementById("heroPageShell");
  if (shell) {
    let dragStart = null;
    let swiped = false;
    const clearDrag = () => { dragStart = null; };

    // 스와이프는 시작·끝 좌표만 있으면 된다. setPointerCapture는 쓰지 않는다 —
    // 캡처를 걸면 이어지는 click의 target이 캡처 요소(shell)로 바뀌어,
    // 칸 안의 링크를 눌러도 .ticker-link 위임이 링크를 못 찾는다(PC 무반응 원인).
    // pointerdown의 preventDefault도 같은 이유로 뺀다(뒤따르는 click이 사라진다).
    // 드래그 중 텍스트 선택은 .hero-page-shell의 user-select:none이 막는다.
    shell.addEventListener("pointerdown", event => {
      if (event.pointerType === "mouse" && event.button !== 0) return;
      dragStart = { pointerId: event.pointerId, x: event.clientX, y: event.clientY };
    });
    // 포인터가 판 밖에서 떨어져도 한 번의 스와이프로 끝나도록 window에서 받는다.
    window.addEventListener("pointerup", event => {
      if (!dragStart || dragStart.pointerId !== event.pointerId) return;
      if (heroCombined()) { clearDrag(); return; }
      const deltaX = event.clientX - dragStart.x;
      const deltaY = event.clientY - dragStart.y;
      clearDrag();
      if (Math.abs(deltaX) >= 36 && Math.abs(deltaX) > Math.abs(deltaY) * 1.15) {
        swiped = true;
        // 왼쪽으로 밀면(손가락이 왼쪽으로) 다음 면, 오른쪽으로 밀면 이전 면 — 사진 넘기기와 같은 방향.
        toggleHeroSummaryPage(deltaX < 0 ? 1 : -1);
      }
    });
    shell.addEventListener("pointercancel", clearDrag);
    // 링크 위에서 끌면 브라우저가 기본 링크 드래그를 시작해 포인터 시퀀스가
    // pointercancel로 끊긴다 → 스와이프가 먹지 않는다. 기본 드래그만 막는다
    // (pointerdown을 막으면 클릭까지 사라진다).
    shell.addEventListener("dragstart", event => event.preventDefault());
    // 스와이프로 면을 넘긴 직후 따라오는 click은 삼킨다 — 링크 위에서 끌었을 때
    // 면 전환과 차트 이동이 함께 일어나지 않게.
    shell.addEventListener("click", event => {
      if (!swiped) return;
      swiped = false;
      event.preventDefault();
      event.stopPropagation();
    }, true);

    let wheelDistance = 0;
    let wheelLocked = false;
    let wheelResetTimer = null;
    shell.addEventListener("wheel", event => {
      const horizontal = event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY);
      // 합친 모드에서 가로 휠을 막으면 PC 트랙패드의 가로 스크롤만 먹는다.
      if (!horizontal || heroCombined()) return;
      event.preventDefault();
      window.clearTimeout(wheelResetTimer);
      if (!wheelLocked) {
        wheelDistance += event.shiftKey ? event.deltaY : event.deltaX;
        if (Math.abs(wheelDistance) >= 32) {
          // 트랙패드 가로 스크롤: 오른쪽으로 넘기는 제스처(deltaX>0)가 다음 면.
          toggleHeroSummaryPage(wheelDistance > 0 ? 1 : -1);
          wheelLocked = true;
        }
      }
      wheelResetTimer = window.setTimeout(() => {
        wheelDistance = 0;
        wheelLocked = false;
      }, 180);
    }, { passive: false });
  }
  const strip = document.getElementById("heroStrip");
  if (strip && typeof ResizeObserver === "function") {
    // 전광판 폭은 부모가 정하고 모드 전환은 높이만 바꾸므로 판정이 되돌아 흔들리지 않는다.
    new ResizeObserver(syncHeroLayout).observe(strip);
  }
  renderHeroSummaryPage();
}

// '2026-12-24 07:38 KST' → '07:38 기준', 오늘이 아니면 '12/23 20:05 기준'(2026-12-24)
function priceAsOfText(updatedAt, today = todayLocal()) {
  const [, date, time] = String(updatedAt || "").match(/^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})/) || [];
  if (!time) return "";
  return `${date === today ? "" : `${date.slice(5).replace("-", "/")} `}${time} 기준`;
}

// 전광판 금액의 계산 조건(2026-12-31): 장외 시세가 평가액에 들어갔는지, 오늘 손익에 환율 변동이 들어갔는지.
// 선택한 계좌에 해당 종목이 없거나 연장 토글이 의미 없는 때(정규장·휴장)는 그 표시를 뺀다. 계산은 바꾸지 않는다.
function heroBasisItems(rows = filteredRows({ ignoreCurrency: true })) {
  const items = [];
  const toggle = document.getElementById("usExtendedToggle");
  if (!toggle?.disabled && rows.some(isExtendedCandidateRow)) {
    items.push(usExtendedEnabled()
      ? { on: true, text: "연장 반영", title: "장외(프리·애프터) 시세를 평가액에 반영" }
      : { on: false, text: "연장 표시만", title: "장외(프리·애프터) 시세는 표시만 — 평가액은 정규장 가격 기준" });
  }
  if (rows.some(row => row.currency && row.currency !== "KRW")) {
    items.push(fxAdjustedEnabled()
      ? { on: true, text: "환율 반영", title: "오늘 손익에 환율 변동을 포함(보기 설정의 환율 적용)" }
      : { on: false, text: "환율 제외", title: "오늘 손익은 주가 변동만 — 평가액은 늘 현재 환율로 환산" });
  }
  return items;
}
function renderHeroBasis() {
  const host = document.getElementById("heroBasis");
  if (!host) return;
  host.innerHTML = heroBasisItems().map(item =>
    `<span class="hero-basis-item${item.on ? " on" : ""}" title="${esc(item.title)}">${item.text}</span>`).join("");
}

// 값은 renderAccounts와 동일 기준(보유분 고정, 표 필터 무관)으로 현재 선택 계좌 합계.
function updateHeroSummary(byAccount, totalStats, accounts) {
  const valueEl = document.getElementById("heroValue");
  const changeEl = document.getElementById("heroChange");
  if (!valueEl || !changeEl) return;
  let value = 0;
  let change = 0;
  let label = "총 평가액 · 전체 계좌";
  if (selectionMode === "all") {
    value = totalStats.value_krw;
    change = totalStats.change_krw;
  } else {
    const selected = accounts.filter(a => isAccountSelected(a.id));
    selected.forEach(a => {
      const stat = byAccount.get(a.id);
      if (!stat) return;
      value += stat.value_krw || 0;
      change += stat.change_krw || 0;
    });
    label = selected.length === 1
      ? `총 평가액 · ${selected[0].memberName} ${selected[0].name}`
      : `총 평가액 · ${selected.length}개 계좌`;
  }
  valueEl.setAttribute("aria-label", label);
  const asOfEl = document.getElementById("heroAsOf");
  if (asOfEl) asOfEl.textContent = priceAsOfText(data?.price_updated_at);
  renderHeroBasis();
  valueEl.textContent = krw(value);
  const previous = value - change;
  const pct = previous > 0 ? (change / previous) * 100 : null;
  const { cls, arrow } = changeDirection(change);
  changeEl.className = `hero-change ${cls}`;
  changeEl.textContent = `${arrow} ${krw(Math.abs(change))}${
    pct == null ? "" : ` · ${pct > 0 ? "+" : pct < 0 ? "−" : ""}${pctFmt.format(Math.abs(pct))}%`
  }`;
  renderHeroSummaryPage();
}

// 계좌별 평가액·당일 손익 합계(byAccount)와 전체 합계(totalStats). 실제 보유 수량이 있는 행만 센다.
function accountTotals() {
  const rows = filteredRows({ ignoreAccount: true, ignoreAggregate: true, ignoreCurrency: true });
  const byAccount = new Map();
  rows.forEach(r => {
    const current = byAccount.get(r.accountId) || { value_krw: 0, change_krw: 0, previous_krw: 0, count: 0 };
    const changeKrw = r.change_krw;
    const valueKrw = r.value_krw || 0;
    current.value_krw += r.value_krw || 0;
    if (changeKrw !== null && Number.isFinite(valueKrw)) {
      current.change_krw += changeKrw;
      current.previous_krw += valueKrw - changeKrw;
    }
    current.count += 1;
    byAccount.set(r.accountId, current);
  });
  const totalStats = Array.from(byAccount.values()).reduce(
    (acc, item) => {
      acc.value_krw += item.value_krw || 0;
      acc.change_krw += item.change_krw || 0;
      acc.previous_krw += item.previous_krw || 0;
      return acc;
    },
    { value_krw: 0, change_krw: 0, previous_krw: 0 }
  );
  return { byAccount, totalStats };
}

// 사이드바 계좌 목록 — 전체 단추와 종류 묶음(해외주식·한국개별주·연금·기타·비트코인).
function accountListMarkup(accounts, byAccount, totalStats) {
  const total = {
    id: "all",
    name: "전체 계좌",
    memberName: "All",
    value_krw: totalStats.value_krw,
    holdings: []
  };
  const accountButton = a => `
    <button class="account ${isAccountSelected(a.id) ? "active" : ""}" data-account="${a.id}" aria-pressed="${isAccountSelected(a.id)}">
      <span class="name">${esc(a.memberName)} · ${esc(a.name)}</span>
      <span class="meta"><span>${krw(accountTotal(a, byAccount))}</span>${accountChangeMarkup(byAccount.get(a.id))}</span>
    </button>
  `;
  const groups = [
    { key: "overseas", label: "해외주식" },
    { key: "kr_individual", label: "한국개별주" },
    { key: "pension", label: "연금" },
    { key: "other", label: "기타" },
    { key: "bitcoin", label: "비트코인" }
  ];
  const totalButton = `
    <button class="account ${selectionMode === "all" ? "active" : ""}" data-account="all" aria-pressed="${selectionMode === "all"}">
      <span class="name">All · 전체 계좌</span>
      <span class="meta"><span>${krw(total.value_krw)}</span>${accountChangeMarkup(totalStats)}</span>
    </button>
  `;
  const groupHtml = groups.map(group => {
    const groupAccounts = accounts.filter(a => accountGroupKey(a) === group.key);
    if (groupAccounts.length === 0) return "";
    const selectedCount = groupAccounts.filter(a => isAccountSelected(a.id)).length;
    const isFull = selectedCount === groupAccounts.length;
    const isPartial = selectedCount > 0 && !isFull;
    const action = isFull ? "해제" : "선택";
    return `
      <div class="account-group">
        <button class="group-head ${isPartial ? "partial" : ""}" data-group="${group.key}">
          <span>${group.label} · <span class="account-count">${selectedCount}/${groupAccounts.length}</span></span>
          <span class="group-action">${action}</span>
        </button>
        ${groupAccounts.map(accountButton).join("")}
      </div>
    `;
  }).join("");
  return totalButton + groupHtml;
}

// 계좌 선택이 바뀐 뒤: 선택을 정리·저장하고 화면과 거래내역을 다시 받는다.
function accountSelectionChanged(accounts) {
  normalizeSelection(accounts);
  saveAccountSelection();
  render();
  if (performanceChartOpen) openPerformanceChart();
  loadTransactions().catch(showTradeError);
}

// 계좌 단추(하나씩 켜고 끄기)와 묶음 머리(묶음 통째로 켜고 끄기).
function bindAccountButtons(accounts) {
  document.querySelectorAll(".account").forEach(btn => {
    btn.addEventListener("click", () => {
      const id = btn.dataset.account;
      if (id === "all") {
        selectedAccounts.clear();
        selectionMode = "all";
      } else if (selectedAccounts.has(id)) {
        selectionMode = "custom";
        selectedAccounts.delete(id);
      } else {
        const wasAllSelected = selectionMode === "all";
        selectionMode = "custom";
        if (wasAllSelected) {
          selectedAccounts = new Set(accounts.map(a => a.id));
          selectedAccounts.delete(id);
        } else {
          selectedAccounts.add(id);
        }
      }
      accountSelectionChanged(accounts);
    });
  });
  document.querySelectorAll(".group-head").forEach(btn => {
    btn.addEventListener("click", () => {
      const group = btn.dataset.group;
      const groupIds = accounts.filter(a => accountGroupKey(a) === group).map(a => a.id);
      if (selectionMode === "all") {
        selectedAccounts = new Set(accounts.map(a => a.id));
        selectionMode = "custom";
      }
      const allSelected = groupIds.every(id => selectedAccounts.has(id));
      groupIds.forEach(id => {
        if (allSelected) selectedAccounts.delete(id);
        else selectedAccounts.add(id);
      });
      accountSelectionChanged(accounts);
    });
  });
}

function renderAccounts() {
  const { byAccount, totalStats } = accountTotals();
  const accounts = flattenAccounts().filter(a => byAccount.has(a.id));
  document.getElementById("accounts").innerHTML = accountListMarkup(accounts, byAccount, totalStats);
  updateHeroSummary(byAccount, totalStats, accounts);
  bindAccountButtons(accounts);
}

function filteredRows(options = {}) {
  const currencyFilter = currencyFilterValue();
  let rows = flattenHoldings().filter(r => (r.qty || 0) > 0);
  const fxAdjusted = fxAdjustedEnabled();
  if (!options.ignoreAccount && selectionMode !== "all") rows = rows.filter(r => selectedAccounts.has(r.accountId));
  if (!options.ignoreCurrency && currencyFilter !== "all") rows = rows.filter(r => r.currency === currencyFilter);
  const enrichRows = sourceRows => sourceRows.map(row => ({
      ...row,
      display_change_pct: holdingChangePct(row),
      change_krw: holdingChangeKrw(row, fxAdjusted),
      current_price_krw: holdingUnitKrw(row),
      cost_basis: Number(row.avg_price) > 0 && Number(row.qty) > 0 ? Number(row.avg_price) * Number(row.qty) : null,
      next_earnings_date: row.next_earnings_date || null
    }));
  rows = enrichRows(rows);
  if (!options.ignoreAggregate) rows = aggregateRows(rows);
  const totalKrw = rows.reduce((sum, row) => sum + (Number(row.value_krw) || 0), 0);
  rows = rows.map(row => ({
    ...row,
    weight_pct: totalKrw > 0 && Number.isFinite(row.value_krw) ? row.value_krw / totalKrw * 100 : null
  }));
  // 정렬은 여기서 하지 않는다 — sortRows(단일 진실 sortState) 한 곳에서만.
  // (과거엔 전역 sortKey/sortDir로 여기서도 정렬해 같은 행렬을 두 번
  //  정렬했고, 두 상태가 어긋나면 화면이 옛 정렬로 그려지는 버그 온상이었다)
  return rows;
}

// 값이 없으면 정렬 방향과 무관하게 맨 뒤로 보내는 키 — 계좌표·관심목록이 이 한 목록을 쓴다.
// 예전엔 두 표가 목록을 따로 들고 있어 같은 열이 표마다 반대로 정렬됐다(이격 오름차순이
// 관심목록에서만 빈 값을 맨 위로, 실적일 오름차순이 계좌표에서만 빈 값을 맨 위로).
const MISSING_LAST_SORT_KEYS = new Set([
  "extended_change_pct", "next_earnings_date", "trend_return", "trend_deviation", "trend_strength", "trend10_return", "trend10_deviation", "trend10_strength", "ma20_pct", "ma50_pct", "ma200_pct",
]);
function sortValueMissing(value, key) {
  // 실적일은 날짜 문자열이라 빈 문자열·null이 곧 '없음'이다.
  if (key === "next_earnings_date") return !value;
  return value == null || !Number.isFinite(Number(value));
}
// 두 표가 공유하는 비교 함수 — 정렬 규칙은 여기 한 곳에만 둔다.
function compareListRows(a, b, key, dir) {
  const av = listSortValue(a, key), bv = listSortValue(b, key);
  // 연장가 있음 → 정규장 진행 중 → 장 종료·휴장 묶음 순으로 두고, 묶음 안에서 값으로 정렬한다.
  if (key === "extended_change_pct") {
    const aTier = extendedSortTier(a), bTier = extendedSortTier(b);
    if (aTier !== bTier) return aTier - bTier;
  }
  if (MISSING_LAST_SORT_KEYS.has(key)) {
    const aMissing = sortValueMissing(av, key), bMissing = sortValueMissing(bv, key);
    if (aMissing !== bMissing) return aMissing ? 1 : -1;
  }
  if (typeof av === "string" || typeof bv === "string") {
    return String(av ?? "").localeCompare(String(bv ?? ""), "ko-KR", { numeric: true, sensitivity: "base" }) * dir;
  }
  const an = av != null && Number.isFinite(Number(av)) ? Number(av) : -Infinity;
  const bn = bv != null && Number.isFinite(Number(bv)) ? Number(bv) : -Infinity;
  return (an - bn) * dir;
}

function sortRows(rows, tab = "detail") {
  const state = sortState[tab] || sortState.detail;
  rows.sort((a, b) => compareListRows(a, b, state.key, state.dir));
  return rows;
}

function syncFilterToggleControls() {
  [
    ["fxAdjustedToggle", "fxAdjustedControl"],
    ["interestHeldToggle", "interestHeldControl"],
    ["performanceDetailToggle", "performanceDetailControl"]
  ].forEach(([toggleId, controlId]) => {
    const toggle = document.getElementById(toggleId);
    const control = document.getElementById(controlId);
    if (toggle && control) control.classList.toggle("enabled", toggle.checked);
  });
  document.getElementById("nameFilterControl")?.classList.toggle("active", Boolean(nameFilterValue()));
  syncMobileFilterIndicator();
}

function syncMobileFilterIndicator() {
  const filterButton = document.getElementById("mobileFiltersToggle");
  if (filterButton) {
    const visible = id => !document.getElementById(id)?.classList.contains("hidden");
    const filtered = (visible("currencySegments") && currencyFilterValue() !== "all")
      || (visible("interestSectorControl") && document.getElementById("interestSectorButton")?.classList.contains("filtering"))
      || (visible("tagFilterControl") && document.getElementById("tagFilterButton")?.classList.contains("filtering"))
      || (visible("interestScreenButton") && document.getElementById("interestScreenButton")?.classList.contains("active"));
    // 무엇이 걸렸는지는 표 위 조건 줄(renderActiveConditions)이 보여 주므로 버튼은 색만 바꾼다.
    filterButton.classList.toggle("active", Boolean(filtered));
    filterButton.setAttribute("aria-label", filtered ? "필터(적용 중)" : "필터");
  }
}

function syncDetailTabs() {
  const showingChart = Boolean(chartTicker) || performanceChartOpen;
  const showingInterest = interestModeActive() && !showingChart;
  const showingFxInterest = showingInterest && interestGroupIsFx();
  document.getElementById("detailToolbarTools")?.classList.toggle("list-tools", !showingChart);   // 목록일 때만 두 줄로 나눈다(CSS)
  document.getElementById("mobileFiltersToggle")?.classList.toggle("hidden", showingChart || showingFxInterest);
  // 종목 차트의 툴바 종목명은 좁은 화면에서만 보인다(CSS). 성과는 제목 칸(performanceTitle)이 따로 있다.
  document.getElementById("listTitle")?.classList.toggle("hidden", performanceChartOpen);
  document.getElementById("detailTableWrap").classList.toggle("hidden", showingChart || showingInterest);
  document.getElementById("interestTableWrap").classList.toggle("hidden", showingChart || !showingInterest);
  document.getElementById("chartView").classList.toggle("hidden", !showingChart);
  document.getElementById("chartBack").classList.toggle("hidden", !showingChart);
  syncColumnPresetControl();
  // 종목 차트를 보는 동안 PC는 사이드바·전광판을 접어 차트에 폭과 높이를 준다(2026-11-20 디자인 재검토 04).
  // 성과 차트는 계좌 선택이 필요해 사이드바를 그대로 둔다. 숨김은 CSS(≥981px)가 맡는다.
  document.querySelector(".layout")?.classList.toggle("ticker-chart", Boolean(chartTicker) && !performanceChartOpen);
  // 구성종목·네이버 증권은 차트 밖 툴바에 있어 목록으로 돌아오면 직접 치운다
  if (!chartTicker && typeof clearChartExternalLinks === "function") clearChartExternalLinks();
  // 성과 차트는 아이콘·이름('% 성과')이 툴바 타이틀과 겹친다. 헤드 줄 전체를 숨겨
  // 범례 위(헤드 margin)와 아래 여백이 어긋나지 않게 한다.
  document.querySelector("#chartView .chart-head")?.classList.toggle("hidden", performanceChartOpen);
  document.querySelector("#chartView .chart-identity")?.classList.toggle("hidden", performanceChartOpen);
  document.getElementById("chartInterestOpen")?.classList.toggle("hidden", !chartTicker || performanceChartOpen);
  // 종목 '내역'은 관심목록 옆 툴바 버튼(2026-11-15 사용자 지시, 예전엔 차트 컨트롤의 거래 묶음)
  document.getElementById("chartTxHistoryOpen")?.classList.toggle("hidden", !chartTicker || performanceChartOpen);
  // 거래 입력은 지수·환율엔 없다(목록 표도 관심 전용 행엔 버튼이 없다)
  const chartCategory = chartTicker ? String(findTickerMeta(chartTicker)?.category || "").toLowerCase() : "";
  document.getElementById("chartTradeOpen")?.classList.toggle(
    "hidden", !chartTicker || performanceChartOpen || chartCategory === "index" || chartCategory === "fx"
  );
  document.getElementById("chartBottomControls")?.classList.toggle("hidden", !showingChart);
  // 성과차트는 컨트롤이 '부드럽게'와 기간뿐이라 감싸는 박스를 없앤다
  document.getElementById("chartBottomControls")?.classList.toggle("perf-mode", performanceChartOpen);
  // 실제 버튼 id는 chartIntervalToggle — 없는 id를 토글해 성과차트에 '일'이 남아 있었다
  // 단위 버튼은 종목·성과 차트 모두 보인다(성과는 2026-11-21부터) — 자세한 표시는 syncChartIntervalControl.
  document.getElementById("chartIntervalToggle")?.classList.toggle("hidden", !chartTicker && !performanceChartOpen);
  document.getElementById("chartDisplayControls")?.classList.toggle("hidden", !showingChart);
  document.getElementById("performanceDetailControl")?.classList.toggle("hidden", !performanceChartOpen);
  document.getElementById("performanceReturnMode")?.classList.toggle("hidden", !performanceChartOpen);
  syncDividendsPopup(showingChart || showingInterest);
  // 통계 지표 도움말 버튼은 통합 세부내역에서 노출
  document.getElementById("fxAdjustedControl")?.classList.toggle("hidden", showingFxInterest);
  document.getElementById("nameFilterControl")?.classList.toggle("hidden", showingChart);
  document.getElementById("currencySegments")?.classList.toggle("hidden", showingChart || showingFxInterest);
  document.getElementById("rowCount")?.classList.toggle("hidden", showingChart);
  document.getElementById("viewSettingsControl")?.classList.toggle("hidden", showingChart);
  if (showingChart) closeListPanels();
  // '보유만' 필터는 관심목록 페이지에서만 노출(환율 그룹 제외 — FX는 보유개념 없음)
  document.getElementById("interestHeldControl")?.classList.toggle("hidden", !showingInterest || showingFxInterest);
  const hideAssetType = !showingInterest || !interestAssetFilterAvailable();
  document.getElementById("interestAssetTypeToggle")?.classList.toggle("hidden", hideAssetType);
  document.getElementById("interestAssetTypeSegments")?.classList.toggle("hidden", hideAssetType);
  document.getElementById("interestScreenButton")?.classList.toggle("hidden", !showingInterest || showingFxInterest);
  const sectorControl = document.getElementById("interestSectorControl");
  if (!showingInterest) {
    sectorControl?.classList.add("hidden");
    closeInterestSectorPanel();
  }
  syncTagFilterControl();
  document.getElementById("chartNameEdit")?.classList.toggle("hidden", !chartTicker || performanceChartOpen);
  if (!chartTicker || performanceChartOpen) closeChartNameEditor();
  // '기타'(자동 분류 가상 그룹)는 직접 추가 불가, 찐관심은 종목명 앞 별로만 추가 → 추가 버튼 숨김
  document.getElementById("interestAddOpen")?.classList.toggle(
    "hidden",
    showingChart || !showingInterest || showingFxInterest || Boolean(activeInterestGroup()?.fixed || activeInterestGroup()?.favorite)
  );
  syncMobileFilterIndicator();
  // 탭·차트 전환으로 표가 숨겨지면 그 표의 스크롤 화살표도 함께 내린다
  syncTableScrollNudges();
}

function chartHref(ticker) {
  return `#chart=${encodeURIComponent(ticker || "")}`;
}

function chartTickerFromHash() {
  const match = String(location.hash || "").match(/^#chart=(.+)$/);
  return match ? decodeURIComponent(match[1]).trim().toUpperCase() : "";
}

function performanceChartFromHash() {
  return String(location.hash || "") === "#performance";
}

function syncTransactionPanel() {
  // 차트 화면·관심목록·성과에서는 거래내역을 숨긴다. PC는 패널이 팝업 안에 있으므로 여는 버튼을 숨기고
  // 열려 있던 팝업은 닫는다(거래내역의 티커를 눌러 차트로 가는 경우).
  const blocked = Boolean(performanceChartOpen || chartTicker || interestModeActive());
  const panel = document.querySelector(".transaction-panel");
  const inPopup = Boolean(panel?.classList.contains("in-popup"));
  if (panel) panel.classList.toggle("hidden", blocked && !inPopup);
  document.getElementById("transactionsPopupOpen")?.classList.toggle("hidden", blocked);
  const modal = document.getElementById("transactionsModal");
  if (inPopup && blocked && modal?.open) modal.close();
}

let frozenColumnsFrame = 0;

// 표는 기본 12행까지만 보이고 나머지는 표 안에서 스크롤한다(2026-09-17 사용자 지시).
// 행 높이는 변수(--list-row-height)가 최소값일 뿐 내용에 따라 더 커져서(PC 45 → 47.5)
// CSS 계산식으로는 어긋난다 — 그려진 뒤 실측해서 맞춘다.
const LIST_VISIBLE_ROWS = 12;
function normalizeVisibleRows(value, fallback = LIST_VISIBLE_ROWS) {
  if (value == null || String(value).trim() === "" || !Number.isFinite(Number(value))) return fallback;
  return Math.max(1, Math.min(100, Math.round(Number(value))));
}
let selectedListVisibleRows = LIST_VISIBLE_ROWS;
// '자동'(2026-12-24): 표 아래 끝이 화면 아래 끝에 맞는 행 수. 기본은 꺼짐(12행), 숫자를 직접 넣으면 꺼진다.
let listRowsAuto = false;
const LIST_AUTO_MIN_ROWS = 5;
const LIST_AUTO_BOTTOM_GAP = 50;   // 표 아래 화면 여백(px) — 페이지 아래 여백까지 빼야 페이지가 스크롤되지 않는다

function autoListRows(wrap, rowHeight, headHeight) {
  const top = (wrap.getBoundingClientRect?.().top || 0) + (window.scrollY || 0);
  const room = (window.innerHeight || 0) - top - headHeight - 2 - horizontalScrollbarHeight(wrap) - LIST_AUTO_BOTTOM_GAP;
  return Math.max(LIST_AUTO_MIN_ROWS, Math.min(100, Math.floor(room / rowHeight)));
}

function setListVisibleRows(value) {
  selectedListVisibleRows = normalizeVisibleRows(value, selectedListVisibleRows);
  storageSet(detailStorage.visibleRows, String(selectedListVisibleRows));
  setListRowsAuto(false);
}

function syncListRowsControl(shown = selectedListVisibleRows) {
  const input = document.getElementById("visibleRowsInput");
  if (input && document.activeElement !== input) input.value = String(shown);
  const button = document.getElementById("visibleRowsAuto");
  button?.classList.toggle("active", listRowsAuto);
  button?.setAttribute("aria-pressed", String(listRowsAuto));
}

function setListRowsAuto(on) {
  listRowsAuto = on;
  storageSet(detailStorage.visibleRowsAuto, String(on));
  syncListRowsControl();
  syncTableViewportRows();
  if (typeof interestVirtual !== "undefined" && interestVirtual && interestModeActive()) {
    renderInterestRowsWindow(true);
    syncTableViewportRows();
  }
}

// ── 열 묶음 선택(2026-11-20 디자인 재검토 05, 묶음 정의는 app-interest-columns.js) ──
// 계좌표는 행 템플릿을 건드리지 않고, 헤더에서 잎 열의 순서를 읽어 '고른 묶음에 없는 열'을 숨기는 규칙을
// <style> 하나에 만든다(td는 nth-child, th는 data-leaf). 관심목록은 열 정의를 걸러 그리므로 여기서 할 일이 없다.
// 머리글은 처음 한 번만 읽는다 — 좁은 화면에서 열 순서를 바꾸면(arrangeDetailColumns) DOM 순서가 원래 열 번호와 달라진다.
let detailLeafCache = { wrap: null, leaves: [] };
function detailLeafColumns() {
  const wrap = document.getElementById("detailTableWrap");
  if (!wrap?.querySelectorAll) return [];
  if (detailLeafCache.wrap === wrap && detailLeafCache.leaves.length) return detailLeafCache.leaves;
  const sub = [...wrap.querySelectorAll("thead tr.detail-col-head > th")];
  const leaves = [];
  let subIndex = 0;
  wrap.querySelectorAll("thead tr.detail-group-head > th").forEach(th => {
    // 빈 열을 숨기면 묶음 제목의 colspan을 줄이므로(syncDetailColumnPreset) 원래 폭은 data-span에 둔다.
    if (th.hasAttribute("colspan") && !th.dataset.span) th.dataset.span = th.getAttribute("colspan");
    const span = Number(th.dataset.span || th.getAttribute("colspan")) || 0;
    if (!span) { leaves.push({ th }); return; }
    for (let i = 0; i < span; i += 1) leaves.push({ th: sub[subIndex++], groupTh: th });
  });
  const result = leaves.filter(leaf => leaf.th).map((leaf, index) => ({
    ...leaf,
    index: index + 1,
    group: leaf.groupTh?.dataset.detailGroup || "",
    start: leaf.th.classList.contains("group-start"),
    key: leaf.th.dataset.key || leaf.th.dataset.columnKey
      || (leaf.th.classList.contains("logo-col") ? "logo" : leaf.th.classList.contains("name-head") ? "name" : ""),
  }));
  detailLeafCache = { wrap, leaves: result };
  return result;
}
// 지금 묶음의 열 순서. 바꿀 것이 없으면(PC·'전체') null.
function detailColumnOrder(leaves = detailLeafColumns()) {
  const ordered = orderPresetColumns(leaves, effectiveColumnPreset("detail"), "detail");
  return ordered === leaves ? null : ordered;
}
// 머리글 두 행을 그 순서로 다시 놓는다. 묶음 제목은 그 묶음 첫 열의 자리에.
let detailHeadOrderKey = "";
function arrangeDetailHead(leaves, order) {
  const columns = order || leaves;
  const key = columns.map(leaf => leaf.index).join(",");
  if (!detailHeadOrderKey) detailHeadOrderKey = leaves.map(leaf => leaf.index).join(",");
  if (key === detailHeadOrderKey) return;
  detailHeadOrderKey = key;
  const top = leaves[0].th.parentElement;
  const sub = leaves.find(leaf => leaf.groupTh)?.th.parentElement;
  const starts = order ? presetGroupStarts(order, leaf => leaf.start) : leaves.map(leaf => leaf.start);
  columns.forEach((leaf, position) => {
    if (leaf.groupTh) {
      if (leaf.groupTh !== columns[position - 1]?.groupTh) top.append(leaf.groupTh);
      sub.append(leaf.th);
    } else top.append(leaf.th);
    leaf.th.classList.toggle("group-start", starts[position]);
  });
}
// 본문 행의 칸도 같은 순서로. 행 템플릿(detailRowMarkup)은 그대로 두고 그린 뒤에 옮긴다.
function arrangeDetailRows(order) {
  if (!order) return;
  const starts = presetGroupStarts(order, leaf => leaf.start);
  document.querySelectorAll("#holdings > tr").forEach(row => {
    if (row.cells.length !== order.length) return;   // 빈 결과 안내 줄
    const cells = [...row.cells];
    order.forEach((leaf, position) => {
      const cell = cells[leaf.index - 1];
      if (starts[position] !== leaf.start) cell.classList.toggle("group-start", starts[position]);
      row.append(cell);
    });
  });
}
// 요약 열(등락·수량·평가액…)과 거래 열은 값이 비어도 숨기지 않는다. 연장은 renderTable이 따로 다룬다.
const DETAIL_KEEP_EMPTY_COLUMNS = new Set(["logo", "name", "display_change_pct", "extended_change_pct", "current_price",
  "qty", "change_krw", "value_krw", "weight_pct", "trade"]);
const DETAIL_CONSENSUS_KEYS = new Set(["target_price", "upside_pct", "dispersion_pct", "buy_strength", "rating_rank"]);
// 보이는 종목 전부가 값이 없는 지표 열 — 연금 계좌처럼 ETF만 고르면 밸류·수익성·성장·재무 등이 통째로 빈다
// (2026-11-28 사용자 지시). 규칙은 관심목록과 같다(hasInterestColumnValue). 통계·컨센서스가 다 오기 전에는
// 숨기지 않는다 — 도착하며 열이 생겼다 사라지는 깜빡임 방지.
function emptyDetailColumnKeys(leaves, rows) {
  if (!Array.isArray(rows) || !rows.length) return new Set();
  const statsReady = rows.every(row => !row.ticker || statsData[row.ticker]);
  const quotesReady = rows.every(row => !consensusCandidate(row)
    || quoteFetchedTickers.has(String(row.ticker || "").toUpperCase()));
  return new Set(leaves
    .filter(leaf => leaf.key && !DETAIL_KEEP_EMPTY_COLUMNS.has(leaf.key))
    .filter(leaf => (DETAIL_CONSENSUS_KEYS.has(leaf.key) ? quotesReady : statsReady)
      && !rows.some(row => hasInterestColumnValue(row, leaf.key)))
    .map(leaf => leaf.key));
}
function syncDetailColumnPreset(rows = []) {
  const leaves = detailLeafColumns();
  if (!leaves.length || !document.head?.appendChild) return;
  let style = document.getElementById("detailColumnPresetStyle");
  if (!style) {
    style = document.createElement("style");
    style.id = "detailColumnPresetStyle";
    document.head.appendChild(style);
  }
  const preset = effectiveColumnPreset("detail");
  // 묶음을 고르면 열이 몇 개뿐이라 표의 최소 폭(660px) 규칙을 푼다 — 그대로 두면 남은 열이 그 폭을 나눠 가져 벌어진다.
  document.getElementById("detailTableWrap")?.classList.toggle("column-preset", preset !== "all");
  const empty = emptyDetailColumnKeys(leaves, rows);
  const hidden = leaves.filter(leaf => empty.has(leaf.key)
    || (preset !== "all" && !columnInPreset(leaf.key, preset, "detail")));
  const order = detailColumnOrder(leaves);
  arrangeDetailHead(leaves, order);
  const positions = new Map((order || leaves).map((leaf, index) => [leaf, index + 1]));
  const selectors = [];
  const groups = new Map();
  leaves.forEach(leaf => {
    leaf.th.dataset.leaf = String(leaf.index);
    if (leaf.groupTh) groups.set(leaf.groupTh, (groups.get(leaf.groupTh) || []).concat(leaf));
  });
  hidden.forEach(leaf => {
    selectors.push(`#detailTableWrap tbody td:nth-child(${positions.get(leaf)})`, `#detailTableWrap thead th[data-leaf="${leaf.index}"]`);
  });
  // 묶음 제목(배당·추세…)은 그 아래 열이 모두 숨을 때 함께 숨긴다.
  // 일부만 숨으면 colspan을 남은 열 수로 줄인다 — 그대로 두면 제목이 옆 묶음 위로 밀린다.
  groups.forEach((members, groupTh) => {
    const shown = members.filter(leaf => !hidden.includes(leaf)).length;
    if (!shown) {
      selectors.push(`#detailTableWrap thead th[data-detail-group="${groupTh.dataset.detailGroup}"]`);
    }
    const span = String(Math.max(1, shown));
    if (groupTh.getAttribute("colspan") !== span) groupTh.setAttribute("colspan", span);
  });
  // 열별 최소 폭(styles.css의 td:nth-child)은 원래 자리 기준이라, 자리가 바뀐 칸에서는 풀고 내용 폭에 맡긴다.
  const moved = leaves.filter(leaf => positions.get(leaf) !== leaf.index).map(leaf => `#detailTableWrap tbody td:nth-child(${positions.get(leaf)})`);
  const css = [selectors.length ? `${selectors.join(",\n")} { display: none; }` : "",
    moved.length ? `${moved.join(",\n")} { min-width: 0; }` : ""].filter(Boolean).join("\n");
  if (style.textContent !== css) style.textContent = css;
}
function syncColumnPresetControl() {
  const control = document.getElementById("columnPresetControl");
  const select = document.getElementById("columnPresetSelect");
  if (!control || !select) return;
  const showingChart = Boolean(chartTicker) || performanceChartOpen;
  const interest = interestModeActive();
  control.classList.toggle("hidden", showingChart);
  const table = interest ? "interest" : "detail";
  if (select.dataset.table !== table) {
    select.innerHTML = columnPresetOptions(table).map(preset => `<option value="${preset.key}">${esc(preset.label)}</option>`).join("");
    select.dataset.table = table;
  }
  select.value = activeColumnPreset(table);
  // PC는 통화 선택처럼 버튼 묶음(2026-11-20 사용자 지시) — 누르면 그 묶음 위치로 가로 스크롤하고,
  // 지금 보이는 묶음에 불이 들어온다(syncColumnPresetNavActive). 모바일은 줄 폭 때문에 선택 상자로 걸러 본다.
  const segments = document.getElementById("columnPresetSegments");
  if (segments) {
    segments.classList.toggle("hidden", control.classList.contains("hidden"));
    if (segments.dataset.table !== table) {
      segments.innerHTML = columnPresetNavOptions(table).map(preset =>
        `<button class="seg-btn" type="button" data-column-preset="${preset.key}" aria-pressed="false">${esc(preset.label)}</button>`).join("");
      segments.dataset.table = table;
    }
    syncColumnPresetNavActive();
  }
}
function columnPresetWrap(table) {
  return document.getElementById(table === "interest" ? "interestTableWrap" : "detailTableWrap");
}
// 묶음마다 첫 열의 헤더 칸. 보이지 않는 열(값이 없어 숨긴 연장 등)은 건너뛴다.
function columnPresetFirstHeads(table) {
  const wrap = columnPresetWrap(table);
  if (!wrap?.querySelector) return [];
  const columns = table === "interest"
    ? interestRenderedColumns.map(column => ({ key: column.key, group: column.group || "",
      th: wrap.querySelector(`thead th[data-interest-col="${column.index}"]`) }))
    : detailLeafColumns().map(leaf => ({ key: leaf.key, group: "", th: leaf.th }));
  const visible = columns.filter(column => column.th?.offsetParent && !COLUMN_PRESET_ALWAYS.has(column.key));
  return columnPresetNavOptions(table).map(preset => ({
    key: preset.key,
    th: (visible.find(column => column.key === COLUMN_PRESET_NAV_ANCHORS[preset.key])
      || visible.find(column => columnInPreset(column.key, preset.key, table, column.group)))?.th || null,
  })).filter(item => item.th);
}
// 그 묶음 첫 열이 틀고정 열(로고·종목명) 바로 오른쪽에 오는 가로 스크롤 값. '요약'은 맨 왼쪽.
function columnPresetScrollTargets(table) {
  const wrap = columnPresetWrap(table);
  if (!wrap?.getBoundingClientRect) return [];
  const box = wrap.getBoundingClientRect();
  const frozen = wrap.querySelector(table === "interest" ? 'thead th[data-interest-col="1"]' : "thead th.name-head");
  const frozenRight = frozen ? frozen.getBoundingClientRect().right - box.left : 0;
  const max = Math.max(0, wrap.scrollWidth - wrap.clientWidth);
  return columnPresetFirstHeads(table).map(item => ({
    key: item.key,
    left: item.key === "summary" ? 0
      : Math.max(0, Math.min(max, Math.round(wrap.scrollLeft + item.th.getBoundingClientRect().left - box.left - frozenRight))),
  }));
}
function scrollToColumnPreset(table, key) {
  const wrap = columnPresetWrap(table);
  const target = columnPresetScrollTargets(table).find(item => item.key === key);
  if (!wrap || !target) return;
  animateScrollLeft(wrap, target.left);
}
// 가로 스크롤을 짧게 움직인다. 브라우저의 scrollTo({behavior:"smooth"})는 이 표에서 짧은 거리를 자주 놓쳐
// (실측: 1030→1167이 제자리) 직접 프레임마다 옮기고, 끝에는 목표값을 확정한다. 움직임 줄이기 설정이면 바로 이동.
let columnPresetScrollAnimation = 0;
function animateScrollLeft(wrap, to, duration = 240) {
  cancelAnimationFrame(columnPresetScrollAnimation);
  const from = wrap.scrollLeft;
  if (window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches || Math.abs(to - from) < 2) {
    wrap.scrollLeft = to;
    return;
  }
  const start = performance.now();
  const step = now => {
    const t = Math.min(1, (now - start) / duration);
    const eased = 1 - (1 - t) ** 3;
    wrap.scrollLeft = from + (to - from) * eased;
    if (t < 1) columnPresetScrollAnimation = requestAnimationFrame(step);
    else syncColumnPresetNavActive();
  };
  columnPresetScrollAnimation = requestAnimationFrame(step);
  setTimeout(() => {   // 화면이 가려져 프레임이 멈춰도 목표 자리에는 닿게
    if (Math.abs(wrap.scrollLeft - to) > 1) { cancelAnimationFrame(columnPresetScrollAnimation); wrap.scrollLeft = to; }
    syncColumnPresetNavActive();
  }, duration + 200);
}
// 지금 틀고정 열 바로 오른쪽에 있는 묶음(스크롤 값이 그 묶음 시작을 지난 마지막 묶음)에 불을 켠다.
// 오른쪽 끝까지 밀었으면 끝에 걸린 묶음들 중 마지막.
function syncColumnPresetNavActive() {
  const segments = document.getElementById("columnPresetSegments");
  if (!segments || segments.classList.contains("hidden")) return;
  const table = segments.dataset.table || "detail";
  const wrap = columnPresetWrap(table);
  const targets = columnPresetScrollTargets(table);
  // 묶음 순서와 표의 열 순서가 다를 수 있어 '지난 것 중 가장 오른쪽'을 고른다.
  const scrolled = (wrap?.scrollLeft || 0) + 4;
  const passed = targets.filter(item => item.left <= scrolled).sort((a, b) => b.left - a.left);
  const current = passed[0]?.key || targets[0]?.key || "";
  segments.querySelectorAll("[data-column-preset]").forEach(button => {
    const on = button.dataset.columnPreset === current;
    button.classList.toggle("active", on);
    button.setAttribute("aria-pressed", String(on));
    button.disabled = !targets.some(item => item.key === button.dataset.columnPreset);   // 이 표에 그 묶음 열이 없다
  });
}
function initColumnPresetControl() {
  const select = document.getElementById("columnPresetSelect");
  if (!select) return;
  select.addEventListener("change", () => {
    setColumnPreset(select.dataset.table || "detail", select.value);
    // 열이 줄면 가로 스크롤 위치가 표 밖에 남는다 — 맨 왼쪽으로 돌린다.
    ["detailTableWrap", "interestTableWrap"].forEach(id => {
      const wrap = document.getElementById(id);
      if (wrap) wrap.scrollLeft = 0;
    });
    renderTable();
  });
  const segments = document.getElementById("columnPresetSegments");
  segments?.addEventListener("click", event => {
    const value = event.target.closest?.(".seg-btn")?.dataset.columnPreset;
    if (value) scrollToColumnPreset(segments.dataset.table || "detail", value);
  });
  // 스크롤이 멈추면(60ms) 다시 잰다 — 마지막 위치를 놓치지 않게 매번 미룬다(rAF는 가려진 창에서 멈췄다).
  let navTimer = 0;
  ["detailTableWrap", "interestTableWrap"].forEach(id => {
    document.getElementById(id)?.addEventListener("scroll", () => {
      clearTimeout(navTimer);
      navTimer = setTimeout(syncColumnPresetNavActive, 60);
    }, { passive: true });
  });
  // 좁은 화면과 PC는 기본 묶음과 '요약'의 구성이 다르다 — 폭이 그 경계를 넘으면 다시 맞춘다.
  window.matchMedia?.("(max-width: 980px)")?.addEventListener?.("change", () => {
    renderTable();
    if (document.getElementById("dividendsModal")?.open) renderDividendTable();
  });
  syncColumnPresetControl();
}

function initListVisibleRowsControl() {
  selectedListVisibleRows = normalizeVisibleRows(storageGet(detailStorage.visibleRows));
  listRowsAuto = storageGet(detailStorage.visibleRowsAuto) === "true";
  const input = document.getElementById("visibleRowsInput");
  if (!input) return;
  syncListRowsControl();
  document.getElementById("visibleRowsAuto")?.addEventListener("click", () => setListRowsAuto(!listRowsAuto));
  input.addEventListener("change", () => {
    setListVisibleRows(input.value);
    input.value = String(selectedListVisibleRows);
  });
  input.addEventListener("keydown", event => {
    if (event.key === "Enter") { event.preventDefault(); input.blur(); }
  });
}

// 가로 스크롤바는 상자 안쪽 높이를 차지한다 — 빼먹으면 마지막 행이 스크롤바에 가린다(2026-11-15 보고, PC 14px).
// 세로 스크롤바는 폭 0으로 숨기므로 offsetHeight − clientHeight − 위아래 테두리가 곧 가로 스크롤바 두께다.
function horizontalScrollbarHeight(wrap) {
  const scrollWidth = Number(wrap.scrollWidth) || 0;
  const clientWidth = Number(wrap.clientWidth) || 0;
  if (scrollWidth <= clientWidth) return 0;
  const style = typeof getComputedStyle === "function" ? getComputedStyle(wrap) : null;
  const borders = (parseFloat(style?.borderTopWidth) || 0) + (parseFloat(style?.borderBottomWidth) || 0);
  return Math.max(0, (Number(wrap.offsetHeight) || 0) - (Number(wrap.clientHeight) || 0) - borders);
}

function syncTableViewportRows() {
  document.querySelectorAll(".holdings-section .table-wrap").forEach(wrap => {
    const body = wrap.querySelector("tbody");
    // 관심목록 창 렌더링의 빈 행(spacer)은 높이가 수천 px라 건너뛴다.
    const row = body?.querySelector("tr:not(.virtual-spacer)");
    if (!row || !wrap.offsetParent) return;
    const head = wrap.querySelector("thead");
    const rowHeight = row.getBoundingClientRect().height;
    if (!rowHeight) return;
    const headHeight = head ? head.getBoundingClientRect().height : 0;
    // Honor the requested row count even when the page itself needs vertical scrolling.
    const rows = listRowsAuto ? autoListRows(wrap, rowHeight, headHeight) : selectedListVisibleRows;
    if (listRowsAuto) syncListRowsControl(rows);
    const wanted = headHeight + rowHeight * rows + 2 + horizontalScrollbarHeight(wrap);
    wrap.style.setProperty("--list-rows-max-height", `${Math.round(wanted)}px`);
  });
}

// rAF로 미루지 않는다 — 표는 innerHTML 직후라 이미 배치가 끝나 있고,
// 탭이 백그라운드면 rAF가 지연돼 높이가 한참 안 잡힌다(미리보기에서 실측).
function scheduleTableViewportRows() {
  syncTableViewportRows();
}

function schedulePcFrozenColumns() {
  cancelAnimationFrame(frozenColumnsFrame);
  frozenColumnsFrame = requestAnimationFrame(syncPcFrozenColumns);
}

const tickerTextWidths = new Map();
document.fonts?.addEventListener("loadingdone", () => {
  tickerTextWidths.clear();
  document.querySelectorAll(".table-wrap table").forEach(table => {
    if (table.offsetParent) syncTickerNameColumnWidth(table);
  });
});

// rows를 주면 DOM 대신 행 데이터(name·ticker) 전체로 잰다 — 관심목록은 보이는 행만 DOM에 있어서
// DOM으로 재면 스크롤할 때마다 폭이 흔들린다. 글꼴은 그려진 첫 요소에서 한 번 읽는다.
// 계좌 표는 보유 종목이 수십 개라 가장 긴 이름('KODEX 테슬라커버드콜채권혼합액티브' 188px)까지 다 보이게 한다(2026-12-27 —
// 180에서는 세 종목이 4~20px 잘렸다). 관심목록은 종목이 수백 개라 180에서 말줄임 그대로.
function tickerNameMaxWidth(table) {
  return table?.closest?.("#detailTableWrap") ? 204 : 180;
}

function syncTickerNameColumnWidth(table, { min = 108, max = tickerNameMaxWidth(table), rows = null } = {}) {
  if (!table) return min;
  if (window.matchMedia?.("(max-width: 980px)").matches) {
    min = Math.min(min, 96);
    max = Math.min(max, 132);
  }
  const texts = rows
    ? rows.flatMap(row => [["asset-name", row.name], ["ticker-symbol", row.ticker]])
    : Array.from(table.querySelectorAll("tbody .ticker-link .asset-name, tbody .ticker-link .ticker-symbol"))
      .map(element => [element.classList.contains("asset-name") ? "asset-name" : "ticker-symbol", element.textContent]);
  const canvas = syncTickerNameColumnWidth.canvas ||= document.createElement("canvas");
  const context = canvas.getContext("2d");
  const fonts = new Map();
  const contentWidth = texts.reduce((width, [kind, rawText]) => {
    if (!context) return width;
    if (!fonts.has(kind)) {
      const sample = table.querySelector(`tbody .ticker-link .${kind}`);
      if (!sample) return width;
      const style = getComputedStyle(sample);
      fonts.set(kind, `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`);
    }
    const font = fonts.get(kind);
    const text = String(rawText ?? "");
    const key = `${font}\n${text}`;
    if (!tickerTextWidths.has(key)) {
      if (tickerTextWidths.size >= 4096) tickerTextWidths.clear();
      context.font = font;
      tickerTextWidths.set(key, context.measureText(text).width);
    }
    return Math.max(width, tickerTextWidths.get(key));
  }, 0);
  const width = Math.ceil(Math.min(max, Math.max(min, contentWidth + 14)));
  table.style.setProperty("--ticker-name-width", `${width}px`);
  const column = table.querySelector("colgroup col:nth-child(2)");
  if (column) column.style.width = `${width}px`;
  return width;
}

function syncPcFrozenColumns() {
  syncTableViewportRows();
  const frozenCells = document.querySelectorAll(".pc-frozen-col, .pc-frozen-edge");
  frozenCells.forEach(cell => {
    cell.classList.remove("pc-frozen-col", "pc-frozen-edge");
    cell.style.removeProperty("--pc-frozen-left");
  });
  // PC·모바일 공통: 가로 스크롤 시 로고+종목명을 틀고정 (뷰포트 제한 없음)
  // 관심목록 테이블은 CSS sticky(df61d96, left 0/40px 고정)가 담당하므로
  // 여기서 다루지 않는다 — 두 시스템이 같은 셀을 두고 겹치면 폭 변경 시
  // left 값이 어긋나는 회귀의 온상이 된다.

  // 배당 표(2026-11-26 사용자 지시): 모바일은 지급일자·종목만 고정한다(계좌 이름은 종목 칸 둘째 줄, 2026-12-31)
  // — 세 열을 다 고정하면 375px 화면에서 고정 영역이 294px라 숫자 칸이 거의 안 보였다.
  const narrow = Boolean(window.matchMedia?.("(max-width: 980px)").matches);
  [
    ["#detailTableWrap table", [0, 1]],
    ["#dividendTableWrap table", narrow ? [0, 1] : [0, 1, 2]]
  ].forEach(([selector, columns]) => {
    const table = document.querySelector(selector);
    if (!table || table.closest(".hidden")) return;
    // 틀고정 열(로고·종목명)은 헤더 첫 행에 있다 — 계좌표는 2행 헤더라 두 열이 rowspan으로
    // 첫 행에만 있고, 단일 헤더 표(배당)는 first==last(2026-11-07 계좌표 묶음 머리글 도입).
    const headers = Array.from(table.querySelectorAll("thead tr:first-child > th"));
    const frozen = columns.filter(index => index < headers.length);
    let left = 0;
    frozen.forEach((index, order) => {
      const cells = [headers[index]];
      table.querySelectorAll("tbody > tr").forEach(row => {
        const cell = row.cells[index];
        if (cell && cell.colSpan === 1) cells.push(cell);
      });
      const isEdge = order === frozen.length - 1;
      cells.forEach(cell => {
        cell.classList.add("pc-frozen-col");
        if (isEdge) cell.classList.add("pc-frozen-edge");
        cell.style.setProperty("--pc-frozen-left", `${left}px`);
      });
      left += headers[index].getBoundingClientRect().width;
    });
  });
}

// 계좌 표의 한 줄. 직전 렌더 대비 현재가가 바뀐 종목만 가격 칸이 깜빡인다(정렬·필터 재렌더는 가격이 같아 깜빡이지 않는다).
function detailRowMarkup(r, hideExtendedColumn) {
  const noPosition = !hasPosition(r);
  const prevPrice = priceFlashMap.get(r.ticker);
  const priceNum = Number(r.current_price);
  let pulse = "";
  if (prevPrice != null && Number.isFinite(priceNum) && priceNum !== prevPrice) {
    pulse = priceNum > prevPrice ? " price-pulse-up" : " price-pulse-down";
  }
  return `
    <tr class="${tableRowClass(r)}">
      <td class="logo-cell">${companyProfileLogo(r)}</td>
      <td>
        <span class="ticker-text">
          <a class="ticker-link" href="${esc(chartHref(r.ticker))}" data-chart-ticker="${esc(r.ticker)}">
            <span class="asset-name">${esc(r.name)}</span>
            <span class="ticker-symbol">${esc(r.ticker)}</span>
          </a>
        </span>
      </td>
      <td>${changeMarkup(r)}</td>
      <td class="extended-change-col ${hideExtendedColumn ? "hidden" : ""}">${extendedChangeText(r) || "-"}</td>
      <td class="price-cell-td${pulse}">${currentPriceMarkup(r)}</td>
      <td>${noPosition ? "-" : (String(r.ticker).toUpperCase() === "BTC" ? fmt2 : qtyFmt).format(r.qty)}</td>
      <td>${noPosition ? "-" : changeKrwText(r.change_krw, { zeroWhenFlat: isHolidayPreviousSession(r) })}</td>
      <td>${noPosition ? "-" : valueMarkup(r)}</td>
      <td>${noPosition ? "-" : weightText(r.weight_pct)}</td>
      <td class="group-start">${signedPercentText(r.drawdown_52w, 1)}</td>
      <td>${betaText(r.beta)}</td>
      <td>${betaText(r.beta_adj)}</td>
      <td class="group-start">${indicatorText(r.rsi_day, "rsi")}</td>
      <td>${indicatorText(r.rsi_week, "rsi")}</td>
      <td>${indicatorText(r.rsi_month, "rsi")}</td>
      <td>${indicatorText(r.bb_day, "bb")}</td>
      <td>${indicatorText(r.bb_week, "bb")}</td>
      <td>${indicatorText(r.bb_month, "bb")}</td>
      <td class="ma-distance-col">${signedPercentText(r.ma20_pct, 1)}</td>
      <td class="ma-distance-col">${signedPercentText(r.ma50_pct, 1)}</td>
      <td class="ma-distance-col">${signedPercentText(r.ma200_pct, 1)}</td>
      <td class="group-start">${peText(r.trailing_pe)}</td>
      <td>${peText(r.forward_pe)}</td>
      <td>${peText(r.price_to_book)}</td>
      <td>${peText(r.ev_to_ebitda)}</td>
      <td>${peText(r.price_to_sales)}</td>
      <td>${ratioText(r.peg_ratio)}</td>
      <td class="group-start">${dividendYieldMarkup(r)}</td>
      <td>${signedPercentText(r.dividend_growth_5y, 1)}</td>
      <td>${noPosition ? "-" : yieldOnCostMarkup(r)}</td>
      <td>${dividendStreakText(r.dividend_streak_years, r.dividend_streak_floor)}</td>
      <td>${dividendStreakText(r.dividend_growth_streak_years)}</td>
      <td>${fractionPercentText(r.payout_ratio)}</td>
      <td class="group-start">${perfText(r, "perf_1w", 1)}</td>
      <td>${perfText(r, "perf_1m", 1)}</td>
      <td>${perfText(r, "perf_3m", 0)}</td>
      <td>${perfText(r, "perf_6m", 0)}</td>
      <td>${perfText(r, "perf_ytd", 0)}</td>
      <td>${perfText(r, "perf_1y", 0)}</td>
      <td>${perfText(r, "perf_3y", 1)}</td>
      <td>${perfText(r, "perf_5y", 1)}</td>
      <td>${perfText(r, "perf_10y", 1)}</td>
      <td class="group-start">${trendReturnText(r.trend_return)}</td>
      <td>${trendDeviationText(r.trend_deviation)}</td>
      <td>${trendStrengthText(r.trend_strength, "trend")}</td>
      <td class="group-start">${trendReturnText(r.trend10_return)}</td>
      <td>${trendDeviationText(r.trend10_deviation)}</td>
      <td>${trendStrengthText(r.trend10_strength, "trend10")}</td>
      <td class="group-start">${marketCapMarkup(r)}</td>
      <td>${expenseRatioText(r.expense_ratio)}</td>
      <td>${noPosition ? "-" : earningsText(r.next_earnings_date)}</td>
      <td class="group-start">${fractionPercentText(r.gross_margin)}</td>
      <td>${fractionPercentText(r.operating_margin)}</td>
      <td>${fractionPercentText(r.ebitda_margin)}</td>
      <td>${fractionPercentText(r.profit_margin)}</td>
      <td>${fractionPercentText(r.return_on_assets)}</td>
      <td>${fractionPercentText(r.return_on_equity)}</td>
      <td class="group-start">${fractionSignedPercentText(r.revenue_growth)}</td>
      <td>${fractionSignedPercentText(r.earnings_growth)}</td>
      <td>${fractionSignedPercentText(r.earnings_quarterly_growth)}</td>
      <td class="group-start">${rawPercentText(r.debt_to_equity)}</td>
      <td>${freeCashFlowText(r.free_cash_flow, r.financial_currency || r.currency)}</td>
      <td>${ratioText(r.current_ratio)}</td>
      <td>${freeCashFlowText(r.net_cash, r.financial_currency || r.currency)}</td>
      <td class="group-start">${fractionPercentText(r.short_percent_float)}</td>
      <td>${fractionPercentText(r.short_percent_shares)}</td>
      <td>${numberText(r.short_ratio, 1)}</td>
      <td class="group-start">${fractionPercentText(r.insider_ownership)}</td>
      <td>${fractionPercentText(r.institutional_ownership)}</td>
      <td class="group-start">${consensusPriceText(r.target_price, r.consensus_currency || r.currency)}</td>
      <td>${upsideText(r.upside_pct)}</td>
      <td>${dispersionText(r.dispersion_pct, quoteFor(r.ticker)?.dispersion_basis)}</td>
      <td>${buyStrengthMarkup(r.buy_strength)}</td>
      <td>${ratingChipMarkup(r.rating_label)}</td>
      <td><span class="row-actions">${favoriteStarMarkup(r)}${r.is_watchlist ? "" : `<button class="ghost-btn tx-pick" type="button" data-account="${esc(r.accountId)}" data-ticker="${esc(r.ticker)}">거래</button>`}</span></td>
    </tr>
  `;
}

function renderTable() {
  ensureTabSortKey("detail");
  syncTransactionPanel();
  syncFilterToggleControls();
  syncDetailTabs();
  // 차트에서는 목록 표가 보이지 않는다. 숨은 40~234행을 다시 만들고 통계까지
  // 조회하면 초기 차트 로딩과 자동갱신만 느려지므로 목록 복귀 때 재구성한다.
  if (chartTicker || performanceChartOpen) {
    renderActiveConditions();
    return;
  }
  if (interestModeActive()) {
    renderInterestMainTable();
    return;
  }
  const rows = applyTagFilter(statsRows(filteredRows()).map(attachConsensus).filter(row => matchesNameFilter(row)));
  syncDetailColumnPreset(rows);
  sortRows(rows, "detail");
  renderActiveConditions();
  if (rows.some(row => row.ticker && !statsData[row.ticker])) loadStatsForRows(rows);
  // 애널리스트 컨센서스 열(2026-11-20, 관심목록과 같은 항목) — 도착하면 다시 그린다.
  loadQuotesForRows(rows.filter(consensusCandidate).map(row => row.ticker), () => renderTable());
  // 연장 컬럼은 장 상태만이 아니라 실제 값 유무로도 감춘다 — 국내 종목만
  // 선택하면 전 행이 '-'인 빈 컬럼이 남았다. null을 Number()로 넘기면 0이
  // 되어 유한값으로 오판하므로 != null 검사를 먼저 한다(관심목록의
  // hasInterestColumnValue와 같은 규칙).
  const hasExtendedValues = rows.some(row =>
    row.extended_change_pct != null && Number.isFinite(Number(row.extended_change_pct)));
  // 값 유무만으로 판단한다. 미국 정규장이어도 한국 NXT 연장가가 남아 있을 수
  // 있어(그 반대도) 한쪽 시장 상태로 가리면 멀쩡한 값이 사라진다.
  const hideExtendedColumn = !hasExtendedValues;
  const accounts = flattenAccounts();
  const selected = selectionMode === "all" ? accounts : accounts.filter(a => selectedAccounts.has(a.id));
  document.querySelector("#detailTableWrap thead .extended-change-col")
    ?.classList.toggle("hidden", hideExtendedColumn);
  updateSortHeaders();
  if (!chartTicker) {
    document.getElementById("tableTitle").textContent = selectionMode === "all" ? "전체 계좌" : selected.length === 1 ? `${selected[0].memberName} · ${selected[0].name}` : selected.length > 1 ? `${selected.length}개 계좌` : "선택 없음";
  }
  document.getElementById("rowCountValue").textContent = rows.length;
  document.getElementById("holdings").innerHTML = rows.map(r => detailRowMarkup(r, hideExtendedColumn)).join("") || detailEmptyRow();
  arrangeDetailRows(detailColumnOrder());
  // 다음 렌더의 펄스 판정용으로 현재가 스냅샷 갱신
  rows.forEach(r => {
    const priceNum = Number(r.current_price);
    if (Number.isFinite(priceNum)) priceFlashMap.set(r.ticker, priceNum);
  });
  document.querySelectorAll(".tx-pick").forEach(btn => {
    btn.addEventListener("click", () => {
      selectTradeTarget(btn.dataset.account, btn.dataset.ticker);
    });
  });
  // 티커 링크·배당이력 버튼 클릭은 app.js의 문서 위임이 처리 (개별 바인딩 금지)
  syncTickerNameColumnWidth(document.querySelector("#detailTableWrap table"));
  if (document.getElementById("dividendsModal")?.open) renderDividendTable();   // 계좌를 바꾸면 열린 배당 팝업도 따라간다
  schedulePcFrozenColumns();
  scheduleTableViewportRows();   // 10행 뷰포트는 rAF를 기다리지 않는다
  syncColumnPresetNavActive();   // 컨센서스 등이 늦게 와 다시 그려지면 열 위치가 바뀐다
}

// 파일 끝 로드 마커 — 파스 에러·태그 미닫힘 시 이 줄이 실행되지 않아 부트 검사에 걸린다
(window.__loaded = window.__loaded || new Set()).add("app-holdings");
