// 차트 공용 헬퍼: 포맷·기간·스케일(nice/log/비교로그)·스무딩·그리드. app-line-chart.js에서 분리.
function chartMoney(value, currency, ticker = "") {
  if (!Number.isFinite(value)) return "-";
  return unitMoney(value, currency, ticker).replace(/<[^>]+>/g, "");
}

// 좁은 화면(980px 이하) 차트 숫자 크기(viewBox 단위, 2026-12-24). 그림은 폭 980 단위를 화면 폭으로 줄여 그리므로
// 화면에서 9px이 되게 거꾸로 계산한다 — 휴대폰 약 26, 태블릿 폭은 11.5에서 멈춘다. SVG의 --chart-num-size로 넣는다.
const CHART_COMPACT_NUM_PX = 9;
function compactChartNumSize(canvasEl) {
  const px = Number(canvasEl?.clientWidth) || 340;
  return Math.round(Math.min(28, Math.max(11.5, CHART_COMPACT_NUM_PX * CHART_BASE_WIDTH / px)) * 10) / 10;
}
// 고정폭 숫자 글꼴의 글자 폭(한글은 전각) — 축 여백·라벨 간격을 글자 길이에 맞출 때 쓴다.
function chartNumTextWidth(text, size) {
  return [...String(text)].reduce((sum, ch) => sum + (/[\u3131-\uD79D]/.test(ch) ? 1 : 0.6) * size, 0);
}

// 날짜축 라벨(종목·비교·성과 공용). 양 끝은 안쪽으로 맞추고, 좁은 화면(numSize)은 글자가 커서
// 오른쪽(최근)부터 자리가 나는 라벨만 남긴다.
function chartXLabelsMarkup(labels, { left, right, y, numSize = 0 }) {
  const edge = numSize ? numSize * 1.6 : 18;
  let limit = Infinity;
  return labels.map(({ x, text }) => {
    const anchor = x < left + edge ? "start" : x > right - edge ? "end" : "middle";
    const width = chartNumTextWidth(text, numSize);
    const start = anchor === "start" ? x : anchor === "end" ? x - width : x - width / 2;
    return { x, text, anchor, start, end: start + width };
  }).reverse().filter(item => {
    if (numSize && item.end + numSize * .5 > limit) return false;
    limit = item.start;
    return true;
  }).reverse()
    .map(item => `<text class="chart-x-label" x="${item.x.toFixed(2)}" y="${y}" text-anchor="${item.anchor}">${esc(item.text)}</text>`)
    .join("");
}

// 차트 눈금: 간격이 0.1보다 촘촘하면(저가 종목의 좁은 구간) 소수 첫째 자리로는 눈금끼리 같은 글자가 되므로 둘째 자리.
function chartAxisMoney(value, currency, ticker, step) {
  if (!Number.isFinite(value)) return "-";
  if (isIndexRow(findTickerMeta(ticker))) return indexPriceText(ticker, value, step >= 1 ? fmt : null);   // 지수 눈금은 간격이 1 이상이면 정수
  const fine = Number.isFinite(step) && step < 0.1 && currency !== "KRW" && currency !== "JPY";
  return unitMoney(value, currency, ticker, fine ? priceFineFmt : null).replace(/<[^>]+>/g, "");
}

function signedChartMoney(value, currency, ticker = "") {
  if (!Number.isFinite(value)) return "-";
  const sign = value > 0 ? "+" : value < 0 ? "-" : "";
  return `${sign}${chartMoney(Math.abs(value), currency, ticker)}`;
}

function chartFullDateLabel(dateText) {
  if (!dateText) return "-";
  const text = String(dateText);
  return text.length >= 10 ? text.slice(0, 10).replaceAll("-", ".") : text;
}

function chartDateObject(dateText) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(String(dateText || ""))) return null;
  const date = new Date(`${dateText}T00:00:00`);
  return Number.isNaN(date.getTime()) ? null : date;
}

