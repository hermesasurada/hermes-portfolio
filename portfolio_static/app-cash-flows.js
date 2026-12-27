// Ledger matrix, with a separate entry dialog. Keep original entries in each cell.
function cashFlowEntryPayload({accountId, date, side, amount, note = ""}) {
  const won = Math.round(Number(amount) * 10000);
  if (!Number.isSafeInteger(won) || won <= 0) throw new Error("금액은 0보다 큰 만원 단위로 입력하세요.");
  if (!accountId || !/^\d{4}-\d{2}-\d{2}$/.test(date)) throw new Error("계좌와 일자를 확인하세요.");
  if (!["deposit", "withdrawal"].includes(side)) throw new Error("입출금 구분을 확인하세요.");
  return {account_id: accountId, flow_date: date, amount: side === "withdrawal" ? -won : won, currency: "KRW", note: note.trim()};
}

// 계좌 켜기·끄기는 계좌 종류 묶음 단위(2026-12-01 사용자 지시): 해외·국내·연금·퇴직·코인.
// 사람별 계좌를 하나하나 켜고 끄지 않는다. 종류를 모르는 계좌(정리된 옛 계좌 등)는 '기타'.
const CASH_FLOW_GROUPS = [
  ["overseas", "해외"], ["kr_individual", "국내"], ["pension_kr", "연금"],
  ["retirement_kr", "퇴직"], ["bitcoin", "코인"], ["other", "기타"],
];
function cashFlowGroupKey(account) {
  const type = String(account?.type || "");
  return CASH_FLOW_GROUPS.some(([key]) => key === type) ? type : "other";
}
function cashFlowGroups(accounts) {
  return CASH_FLOW_GROUPS.map(([key, label]) => ({
    key, label, ids: accounts.filter(a => cashFlowGroupKey(a) === key).map(a => String(a.id)),
  })).filter(group => group.ids.length);
}
function sortCashFlowAccounts(accounts) {
  const rank = a => CASH_FLOW_GROUPS.findIndex(([key]) => key === cashFlowGroupKey(a));
  return accounts.slice().sort((a, b) => rank(a) - rank(b));
}
// 묶음 하나 누르기: 묶음 계좌가 모두 켜져 있으면 끄고, 아니면 모두 켠다. null(전체 선택)은 명시 Set으로 풀어 쓴다.
function toggleCashFlowGroup(selectedIds, allIds, groupIds) {
  const next = selectedIds === null ? new Set(allIds) : new Set(selectedIds);
  const on = groupIds.every(id => next.has(id));
  groupIds.forEach(id => (on ? next.delete(id) : next.add(id)));
  return next;
}

function buildCashFlowsMatrix(accounts, flows) {
  const columns = new Map(accounts.map(a => [String(a.id), { ...a }]));
  const dates = new Map();
  const totals = new Map();
  for (const flow of flows) {
    const id = String(flow.account_id);
    if (!columns.has(id)) columns.set(id, {
      id: flow.account_id, memberName: flow.member || "",
      name: flow.account_name || `계좌 ${id}`,
    });
    if (!dates.has(flow.flow_date)) dates.set(flow.flow_date, new Map());
    const row = dates.get(flow.flow_date);
    if (!row.has(id)) row.set(id, []);
    row.get(id).push(flow);
    if (!totals.has(id)) totals.set(id, []);
    totals.get(id).push(flow);
  }
  return {
    accounts: [...columns.values()], totals,
    rows: [...dates].sort(([a], [b]) => b.localeCompare(a))
      .map(([date, cells]) => ({ date, cells })),
    count: flows.length,
  };
}

function filterCashFlowsMatrix(matrix, selectedIds, year = null) {
  if (selectedIds === null && year === null) return matrix;
  const accounts = matrix.accounts.filter(a => selectedIds === null || selectedIds.has(String(a.id)));
  const rows = matrix.rows.filter(row => (year === null || row.date.startsWith(`${year}-`))
    && accounts.some(a => row.cells.has(String(a.id))));
  const totals = new Map();
  let count = 0;
  for (const row of rows) for (const account of accounts) {
    const id = String(account.id);
    const entries = row.cells.get(id);
    if (!entries) continue;
    if (!totals.has(id)) totals.set(id, []);
    totals.get(id).push(...entries);
    count += entries.length;
  }
  return { accounts, rows, count, totals, year };
}

