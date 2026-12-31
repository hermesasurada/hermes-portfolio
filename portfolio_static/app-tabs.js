function statsRows(rows) {
  return rows.map(row => {
    const stats = statsData[row.ticker] || {};
    const rsi = stats.rsi || {};
    const bb = stats.bollinger_pband || {};
    // 기간 수익률은 항상 배당 재투자 값(서버 performance_tr)을 쓴다(2026-11-07 사용자 지시). 정렬도 이 값으로 된다.
    // 아직 계산되지 않은 종목은 가격 수익률로 두되 전 기간을 '일부 반영(P)'으로 표시한다.
    const hasTr = Boolean(stats.performance_tr);
    const perf = (hasTr ? stats.performance_tr : stats.performance) || {};
    const perfQuality = hasTr ? (stats.performance_tr_quality || {})
      : Object.fromEntries(PERF_PERIOD_KEYS.map(key => [key, "P"]));
    const isEtf = (row.assetClass || row.asset_class) === "etf";
    const isIndex = (row.assetClass || row.asset_class) === "index";
    const hideFundamentals = isEtf || isIndex;
    const marketCap = isEtf ? Number(stats.aum) : isIndex ? null : Number(stats.market_cap);
    return {
      ...row,
      market_cap: marketCap,
      market_cap_usd: toUsd(marketCap, row.currency),
      aum: isEtf ? stats.aum : null,
      dividend_yield: isIndex ? null : stats.dividend_yield,
      dividend_raise: isIndex ? null : stats.dividend_raise,
      dividend_growth_5y: isIndex ? null : stats.dividend_growth_5y,
      yield_on_cost: isIndex ? null : yieldOnCost(stats.dividend_yield, row.current_price, row.cost_basis, row.qty),
      dividend_streak_years: isIndex ? null : stats.dividend_streak_years,
      dividend_streak_floor: isIndex ? null : stats.dividend_streak_floor,
      dividend_growth_streak_years: isIndex ? null : stats.dividend_growth_streak_years,
      trend_return: stats.trend_return,
      trend_deviation: stats.trend_deviation,
      trend_strength: stats.trend_strength,
      trend10_return: stats.trend10_return,
      trend10_deviation: stats.trend10_deviation,
      trend10_strength: stats.trend10_strength,
      beta: stats.beta,
      beta_adj: stats.beta_adj,
      next_earnings_date: stats.next_earnings_date || row.next_earnings_date || null,
      rsi_day: rsi.day,
      rsi_week: rsi.week,
      rsi_month: rsi.month,
      bb_day: bb.day,
      bb_week: bb.week,
      bb_month: bb.month,
      ma20_pct: stats.ma20_pct,
      ma50_pct: stats.ma50_pct,
      ma200_pct: stats.ma200_pct,
      trailing_pe: hideFundamentals ? null : stats.trailing_pe,
      forward_pe: hideFundamentals ? null : stats.forward_pe,
      price_to_book: hideFundamentals ? null : stats.price_to_book,
      ev_to_ebitda: hideFundamentals ? null : stats.ev_to_ebitda,
      price_to_sales: hideFundamentals ? null : stats.price_to_sales,
      peg_ratio: hideFundamentals ? null : stats.peg_ratio,
      current_ratio: hideFundamentals ? null : stats.current_ratio,
      net_cash: hideFundamentals ? null : stats.net_cash,
      expense_ratio: isEtf ? stats.expense_ratio : null,   // ETF 운용보수(%) — 개별주·지수는 없음
      gross_margin: hideFundamentals ? null : stats.gross_margin,
      operating_margin: hideFundamentals ? null : stats.operating_margin,
      ebitda_margin: hideFundamentals ? null : stats.ebitda_margin,
      profit_margin: hideFundamentals ? null : stats.profit_margin,
      return_on_assets: hideFundamentals ? null : stats.return_on_assets,
      return_on_equity: hideFundamentals ? null : stats.return_on_equity,
      revenue_growth: hideFundamentals ? null : stats.revenue_growth,
      earnings_growth: hideFundamentals ? null : stats.earnings_growth,
      earnings_quarterly_growth: hideFundamentals ? null : stats.earnings_quarterly_growth,
      debt_to_equity: hideFundamentals ? null : stats.debt_to_equity,
      free_cash_flow: hideFundamentals ? null : stats.free_cash_flow,
      financial_currency: hideFundamentals ? null : stats.financial_currency,
      payout_ratio: hideFundamentals ? null : stats.payout_ratio,
      short_percent_float: hideFundamentals ? null : stats.short_percent_float,
      short_percent_shares: hideFundamentals ? null : stats.short_percent_shares,
      short_ratio: hideFundamentals ? null : stats.short_ratio,
      insider_ownership: hideFundamentals ? null : stats.insider_ownership,
      institutional_ownership: hideFundamentals ? null : stats.institutional_ownership,
      drawdown_52w: stats.drawdown_52w,
      perf_1w: perf.one_week,
      perf_1m: perf.one_month,
      perf_3m: perf.three_month,
      perf_6m: perf.six_month,
      perf_ytd: perf.ytd,
      perf_1y: perf.one_year,
      perf_3y: priceReturnCagr(perf.three_year, 3),
      perf_5y: priceReturnCagr(perf.five_year, 5),
      perf_10y: priceReturnCagr(perf.ten_year, 10),
      perf_quality: Object.fromEntries(Object.entries(PERF_COLUMN_PERIODS).map(([column, period]) => [column, perfQuality[period] || null]))
    };
  });
}

function hasMissingTechnicalStats(stats) {
  if (!stats) return true;
  const rsi = stats.rsi || {};
  const bb = stats.bollinger_pband || {};
  return ["day", "week", "month"].some(key => !Number.isFinite(Number(rsi[key])) || !Number.isFinite(Number(bb[key])));
}

