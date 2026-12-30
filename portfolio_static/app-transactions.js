function updateSortHeaders() {
  // 정렬 상태의 단일 진실은 sortState — 전역 sortKey/sortDir는 제거됨.
  document.querySelectorAll("th[data-key], .name-head .sort-mini[data-key]").forEach(el => {
    const state = sortState[sortTableOf(el)] || sortState.detail;
    el.classList.toggle("sort-desc", el.dataset.key === state.key && state.dir < 0);
    el.classList.toggle("sort-asc", el.dataset.key === state.key && state.dir > 0);
  });
}

function renderTradeControls() {
  const accounts = flattenAccounts();
  const accountSelect = document.getElementById("tradeAccount");
  const tickerInput = document.getElementById("tradeTicker");
  const currentAccount = selectedTrade.accountId || accountSelect.value || (selectionMode !== "all" ? Array.from(selectedAccounts)[0] : "") || accounts[0]?.id || "";
  accountSelect.innerHTML = accounts.map(a => `
    <option value="${esc(a.id)}" ${a.id === currentAccount ? "selected" : ""}>${esc(a.memberName)} · ${esc(a.name)}</option>
  `).join("");
  if (!selectedTrade.accountId) selectedTrade.accountId = accountSelect.value;
  const tickerMap = new Map();
  (data.tickers || []).forEach(t => tickerMap.set(t.ticker, t.name || t.ticker));
  holdingsForAccount(accountSelect.value).forEach(h => tickerMap.set(h.ticker, h.name || h.ticker));
  document.getElementById("tickerOptions").innerHTML = Array.from(tickerMap.entries()).sort((a, b) => a[0].localeCompare(b[0])).map(([ticker, name]) => `
    <option value="${esc(ticker)}">${esc(name)}</option>
  `).join("");
  if (selectedTrade.ticker && tickerInput.value.toUpperCase() !== selectedTrade.ticker) tickerInput.value = selectedTrade.ticker;
  applyTradeHoldingDefaults(false);
  document.getElementById("tradeCurrency").disabled = true;
  updateTradeScope();
}

function applyTradeHoldingDefaults(overwriteName = false, overwritePrice = false) {
  const holding = findTradeHolding();
  const ticker = (document.getElementById("tradeTicker").value || selectedTrade.ticker || "").trim().toUpperCase();
  const meta = findTickerMeta(ticker);
  if (overwritePrice) document.getElementById("tradePrice").value = "";
  if (!holding && !meta) return;
  const nameInput = document.getElementById("tradeName");
  const priceInput = document.getElementById("tradePrice");
  const currency = holding?.currency || meta?.currency || "USD";
  const price = holding?.current_price ?? meta?.current_price;
  const currencyInput = document.getElementById("tradeCurrency");
  currencyInput.value = currency;
  currencyInput.disabled = true;
  if (overwriteName || !nameInput.value) nameInput.value = holding?.name || meta?.name || ticker;
  if (!priceInput.value && price != null) priceInput.value = Number(price).toFixed(currency === "KRW" || currency === "JPY" ? 0 : 2);
}

async function updateTradeTickerDefaults() {
  selectedTrade.ticker = document.getElementById("tradeTicker").value.trim().toUpperCase();
  document.getElementById("tradeTicker").value = selectedTrade.ticker;
  applyTradeHoldingDefaults(true, true);
  resolveTradeName();
  const ticker = selectedTrade.ticker;
  const priceInput = document.getElementById("tradePrice");
  if (!ticker || priceInput.value) return;
  // A ticker outside the current compact payload may still have a collected price.
  try {
    const payload = await apiFetchPortfolio(usExtendedEnabled(), {compact:true, tickers:[ticker]});
    if (document.getElementById("tradeTicker").value.trim().toUpperCase() !== ticker || priceInput.value) return;
    const meta = payload.tickers?.find(t => t.ticker === ticker);
    if (meta?.current_price != null && Number.isFinite(Number(meta.current_price))) {
      priceInput.value = Number(meta.current_price).toFixed(["KRW", "JPY"].includes(meta.currency) ? 0 : 2);
      document.getElementById("tradeCurrency").value = meta.currency;
    }
  } catch { /* No current quote: leave blank for manual entry, never retain the old ticker's price. */ }
}

function previewTradeTickerDefaults() {
  const ticker = document.getElementById("tradeTicker").value.trim().toUpperCase();
  if (ticker === selectedTrade.ticker) return;
  selectedTrade.ticker = ticker;
  document.getElementById("tradeName").value = "";
  applyTradeHoldingDefaults(true, true);
  // Local preview only; remote lookup waits until the ticker edit is committed.
}

// 종목명을 티커 기준으로 자동 채움(읽기전용 입력). 로컬(보유/메타)에 없으면 lookup.
async function resolveTradeName() {
  const ticker = (document.getElementById("tradeTicker").value || "").trim().toUpperCase();
  const nameInput = document.getElementById("tradeName");
  if (!nameInput) return;
  if (!ticker) { nameInput.value = ""; return; }
  const holding = findTradeHolding();
  const meta = findTickerMeta(ticker);
  let name = holding?.name || meta?.name || "";
  if (!name) {
    try {
      const res = await apiLookupTicker(ticker);
      name = res?.ticker?.name || "";
      if (res?.ticker?.currency && document.getElementById("tradeTicker").value.trim().toUpperCase() === ticker) {
        const currencyInput = document.getElementById("tradeCurrency");
        currencyInput.value = res.ticker.currency;
        currencyInput.disabled = true;
      }
    } catch { /* lookup 실패 시 티커로 대체 */ }
  }
  // 입력 티커가 그새 바뀌지 않았을 때만 반영
  if ((document.getElementById("tradeTicker").value || "").trim().toUpperCase() === ticker) {
    nameInput.value = name || ticker;
  }
}

function tradeAccountLabel(accountId) {
  const account = flattenAccounts().find(item => String(item.id) === String(accountId));
  return account ? `${account.memberName} · ${account.name}` : String(accountId || "-");
}

function tradeSideLabel(side) {
  return side === "SELL" ? "매도" : "매수";
}

function tradeApplyLabel(enabled) {
  return enabled ? "반영" : "미반영";
}