function cashFlowsAmountMarkup(entries) {
  if (!entries?.length) return '<span class="cash-flows-empty">—</span>';
  // Never add different currencies or apply today's FX to historical cash flows.
  const sums = new Map();
  for (const entry of entries) {
    const currency = entry.currency || "KRW";
    sums.set(currency, (sums.get(currency) || 0) + Number(entry.amount));
  }
  return [...sums].sort(([a], [b]) => a.localeCompare(b)).map(([currency, amount]) => {
    const digits = currency === "KRW" || currency === "JPY" ? 0 : ["BTC", "ETH"].includes(currency) ? 8 : 2;
    const text = new Intl.NumberFormat("ko-KR", {
      maximumFractionDigits: digits,
    }).format(Math.abs(currency === "KRW" ? amount / 10000 : amount));
    // 입금·출금은 +/− 부호로만 구분하고 본문색으로 적는다(2026-11-20 디자인 재검토 10) —
    // 빨강·파랑은 시세의 상승·하락 색이라 입출금에 쓰면 뜻이 섞인다.
    const sign = amount > 0 ? "+" : amount < 0 ? "−" : "";
    return `<span class="cash-flows-amount">${sign}${text}${currency === "KRW" ? "" : `<small>${esc(currency)}</small>`}</span>`;
  }).join("");
}

// 보정·추정·증여처럼 설명이 필요한 메모만 보인다. 정기 입금 메모와 건수는 잡음이다.
const CASH_FLOW_NOTABLE_NOTE = /보정|추정|증여|현물|상장폐지|정산|매수일 기준/;

// 기본 보기는 날짜순 목록(2026-11-20 디자인 재검토 10): 계좌가 아홉 개면 표의 칸 대부분이 빈 값이라 내역을 찾기 어렵다.
// 한 줄 = 그날 그 계좌의 순입출금. 계좌×날짜 표는 '표' 버튼으로 본다.
function cashFlowsListMarkup(matrix) {
  const { accounts, rows, totals } = matrix;
  const body = rows.flatMap(row => accounts.filter(a => row.cells.has(String(a.id))).map(a => {
    const entries = row.cells.get(String(a.id));
    const note = entries.filter(e => CASH_FLOW_NOTABLE_NOTE.test(e.note || "")).map(e => e.note).join(" · ");
    return `<tr data-account-id="${esc(a.id)}" data-flow-date="${esc(row.date)}">
      <th scope="row"><time datetime="${esc(row.date)}">${esc(row.date.slice(5))}</time></th>
      <td class="cash-flows-list-account">${esc([a.memberName, a.name].filter(Boolean).join(" · "))}</td>
      <td>${cashFlowsAmountMarkup(entries)}</td>
      <td class="cash-flows-list-note"${note ? ` title="${esc(note)}"` : ""}>${note ? `<span>${esc(note)}</span>` : ""}</td>
    </tr>`;
  }));
  const all = accounts.flatMap(a => totals.get(String(a.id)) || []);
  return `<table class="cash-flows-table cash-flows-list">
    <caption class="sr-only">일자별 계좌별 순입출금, 최신 날짜순</caption>
    <thead><tr><th scope="col">일자</th><th scope="col">계좌</th><th scope="col">금액(만원)</th><th scope="col">메모</th></tr></thead>
    <tbody><tr class="cash-flows-total"><th scope="row">${matrix.year == null ? "순입금 합계" : "연간 순입금"}</th><td class="cash-flows-list-account">${accounts.length}개 계좌</td><td>${cashFlowsAmountMarkup(all)}</td><td></td></tr>
    ${body.join("")}</tbody>
  </table>`;
}

