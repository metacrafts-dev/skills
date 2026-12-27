// Browser checks for the project board, driven over the DevTools protocol.
// node tests/check.mjs           runs every part, each in its own browser, in parallel
// node tests/check.mjs roadmap   runs one part: home | decisions | roadmap | documents | variants
import { spawn } from 'node:child_process';
import { mkdirSync, cpSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const ROOT = fileURLToPath(new URL('..', import.meta.url));
const BIN = process.env.CHROME || '/root/.cache/ms-playwright/chromium_headless_shell-1248/chrome-headless-shell-linux64/chrome-headless-shell';
const PARTS = { home, decisions, roadmap, documents, variants };
const want = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let failures = 0;
function check(name, ok, detail) {
  console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok || detail === undefined ? '' : '  -> ' + JSON.stringify(detail)));
  if (!ok) failures++;
}

if (!want.length) { // every part in its own process and browser
  const runs = Object.keys(PARTS).map((p) => new Promise((done) => {
    spawn(process.execPath, [fileURLToPath(import.meta.url), p], { stdio: ['ignore', 'inherit', 'inherit'] }).on('exit', (code) => done(code || 0));
  }));
  process.exit((await Promise.all(runs)).some((c) => c) ? 1 : 0);
}

const PORT = 9400 + Math.floor(Math.random() * 500);
const PROFILE = ROOT + 'tests/.tmp/' + want[0] + '-' + PORT;
mkdirSync(PROFILE, { recursive: true });
const proc = spawn(BIN, ['--headless', '--no-sandbox', '--allow-file-access-from-files', '--remote-debugging-port=' + PORT, '--user-data-dir=' + PROFILE, '--window-size=1280,900', 'about:blank'], { stdio: 'ignore' });
let target;
for (let i = 0; i < 100 && !target; i++) {
  try { target = (await (await fetch('http://127.0.0.1:' + PORT + '/json/list')).json()).find((t) => t.type === 'page'); } catch (e) { /* not up yet */ }
  if (!target) await sleep(100);
}
if (!target) { console.log('FAIL the browser did not start'); process.exit(1); }
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => { ws.onopen = r; });
let seq = 0;
const pending = new Map(), errors = [];
ws.onmessage = (m) => {
  const msg = JSON.parse(m.data);
  if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
  else if (msg.method === 'Runtime.exceptionThrown') errors.push(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text);
  else if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') errors.push(msg.params.args.map((a) => a.value || a.description).join(' '));
};
const send = (method, params = {}) => new Promise((res) => { const id = ++seq; pending.set(id, res); ws.send(JSON.stringify({ id, method, params })); });
await send('Runtime.enable');
await send('Page.enable');
await send('Network.enable');
await send('Network.setCacheDisabled', { cacheDisabled: true }); // data files rewritten between steps are read again
async function ev(expr) {
  const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.result.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text);
  return r.result.result.value;
}
const click = (sel) => ev(`document.querySelector(${JSON.stringify(sel)}).click()`);
// Text edges, not box edges: where the words of an element really start and end.
const EDGE = `((e, side) => { const g = document.createRange(); g.selectNodeContents(e); return Math.round(g.getBoundingClientRect()[side] * 10) / 10; })`;
async function go(file, width = 1280, hash = '', root = ROOT) {
  await send('Emulation.setDeviceMetricsOverride', { width, height: 900, deviceScaleFactor: 1, mobile: false });
  await send('Page.navigate', { url: 'file://' + root + file + hash });
  for (let i = 0; i < 80; i++) { // the data files are loaded, and a document body is no longer "Loading…"
    await sleep(100);
    if (await ev(`!!(window.BOARD && window.BOARD.missing && document.querySelector('[data-facts]') && document.querySelector('[data-facts]').textContent) && (!document.querySelector('.doc-body') || document.querySelector('.doc-body').textContent !== 'Loading…')`)) break;
  }
}

