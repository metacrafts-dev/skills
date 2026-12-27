// Browser checks for the project board, driven over the DevTools protocol.
// node tests/page_check.mjs <page folder> <data folder> [part ...]
import { spawn } from 'node:child_process';
import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { homedir, tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const SELF = fileURLToPath(import.meta.url);
let [pageArg, dataArg, ...want] = process.argv.slice(2);
if (!pageArg) pageArg = fileURLToPath(new URL('../page', import.meta.url));
if (!dataArg) dataArg = fileURLToPath(new URL('./page_data', import.meta.url));
const PAGE = resolve(pageArg), DATA = resolve(dataArg);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let TMP = '', failures = 0, errors = [], send, ev, click, go, waitFor;

function check(name, ok, detail) {
  console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok || detail === undefined ? '' : '  -> ' + JSON.stringify(detail)));
  if (!ok) failures++;
}
function findChromium() {
  if (process.env.CHROMIUM && existsSync(process.env.CHROMIUM)) return process.env.CHROMIUM;
  const cache = join(homedir(), '.cache', 'ms-playwright');
  if (!existsSync(cache)) return null;
  const dirs = readdirSync(cache).filter((n) => n.startsWith('chromium_headless_shell-')).map((n) => {
    const p = join(cache, n);
    let m = 0; try { m = statSync(p).mtimeMs; } catch (e) { /* gone */ }
    return { p, m, n };
  }).sort((a, b) => b.m - a.m || b.n.localeCompare(a.n));
  const rels = ['chrome-headless-shell-linux64/chrome-headless-shell', 'chrome-headless-shell-linux64/headless_shell', 'chrome-linux/chrome', 'chrome-linux/headless_shell'];
  for (const d of dirs) for (const rel of rels) { const f = join(d.p, rel); if (existsSync(f)) return f; }
  return null;
}
const head = 'window.BOARD = window.BOARD || {};\n';
const writeBoard = (name, expr) => writeFileSync(join(TMP, 'data', name + '.js'), head + expr + '\n');
const writeMeta = (meta) => writeBoard('meta', 'window.BOARD.meta = ' + JSON.stringify(meta) + ';');
const iso = (ms) => new Date(ms).toISOString();
const pad = (n) => (n < 10 ? '0' : '') + n;
const hhmm = (ms) => { const d = new Date(ms); return pad(d.getHours()) + ':' + pad(d.getMinutes()); };
const EDGE = "((e, side) => { const g = document.createRange(); g.selectNodeContents(e); return Math.round(g.getBoundingClientRect()[side] * 10) / 10; })";
const metaBase = (over) => Object.assign({
  project: 'Harbor Live', slug: 'live-board', snapshot: false, generated: iso(Date.now() - 60000),
  recordAt: iso(Date.now() - 120000), recordBehind: null, sources: [], days: []
}, over || {});

const home = async () => {
  await go('index.html');
  const big = await ev("document.querySelector('.big').textContent");
  check('home: sentence has the new form and no "the"', /^\d+ things need you\. \d+ parts are being built\. Next: .+\.$/.test(big) && !/\bthe\b/.test(big), big);
  const links = await ev("[...document.querySelectorAll('.big a')].map((a) => a.textContent + '|' + getComputedStyle(a).textDecorationLine + '|' + getComputedStyle(a).textDecorationThickness)");
  check('home: only the two numbers and the name are linked, underlined thin', links.length === 3 && links.every((l) => l.endsWith('|underline|1px')) && /^\d+\|/.test(links[0]) && /^\d+\|/.test(links[1]), links);
  const rows = await ev("[...document.querySelectorAll('[data-needs] .row')].map((r) => ({ sub: r.querySelector('.row-sub').textContent, pad: getComputedStyle(r).paddingTop + ' ' + getComputedStyle(r).paddingBottom }))");
  check('home: at most 5 needs-you rows, 10px above and below', rows.length === 5 && rows.every((r) => r.pad === '10px 10px'), rows);
  check('home: second line of a decision and of an action', /^Advice: .+ · asked /.test(rows[0].sub) && /^Only you can do this, 2 steps · asked /.test(rows[1].sub), rows);
  check('home: old and maybe-answered items say so in the line', rows[2].sub.includes('not confirmed for a day') && rows[3].sub.includes('maybe answered'), rows);
  const arQ = await ev("(() => { const r = [...document.querySelectorAll('[data-needs] .row')].find((x) => x.querySelector('.row-main').textContent.indexOf('هل') > -1), m = r && r.querySelector('.row-main'); return m && { text: m.textContent, dir: m.getAttribute('dir') }; })()");
  check('home: Arabic question keeps its full text and dir auto', arQ && arQ.text === 'هل ننقل طابعة الميناء إلى الطابق العلوي؟' && arQ.dir === 'auto', arQ);
  const now = await ev("[...document.querySelectorAll('[data-now] > *')].map((r) => r.textContent)");
  check('home: happening now lists idle building work, 5 rows at most', now.length <= 5 && now.some((t) => t.includes('in review') && t.includes('nobody is on it now')) && now.some((t) => t.includes('partly merged')), now);
  check('home: a row of a part whose current step is shown says ", next: "', now.some((t) => t.includes(', next: ') && t.includes('onnect the reminder job')), now);
  const built = await ev("(() => { const want = (BOARD.parts || []).filter((p) => p.state === 'building' || p.state === 'in review').length; const got = document.querySelector('.big').textContent.match(/(\\d+) parts? are being built/); return { want, got: got && +got[1] }; })()");
  check('home: "parts are being built" counts only building and in review parts', built.got === built.want && built.want === 3, built);
  const sep = await ev("(() => { const kid = [...document.querySelectorAll('[data-needs] > *')]; const more = document.querySelector('[data-needs] > .more'); return { n: kid.length, more: more && more.textContent, borders: kid.map((e) => getComputedStyle(e).borderTopWidth), moreBorder: more && getComputedStyle(more).borderTopWidth, nowBorders: [...document.querySelectorAll('[data-now] > *:not(.more)')].map((e) => getComputedStyle(e).borderTopWidth) }; })()");
  check('home: rows have no separator between, one hairline before "and 3 more"', sep.n === 6 && sep.more === 'and 3 more' && sep.borders.slice(0, 5).every((b) => b === '0px') && sep.moreBorder === '1px' && sep.nowBorders.every((b) => b === '0px'), sep);
  const next = await ev("(() => { const st = [...document.querySelectorAll('[data-next] .st')]; return { n: st.length, subs: st.map((s) => s.querySelector('.st-sub').textContent), vertical: st.every((s) => s.getBoundingClientRect().left === st[0].getBoundingClientRect().left), over: document.documentElement.scrollWidth > innerWidth }; })()");
  check('home: comes next is a vertical track of 3 planned core parts', next.n === 3 && next.vertical && !next.over, next);
  check('home: comes next second lines say "after", and "then" where branches start', next.subs.every((s) => s.startsWith('after ')) && next.subs.some((s) => s.includes(' · then ')), next.subs);
  const left = await ev("(() => { const e = " + EDGE + "; const base = e(document.querySelector('.big'), 'left'); return { base, mains: [...new Set([...document.querySelectorAll('.row-main')].filter((x) => x.getBoundingClientRect().width > 0).map((x) => e(x, 'left')))], names: [...document.querySelectorAll('[data-next] .st-name')].map((x) => e(x, 'left')), subs: [...document.querySelectorAll('[data-next] .st-sub')].map((x) => e(x, 'left')) }; })()");
  check('home: rows start at the content edge; Comes next starts at content edge plus 28px track', left.mains.every((x) => Math.abs(x - left.base) < 0.6) && left.names.every((x) => Math.abs(x - (left.base + 28)) < 0.6) && left.subs.every((x) => Math.abs(x - (left.base + 28)) < 0.6), left);
  const ch = await ev("(() => { const b = document.querySelector('[data-changes]'); const k = [...b.querySelectorAll('.row .row-sub')].map((s) => ({ text: s.textContent, bad: !!s.querySelector('.bad'), badColor: s.querySelector('.bad') && getComputedStyle(s.querySelector('.bad')).color, color: getComputedStyle(s).color })); return { label: b.querySelector('summary').textContent, count: b.querySelector('.count').textContent, rows: k, empty: b.querySelector('.empty') && b.querySelector('.empty').textContent }; })()");
  check('home: changes are the last 24 hours before generated, with new kind words', ch.label.startsWith('Changed in the last 24 hours') && ch.count === '7' && ch.rows.length === 7, ch);
  check('home: bug is red "bug found"; fixed and step are named', ch.rows.some((r) => r.text.startsWith('bug found') && r.bad && r.badColor !== r.color) && ch.rows.some((r) => r.text.startsWith('fixed')) && ch.rows.some((r) => r.text.startsWith('step finished')), ch.rows);
  const foot = await ev("({ facts: document.querySelector('[data-facts]').textContent, src: document.querySelector('[data-sources]').textContent, fresh: document.querySelector('[data-fresh]').textContent, risks: [...document.querySelectorAll('[data-risks] .row-main')].map((x) => x.textContent), days: (() => { const s = document.querySelector('[data-days] select'); return s ? { label: document.querySelector('[data-days] .lab').textContent, opts: [...s.options].map((o) => o.value) } : null; })() })");
  check('home: footer facts, record time and record behind', /Facts from 02:15 \(.+ ago\)\. Record from 01:40\. The record is behind: two questions are not filed yet\./.test(foot.facts), foot.facts);
  check('home: missing source footer line', foot.src.includes('Not read: GitHub. See Risks and doubts.'), foot.src);
  check('home: record behind is one line in risks and doubts', foot.risks.includes('The record is behind: two questions are not filed yet') && foot.risks.length === 3, foot.risks);
  check('home: sample header, day select with valid days', foot.fresh.startsWith('Sample: a snapshot of') && foot.days && foot.days.label === 'Look at another day' && JSON.stringify(foot.days.opts) === '["","2026-12-26","2026-12-25"]', [foot.fresh, foot.days]);
};

