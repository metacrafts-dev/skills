/* Shared page shell: day copies, visit keys, time/footer chrome and live meta checks. */
window.BOARD = window.BOARD || {};
(function () {
  'use strict';
  var B = window.BOARD, DAY = /^\d{4}-\d{2}-\d{2}$/, GAP = 30 * 60 * 1000, TICK = 60000, loading = false;

  function query(name) {
    var q = window.location.search.replace(/^\?/, '').split('&'), i, kv;
    for (i = 0; i < q.length; i++) {
      kv = q[i].split('=');
      try { if (decodeURIComponent(kv[0] || '') === name) return decodeURIComponent((kv[1] || '').replace(/\+/g, ' ')); } catch (e) { return ''; }
    }
    return '';
  }
  function pageFile() { var p = window.location.pathname; return p.slice(p.lastIndexOf('/') + 1) || 'index.html'; }
  var day = query('day');
  B.day = DAY.test(day) ? day : '';
  // Day copies replace data/ everywhere except document bodies (see documents.js).
  B.dataPath = function (file) { return (B.day ? 'days/' + B.day + '/data/' : 'data/') + file; };
  B.slug = function () { var m = B.meta || {}; return typeof m.slug === 'string' && m.slug ? m.slug : 'project'; };
  function skey(k) { return k + '.' + B.slug(); }

  B.trackVisit = function (now) {
    now = now || Date.now();
    var old = parseInt(B.store.get(skey('lastSeen')), 10), start = parseInt(B.store.get(skey('visitStart')), 10);
    if (!isFinite(old) || old <= 0) {
      B.visit = { first: true, start: null };
      B.store.set(skey('visitStart'), String(now));
    } else if (now - old > GAP) {
      B.visit = { first: false, start: old };
      B.store.set(skey('visitStart'), String(old));
    } else {
      B.visit = { first: false, start: isFinite(start) && start > 0 ? start : old };
      if (!isFinite(start) || start <= 0) B.store.set(skey('visitStart'), String(B.visit.start));
    }
    B.store.set(skey('lastSeen'), String(now));
  };

  function sentence(s) { s = String(s); return /[.!?]$/.test(s) ? s : s + '.'; }

  function drawDays() {
    var m = B.meta || {}, foot = document.querySelector('.foot .wrap'), box = document.querySelector('[data-days]');
    var days = (m.days || []).filter(function (d) { return typeof d === 'string' && DAY.test(d); });
    if (!days.length) { if (box && box.parentNode) box.parentNode.removeChild(box); return; }
    if (!box && foot) { box = B.el('p', { class: 'daypick', 'data-days': true }); foot.appendChild(box); }
    if (!box) return;
    box.textContent = '';
    box.hidden = false;
    var none = B.el('option', null, 'Choose a day');
    none.value = '';
    var sel = B.el('select', { id: 'day-select', class: 'dayselect' },
      none, days.map(function (d) { return B.el('option', { value: d, selected: d === B.day }, d); }));
    sel.onchange = function () {
      if (!DAY.test(sel.value)) return;
      window.location.href = pageFile() + '?day=' + encodeURIComponent(sel.value) + window.location.hash;
    };
    box.appendChild(B.el('label', { class: 'lab', for: 'day-select' }, 'Look at another day'));
    box.appendChild(sel);
  }

  function paintChrome() {
    var m = B.meta || {}, fresh = document.querySelector('[data-fresh]'), facts = document.querySelector('[data-facts]');
    var src = document.querySelector('[data-sources]'), bad = (m.sources || []).filter(function (s) { return s && s.ok === false; });
    var gen = Date.parse(m.generated), age = isNaN(gen) ? null : Date.now() - gen;
    if (fresh) {
      fresh.textContent = '';
      fresh.className = 'fresh';
      if (B.day) {
        fresh.hidden = false;
        fresh.appendChild(document.createTextNode('This is ' + B.day + ', the last state of that day. '));
        fresh.appendChild(B.el('a', { href: pageFile() }, 'Back to today'));
      } else if (m.snapshot) {
        fresh.hidden = false;
        fresh.textContent = 'Sample: a snapshot of ' + (B.dateTime(m.generated) || 'an unknown time') + '. It does not refresh.';
      } else if (age !== null && age > 600000) {
        fresh.hidden = false; fresh.className = 'fresh warn';
        fresh.textContent = 'Not updated for ' + Math.round(age / 60000) + ' min. The refresh may have stopped.';
      } else { fresh.hidden = true; }
    }
    if (facts) {
      var out = m.generated ? 'Facts from ' + (B.clock(m.generated) || 'an unknown time') + ' (' + (B.ago(m.generated, Date.now()) || 'an unknown time') + ').' + (m.recordAt ? ' Record from ' + (B.clock(m.recordAt) || 'an unknown time') + '.' : '') : 'No facts time.';
      if (m.recordBehind && m.recordBehind.what) out += ' The record is behind: ' + sentence(m.recordBehind.what);
      facts.textContent = out;
    }
    if (src) {
      src.textContent = ''; src.hidden = !bad.length;
      bad.forEach(function (s) {
        src.appendChild(B.el('span', { class: 'srcmiss' }, 'Missing since ' + (B.clock(s.at) || 'an unknown time') + ': ' + (s.name || 'source') + (s.note ? ' (' + s.note + ')' : '') + '. '));
      });
    }
    drawDays();
  }
  B.paintChrome = paintChrome;

  function busy() {
    if (document.querySelector('.item.open, #part-card, [aria-expanded="true"]')) return true;
    var sel = window.getSelection && String(window.getSelection() || '');
    if (sel) return true;
    var fields = document.querySelectorAll('input[type="search"], input[type="text"], textarea'), i, a = document.activeElement;
    for (i = 0; i < fields.length; i++) if (fields[i].value && fields[i].value.trim()) return true;
    if (a && typeof a.selectionStart === 'number' && a.selectionStart !== a.selectionEnd) return true;
    return false;
  }

  function saveScrollAndReload() {
    try { window.sessionStorage.setItem('board.' + B.slug() + '.scroll', String(window.pageYOffset || document.documentElement.scrollTop || 0)); } catch (e) { /* no storage */ }
    window.location.reload();
  }
  function restoreScroll() {
    var k = 'board.' + B.slug() + '.scroll', v = null;
    try { v = window.sessionStorage.getItem(k); if (v !== null) window.sessionStorage.removeItem(k); } catch (e) { return; }
    if (v !== null && isFinite(+v)) window.scrollTo(0, +v);
  }

  var liveLine = null;
  function showNew(meta) {
    var host = document.querySelector('header .wrap') || document.querySelector('header');
    if (!host) return;
    if (!liveLine || !liveLine.parentNode) { liveLine = B.el('p', { class: 'fresh newdata', 'data-newdata': true }); host.appendChild(liveLine); }
    liveLine.hidden = false; liveLine.textContent = '';
    liveLine.appendChild(document.createTextNode('New data from ' + (B.clock(meta.generated) || 'an unknown time') + '. '));
    var btn = B.el('button', { class: 'btn', type: 'button' }, 'Show it');
    btn.onclick = function () { window.location.reload(); };
    liveLine.appendChild(btn);
  }

  function checkMeta() {
    if (document.hidden || loading || !B.meta || B.meta.snapshot) return;
    loading = true;
    var oldMeta = B.meta, oldGen = oldMeta.generated, now = Date.now();
    var s = B.el('script', { src: B.dataPath('meta.js?t=' + now) });
    s.onerror = function () { loading = false; B.meta = oldMeta; if (s.parentNode) s.parentNode.removeChild(s); };
    s.onload = function () {
      loading = false;
      var nm = B.meta;
      if (!nm || !nm.generated) { B.meta = oldMeta; return; }
      B.trackVisit(now);
      paintChrome();
      if (String(nm.generated) === String(oldGen)) return;
      if (busy()) showNew(nm); else saveScrollAndReload();
    };
    document.head.appendChild(s);
  }

  B.ready(function () {
    B.trackVisit(Date.now());
    paintChrome();
    if (window.setTimeout) window.setTimeout(restoreScroll, 0);
    if (!window.BOARD.meta || window.BOARD.meta.snapshot) return;
    window.setInterval(checkMeta, TICK);
    document.addEventListener('visibilitychange', function () { if (!document.hidden) checkMeta(); });
  });
})();