async function home() {
  await go('index.html');
  const big = await ev(`document.querySelector('.big').textContent`);
  check('home: sentence has the new form and no "the"', /^\d+ things need you\. \d+ parts are being built\. Next: .+\.$/.test(big) && !/\bthe\b/.test(big), big);
  const links = await ev(`[...document.querySelectorAll('.big a')].map((a) => a.textContent + '|' + getComputedStyle(a).textDecorationLine + '|' + getComputedStyle(a).textDecorationThickness)`);
  check('home: only the two numbers and the name are linked, underlined thin', links.length === 3 && links.every((l) => l.endsWith('|underline|1px')) && /^\d+\|/.test(links[0]) && /^\d+\|/.test(links[1]), links);
  const rows = await ev(`[...document.querySelectorAll('[data-needs] .row')].map((r) => ({ sub: r.querySelector('.row-sub').textContent, pad: getComputedStyle(r).paddingTop + ' ' + getComputedStyle(r).paddingBottom }))`);
  check('home: at most 5 needs-you rows, 10px above and below', rows.length === 5 && rows.every((r) => r.pad === '10px 10px'), rows);
  check('home: second line of a decision and of an action', /^Advice: .+ · asked /.test(rows[0].sub) && /^Only you can do this, \d+ steps · asked /.test(rows[1].sub), rows);
  const now = await ev(`[...document.querySelectorAll('[data-now] > *')].map((r) => r.textContent)`);
  check('home: happening now lists the building part nobody is on, 5 rows at most', now.length <= 5 && now.some((t) => / - in review\. Nobody is on it now\.$/.test(t)), now);
  const next = await ev(`(() => { const st = [...document.querySelectorAll('[data-next] .st')]; return { n: st.length, subs: st.map((s) => s.querySelector('.st-sub').textContent), vertical: st.every((s) => s.getBoundingClientRect().left === st[0].getBoundingClientRect().left), over: document.documentElement.scrollWidth > innerWidth }; })()`);
  check('home: comes next is a vertical track of 3 planned core parts', next.n === 3 && next.vertical && !next.over, next);
  check('home: comes next second lines say "after", and "then" where branches start', next.subs.every((s) => s.startsWith('after ')) && next.subs.some((s) => s.includes(' · then ')), next.subs);
  const lefts = await ev(`[...new Set([...document.querySelectorAll('.big, h2.t, .row-main, .st-name, .st-sub')].filter((e) => getComputedStyle(e).direction === 'ltr' && e.getBoundingClientRect().width > 0).map((e) => ${EDGE}(e, 'left')))]`);
  check('home: sentence, titles and rows start at one left edge', lefts.length === 1, lefts);
}

