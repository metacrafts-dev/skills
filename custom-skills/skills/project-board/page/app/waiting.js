/* What needs the owner: the count, the Home rows, the Decisions list with its side groups and the decided archive. */
(function () {
  'use strict';
  var B = window.BOARD, el = B.el, MAX = 5;

  function advice(item) {
    var opts = item.options || [], n, i;
    if (item.kind === 'action') { n = (item.steps || []).length; return 'Only you can do this' + (n ? ', ' + n + (n === 1 ? ' step' : ' steps') : ''); }
    for (i = 0; i < opts.length; i++) if (opts[i].id === item.pick) return 'Advice: ' + opts[i].do;
    return null;
  }
  function asked(item) { return B.ago(item.asked) ? 'asked ' + B.ago(item.asked) : 'asked: unknown'; }
  function twoLine(main, sub) { return el('div', { class: 'row' }, el('span', { class: 'row-main' }, main), el('span', { class: 'row-sub' }, sub)); }
  function hash() { try { return decodeURIComponent(window.location.hash.slice(1)); } catch (e) { return ''; } }

  function headline(root) {
    var n = (B.waiting || []).length;
    if (!n) { root.textContent = 'Nothing needs you.'; return; }
    root.className = 'need';
    root.appendChild(el('a', { href: 'decisions.html#waiting' }, String(n)));
    root.appendChild(document.createTextNode(n === 1 ? ' thing needs you.' : ' things need you.'));
  }

  function home(root) {
    var list = B.waiting || [], i, item, sub, adv;
    if (!list.length) { root.appendChild(el('p', { class: 'empty' }, 'Nothing needs you.')); return; }
    for (i = 0; i < Math.min(list.length, MAX); i++) {
      item = list[i]; adv = advice(item); sub = [];
      if (adv) sub.push(adv); else if (item.kind !== 'action') sub.push(el('span', { class: 'miss' }, 'no advice yet'));
      if (sub.length) sub.push(' · ');
      sub.push(asked(item));
      if (item.old) sub.push(' · not confirmed for a day');
      if (item.maybeAnswered) sub.push(' · maybe answered');
      root.appendChild(el('a', { class: 'row', href: 'decisions.html#' + encodeURIComponent(item.id || '') },
        el('span', { class: 'row-main' }, item.ask), el('span', { class: 'row-sub' }, sub)));
    }
    if (list.length > MAX) root.appendChild(el('p', { class: 'more' }, el('a', { href: 'decisions.html' }, 'and ' + (list.length - MAX) + ' more')));
  }

  function unfold(c, open) {
    c.btn.setAttribute('aria-expanded', String(open));
    c.wrap.classList.toggle('open', open);
    if (open) { c.panel.hidden = false; void c.panel.offsetWidth; c.panel.classList.add('open'); }
    else { c.panel.classList.remove('open'); c.panel.hidden = true; }
  }

  function decisions(root, allBtn) {
    var list = B.waiting || [], cards = [];
    function isOpen(c) { return c.btn.getAttribute('aria-expanded') === 'true'; }
    function label() { if (allBtn) allBtn.textContent = cards.every(isOpen) ? 'Close all' : 'Open all'; }
    function show(id, move) {
      var target = -1, hit;
      cards.forEach(function (c, i) { if (c.item.id === id) target = i; });
      hit = target > -1;
      if (!hit) target = 0;
      cards.forEach(function (c, i) { unfold(c, i === target); });
      if (move && hit) { cards[target].wrap.scrollIntoView(); cards[target].wrap.focus({ preventScroll: true }); } // the item, not its button: no ring until somebody tabs
      label();
    }
    if (!list.length) {
      root.appendChild(el('p', { class: 'empty' }, 'Nothing needs you.'));
      if (allBtn) allBtn.hidden = true;
      return;
    }
    list.forEach(function (item, i) {
      var c = { item: item }, sub; // the question is the heading of the item and the button that unfolds it
      c.panel = el('div', { class: 'unfold', id: 'card-' + i, hidden: true }, el('div', null, B.card(item)));
      var line = asked(item);
      if (item.old) line += ', not confirmed for a day';
      if (item.maybeAnswered) line += ', maybe answered';
      if (item.kind === 'action') line += ', only you can do this';
      sub = el('span', { class: 'row-sub quiet' }, line);
      sub.style.fontWeight = '350';
      c.btn = el('button', { class: 'row', type: 'button', 'aria-expanded': 'false', 'aria-controls': 'card-' + i },
        el('span', { class: 'row-main' }, item.ask), sub);
      c.wrap = el('div', { class: 'item', tabindex: '-1' }, el('h3', { class: 'item-q' }, c.btn), c.panel);
      c.btn.onclick = function () { unfold(c, !isOpen(c)); label(); };
      root.appendChild(c.wrap);
      cards.push(c);
    });
    if (allBtn) {
      allBtn.onclick = function () {
        var open = cards.some(function (c) { return !isOpen(c); });
        cards.forEach(function (c) { unfold(c, open); });
        label();
      };
    }
    show(hash(), true);
    window.addEventListener('hashchange', function () { show(hash(), true); });
  }

  function group(title, rows, emptyText) {
    return el('details', { class: 'side' },
      el('summary', null, title, el('span', { class: 'count' }, String(rows.length))),
      rows.length ? el('div', { class: 'rows' }, rows) : el('p', { class: 'empty' }, emptyText));
  }

  function groups(root) {
    var guesses = (B.guesses || []).map(function (g) {
      return twoLine(g.title, [g.why, g.label ? ' · ' : null, g.label ? B.link(g.label, g.url) : null]);
    });
    var carrying = (B.carrying || []).map(function (c) {
      return twoLine(c.ask, [c.words ? '“' + c.words + '”' : el('span', { class: 'miss' }, 'no words recorded'),
        ' · ' + (c.state || 'no state') + ' · answered ' + (B.ago(c.at) || 'at an unknown time')]);
    });
    root.appendChild(group('Possibly waiting (guesses by the script)', guesses, 'The script has no guesses.'));
    root.appendChild(group('Answered, not carried out yet', carrying, 'Nothing is waiting to be carried out.'));
  }

  function decided(root) {
    var all = (B.decided || []).slice().sort(function (a, b) { return (Date.parse(b.at) || 0) - (Date.parse(a.at) || 0); });
    var box = el('input', { class: 'field', type: 'search', id: 'decided-search' }), out = el('div', { class: 'rows' });
    var more = el('button', { class: 'btn', type: 'button', hidden: true }), shown = 10, q = '';
    function draw() {
      var hits = all.filter(function (d) { return !q || (String(d.ask) + ' ' + (d.words || '')).toLowerCase().indexOf(q) > -1; });
      out.textContent = '';
      if (!hits.length) out.appendChild(el('p', { class: 'empty' }, q ? 'No decision found for “' + q + '”.' : 'Nothing has been decided yet.'));
      hits.slice(0, shown).forEach(function (d) {
        var home = d.home && d.home.label ? d.home : null;
        out.appendChild(twoLine(d.ask, [d.words ? '“' + d.words + '”' : el('span', { class: 'miss' }, 'no words recorded'),
          ' · ' + (B.dateTime(d.at) || 'no date'), home ? ' · ' : null, home ? B.link(home.label, home.url) : null]));
      });
      more.hidden = hits.length <= shown;
      more.textContent = 'Show ' + Math.min(10, hits.length - shown) + ' more';
    }
    box.oninput = function () { q = box.value.trim().toLowerCase(); shown = 10; draw(); };
    more.onclick = function () { shown += 10; draw(); };
    root.appendChild(el('p', { class: 'field-row' }, el('label', { class: 'lab', for: 'decided-search' }, 'Search decisions'), box));
    root.appendChild(out);
    root.appendChild(el('p', null, more));
    draw();
  }

  B.ready(function () {
    var big = document.querySelector('[data-big-needs]'), homeRoot = document.querySelector('[data-needs]');
    var listRoot = document.querySelector('[data-waiting]'), groupRoot = document.querySelector('[data-groups]'), decidedRoot = document.querySelector('[data-decided]');
    if (big) headline(big);
    if (homeRoot) home(homeRoot);
    if (groupRoot) groups(groupRoot);
    if (decidedRoot) decided(decidedRoot);
    if (listRoot) decisions(listRoot, document.querySelector('[data-open-all]')); // last: the page is full height when a hash scrolls
  });
})();
