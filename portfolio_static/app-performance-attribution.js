// 성과 화면 '손익 분해'(2026-12-18 사용자 지시): 표시 기간 손익을 계좌별로 주가 효과와 환율 효과로 나눈다.
// 계산은 서버(/api/performance/attribution, performance_attribution.py) — 주가 효과는 시작일 환율로 고정해 다시 계산한
// 손익 변화, 환율 효과는 나머지. 원화로 사는 해외 ETF의 환율 몫은 구성종목 통화 비중으로 추정해 따로 보인다.
// 시작일은 '기간 시작'(성과 차트 기간의 첫날) 또는 '고점'(기간 안에서 선택 계좌 합계 손익이 가장 컸던 날).
// 자리는 성과 차트 아래 #chartStats(종목 차트에선 지표판 자리). 선택은 이 브라우저에 기억한다.
const PERF_ATTRIBUTION_BASE_KEY = "portfolio.performance.attributionBase";
let performanceAttributionBase = (typeof storageGet === "function" && storageGet(PERF_ATTRIBUTION_BASE_KEY) === "peak") ? "peak" : "start";
let performanceAttribution = { key: "", data: null, error: "" };
let performanceAttributionToken = 0;

const PERF_FX_NAMES = {
  USD: "달러", JPY: "엔", EUR: "유로", CNY: "위안", HKD: "홍콩달러", GBP: "파운드", TWD: "대만달러",
  CHF: "스위스프랑", CAD: "캐나다달러", AUD: "호주달러", SGD: "싱가포르달러",
};

function performanceAttributionRequest() {
  const accounts = visibleAccounts();
  const options = performanceRequestOptions();
  return {
    accountIds: accounts.map(account => account.id),
    allAccounts: selectionMode === "all",
    options: { range: options.range, start: options.start, end: options.end, base: performanceAttributionBase },
  };
}

function performanceAttributionKey(request) {
  return JSON.stringify([request.allAccounts ? "all" : request.accountIds, request.options]);
}

async function loadPerformanceAttribution() {
  if (!performanceChartOpen) return;
  const request = performanceAttributionRequest();
  const key = performanceAttributionKey(request);
  if (performanceAttribution.key === key && (performanceAttribution.data || performanceAttribution.error)) return;
  const token = ++performanceAttributionToken;
  performanceAttribution = { key, data: null, error: "" };
  renderPerformanceAttribution();
  try {
    const data = await apiFetchPerformanceAttribution(request.accountIds, request.allAccounts, request.options);
    if (token !== performanceAttributionToken) return;
    performanceAttribution = { key, data, error: "" };
  } catch (err) {
    if (token !== performanceAttributionToken) return;
    performanceAttribution = { key, data: null, error: err.message || String(err) };
  }
  renderPerformanceAttribution();
}

// 금액은 방향 화살표 + 색(changeDirection), 비율은 시작 평가액 대비 소수 첫째 자리.
// 만원 아래(원화 계좌의 환율 효과 0 등)는 '-' — '→0원 →0.0%'가 줄마다 서면 읽기 어렵다.
function attributionCell(value, pct = null) {
  if (!Math.round(value / 10000)) return `<span class="flat">-</span>`;
  const { cls, arrow } = changeDirection(value);
  const pctText = pct != null && Number.isFinite(pct) ? `<small class="${cls}">${arrow}${fixedDigits(Math.abs(pct * 100), 1)}%</small>` : "";
  return `<span class="${cls}">${arrow}${esc(krwShort(Math.abs(value)))}</span>${pctText}`;
}

// 통화 순서는 PERF_FX_NAMES(달러·엔·유로 먼저), 모르는 통화는 뒤.
function attributionFxText(fx = []) {
  const order = Object.keys(PERF_FX_NAMES);
  const rank = currency => (order.includes(currency) ? order.indexOf(currency) : order.length);
  return [...fx].sort((a, b) => rank(a.currency) - rank(b.currency)).map(item => {
    const pct = item.change * 100;
    const sign = pct > 0 ? "+" : pct < 0 ? "−" : "";
    return `${PERF_FX_NAMES[item.currency] || item.currency} ${sign}${fixedDigits(Math.abs(pct), 1)}%`;
  }).join(" · ");
}