// 매수 확인창의 현금 두 줄(2026-12-30 사용자 지시 — 배당 포함). 모자라면 경고만 하고 저장은 막지 않는다:
// 배당은 공시 기준 추정이고 수수료·세금이 빠져 실제 예수금과 조금 다르다. balance가 없으면 조회 실패.
function tradeCashRows(payload, balance) {
  if (payload.side !== "BUY") return [];
  if (!balance) return [["현금", "계산하지 못함"]];
  if (balance.cash == null) return [["현금", "입출금 기록 없음"]];
  const cur = balance.currency;
  const cashText = value => (value < 0 ? `-${money(-value, cur)}` : money(value, cur));
  const rate = code => (code === "KRW" ? 1 : Number(data?.fx?.[code]));
  const amount = Number(payload.qty) * Number(payload.price)
    * (payload.currency === cur ? 1 : rate(payload.currency) / rate(cur));
  const rows = [["현금", `${cashText(balance.cash)} <small>배당 포함 계산값</small>`, true]];
  if (!Number.isFinite(amount)) return rows;
  const after = balance.cash - amount;
  if (after >= (cur === "KRW" || cur === "JPY" ? -1 : -0.01)) return [...rows, ["매수 후", cashText(after), true]];
  const reason = balance.cash < 0
    ? "이 매수 전부터 마이너스입니다. 빠진 입금이 있는지 확인하세요."
    : `${money(-after, cur)} 부족합니다. 빠진 입금이 있는지 확인하세요.`;
  return [...rows, ["매수 후", `<span class="trade-cash-short">${cashText(after)}<br>${reason}</span>`, true]];
}

function tradeConfirmRows(payload, balance = null) {
  const amount = Number(payload.qty) * Number(payload.price);
  const rows = [
    ["거래일", payload.trade_date],
    ["계좌", tradeAccountLabel(payload.account_id)],
    ["티커", payload.ticker],
    ["종목명", payload.name || payload.ticker],
    ["유형", tradeSideLabel(payload.side)],
    ["수량", tradeQtyText(payload.qty, payload.ticker)],
    ["단가", unitMoney(Number(payload.price), payload.currency, payload.ticker), true],
    ["금액", Number.isFinite(amount) ? money(amount, payload.currency) : "-", true],
    ["통화", payload.currency],
    ["잔고", tradeApplyLabel(payload.apply_to_holdings)],
    ...(payload.memo ? [["메모", payload.memo]] : []),
    ...tradeCashRows(payload, balance)
  ];
  return rows.map(([key, value, isHtml]) => `
    <div class="trade-confirm-key">${esc(key)}</div>
    <div class="trade-confirm-val">${isHtml ? value : esc(value)}</div>
  `).join("");
}

function confirmTradeSave(payload, balance = null) {
  const modal = document.getElementById("tradeConfirmModal");
  const body = document.getElementById("tradeConfirmBody");
  const yes = document.getElementById("tradeConfirmYes");
  const no = document.getElementById("tradeConfirmNo");
  if (!modal || !body || !yes || !no || typeof modal.showModal !== "function") {
    const text = [
      `${payload.trade_date} · ${tradeAccountLabel(payload.account_id)}`,
      `${payload.ticker} ${payload.name || ""}`,
      `${tradeSideLabel(payload.side)} ${tradeQtyText(payload.qty, payload.ticker)}주 @ ${unitMoney(Number(payload.price), payload.currency, payload.ticker)}`,
      `잔고 ${tradeApplyLabel(payload.apply_to_holdings)}`,
      ...tradeCashRows(payload, balance).map(([key, value]) => `${key} ${value.replace(/<[^>]+>/g, " ")}`)
    ].join("\n");
    return Promise.resolve(window.confirm(`${text}\n\n저장할까요?`));
  }
  body.innerHTML = tradeConfirmRows(payload, balance);
  return new Promise(resolve => {
    const cleanup = result => {
      yes.removeEventListener("click", onYes);
      no.removeEventListener("click", onNo);
      modal.removeEventListener("cancel", onCancel);
      modal.removeEventListener("click", onBackdrop);
      if (modal.open) modal.close();
      resolve(result);
    };
    const onYes = () => cleanup(true);
    const onNo = () => cleanup(false);
    const onCancel = event => {
      event.preventDefault();
      cleanup(false);
    };
    const onBackdrop = event => {
      if (event.target === modal) cleanup(false);
    };
    yes.addEventListener("click", onYes);
    no.addEventListener("click", onNo);
    modal.addEventListener("cancel", onCancel);
    modal.addEventListener("click", onBackdrop);
    modal.showModal();
  });
}

// ── 종목 차트 '내역' 팝업(2026-10-26 사용자 지시) ─────────────────────────────
// 그 종목의 전 계좌 거래를 모아 본다. 아래 거래내역 패널(선택 계좌 기준)과 별개.
// 숨긴 거래는 표·요약 어디에도 넣지 않는다(2026-11-07 사용자 지시).
// 처음엔 최근 1년 거래만, '1년 더 보기'로 1년씩 넓힌다(2026-10-28 사용자 지시).
// 기준은 오늘에서 N년 전 같은 날짜 이상.
let tickerTxView = null;   // {ticker, rows(전체), price, years}

function tickerTransactionsRecent(rows, today = todayLocal(), years = 1) {
  const since = `${Number(today.slice(0, 4)) - years}${today.slice(4, 10)}`;
  return (rows || []).filter(tx => String(tx.trade_date || "") >= since);
}

function tickerTransactionSummary(rows) {
  const visible = rows || [];
  const side = kind => {
    const list = visible.filter(tx => String(tx.side).toUpperCase() === kind);
    const qty = list.reduce((sum, tx) => sum + Number(tx.qty || 0), 0);
    const amount = list.reduce((sum, tx) => sum + Number(tx.qty || 0) * Number(tx.price || 0), 0);
    return { count: list.length, qty, avg: qty > 0 ? amount / qty : null };
  };
  const dates = visible.map(tx => tx.trade_date).filter(Boolean).sort();
  return {
    buy: side("BUY"), sell: side("SELL"),
    first: dates[0] || null, last: dates[dates.length - 1] || null,
    currency: visible[0]?.currency || "",
  };
}