function resetStatsForPriceMode() {
  statsData = {};
  statsFetchedTickers = new Set();
  statsLoadKey = "";
  chartStatsLoadKey = "";
}

async function loadStatsForRows(rows) {
  const tickers = Array.from(new Set(rows.map(row => row.ticker).filter(Boolean))).sort();
  const missing = tickers.filter(ticker => !statsData[ticker] || (!statsFetchedTickers.has(ticker) && hasMissingTechnicalStats(statsData[ticker])));
  const extendedMode = usExtendedEnabled();
  const key = `${extendedMode ? "extended" : "regular"}:${missing.join(",")}`;
  if (!missing.length || statsLoadKey === key || statsInFlight) return;
  statsLoadKey = key;
  // 관심목록은 통계가 표의 본체라 스켈레톤/에러를 tbody에 직접 그린다.
  // 세부내역은 보유 데이터가 이미 그려져 있으므로 표를 덮지 않는다(통계탭
  // 제거 후 죽은 #statsRows에 에러가 그려져 안 보이던 회귀 수정).
  const target = interestModeActive() ? document.getElementById("interestRows") : null;
  if (target && !target.children.length) target.innerHTML = skeletonRows(interestRenderedColumns.length);
  statsInFlight = (async () => {
    const payload = await apiFetchStats(missing, extendedMode);
    if (usExtendedEnabled() !== extendedMode) return;
    statsData = { ...statsData, ...(payload.stats || {}) };
    missing.forEach(ticker => statsFetchedTickers.add(ticker));
  })();
  let failed = false;
  try {
    await statsInFlight;
  } catch (err) {
    // 실패를 사용자에게 보이게 하고, 같은 key 가드에 막혀 영영 재시도
    // 못 하는 일이 없도록 리셋한다. 단 여기서 곧바로 재렌더하면
    // 렌더→재조회→실패→재렌더 무한 루프가 되므로, 재시도는 다음
    // 자연 렌더(사용자 조작·자동갱신)에 맡긴다.
    failed = true;
    statsLoadKey = "";
    const message = `통계 조회 실패: ${err.message || String(err)}`;
    if (target) target.innerHTML = interestEmptyRow(message);
    else if (window.__bootBanner) window.__bootBanner(message);
  } finally {
    statsInFlight = null;
    // 요청 중 계좌·통화 필터나 관심그룹이 바뀌었을 수 있으므로, 캡처된
    // 이전 rows가 아니라 현재 화면 기준으로 다시 그려 누락 종목을 후속 조회한다.
    if (!failed) {
      if (interestModeActive()) scheduleInterestMainTable();
      else renderTable();
    }
  }
}

function dividendSelectionKey() {
  if (selectionMode === "all") return "all";
  return Array.from(selectedAccounts).sort((a, b) => String(a).localeCompare(String(b), "ko-KR", { numeric: true })).join(",");
}

async function loadDividendsForSelection() {
  const key = dividendSelectionKey();
  if (dividendInFlight || dividendLoadKey === key) return;
  // 계좌 데이터가 오기 전(첫 로딩 중 버튼을 누른 경우)엔 키를 잡지 않는다 — 잡아 두면 이후 렌더가
  // '이미 불러옴'으로 보고 팝업이 빈 채로 남는다. 데이터가 오면 renderTable이 팝업을 다시 그린다.
  if (!data?.members) {
    document.getElementById("dividendRows").innerHTML = skeletonRows(15);
    return;
  }
  dividendLoadKey = key;
  const accounts = visibleAccounts();
  const allAccounts = selectionMode === "all";
  document.getElementById("dividendRows").innerHTML = skeletonRows(15);
  dividendInFlight = apiFetchDividends(accounts.map(account => account.id), allAccounts);
  try {
    dividendData = await dividendInFlight;
    renderDividendTable();
  } catch (err) {
    document.getElementById("dividendRows").innerHTML = `<tr><td colspan="15">${esc(err.message || String(err))}</td></tr>`;
  } finally {
    dividendInFlight = null;
  }
}

// ── 배당 표의 칸·줄 조각 ──
function dividendDateCell(value, estimated) {
  return `<span class="${estimated ? "estimated-date" : "confirmed-date"}">${dividendDateText(value)}</span>`;
}

  // 계좌 칸은 이름만(2026-12-05 사용자 지시 — 계좌명 삭제). 계좌명은 칸에 올리면 보이는 설명으로만 남긴다.
function dividendAccountNames() {
  return new Map((typeof flattenAccounts === "function" && data?.members ? flattenAccounts() : [])
    .map(account => [String(account.id), account.name]));
}

function dividendTargetCell(row, accountNames) {
  const owner = dividendOwnerOf(row);
  const account = accountNames.get(String(row.account_id ?? "")) || "";
  return `<td data-dcol="target" class="dividend-target" title="${esc(account ? `${owner} · ${account}` : owner)}"><span class="dividend-owner">${esc(owner)}</span></td>`;
}

  // 종목 칸 앞 로고(2026-12-05): 계좌·관심목록과 같은 로고(logoMarkup), 로고 정보는 시세 목록(data.tickers)에서
// 좁은 화면은 계좌 열 대신 종목명 아래에 계좌 이름을 적는다(2026-12-31, CSS로 전환)
function dividendNameTarget(row) {
  return `<small class="dividend-name-target">${esc(dividendOwnerOf(row))}</small>`;
}