function cashFlowsTableMarkup(matrix) {
  const { accounts, rows, totals } = matrix;
  const cells = (values, date = "") => accounts.map(a => {
    const entries = values.get(String(a.id));
    // Routine import notes and total counts add noise; retain explanations only
    // for estimated/corrective funding and exceptional non-cash settlements.
    const title = date ? (entries || [])
      .filter(e => CASH_FLOW_NOTABLE_NOTE.test(e.note || ""))
      .map(e => `${Number(e.amount).toLocaleString("ko-KR", { maximumFractionDigits: 8 })} ${e.currency || "KRW"} · ${e.note}`)
      .join("\n") : "";
    return `<td data-account-id="${esc(a.id)}" data-flow-date="${esc(date)}"${title ? ` title="${esc(title)}"` : ""}>${cashFlowsAmountMarkup(entries)}</td>`;
  }).join("");
  return `<table class="cash-flows-table cash-flows-matrix">
    <caption class="sr-only">계좌별 일자별 순입출금, 최신 날짜순</caption>
    <thead><tr><th scope="col">일자</th>${accounts.map(a => `<th scope="col"><span>${esc(a.memberName || "")}</span><strong>${esc(a.name)}</strong></th>`).join("")}</tr></thead>
    <tbody><tr class="cash-flows-total"><th scope="row">${matrix.year == null ? "순입금 합계" : "연간 순입금"}</th>${cells(totals)}</tr>
    ${rows.map(row => `<tr><th scope="row"><time datetime="${esc(row.date)}">${esc(row.date.slice(5))}</time></th>${cells(row.cells, row.date)}</tr>`).join("")}</tbody>
  </table>`;
}

// 입출금 입력 창 — 추가 단추로 열기, 입금·출금 토글, 저장. 저장되면 onSaved(보낸 값)를 부른다.
// currentMatrix·currentSelection은 팝업이 지금 들고 있는 표와 계좌 선택(null = 전체)을 돌려준다.
function bindCashFlowEntryForm(currentMatrix, currentSelection, onSaved) {
  const entryModal = document.getElementById("cashFlowEntryModal");
  const entryForm = document.getElementById("cashFlowEntryForm");
  const entryStatus = document.getElementById("cashFlowEntryStatus");
  const entryFields = document.getElementById("cashFlowEntryFields");
  const entrySave = document.getElementById("cashFlowEntrySave");
  let saving = false;
  document.getElementById("cashFlowsAdd").addEventListener("click", () => {
    const fullMatrix = currentMatrix();
    const selectedIds = currentSelection();
    if (!fullMatrix) return;
    entryForm.reset();
    setCashFlowSide("deposit");   // hidden input은 reset으로 돌아가지 않는다
    const accountInput = document.getElementById("cashFlowAccount");
    accountInput.innerHTML = fullMatrix.accounts.map(a => `<option value="${esc(a.id)}">${esc(a.memberName || "")} · ${esc(a.name)}</option>`).join("");
    if (selectedIds?.size === 1) accountInput.value = [...selectedIds][0];
    const parts = new Intl.DateTimeFormat("en", {timeZone:"Asia/Seoul", year:"numeric", month:"2-digit", day:"2-digit"}).formatToParts(new Date());
    document.getElementById("cashFlowDate").value = ["year", "month", "day"].map(k => parts.find(p => p.type === k).value).join("-");
    entryStatus.textContent = "";
    entryModal.showModal();
    document.getElementById("cashFlowAmount").focus();
  });
  // 입출금 구분은 드롭다운 대신 토글 버튼(2026-12-01 사용자 지시) — 값은 hidden #cashFlowSide.
  function setCashFlowSide(side) {
    const value = side === "withdrawal" ? "withdrawal" : "deposit";
    document.getElementById("cashFlowSide").value = value;
    document.querySelectorAll(".cash-flow-side-toggle .seg-btn").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.side === value);
      btn.setAttribute("aria-pressed", String(btn.dataset.side === value));
    });
  }
  document.querySelectorAll(".cash-flow-side-toggle .seg-btn").forEach(btn => {
    btn.addEventListener("click", () => setCashFlowSide(btn.dataset.side));
  });
  document.getElementById("cashFlowEntryClose").addEventListener("click", () => { if (!saving) entryModal.close(); });
  entryModal.addEventListener("cancel", e => { if (saving) e.preventDefault(); });
  entryForm.addEventListener("submit", async e => {
    e.preventDefault();
    if (saving) return;
    let payload;
    try {
      payload = cashFlowEntryPayload({
        accountId: document.getElementById("cashFlowAccount").value,
        date: document.getElementById("cashFlowDate").value,
        side: document.getElementById("cashFlowSide").value,
        amount: document.getElementById("cashFlowAmount").value,
        note: document.getElementById("cashFlowNote").value,
      });
    } catch (err) { entryStatus.textContent = err.message; return; }
    saving = true;
    entryFields.disabled = entrySave.disabled = true;
    entryStatus.textContent = "저장 중…";
    try {
      await apiSaveCashFlow(payload);
    } catch (err) {
      entryStatus.textContent = `저장 확인 실패: ${err.message || err}. 내역 확인 후 재시도하세요.`;
      saving = false;
      entryFields.disabled = entrySave.disabled = false;
      return;
    }
    saving = false;
    entryFields.disabled = entrySave.disabled = false;
    entryModal.close();
    await onSaved(payload);
  });
}

