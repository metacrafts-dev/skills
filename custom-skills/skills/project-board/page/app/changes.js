/* The two quiet lines at the end of Home: changes since the last visit, and risks and doubts. */
(function () {
  'use strict';
  var B = window.BOARD, el = B.el;

  function row(c) {
    return el('div', { class: 'row' },
      el('span', { class: 'row-main' }, c.text),
      el('span', { class: 'row-sub' }, el('span', { class: c.kind === 'broken' ? 'bad' : null }, c.kind || 'change'),
        c.part ? ' · ' + (B.partName(c.part) || c.part) : null,
        ' · ' + (B.ago(c.at) || 'at an unknown time'),
        c.label ? ' · ' : null, c.label ? B.link(c.label, c.url) : null));
  }

  function changes(box) {
    var all = (B.changes || []).slice().sort(function (a, b) { return (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0); });
    var stored = B.store.get('lastVisit'), snap = !!(window.BOARD.meta && window.BOARD.meta.snapshot), known = !snap && stored !== null && !isNaN(+stored) && +stored > 0;
    var since = known ? +stored : B.ref() - 86400000;
    var label = known ? 'Changed since your last visit' : snap ? 'Changed in the last 24 hours' : 'Changed in the last 24 hours (last visit not known)';
    var hits = all.filter(function (c) { return (Date.parse(c.at) || 0) > since; });
    var list = el('div', { class: 'rows' }), s = B.smaller;
    box.querySelector('summary').textContent = label;
    box.querySelector('summary').appendChild(el('span', { class: 'count' }, String(hits.length)));
    if (!hits.length) list.appendChild(el('p', { class: 'empty' }, known ? 'Nothing changed since your last visit.' : 'Nothing changed in the last 24 hours.'));
    hits.forEach(function (c) { list.appendChild(row(c)); });
    if (s && s.count) {
      list.appendChild(el('p', { class: 'row-sub' }, 'and ' + s.count + ' smaller changes since ' + (B.clock(s.since) || 'an unknown time') + (s.text ? ' — ' + s.text : '')));
    }
    box.appendChild(list);
    B.store.set('lastVisit', String(B.ref()));
  }

  function risks(box) {
    var list = B.risks || [], rows = el('div', { class: 'rows' });
    box.querySelector('summary').appendChild(el('span', { class: 'count' }, String(list.length)));
    if (!list.length) rows.appendChild(el('p', { class: 'empty' }, 'No risks or doubts recorded.'));
    list.forEach(function (r) {
      rows.appendChild(el('div', { class: 'row' },
        el('span', { class: 'row-main' }, r.what),
        el('span', { class: 'row-sub' }, r.why, r.label ? ' · ' : null, r.label ? B.link(r.label, r.url) : null)));
    });
    box.appendChild(rows);
  }

  B.ready(function () {
    var c = document.querySelector('[data-changes]'), r = document.querySelector('[data-risks]');
    if (c) changes(c);
    if (r) risks(r);
  });
})();