// 열 순서. 좁은 화면은 지급일·종목(계좌)·실지급액·주당배당을 앞에 두고 나머지는 오른쪽으로 민다(2026-12-31).
const DIVIDEND_COLUMNS = ["pay", "target", "name", "yield", "amount", "qty", "gross", "tax", "tax-rate", "net", "fx", "net-krw", "growth", "ex", "detail"];
const DIVIDEND_MOBILE_COLUMNS = ["pay", "name", "net-krw", "amount", "yield", "qty", "gross", "tax", "tax-rate", "net", "fx", "growth", "ex", "detail", "target"];
function arrangeDividendColumns() {
  const order = window.matchMedia?.("(max-width: 980px)")?.matches ? DIVIDEND_MOBILE_COLUMNS : DIVIDEND_COLUMNS;
  document.querySelectorAll("#dividendTableWrap tr").forEach(row => {
    const cells = [...row.children];
    if (cells.length !== order.length || cells.every((cell, index) => cell.dataset.dcol === order[index])) return;
    row.append(...order.map(key => cells.find(cell => cell.dataset.dcol === key)));
  });
}

function dividendNameCell(row) {
  const name = row.name || row.ticker || "-";
  const meta = typeof findTickerMeta === "function" ? findTickerMeta(row.ticker) : null;
  return `<td data-dcol="name" class="dividend-name" title="${esc(name)}"><span class="dividend-name-wrap">${logoMarkup({ ticker: row.ticker, name, logo: meta?.logo })}<a class="ticker-link" href="${esc(chartHref(row.ticker))}" data-chart-ticker="${esc(row.ticker)}">${esc(name)}</a></span>${dividendNameTarget(row)}</td>`;
}

  // 금액·세율·환율은 자릿수를 고정해 오른쪽 정렬에서 소수점이 세로로 맞게 한다(2026-12-05 사용자 지적 '정렬이 이상해')
function dividendTaxRateText(value) {
  const rate = Number(value);
  return Number.isFinite(rate) && rate !== 0 ? fixedDigits(rate, 2) : "-";
}

function dividendTaxMoneyText(value, currency) {
  const tax = Number(value);
  return Number.isFinite(tax) && tax !== 0 ? dividendTableMoneyText(tax, currency) : "-";
}

