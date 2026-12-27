function renderWatchPending() {
  const list = document.getElementById("watchPending");
  const apply = document.getElementById("watchApply");
  list.innerHTML = watchPending.map(item => `
    <li>
      <span><strong>${esc(item.ticker)}</strong> · ${esc(item.name)} · ${esc(item.currency)}</span>
      <button class="ghost-btn" type="button" data-watch-remove="${esc(item.ticker)}">삭제</button>
    </li>
  `).join("");
  apply.disabled = watchPending.length === 0;
  apply.title = watchPending.length === 0 ? "검색 결과를 추가한 뒤 적용할 수 있습니다." : `${watchPending.length}개 종목 적용`;
  list.querySelectorAll("[data-watch-remove]").forEach(btn => {
    btn.addEventListener("click", () => {
      watchPending = watchPending.filter(item => item.ticker !== btn.dataset.watchRemove);
      renderWatchPending();
    });
  });
  updateWatchHint();
}

function setWatchStatus(message, error = false) {
  const el = document.getElementById("watchStatus");
  el.textContent = message || "";
  el.classList.toggle("error", error);
  syncWatchPanel();
}

// 새 종목 등록 영역은 입력값이나 진행 중인 내용이 있을 때만 검색 결과 아래에 펼친다.
function syncWatchPanel() {
  const query = document.getElementById("tickerSearchInput")?.value.trim();
  const status = document.getElementById("watchStatus")?.textContent;
  document.getElementById("watchPanel")?.classList
    .toggle("hidden", !(query || status || watchLookupResult || watchCandidates.length || watchPending.length));
}

// 입력을 고치거나 결과를 추가해 조회 영역을 비운다. 번호도 올려, 날아가 있던 조회 응답이 뒤늦게 종목을 띄우지 못하게 한다.
function resetWatchLookup() {
  watchLookupSeq += 1;
  setWatchStatus("");
  renderWatchLookup(null);
  renderWatchCandidates([]);
}

// 회사명으로 찾기(2026-12-27): 티커로 못 찾으면 서버가 이름이 비슷한 종목 후보를 준다 — 고르면 그 티커로 다시 조회한다.
function renderWatchCandidates(candidates = []) {
  watchCandidates = candidates || [];
  const box = document.getElementById("watchCandidates");
  if (!box) return;
  box.classList.toggle("hidden", !watchCandidates.length);
  box.innerHTML = watchCandidates.map((item, index) => `
    <button class="ticker-search-result" type="button" data-watch-candidate="${index}">
      <strong>${esc(item.ticker)}</strong>
      <span>${esc(item.name)}</span>
      <small>${esc([item.exchange, item.type, item.registered ? "등록됨" : ""].filter(Boolean).join(" · "))}</small>
    </button>`).join("");
  syncWatchPanel();
}

// 조회는 종목마다 걸리는 시간이 달라 응답 순서가 뒤바뀔 수 있다 — 가장 최근에 시작한 조회의 응답만 반영한다(2026-12-27).
// 늦게 온 옛 응답이 화면을 덮으면 보이는 종목과 '추가하기'로 들어가는 종목이 달라진다.
async function lookupWatchTicker(query) {
  const seq = watchLookupSeq += 1;
  setWatchStatus("검색 중...");
  renderWatchCandidates([]);
  try {
    const payload = await apiLookupTicker(query);
    if (seq !== watchLookupSeq) return;
    if (!payload.ticker && payload.candidates?.length) {
      renderWatchLookup(null);
      renderWatchCandidates(payload.candidates);
      setWatchStatus(`'${query}' 티커는 없습니다. 이름이 비슷한 종목 ${payload.candidates.length}개 — 고르면 조회합니다.`);
      return;
    }
    renderWatchLookup(payload.ticker);
    setWatchStatus(payload.ticker?.registered ? "이미 관리종목에 등록된 종목입니다." : "");
  } catch (err) {
    if (seq !== watchLookupSeq) return;
    renderWatchLookup(null);
    setWatchStatus(err.message || String(err), true);
  }
}

function updateWatchHint() {
  const hint = document.getElementById("watchHint");
  syncWatchPanel();
  if (!hint) return;
  if (watchPending.length > 0) {
    hint.textContent = `${watchPending.length}개 종목이 적용 대기 중입니다.`;
    return;
  }
  if (watchLookupResult) {
    hint.textContent = "검색 결과를 먼저 추가한 뒤 적용하세요.";
    return;
  }
  hint.textContent = "검색 후 추가하면 적용할 수 있습니다.";
}

function renderWatchLookup(item = null) {
  watchLookupResult = item;
  const result = document.getElementById("watchResult");
  const add = document.getElementById("watchAdd");
  if (!item) {
    result.textContent = "-";
    add.disabled = true;
    add.textContent = "추가";
    add.classList.remove("watch-add-ready");
    updateWatchHint();
    return;
  }
  const alreadyPending = watchPending.some(row => row.ticker === item.ticker);
  const alreadyRegistered = Boolean(item.registered);
  const blocked = alreadyPending || alreadyRegistered;
  result.textContent = `${item.ticker} · ${item.name} · ${item.currency} · ${item.category}${alreadyRegistered ? " · 이미 등록됨" : ""}`;
  add.disabled = blocked;
  add.textContent = alreadyPending ? "추가됨" : alreadyRegistered ? "등록됨" : "추가하기";
  add.classList.toggle("watch-add-ready", !blocked);
  updateWatchHint();
}

function initWatchlistControls() {
  const input = document.getElementById("tickerSearchInput");
  document.getElementById("watchLookup").addEventListener("click", () => {
    const query = input.value.trim();
    if (query) lookupWatchTicker(query);
  });
  document.getElementById("watchCandidates")?.addEventListener("click", event => {
    const button = event.target.closest("[data-watch-candidate]");
    const item = button ? watchCandidates[Number(button.dataset.watchCandidate)] : null;
    if (item) lookupWatchTicker(item.ticker);
  });
  document.getElementById("watchAdd").addEventListener("click", () => {
    if (!watchLookupResult) return;
    if (!watchPending.some(item => item.ticker === watchLookupResult.ticker)) {
      watchPending = [...watchPending, watchLookupResult];
      renderWatchPending();
    }
    input.value = "";
    renderTickerSearchResults("");
    resetWatchLookup();
  });
  document.getElementById("watchApply").addEventListener("click", async () => {
    if (!watchPending.length) return;
    setWatchStatus("등록 중...");
    document.getElementById("watchApply").disabled = true;
    try {
      const result = await apiAddWatchlist(watchPending);
      watchPending = [];
      renderWatchPending();
      statsData = {};
      statsLoadKey = "";
      statsFetchedTickers = new Set();
      await load();
      // 서버가 새 종목을 관심목록 그룹에 자동 배정한다(2026-11-27) — 그룹 목록도 다시 받아 바로 보이게
      if (typeof loadInterestWatchlists === "function") loadInterestWatchlists().catch(() => {});
      setWatchStatus(result.message || "등록되었습니다. 동기화는 백그라운드에서 진행됩니다.");
    } catch (err) {
      setWatchStatus(err.message || String(err), true);
      renderWatchPending();
    } finally {
      document.getElementById("watchApply").disabled = false;
    }
  });
  renderWatchPending();
}

// 파일 끝 로드 마커 — 파스 에러·태그 미닫힘 시 이 줄이 실행되지 않아 부트 검사에 걸린다
(window.__loaded = window.__loaded || new Set()).add("app-watchlist");