function tickerTransactionsSummaryMarkup(rows, ticker, olderCount = 0, years = 1) {
  const s = tickerTransactionSummary(rows);
  const older = olderCount ? ` · ${years}년 전 ${olderCount}건 생략` : "";
  if (!s.buy.count && !s.sell.count) {
    return older ? `<span class="flat">최근 ${years}년 거래 없음${older}</span>` : "";
  }
  const part = (label, cls, item) => item.count
    ? `<span class="ticker-tx-stat"><span class="change-cell pct-chip ${cls}">${label}</span> ${item.count}건 · ${tradeQtyText(item.qty, ticker)}주 · 평균 ${unitMoney(item.avg, s.currency, ticker)}</span>`
    : "";
  const period = s.first === s.last ? shortDateText(s.first) : `${shortDateText(s.first)} ~ ${shortDateText(s.last)}`;
  return [part("매수", "up", s.buy), part("매도", "down", s.sell),
    `<span class="ticker-tx-stat flat">${esc(period)}${older}</span>`].join("");
}

// 현재대비 = 거래 단가 대비 현재가 등락률(2026-10-26, 메모 칸 대신). 현재가는 차트에 보이는 가격.
// 표·요약 날짜는 YY.MM.DD로 줄이고, 현재대비는 금액 앞 칸(2026-10-28 사용자 지시).
function tickerTransactionChangePct(tx, currentPrice) {
  const price = Number(tx?.price);
  const current = Number(currentPrice);
  if (currentPrice == null || !Number.isFinite(current) || !Number.isFinite(price) || price <= 0) return null;
  return (current - price) / price * 100;
}

function tickerTransactionsMoreMarkup(olderCount) {
  return olderCount
    ? `<button class="ghost-btn ticker-tx-more" type="button" data-ticker-tx-more>1년 더 보기 <span class="flat">(이전 ${olderCount}건)</span></button>`
    : "";
}

function tickerTransactionsMarkup(rows, ticker, currentPrice = null, olderCount = 0, years = 1) {
  if (!rows?.length) {
    return `<div class="ticker-tx-empty flat">${olderCount ? `최근 ${years}년 거래내역이 없습니다.` : "이 종목의 거래내역이 없습니다."}</div>${tickerTransactionsMoreMarkup(olderCount)}`;
  }
  const body = rows.map(tx => {
    const buy = String(tx.side).toUpperCase() === "BUY";
    return `<tr>
      <td>${shortDateText(tx.trade_date)}</td>
      <td class="ticker-tx-account">${esc(`${tx.member || ""} · ${tx.account_name || tx.account_type || ""}`)}</td>
      <td><span class="change-cell pct-chip ${buy ? "up" : "down"}">${buy ? "매수" : "매도"}</span></td>
      <td>${unitMoney(tx.price, tx.currency, ticker)}</td>
      <td>${tradeQtyText(tx.qty || 0, ticker)}</td>
      <td>${changePercentText(tickerTransactionChangePct(tx, currentPrice), true)}</td>
      <td>${money((tx.qty || 0) * (tx.price || 0), tx.currency)}</td>
    </tr>`;
  }).join("");
  const nowText = currentPrice != null && Number.isFinite(Number(currentPrice))
    ? `현재가 ${unitMoney(Number(currentPrice), rows[0]?.currency, ticker).replace(/<[^>]+>/g, "")} 기준` : "현재가 없음";
  return `<div class="dividend-history-table-wrap ticker-tx-table-wrap"><table class="dividend-history-table ticker-tx-table">
    <thead><tr><th>거래일</th><th>계좌</th><th>유형</th><th>단가</th><th>수량</th><th title="거래 단가 대비 현재가 등락 · ${esc(nowText)}">현재대비</th><th>금액</th></tr></thead>
    <tbody>${body}</tbody></table></div>${tickerTransactionsMoreMarkup(olderCount)}`;
}

let tickerTxRequest = 0;
async function openTickerTransactions(ticker, name, currentPrice = null) {
  const modal = document.getElementById("tickerTxModal");
  if (!modal || !ticker) return;
  const request = ++tickerTxRequest;
  document.getElementById("tickerTxTitle").textContent = `${name || ticker} 거래내역`;
  document.getElementById("tickerTxTicker").textContent = ticker;
  const summary = document.getElementById("tickerTxSummary");
  const body = document.getElementById("tickerTxBody");
  summary.innerHTML = "";
  body.innerHTML = `<div class="ticker-tx-empty flat">불러오는 중…</div>`;
  if (!modal.open) modal.showModal();
  try {
    tickerTxView = null;
    const allRows = ((await apiFetchTickerTransactions(ticker)).transactions || []).filter(tx => !transactionIsHidden(tx));
    if (request !== tickerTxRequest) return;   // 그 사이 다른 종목을 열었다
    const price = currentPrice != null && Number.isFinite(Number(currentPrice)) ? Number(currentPrice) : currentPriceForTicker(ticker);
    tickerTxView = { ticker, rows: allRows, price, years: 1 };
    renderTickerTransactionsView();
  } catch (err) {
    if (request === tickerTxRequest) body.innerHTML = `<div class="ticker-tx-empty error">${esc(err.message || String(err))}</div>`;
  }
}

function renderTickerTransactionsView() {
  if (!tickerTxView) return;
  const { ticker, rows: allRows, price, years } = tickerTxView;
  const rows = tickerTransactionsRecent(allRows, todayLocal(), years);
  const olderCount = allRows.length - rows.length;
  document.getElementById("tickerTxSummary").innerHTML = tickerTransactionsSummaryMarkup(rows, ticker, olderCount, years);
  document.getElementById("tickerTxBody").innerHTML = tickerTransactionsMarkup(rows, ticker, price, olderCount, years);
}

function initTickerTransactionsModal() {
  const modal = document.getElementById("tickerTxModal");
  if (!modal) return;
  modal.addEventListener("click", event => {
    if (!event.target.closest("[data-ticker-tx-more]") || !tickerTxView) return;
    tickerTxView.years += 1;
    renderTickerTransactionsView();
  });
  document.getElementById("tickerTxClose")?.addEventListener("click", () => modal.close());
  modal.addEventListener("click", event => { if (event.target === modal) modal.close(); });
}

function updateTradeScope() {
  const accounts = visibleAccounts();
  const accountText = selectionMode === "all" ? "전체 계좌" : accounts.length === 1 ? `${accounts[0].memberName} · ${accounts[0].name}` : `${accounts.length}개 계좌`;
  document.getElementById("tradeScope").textContent = accountText;
}