function dividendPayDateValue(row) {
  const value = String(row.pay_date || "").slice(0, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : "";
}

// 지급일이 오늘보다 앞선 행만 '지난 배당'이다. 오늘 지급분은 오늘 마커 아래(앞으로 올 쪽)에 둔다
// (2026-09-29 사용자 지시 — 9/29 지급 QLD가 마커 위에 붙어 있었다). 행 스타일도 같은 기준을 쓴다.
function dividendIsPastPayment(row, today) {
  return Boolean(dividendPayDateValue(row)) && dividendPayDateValue(row) < today;
}

// 지급일 정렬일 때 지난 배당과 앞으로 올 배당 사이에 '오늘' 표식 줄을 끼운다.
function insertDividendTodayMarker(groupedRows, rows, today) {
  const dateSort = sortState.dividend?.key === "pay_date";
  const boundaryPaidState = (sortState.dividend?.dir || 1) < 0;
  const hasPaid = rows.some(row => dividendIsPastPayment(row, today));
  const hasUpcoming = rows.some(row => dividendPayDateValue(row) >= today);
  if (dateSort && hasPaid && hasUpcoming) {
    const targetIndex = groupedRows.findIndex(item => {
      if (item.kind !== "row") return false;
      return Boolean(dividendPayDateValue(item.row)) && dividendIsPastPayment(item.row, today) === boundaryPaidState;
    });
    if (targetIndex >= 0) {
      const target = groupedRows[targetIndex];
      const previous = groupedRows[targetIndex - 1];
      const currentMonth = today.slice(0, 7);
      // 경계 대상이 다음/이전 달의 첫 행이면 해당 월 헤더보다 먼저 넣어
      // '오늘' 표식이 잘못된 달 섹션 안으로 들어가지 않게 한다.
      const insertIndex = previous?.kind === "month" && target.monthKey !== currentMonth
        ? targetIndex - 1
        : targetIndex;
      groupedRows.splice(insertIndex, 0, { kind: "today" });
    }
  }
}

// 항목 줄무늬(2026-11-26 사용자 지시 '항목 간 구분'): 한 배당 회차(같은 종목·회차의 대상별 줄 묶음)마다
// 바탕을 번갈아 깐다. 행 단위 줄무늬가 아니라 묶음 단위라 이어진 줄은 같은 바탕이다. 달이 바뀌면 처음부터.
function dividendBandFlags(groupedRows) {
  let bandIndex = -1;
  return groupedRows.map((item, itemIndex) => {
    if (item.kind === "month") bandIndex = -1;
    if (item.kind !== "row") return false;
    if (!dividendRowContinues(groupedRows[itemIndex - 1], item)) bandIndex += 1;
    return bandIndex % 2 === 1;
  });
}

function dividendTodayRowMarkup(today) {
  const [todayYear, todayMonth, todayDay] = today.split("-").map(Number);
  const todayLabel = `${todayMonth}월 ${todayDay}일`;
  return `
      <tr class="dividend-today-row">
        <td colspan="15">
          <span class="dividend-today-marker">
            <span class="dividend-today-dot" aria-hidden="true"></span>
            <strong>오늘</strong>
            <time datetime="${todayYear}-${String(todayMonth).padStart(2, "0")}-${String(todayDay).padStart(2, "0")}">${todayLabel}</time>
          </span>
        </td>
      </tr>
    `;
}

function dividendMonthRowMarkup(item, collapsed) {
  return `
    <tr class="dividend-month-row ${collapsed ? "collapsed" : ""}" data-month="${esc(item.key)}">
      <td colspan="15">
        <div class="dividend-month-summary">
          <button class="dividend-month-toggle" type="button" aria-expanded="${collapsed ? "false" : "true"}" aria-label="${collapsed ? "월별 배당 펼치기" : "월별 배당 접기"}"></button>
          <span>${esc(item.label)}</span>
          <strong>${dividendKrwText(item.total)}</strong>
        </div>
      </td>
    </tr>
  `;
}

  // 같은 종목·같은 회차가 대상(계좌 주인)마다 한 줄씩 이어지면, 둘째 줄부터는 대상별 숫자만 남긴다 —
  // 지급일·종목명·주당배당금·배당율·배당락일·상세는 윗줄과 같아 되풀이하지 않는다. 합치지 않으므로 값은 그대로다.
function dividendContinuedRowMarkup(row, paid, bandClass, accountNames) {
  return `
    <tr class="${paid ? "dividend-paid-row" : "dividend-upcoming-row"} dividend-same-row${bandClass}">
      <td data-dcol="pay"></td>
      ${dividendTargetCell(row, accountNames)}
      <td data-dcol="name" class="dividend-name"><span class="sr-only">${esc(row.name || row.ticker || "-")}</span>${dividendNameTarget(row)}</td>
      <td data-dcol="yield" class="dividend-yield"></td>
      <td data-dcol="amount"></td>
      <td data-dcol="qty">${dividendQtyCell(row)}</td>
      <td data-dcol="gross">${dividendTableMoneyText(row.gross, row.currency)}</td>
      <td data-dcol="tax" class="tax-dividend">${dividendTaxMoneyText(row.tax, row.currency)}</td>
      <td data-dcol="tax-rate" class="tax-rate">${dividendTaxRateText(row.tax_rate)}</td>
      <td data-dcol="net" class="net-dividend">${dividendTableMoneyText(row.net, row.currency)}</td>
      <td data-dcol="fx" class="fx-rate">${dividendTableFxText(row.fx_rate)}</td>
      <td data-dcol="net-krw" class="net-krw">${dividendKrwText(row.net_krw)}</td>
      <td data-dcol="growth" class="dividend-growth"></td>
      <td data-dcol="ex" class="dividend-ex-date"></td>
      <td data-dcol="detail" class="dividend-detail-cell"></td>
    </tr>
  `;
}

function dividendFullRowMarkup(row, paid, bandClass, accountNames) {
  return `
    <tr class="${paid ? "dividend-paid-row" : "dividend-upcoming-row"}${bandClass}">
      <td data-dcol="pay">${dividendDateCell(row.pay_date, row.pay_date_estimated)}</td>
      ${dividendTargetCell(row, accountNames)}
      ${dividendNameCell(row)}
      <td data-dcol="yield" class="dividend-yield">${dividendYieldChip(row.dividend_yield)}</td>
      <td data-dcol="amount">${dividendAmountCell(row)}</td>
      <td data-dcol="qty">${dividendQtyCell(row)}</td>
      <td data-dcol="gross">${dividendTableMoneyText(row.gross, row.currency)}</td>
      <td data-dcol="tax" class="tax-dividend">${dividendTaxMoneyText(row.tax, row.currency)}</td>
      <td data-dcol="tax-rate" class="tax-rate">${dividendTaxRateText(row.tax_rate)}</td>
      <td data-dcol="net" class="net-dividend">${dividendTableMoneyText(row.net, row.currency)}</td>
      <td data-dcol="fx" class="fx-rate">${dividendTableFxText(row.fx_rate)}</td>
      <td data-dcol="net-krw" class="net-krw">${dividendKrwText(row.net_krw)}</td>
      <td data-dcol="growth" class="dividend-growth">${signedPercentText(row.dividend_growth_5y, 1)}</td>
      <td data-dcol="ex" class="dividend-ex-date">${dividendDateCell(row.ex_date, row.ex_date_estimated)}</td>
      <td data-dcol="detail" class="dividend-detail-cell"><button class="ghost-btn dividend-detail-btn" type="button" data-dividend-history="${esc(row.ticker)}">상세</button></td>
    </tr>
  `;
}

function renderDividendTable() {
  if (dividendLoadKey !== dividendSelectionKey() || !dividendData) {
    loadDividendsForSelection();
    return;
  }
  const tagRows = applyTagFilter([...(dividendData.rows || [])]);
  const rows = renderDividendFilters(tagRows);
  const count = document.getElementById("dividendsCount");
  if (count) count.textContent = `${rows.length}건`;
  const empty = `<tr><td colspan="15" class="flat">${tagRows.length && !rows.length ? "고른 이름·통화의 배당 없음" : tagFilterSelection.size && dividendData.rows?.length ? "선택한 태그 종목의 예정 배당 없음" : "예정 배당 없음"}</td></tr>`;
  const accountNames = dividendAccountNames();
  const today = todayLocal();
  const groupedRows = groupedDividendRows(rows);
  insertDividendTodayMarker(groupedRows, rows, today);
  // 값이 하나도 없는 세금·세율·환율 열은 접는다(2026-11-20 디자인 재검토 10) — 원화 계좌만 고르면 세 열이 모두 '-'였다.
  const wrap = document.getElementById("dividendTableWrap");
  const nonZero = key => rows.some(row => Number.isFinite(Number(row[key])) && Number(row[key]) !== 0);
  wrap?.classList?.toggle("dividend-no-tax", !nonZero("tax") && !nonZero("tax_rate"));
  wrap?.classList?.toggle("dividend-no-fx", !rows.some(row => row.fx_rate != null && Number.isFinite(Number(row.fx_rate))));
  const bandOf = dividendBandFlags(groupedRows);
  document.getElementById("dividendRows").innerHTML = rows.length ? groupedRows.map((item, itemIndex) => {
    if (item.kind === "today") return dividendTodayRowMarkup(today);
    if (item.kind === "month") return dividendMonthRowMarkup(item, dividendMonthCollapsed(item.key, today));
    if (dividendMonthCollapsed(item.monthKey, today)) return "";
    const paid = dividendIsPastPayment(item.row, today);
    const bandClass = bandOf[itemIndex] ? " dividend-band" : "";
    return dividendRowContinues(groupedRows[itemIndex - 1], item)
      ? dividendContinuedRowMarkup(item.row, paid, bandClass, accountNames)
      : dividendFullRowMarkup(item.row, paid, bandClass, accountNames);
  }).join("") : empty;
  arrangeDividendColumns();
  document.querySelectorAll(".dividend-month-row").forEach(row => {
    row.addEventListener("click", event => {
      if (event.target.closest("a")) return;
      const key = row.dataset.month;
      if (!key) return;
      dividendMonthOverrides.set(key, !dividendMonthCollapsed(key, today));
      renderDividendTable();
    });
  });
  // 티커 링크·배당이력 버튼 클릭은 app.js의 문서 위임이 처리 (개별 바인딩 금지)
  updateSortHeaders();   // 팝업 표 머리글을 눌러 정렬하면 renderTable을 거치지 않는다
  schedulePcFrozenColumns();
}

function dividendOwnerOf(row) {
  return row?.target || row?.member || "-";
}
// 배당율 칩(2026-12-05 사용자 지시): 등락 칸과 같은 둥근 칩. 배당율은 늘 양수라 상승색 칩을 쓴다.
function dividendYieldChip(value) {
  const text = dividendYieldText(value);
  return text === "-" ? text : `<span class="change-cell pct-chip up dividend-yield-chip">${text}</span>`;
}
// 배당 팝업 필터(2026-12-05 사용자 지시): 이름·통화 버튼 묶음을 그리고 거른 행을 돌려준다.
// 선택지는 태그 필터를 거친 행에서 만든다. 고른 값이 사라지면 '전체'로 되돌린다. 하나뿐인 묶음은 숨긴다.
function renderDividendFilters(rows) {
  const memberOrder = (data?.members || []).map(member => member.name);
  const ownerRank = owner => (memberOrder.indexOf(owner) + 1) || memberOrder.length + 1;
  const owners = [...new Set(rows.map(dividendOwnerOf))]
    .sort((a, b) => ownerRank(a) - ownerRank(b) || a.localeCompare(b, "ko-KR"));
  const currencyRank = code => ({ KRW: 0, USD: 1 })[code] ?? 2;
  const currencies = [...new Set(rows.map(row => row.currency).filter(Boolean))]
    .sort((a, b) => currencyRank(a) - currencyRank(b) || a.localeCompare(b));
  if (!owners.includes(dividendFilter.owner)) dividendFilter.owner = "all";
  if (!currencies.includes(dividendFilter.currency)) dividendFilter.currency = "all";
  const segments = (id, values, selected, attr) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.innerHTML = ["all", ...values].map(value => {
      const active = value === selected;
      return `<button class="seg-btn${active ? " active" : ""}" type="button" data-${attr}="${esc(value)}" aria-pressed="${active}">${value === "all" ? "전체" : esc(value)}</button>`;
    }).join("");
  };
  segments("dividendOwnerSegments", owners, dividendFilter.owner, "dividend-owner");
  segments("dividendCurrencySegments", currencies, dividendFilter.currency, "dividend-currency");
  document.getElementById("dividendOwnerFilter")?.classList.toggle("hidden", owners.length < 2);
  document.getElementById("dividendCurrencyFilter")?.classList.toggle("hidden", currencies.length < 2);
  return rows.filter(row =>
    (dividendFilter.owner === "all" || dividendOwnerOf(row) === dividendFilter.owner)
    && (dividendFilter.currency === "all" || row.currency === dividendFilter.currency));
}