async function decisions() {
  await go('decisions.html');
  const card = (i) => ev(`(() => { const c = document.querySelectorAll('[data-waiting] .item')[${i}].querySelector('.card'); return { heads: [...c.querySelectorAll('.t')].map((h) => h.textContent), kids: [...c.children].map((k) => k.className || k.tagName), facts: [...c.querySelectorAll('.facts dt')].map((d) => d.textContent), copy: [...c.querySelectorAll('.copyrow .btn')].map((b) => b.textContent) }; })()`);
  const d = await card(0), a = await card(6);
  check('decisions: decision order', JSON.stringify(d.heads) === '["What is going on","Words","My advice"]' && JSON.stringify(d.kids) === '["DIV","DIV","opts","DIV","copyrow","facts"]', d);
  check('decisions: action order', JSON.stringify(a.heads) === '["What is going on","Why","Words","Steps"]' && JSON.stringify(a.kids) === '["DIV","DIV","DIV","DIV","copyrow","facts"]', a);
  check('decisions: the rest in one list; copy buttons', JSON.stringify(d.facts) === '["What it blocks","Undo","About","Asked","Source"]' && d.copy.join() === 'Copy answer A,Copy answer B,Copy answer C' && a.copy.join() === 'Copy "done" for the chat', [d.facts, d.copy, a.copy]);
  const terms = await ev(`(() => { const c = document.querySelectorAll('[data-waiting] .item')[7].querySelector('.card'), dl = c.querySelector('.terms'), cs = getComputedStyle(dl); return { n: dl.querySelectorAll('.term').length, shown: [...dl.querySelectorAll('.term')].filter((t) => !t.hidden).length, more: c.querySelector('.btn').textContent, cols: cs.gridTemplateColumns, gap: cs.rowGap, size: cs.fontSize }; })()`);
  check('decisions: 20 words show 6 and a button', terms.n === 20 && terms.shown === 6 && terms.more === 'and 14 more words', terms);
  check('decisions: words in two columns, term 12rem, 4px between rows, 15px', terms.cols.startsWith('192px') && terms.gap === '4px' && terms.size === '15px', terms);
  await click('[data-waiting] .item:nth-child(8) .card .btn');
  const opened = await ev(`(() => { const c = document.querySelectorAll('[data-waiting] .item')[7].querySelector('.card'); return { shown: [...c.querySelectorAll('.term')].filter((t) => !t.hidden).length, btn: c.querySelectorAll('.btn').length }; })()`);
  check('decisions: the button shows all words', opened.shown === 20 && opened.btn === 2, opened);
  const subs = await ev(`[...document.querySelectorAll('[data-waiting] .row-sub')].map((s) => s.textContent)`);
  check('decisions: "only you can do this" and "asked: unknown"', subs.some((s) => s.includes(', only you can do this')) && subs.some((s) => s.includes('asked: unknown')), subs);
  const btn = await ev(`(() => { const q = (s) => getComputedStyle(document.querySelector(s)), e = ${EDGE}; return { border: q('.toggle').borderTopWidth + q('[data-open-all]').borderTopWidth, h: Math.min(parseFloat(q('.toggle').height), parseFloat(q('[data-open-all]').height)), head: q('.head').paddingTop, base: Math.abs(e(document.querySelector('#waiting'), 'bottom') - e(document.querySelector('[data-open-all]'), 'bottom')) < 1.5, left: [e(document.querySelector('#waiting'), 'left'), e(document.querySelector('.item.open .card p'), 'left')] }; })()`);
  check('decisions: quiet text buttons, 44px, 12px header, Open all on the title baseline', btn.border === '0px0px' && btn.h >= 44 && btn.head === '12px' && btn.base, btn);
  check('decisions: card text starts at the title edge', btn.left[0] === btn.left[1], btn.left);
  await go('decisions.html', 390);
  const ph = await ev(`(() => { const t = document.querySelectorAll('[data-waiting] .item')[7].querySelector('.term'); return { display: getComputedStyle(t).display, after: getComputedStyle(t.querySelector('dt'), '::after').content, over: document.documentElement.scrollWidth > innerWidth }; })()`);
  check('decisions: on a phone one paragraph per word, no sideways scroll', ph.display === 'block' && ph.after === '": "' && !ph.over, ph);
}

