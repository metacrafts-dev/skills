/* Happening now: one row per running piece of work, then parts being built with nobody on them. */
(function () {
  'use strict';
  var B = window.BOARD, el = B.el, MAX = 5;

  function start(s) {
    s = String(s === null || s === undefined ? '' : s);
    var b = s.charAt(1);
    return b && b === b.toUpperCase() && b !== b.toLowerCase() ? s : s.charAt(0).toLowerCase() + s.slice(1);
  }

  function row(r, i) {
    var p = B.part(r.part);
    var planned = p && (p.steps || []).some(function (s) { return s && s.state === 'now' && s.name === r.what; });
    var panel = el('div', { class: 'unfold', id: 'now-' + i, hidden: true },
      el('div', { class: 'card' }, el('p', { class: 'row-sub' },
        r.who ? 'By ' + r.who : el('span', { class: 'miss' }, 'no agent recorded'),
        ' on branch ',
        r.branch ? el('code', null, r.branch) : el('span', { class: 'miss' }, 'no branch recorded'))));
    var btn = el('button', { class: 'row', type: 'button', 'aria-expanded': 'false', 'aria-controls': 'now-' + i },
      el('span', { class: 'row-main' }, p && p.name ? p.name + (planned ? ', next: ' : ': ') : null, start(r.what)),
      el('span', { class: 'row-sub' }, 'moved ' + (B.ago(r.moved) || 'at an unknown time'), r.state && r.state !== 'working' ? ' · ' + r.state : null));
    btn.onclick = function () {
      var open = btn.getAttribute('aria-expanded') !== 'true';
      btn.setAttribute('aria-expanded', String(open));
      if (open) { panel.hidden = false; void panel.offsetWidth; panel.classList.add('open'); }
      else { panel.classList.remove('open'); panel.hidden = true; }
    };
    return el('div', { class: 'item' }, btn, panel);
  }
  function idle(p) {
    var sub = el('span', { class: 'row-sub' }, B.stateWord(p));
    if (p.bug) {
      sub.appendChild(document.createTextNode(' · '));
      sub.appendChild(el('span', { class: 'bad' }, 'has a bug'));
    }
    sub.appendChild(document.createTextNode(' · nobody is on it now'));
    return el('a', { class: 'row', href: 'roadmap.html#' + encodeURIComponent(p.id || '') },
      el('span', { class: 'row-main' }, p.name), sub);
  }

  B.ready(function () {
    var root = document.querySelector('[data-now]'), list = B.now || [], i, total;
    if (!root) return;
    var extra = (B.parts || []).filter(function (p) { return B.active(p) && !list.some(function (r) { return r.part === p.id; }); });
    total = list.length + extra.length;
    if (!total) { root.appendChild(el('p', { class: 'empty' }, 'Nothing is happening right now.')); return; }
    for (i = 0; i < Math.min(list.length, MAX); i++) root.appendChild(row(list[i], i));
    for (i = 0; i < Math.min(extra.length, Math.max(0, MAX - list.length)); i++) root.appendChild(idle(extra[i]));
    if (total > MAX) root.appendChild(el('p', { class: 'more' }, 'and ' + (total - MAX) + ' more'));
  });
})();