function chartRangeStartDate(points, rangeKey) {
  const lastDateText = points[points.length - 1]?.date;
  if (!lastDateText) return null;
  const lastDate = new Date(`${lastDateText}T00:00:00`);
  if (Number.isNaN(lastDate.getTime())) return null;
  if (rangeKey === "all" || rangeKey === "cmax") return null;   // 전체/최대: 시작 제한 없음
  if (rangeKey === "ytd") {
    return new Date(lastDate.getFullYear(), 0, 1);
  }
  const range = chartRanges.find(item => item.key === rangeKey)
    || chartRanges.find(item => item.key === DEFAULT_CHART_RANGE);
  const start = new Date(lastDate);
  if (range.days) start.setDate(start.getDate() - range.days);
  else start.setMonth(start.getMonth() - (range.months || 6));
  return start;
}

function chartRangeBounds(points, rangeKey) {
  if (rangeKey === "custom") {
    return {
      startDate: chartDateObject(chartCustomRange.start),
      endDate: chartDateObject(chartCustomRange.end),
    };
  }
  return {
    startDate: chartRangeStartDate(points, rangeKey),
    endDate: null,
  };
}

function filterChartPoints(points, rangeKey) {
  if (!points.length) return points;
  const { startDate, endDate } = chartRangeBounds(points, rangeKey);
  if (!startDate && !endDate) return points;
  const filtered = points.filter(point => {
    const date = new Date(`${point.date}T00:00:00`);
    return (!startDate || date >= startDate) && (!endDate || date <= endDate);
  });
  if (rangeKey === "custom") return filtered;
  return filtered.length >= 2 ? filtered : points.slice(-Math.min(points.length, 2));
}