const decisions = async () => {
  await go('decisions.html');
  const card = (i) => ev("(() => { const c = document.querySelectorAll('[data-waiting] .item')[" + i + "].querySelector('.card'); return { heads: [...c.querySelectorAll('.t')].map((h) => h.textContent), kids: [...c.children].map((k) => k.className || k.tagName), facts: [...c.querySelectorAll('.facts dt')].map((d) => d.textContent), copy: [...c.querySelectorAll('.copyrow .btn')].map((b) => b.textContent) }; })()");
  const d = await card(0), a = await card(6);
  check('decisions: decision order', JSON.stringify(d.heads) === '["What is going on","Words","My advice"]' && JSON.stringify(d.kids) === '["DIV","DIV","opts","DIV","copyrow","facts"]', d);
  check('decisions: action order', JSON.stringify(a.heads) === '["What is going on","Why","Words","Steps"]' && JSON.stringify(a.kids) === '["DIV","DIV","DIV","DIV","copyrow","facts"]', a);
  check('decisions: the rest in one list; copy buttons', JSON.stringify(d.facts) === '["What it blocks","Undo","About","Asked","Source"]' && d.copy.join() === 'Copy answer A,Copy answer B,Copy answer C' && a.copy.join() === 'Copy "done" for the chat', [d.facts, d.copy, a.copy]);
  const terms = await ev("(() => { const c = document.querySelectorAll('[data-waiting] .item')[7].querySelector('.card'), dl = c.querySelector('.terms'), cs = getComputedStyle(dl); return { n: dl.querySelectorAll('.term').length, shown: [...dl.querySelectorAll('.term')].filter((t) => !t.hidden).length, more: c.querySelector('.btn').textContent, cols: cs.gridTemplateColumns, gap: cs.rowGap, size: cs.fontSize }; })()");
  check('decisions: 20 words show 6 and a button', terms.n === 20 && terms.shown === 6 && terms.more === 'and 14 more words', terms);
  check('decisions: words in two columns, term 12rem, 4px between rows, 15px', terms.cols.startsWith('192px') && terms.gap === '4px' && terms.size === '15px', terms);
  await click('[data-waiting] .item:nth-child(8) .card .btn');
  const opened = await ev("(() => { const c = document.querySelectorAll('[data-waiting] .item')[7].querySelector('.card'); return { shown: [...c.querySelectorAll('.term')].filter((t) => !t.hidden).length, btn: c.querySelectorAll('.btn').length }; })()");
  check('decisions: the button shows all words', opened.shown === 20 && opened.btn === 2, opened);
  const subs = await ev("[...document.querySelectorAll('[data-waiting] .row-sub')].map((s) => s.textContent)");
  check('decisions: "only you can do this" and "asked: unknown"', subs.some((s) => s.includes(', only you can do this')) && subs.some((s) => s.includes('asked: unknown')), subs);
  check('decisions: old and maybe answered words in the quiet line', subs.some((s) => s.includes('not confirmed for a day')) && subs.some((s) => s.includes('maybe answered')), subs);
  await ev("document.querySelectorAll('[data-waiting] .item')[3].querySelector('.row').click()");
  const maybe = await ev("document.querySelectorAll('[data-waiting] .item')[3].querySelector('.card').textContent");
  check('decisions: maybeAnswered shows its text in the open card', maybe.includes('Maybe answered:') && maybe.includes('The linked ticket was closed last week'), maybe);
  await ev("document.querySelectorAll('[data-waiting] .item')[4].querySelector('.row').click()");
  const full = await ev("(() => { const c = document.querySelectorAll('[data-waiting] .item')[4].querySelector('.card'); return { text: c.textContent, missing: [...c.querySelectorAll('.misses li')].map((x) => x.textContent) }; })()");
  check('decisions: not fully explained lists missing under its heading', full.text.includes('Not fully explained yet') && full.missing.join('|') === 'the undo cost is not written|code HX12 is not explained', full);
  const btn = await ev("(() => { const q = (s) => getComputedStyle(document.querySelector(s)), e = " + EDGE + "; return { border: q('.toggle').borderTopWidth + q('[data-open-all]').borderTopWidth, h: Math.min(parseFloat(q('.toggle').height), parseFloat(q('[data-open-all]').height)), head: q('.head').paddingTop, base: Math.abs(e(document.querySelector('#waiting'), 'bottom') - e(document.querySelector('[data-open-all]'), 'bottom')) < 1.5, left: [e(document.querySelector('#waiting'), 'left'), e(document.querySelector('.item.open .card p'), 'left')] }; })()");
  check('decisions: quiet text buttons, 44px, 12px header, Open all on the title baseline', btn.border === '0px0px' && btn.h >= 44 && btn.head === '12px' && btn.base, btn);
  check('decisions: card text starts at the title edge', btn.left[0] === btn.left[1], btn.left);
  const cw = await ev("(() => { const root = document.querySelector('[data-waiting]'), open = [...root.children].filter((x) => x.classList.contains('item')), d = root.querySelector('details'), s = d && d.querySelector('summary'); return { open: open.length, items: root.querySelectorAll('.item').length, title: s && s.firstChild.nodeValue, count: s && s.querySelector('.count').textContent, openAttr: d && d.open, after: open.length ? open[open.length - 1].nextElementSibling === d : root.firstElementChild === d, rows: d ? d.querySelectorAll('.row').length : 0 }; })()");
  check('decisions: can-wait items are a closed group with its count after the open ones', cw.open === 8 && cw.items === 11 && cw.title === 'Can wait' && cw.count === '3' && !cw.openAttr && cw.after && cw.rows === 3, cw);
  await ev("document.querySelector('[data-waiting] details summary').click()");
  const cwOpen = await ev("document.querySelector('[data-waiting] details').open");
  await click('[data-waiting] details .item .row');
  const cwCard = await ev("(() => { const it = document.querySelector('[data-waiting] details .item'), c = it.querySelector('.card'), p = it.querySelector('.unfold'); return { open: it.classList.contains('open'), exp: it.querySelector('.row').getAttribute('aria-expanded'), hidden: p.hidden, row: it.querySelector('.row-main').textContent, text: c.textContent }; })()");
  check('decisions: a can-wait item unfolds like the others', cwOpen && cwCard.open && cwCard.exp === 'true' && !cwCard.hidden && cwCard.row.includes('Change the winter rota') && cwCard.text.includes('The rota can stay as it is'), cwCard);
  await go('decisions.html', { hash: '#q-later-paint' });
  const cwHash = await ev("(() => { const root = document.querySelector('[data-waiting]'), d = root.querySelector('details'), it = [...d.querySelectorAll('.item')].find((x) => x.querySelector('.row-main').textContent.includes('back stairs')); return { open: d.open, item: it && it.classList.contains('open'), exp: it && it.querySelector('.row').getAttribute('aria-expanded'), panel: it && !it.querySelector('.unfold').hidden }; })()");
  check('decisions: a hash to a can-wait item opens the group and the item', cwHash.open && cwHash.item && cwHash.exp === 'true' && cwHash.panel, cwHash);
  await go('decisions.html', { width: 390 });
  const ph = await ev("(() => { const t = document.querySelectorAll('[data-waiting] .item')[7].querySelector('.term'); return { display: getComputedStyle(t).display, after: getComputedStyle(t.querySelector('dt'), '::after').content, over: document.documentElement.scrollWidth > innerWidth }; })()");
  check('decisions: on a phone one paragraph per word, no sideways scroll', ph.display === 'block' && ph.after === '": "' && !ph.over, ph);
};