// ── 배당 팝업(2026-11-26 사용자 지시): 예전 '세부내역/배당' 탭을 없애고 거래내역 옆 '배당' 버튼으로 연다 ──
// PC·모바일 공용. 열 때마다 새로 받는다(거래를 고친 뒤 다시 열면 바로 반영). 차트·관심목록·성과에서는
// 버튼을 숨기고, 표의 종목 링크로 차트에 가면 팝업을 닫는다.
function openDividendsPopup() {
  const modal = document.getElementById("dividendsModal");
  if (!modal) return;
  dividendLoadKey = "";
  if (!modal.open) modal.showModal?.();
  renderDividendTable();
}

function closeDividendsPopup() {
  const modal = document.getElementById("dividendsModal");
  if (modal?.open) modal.close();
}

function syncDividendsPopup(blocked) {
  document.getElementById("dividendsPopupOpen")?.classList.toggle("hidden", blocked);
  if (blocked) closeDividendsPopup();
}

function dividendHistoryPercent(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "-";
  const { cls, arrow } = changeDirection(number);
  return `<span class="${cls}"><span aria-hidden="true">${arrow}</span>${fmt1.format(Math.abs(number))}%</span>`;
}

let dividendHistoryCollapseKey = "";
let collapsedDividendHistoryYears = new Set();

function dividendHistoryYearCollapsible(row) {
  return Number(row?.expected_payments) !== 1;
}

function initDividendHistoryCollapsedYears(payload, rows) {
  const key = `${payload.ticker || ""}:${rows.map(row => `${row.year}:${row.expected_payments}`).join(",")}`;
  if (dividendHistoryCollapseKey === key) return;
  dividendHistoryCollapseKey = key;
  const cutoffYear = new Date().getFullYear() - 5;
  collapsedDividendHistoryYears = new Set(
    rows
      .filter(dividendHistoryYearCollapsible)
      .map(row => Number(row.year))
      .filter(year => Number.isFinite(year) && year <= cutoffYear)
      .map(String)
  );
}