function renderTransactionPager(totalRows) {
  const pager = document.getElementById("transactionPager");
  const totalPages = Math.max(1, Math.ceil(totalRows / transactionPageSize));
  if (totalRows <= transactionPageSize) {
    pager.innerHTML = "";
    return;
  }
  pager.innerHTML = `
    <button class="ghost-btn" type="button" data-tx-page="prev" ${transactionPage <= 1 ? "disabled" : ""}>이전</button>
    <span class="pill">${transactionPage} / ${totalPages}</span>
    <button class="ghost-btn" type="button" data-tx-page="next" ${transactionPage >= totalPages ? "disabled" : ""}>다음</button>
  `;
  pager.querySelectorAll("[data-tx-page]").forEach(btn => {
    btn.addEventListener("click", () => {
      const total = Math.max(1, Math.ceil(visibleTransactionRows().length / transactionPageSize));
      transactionPage += btn.dataset.txPage === "next" ? 1 : -1;
      transactionPage = Math.min(total, Math.max(1, transactionPage));
      renderTransactions(transactionRows, false);
    });
  });
}

function transactionIsHidden(tx) {
  return Number(tx?.hidden) === 1;
}

function transactionNameFilterValue() {
  return String(document.getElementById("transactionNameFilter")?.value || "").trim();
}

function visibleTransactionRows() {
  const query = transactionNameFilterValue();
  return transactionRows.filter(tx => (showHiddenTransactions || !transactionIsHidden(tx))
    && matchesNameFilter(tx, query));
}

function syncHiddenTransactionsToggle() {
  const toggle = document.getElementById("transactionHiddenToggle");
  if (!toggle) return;
  toggle.classList.toggle("active", showHiddenTransactions);
  toggle.setAttribute("aria-pressed", String(showHiddenTransactions));
  toggle.title = showHiddenTransactions ? "숨긴 거래 숨기기" : "숨긴 거래도 표시";
}

function setShowHiddenTransactions(on) {
  showHiddenTransactions = Boolean(on);
  storageSet(transactionStorage.showHidden, showHiddenTransactions ? "1" : "0");
  syncHiddenTransactionsToggle();
  renderTransactions(transactionRows, true);
}

function txTickerMeta(tx) {
  const ticker = String(tx.ticker || "").toUpperCase();
  const meta = findTickerMeta(ticker) || flattenHoldings().find(h => String(h.ticker || "").toUpperCase() === ticker) || {};
  return {
    ...meta,
    ticker,
    name: tx.name || meta.name || ticker,
  };
}

function txTickerCell(tx) {
  const meta = txTickerMeta(tx);
  return `
    <span class="tx-ticker-cell">
      ${logoMarkup(meta)}
      <span>${esc(meta.ticker)}</span>
    </span>
  `;
}

// 메모가 있는 거래만 종목명 옆에 아이콘 — 읽기 전용 툴팁(2026-11-04 사용자 지시, 이전에는 편집 팝업).
// 마우스는 올리면 보이고, 누르면 고정된다. 터치는 누르면 보인다. 다시 누르거나 바깥을 누르면 닫힌다.
// 메모 작성·수정은 관리 칸의 '메모' 버튼으로만 한다(모든 행 같은 자리, 메모 있으면 강조).
// 행 편집(txEditRow)은 메모를 다루지 않는다.
function txMemoButton(tx) {
  const memo = String(tx?.memo || "").trim();
  if (!memo) return "";
  return `<button class="tx-memo-btn" type="button" data-tx-memo-tip="${esc(memo)}" aria-label="메모 보기" aria-expanded="false" aria-controls="txMemoTip">`
    + `<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3 2.5h7.5L13 5v8.5H3z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/><path d="M5.5 7.5h5M5.5 10h3.5" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>`
    + `</button>`;
}

let txMemoTipAnchor = null;
let txMemoTipPinned = false;

function hideTxMemoTip() {
  const tip = document.getElementById("txMemoTip");
  txMemoTipAnchor?.setAttribute("aria-expanded", "false");
  txMemoTipAnchor = null;
  txMemoTipPinned = false;
  if (tip?.matches(":popover-open")) tip.hidePopover();
}

function showTxMemoTip(button, pinned) {
  hideTxMemoTip();
  const tip = document.getElementById("txMemoTip");
  tip.textContent = button.dataset.txMemoTip;
  txMemoTipAnchor = button;
  txMemoTipPinned = pinned;
  button.setAttribute("aria-expanded", "true");
  tip.showPopover();
  const rect = button.getBoundingClientRect();
  const size = tip.getBoundingClientRect();
  const gap = 10;
  tip.style.left = `${Math.max(gap, Math.min(rect.left, window.innerWidth - size.width - gap))}px`;
  const below = rect.bottom + 6;
  const top = below + size.height <= window.innerHeight - gap ? below : rect.top - size.height - 6;
  tip.style.top = `${Math.max(gap, top)}px`;
}

function bindTxMemoTip(button) {
  button.addEventListener("click", () => {
    if (txMemoTipAnchor === button && txMemoTipPinned) hideTxMemoTip();
    else showTxMemoTip(button, true);
  });
  button.addEventListener("pointerenter", event => {
    if (event.pointerType === "mouse" && !txMemoTipPinned) showTxMemoTip(button, false);
  });
  button.addEventListener("pointerleave", event => {
    if (event.pointerType === "mouse" && !txMemoTipPinned) hideTxMemoTip();
  });
}

let txMemoEditingId = null;
let txMemoSaving = false;

function openTxMemoEditor(id) {
  const tx = transactionRows.find(item => Number(item.id) === Number(id));
  const modal = document.getElementById("txMemoModal");
  const input = document.getElementById("txMemoInput");
  if (!tx || !modal || !input) return;
  txMemoEditingId = Number(tx.id);
  document.getElementById("txMemoTarget").textContent =
    `${tx.trade_date} · ${tx.name || tx.ticker} ${tradeSideLabel(String(tx.side).toUpperCase())} ${tradeQtyText(tx.qty || 0, tx.ticker)}주`;
  document.getElementById("txMemoStatus").textContent = "";
  input.value = tx.memo || "";
  modal.showModal();
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
}