const roadmap = async () => {
  await go('roadmap.html');
  const g = await ev("(() => { const rows = [...document.querySelectorAll('.core .crow:not(.fold):not(.free)')], names = [...document.querySelectorAll('.core .st-name')], sub = (id) => (document.querySelector('[data-part=\"' + id + '\"] .bst-sub') || {}).textContent; const mark = (id) => document.querySelector('[data-part=\"' + id + '\"] .mark').className + '|' + document.querySelector('[data-part=\"' + id + '\"] .st-state').textContent + '|' + (document.querySelector('[data-part=\"' + id + '\"] .st-state .bad')?.textContent || ''); return { total: BOARD.coreLine().length, rows: rows.length, bottom: Math.max(...rows.map((r) => r.getBoundingClientRect().bottom)), minH: Math.min(...rows.map((r) => r.getBoundingClientRect().height)), over: document.documentElement.scrollWidth > innerWidth, clipped: names.filter((n) => n.scrollWidth > n.clientWidth + 1).length, wrap: getComputedStyle(names[0]).overflowWrap + ' ' + getComputedStyle(names[0]).hyphens, fold: document.querySelector('.cfold .btn')?.textContent, untied: document.querySelector('.untied-title')?.textContent, free: [...document.querySelectorAll('.crow.free [data-part]')].map((b) => b.getAttribute('data-part')), lanes: [...document.querySelectorAll('.core .crow:not(.free) .branch .lane-name')].map((e) => e.textContent), after: { spell: sub('search-spell'), tips: sub('search-tips'), clean: sub('data-clean'), offline: sub('phone-offline'), scan: sub('desk-scan'), sms: sub('notices-sms') }, lead: document.querySelector('[data-lead]')?.textContent, marks: { phone: mark('phone-app'), desk: mark('desk-list'), own: mark('own-login'), exp: mark('export') } }; })()");
  check('roadmap: 12 core parts, all but 2 folded, rows laid out', g.total === 12 && g.rows === 10 && g.fold === '2 finished parts' && g.bottom < 1400, [g.rows, g.fold, g.bottom]);
  check('roadmap: no sideways scroll, no broken word, rows at least 56px', !g.over && g.clipped === 0 && g.wrap === 'normal manual' && g.minH >= 56, [g.over, g.clipped, g.wrap, g.minH]);
  check('roadmap: one branch per lane, the untied parts in their group', g.lanes.slice().sort().join() === 'Data line,Front desk line,Notices line,Phone line,Search line' && g.untied === 'On their own' && g.free.join() === 'reports-monthly,reports-fines', [g.lanes, g.untied, g.free]);
  check('roadmap: sentence above the map names the first lane', g.lead === 'Core line: one after another. The others can run beside it.', g.lead);
  check('roadmap: quiet "after" only where a part needs more than its branch', g.after.spell === 'planned' && g.after.tips === 'idea · after Invoices' && g.after.clean === 'idea' && g.after.offline === 'researched · after Search index' && g.after.scan === 'idea' && g.after.sms === 'researched · after Phone app', g.after);
  check('roadmap: a bug does not hide the state; only a finished part is broken', g.marks.phone === 'mark now|in review · has a bug|has a bug' && g.marks.desk === 'mark plan|planned · has a bug|has a bug' && g.marks.own === 'mark plan|in version 0.3.0, not live yet|', g.marks);
  check('roadmap: a bug on a building or planned part adds a dot', await ev("!!document.querySelector('[data-part=\"phone-app\"] .mark .dot') && !!document.querySelector('[data-part=\"desk-list\"] .mark .dot')"));
  check('roadmap: merged with stateNote partly merged is in the building group', g.marks.exp === 'mark now|partly merged|' && await ev("(() => { const p = BOARD.part('export'); return !BOARD.done(p) && BOARD.active(p) && BOARD.group(p) === 'now'; })()"), g.marks.exp);
  const arPart = await ev("(() => { const n = document.querySelector('[data-part=\"archive\"] .st-name'); return n && { text: n.textContent, dir: n.getAttribute('dir') }; })()");
  check('roadmap: Arabic part name keeps its full text and dir auto', arPart && arPart.text === 'الأرشيف' && arPart.dir === 'auto', arPart);
  await go('roadmap.html', { hash: '#covers' });
  const tpass = await ev("(() => { const c = document.getElementById('part-card'); const p = [...c.querySelectorAll('p')].find((x) => x.textContent === 'tests passed'); return { text: c.textContent, ok: !!p, cls: p && p.className }; })()");
  check('roadmap: part card shows tests passed', tpass.ok && tpass.text.includes('tests passed') && !tpass.cls, tpass);
  await go('roadmap.html', { hash: '#intake' });
  const tfail = await ev("(() => { const c = document.getElementById('part-card'); const p = [...c.querySelectorAll('p')].find((x) => x.textContent === 'tests failed'); return { ok: !!p, cls: p && p.className, color: p && getComputedStyle(p).color, normal: getComputedStyle(c).color }; })()");
  check('roadmap: part card shows tests failed in red', tfail.ok && /bad/.test(tfail.cls) && tfail.color !== tfail.normal, tfail);
  await go('roadmap.html', { hash: '#holds' });
  const tunk = await ev("(() => { const c = document.getElementById('part-card'); const p = [...c.querySelectorAll('p')].find((x) => x.textContent === 'tests unknown'); const cs = p && getComputedStyle(p); return { ok: !!p, cls: p && p.className, style: cs && cs.textDecorationStyle, line: cs && cs.textDecorationLine }; })()");
  check('roadmap: part card shows tests unknown quiet and dashed', tunk.ok && /miss/.test(tunk.cls) && tunk.style === 'dashed' && tunk.line === 'underline', tunk);
  const stateCard = async (id) => { await go('roadmap.html', { hash: '#' + id }); return ev("(() => { const c = document.getElementById('part-card'), w = c && c.querySelector('.facts dd .st-state'), q = c && c.querySelector('.card-q'); return { state: w && w.textContent, name: q && q.textContent, dir: q && q.getAttribute('dir') }; })()"); };
  const sh = await stateCard('holds'), sm = await stateCard('members'), sa = await stateCard('archive'), se = await stateCard('export'), so = await stateCard('own-login');
  check('roadmap: part card shows stateNote beside released, completed and merged', sh.state === 'released · in version 1.2, live' && sm.state === 'completed · live, switched off' && sa.state === 'merged · live, switched off', { sh, sm, sa });
  check('roadmap: part card keeps partly merged and planned state notes as before', se.state === 'partly merged' && so.state === 'in version 0.3.0, not live yet', { se, so });
  check('roadmap: part card Arabic name keeps dir auto', sa.name === 'الأرشيف' && sa.dir === 'auto', sa);
  await go('roadmap.html');
  await click('[data-part="search-spell"]');
  const open1 = await ev("(() => { const b = document.querySelector('[data-part=\"search-spell\"]'), c = document.getElementById('part-card'); return { n: document.querySelectorAll('#part-card').length, row: !!c && c.parentNode === b.closest('.crow'), exp: b.getAttribute('aria-expanded'), below: !!c && c.getBoundingClientRect().top >= b.closest('.crow').getBoundingClientRect().top }; })()");
  check('roadmap: the card opens under the pressed row, one at a time', open1.n === 1 && open1.row && open1.exp === 'true' && open1.below, open1);
  await click('[data-part="search-spell"]');
  check('roadmap: pressing again closes it', await ev("!document.getElementById('part-card') && document.querySelector('[data-part=\"search-spell\"]').getAttribute('aria-expanded') === 'false'"));
  await go('roadmap.html', { hash: '#phone-app' });
  check('roadmap: the hash opens the card', await ev("!!document.getElementById('part-card') && document.querySelector('[data-part=\"phone-app\"]').getAttribute('aria-expanded') === 'true'"));
  await go('roadmap.html');
  await click('.cfold .btn');
  const unfolded = await ev("({ rows: document.querySelectorAll('.core .crow:not(.fold):not(.free)').length, back: !!document.querySelector('.foldback .btn') })");
  check('roadmap: the fold button shows all 12 core parts', unfolded.rows === 12 && unfolded.back, unfolded);
  const broken = await ev("(() => { const b = document.querySelector('[data-part=\"covers\"]'); return b && (b.querySelector('.mark').className + '|' + b.querySelector('.st-state').textContent + '|' + (b.querySelector('.st-state .bad')?.textContent || '') + '|' + !!b.querySelector('.mark .dot')); })()");
  check('roadmap: a bug on a finished part shows broken in red without a dot', broken === 'mark bad|broken|broken|false', broken);
  const groups = await ev("(() => { const gs = [...document.querySelectorAll('[data-extras] details')]; return gs.map((d) => ({ title: d.querySelector('summary').firstChild.nodeValue, count: d.querySelector('.count').textContent, open: d.open, rows: [...d.querySelectorAll('.row')].map((r) => ({ main: r.querySelector('.row-main').textContent, sub: r.querySelector('.row-sub').textContent, bad: !!r.querySelector('.bad'), link: r.querySelector('a') && r.querySelector('a').getAttribute('href') })) })); })()");
  check('roadmap: two closed groups Checklists and Test runs at the end', groups.length === 2 && groups.every((x) => !x.open) && groups[0].title === 'Checklists' && groups[0].count === '2' && groups[1].title === 'Test runs' && groups[1].count === '3', groups);
  check('roadmap: checklist rows have name, done count, next and link', groups[0] && groups[0].rows[0].main === 'Launch checklist' && groups[0].rows[0].sub.includes('12 of 44 done') && groups[0].rows[0].sub.includes('Write the rollback note') && groups[0].rows[0].link === 'https://example.com/lists/launch', groups[0] && groups[0].rows);
  check('roadmap: test rows have passed/failed/unknown, time and the whole commit in the page', groups[1] && groups[1].rows[0].sub.includes('passed') && groups[1].rows[0].sub.includes('abcdef1234567890') && groups[1].rows[1].sub.includes('failed') && groups[1].rows[1].bad && groups[1].rows[2].sub.includes('unknown') && groups[1].rows[2].sub.includes('fedcba0987654321'), groups[1] && groups[1].rows);
  const commit = await ev("(() => { const c = document.querySelector('[data-extras] details:nth-child(2) .row code.commit'), cs = getComputedStyle(c); return { text: c.textContent, max: cs.maxWidth, over: cs.overflow, white: cs.whiteSpace, clipped: c.scrollWidth > c.clientWidth }; })()");
  check('roadmap: a long commit is cut for display only by CSS', commit.text === 'abcdef1234567890' && commit.over === 'hidden' && commit.white === 'nowrap' && commit.clipped, commit);
  await go('roadmap.html', { width: 390 });
  const ph = await ev("(() => { const b = document.querySelector('[data-part=\"phone-app\"]'); b.click(); const c = document.getElementById('part-card'), e = " + EDGE + "; const base = e(document.querySelector('.page-title'), 'left'); return { lanes: document.querySelectorAll('.vline').length, wide: !!document.querySelector('.core'), next: c === b.nextElementSibling, diff: e(b.querySelector('.st-name'), 'left') - base, over: document.documentElement.scrollWidth > innerWidth }; })()");
  check('roadmap: on a phone lane after lane, the card under the pressed station, text at content edge plus 28px', ph.lanes === 7 && !ph.wide && ph.next && Math.abs(ph.diff - 28) < 0.6 && !ph.over, ph);
  await go('roadmap.html', { width: 360 });
  check('roadmap: no sideways scroll at 360px', await ev("document.documentElement.scrollWidth <= innerWidth"));
  writeBoard('lanes', 'window.BOARD.lanes = ' + JSON.stringify([{ id: 'main', name: 'Main line', serial: true }, { id: 'side', name: 'Side line', serial: false }, { id: 'other', name: 'Other line', serial: false }]) + ';');
  const many = [{ id: 'c', name: 'Core', lane: 'main', after: [], state: 'planned', bug: null }];
  for (let i = 1; i <= 5; i++) many.push({ id: 'o' + i, name: 'Other ' + i, lane: 'other', after: ['c'], state: 'planned', bug: null });
  many.push({ id: 's0', name: 'Side start', lane: 'side', after: ['c'], state: 'planned', bug: null });
  many.push({ id: 'x', name: 'Many', lane: 'side', after: ['o1', 'o2', 'o3', 'o4', 'o5'], state: 'planned', bug: null });
  many.push({ id: 'y', name: 'Two', lane: 'side', after: ['o1', 'o2'], state: 'planned', bug: null });
  writeBoard('parts', 'window.BOARD.parts = ' + JSON.stringify(many) + ';');
  await go('roadmap.html', { query: '?manyafter' });
  const pt = await ev("(() => { const lead = document.querySelector('[data-lead]').textContent, sub = (id) => (document.querySelector('[data-part=\"' + id + '\"] .bst-sub') || {}).textContent; return { lead, many: sub('x'), two: sub('y') }; })()");
  check('roadmap: first lane sentence uses its name', pt.lead === 'Main line: one after another. The others can run beside it.', pt);
  check('roadmap: "after" under a station names at most two parts then and 3 more', pt.many === 'planned · after Other 1, Other 2 and 3 more' && pt.two === 'planned · after Other 1, Other 2', pt);
  await go('roadmap.html', { width: 390, query: '?manyafter-phone' });
  const ptPhone = await ev("(() => { const sub = (id) => (document.querySelector('[data-part=\"' + id + '\"] .st-sub') || {}).textContent; return { many: sub('x'), two: sub('y'), over: document.documentElement.scrollWidth > innerWidth }; })()");
  check('roadmap: "after" on a phone also names at most two parts', ptPhone.many === 'after Other 1, Other 2 and 3 more' && ptPhone.two === 'after Other 1, Other 2' && !ptPhone.over, ptPhone);
  writeBoard('lanes', 'window.BOARD.lanes = ' + JSON.stringify([{ id: 'main', name: 'Main line', serial: false }, { id: 'side', name: 'Side line', serial: false }, { id: 'other', name: 'Other line', serial: false }]) + ';');
  await go('roadmap.html', { width: 1280, query: '?serialnone' });
  check('roadmap: no serial lane says all lanes can run side by side', (await ev("document.querySelector('[data-lead]').textContent")) === 'All lanes can run side by side.');
};

