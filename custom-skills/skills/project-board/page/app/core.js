/* Shared by every page: elements, safe links, time, storage, theme, page chrome, data loading, part states. */
window.BOARD = window.BOARD || {};
(function () {
  'use strict';
  var B = window.BOARD;
  var FILES = {
    home: ['meta', 'waiting', 'lanes', 'parts', 'now', 'changes', 'risks'],
    decisions: ['meta', 'waiting', 'guesses', 'carrying', 'decided'],
    roadmap: ['meta', 'lanes', 'parts', 'lists', 'tests'],
    architecture: ['meta', 'parts', 'architecture'],
    documents: ['meta', 'docs', 'notes']
  };
  var ARABIC = /[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]/;
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  var DONE = { merged: 1, completed: 1, released: 1 }, ACTIVE = { building: 1, 'in review': 1, tested: 1 };
  var queue = [], loaded = false, themeFns = [];
  // Elements are built from text and attribute values only, never from HTML.
  function add(e, c) {
    if (c === null || c === undefined || c === false) return;
    if (Array.isArray(c)) c.forEach(function (x) { add(e, x); });
    else e.appendChild(typeof c === 'object' ? c : document.createTextNode(String(c)));
  }
  B.el = function (tag, attrs) {
    var e = document.createElement(tag), k, v, i;
    for (i = 2; i < arguments.length; i++) add(e, arguments[i]);
    for (k in attrs) {
      v = attrs[k];
      if (v === null || v === undefined || v === false) continue;
      if (k === 'href') { v = B.safeUrl(v); if (v) e.setAttribute('rel', 'noopener noreferrer'); }
      if (v) e.setAttribute(k, v === true ? '' : v);
    }
    return e;
  };
  // Only https, http to the same site, in-page and relative links are kept.
  B.safeUrl = function (u) {
    if (typeof u !== 'string' || /[\u0000-\u001F\u007F-\u009F]/.test(u)) return null;
    var s = u.trim(), d = s;
    if (!s || /\s/.test(s)) return null;
    try { d = decodeURIComponent(s); } catch (e) { d = s; }
    if (/[\u0000-\u001F\u007F-\u009F]/.test(d)) return null;
    if (/^https:\/\//i.test(s) || s.charAt(0) === '#') return s;
    if (/^http:\/\//i.test(s)) { try { var x = new URL(s, window.location.href); if ((window.location.protocol === 'http:' || window.location.protocol === 'https:') && x.host === window.location.host) return s; } catch (e) { /* not a url */ } return null; }
    if (/^[a-z][a-z0-9+.-]*:/i.test(s) || /^[a-z][a-z0-9+.-]*:/i.test(d) || s.charAt(0) === '/' || s.indexOf('..') > -1 || d.indexOf('..') > -1) return null;
    return s;
  };
  B.link = function (label, url) { var u = B.safeUrl(url); return u ? B.el('a', { href: u }, label) : B.el('span', null, label); };

  // User text gets its own direction; Arabic text also gets its language.
  B.autoDir = function (root, selector) {
    var list = root.querySelectorAll(selector || '*'), i, j, e, own;
    for (i = 0; i < list.length; i++) {
      e = list[i]; own = '';
      for (j = 0; j < e.childNodes.length; j++) if (e.childNodes[j].nodeType === 3) own += e.childNodes[j].nodeValue;
      if (!selector && !own.trim()) continue;
      e.setAttribute('dir', 'auto');
      if (ARABIC.test(selector ? e.textContent : own)) e.setAttribute('lang', 'ar');
    }
  };
  // Time. In a snapshot, "ago" is measured from the moment of the facts.
  function ms(iso) { var t = Date.parse(iso); return isNaN(t) ? null : t; }
  function hm(d) { var p = function (n) { return (n < 10 ? '0' : '') + n; }; return p(d.getHours()) + ':' + p(d.getMinutes()); }
  B.ref = function () { var m = B.meta; return m && m.snapshot && ms(m.generated) !== null ? ms(m.generated) : Date.now(); };
  B.clock = function (iso) { var t = ms(iso); return t === null ? null : hm(new Date(t)); };
  B.dateTime = function (iso) {
    var t = ms(iso), d;
    if (t === null) return null;
    d = new Date(t);
    return d.getDate() + ' ' + MONTHS[d.getMonth()] + ' ' + d.getFullYear() + ', ' + hm(d);
  };
  B.ago = function (iso, ref) {
    var t = ms(iso), m;
    if (t === null) return null;
    m = Math.round(((ref || B.ref()) - t) / 60000);
    if (m < 1) return 'just now';
    if (m < 60) return m + ' min ago';
    if (m < 1440) return Math.round(m / 60) + ' h ago';
    if (m < 43200) { m = Math.round(m / 1440); return m + (m === 1 ? ' day ago' : ' days ago'); }
    m = Math.round(m / 43200);
    return m + (m === 1 ? ' month ago' : ' months ago');
  };

  // Parts: finished, being built or planned. A bug on a finished part makes it broken; on any other part the normal mark stays and a small red dot is added beside it.
  B.part = function (id) { var ps = B.parts || [], i; for (i = 0; i < ps.length; i++) if (ps[i].id === id) return ps[i]; return null; };
  B.partName = function (id) { var p = B.part(id); return p ? p.name : null; }; B.laneParts = function (laneId) { return (B.parts || []).filter(function (p) { return p.lane === laneId; }); };
  // With no lane list (the file is missing), the lanes are taken from the parts themselves, in the order they appear.
  B.laneList = function () {
    var seen = {}, list = [];
    (B.parts || []).forEach(function (p) { if (p && p.lane && !seen[p.lane]) { seen[p.lane] = true; list.push({ id: p.lane, name: p.lane, serial: true }); } });
    return B.lanes && B.lanes.length ? B.lanes : list;
  };
  B.coreLine = function () { var l = B.laneList(); return l.length ? B.laneParts(l[0].id) : []; };
  // Anchor: the highest core-line position among all a part needs, directly or not; -1 when it needs no core part.
  B.anchor = function (id, line, seen) {
    var p = B.part(id), best = line.indexOf(p), i, a;
    seen = seen || {};
    if (!p || seen[id]) return -1;
    seen[id] = true;
    for (i = 0; i < (p.after || []).length; i++) { a = B.anchor(p.after[i], line, seen); if (a > best) best = a; }
    return best;
  };
  B.partlyMerged = function (p) { return !!(p && p.state === 'merged' && p.stateNote === 'partly merged'); };
  B.done = function (p) { return !!(p && DONE[p.state] && !B.partlyMerged(p)); }; B.active = function (p) { return !!(p && (ACTIVE[p.state] || B.partlyMerged(p))); }; B.group = function (p) { return B.done(p) ? 'done' : B.active(p) ? 'now' : 'plan'; };
  B.broken = function (p) { return !!(p && p.bug && B.done(p)); }; B.stateWord = function (p) { return (p && p.stateNote) || (p && p.state) || 'state not known'; };
  B.mark = function (p) {
    var m = B.el('span', { class: 'mark ' + (B.broken(p) ? 'bad' : B.group(p)), 'aria-hidden': 'true' });
    if (p && p.bug && !B.broken(p)) m.appendChild(B.el('i', { class: 'dot' }));
    return m;
  };
  B.stateWords = function (p) {
    var w = B.el('span', { class: 'st-state' });
    if (B.broken(p)) { w.appendChild(B.el('span', { class: 'bad' }, 'broken')); if (p.stateNote) w.appendChild(document.createTextNode(' · ' + p.stateNote)); }
    else { w.appendChild(document.createTextNode(B.stateWord(p))); if (p && p.bug) { w.appendChild(document.createTextNode(' · ')); w.appendChild(B.el('span', { class: 'bad' }, 'has a bug')); } }
    return w;
  };

  B.store = {
    get: function (k) { try { return window.localStorage.getItem('board.' + k); } catch (e) { return null; } },
    set: function (k, v) { try { window.localStorage.setItem('board.' + k, v); } catch (e) { /* no storage here */ } }
  };

  // Theme: the system setting until the toggle is used; then the choice is kept.
  function systemDark() { return !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches); }
  B.dark = function () { var t = document.documentElement.getAttribute('data-theme'); return t ? t === 'dark' : systemDark(); };
  B.onTheme = function (fn) { themeFns.push(fn); }; var saved = B.store.get('theme');
  if (saved === 'dark' || saved === 'light') document.documentElement.setAttribute('data-theme', saved);
  function theme() {
    var root = document.documentElement, btn = document.querySelector('[data-theme-toggle]');
    if (!btn) return;
    function label() { btn.textContent = B.dark() ? 'Light theme' : 'Dark theme'; } // names the theme you switch to
    label();
    if (window.matchMedia) window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', label);
    btn.onclick = function () {
      root.setAttribute('data-theme', B.dark() ? 'light' : 'dark');
      B.store.set('theme', B.dark() ? 'dark' : 'light');
      label();
      themeFns.forEach(function (fn) { fn(); });
    };
  }

  // Copy to the clipboard, with a textarea fallback for pages opened from disk.
  B.copy = function (text, live) {
    function say(ok) { if (live) { live.textContent = ''; window.setTimeout(function () { live.textContent = ok ? 'Copied' : 'Could not copy'; }, 30); } }
    function fallback() {
      var prev = document.activeElement, ta = B.el('textarea', { class: 'copybox', readonly: true }, text), ok = false;
      document.body.appendChild(ta); ta.select();
      try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
      document.body.removeChild(ta);
      if (prev && prev.focus) prev.focus();
      say(ok);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(function () { say(true); }, fallback);
    else fallback();
  };

  // The footer names the sources that were not read in words a person knows, and links to the risks group.
  var SOURCE_NAMES = { git: 'branches', github: 'GitHub', agents: 'agents', testlogs: 'test logs',
    guesses: 'questions in files', lists: 'checklists', reports: 'review reports', lessons: 'lessons',
    decisions: 'decisions', docs: 'documents', runbook: 'commands', remote: 'branches on the remote' };
  B.sourceName = function (name) {
    var key = String(name || '').toLowerCase();
    return SOURCE_NAMES[key] || String(name || 'source');
  };
  B.missingSources = function (list) {
    return (list || []).filter(function (s) { return s && (s.missing === true || (s.missing === undefined && s.ok === false)); });
  };
  B.paintSources = function () {
    var m = B.meta || {}, src = document.querySelector('[data-sources]');
    if (!src) return;
    var bad = B.missingSources(m.sources), names = [];
    src.textContent = '';
    src.hidden = !bad.length;
    if (!bad.length) return;
    bad.forEach(function (s) { var n = B.sourceName(s.name); if (names.indexOf(n) < 0) names.push(n); });
    src.appendChild(document.createTextNode('Not read: ' + names.join(', ') + '. See '));
    src.appendChild(B.el('a', { href: 'index.html#risks' }, 'Risks and doubts'));
    src.appendChild(document.createTextNode('.'));
  };

  // Page chrome: project name, freshness, footer, missing files.
  function chrome() {
    var m = B.meta || {}, name = document.querySelector('[data-project]'), fresh = document.querySelector('[data-fresh]');
    var facts = document.querySelector('[data-facts]'), miss = document.querySelector('[data-missing]');
    var age = ms(m.generated);
    if (name) name.textContent = m.project || 'Project board';
    if (m.project) document.title = document.title.replace('project board', m.project);
    if (fresh) {
      if (m.snapshot) fresh.textContent = 'Sample: a snapshot of ' + (B.dateTime(m.generated) || 'an unknown time') + '. It does not refresh.';
      else if (age !== null && Date.now() - age > 600000) { fresh.className = 'fresh warn'; fresh.textContent = 'Warning: these facts are ' + B.ago(m.generated) + ', from ' + B.clock(m.generated) + '. They may be out of date.'; }
      else fresh.hidden = true;
    }
    if (facts) facts.textContent = m.generated ? 'Facts from ' + B.clock(m.generated) + ' (' + B.ago(m.generated, Date.now()) + ').' + (m.recordAt ? ' Record from ' + B.clock(m.recordAt) + '.' : '') : 'No facts time.';
    B.paintSources();
    if (miss) {
      miss.hidden = !B.missing.length;
      B.missing.forEach(function (f) { miss.appendChild(B.el('span', { class: 'miss' }, 'Missing: ' + f)); });
    }
  }

  function load /* a data file that fails to load is reported, not fatal */(files, done) {
    var left = files.length;
    B.missing = [];
    if (!left) { done(); return; }
    files.forEach(function (n) {
      var s = B.el('script', { src: B.dataPath(n + '.js') });
      s.onload = s.onerror = function () { if (!B[n]) B.missing.push(B.dataPath(n + '.js')); if (--left === 0) { B.missing.sort(); done(); } };
      document.head.appendChild(s);
    });
  }

  B.ready = function (fn) { if (loaded) fn(); else queue.push(fn); };
  function start() {
    theme();
    load(FILES[document.documentElement.getAttribute('data-page')] || [], function () {
      chrome();
      loaded = true;
      queue.forEach(function (fn) { try { fn(); } catch (e) { if (window.console) console.error(e); } });
      queue = [];
      B.autoDir(document.body);
    });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();