async function saveTxMemo(event) {
  event.preventDefault();
  if (txMemoSaving || txMemoEditingId == null) return;
  const status = document.getElementById("txMemoStatus");
  txMemoSaving = true;
  status.textContent = "저장 중...";
  try {
    const result = await apiUpdateTransactionMemo(txMemoEditingId, document.getElementById("txMemoInput").value);
    const tx = transactionRows.find(item => Number(item.id) === Number(result.id));
    if (tx) tx.memo = result.memo;
    document.getElementById("txMemoModal").close();
    renderTransactions(transactionRows, false);
    showTradeStatus(result.memo ? "메모 저장됨" : "메모 지움");
  } catch (err) {
    status.textContent = err.message || String(err);
  } finally {
    txMemoSaving = false;
  }
}

function initTxMemoEditor() {
  const modal = document.getElementById("txMemoModal");
  document.getElementById("txMemoForm")?.addEventListener("submit", saveTxMemo);
  document.getElementById("txMemoCancel")?.addEventListener("click", () => modal?.close());
  modal?.addEventListener("click", event => { if (event.target === modal) modal.close(); });
  modal?.addEventListener("close", () => { txMemoEditingId = null; });
  const tip = document.getElementById("txMemoTip");
  document.addEventListener("click", event => {
    if (txMemoTipAnchor && !txMemoTipAnchor.contains(event.target) && !tip.contains(event.target)) hideTxMemoTip();
  });
  document.addEventListener("keydown", event => { if (event.key === "Escape") hideTxMemoTip(); });
  document.addEventListener("scroll", event => { if (!tip.contains(event.target)) hideTxMemoTip(); }, true);
  window.addEventListener("resize", hideTxMemoTip);
}

function txApplyToHoldings(tx) {
  if (tx == null || tx.apply_to_holdings == null) return true;
  return Number(tx.apply_to_holdings) !== 0;
}

function currentHoldingQty(accountId, ticker) {
  const holding = flattenHoldings().find(h =>
    String(h.accountId) === String(accountId)
    && String(h.ticker || "").toUpperCase() === String(ticker || "").toUpperCase()
  );
  const n = Number(holding?.qty);
  return Number.isFinite(n) ? n : 0;
}

// 현재 보유 수량에서 최신 거래부터 되감아, 각 거래가 끝난 뒤의 잔고를 구한다.
function txEndingBalances(rows) {
  const byKey = new Map();
  for (const tx of rows || []) {
    const key = `${tx.account_id}\0${String(tx.ticker || "").toUpperCase()}`;
    if (!byKey.has(key)) byKey.set(key, []);
    byKey.get(key).push(tx);
  }
  const out = new Map();
  for (const [key, list] of byKey) {
    const sep = key.indexOf("\0");
    const accountId = key.slice(0, sep);
    const ticker = key.slice(sep + 1);
    list.sort((a, b) => {
      const d = String(b.trade_date || "").localeCompare(String(a.trade_date || ""));
      return d || Number(b.id) - Number(a.id);
    });
    let running = currentHoldingQty(accountId, ticker);
    for (const tx of list) {
      out.set(Number(tx.id), running);
      if (!txApplyToHoldings(tx)) continue;
      const qty = Number(tx.qty) || 0;
      running += String(tx.side || "").toUpperCase() === "SELL" ? qty : -qty;
    }
  }
  return out;
}

function txEditRow(tx, endingQty) {
  const account = `${tx.member || ""} · ${tx.account_name || tx.account_type || ""}`;
  const balanceText = endingQty == null ? "-" : tradeQtyText(endingQty, tx.ticker);
  return `
    <tr class="tx-editing${transactionIsHidden(tx) ? " tx-hidden-row" : ""}" data-tx-row="${tx.id}">
      <td><input type="date" class="tx-edit-input" data-tx-field="trade_date" value="${esc(tx.trade_date)}"></td>
      <td>${esc(account)}</td>
      <td>${txTickerCell(tx)}</td>
      <td class="tx-name-cell">${esc(tx.name || "")}</td>
      <td><select class="tx-edit-input" data-tx-field="side">
        <option value="BUY" ${tx.side === "BUY" ? "selected" : ""}>매수</option>
        <option value="SELL" ${tx.side === "SELL" ? "selected" : ""}>매도</option>
      </select></td>
      <td><input type="number" class="tx-edit-input" data-tx-field="price" value="${tx.price}" step="any" min="0"></td>
      <td><input type="number" class="tx-edit-input" data-tx-field="qty" value="${tx.qty}" step="any" min="0"></td>
      <td>${balanceText}</td>
      <td>-</td>
      <td>-</td>
      <td>-</td>
      <td>-</td>
      <td class="tx-actions">
        <button class="tx-action-btn tx-save" type="button" data-tx-save="${tx.id}" title="저장">저장</button>
        <button class="tx-action-btn" type="button" data-tx-cancel title="취소">취소</button>
      </td>
    </tr>
  `;
}

function txViewRow(tx, endingQty) {
  const buy = tx.side === "BUY";
  const sideChip = `<span class="change-cell pct-chip ${buy ? "up" : "down"}">${buy ? "매수" : "매도"}</span>`;
  const amount = (tx.qty || 0) * (tx.price || 0);
  const account = `${tx.member || ""} · ${tx.account_name || tx.account_type || ""}`;
  const currentPrice = currentPriceForTicker(tx.ticker);
  const currentPriceText = currentPrice != null ? unitMoney(currentPrice, tx.currency, tx.ticker) : "-";
  const pct = currentPrice != null && tx.price ? (currentPrice - tx.price) / tx.price * 100 : null;
  const compareText = changePercentText(pct, true);
  // 현재가치 = 거래 수량 × 현재가(2026-11-24 사용자 지시) — 이 거래분이 지금 얼마인지. 금액 칸과 같은 통화.
  const currentValueText = currentPrice != null ? money((tx.qty || 0) * currentPrice, tx.currency) : "-";
  const hidden = transactionIsHidden(tx);
  const hideLabel = hidden ? "보임" : "숨김";
  const balanceText = endingQty == null ? "-" : tradeQtyText(endingQty, tx.ticker);
  // 줄마다 버튼 넷이 늘어서지 않게 편집만 내놓고 메모·숨김·삭제는 ⋯ 아래로 모은다(2026-11-20 디자인 재검토 08).
  // 메모가 있는 거래는 ⋯에도 표시가 남는다.
  const hasMemo = Boolean(String(tx.memo || "").trim());
  return `
    <tr class="${hidden ? "tx-hidden-row" : ""}">
      <td>${esc(tx.trade_date)}</td>
      <td>${esc(account)}</td>
      <td>${txTickerCell(tx)}</td>
      <td class="tx-name-cell">${esc(tx.name || "")}${txMemoButton(tx)}</td>
      <td>${sideChip}</td>
      <td>${unitMoney(tx.price, tx.currency, tx.ticker)}</td>
      <td>${tradeQtyText(tx.qty || 0, tx.ticker)}</td>
      <td>${balanceText}</td>
      <td>${money(amount, tx.currency)}</td>
      <td>${currentPriceText}</td>
      <td>${compareText}</td>
      <td>${currentValueText}</td>
      <td class="tx-actions">
        <button class="tx-action-btn" type="button" data-tx-edit="${tx.id}" title="편집">편집</button>
        <details class="tx-more">
          <summary class="tx-action-btn tx-more-toggle${hasMemo ? " has-memo" : ""}" aria-label="메모·${hideLabel}·삭제" title="메모·${hideLabel}·삭제">⋯</summary>
          <div class="tx-more-menu">
            <button class="tx-action-btn${hasMemo ? " has-memo" : ""}" type="button" data-tx-memo="${tx.id}" title="${hasMemo ? "메모 편집" : "메모 추가"}">메모</button>
            <button class="tx-action-btn" type="button" data-tx-hide="${tx.id}" data-tx-hidden="${hidden ? "0" : "1"}" title="${hideLabel}">${hideLabel}</button>
            <button class="tx-action-btn tx-del" type="button" data-tx-delete="${tx.id}" title="삭제">삭제</button>
          </div>
        </details>
      </td>
    </tr>
  `;
}