// 배당이력 팝업 아래 요약판의 두 열(최근 성장률·최근 인상 | 3년·5년 CAGR).
function dividendHistorySummaryColumns(payload, summary) {
  const estimatedGrowthMark = `<small class="history-growth-basis" title="현재 귀속연도 예상 연간배당 기준">*</small>`;
  const rollingGrowth = summary.rolling_monthly_growth;
  const latestGrowthLabel = rollingGrowth ? "최근 4개월 전년비" : (summary.latest_growth_estimated ? "예상 성장률" : "최근 성장률");
  // 지급주기는 타이틀 옆 괄호로, 연환산은 표의 예상 연간배당과 중복이라 보드에서 제외
  return [
    [
      [latestGrowthLabel, `${dividendHistoryPercent(summary.latest_growth_pct)}${summary.latest_growth_estimated ? estimatedGrowthMark : ""}`],
      rollingGrowth
        ? [
            "4개월 합계",
            `${dividendMoneyText(rollingGrowth.current_amount, payload.currency)} <small>전년 ${dividendMoneyText(rollingGrowth.previous_amount, payload.currency)}</small>`,
          ]
        : [
            "최근 인상",
            summary.last_raise_pct == null
              ? "-"
              : `${dividendHistoryPercent(summary.last_raise_pct)} <small>${shortDateText(summary.last_raise_date)}</small>`,
          ],
    ],
    [
      ["3년 CAGR", `${dividendHistoryPercent(summary.cagr_3y)}${summary.cagr_3y_estimated ? estimatedGrowthMark : ""}`],
      ["5년 CAGR", `${dividendHistoryPercent(summary.cagr_5y)}${summary.cagr_5y_estimated ? estimatedGrowthMark : ""}`],
    ],
  ];
}

// 귀속연도 하나의 줄들 — 접혀 있으면 한 줄, 펼쳐 있으면 회차마다 한 줄(연도·연간배당·성장률 칸은 첫 줄에만).
function dividendHistoryYearRowsMarkup(row, rowIndex, payload) {
  const details = (row.payments_detail && row.payments_detail.length)
    ? row.payments_detail
    : [null];
  const yearKey = String(row.year);
  const rowCollapsible = dividendHistoryYearCollapsible(row);
  const collapsed = rowCollapsible && collapsedDividendHistoryYears.has(yearKey);
  const detailCount = row.payments_detail?.length || 0;
  const toggleLabel = `${row.year}년 배당 상세 ${collapsed ? "펼치기" : "접기"}`;
  const yearCell = `
    <td class="history-year-cell${rowCollapsible ? "" : " history-year-static"}"${
      rowCollapsible
        ? ` data-dividend-history-year="${esc(yearKey)}" aria-label="${esc(toggleLabel)}"`
        : ""
    }>
      ${rowCollapsible ? `
        <button class="history-year-toggle" type="button" data-dividend-history-year="${esc(yearKey)}" aria-expanded="${collapsed ? "false" : "true"}" aria-label="${esc(toggleLabel)}">
          <span class="history-year-chevron" aria-hidden="true">${collapsed ? "›" : "⌄"}</span>
        </button>
      ` : ""}
      <span class="history-year-anchor">
        <strong>${row.year}</strong>
      </span>
    </td>`;
  const amountCell = `
    <td class="history-annual-cell">
      <span class="history-annual-anchor history-amount-anchor">
        <span class="history-amount">${dividendAmountText(row.amount, payload.currency)}</span>
        ${row.estimated_amount != null && row.estimated_amount > row.amount
          ? `<span class="history-estimate" title="예상 연간배당"><span class="label-full">예상 ${dividendMoneyText(row.estimated_amount, payload.currency)}</span><span class="label-short">(${dividendMoneyText(row.estimated_amount, payload.currency)})</span></span>`
          : ""}
      </span>
    </td>`;
  const growthCell = `<td class="history-annual-cell"><span class="history-annual-anchor">${
    row.growth_pct == null
      ? "-"
      : `${dividendHistoryPercent(row.growth_pct)}${
          row.growth_basis === "estimate"
            ? `<span class="history-growth-basis" title="현재 귀속연도 예상 연간배당 기준">*</span>`
            : row.growth_basis === "rolling_4m"
              ? `<span class="history-growth-basis" title="최근 4개월 합계와 전년 동일 4개월 합계 비교">4M</span>`
            : row.growth_basis === "first_payment"
              ? `<span class="history-growth-basis" title="연간 미완결 — 해당 연도 최초 배당금 기준">*</span>`
              : ""
        }`
  }</span></td>`;
  const emptyGroupCells = `
    <td class="history-group-empty"></td>
    <td class="history-group-empty"></td>
    <td class="history-group-empty"></td>`;
  if (collapsed) {
    return `
      <tr class="history-year-collapsed ${rowIndex > 0 ? "history-year-start" : ""}">
        ${yearCell}${amountCell}${growthCell}
        <td class="history-collapsed-summary" colspan="3">${fmt.format(detailCount)}건 접힘</td>
      </tr>
    `;
  }
  return details.map((detail, index) => {
    const distributionLabel = detail?.distribution_type === "capital_gain"
      ? "자본이득"
      : detail?.is_special ? "특별배당" : "";
    const compactDistributionLabel = distributionLabel === "특별배당" ? "특별" : distributionLabel;
    const specialGroupCells = `
      <td class="history-group-empty"></td>
      <td class="history-special-note" colspan="2">${distributionLabel}</td>`;
    return `
      <tr class="${index === 0 && rowIndex > 0 ? "history-year-start" : ""}">
        ${index === 0
          ? `${yearCell}${amountCell}${growthCell}`
          : detail?.is_special ? specialGroupCells : emptyGroupCells}
        <td class="history-detail-date">${detail ? shortDateText(detail.entitlement_date) : "-"}</td>
        <td class="history-detail-date">${detail
          ? `<span class="${detail.pay_date_estimated ? "estimated-date" : "confirmed-date"}">${shortDateText(detail.pay_date)}</span>`
          : "-"}</td>
        <td class="history-detail-amount">${
          index === 0 && distributionLabel ? `<span class="history-special-note">${compactDistributionLabel}</span> ` : ""
        }${detail ? dividendAmountText(detail.amount, payload.currency) : "-"}</td>
      </tr>
    `;
  }).join("");
}