async function roadmap() {
  await go('roadmap.html');
  const g = await ev(`(() => {
    const rows = [...document.querySelectorAll('.core .crow:not(.fold):not(.free)')], names = [...document.querySelectorAll('.core .st-name')], sub = (id) => (document.querySelector('[data-part="' + id + '"] .bst-sub') || {}).textContent;
    const mark = (id) => document.querySelector('[data-part="' + id + '"] .mark').className + '|' + document.querySelector('[data-part="' + id + '"] .st-state').textContent + '|' + (document.querySelector('[data-part="' + id + '"] .st-state .bad')?.textContent || '');
    return {
      total: BOARD.coreLine().length, rows: rows.length, bottom: Math.max(...rows.map((r) => r.getBoundingClientRect().bottom)),
      minH: Math.min(...rows.map((r) => r.getBoundingClientRect().height)), over: document.documentElement.scrollWidth > innerWidth,
      clipped: names.filter((n) => n.scrollWidth > n.clientWidth + 1).length, wrap: getComputedStyle(names[0]).overflowWrap + ' ' + getComputedStyle(names[0]).hyphens,
      fold: document.querySelector('.cfold .btn')?.textContent, untied: document.querySelector('.untied-title')?.textContent,
      free: [...document.querySelectorAll('.crow.free [data-part]')].map((b) => b.getAttribute('data-part')),
      lanes: [...document.querySelectorAll('.core .crow:not(.free) .branch .lane-name')].map((e) => e.textContent),
      after: { spell: sub('search-spell'), offline: sub('phone-offline'), clean: sub('data-clean'), sms: sub('notices-sms'), scan: sub('desk-scan') },
      marks: { covers: mark('covers'), phone: mark('phone-app'), desk: mark('desk-list'), own: mark('own-login') }
    };
  })()`);
  check('roadmap: 12 core parts, all but 2 folded, every one inside 900px', g.total === 12 && g.rows === 10 && g.fold === '2 finished parts' && g.bottom <= 900, [g.rows, g.fold, g.bottom]);
  check('roadmap: no sideways scroll, no broken word, rows at least 56px', !g.over && g.clipped === 0 && g.wrap === 'normal manual' && g.minH >= 56, [g.over, g.clipped, g.wrap, g.minH]);
  check('roadmap: one branch per lane, the untied parts in their group', g.lanes.join() === 'Data line,Search line,Phone line,Front desk line,Notices line' && g.untied === 'Not tied to the core line' && g.free.join() === 'reports-monthly,reports-fines', [g.lanes, g.untied, g.free]);
  check('roadmap: quiet "after" only where a part needs more than its branch', g.after.spell === 'planned · after Holds' && g.after.offline === 'researched · after Search index' && g.after.clean === 'idea · after Members' && g.after.sms === 'researched · after Phone app' && g.after.scan === 'idea', g.after);
  check('roadmap: a bug does not hide the state; only a finished part is broken', g.marks.covers === 'mark bad|broken|broken' && g.marks.phone === 'mark now|in review · has a bug|has a bug' && g.marks.desk === 'mark plan|planned · has a bug|has a bug' && g.marks.own === 'mark plan|in version 0.3.0, not live yet|', g.marks);
  check('roadmap: a bug on a building or planned part adds a dot', await ev(`!!document.querySelector('[data-part="phone-app"] .mark .dot') && !!document.querySelector('[data-part="desk-list"] .mark .dot') && !document.querySelector('[data-part="covers"] .mark .dot')`));
  await click('[data-part="search-spell"]');
  const open1 = await ev(`(() => { const b = document.querySelector('[data-part="search-spell"]'), c = document.getElementById('part-card'); return { n: document.querySelectorAll('#part-card').length, row: !!c && c.parentNode === b.closest('.crow'), exp: b.getAttribute('aria-expanded'), below: !!c && c.getBoundingClientRect().top >= b.closest('.crow').getBoundingClientRect().top }; })()`);
  check('roadmap: the card opens under the pressed row, one at a time', open1.n === 1 && open1.row && open1.exp === 'true' && open1.below, open1);
  await click('[data-part="search-spell"]');
  check('roadmap: pressing again closes it', await ev(`!document.getElementById('part-card') && document.querySelector('[data-part="search-spell"]').getAttribute('aria-expanded') === 'false'`));
  await go('roadmap.html', 1280, '#phone-app');
  check('roadmap: the hash opens the card', await ev(`!!document.getElementById('part-card') && document.querySelector('[data-part="phone-app"]').getAttribute('aria-expanded') === 'true'`));
  await go('roadmap.html');
  await click('.cfold .btn');
  const unfolded = await ev(`({ rows: document.querySelectorAll('.core .crow:not(.fold):not(.free)').length, back: !!document.querySelector('.foldback .btn') })`);
  check('roadmap: the fold button shows all 12 core parts', unfolded.rows === 12 && unfolded.back, unfolded);
  await go('roadmap.html', 390);
  const ph = await ev(`(() => { const b = document.querySelector('[data-part="phone-app"]'); b.click(); const c = document.getElementById('part-card'), e = ${EDGE}; return { lanes: document.querySelectorAll('.vline').length, wide: !!document.querySelector('.core'), next: c === b.nextElementSibling, left: [e(document.querySelector('.page-title'), 'left'), e(b.querySelector('.st-name'), 'left')] }; })()`);
  check('roadmap: on a phone lane after lane, the card under the pressed station', ph.lanes === 7 && !ph.wide && ph.next && ph.left[0] === ph.left[1], ph);
  await go('roadmap.html', 360);
  check('roadmap: no sideways scroll at 360px', await ev(`document.documentElement.scrollWidth <= innerWidth`));
}