// ⋯ 메뉴는 한 번에 하나만 열리고, 바깥을 누르거나 Esc를 누르거나 메뉴 안 버튼을 누르면 닫힌다.
function closeTransactionMoreMenus(except = null) {
  document.querySelectorAll("details.tx-more[open]").forEach(menu => {
    if (menu !== except) menu.open = false;
  });
}
// 문서 위임은 app.js 한 곳에서 건다(클릭·Esc) — 여기서는 판단만 한다.
function handleTransactionMoreMenuClick(event) {
  const menu = event.target?.closest?.("details.tx-more");
  closeTransactionMoreMenus(menu && !event.target.closest(".tx-more-menu") ? menu : null);
}

function bindTransactionRowActions(tbody) {
  hideTxMemoTip();   // 표를 다시 그리면 기준 아이콘이 사라진다
  tbody.querySelectorAll("[data-tx-memo-tip]").forEach(bindTxMemoTip);
  tbody.querySelectorAll("[data-tx-edit]").forEach(btn => btn.addEventListener("click", () => {
    editingTxId = Number(btn.dataset.txEdit);
    renderTransactions(transactionRows, false);
  }));
  tbody.querySelectorAll("[data-tx-cancel]").forEach(btn => btn.addEventListener("click", () => {
    editingTxId = null;
    renderTransactions(transactionRows, false);
  }));
  tbody.querySelectorAll("[data-tx-save]").forEach(btn => btn.addEventListener("click", () => saveTransactionEdit(Number(btn.dataset.txSave))));
  tbody.querySelectorAll("[data-tx-hide]").forEach(btn => btn.addEventListener("click", () => {
    setTransactionHidden(Number(btn.dataset.txHide), btn.dataset.txHidden === "1");
  }));
  tbody.querySelectorAll("[data-tx-memo]").forEach(btn => btn.addEventListener("click", () => openTxMemoEditor(Number(btn.dataset.txMemo))));
  tbody.querySelectorAll("[data-tx-delete]").forEach(btn => btn.addEventListener("click", () => deleteTransactionRow(Number(btn.dataset.txDelete))));
}

async function setTransactionHidden(id, hidden) {
  try {
    showTradeStatus(hidden ? "숨기는 중..." : "표시하는 중...");
    await apiUpdateTransaction({ id, hidden: hidden ? 1 : 0 });
    if (editingTxId === id) editingTxId = null;
    await loadTransactions();
    showTradeStatus(hidden ? "숨김" : "표시됨");
  } catch (err) {
    showTradeError(err);
  }
}

// 잔고에 반영됐던 거래의 유형·수량·단가가 바뀌는가 — 이때만 잔고 반영 여부를 묻는다.
// 거래일·메모만 바뀌거나, 원래 잔고에 반영되지 않았던 거래(과거 이력 보강분)는 묻지 않는다.
function transactionEditTouchesHoldings(original, payload) {
  if (!original || Number(original.apply_to_holdings) !== 1) return false;
  const side = String(payload.side ?? original.side).toUpperCase();
  const qty = Number(payload.qty ?? original.qty);
  const price = Number(payload.price ?? original.price);
  return side !== String(original.side).toUpperCase()
    || Math.abs(qty - Number(original.qty)) > 1e-9
    || Math.abs(price - Number(original.price)) > 1e-9;
}

function transactionEditSummary(original, payload) {
  const line = tx => `${tradeSideLabel(String(tx.side).toUpperCase())} ${tradeQtyText(Number(tx.qty), original.ticker)}주 @ ${unitMoney(Number(tx.price), original.currency, original.ticker)}`;
  const after = { side: payload.side ?? original.side, qty: payload.qty ?? original.qty, price: payload.price ?? original.price };
  // 새 거래 저장 확인창(tradeConfirmRows)과 같은 2열 칸을 쓴다. 단가는 unitMoney가 만든 마크업이라 이스케이프하지 않는다.
  return [
    ["종목", `${esc(original.name || original.ticker)} · ${esc(original.ticker)}`],
    ["계좌", esc(tradeAccountLabel(original.account_id))],
    ["수정 전", line(original)],
    ["수정 후", line(after)],
  ].map(([key, value]) => `
    <div class="trade-confirm-key">${esc(key)}</div>
    <div class="trade-confirm-val">${value}</div>
  `).join("");
}