function renderDividendHistory(payload) {
  const rows = payload.rows || [];
  const summary = payload.summary || {};
  const body = document.getElementById("dividendHistoryBody");
  document.getElementById("dividendHistoryName").textContent = payload.name || payload.ticker || "-";
  document.getElementById("dividendHistoryTicker").textContent = payload.ticker || "-";
  // 이력이 없으면 지급주기도 없다(서버 기본값 '연배당'을 그대로 붙이지 않는다 — SPCX).
  const freqLabel = rows.length ? payload.summary?.frequency_label : "";
  document.getElementById("dividendHistoryFreq").textContent = freqLabel ? `(${freqLabel})` : "";
  if (!rows.length) {
    body.innerHTML = `<div class="dividend-history-empty">${payload.start_year || 2010}년 이후 배당이력 없음</div>`;
    return;
  }
  initDividendHistoryCollapsedYears(payload, rows);
  const summaryColumns = dividendHistorySummaryColumns(payload, summary);
  body.innerHTML = `
    <div class="dividend-history-table-wrap">
      <table class="dividend-history-table detailed">
        <thead>
          <tr>
            <th>귀속연도</th>
            <th><span class="label-full">연간배당</span><span class="label-short">연간</span></th>
            <th>성장률</th>
            <th>기준일</th>
            <th>지급일</th>
            <th><span class="label-full">주당배당금</span><span class="label-short">주당</span></th>
          </tr>
        </thead>
        <tbody>
          ${rows.map((row, rowIndex) => dividendHistoryYearRowsMarkup(row, rowIndex, payload)).join("")}
        </tbody>
      </table>
    </div>
    <div class="chart-stats dividend-history-stats">
      <div class="cstat-board">
        ${summaryColumns.map(items => `<div class="cstat-column">${items.map(([label, value]) => `
          <div class="cstat-row">
            <span class="cstat-k">${esc(label)}</span>
            <span class="cstat-v">${value}</span>
          </div>
        `).join("")}</div>`).join("")}
      </div>
    </div>
  `;
  if (rows.some(dividendHistoryYearCollapsible)) {
    body.querySelector(".dividend-history-table")?.addEventListener("click", event => {
      const target = event.target.closest("[data-dividend-history-year]");
      if (!target) return;
      const year = target.dataset.dividendHistoryYear;
      if (!year) return;
      if (collapsedDividendHistoryYears.has(year)) collapsedDividendHistoryYears.delete(year);
      else collapsedDividendHistoryYears.add(year);
      renderDividendHistory(payload);
    });
  }
}

let dividendHistoryRequest = 0;
async function openDividendHistory(ticker) {
  const request = ++dividendHistoryRequest;
  const modal = document.getElementById("dividendHistoryModal");
  const body = document.getElementById("dividendHistoryBody");
  document.getElementById("dividendHistoryName").textContent = "배당이력";
  document.getElementById("dividendHistoryTicker").textContent = ticker || "-";
  document.getElementById("dividendHistoryFreq").textContent = "";
  body.innerHTML = `<div class="dividend-history-empty">불러오는 중...</div>`;
  if (!modal.open) modal.showModal();   // 이미 열려 있으면 내용만 교체(showModal 재호출 시 throw 방지)
  // 모바일 뒤로가기로 닫을 수 있도록 history 항목 추가 (URL은 유지)
  if (!(history.state && history.state.dividendHistory)) {
    history.pushState({ dividendHistory: true }, "");
  }
  try {
    const payload = await apiFetchDividendHistory(ticker);
    if (request === dividendHistoryRequest) renderDividendHistory(payload);   // 그 사이 다른 종목을 열었으면 버린다
  } catch (err) {
    if (request === dividendHistoryRequest) body.innerHTML = `<div class="dividend-history-empty">${esc(err.message || String(err))}</div>`;
  }
}

function initDividendHistoryModal() {
  const modal = document.getElementById("dividendHistoryModal");
  if (!modal) return;
  document.getElementById("dividendHistoryClose")?.addEventListener("click", () => modal.close());
  // PC: 모달 바깥(백드롭) 클릭 시 닫기
  modal.addEventListener("click", event => {
    const card = modal.querySelector(".modal-card");
    if (!card) return;
    const r = card.getBoundingClientRect();
    const outside =
      event.clientX < r.left || event.clientX > r.right ||
      event.clientY < r.top || event.clientY > r.bottom;
    if (outside) modal.close();
  });
  // 버튼·백드롭·ESC로 닫히면 우리가 추가한 history 항목을 정리한다.
  modal.addEventListener("close", () => {
    if (history.state && history.state.dividendHistory) history.back();
  });
  // 모바일: 뒤로가기(popstate) 시 팝업 닫기
  window.addEventListener("popstate", () => {
    if (modal.open) modal.close();
  });
}

function dividendDateText(dateText) {
  if (!dateText) return "-";
  const text = String(dateText);
  if (!/^\d{4}-\d{2}-\d{2}/.test(text)) return "-";
  return text.slice(5, 10).replace("-", "/");
}

