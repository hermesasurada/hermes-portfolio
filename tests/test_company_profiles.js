const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const read = f => fs.readFileSync(path.join(__dirname, '../portfolio_static', f), 'utf8');
const ctx = vm.createContext({window: {addEventListener(){}}, document: {addEventListener(){}},
  URL, esc: s => String(s).replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;')});
vm.runInContext(read('format.js'), ctx);
vm.runInContext(read('app-company-profile.js'), ctx);
const button = ctx.companyProfileLogo({ticker:'A"<', name:'이름"<', logo:{text:'<A',url:'/logo.png"'}});
assert.match(button, /data-company-profile="A&quot;&lt;"/);
assert.match(button, /aria-label="이름&quot;&lt; 소개"/);
assert.match(button, /aria-haspopup="dialog"/);
assert.match(button, /aria-expanded="false"/);
assert.match(button, /class="company-profile-logo"/);
assert.match(button, /class="asset-icon has-image"/);
assert.match(button, /src="\/logo.png&quot;"/);
assert.doesNotMatch(button, /<svg|company-info-btn|<a /);
assert.match(ctx.companyProfileLogo({ticker:'TEST',name:'Test'}), /fallback-text">TE/);
assert.ok(ctx.window.__loaded.has('app-company-profile'));
const source = read('app-company-profile.js');
assert.doesNotMatch(source, /\.innerHTML\s*=/); // All remotely returned text stays text.
assert.match(source, /request !== companyProfileRequest/);
assert.match(source, /url\.protocol !== "https:"/);
assert.match(source, /Date\.now\(\) - cached.at < 300000/);
for (const f of ['app-holdings.js', 'app-interest-columns.js']) {
  assert.match(read(f), /companyProfileLogo\(r\)/);
  assert.doesNotMatch(read(f), /companyProfileButton|ticker-with-info/);
  assert.match(read(f), /class="ticker-link"/);
}
assert.match(read('app-line-chart.js'), /companyProfileLogo\(row\)/);
// 소개 창은 종목 시세 전광판과 같은 꼴(2026-12-22 사용자 지시): 두 테마 같은 어두운 판, 머리줄 이름 → 티커 → 닫기.
const css = read('styles.css');
assert.match(css, /\.company-profile-popover \{[^\n]*background: var\(--board-bg\)/);
assert.equal(css.match(/--board-bg:/g).length, 1, '전광판 판 색은 다크에서 따로 바꾸지 않는다');
assert.match(read('index.html'), /company-profile-title"><\/strong>\s*<span class="company-profile-meta"><\/span>\s*<button class="company-profile-close"/);
assert.match(source, /Math.min\(360, window.innerWidth/);
const app = read('app.js');
assert.ok(app.indexOf('const profileBtn') < app.indexOf('const dividendBtn'));
assert.match(read('index.html'), /popover="manual" role="dialog"/);
console.log('Company profiles: logo trigger, preserved chart links, quote-board panel, safe text and request guards passed.');
