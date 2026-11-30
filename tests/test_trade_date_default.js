const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

let currentDay = '2026-11-28';
const elements = {
  tradeDate: { value: '', dataset: {} },
  tradeQty: { value: '', focus() {} },
  tradeModal: {
    open: false,
    showModal() { this.open = true; },
    close() { this.open = false; },
  },
};

const ctx = vm.createContext({
  window: {},
  document: { getElementById: id => elements[id] || null },
  requestAnimationFrame: fn => fn(),
  todayLocal: () => currentDay,
});

vm.runInContext(fs.readFileSync('portfolio_static/app-transactions.js', 'utf8'), ctx);

// 1. Initial load fills today's date.
ctx.syncTradeDateDefault();
assert.equal(elements.tradeDate.value, '2026-11-28');

// 2. Date rolls over while tab stays open -> opening modal refreshes to new today.
currentDay = '2026-11-30';
ctx.openTradeModal();
assert.equal(elements.tradeDate.value, '2026-11-30');
ctx.closeTradeModal();

// 3. Manual past date on the same day is preserved across modal reopen (batch backfill).
elements.tradeDate.value = '2026-11-25';
ctx.markTradeDateManual();
ctx.openTradeModal();
assert.equal(elements.tradeDate.value, '2026-11-25');
ctx.closeTradeModal();

// 4. Calendar rolls over again -> previous day's manual override resets to new today.
currentDay = '2026-12-01';
ctx.openTradeModal();
assert.equal(elements.tradeDate.value, '2026-12-01');

// 5. While modal is already open, re-calling openTradeModal must not overwrite in-progress edits.
elements.tradeDate.value = '2026-11-29';
ctx.openTradeModal();
assert.equal(elements.tradeDate.value, '2026-11-29');

console.log('Trade modal date default rollover and same-day manual preservation OK');