// 같은 대화상자를 수정·삭제가 함께 쓴다 — 문구만 다르다.
const TX_HOLDINGS_PROMPTS = {
  edit: {
    title: "거래내역 수정 — 잔고에도 반영할까요?",
    note: "'잔고도 반영'은 수정 전 거래를 잔고에서 되돌리고 수정 후 거래를 다시 적용합니다. '거래내역만 수정'은 원장만 고칩니다.",
    ledger: "거래내역만 수정",
    apply: "잔고도 반영",
    confirmApply: "이 거래 수정을 잔고에도 반영할까요?\n(취소를 누르면 거래내역만 수정할지 다시 묻습니다)",
    confirmLedger: "거래내역만 수정할까요?",
  },
  delete: {
    title: "거래내역 삭제 — 잔고에서도 되돌릴까요?",
    note: "'잔고도 되돌림'은 이 거래가 잔고에 더하거나 뺀 수량·원금을 되돌립니다. '거래내역만 삭제'는 원장만 지웁니다. 삭제는 되돌릴 수 없습니다.",
    ledger: "거래내역만 삭제",
    apply: "잔고도 되돌림",
    confirmApply: "이 거래를 지우면서 잔고에서도 되돌릴까요?\n(취소를 누르면 거래내역만 삭제할지 다시 묻습니다)",
    confirmLedger: "거래내역만 삭제할까요?",
  },
};

function transactionDeleteSummary(tx) {
  const line = `${tradeSideLabel(String(tx.side).toUpperCase())} ${tradeQtyText(Number(tx.qty), tx.ticker)}주 @ ${unitMoney(Number(tx.price), tx.currency, tx.ticker)}`;
  return [
    ["종목", `${esc(tx.name || tx.ticker)} · ${esc(tx.ticker)}`],
    ["계좌", esc(tradeAccountLabel(tx.account_id))],
    ["거래일", esc(tx.trade_date || "")],
    ["삭제할 거래", line],
  ].map(([key, value]) => `
    <div class="trade-confirm-key">${esc(key)}</div>
    <div class="trade-confirm-val">${value}</div>
  `).join("");
}

function askTransactionEditHoldings(original, payload) {
  return askTransactionHoldings(transactionEditSummary(original, payload), "edit");
}

function askTransactionDeleteHoldings(tx) {
  return askTransactionHoldings(transactionDeleteSummary(tx), "delete");
}

// 'apply' | 'ledger' | 'cancel'. 대화상자를 못 쓰는 환경은 확인창 두 번으로 대신한다.
function askTransactionHoldings(bodyHtml, mode) {
  const text = TX_HOLDINGS_PROMPTS[mode];
  const modal = document.getElementById("txEditHoldingsModal");
  const body = document.getElementById("txEditHoldingsBody");
  const buttons = {
    apply: document.getElementById("txEditHoldingsApply"),
    ledger: document.getElementById("txEditHoldingsLedger"),
    cancel: document.getElementById("txEditHoldingsCancel"),
  };
  if (!modal || !body || Object.values(buttons).some(b => !b) || typeof modal.showModal !== "function") {
    if (window.confirm(text.confirmApply)) return Promise.resolve("apply");
    return Promise.resolve(window.confirm(text.confirmLedger) ? "ledger" : "cancel");
  }
  body.innerHTML = bodyHtml;
  const title = document.getElementById("txEditHoldingsTitle");
  const note = document.getElementById("txEditHoldingsNote");
  if (title) title.textContent = text.title;
  if (note) note.textContent = text.note;
  buttons.ledger.textContent = text.ledger;
  buttons.apply.textContent = text.apply;
  return new Promise(resolve => {
    const handlers = {};
    const cleanup = result => {
      Object.entries(buttons).forEach(([key, btn]) => btn.removeEventListener("click", handlers[key]));
      modal.removeEventListener("cancel", onCancel);
      if (modal.open) modal.close();
      resolve(result);
    };
    const onCancel = event => { event.preventDefault(); cleanup("cancel"); };
    Object.entries(buttons).forEach(([key, btn]) => {
      handlers[key] = () => cleanup(key);
      btn.addEventListener("click", handlers[key]);
    });
    modal.addEventListener("cancel", onCancel);
    modal.showModal();
  });
}

async function saveTransactionEdit(id) {
  const row = document.querySelector(`tr[data-tx-row="${id}"]`);
  if (!row) return;
  const payload = { id };
  row.querySelectorAll("[data-tx-field]").forEach(el => { payload[el.dataset.txField] = el.value; });
  // 잔고에 반영됐던 거래의 유형·수량·단가를 바꾸면 한 번 묻는다(2026-10-03 사용자 지시 —
  // 예전엔 원장만 고쳐져 TSM 매수→매도 수정 뒤 잔고가 150주로 남았다).
  const original = transactionRows.find(item => Number(item.id) === Number(id));
  if (transactionEditTouchesHoldings(original, payload)) {
    const choice = await askTransactionEditHoldings(original, payload);
    if (choice === "cancel") {
      showTradeStatus("수정 취소");
      return;
    }
    payload.apply_to_holdings = choice === "apply";
  }
  try {
    showTradeStatus("수정 중...");
    const result = await apiUpdateTransaction(payload);
    editingTxId = null;
    if (result?.portfolio) {
      data = result.portfolio;
      render();
    }
    await loadTransactions();
    showTradeStatus(result?.holdings_applied ? "수정됨 · 잔고 반영" : "수정됨");
  } catch (err) {
    showTradeError(err);
  }
}

async function deleteTransactionRow(id) {
  const tx = transactionRows.find(item => Number(item.id) === id);
  let applyToHoldings = false;
  if (tx && Number(tx.apply_to_holdings) === 1) {
    // 잔고에 반영됐던 거래는 잔고에서도 되돌릴지 묻는다(2026-11-11 — 중복 매수를 지웠는데 잔고가 그대로였다).
    const choice = await askTransactionDeleteHoldings(tx);
    if (choice === "cancel") {
      showTradeStatus("삭제 취소");
      return;
    }
    applyToHoldings = choice === "apply";
  } else {
    const label = tx ? `${tx.trade_date} · ${tx.ticker} ${tradeSideLabel(String(tx.side).toUpperCase())} ${tradeQtyText(tx.qty || 0, tx.ticker)}` : "이 거래내역";
    if (!window.confirm(`${label} 을(를) 삭제할까요?\n삭제하면 되돌릴 수 없습니다.`)) return;
  }
  try {
    showTradeStatus("삭제 중...");
    const result = await apiDeleteTransaction(id, applyToHoldings);
    if (editingTxId === id) editingTxId = null;
    if (result?.portfolio) {
      data = result.portfolio;
      render();
    }
    await loadTransactions();
    showTradeStatus(result?.holdings_applied ? "삭제됨 · 잔고 되돌림" : "삭제됨");
  } catch (err) {
    showTradeError(err);
  }
}