const documents = async () => {
  await go('documents.html');
  const g = await ev("(() => { const groups = [...document.querySelectorAll('[data-doclist] details')], c = document.querySelector('.code'), b = c.querySelector('.btn'), cr = c.getBoundingClientRect(), br = b.getBoundingClientRect(); return { wrap: document.querySelector('main').getBoundingClientRect().width, side: document.querySelector('.doc-side').getBoundingClientRect().width, reader: document.querySelector('.reader').getBoundingClientRect().width, groups: groups.map((d) => d.querySelector('summary').textContent + '|' + (d.open ? 'open' : 'closed') + '|' + d.querySelectorAll('.row').length), clamp: getComputedStyle(document.querySelector('.doc-side .row-sub')).webkitLineClamp, wrapAny: getComputedStyle(document.querySelector('.doc-side .row')).overflowWrap, meta: [...document.querySelectorAll('.doc-meta')].map((p) => p.textContent), warn: !!document.querySelector('.warn'), tint: getComputedStyle(c).backgroundColor, page: getComputedStyle(document.body).backgroundColor, pre: getComputedStyle(c.querySelector('pre')).overflowX, copy: br.right <= cr.right && br.top >= cr.top && br.top < cr.top + 8 && br.right > cr.right - 80 }; })()");
  check('documents: page up to 72rem, list 19rem, reader up to 46rem', g.wrap <= 1152.5 && g.side === 304 && g.reader <= 736, [g.wrap, g.side, g.reader]);
  check('documents: runbooks open, every other purpose a closed group with its count', g.groups.join() === 'Runbooks2|open|2,Plans1|closed|1,Decisions1|closed|1,Architecture1|closed|1,Research1|closed|1,Guides3|closed|3,Side notes and side tasks3|closed|3', g.groups);
  check('documents: one-line texts cut after 2 lines, long identifiers may break', g.clamp === '2' && g.wrapAny === 'anywhere', [g.clamp, g.wrapAny]);
  const denied = await ev("(() => { const p = document.querySelector('[data-doclist] .denied'); return { text: p && p.textContent, last: p === document.querySelector('[data-doclist]').lastElementChild, color: p && getComputedStyle(p).color, quiet: getComputedStyle(document.querySelector('.doc-side .row-sub')).color }; })()");
  check('documents: denied files are one quiet line at the end of the list', denied.text === '4 files are left out on purpose.' && denied.last && denied.color === denied.quiet, denied);
  const arDoc = await ev("(() => { const a = document.querySelector('.doc-side a.row[href=\"#guide-writing\"] .row-main'); return a && { text: a.textContent, dir: a.getAttribute('dir') }; })()");
  check('documents: Arabic document title keeps its full text and dir auto', arDoc && arDoc.text === 'دليل الكتابة' && arDoc.dir === 'auto', arDoc);
  check('documents: risky shown in words, warning above the block', g.meta.some((m) => m === 'Has commands that can delete or deploy.') && g.warn, g.meta);
  check('documents: code block tinted, scrolls inside itself, Copy at its upper right inside', g.tint !== g.page && g.pre === 'auto' && g.copy, [g.tint, g.page, g.pre, g.copy]);
  const found = await ev("(() => { const box = document.querySelector('[data-search]'); box.value = 'harbor'; box.dispatchEvent(new Event('input')); const gs = [...document.querySelectorAll('[data-doclist] details')]; return gs.map((d) => d.querySelector('summary').textContent + '|' + (d.open ? 'open' : 'closed') + '|' + d.querySelectorAll('.row').length); })()");
  check('documents: a search opens the groups that match', found.length >= 2 && found.every((f) => f.split('|')[1] === 'open' && +f.split('|')[2] > 0), found);
  const arAfter = await ev("(() => { const a = document.querySelector('.doc-side a.row[href=\"#guide-writing\"] .row-main'); return a && { text: a.textContent, dir: a.getAttribute('dir') }; })()");
  check('documents: Arabic title keeps dir auto after the list is redrawn', arAfter && arAfter.text === 'دليل الكتابة' && arAfter.dir === 'auto', arAfter);
  await go('documents.html', { hash: '#guide-script-overview' });
  const mermaidOk = await waitFor("!!document.querySelector('.doc-body .mermaid p')");
  const doc = await ev("({ meta: [...document.querySelectorAll('.doc-meta')].map((p) => p.textContent), text: document.querySelector('.reader').textContent, source: (document.querySelector('.mermaid code') || {}).textContent || '', line: (document.querySelector('.mermaid p') || {}).textContent || '', svg: !!document.querySelector('.reader svg') })");
  check('documents: a document without a path says only how it was put together', JSON.stringify(doc.meta) === JSON.stringify(['Put together by the script from the project\'s own files.']), doc.meta);
  check('documents: missing mermaid shows the source and the quiet line, no error', mermaidOk && doc.source.includes('graph TD') && doc.source.includes('Read record') && doc.line === 'The diagram program is not loaded yet.' && !doc.svg, doc);
  await go('documents.html', { hash: '#guide-links' });
  const linksOk = await waitFor("document.querySelectorAll('.reader a').length === 3");
  const lk = await ev("(() => { const b = document.querySelector('.reader'); return { links: [...b.querySelectorAll('a')].map((a) => ({ text: a.textContent, href: a.getAttribute('href') })), text: b.textContent, bad: [BOARD.safeUrl('java\\u0001script:alert(1)'), BOARD.safeUrl('file:///etc/passwd'), BOARD.safeUrl('http://evil.example/x')] }; })()");
  check('documents: only https, # and relative markdown links become links', linksOk && lk.links.length === 3 && lk.links.some((l) => l.text === 'good https' && l.href === 'https://example.com/safe') && lk.links.some((l) => l.text === 'good hash' && l.href === '#section') && lk.links.some((l) => l.text === 'good relative' && l.href === 'guide-writing.html') && lk.bad.every((x) => x === null), lk);
  ['bad1', 'bad2', 'bad3', 'bad4', 'bad5', 'bad6', 'bad7', 'bad8', 'bad9', 'bad10'].forEach((l, i) => check('documents: bad markdown link form ' + (i + 1) + ' is plain text', !lk.links.some((x) => x.text === l) && lk.text.includes(l) && !lk.links.some((x) => /^(javascript|file|data):/i.test((x.href || '').trim())), [l, lk.links]));
  await go('documents.html', { hash: '#gone' });
  check('documents: a document link to a gone document says so', (await ev("document.querySelector('.reader').textContent")) === 'This document is no longer on the board.');
  await click('.doc-side a.row[href="#runbook-deploy"]');
  const afterGone = await waitFor("document.querySelector('.reader').textContent.includes('Deploy runbook') && !!document.querySelector('.doc-body')");
  check('documents: the list stays usable after a gone document link', afterGone);
  await go('documents.html', { width: 360 });
  check('documents: no sideways scroll at 360px', await ev("document.documentElement.scrollWidth <= innerWidth"));
  writeMeta(metaBase({ deniedDocs: 0 }));
  await go('documents.html', { query: '?d0' });
  check('documents: denied line hidden when zero', await ev("!document.querySelector('.denied')"));
  writeMeta(metaBase({}));
  await go('documents.html', { query: '?dmiss' });
  check('documents: denied line hidden when missing', await ev("!document.querySelector('.denied')"));
};

const live = async () => {
  const m0 = metaBase({ generated: iso(Date.now() - 60000) });
  writeMeta(m0);
  await send('Page.addScriptToEvaluateOnNewDocument', { source: "(() => { const si = window.setInterval; window.setInterval = function (fn, ms) { if (ms === 60000) { window.__tick = fn; window.__tickMs = ms; return 0; } return si.apply(this, arguments); }; })();" });
  await go('index.html', { height: 320 });
  check('live: a 60 second timer checks meta.js', await ev("typeof window.__tick === 'function' && window.__tickMs === 60000"));
  const keySeen = await ev("localStorage.getItem('board.lastSeen.live-board')");
  check('live: load stores lastSeen under the slug key', !!keySeen && Math.abs(+keySeen - Date.now()) < 10000, keySeen);
  rmSync(join(TMP, 'data', 'meta.js'));
  await ev("window.__marker = 'keep'");
  const gen0 = await ev('BOARD.meta.generated');
  await ev('window.__tick()');
  await sleep(250);
  const failed = await ev("({ marker: window.__marker, gen: BOARD.meta.generated, line: document.querySelectorAll('[data-newdata]').length, seen: localStorage.getItem('board.lastSeen.live-board') })");
  check('live: a failed load changes nothing', failed.marker === 'keep' && failed.gen === gen0 && failed.line === 0 && failed.seen === keySeen, failed);
  writeMeta(m0);
  await sleep(40);
  const seenBefore = +(await ev("localStorage.getItem('board.lastSeen.live-board')"));
  await ev('window.__tick()');
  await waitFor("document.querySelectorAll('script[src*=\"data/meta.js?t=\"]').length > 0");
  await sleep(150);
  const same = await ev("({ marker: window.__marker, line: document.querySelectorAll('[data-newdata]').length, seen: +localStorage.getItem('board.lastSeen.live-board'), scripts: document.querySelectorAll('script[src*=\"data/meta.js?t=\"]').length })");
  check('live: a successful check with the same generated reloads nothing, stores lastSeen, adds a tagged script', same.marker === 'keep' && same.line === 0 && same.scripts >= 1 && same.seen > seenBefore, same);
  const countBefore = await ev("document.querySelectorAll('script[src*=\"data/meta.js?t=\"]').length");
  await ev("(() => { let h = true; Object.defineProperty(document, 'hidden', { configurable: true, get: function () { return h; } }); window.__setHidden = function (v) { h = v; document.dispatchEvent(new Event('visibilitychange')); }; })()");
  const seenHidden = +(await ev("localStorage.getItem('board.lastSeen.live-board')"));
  await sleep(30);
  await ev('window.__tick()');
  await sleep(200);
  const hid = await ev("({ scripts: document.querySelectorAll('script[src*=\"data/meta.js?t=\"]').length, seen: +localStorage.getItem('board.lastSeen.live-board') })");
  check('live: nothing happens while the tab is hidden', hid.scripts === countBefore && hid.seen === seenHidden, [hid, countBefore, seenHidden]);
  await ev('window.__setHidden(false)');
  await waitFor("document.querySelectorAll('script[src*=\"data/meta.js?t=\"]').length === " + (countBefore + 1));
  await sleep(150);
  const vis = await ev("({ marker: window.__marker, scripts: document.querySelectorAll('script[src*=\"data/meta.js?t=\"]').length })");
  check('live: one check when it becomes visible', vis.marker === 'keep' && vis.scripts === countBefore + 1, [vis, countBefore]);
  const m1 = metaBase({ project: 'Harbor Live 2', generated: iso(Date.now() - 30000) });
  writeMeta(m1);
  await ev("window.__reloadMarker = 'old'; document.body.style.minHeight = '3000px'; window.scrollTo(0, 500);");
  const scrolled = await ev('window.scrollY');
  await ev('window.__tick()');
  const reloaded = await waitFor("!window.__reloadMarker && window.BOARD && window.BOARD.meta && window.BOARD.meta.project === 'Harbor Live 2' && document.readyState === 'complete'");
  const scrollOk = await waitFor("Math.abs(window.scrollY - 500) < 3");
  const after = await ev("({ y: window.scrollY, project: BOARD.meta.project, gen: BOARD.meta.generated })");
  check('live: changed data with nothing open reloads, keeps scroll position', scrolled === 500 && reloaded && scrollOk && after.project === 'Harbor Live 2', { scrolled, reloaded, scrollOk, after });
  const m2 = metaBase({ project: 'Harbor Older', generated: iso(Date.now() - 25 * 60000) });
  await go('decisions.html', { hash: '#q-harbor-hours' });
  await ev("window.__marker = 'busy'");
  writeMeta(m2);
  await ev('window.__tick()');
  const lineOk = await waitFor("!!document.querySelector('[data-newdata]')");
  await sleep(120);
  const busy = await ev("(() => { const line = document.querySelector('[data-newdata]'), fresh = document.querySelector('[data-fresh]'); return { marker: window.__marker, n: document.querySelectorAll('[data-newdata]').length, text: line && line.textContent, btn: line && line.querySelector('button') && line.querySelector('button').textContent, inHead: !!(line && line.closest('header')), hidden: fresh.hidden, warn: fresh.textContent, gen: BOARD.meta.generated }; })()");
  check('live: changed data with an open item shows one quiet line under the header', lineOk && busy.marker === 'busy' && busy.n === 1 && busy.inHead && busy.btn === 'Show it' && busy.text === 'New data from ' + hhmm(Date.parse(m2.generated)) + '. Show it', busy);
  check('age: header warning uses the newest loaded meta', !busy.hidden && busy.warn === 'Not updated for 25 min. The refresh may have stopped.', [busy.hidden, busy.warn]);
  await ev("document.querySelector('[data-newdata] button').click()");
  const shown = await waitFor("!window.__marker && window.BOARD && window.BOARD.meta && window.BOARD.meta.generated === " + JSON.stringify(m2.generated) + " && document.readyState === 'complete'");
  const hash = await ev('location.hash');
  check('live: Show it reloads and keeps the hash', shown && hash === '#q-harbor-hours', { shown, hash });
  const m3 = metaBase({ generated: iso(Date.now() - 30000) });
  writeMeta(m3);
  await go('documents.html');
  await ev("(() => { const b = document.querySelector('[data-search]'); b.value = 'harbor'; b.dispatchEvent(new Event('input')); window.__marker = 'search'; })()");
  const m4 = metaBase({ generated: iso(Date.now() - 20000) });
  writeMeta(m4);
  await ev('window.__tick()');
  const searchOk = await waitFor("!!document.querySelector('[data-newdata]')");
  await sleep(100);
  const search = await ev("({ marker: window.__marker, text: document.querySelector('[data-newdata]').textContent })");
  check('live: typed text in a search field shows the line instead of reloading', searchOk && search.marker === 'search' && search.text === 'New data from ' + hhmm(Date.parse(m4.generated)) + '. Show it', search);
  const m5 = metaBase({ generated: iso(Date.now() - 10000) });
  writeMeta(m5);
  await go('index.html');
  await ev("(() => { const e = document.querySelector('.row-main'); const r = document.createRange(); r.selectNodeContents(e); const s = window.getSelection(); s.removeAllRanges(); s.addRange(r); window.__marker = 'sel'; })()");
  const m6 = metaBase({ generated: iso(Date.now() - 5000) });
  writeMeta(m6);
  await ev('window.__tick()');
  const selOk = await waitFor("!!document.querySelector('[data-newdata]')");
  await sleep(100);
  const sel = await ev("({ marker: window.__marker, text: document.querySelector('[data-newdata]').textContent })");
  check('live: selected text shows the line instead of reloading', selOk && sel.marker === 'sel' && sel.text === 'New data from ' + hhmm(Date.parse(m6.generated)) + '. Show it', sel);
};

