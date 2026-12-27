/* The two quiet lines at the end of Home: changes since the last visit, and risks and doubts. */
(function () {
  'use strict';
  var B = window.BOARD, el = B.el;
  var WORDS = { bug: 'bug found', fixed: 'fixed', step: 'step finished' };

  function row(c) {
    return el('div', { class: 'row' },
      el('span', { class: 'row-main' }, c.text),
      el('span', { class: 'row-sub' }, el('span', { class: c.kind === 'bug' ? 'bad' : null }, WORDS[c.kind] || c.kind || 'change'),
        c.part ? ' · ' + (B.partName(c.part) || c.part) : null,
        ' · ' + (B.ago(c.at) || 'at an unknown time'),
        c.label ? ' · ' : null, c.label ? B.link(c.label, c.url) : null));
  }

  var SHOW = 12;

  function changes(box) {
    var all = (B.changes || []).slice().sort(function (a, b) { return (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0); });
    var snap = !!(B.meta && B.meta.snapshot), gen = Date.parse((B.meta || {}).generated);
    var known = !snap && B.visit && !B.visit.first && B.visit.start > 0;
    var since = snap ? (isNaN(gen) ? B.ref() : gen) - 86400000 : known ? B.visit.start : B.ref() - 86400000;
    var label = known ? 'Changed since your last visit' : 'Changed in the last 24 hours';
    var hits = all.filter(function (c) {
      var t = Date.parse(c.at) || 0;
      return t > since && (!snap || isNaN(gen) || t <= gen);
    });
    var list = el('div', { class: 'rows' }), s = B.smaller;
    box.querySelector('summary').textContent = label;
    box.querySelector('summary').appendChild(el('span', { class: 'count' }, String(hits.length)));
    function fill(limit) {
      list.textContent = '';
      if (!hits.length) list.appendChild(el('p', { class: 'empty' }, known ? 'Nothing changed since your last visit.' : 'Nothing changed in the last 24 hours.'));
      hits.slice(0, limit).forEach(function (c) { list.appendChild(row(c)); });
      if (hits.length > limit) {
        var btn = el('button', { class: 'btn', type: 'button' }, 'and ' + (hits.length - limit) + ' more');
        btn.onclick = function () { fill(hits.length); };
        list.appendChild(el('p', { class: 'more' }, btn));
      }
      if (s && s.count) {
        list.appendChild(el('p', { class: 'row-sub' }, 'and ' + s.count + ' smaller changes since ' + (B.clock(s.since) || 'an unknown time') + (s.text ? ' — ' + s.text : '')));
      }
    }
    fill(SHOW);
    box.appendChild(list);
  }

  function risks(box) {
    var list = (B.risks || []).slice(), rb = B.meta && B.meta.recordBehind, rows = el('div', { class: 'rows' });
    if (rb && rb.what) list.unshift({ what: 'The record is behind: ' + rb.what });
    box.querySelector('summary').appendChild(el('span', { class: 'count' }, String(list.length)));
    if (!list.length) rows.appendChild(el('p', { class: 'empty' }, 'No risks or doubts recorded.'));
    list.forEach(function (r) {
      var sub = [];
      if (r.why) sub.push(r.why);
      if (r.label) { if (sub.length) sub.push(' · '); sub.push(B.link(r.label, r.url)); }
      rows.appendChild(el('div', { class: 'row' },
        el('span', { class: 'row-main' }, r.what),
        sub.length ? el('span', { class: 'row-sub' }, sub) : null));
    });
    box.appendChild(rows);
  }

  function openRisks() {
    if (window.location.hash !== '#risks') return;
    var r = document.querySelector('[data-risks]');
    if (r) r.open = true;
  }

  B.ready(function () {
    var c = document.querySelector('[data-changes]'), r = document.querySelector('[data-risks]');
    if (c) changes(c);
    if (r) risks(r);
    openRisks();
    if (window.addEventListener) window.addEventListener('hashchange', openRisks);
  });
})();