function renderTransactions(rows, resetPage = true) {
  if (Array.isArray(rows)) transactionRows = rows;
  if (resetPage) transactionPage = 1;
  const tbody = document.getElementById("transactions");
  const visible = visibleTransactionRows();
  if (visible.length === 0) {
    editingTxId = null;
    const emptyText = transactionNameFilterValue() ? "검색 조건에 맞는 거래내역이 없습니다"
      : transactionRows.some(transactionIsHidden) ? "숨긴 거래만 있습니다" : "거래내역 없음";
    tbody.innerHTML = `<tr><td colspan="13" class="flat">${emptyText}</td></tr>`;
    renderTransactionPager(0);
    return;
  }
  const totalPages = Math.max(1, Math.ceil(visible.length / transactionPageSize));
  transactionPage = Math.min(totalPages, Math.max(1, transactionPage));
  const pageRows = visible.slice((transactionPage - 1) * transactionPageSize, transactionPage * transactionPageSize);
  const balances = txEndingBalances(transactionRows);
  tbody.innerHTML = pageRows.map(tx => {
    const endingQty = balances.get(Number(tx.id));
    return Number(tx.id) === editingTxId ? txEditRow(tx, endingQty) : txViewRow(tx, endingQty);
  }).join("");
  bindTransactionRowActions(tbody);
  renderTransactionPager(visible.length);
}

// ── PC 거래내역 팝업(2026-11-15 사용자 지시) ──
// 981px 이상에서는 하단 패널을 #transactionsModalSlot으로 옮겨 팝업으로 연다(요소를 그대로 옮기므로
// 필터·숨긴 내역·수정·삭제 처리기가 그대로 동작). 모바일은 하단 패널 그대로.
let transactionPanelHome = null;
function transactionsPopupMode() {
  return Boolean(window.matchMedia?.("(min-width: 981px)")?.matches);
}

function placeTransactionPanel() {
  const panel = document.querySelector(".transaction-panel");
  const slot = document.getElementById("transactionsModalSlot");
  if (!panel || !slot) return;
  if (!transactionPanelHome && panel.parentNode !== slot) {
    transactionPanelHome = { parent: panel.parentNode, next: panel.nextSibling };
  }
  if (transactionsPopupMode()) {
    if (panel.parentNode !== slot) slot.appendChild(panel);
    panel.classList.add("in-popup");
  } else {
    const modal = document.getElementById("transactionsModal");
    if (modal?.open) modal.close();
    if (panel.parentNode === slot && transactionPanelHome) {
      transactionPanelHome.parent.insertBefore(panel, transactionPanelHome.next);
    }
    panel.classList.remove("in-popup");
  }
  syncTransactionPanel();
}

function openTransactionsPopup() {
  const modal = document.getElementById("transactionsModal");
  if (!modal || !transactionsPopupMode()) return;
  placeTransactionPanel();
  if (!modal.open) modal.showModal?.();
  setTransactionsExpanded(true, true);
}

function closeTransactionsPopup() {
  const modal = document.getElementById("transactionsModal");
  if (modal?.open) modal.close();
}

function setTransactionsExpanded(expanded, shouldLoad = false) {
  transactionsExpanded = expanded;
  const panel = document.querySelector(".transaction-panel");
  const toggle = document.getElementById("transactionToggle");
  panel.classList.toggle("collapsed", !expanded);
  toggle.textContent = expanded ? "접기" : "펼치기";
  toggle.setAttribute("aria-expanded", String(expanded));
  if (expanded && shouldLoad) loadTransactions().catch(showTradeError);
}

// 계좌 선택을 빠르게 바꾸면 응답이 요청 순서와 다르게 올 수 있다 — 마지막 요청의 응답만 그린다.
let transactionsRequest = 0;
async function loadTransactions() {
  if (!transactionsExpanded) return;
  if (!data) return;
  const request = ++transactionsRequest;
  const accounts = visibleAccounts();
  const accountIds = accounts.map(a => a.id);
  updateTradeScope();
  if (accountIds.length === 0) {
    renderTransactions([]);
    return;
  }
  const payload = await apiFetchTransactions(accountIds, selectionMode === "all");
  if (request !== transactionsRequest) return;
  renderTransactions(payload.transactions);
}

function markTradeDateManual(today = todayLocal()) {
  const el = document.getElementById("tradeDate");
  if (!el) return;
  el.dataset = el.dataset || {};
  el.dataset.manualDay = today;
}

function syncTradeDateDefault(today = todayLocal()) {
  const el = document.getElementById("tradeDate");
  if (!el) return;
  el.dataset = el.dataset || {};
  const isManualToday = el.dataset.manualDay === today && Boolean(el.value);
  if (!el.value || !isManualToday) {
    el.value = today;
    el.dataset.autoDate = today;
    delete el.dataset.manualDay;
  }
}

function openTradeModal() {
  const modal = document.getElementById("tradeModal");
  if (modal?.open) {
    document.getElementById("tradeQty")?.focus();
    return;
  }
  syncTradeDateDefault();
  if (modal && typeof modal.showModal === "function") {
    modal.showModal();
    requestAnimationFrame(() => document.getElementById("tradeQty")?.focus());
  }
}

function closeTradeModal() {
  const modal = document.getElementById("tradeModal");
  if (modal?.open) modal.close();
}

function selectTradeTarget(accountId, ticker) {
  selectedTrade = { accountId: String(accountId || ""), ticker: String(ticker || "").toUpperCase() };
  document.getElementById("tradeAccount").value = selectedTrade.accountId;
  document.getElementById("tradeTicker").value = selectedTrade.ticker;
  document.getElementById("tradeName").value = "";
  document.getElementById("tradePrice").value = "";
  renderTradeControls();
  openTradeModal();
}

function showTradeStatus(message, isError = false) {
  const el = document.getElementById("tradeStatus");
  el.textContent = message;
  el.classList.toggle("error", isError);
}

function showTradeError(err) {
  showTradeStatus(err.message || String(err), true);
}

// 파일 끝 로드 마커 — 파스 에러·태그 미닫힘 시 이 줄이 실행되지 않아 부트 검사에 걸린다
(window.__loaded = window.__loaded || new Set()).add("app-transactions");