const time = async () => {
  const now = Date.now();
  writeMeta({
    project: 'Age Board', slug: 'age-board', snapshot: false, generated: iso(now - 23 * 60000),
    recordAt: iso(now - 60 * 60000), recordBehind: { since: iso(now - 120 * 60000), what: 'two questions are not filed yet' },
    sources: [{ name: 'GitHub', at: iso(now - 5 * 60000), ok: false, note: 'rate limit' }, { name: 'Git', at: iso(now - 1 * 60000), ok: true, note: '' }], days: []
  });
  await go('index.html');
  const age = await ev("({ fresh: document.querySelector('[data-fresh]').textContent, cls: document.querySelector('[data-fresh]').className, facts: document.querySelector('[data-facts]').textContent, src: document.querySelector('[data-sources]').textContent, risks: [...document.querySelectorAll('[data-risks] .row-main')].map((x) => x.textContent), count: document.querySelector('[data-risks] .count').textContent })");
  check('age: header warning after 10 minutes', age.cls.includes('warn') && age.fresh === 'Not updated for 23 min. The refresh may have stopped.', age);
  const expectedFacts = 'Facts from ' + hhmm(now - 23 * 60000) + ' (23 min ago). Record from ' + hhmm(now - 60 * 60000) + '. The record is behind: two questions are not filed yet.';
  check('age: footer facts with age, record time and record behind', age.facts === expectedFacts, [age.facts, expectedFacts]);
  check('age: missing source footer line', age.src.includes('Not read: GitHub. See Risks and doubts.'), age.src);
  check('age: record behind in risks', age.risks.includes('The record is behind: two questions are not filed yet') && age.count === '3', age);
  writeMeta({ project: 'Age Board', slug: 'age-board', snapshot: false, generated: iso(Date.now() - 2 * 60000), recordAt: null, recordBehind: null, sources: [], days: [] });
  await go('index.html', { query: '?young' });
  check('age: under 10 minutes has no warning', await ev("document.querySelector('[data-fresh]').hidden"));
  const baseNow = Date.now();
  writeMeta({ project: 'Visit Board', slug: 'visit-board', snapshot: false, generated: iso(baseNow - 60000), recordAt: iso(baseNow - 120000), recordBehind: null, sources: [], days: [] });
  const changes = [
    { at: iso(baseNow - 10 * 60000), kind: 'step', part: null, text: 'Newest change', label: null, url: null },
    { at: iso(baseNow - 2 * 3600000), kind: 'fixed', part: null, text: 'Earlier change', label: null, url: null },
    { at: iso(baseNow - 5 * 3600000), kind: 'decided', part: null, text: 'Older change', label: null, url: null },
    { at: iso(baseNow - 30 * 3600000), kind: 'started', part: null, text: 'Yesterday change', label: null, url: null }
  ];
  writeBoard('changes', 'window.BOARD.changes = ' + JSON.stringify(changes) + '; window.BOARD.smaller = ' + JSON.stringify({ count: 0, since: iso(baseNow), text: '' }) + ';');
  await go('index.html', { query: '?v1' });
  const first = await ev("(() => { const s = document.querySelector('[data-changes] summary'); return { label: s.firstChild.nodeValue, count: s.querySelector('.count').textContent, texts: [...document.querySelectorAll('[data-changes] .row-main')].map((x) => x.textContent), keys: Object.keys(localStorage), last: localStorage.getItem('board.lastSeen.visit-board'), start: localStorage.getItem('board.visitStart.visit-board'), old: localStorage.getItem('board.lastVisit') }; })()");
  check('visit: first time counts the last 24 hours', first.label === 'Changed in the last 24 hours' && first.count === '3' && first.texts.join() === 'Newest change,Earlier change,Older change', first);
  check('visit: stores lastSeen and visitStart under keys carrying the slug', !!first.last && !!first.start && first.old === null && first.keys.filter((k) => /lastSeen|visitStart|lastVisit/.test(k)).every((k) => k.includes('visit-board') || k.includes('age-board')), first);
  writeMeta({ project: 'Visit Board', slug: 'visit-board', snapshot: true, generated: iso(baseNow - 5 * 60000), recordAt: null, recordBehind: null, sources: [], days: [] });
  await go('index.html', { query: '?v2' });
  const snap = await ev("(() => { const s = document.querySelector('[data-changes] summary'); return { label: s.firstChild.nodeValue, count: s.querySelector('.count').textContent }; })()");
  check('visit: a snapshot always counts the last 24 hours before generated', snap.label === 'Changed in the last 24 hours' && snap.count === '3', snap);
  writeMeta({ project: 'Visit Board', slug: 'visit-board', snapshot: false, generated: iso(Date.now() - 60000), recordAt: null, recordBehind: null, sources: [], days: [] });
  const oldSeen = baseNow - 40 * 60000;
  await ev("(() => { localStorage.setItem('board.lastSeen.visit-board', " + JSON.stringify(String(oldSeen)) + "); localStorage.setItem('board.visitStart.visit-board', " + JSON.stringify(String(baseNow - 3 * 3600000)) + "); })()");
  await go('index.html', { query: '?v3' });
  const nv = await ev("(() => { const s = document.querySelector('[data-changes] summary'); return { label: s.firstChild.nodeValue, count: s.querySelector('.count').textContent, texts: [...document.querySelectorAll('[data-changes] .row-main')].map((x) => x.textContent), seen: +localStorage.getItem('board.lastSeen.visit-board'), start: localStorage.getItem('board.visitStart.visit-board') }; })()");
  check('visit: after more than 30 minutes a new visit starts at the old lastSeen', nv.label === 'Changed since your last visit' && nv.count === '1' && nv.texts.join() === 'Newest change' && nv.start === String(oldSeen) && nv.seen > oldSeen, nv);
  const seenAfter = nv.seen;
  await sleep(30);
  await go('index.html', { query: '?v4' });
  const same = await ev("(() => { const s = document.querySelector('[data-changes] summary'); return { label: s.firstChild.nodeValue, count: s.querySelector('.count').textContent, seen: +localStorage.getItem('board.lastSeen.visit-board'), start: localStorage.getItem('board.visitStart.visit-board') }; })()");
  check('visit: a reload inside 30 minutes keeps visitStart', same.label === 'Changed since your last visit' && same.count === '1' && same.start === String(oldSeen) && same.seen > seenAfter, same);
  const srcNow = Date.now();
  writeMeta({
    project: 'Source Board', slug: 'source-board', snapshot: true, generated: iso(srcNow - 60000), recordAt: null, recordBehind: null, days: [],
    sources: [
      { name: 'github', at: iso(srcNow - 5 * 60000), ok: false, note: 'rate limit', missing: true },
      { name: 'testlogs', at: iso(srcNow - 4 * 60000), ok: false, note: 'not allowed', missing: true },
      { name: 'lists', at: iso(srcNow - 3 * 60000), ok: false, note: 'no facts', missing: true },
      { name: 'reports', at: iso(srcNow - 2 * 60000), ok: false, note: 'no facts', missing: false },
      { name: 'git', at: iso(srcNow - 60000), ok: true, note: '', missing: false }
    ]
  });
  const seenPages = [];
  for (const page of ['index.html', 'decisions.html', 'roadmap.html', 'documents.html']) {
    await go(page, { query: '?src-' + page });
    const foot = await ev("(() => { const b = document.querySelector('[data-sources]'), a = b && b.querySelector('a'); return { hidden: b.hidden, text: b.textContent, href: a && a.getAttribute('href') }; })()");
    seenPages.push(page + '|' + foot.hidden + '|' + foot.text + '|' + foot.href);
  }
  check('sources: every page footer names friendly missing sources, not missing:false, links to risks',
    seenPages.length === 4 && seenPages.every((x) => x.endsWith('|false|Not read: GitHub, test logs, checklists. See Risks and doubts.|index.html#risks')), seenPages);
  await go('decisions.html', { query: '?src-click' });
  await ev("document.querySelector('[data-sources] a').click()");
  const riskOpen = await waitFor("location.pathname.endsWith('/index.html') && location.hash === '#risks' && document.querySelector('[data-risks]').open === true", 5000);
  check('sources: footer link opens Risks and doubts on Home', riskOpen);
  const rowCss = await ev("(() => { const q = (sel) => { const e = document.querySelector(sel); if (!e) return null; const s = getComputedStyle(e); return { ws: s.whiteSpace, ov: s.overflow, to: s.textOverflow }; }; return { needs: q('[data-needs] .row-sub'), now: q('[data-now] .row-sub') }; })()");
  check('home rows: advice and detail line is one line cut by CSS ellipsis',
    rowCss.needs && rowCss.needs.ws === 'nowrap' && rowCss.needs.ov === 'hidden' && rowCss.needs.to === 'ellipsis'
    && rowCss.now && rowCss.now.ws === 'nowrap' && rowCss.now.ov === 'hidden' && rowCss.now.to === 'ellipsis', rowCss);
  const manyMeta = { project: 'Many Changes', slug: 'many-changes', snapshot: true, generated: iso(srcNow - 60000), recordAt: null, recordBehind: null, sources: [], days: [] };
  writeMeta(manyMeta);
  const many = [];
  for (let i = 0; i < 47; i++) many.push({ at: iso(srcNow - 60000 - (i + 1) * 60000), kind: 'step', part: null, text: 'Change ' + i, label: null, url: null });
  writeBoard('changes', 'window.BOARD.changes = ' + JSON.stringify(many) + '; window.BOARD.smaller = ' + JSON.stringify({ count: 0, since: iso(srcNow), text: '' }) + ';');
  await go('index.html', { query: '?many' });
  const capped = await ev("(() => { const b = document.querySelector('[data-changes]'), btn = b.querySelector('.more button'); return { count: b.querySelector('.count').textContent, rows: b.querySelectorAll('.rows .row').length, btn: btn && btn.textContent, tag: btn && btn.tagName }; })()");
  check('changed: 12 rows then a button with the rest', capped.count === '47' && capped.rows === 12 && capped.btn === 'and 35 more' && capped.tag === 'BUTTON', capped);
  await ev("document.querySelector('[data-changes] .more button').click()");
  const allRows = await ev("(() => { const b = document.querySelector('[data-changes]'); return { rows: b.querySelectorAll('.rows .row').length, btn: !!b.querySelector('.more button') }; })()");
  check('changed: the button shows all rows and goes away', allRows.rows === 47 && !allRows.btn, allRows);
};