function chartIntervalKey(dateText, interval) {
  if (interval === "month") return String(dateText || "").slice(0, 7);
  if (interval !== "week") return String(dateText || "");
  const date = new Date(`${dateText}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return String(dateText || "");
  const daysFromMonday = (date.getUTCDay() + 6) % 7;
  date.setUTCDate(date.getUTCDate() - daysFromMonday);
  return date.toISOString().slice(0, 10);
}

function chartCandleClose(point) {
  const value = point?.candle_close != null ? Number(point.candle_close) : Number(point?.close);
  return Number.isFinite(value) ? value : null;
}

function chartPointHasCandle(point) {
  return [point?.open, point?.high, point?.low, chartCandleClose(point)]
    .every(value => Number.isFinite(Number(value)));
}

function aggregateChartPoints(points, interval = chartInterval) {
  const clean = (points || []).filter(point => point?.date);
  if (interval === "day") return clean;
  const grouped = new Map();
  clean.forEach(point => {
    const key = chartIntervalKey(point.date, interval);
    const previous = grouped.get(key);
    const carryKeys = [
      "rsi",
      "bb_upper", "bb_mid", "bb_lower",
      "sma_20", "sma_50", "sma_200",
    ];
    const carried = {};
    carryKeys.forEach(itemKey => {
      const value = point[itemKey] != null && Number.isFinite(Number(point[itemKey]))
        ? Number(point[itemKey])
        : previous?.[itemKey];
      if (Number.isFinite(value)) carried[itemKey] = value;
    });
    const next = { ...point, ...carried };
    // Server computes these from full weekly/monthly history before range trimming.
    // Never carry daily Ichimoku or fill missing long-window values with daily ones.
    for (const component of ["tenkan", "kijun", "span_a", "span_b"]) {
      const key = `ichi_${component}`;
      delete next[key];
      const value = point[`ichi_${interval}_${component}`];
      if (value != null && Number.isFinite(Number(value))) next[key] = Number(value);
    }
    const pointHasCandle = chartPointHasCandle(point);
    const previousHasCandle = chartPointHasCandle(previous);
    // 주·월 봉에 확정 일봉이 섞이면 잠정 표시를 떼고, 이미 잠정인 봉(같은 주의 앞선 잠정 일봉)은 유지한다.
    if (previousHasCandle && !previous.provisional) delete next.provisional;
    if (pointHasCandle) {
      const candleClose = chartCandleClose(point);
      next.open = previousHasCandle ? Number(previous.open) : Number(point.open);
      next.high = previousHasCandle
        ? Math.max(Number(previous.high), Number(point.high))
        : Number(point.high);
      next.low = previousHasCandle
        ? Math.min(Number(previous.low), Number(point.low))
        : Number(point.low);
      next.candle_close = candleClose;
    } else if (previousHasCandle) {
      next.open = Number(previous.open);
      next.high = Number(previous.high);
      next.low = Number(previous.low);
      next.candle_close = chartCandleClose(previous);
    } else {
      delete next.open;
      delete next.high;
      delete next.low;
      delete next.candle_close;
    }
    grouped.set(key, next);
  });
  return Array.from(grouped.values());
}

function niceChartStep(rawStep) {
  if (!Number.isFinite(rawStep) || rawStep <= 0) return 1;
  const power = Math.pow(10, Math.floor(Math.log10(rawStep)));
  const normalized = rawStep / power;
  const nice = normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 2.5 ? 2.5 : normalized <= 5 ? 5 : 10;
  return nice * power;
}

// 데이터에 밀착하는 축 — 도메인을 눈금 배수까지 늘리지 않는다.
// niceChartScale은 min/max를 step 배수로 floor/ceil하므로, 데이터가 -8.8~78.9인데
// step이 50으로 잡히면 축이 -50~100까지 벌어져 위아래로 빈 공간이 남는다(성과차트 실측).
function tightChartScale(values, desiredTicks = 5) {
  const clean = values.filter(value => Number.isFinite(value));
  if (!clean.length) return { min: 0, max: 1, ticks: [0, 0.5, 1] };
  const rawMin = Math.min(...clean);
  const rawMax = Math.max(...clean);
  const span = rawMax - rawMin || Math.max(1, Math.abs(rawMax));
  const min = rawMin - span * 0.06;
  const max = rawMax + span * 0.10;
  // niceChartStep은 2.5 배수를 넘어서면 바로 5로 올라가 눈금이 절반으로 준다
  // (도메인 101.8 → step 50 → 눈금 0·50 둘뿐). 눈금이 3개 미만이면 한 단계 낮춘다.
  let step = niceChartStep((max - min) / Math.max(1, desiredTicks - 1));
  const ticksFor = value => {
    const list = [];
    for (let tick = Math.ceil(min / value) * value; tick <= max + value / 1e6; tick += value) {
      list.push(Math.abs(tick) < value / 1e6 ? 0 : tick);
    }
    return list;
  };
  let ticks = ticksFor(step);
  for (let guard = 0; ticks.length < 3 && guard < 3; guard += 1) {
    step = niceChartStep(step / 2.5);
    ticks = ticksFor(step);
  }
  return { min, max, ticks };
}

function niceChartScale(values, desiredTicks = 5) {
  const cleanValues = values.filter(value => Number.isFinite(value));
  if (!cleanValues.length) return { min: 0, max: 1, ticks: [0, .25, .5, .75, 1] };
  const rawMin = Math.min(...cleanValues);
  const rawMax = Math.max(...cleanValues);
  const rawRange = rawMax - rawMin || Math.max(1, Math.abs(rawMax));
  const paddedMin = rawMin - rawRange * 0.05;
  const paddedMax = rawMax + rawRange * 0.12;
  const step = niceChartStep((paddedMax - paddedMin) / Math.max(1, desiredTicks - 1));
  const min = Math.floor(paddedMin / step) * step;
  const max = Math.ceil(paddedMax / step) * step;
  const ticks = [];
  for (let value = min; value <= max + step / 2; value += step) {
    ticks.push(Math.abs(value) < step / 1_000_000 ? 0 : value);
  }
  return { min, max, ticks };
}

// 단일 가격차트용 선형축. 눈금은 기존 nice 단위를 유지하되, 하단 도메인까지
// 눈금 단위로 내리지는 않는다. 고가 종목에서 $950가 $500으로 과도하게
// 확장되는 문제를 막고 실제 최저값 아래에는 가격 범위의 4%만 확보한다.
function tightLowerChartScale(values, desiredTicks = 5) {
  const scale = niceChartScale(values, desiredTicks);
  const cleanValues = values.filter(value => Number.isFinite(value));
  if (!cleanValues.length) return scale;
  const rawMin = Math.min(...cleanValues);
  const rawMax = Math.max(...cleanValues);
  const rawRange = rawMax - rawMin || Math.max(1, Math.abs(rawMax));
  const paddedMin = rawMin - rawRange * 0.04;
  const min = rawMin >= 0 ? Math.max(0, paddedMin) : paddedMin;
  const tolerance = Math.max(1, Math.abs(scale.max - min)) / 1_000_000;
  const ticks = scale.ticks.filter(value => value >= min - tolerance);
  return { ...scale, min, ticks };
}

// 가격축 눈금을 한 단계 촘촘하게. desiredTicks를 올리는 것만으로는 부족한데,
// 눈금 단위가 1·2·2.5·5 사다리라 종목에 따라 같은 단위에 머무는 구간이 넓기 때문이다
// (NVDA는 5→9를 줘도 25 그대로였다). 후보를 훑어 목표 개수에 가장 가까우면서
// 상한을 넘지 않는 스케일을 고른다 — 상한은 좁은 화면에서 라벨이 붙는 걸 막는다.
function denseLowerChartScale(values, targetTicks = 9, maxTicks = 11) {
  let best = null;
  for (let desired = 5; desired <= 14; desired += 1) {
    const scale = tightLowerChartScale(values, desired);
    const count = scale.ticks.length;
    if (count > maxTicks) continue;
    const gap = Math.abs(count - targetTicks);
    const bestGap = best ? Math.abs(best.ticks.length - targetTicks) : Infinity;
    // 동률이면 눈금이 적은 쪽 — 같은 밀도면 덜 빽빽한 축이 읽기 쉽다.
    if (gap < bestGap || (gap === bestGap && best && count < best.ticks.length)) best = scale;
  }
  return best || tightLowerChartScale(values);
}

// RSI는 이론상 0~100이지만 실제 관측 구간만 확대해서 변화를 읽기 쉽게 한다.
// 축 경계는 5단위로 정리하되 실제 최저·최고에서 최소 3포인트 여백을 둔다.
function dynamicRsiChartScale(values) {
  const cleanValues = (values || [])
    .map(value => Number(value))
    .filter(value => Number.isFinite(value))
    .map(value => Math.max(0, Math.min(100, value)));
  if (!cleanValues.length) {
    return { min: 0, max: 100, ticks: [0, 30, 50, 70, 100] };
  }

  const rawMin = Math.min(...cleanValues);
  const rawMax = Math.max(...cleanValues);
  const minimumPadding = 3;
  let min = Math.max(0, Math.floor(rawMin / 5) * 5);
  let max = Math.min(100, Math.ceil(rawMax / 5) * 5);
  if (rawMin - min < minimumPadding && min > 0) min = Math.max(0, min - 5);
  if (max - rawMax < minimumPadding && max < 100) max = Math.min(100, max + 5);

  const minimumSpan = 10;
  if (max - min < minimumSpan) {
    const center = (rawMin + rawMax) / 2;
    min = Math.max(0, center - minimumSpan / 2);
    max = Math.min(100, center + minimumSpan / 2);
    if (max - min < minimumSpan) {
      if (min === 0) max = Math.min(100, minimumSpan);
      else if (max === 100) min = Math.max(0, 100 - minimumSpan);
    }
  }
  if (max <= min) {
    min = Math.max(0, min - 5);
    max = Math.min(100, max + 5);
  }

  const ticks = [min, 30, 50, 70, max]
    .filter(value => value >= min && value <= max)
    .filter((value, index, items) => items.indexOf(value) === index)
    .sort((left, right) => left - right);
  return { min, max, ticks };
}

function logChartScale(values, desiredTicks = 5) {
  const clean = values.filter(value => Number.isFinite(value) && value > 0);
  if (clean.length < 1) return niceChartScale(values, desiredTicks);
  const rawMin = Math.min(...clean);
  const rawMax = Math.max(...clean);
  const lMin = Math.log10(rawMin);
  const lMax = Math.log10(rawMax);
  const pad = Math.max((lMax - lMin) * 0.06, 0.01);
  const min = Math.pow(10, lMin - pad);
  const max = Math.pow(10, lMax + pad);
  // 1·2·5 ×10^n 위치의 nice 로그 틱
  const ticks = [];
  for (let decade = Math.floor(Math.log10(min)); decade <= Math.ceil(Math.log10(max)); decade += 1) {
    for (const mult of [1, 2, 5]) {
      const value = mult * Math.pow(10, decade);
      if (value >= min && value <= max) ticks.push(value);
    }
  }
  if (ticks.length < 2) return { min, max, ticks: [min, Math.sqrt(min * max), max], log: true };
  return { min, max, ticks, log: true };
}

// 비교 차트 로그 스케일: %는 음수가 될 수 있어 (1+%/100) 비율을 로그축에 올린다.
const COMPARE_LOG_NICE_RATIOS = [
  0.05, 0.1, 0.2, 0.25, 0.33, 0.5, 0.67, 0.75, 0.9, 1, 1.1, 1.25, 1.5, 1.75,
  2, 2.5, 3, 4, 5, 7.5, 10, 15, 20, 30, 50, 100, 200, 500,
];
function compareLogScale(ratios) {
  const clean = ratios.filter(value => Number.isFinite(value) && value > 0);
  if (clean.length < 1) return { min: 0.5, max: 2, ticks: [0.5, 1, 2], log: true };
  const lo = Math.min(...clean);
  const hi = Math.max(...clean);
  const pad = Math.max((Math.log10(hi) - Math.log10(lo)) * 0.06, 0.02);
  const min = Math.pow(10, Math.log10(lo) - pad);
  const max = Math.pow(10, Math.log10(hi) + pad);
  let ticks = COMPARE_LOG_NICE_RATIOS.filter(value => value >= min && value <= max);
  if (min <= 1 && max >= 1 && !ticks.includes(1)) ticks.push(1);
  ticks.sort((a, b) => a - b);
  if (ticks.length > 8) {
    const step = Math.ceil(ticks.length / 7);
    ticks = ticks.filter((_, index) => index % step === 0 || ticks[index] === 1);
  }
  if (ticks.length < 2) ticks = [min, Math.sqrt(min * max), max];
  return { min, max, ticks, log: true };
}

// 좌표 배열 → 부드러운 곡선 path (Catmull-Rom → 베지어, 약한 텐션). 점이 조밀하면
// 거의 직선, 드물면 모서리를 둥글게. 가격 차트라 과도한 오버슈트를 피해 텐션은 작게.
function smoothLinePath(pts) {
  if (!pts.length) return "";
  if (pts.length < 3) return pts.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(2)},${p.y.toFixed(2)}`).join(" ");
  const t = 0.16;
  let d = `M${pts[0].x.toFixed(2)},${pts[0].y.toFixed(2)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] || pts[i];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[i + 2] || p2;
    const c1x = p1.x + (p2.x - p0.x) * t;
    const c1y = p1.y + (p2.y - p0.y) * t;
    const c2x = p2.x - (p3.x - p1.x) * t;
    const c2y = p2.y - (p3.y - p1.y) * t;
    d += ` C${c1x.toFixed(2)},${c1y.toFixed(2)} ${c2x.toFixed(2)},${c2y.toFixed(2)} ${p2.x.toFixed(2)},${p2.y.toFixed(2)}`;
  }
  return d;
}

function straightLinePath(pts) {
  return pts
    .map((point, index) => `${index ? "L" : "M"}${point.x.toFixed(2)},${point.y.toFixed(2)}`)
    .join(" ");
}

function chartLinePath(pts) {
  return chartSmoothLines ? smoothLinePath(pts) : straightLinePath(pts);
}

// 일 단위는 거래마다 마커 하나. 주·월 단위(2026-12-10 사용자 지시 '주봉·월봉에서도 매매내역')는 거래를 그 주·달의
// 봉(pointIndex)에 붙이고, 한 봉 안의 같은 방향 거래는 한 마커로 묶는다 — 따로 그리면 같은 x에 원이 겹쳐 눌리지 않는다.
// 묶은 마커의 가격은 수량 가중 평균(수량 합이 0이면 단순 평균), date는 그 봉 안 마지막 거래일.
function transactionsForChart(payload, points, interval = "day") {
  const start = points[0]?.date;
  const end = points[points.length - 1]?.date;
  if (!start || !end) return [];
  const clean = (payload.transactions || [])
    .filter(tx => tx.date && Number.isFinite(Number(tx.price)))
    .map(tx => ({ ...tx, price: Number(tx.price), qty: Number(tx.qty || 0) }));
  if (interval !== "week" && interval !== "month") {
    return clean.filter(tx => tx.date >= start && tx.date <= end);
  }
  // 봉의 날짜는 그 주·달의 마지막 거래일이라 날짜 범위가 아니라 주·달 키로 맞춘다(첫 봉의 주초 거래도 잡힌다).
  const indexByKey = new Map(points.map((point, index) => [chartIntervalKey(point.date, interval), index]));
  const groups = new Map();
  clean.forEach(tx => {
    const pointIndex = indexByKey.get(chartIntervalKey(tx.date, interval));
    if (pointIndex === undefined) return;
    const key = `${pointIndex}|${tx.side}`;
    const group = groups.get(key) || groups.set(key, {
      side: tx.side, pointIndex, currency: tx.currency, count: 0, qty: 0, amount: 0, priceSum: 0,
      firstDate: tx.date, date: tx.date, accounts: [],
    }).get(key);
    group.count += 1;
    group.qty += tx.qty;
    group.amount += tx.price * tx.qty;
    group.priceSum += tx.price;
    if (tx.date < group.firstDate) group.firstDate = tx.date;
    if (tx.date > group.date) group.date = tx.date;
    const account = tx.account || tx.member;
    if (account && !group.accounts.includes(account)) group.accounts.push(account);
  });
  return [...groups.values()]
    .map(group => ({
      ...group,
      price: group.qty > 0 ? group.amount / group.qty : group.priceSum / group.count,
      account: group.accounts.join(", "),
    }))
    .sort((a, b) => a.pointIndex - b.pointIndex || a.side.localeCompare(b.side));
}

function nearestPointIndex(points, dateText) {
  let bestIndex = 0;
  let bestDistance = Infinity;
  const target = new Date(`${dateText}T00:00:00`).getTime();
  points.forEach((point, index) => {
    const distance = Math.abs(new Date(`${point.date}T00:00:00`).getTime() - target);
    if (distance < bestDistance) {
      bestDistance = distance;
      bestIndex = index;
    }
  });
  return bestIndex;
}

function chartLocalDateText(time) {
  const date = new Date(time);
  return [
    date.getFullYear(),
    String(date.getMonth() + 1).padStart(2, "0"),
    String(date.getDate()).padStart(2, "0"),
  ].join("-");
}

function indexedChartVerticalGrid(points, xFor, rangeKey) {
  if (points.length < 2) return { unit: "month", ticks: [] };
  const minTime = new Date(`${points[0].date}T00:00:00`).getTime();
  const maxTime = new Date(`${points[points.length - 1].date}T00:00:00`).getTime();
  const grid = perfVerticalGrid(minTime, maxTime, rangeKey);
  // 일 단위 격자는 거래일마다 한 줄 — 달력 날짜로 그으면 주말 선이 옆 거래일에 붙어 날짜가 어긋난다.
  if (grid.unit === "day") {
    return {
      unit: grid.unit,
      ticks: points.map((point, index) => ({
        time: new Date(`${point.date}T00:00:00`).getTime(), index, x: xFor(index), date: point.date,
      })),
    };
  }
  const seen = new Set();
  const ticks = grid.lines
    .map(time => {
      const date = chartLocalDateText(time);
      const index = nearestPointIndex(points, date);
      if (seen.has(index)) return null;
      seen.add(index);
      return { time, index, x: xFor(index), date: points[index].date };
    })
    .filter(Boolean);
  if (ticks.length) return { unit: grid.unit, ticks };
  return {
    unit: grid.unit,
    ticks: [0, points.length - 1]
      .filter((value, index, arr) => arr.indexOf(value) === index)
      .map(index => ({
        time: new Date(`${points[index].date}T00:00:00`).getTime(),
        index,
        x: xFor(index),
        date: points[index].date,
      })),
  };
}

function chartExtremes(values) {
  if (!values.length) return [];
  const highIndex = values.reduce((best, value, index) => value > values[best] ? index : best, 0);
  const lowIndex = values.reduce((best, value, index) => value < values[best] ? index : best, 0);
  return [
    { kind: "high", label: "고점", index: highIndex, value: values[highIndex] },
    { kind: "low", label: "저점", index: lowIndex, value: values[lowIndex] },
  ].filter((item, index, items) => index === 0 || item.index !== items[0].index);
}

// 구간 끌기 요약 상자의 자리(2026-12-14 사용자 지시 — 날짜축 틈의 한 줄은 보기 어렵다).
// 가로는 고른 구간 가운데(플롯 밖으로 나가면 안쪽으로 당김), 세로는 가격 칸 위쪽이 기본.
// 위쪽이 가격선(spans: 봉마다 { x, top, bottom })이나 다른 상자(blocked)와 겹치고 아래쪽이 비면 아래로.
function chartSelectionSummaryPlacement({ x1, x2, boxW, boxH, plot, spans = [], blocked = [] }) {
  const edge = 6;
  const gap = 4;
  const minX = plot.left + edge;
  const maxX = Math.max(minX, plot.left + plot.width - edge - boxW);
  const x = Math.min(maxX, Math.max(minX, (x1 + x2) / 2 - boxW / 2));
  const topY = plot.top + edge;
  const bottomY = Math.max(topY, plot.top + plot.height - edge - boxH);
  const under = spans.filter(span => span.x >= x - gap && span.x <= x + boxW + gap
    && Number.isFinite(span.top) && Number.isFinite(span.bottom));
  const hits = y => under.some(span => span.top < y + boxH + gap && span.bottom > y - gap)
    || blocked.some(rect => rect.x < x + boxW + gap && rect.x + rect.width > x - gap
      && rect.y < y + boxH + gap && rect.y + rect.height > y - gap);
  const side = !hits(topY) || hits(bottomY) ? "top" : "bottom";
  return { x, y: side === "top" ? topY : bottomY, width: boxW, height: boxH, side };
}

// 파일 끝 로드 마커 — 파스 에러·태그 미닫힘 시 이 줄이 실행되지 않아 부트 검사에 걸린다
(window.__loaded = window.__loaded || new Set()).add("app-chart-scale");