function attributionRowHtml(row, label, { kind = "", showEtf = false } = {}) {
  return `
    <tr class="${kind}">
      <th scope="row">${esc(label)}</th>
      <td>${esc(krwShort(row.start_value))}</td>
      <td>${attributionCell(row.pnl, row.pnl_pct)}</td>
      <td>${attributionCell(row.price, row.price_pct)}</td>
      <td>${attributionCell(row.fx, row.fx_pct)}</td>
      ${showEtf ? `<td>${attributionCell(row.fx_etf)}</td>` : ""}
    </tr>`;
}

function performanceAttributionHtml() {
  const baseButtons = [["start", "기간 시작"], ["peak", "고점"]].map(([value, label]) => {
    const active = performanceAttributionBase === value;
    return `<button class="seg-btn${active ? " active" : ""}" type="button" data-perf-attribution-base="${value}" aria-pressed="${active}">${label}</button>`;
  }).join("");
  const { data, error } = performanceAttribution;
  const head = `
    <div class="perf-attr-head">
      <strong class="perf-attr-title">손익 분해</strong>
      <div class="segmented perf-attr-base" role="group" aria-label="분해 시작일">${baseButtons}</div>
      <span class="perf-attr-caption">${data?.start ? `${esc(data.start)} → ${esc(data.end)}${data.fx?.length ? ` · 환율 ${esc(attributionFxText(data.fx))}` : ""}` : ""}</span>
    </div>`;
  if (error) return `<section class="perf-attribution">${head}<div class="chart-empty">${esc(error)}</div></section>`;
  if (!data) return `<section class="perf-attribution">${head}<div class="chart-stat-loading">손익 분해 계산 중…</div></section>`;
  if (!data.accounts?.length) return `<section class="perf-attribution">${head}<div class="chart-empty">분해할 데이터 없음</div></section>`;
  const showEtf = data.accounts.some(row => Math.round(row.fx_etf / 10000));
  const manyMembers = (data.members || []).length > 1;
  const body = (data.members || []).map(member => {
    const rows = data.accounts.filter(row => row.member === member.member)
      .map(row => attributionRowHtml(row, `${row.member} ${row.name}`, { showEtf })).join("");
    const subtotal = manyMembers && member.count > 1 ? attributionRowHtml(member, `${member.member} 합계`, { kind: "perf-attr-subtotal", showEtf }) : "";
    return rows + subtotal;
  }).join("");
  const total = data.accounts.length > 1 ? attributionRowHtml(data.total, "합계", { kind: "perf-attr-total", showEtf }) : "";
  const notes = [
    "손익 = 평가액 + 매매 현금 + 세후 배당의 변화(입출금 제외), 비율은 시작 평가액 대비",
    "주가 효과 = 시작일 환율로 고정해 다시 계산한 손익, 환율 효과 = 나머지",
    showEtf ? "ETF 추정 = 원화로 사는 해외 ETF의 환율 몫(환율 효과에 포함), 지금 구성종목의 통화 비중 기준" : "",
  ].filter(Boolean);
  return `
    <section class="perf-attribution">
      ${head}
      <div class="perf-attr-wrap">
        <table class="perf-attr-table">
          <thead><tr>
            <th scope="col">계좌</th><th scope="col">시작 평가액</th><th scope="col">손익</th>
            <th scope="col">주가 효과</th><th scope="col">환율 효과</th>${showEtf ? `<th scope="col">환율 중 ETF 추정</th>` : ""}
          </tr></thead>
          <tbody>${body}${total}</tbody>
        </table>
      </div>
      <ul class="perf-attr-notes">${notes.map(note => `<li>${esc(note)}</li>`).join("")}</ul>
    </section>`;
}

function renderPerformanceAttribution() {
  const el = document.getElementById("chartStats");
  if (!el || !performanceChartOpen) return;
  el.innerHTML = performanceAttributionHtml();
  el.querySelectorAll("[data-perf-attribution-base]").forEach(button => {
    button.addEventListener("click", () => {
      if (performanceAttributionBase === button.dataset.perfAttributionBase) return;
      performanceAttributionBase = button.dataset.perfAttributionBase === "peak" ? "peak" : "start";
      storageSet(PERF_ATTRIBUTION_BASE_KEY, performanceAttributionBase);
      loadPerformanceAttribution();
    });
  });
}

(window.__loaded = window.__loaded || new Set()).add("app-performance-attribution");