// 당월을 포함한 3개월만 기본으로 펼치고 그 뒤 달(날짜 미정 포함)은 접는다(2026-09-29 사용자 지시).
// 배당 탭은 이번 달부터 1년치를 보여 줘서 전부 펼치면 가까운 지급 일정이 긴 목록에 묻혔다.
// 사용자가 직접 펼치거나 접은 달은 dividendMonthOverrides가 우선한다(새로고침 전까지 유지).
const DIVIDEND_OPEN_MONTHS = 3;
function dividendMonthOpenByDefault(key, today = todayLocal()) {
  if (!/^\d{4}-\d{2}$/.test(String(key))) return false;
  const [year, month] = String(today).split("-").map(Number);
  const [keyYear, keyMonth] = String(key).split("-").map(Number);
  const offset = (keyYear - year) * 12 + (keyMonth - month);
  return offset >= 0 && offset < DIVIDEND_OPEN_MONTHS;
}
function dividendMonthCollapsed(key, today = todayLocal()) {
  return dividendMonthOverrides.has(key) ? dividendMonthOverrides.get(key) : !dividendMonthOpenByDefault(key, today);
}

// 배당 수량은 배당락일 기준 보유분이다(서버 entitled_quantity). 지금 보유와 다르면 이유를 툴팁으로 —
// 배당락 뒤에 판 주식도 이번 배당은 받고, 배당락 뒤에 산 주식은 못 받는다(2026-10-03 사용자 지시).
// 윗줄과 같은 종목·같은 회차(지급일·배당락일·주당배당금·통화)인가 — 그러면 대상별 숫자만 보인다.
function dividendRowContinues(previous, item) {
  if (previous?.kind !== "row" || item?.kind !== "row" || previous.monthKey !== item.monthKey) return false;
  const a = previous.row, b = item.row;
  return Boolean(a.ticker) && a.ticker === b.ticker
    && String(a.pay_date || "") === String(b.pay_date || "")
    && String(a.ex_date || "") === String(b.ex_date || "")
    && Number(a.amount) === Number(b.amount)
    && (a.currency || "") === (b.currency || "");
}

// 배당 표 수량은 소수점 없이 반올림해 보인다(2026-12-05 사용자 지시). 세전·세후 계산은 서버의 원래 수량 그대로.
function dividendQtyText(value) {
  return fmt.format(Math.round(Number(value) || 0));
}
// 배당 표 금액: 원·엔은 정수, 그 밖은 소수 둘째 자리 고정(소수점이 세로로 맞게). 일정·이력 팝업은 dividendMoneyText 그대로.
function dividendTableMoneyText(v, currency) {
  if (v == null || !Number.isFinite(Number(v))) return "-";
  const digits = currency === "KRW" || currency === "JPY" ? 0 : 2;
  return `${dividendCurrencyPrefix(currency)}${Number(v).toLocaleString("ko-KR", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}
function dividendTableFxText(v) {
  return v != null && Number.isFinite(Number(v)) ? fixedDigits(Number(v), 1) : "-";
}
function dividendQtyCell(row) {
  const qty = Number(row.qty) || 0;
  const text = dividendQtyText(qty);
  const holding = Number(row.holding_qty);
  if (!Number.isFinite(holding) || Math.abs(holding - qty) < 1e-9) return text;
  const exDate = row.ex_date ? dividendDateText(row.ex_date) : "배당락일";
  const title = `배당락일(${exDate}) 기준 ${qtyFmt.format(qty)}주 · 지금 보유 ${qtyFmt.format(holding)}주 — 배당락 뒤 거래는 이번 배당에 반영하지 않음`;
  return `<span class="dividend-qty-adjusted" title="${esc(title)}">${text}</span>`;
}

// 배당 탭 주당배당금의 증액 표시(색·문구는 format.js dividendRaiseClass/Title 공용).
// 예상 행의 금액은 최근 배당을 옮긴 추정이라 툴팁에 밝힌다.
function dividendAmountCell(row) {
  const text = dividendAmountText(row.amount, row.currency);
  const cls = dividendRaiseClass(row.raise_marker);
  if (!cls) return text;
  const title = dividendRaiseTitle(row.raise_marker) + (row.raise_marker.kind === "expected" ? "(금액은 최근 배당 기준)" : "");
  return `<span class="${cls}" title="${esc(title)}">${text}</span>`;
}

function dividendMonthKey(row) {
  const text = String(row.pay_date || row.ex_date || "");
  return /^\d{4}-\d{2}/.test(text) ? text.slice(0, 7) : "unknown";
}

function dividendMonthLabel(key) {
  if (key === "unknown") return "날짜 미정";
  return `${key.slice(0, 4)}년 ${Number(key.slice(5, 7))}월`;
}

function groupedDividendRows(rows) {
  const groups = new Map();
  rows.forEach(row => {
    const key = dividendMonthKey(row);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  });
  const dividendSort = sortState.dividend || {};
  const monthDir = dividendSort.key === "pay_date" ? dividendSort.dir : 1;
  return Array.from(groups.entries())
    .sort(([a], [b]) => a.localeCompare(b) * monthDir)
    .flatMap(([key, monthRows]) => {
      sortRows(monthRows, "dividend");
      const total = monthRows.reduce((sum, row) => {
        const value = Number(row.net_krw);
        return sum + (Number.isFinite(value) ? value : 0);
      }, 0);
      return [
        { kind: "month", key, label: dividendMonthLabel(key), total },
        ...monthRows.map(row => ({ kind: "row", monthKey: key, row }))
      ];
    });
}

// 파일 끝 로드 마커 — 파스 에러·태그 미닫힘 시 이 줄이 실행되지 않아 부트 검사에 걸린다
(window.__loaded = window.__loaded || new Set()).add("app-tabs");