const days = async () => {
  const dayDir = join(TMP, 'days', '2026-12-26', 'data');
  mkdirSync(dayDir, { recursive: true });
  for (const name of readdirSync(join(TMP, 'data'))) cpSync(join(TMP, 'data', name), join(dayDir, name), { recursive: true });
  rmSync(join(dayDir, 'docs'), { recursive: true, force: true });
  const baseMeta = { project: 'Harbor Board', slug: 'harbor-board', snapshot: true, generated: '2026-12-27T02:15:00+02:00', recordAt: '2026-12-27T01:40:00+02:00', recordBehind: { since: '2026-12-26T18:00:00+02:00', what: 'two questions are not filed yet' }, sources: [{ name: 'GitHub', at: '2026-12-27T02:10:00+02:00', ok: false, note: 'rate limit' }], days: ['2026-12-26', '../../evil', '2026-12-25'] };
  writeMeta(baseMeta);
  const dayMeta = { project: 'Old Harbor', slug: 'harbor-board', snapshot: true, generated: '2026-12-26T23:50:00+02:00', recordAt: '2026-12-26T23:10:00+02:00', recordBehind: null, sources: [], days: ['2026-12-26', '2026-12-25'] };
  writeFileSync(join(dayDir, 'meta.js'), head + 'window.BOARD.meta = ' + JSON.stringify(dayMeta) + ';\n');
  writeFileSync(join(dayDir, 'waiting.js'), head + 'window.BOARD.waiting = ' + JSON.stringify([{ id: 'q-day', kind: 'decision', ask: 'A day question', explain: 'This question only exists in the day copy of the harbor data.', terms: {}, options: [{ id: 'A', do: 'Yes', gain: 'A gain', cost: 'A cost' }, { id: 'B', do: 'No', gain: 'A gain', cost: 'A cost' }], steps: [], pick: 'A', because: 'A short reason.', adviceFrom: null, undo: 'easy', blocks: [], about: [], asked: '2026-12-26T10:00:00+02:00', source: null, full: true, missing: [], old: false, maybeAnswered: null }]) + ';\n');
  await go('index.html');
  const pick = await ev("(() => { const s = document.querySelector('[data-days] select'); return { label: document.querySelector('[data-days] .lab').textContent, opts: [...s.options].map((o) => o.value) }; })()");
  check('days: footer select lists only valid YYYY-MM-DD days', pick.label === 'Look at another day' && JSON.stringify(pick.opts) === '["","2026-12-26","2026-12-25"]', pick);
  await ev("(() => { const s = document.querySelector('[data-days] select'); s.value = '2026-12-26'; s.dispatchEvent(new Event('change')); })()");
  const nav = await waitFor("location.search === '?day=2026-12-26' && window.BOARD && window.BOARD.meta && window.BOARD.meta.project === 'Old Harbor' && document.readyState === 'complete' && document.querySelector('[data-facts]').textContent");
  const day = await ev("(() => { const fresh = document.querySelector('[data-fresh]'), back = fresh.querySelector('a'); return { search: location.search, project: document.querySelector('[data-project]').textContent, fresh: fresh.textContent, href: back && back.getAttribute('href'), big: document.querySelector('.big').textContent, needRows: document.querySelectorAll('[data-needs] .row').length }; })()");
  check('days: choosing a day opens the same page with ?day= and loads day data', nav && day.project === 'Old Harbor' && day.needRows === 1 && day.big.includes('1 thing needs you.'), day);
  check('days: header says this is the day with a Back to today link', day.fresh === 'This is 2026-12-26, the last state of that day. Back to today' && day.href === 'index.html', day);
  await go('documents.html', { query: '?day=2026-12-26', hash: '#guide-script-overview' });
  const docWait = await waitFor("!!document.querySelector('.doc-body .mermaid p')");
  const dayDoc = await ev("({ fresh: document.querySelector('[data-fresh]').textContent, text: document.querySelector('.reader').textContent, source: (document.querySelector('.mermaid code') || {}).textContent || '', line: (document.querySelector('.mermaid p') || {}).textContent || '' })");
  check('days: document bodies still load from data/docs outside the day folder', docWait && dayDoc.fresh.startsWith('This is 2026-12-26, the last state of that day.') && dayDoc.source.includes('graph TD') && dayDoc.line === 'The diagram program is not loaded yet.', dayDoc);
  await go('index.html', { query: '?day=../../evil' });
  const bad1 = await ev("({ search: location.search, fresh: document.querySelector('[data-fresh]').textContent, project: document.querySelector('[data-project]').textContent, days: !!document.querySelector('[data-days] select') })");
  check('days: an invalid day with path parts is ignored', bad1.fresh.startsWith('Sample: a snapshot') && !bad1.fresh.includes('This is') && bad1.project === 'Harbor Board', bad1);
  await go('index.html', { query: '?day=2026-1-2' });
  check('days: a day not matching YYYY-MM-DD is ignored', await ev("document.querySelector('[data-fresh]').textContent.startsWith('Sample: a snapshot')"));
};

const projectlist = async () => {
  const now = Date.now();
  writeFileSync(join(TMP, 'projects.js'), 'window.BOARD_PROJECTS = ' + JSON.stringify([
    { slug: 'harbor-board', name: 'Harbor Board', waiting: 3, building: 2, generated: iso(now - 2 * 60000), ok: true },
    { slug: 'river-desk', name: 'River Desk', waiting: 1, building: 1, generated: iso(now - 3 * 3600000), ok: false },
    { slug: 'quiet-dock', name: 'Quiet Dock', waiting: 0, building: 0, generated: null, ok: true }
  ]) + ';\n');
  await go('list.html');
  await waitFor("document.querySelectorAll('[data-projects] .row').length === 3", 5000);
  const g = await ev("(() => { const rows = [...document.querySelectorAll('[data-projects] .row')]; return { n: rows.length, rows: rows.map((r) => ({ main: r.querySelector('.row-main').textContent, sub: r.querySelector('.row-sub').textContent, href: r.getAttribute('href'), tag: r.tagName })), bg: getComputedStyle(document.body).backgroundColor, font: getComputedStyle(document.body).fontFamily, head: !!document.querySelector('.head'), toggle: !!document.querySelector('[data-theme-toggle]') }; })()");
  check('project list: one row per project with name, waiting phrase and age', g.n === 3 && g.rows[0].main === 'Harbor Board' && g.rows[0].sub.includes('3 things need you') && g.rows[0].sub.includes('min ago') && g.rows[1].sub.includes('1 thing needs you') && g.rows[1].sub.includes('3 h ago') && g.rows[2].sub.includes('Nothing needs you') && g.rows[2].sub.includes('no facts time'), g);
  check('project list: links to each project home, same look and theme toggle', g.rows[0].tag === 'A' && g.rows[0].href === 'harbor-board/index.html' && g.rows[1].href === 'river-desk/index.html' && g.bg !== 'rgba(0, 0, 0, 0)' && /Readex Pro/.test(g.font) && g.head && g.toggle, g);
  await click('[data-theme-toggle]');
  check('project list: theme toggle works', await ev("document.documentElement.getAttribute('data-theme') === 'dark' || (matchMedia('(prefers-color-scheme: dark)').matches && document.documentElement.getAttribute('data-theme') === 'light')"));
};