async function documents() {
  await go('documents.html');
  const g = await ev(`(() => {
    const groups = [...document.querySelectorAll('[data-doclist] details')], c = document.querySelector('.code'), b = c.querySelector('.btn'), cr = c.getBoundingClientRect(), br = b.getBoundingClientRect();
    return {
      wrap: document.querySelector('main').getBoundingClientRect().width, side: document.querySelector('.doc-side').getBoundingClientRect().width, reader: document.querySelector('.reader').getBoundingClientRect().width,
      groups: groups.map((d) => d.querySelector('summary').textContent + '|' + (d.open ? 'open' : 'closed') + '|' + d.querySelectorAll('.row').length),
      clamp: getComputedStyle(document.querySelector('.doc-side .row-sub')).webkitLineClamp, wrapAny: getComputedStyle(document.querySelector('.doc-side .row')).overflowWrap,
      meta: [...document.querySelectorAll('.doc-meta')].map((p) => p.textContent), warn: !!document.querySelector('.warn'),
      tint: getComputedStyle(c).backgroundColor, page: getComputedStyle(document.body).backgroundColor, pre: getComputedStyle(c.querySelector('pre')).overflowX,
      copy: br.right <= cr.right && br.top >= cr.top && br.top < cr.top + 8 && br.right > cr.right - 80
    };
  })()`);
  check('documents: page up to 72rem, list 19rem, reader up to 46rem', g.wrap <= 1152.5 && g.side === 304 && g.reader <= 736, [g.wrap, g.side, g.reader]);
  check('documents: runbooks open, every other purpose a closed group with its count', g.groups.join() === 'Runbooks8|open|8,Plans10|closed|10,Decisions10|closed|10,Architecture8|closed|8,Research12|closed|12,Guides12|closed|12,Side notes and side tasks3|closed|3', g.groups);
  check('documents: one-line texts cut after 2 lines, long identifiers may break', g.clamp === '2' && g.wrapAny === 'anywhere', [g.clamp, g.wrapAny]);
  check('documents: risky shown in words, warning above the block', g.meta.some((m) => m === 'Has commands that can delete or deploy.') && g.warn, g.meta);
  check('documents: code block tinted, scrolls inside itself, Copy at its upper right inside', g.tint !== g.page && g.pre === 'auto' && g.copy, [g.tint, g.page, g.pre, g.copy]);
  const found = await ev(`(() => { const box = document.querySelector('[data-search]'); box.value = 'holds'; box.dispatchEvent(new Event('input')); const gs = [...document.querySelectorAll('[data-doclist] details')]; return gs.map((d) => d.querySelector('summary').textContent + '|' + (d.open ? 'open' : 'closed') + '|' + d.querySelectorAll('.row').length); })()`);
  check('documents: a search opens the groups that match', found.length >= 2 && found.every((f) => f.split('|')[1] === 'open' && +f.split('|')[2] > 0), found);
  await go('documents.html', 1280, '#guide-script-overview');
  check('documents: a document without a path says how it was put together', await ev(`[...document.querySelectorAll('.doc-meta')].some((p) => p.textContent.includes('Put together by the script from the project\\'s own files.'))`));
  await go('documents.html', 1280, '#gone');
  check('documents: an unknown hash says so', (await ev(`document.querySelector('.reader').textContent`)).startsWith('No document found for “gone”.'));
  await go('documents.html', 360);
  check('documents: no sideways scroll at 360px', await ev(`document.documentElement.scrollWidth <= innerWidth`));
}