function initCashFlowsModal() {
  const modal = document.getElementById("cashFlowsModal");
  const status = document.getElementById("cashFlowsStatus");
  const wrap = document.getElementById("cashFlowsTableWrap");
  const switches = document.getElementById("cashFlowsAccounts");
  const yearLabel = document.getElementById("cashFlowsYear");
  const prevYear = document.getElementById("cashFlowsPrevYear");
  const nextYear = document.getElementById("cashFlowsNextYear");
  const currentYear = Number(new Intl.DateTimeFormat("en", { timeZone: "Asia/Seoul", year: "numeric" }).format(new Date()));
  let selectedYear = currentYear;
  let minYear = currentYear;
  let maxYear = currentYear;
  let fullMatrix = null;
  let selectedIds = null; // null = all, Set = explicit selection (including none)
  let requestId = 0;
  // 보기: 목록(기본) ↔ 표. 이 브라우저에 기억한다.
  const viewButton = document.getElementById("cashFlowsView");
  const savedView = typeof storageGet === "function" ? storageGet("portfolio.cashFlows.view") : null;
  let view = savedView === "table" ? "table" : "list";
  viewButton?.addEventListener("click", () => {
    view = view === "list" ? "table" : "list";
    if (typeof storageSet === "function") storageSet("portfolio.cashFlows.view", view);
    renderMatrix();
  });
  bindCashFlowEntryForm(() => fullMatrix, () => selectedIds, async payload => {
    selectedYear = Number(payload.flow_date.slice(0, 4));
    if (selectedIds !== null) selectedIds.add(String(payload.account_id));
    await loadMatrix();
    if (typeof performanceChartOpen !== "undefined" && performanceChartOpen) {
      try { await reloadPerformanceChart(); } catch { /* Ledger already saved; do not offer a duplicate save. */ }
    }
  });
  function renderMatrix() {
    if (!fullMatrix) return;
    const matrix = filterCashFlowsMatrix(fullMatrix, selectedIds, selectedYear);
    yearLabel.textContent = `${selectedYear}년`;
    prevYear.disabled = selectedYear <= minYear;
    nextYear.disabled = selectedYear >= maxYear;
    const list = view === "list";
    wrap.innerHTML = !matrix.accounts.length ? "" : list ? cashFlowsListMarkup(matrix) : cashFlowsTableMarkup(matrix);
    if (viewButton) {
      viewButton.textContent = list ? "표" : "목록";
      viewButton.title = list ? "계좌×날짜 표로 보기" : "날짜순 목록으로 보기";
      viewButton.setAttribute("aria-label", viewButton.title);
    }
    wrap.scrollTop = 0;
    wrap.scrollLeft = 0;
    status.textContent = !matrix.accounts.length ? "표시할 계좌를 선택하세요."
      : `${selectedYear}년 · ${matrix.accounts.length}개 계좌 · ${matrix.rows.length}일 · ${matrix.count}건 · 최신순${matrix.count ? "" : " · 등록된 내역 없음"}`;
    switches.querySelectorAll("[data-cash-group]").forEach(btn => {
      const ids = btn.dataset.cashIds.split(",");
      btn.setAttribute("aria-pressed", String(selectedIds === null || ids.every(id => selectedIds.has(id))));
    });
  }
  async function loadMatrix() {
    const token = ++requestId;
    status.textContent = "입출금 내역을 불러오는 중…";
    wrap.innerHTML = "";
    fullMatrix = null;
    switches.innerHTML = "";
    yearLabel.textContent = `${selectedYear}년`;
    prevYear.disabled = true;
    nextYear.disabled = true;
    wrap.setAttribute("aria-busy", "true");
    try {
      const [payload, portfolio] = await Promise.all([
        apiFetchCashFlows(),
        data?.members ? Promise.resolve(data) : apiFetchPortfolio(false, { compact: true }),
      ]);
      if (token !== requestId || !modal.open) return;
      const accounts = portfolio.members.flatMap(m => m.accounts.map(a => ({ ...a, memberName: m.name })));
      fullMatrix = buildCashFlowsMatrix(accounts, payload.cash_flows);
      fullMatrix.accounts = sortCashFlowAccounts(fullMatrix.accounts);
      const years = fullMatrix.rows.map(row => Number(row.date.slice(0, 4))).filter(Number.isFinite);
      minYear = Math.min(currentYear, ...years);
      maxYear = Math.max(currentYear, ...years);
      selectedYear = Math.max(minYear, Math.min(maxYear, selectedYear));
      switches.innerHTML = cashFlowGroups(fullMatrix.accounts).map(g => {
        const names = fullMatrix.accounts.filter(a => g.ids.includes(String(a.id)))
          .map(a => [a.memberName, a.name].filter(Boolean).join(" · ")).join(", ");
        return `<button type="button" class="cash-flows-switch" data-cash-group="${esc(g.key)}" data-cash-ids="${esc(g.ids.join(","))}" title="${esc(names)}" aria-pressed="false"><span aria-hidden="true" class="cash-flows-dot"></span>${esc(g.label)}</button>`;
      }).join("");
      renderMatrix();
    } catch (err) {
      if (token === requestId && modal.open) status.textContent = `불러오기 실패: ${err.message || err} · 팝업을 닫고 다시 열어주세요.`;
    } finally {
      if (token === requestId) {
        wrap.setAttribute("aria-busy", "false");
      }
    }
  }
  document.getElementById("cashFlowsOpen").addEventListener("click", () => {
    if (!modal.open) modal.showModal();
    loadMatrix();
  });
  document.getElementById("cashFlowsClose").addEventListener("click", () => modal.close());
  prevYear.addEventListener("click", () => {
    if (!fullMatrix || selectedYear <= minYear) return;
    selectedYear -= 1;
    renderMatrix();
  });
  nextYear.addEventListener("click", () => {
    if (!fullMatrix || selectedYear >= maxYear) return;
    selectedYear += 1;
    renderMatrix();
  });
  switches.addEventListener("click", e => {
    const btn = e.target.closest("button");
    if (!btn || !fullMatrix) return;
    if (btn.dataset.cashGroup) {
      selectedIds = toggleCashFlowGroup(selectedIds, fullMatrix.accounts.map(a => String(a.id)), btn.dataset.cashIds.split(","));
    }
    renderMatrix();
  });
  modal.addEventListener("close", () => { requestId += 1; });
  modal.addEventListener("click", e => {
    if (e.target !== modal) return;
    const r = modal.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) modal.close();
  });
}

(window.__loaded = window.__loaded || new Set()).add("app-cash-flows");