const variants = async () => {
  const empty = ['waiting', 'guesses', 'carrying', 'decided', 'lanes', 'parts', 'architecture', 'now', 'changes', 'risks', 'lists', 'tests', 'docs', 'notes'];
  for (const k of empty) writeBoard(k, 'window.BOARD.' + k + ' = [];');
  writeBoard('meta', 'window.BOARD.meta = { project: "Empty", snapshot: true, generated: "2026-12-27T02:15:00+02:00", recordAt: null, sources: [] };');
  await go('index.html');
  const homeText = await ev("document.querySelector('main').textContent");
  check('empty: home says so in plain sentences', homeText.includes('Nothing needs you.') && homeText.includes('Nothing is being built.') && homeText.includes('Nothing is happening right now.') && homeText.includes('The core line has no stations yet.'), homeText);
  check('empty: no day select when days is absent', await ev("!document.querySelector('[data-days] select')"));
  await go('decisions.html');
  check('empty: decisions', (await ev("document.querySelector('[data-waiting]').textContent")).startsWith('Nothing needs you.') && await ev("document.querySelector('[data-open-all]').hidden"));
  await go('roadmap.html');
  check('empty: roadmap and no list groups', (await ev("document.querySelector('[data-map]').textContent")) === 'No parts are recorded yet.' && await ev("document.querySelectorAll('[data-extras] details').length === 0"));
  await go('documents.html');
  check('empty: documents', (await ev("document.querySelector('[data-doclist]').textContent")).startsWith('No documents yet.') && (await ev("document.querySelector('.reader').textContent")) === 'Choose a document to read.');
  writeBoard('waiting', 'window.BOARD.waiting = ' + JSON.stringify([{ id: 'l1', ask: 'Wait one', later: true }, { id: 'l2', ask: 'Wait two', later: true }, { id: 'l3', ask: 'Wait three', later: true }]) + ';');
  await go('index.html', { query: '?later' });
  const lh = await ev("(() => { const b = document.querySelector('.big'), a = [...b.querySelectorAll('a')].find((x) => x.textContent === '3 can wait'), n = document.querySelector('[data-needs]'); return { big: b.textContent, link: a && a.textContent, href: a && a.getAttribute('href'), cls: a && a.className, color: a && getComputedStyle(a).color, quiet: getComputedStyle(n.querySelector('.empty')).color, rows: n.querySelectorAll('.row').length, text: n.textContent }; })()");
  check('later: Home says nothing needs you now and adds one quiet link 3 can wait', lh.big.startsWith('Nothing needs you now. 3 can wait.') && lh.link === '3 can wait' && lh.href === 'decisions.html#can-wait' && lh.cls.includes('quiet') && lh.rows === 0 && lh.text === 'Nothing needs you now.' && lh.color === lh.quiet, lh);
  writeBoard('docs', 'window.BOARD.docs = [{ id: "../evil", title: "<img src=x onerror=alert(1)>", purpose: "guide", line: "x", path: "p", ref: null, updated: null, risky: false }, { id: "gone", title: "Missing file", purpose: "runbook", line: "x", path: "p", ref: "main", updated: null, risky: false }];');
  await go('documents.html', { query: '?again', hash: '#gone' });
  check('untrusted: markup in a title is text, a missing document file says so', await ev("!document.querySelector('.doc-side img') && [...document.querySelectorAll('.doc-side .row-main')].some((e) => e.textContent === '<img src=x onerror=alert(1)>') && document.querySelector('.doc-body .miss').textContent.includes('could not be loaded')"));
  await go('documents.html', { query: '?evil', hash: '#../evil' });
  check('untrusted: an id that is not a plain name opens nothing', (await ev("document.querySelector('.reader').textContent")).startsWith('No document found for'));
  writeBoard('parts', 'window.BOARD.parts = [{ id: "<b>x</b>", name: "<b>Bold</b> part", lane: "core", after: [], state: "released", bug: null }];');
  writeBoard('lanes', 'window.BOARD.lanes = [{ id: "core", name: "Main line", serial: true }];');
  await go('roadmap.html', { query: '?untrusted' });
  check('untrusted: a part name with markup is text', await ev("!document.querySelector('[data-map] b') && document.querySelector('[data-map] .st-name').textContent === '<b>Bold</b> part'"));
  await go('roadmap.html', { query: '?nope', hash: '#nope' });
  check('untrusted: an unknown part hash says so', (await ev("document.querySelector('[data-map]').textContent")).startsWith('No part found for “nope”.'));
  rmSync(join(TMP, 'data', 'lanes.js'));
  await go('roadmap.html', { query: '?nolanes' });
  check('untrusted: without a lane list the parts are still shown', await ev("document.querySelector('[data-missing]').textContent.includes('Missing: data/lanes.js') && document.querySelector('[data-map] .st-name').textContent === '<b>Bold</b> part'"));
};

const architecture = async () => {
  const menu = [];
  for (const page of ['index.html', 'decisions.html', 'roadmap.html', 'architecture.html', 'documents.html']) {
    await go(page, { query: '?menu' });
    menu.push(await ev("(() => { const links = [...document.querySelectorAll('.nav a')]; const cur = links.find((a) => a.getAttribute('aria-current') === 'page'); return { words: links.map((a) => a.textContent), cur: cur && cur.textContent }; })()"));
  }
  check('architecture: the menu has five entries on every page, the right one current',
    menu.length === 5 && menu.every((m) => m.words.length === 5 && JSON.stringify(m.words) === '["Home","Decisions","Roadmap","Architecture","Documents"]')
    && menu.map((m) => m.cur).join() === 'Home,Decisions,Roadmap,Architecture,Documents', menu);
  await go('architecture.html');
  const g = await ev("(() => { const lead = document.querySelector('[data-lead]').textContent; const heads = [...document.querySelectorAll('[data-layers] > h2')].map((h) => h.textContent); const comps = [...document.querySelectorAll('.comp')].map((b) => { const s = getComputedStyle(b), name = b.querySelector('.comp-name'); return { id: b.getAttribute('data-comp'), name: name.textContent, dir: name.getAttribute('dir'), sub: b.querySelector('.comp-sub').textContent, bad: (b.querySelector('.comp-sub .bad') || {}).textContent, bar: !!b.querySelector('.bar'), fill: b.querySelector('.bar i') && b.querySelector('.bar i').style.width, exp: b.getAttribute('aria-expanded'), ctl: b.getAttribute('aria-controls'), h: b.getBoundingClientRect().height }; }); return { lead, heads, comps, loose: document.querySelector('[data-loose]').textContent, looseHidden: document.querySelector('[data-loose]').hidden }; })()");
  check('architecture: the lead counts every part in a component once, rounded down',
    g.lead === '13 of 17 steps of the first version are merged: 76%.', g.lead);
  check('architecture: two layers with their names', JSON.stringify(g.heads) === '["What people use","What it runs on"]', g.heads);
  const byId = {};
  for (const c of g.comps) byId[c.id] = c;
  check('architecture: a component with a percent only', byId['intake-desk'] && byId['intake-desk'].sub === '100% · 4 of 4 steps' && byId['intake-desk'].bar && byId['intake-desk'].fill === '100%' && byId['intake-desk'].exp === 'false', byId['intake-desk']);
  check('architecture: a component in use with a percent', byId['renewal-line'] && byId['renewal-line'].sub === 'in use · 80% · 4 of 5 steps' && byId['renewal-line'].bar, byId['renewal-line']);
  check('architecture: a component in use without counted steps says only in use', byId['phone-comp'] && byId['phone-comp'].sub === 'in use' && !byId['phone-comp'].bar, byId['phone-comp']);
  check('architecture: a component without counted steps says no steps yet', byId['fines-paper'] && byId['fines-paper'].sub === 'no steps yet' && !byId['fines-paper'].bar, byId['fines-paper']);
  check('architecture: a component of a broken part says has a bug in red',
    byId['harbor-archive'] && byId['harbor-archive'].sub.startsWith('75% · 3 of 4 steps · ') && byId['harbor-archive'].bad === 'has a bug', byId['harbor-archive']);
  check('architecture: components are at least 44px high and carry aria-controls', g.comps.every((c) => c.h >= 44 && c.ctl === 'arch-' + c.id), g.comps.map((c) => [c.id, c.h]));
  check('architecture: parts that are in no component are one quiet line below', !g.looseHidden && g.loose.startsWith('Not counted here: ') && g.loose.includes('Monthly report') && !g.loose.includes('Members') && g.loose.endsWith('.'), g.loose);
  const zero = await ev("(() => { const b = document.querySelector('[data-comp=\"members-comp\"]'), f = b.querySelector('.bar i'); return { sub: b.querySelector('.comp-sub').textContent, style: f.style.width, width: getComputedStyle(f).width, barBg: getComputedStyle(b.querySelector('.bar')).backgroundColor }; })()");
  check('architecture: a component at 0 percent has an empty bar', zero.sub === '0% · 0 of 2 steps' && zero.style === '0%' && parseFloat(zero.width) === 0, zero);
  const ar = byId['fines-paper'];
  check('architecture: an Arabic component name keeps its full text and dir auto', ar && ar.name === 'ورق الغرامات' && ar.dir === 'auto', ar);
  await click('[data-comp="harbor-archive"]');
  const open = await ev("(() => { const b = document.querySelector('[data-comp=\"harbor-archive\"]'), p = document.getElementById('arch-harbor-archive'), grid = p.closest('.comp-panels').previousElementSibling; return { exp: b.getAttribute('aria-expanded'), hidden: p.hidden, cls: p.className, wide: p.getBoundingClientRect().width >= grid.getBoundingClientRect().width, what: p.textContent.includes('The archive of the harbor.'), links: [...p.querySelectorAll('h3 a')].map((a) => a.getAttribute('href')), states: [...p.querySelectorAll('.st-state')].map((x) => x.textContent), words: [...p.querySelectorAll('.steps .step-state')].map((x) => x.textContent) }; })()");
  check('architecture: a click opens one full width panel below the grid of the layer',
    open.exp === 'true' && !open.hidden && open.cls.includes('unfold') && open.wide && open.what, open);
  check('architecture: the panel names the parts with a link to the roadmap and their state words',
    JSON.stringify(open.links) === '["roadmap.html#archive","roadmap.html#covers"]' && JSON.stringify(open.states) === '["live, switched off","broken"]', open);
  check('architecture: the word at the end of a step says ticket still open for a done step with an open ticket',
    JSON.stringify(open.words) === '["done","done","done","ticket still open"]', open.words);
  await click('[data-comp="desk-comp"]');
  const other = await ev("(() => { const old = document.getElementById('arch-harbor-archive'), p = document.getElementById('arch-desk-comp'); return { oldHidden: old.hidden, oldExp: document.querySelector('[data-comp=\"harbor-archive\"]').getAttribute('aria-expanded'), exp: document.querySelector('[data-comp=\"desk-comp\"]').getAttribute('aria-expanded'), words: [...p.querySelectorAll('.steps .step-state')].map((x) => x.textContent) }; })()");
  check('architecture: another component of the layer closes the first panel', other.oldHidden && other.oldExp === 'false' && other.exp === 'true', other);
  check('architecture: a step that only plans says planning, not counted',
    other.words.includes('planning, not counted') && other.words.includes('done'), other.words);
  await click('[data-comp="desk-comp"]');
  check('architecture: a second click closes the panel', await ev("document.getElementById('arch-desk-comp').hidden && document.querySelector('[data-comp=\"desk-comp\"]').getAttribute('aria-expanded') === 'false'"));
  await click('[data-comp="renewal-line"]');
  await ev("document.querySelector('[data-comp=\"renewal-line\"]').focus()");
  await ev("document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))");
  const esc = await ev("(() => { return { hidden: document.getElementById('arch-renewal-line').hidden, focus: document.activeElement.getAttribute('data-comp') }; })()");
  check('architecture: Escape closes the panel and gives the focus back', esc.hidden && esc.focus === 'renewal-line', esc);
  await go('architecture.html', { hash: '#harbor-archive' });
  const hashed = await ev("(() => { const b = document.querySelector('[data-comp=\"harbor-archive\"]'), p = document.getElementById('arch-harbor-archive'), r = b.getBoundingClientRect(); return { hash: location.hash, exp: b.getAttribute('aria-expanded'), hidden: p.hidden, focus: document.activeElement.getAttribute('data-comp'), seen: r.top >= 0 && r.top < innerHeight }; })()");
  check('architecture: a hash to a component opens it, scrolls to it and keeps the hash',
    hashed.hash === '#harbor-archive' && hashed.exp === 'true' && !hashed.hidden && hashed.focus === 'harbor-archive' && hashed.seen, hashed);
  const docs = await ev("(() => { document.querySelector('[data-comp=\"intake-desk\"]').click(); const p = document.getElementById('arch-intake-desk'); return { text: p.querySelector('.comp-docs').textContent, href: p.querySelector('.comp-docs a').getAttribute('href') }; })()");
  check('architecture: the documents of a component are links', docs.text === 'Documents: intake.md' && docs.href === 'https://example.com/docs/intake.md', docs);
  await go('roadmap.html', { hash: '#desk-scan' });
  const card = await ev("(() => { const c = document.getElementById('part-card'); return [...c.querySelectorAll('.steps .step-state')].map((x) => x.textContent); })()");
  check('architecture: the card of a part says planning for a step that does not count',
    JSON.stringify(card) === '["done","done","planning"]', card);
  writeBoard('architecture', 'window.BOARD.architecture = [];');
  await go('architecture.html', { query: '?empty' });
  const empty = await ev("(() => { return { lead: document.querySelector('[data-lead]').textContent, kids: document.querySelector('[data-layers]').children.length, comps: document.querySelectorAll('.comp').length, loose: document.querySelector('[data-loose]').hidden }; })()");
  check('architecture: no layers says so and nothing else is shown', empty.lead === 'The components of this project are not described yet.' && empty.kids === 0 && empty.comps === 0 && empty.loose, empty);
  writeBoard('architecture', 'window.BOARD.architecture = ' + JSON.stringify([{ id: 'only', name: 'Only layer', components: [{ id: 'quiet-comp', name: 'Quiet', what: null, inUse: true, done: 0, total: 0, percent: null, parts: ['phone-offline'], docs: [] }] }]) + ';');
  await go('architecture.html', { query: '?nocount' });
  const nocount = await ev("(() => { return { lead: document.querySelector('[data-lead]').textContent, sub: document.querySelector('.comp-sub').textContent }; })()");
  check('architecture: no counted step says so in the lead and in use on the component',
    nocount.lead === 'No step is counted yet.' && nocount.sub === 'in use', nocount);
  writeBoard('architecture', 'window.BOARD.architecture = ' + JSON.stringify([{ id: 'wide', name: 'Wide', components: [{ id: 'c1', name: 'One', what: null, inUse: false, done: 1, total: 1, percent: 100, parts: ['intake'], docs: [] }] }]) + ';');
  await go('architecture.html', { width: 360, query: '?narrow' });
  check('architecture: no sideways scroll at 360px', await ev("document.documentElement.scrollWidth <= innerWidth"));
  for (const width of [360, 390]) {
    for (const page of ['architecture.html', 'index.html']) {
      await go(page, { width, query: '?menu-' + width });
      const line = await ev("(() => { const links = [...document.querySelectorAll('.nav a')]; const tops = [...new Set(links.map((a) => Math.round(a.getBoundingClientRect().top)))]; return { n: links.length, one: tops.length === 1, over: document.documentElement.scrollWidth > innerWidth, size: getComputedStyle(links[1]).fontSize, h: Math.min(...links.map((a) => a.getBoundingClientRect().height)), first: links[0].getBoundingClientRect().left, edge: document.querySelector('main h1').getBoundingClientRect().left }; })()");
      check('menu: five entries in one line at ' + width + 'px on ' + page,
        line.n === 5 && line.one && !line.over && parseFloat(line.size) >= 13 && line.h >= 44 && Math.abs(line.first - line.edge) < 1, line);
    }
  }
};