async function variants() { // emptied lists, and a data file that is not there
  const dir = ROOT + 'tests/.tmp/variants/', data = dir + 'data/';
  mkdirSync(data, { recursive: true });
  for (const f of ['index.html', 'decisions.html', 'roadmap.html', 'documents.html']) cpSync(ROOT + f, dir + f);
  for (const d of ['page', 'lib', 'fonts']) cpSync(ROOT + d, dir + d, { recursive: true });
  const empty = ['waiting', 'guesses', 'carrying', 'decided', 'lanes', 'parts', 'now', 'changes', 'risks', 'docs', 'notes'];
  for (const k of empty) writeFileSync(data + k + '.js', 'window.BOARD = window.BOARD || {}; window.BOARD.' + k + ' = [];\n');
  writeFileSync(data + 'meta.js', 'window.BOARD = window.BOARD || {}; window.BOARD.meta = { project: "Empty", snapshot: true, generated: "2026-12-27T02:15:00+02:00", recordAt: null, sources: [] };\n');
  const text = (sel) => ev(`document.querySelector('${sel}').textContent`);
  await go('index.html', 1280, '', dir);
  const homeText = await ev(`document.querySelector('main').textContent`);
  check('empty: home says so in plain sentences', homeText.includes('Nothing needs you.') && homeText.includes('Nothing is being built.') && homeText.includes('Nothing is happening right now.') && homeText.includes('The core line has no stations yet.'), homeText);
  await go('decisions.html', 1280, '', dir);
  check('empty: decisions', (await text('[data-waiting]')).startsWith('Nothing needs you.') && await ev(`document.querySelector('[data-open-all]').hidden`));
  await go('roadmap.html', 1280, '', dir);
  check('empty: roadmap', (await text('[data-map]')) === 'The roadmap is empty.');
  await go('documents.html', 1280, '', dir);
  check('empty: documents', (await text('[data-doclist]')).startsWith('No documents yet.') && (await text('.reader')) === 'Choose a document to read.');
  // Untrusted data: a title with markup is shown as text, and an id that is not a plain name opens nothing.
  writeFileSync(data + 'docs.js', 'window.BOARD = window.BOARD || {}; window.BOARD.docs = [{ id: "../evil", title: "<img src=x onerror=alert(1)>", purpose: "guide", line: "x", path: "p", ref: null, updated: null, risky: false }, { id: "gone", title: "Missing file", purpose: "runbook", line: "x", path: "p", ref: "main", updated: null, risky: false }];\n');
  await go('documents.html', 1280, '?again#gone', dir); // a new address, so the new data file is read
  check('untrusted: markup in a title is text, a missing document file says so', await ev(`!document.querySelector('.doc-side img') && [...document.querySelectorAll('.doc-side .row-main')].some((e) => e.textContent === '<img src=x onerror=alert(1)>') && document.querySelector('.doc-body .miss').textContent.includes('could not be loaded')`));
  await go('documents.html', 1280, '?evil#../evil', dir);
  check('untrusted: an id that is not a plain name opens nothing', (await text('.reader')).startsWith('No document found for'));
  writeFileSync(data + 'parts.js', 'window.BOARD = window.BOARD || {}; window.BOARD.parts = [{ id: "<b>x</b>", name: "<b>Bold</b> part", lane: "core", after: [], state: "released", bug: null }];\n');
  await go('roadmap.html', 1280, '', dir);
  check('untrusted: a part name with markup is text', await ev(`!document.querySelector('[data-map] b') && document.querySelector('[data-map] .st-name').textContent === '<b>Bold</b> part'`));
  await go('roadmap.html', 1280, '#nope', dir);
  check('untrusted: an unknown part hash says so', (await text('[data-map]')).startsWith('No part found for “nope”.'));
  writeFileSync(data + 'lanes.js', 'window.BOARD = window.BOARD || {}; window.BOARD.lanes = [{ id: "core", name: "Main line", serial: true }];\n');
  await go('roadmap.html', 1280, '?nolanes', dir); // the lane list file is not read: the lanes come from the parts
  check('untrusted: without a lane list the parts are still shown', await ev(`document.querySelector('[data-missing]').textContent.includes('Missing: data/lanes.js') && document.querySelector('[data-map] .st-name').textContent === '<b>Bold</b> part'`));
}

for (const part of want) {
  if (!PARTS[part]) { check('unknown part ' + part, false); continue; }
  const before = errors.length;
  try { await PARTS[part](); } catch (e) { check(part + ': the part ran to the end', false, String(e && e.message || e)); }
  check(part + ': no script errors', errors.length === before, errors.slice(before));
}
proc.kill();
console.log(want.join(' ') + ': ' + (failures ? failures + ' failed' : 'all passed'));
process.exit(failures ? 1 : 0);