const PARTS = { home, decisions, roadmap, architecture, documents, live, time, days, projectlist, variants };

async function main() {
  if (!existsSync(PAGE) || !existsSync(DATA)) { console.log('FAIL page folder or data folder not found: ' + PAGE + ' ' + DATA); process.exit(1); }
  const bin = findChromium();
  if (!bin) { console.log('FAIL Chromium not found'); process.exit(1); }
  if (!want.length) {
    const root = mkdtempSync(join(tmpdir(), 'board-check-'));
    const runs = Object.keys(PARTS).map((p) => new Promise((done) => {
      const child = spawn(process.execPath, [SELF, PAGE, DATA, p], { stdio: ['ignore', 'inherit', 'inherit'], env: Object.assign({}, process.env, { BOARD_CHECK_ROOT: root, CHROMIUM: bin }) });
      const timer = setTimeout(() => { try { child.kill('SIGKILL'); } catch (e) { /* gone */ } }, 55000);
      child.on('exit', (code) => { clearTimeout(timer); done(code || 0); });
    }));
    let bad = 0;
    try { bad = (await Promise.all(runs)).some((c) => c) ? 1 : 0; } finally { rmSync(root, { recursive: true, force: true }); }
    process.exit(bad);
  }
  const part = want[0];
  if (!PARTS[part]) { console.log('FAIL unknown part ' + part); process.exit(1); }
  TMP = mkdtempSync(process.env.BOARD_CHECK_ROOT ? join(process.env.BOARD_CHECK_ROOT, part + '-') : join(tmpdir(), 'board-check-'));
  let proc = null, ws = null, code = 1;
  try {
    for (const name of readdirSync(PAGE)) cpSync(join(PAGE, name), join(TMP, name), { recursive: true });
    mkdirSync(join(TMP, 'data'), { recursive: true });
    for (const name of readdirSync(DATA)) cpSync(join(DATA, name), join(TMP, 'data', name), { recursive: true });
    const profile = join(TMP, '.profile');
    mkdirSync(profile, { recursive: true });
    proc = spawn(bin, ['--headless', '--no-sandbox', '--allow-file-access-from-files', '--disable-gpu', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--window-size=1280,900', 'about:blank'], { stdio: 'ignore', detached: true });
    let port = null;
    for (let i = 0; i < 120 && !port; i++) {
      try { port = +readFileSync(join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0] || null; } catch (e) { /* not up yet */ }
      if (!port) await sleep(50);
    }
    if (!port) throw new Error('the browser did not start');
    let target = null;
    for (let i = 0; i < 120 && !target; i++) {
      try { target = (await (await fetch('http://127.0.0.1:' + port + '/json/list')).json()).find((t) => t.type === 'page'); } catch (e) { /* not up yet */ }
      if (!target) await sleep(50);
    }
    if (!target) throw new Error('no page target');
    ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
    let seq = 0; const pending = new Map();
    ws.onmessage = (m) => {
      const msg = JSON.parse(m.data);
      if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
      else if (msg.method === 'Runtime.exceptionThrown') errors.push(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text);
      else if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') errors.push(msg.params.args.map((a) => a.value || a.description).join(' '));
    };
    send = (method, params = {}) => new Promise((res) => { const id = ++seq; pending.set(id, res); ws.send(JSON.stringify({ id, method, params })); });
    await send('Runtime.enable'); await send('Page.enable'); await send('Network.enable');
    await send('Network.setCacheDisabled', { cacheDisabled: true });
    ev = async (expr) => {
      const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
      if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text);
      return r.result?.result?.value;
    };
    click = (sel) => ev('document.querySelector(' + JSON.stringify(sel) + ').click()');
    waitFor = async (expr, ms = 7000) => {
      const end = Date.now() + ms;
      while (Date.now() < end) { try { if (await ev(expr)) return true; } catch (e) { /* navigating */ } await sleep(60); }
      return false;
    };
    go = async (file, opt = {}) => {
      const width = opt.width || 1280, height = opt.height || 900, query = opt.query || '', hash = opt.hash || '', r = opt.root || TMP;
      await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: false });
      const url = 'file://' + join(r, file) + query + hash;
      const wantPath = JSON.stringify(new URL(url).pathname + new URL(url).search);
      await send('Page.navigate', { url });
      const ok = await waitFor('(() => { if (location.pathname + location.search !== ' + wantPath + ') return false; if (!window.BOARD || !window.BOARD.missing) return false; const facts = document.querySelector("[data-facts]"); if (facts && !facts.textContent) return false; const db = document.querySelector(".doc-body"); if (db && db.textContent === "Loading…") return false; const pr = document.querySelector("[data-projects]"); if (pr && !pr.children.length) return false; return true; })()', opt.ms || 7000);
      if (!ok) throw new Error('page did not load: ' + url);
    };
    await PARTS[part]();
    check(part + ': no script errors', errors.length === 0, errors.slice(0, 5));
    code = failures ? 1 : 0;
  } catch (e) {
    check(part + ': the part ran to the end', false, String(e && e.message || e));
    check(part + ': no script errors', errors.length === 0, errors.slice(0, 5));  // said even when a check of this data could not run
    code = 1;
  } finally {
    try { if (ws) ws.close(); } catch (e) { /* closed */ }
    if (proc) { try { process.kill(-proc.pid, 'SIGKILL'); } catch (e) { try { proc.kill('SIGKILL'); } catch (x) { /* gone */ } } }
    await sleep(120);
    try { rmSync(TMP, { recursive: true, force: true }); } catch (e) { /* best effort */ }
  }
  console.log(part + ': ' + (failures ? failures + ' failed' : 'all passed'));
  process.exit(code);
}
main();
