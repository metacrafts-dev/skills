/* The roadmap: one vertical core line with the other lanes as branches beside it; lane after lane on a phone. */
(function () {
  'use strict';
  var B = window.BOARD, el = B.el;

  B.ready(function () {
    var box = document.querySelector('[data-map]'), lead = document.querySelector('[data-lead]'), legend = document.querySelector('[data-legend]');
    var lanes = B.laneList(), line = B.coreLine(), coreId = lanes.length ? lanes[0].id : '';
    var openId = '', folded = true, wide = true, mq = window.matchMedia ? window.matchMedia('(min-width: 900px)') : null;

    function hash() { try { return decodeURIComponent(window.location.hash.slice(1)); } catch (e) { return ''; } }
    function order(p) { return B.laneParts(p.lane).indexOf(p); }
    function namesText(names) {
      if (names.length <= 2) return names.join(', ');
      return names.slice(0, 2).join(', ') + ' and ' + (names.length - 2) + ' more';
    }
    function focus(id) {
      var t = id === 'fold' ? box.querySelector('.cfold .btn') : box.querySelector('[data-part="' + id.replace(/["\\]/g, '\\$&') + '"]');
      if (t) t.focus();
    }

    // What a part needs beyond its branch: a later core part, another lane's part, or a later part of its own lane.
    function afterText(p, row) {
      var names = (p.after || []).map(B.part).filter(function (q) {
        if (!q || q.id === p.id) return false;
        if (q.lane === coreId) return line.indexOf(q) > row;
        return q.lane !== p.lane || order(q) > order(p);
      }).map(function (q) { return q.name; });
      if (!names.length && B.anchor(p.id, line) > row) names.push(line[B.anchor(p.id, line)].name);
      return names.length ? 'after ' + namesText(names) : '';
    }

    // A lane becomes one branch at the row of its first anchored part; parts without an anchor stay aside.
    function model() {
      var branches = [], untied = [];
      lanes.slice(1).forEach(function (lane) {
        var parts = B.laneParts(lane.id), on = parts.filter(function (p) { return B.anchor(p.id, line) > -1; });
        var off = parts.filter(function (p) { return B.anchor(p.id, line) < 0; });
        if (on.length) branches.push({ lane: lane, row: B.anchor(on[0].id, line), parts: on });
        if (off.length) untied.push({ lane: lane, parts: off });
      });
      return { branches: branches, untied: untied };
    }
    function station(p, row) {
      var after = afterText(p, row);
      return el('button', { class: 'bst', type: 'button', 'data-part': p.id, 'aria-expanded': String(p.id === openId) },
        B.mark(p), el('span', { class: 'bst-text' }, el('span', { class: 'st-name' }, p.name),
          el('span', { class: 'bst-sub' }, B.stateWords(p), after ? [' · ', after] : null)));
    }
    function branch(b) {
      return el('div', { class: 'branch' }, el('span', { class: 'blead', 'aria-hidden': 'true' }), el('span', { class: 'lane-name' }, b.lane.name),
        el('div', { class: 'bline' }, b.parts.map(function (p) { return station(p, b.row); })));
    }
    function attach(row, list) {
      if (!list.length) return;
      row.classList.add('has-branch');
      list.forEach(function (b) { row.lastChild.appendChild(branch(b)); });
    }
    function coreRow(p, cls) {
      return el('div', { class: 'crow ' + cls },
        el('button', { class: 'cst', type: 'button', 'data-part': p.id, 'aria-expanded': String(p.id === openId) },
          B.mark(p), el('span', { class: 'cinfo' }, el('span', { class: 'st-name' }, p.name), B.stateWords(p))),
        el('div', { class: 'cbranches' }));
    }

    function renderWide(m) {
      var fin = 0, hide = 0, i, row, fold, back, core = el('div', { class: 'core' }), at = {};
      while (fin < line.length && B.done(line[fin])) fin++;
      if (fin > 2 && folded) hide = fin - 2;
      m.branches.forEach(function (b) { (at[b.row] = at[b.row] || []).push(b); });
      if (hide) { // the folded rows keep their branches beside the button
        fold = el('button', { class: 'btn', type: 'button' }, hide + ' finished parts');
        fold.onclick = function () { folded = false; render(); focus(line[hide].id); };
        row = el('div', { class: 'crow fold' }, el('span', { class: 'cfold' }, fold), el('div', { class: 'cbranches' }));
        for (i = 0; i < hide; i++) attach(row, at[i] || []);
        core.appendChild(row);
      }
      for (i = hide; i < line.length; i++) {
        row = coreRow(line[i], (i === 0 ? 'first ' : '') + (i === line.length - 1 ? 'last' : ''));
        attach(row, at[i] || []);
        core.appendChild(row);
      }
      if (fin > 2 && !folded) {
        back = el('button', { class: 'btn', type: 'button' }, 'Fold the finished parts');
        back.onclick = function () { folded = true; render(); focus('fold'); };
        core.appendChild(el('p', { class: 'foldback' }, back));
      }
      if (m.untied.length) {
        core.appendChild(el('h2', { class: 't untied-title' }, 'On their own'));
        m.untied.forEach(function (u) {
          core.appendChild(el('div', { class: 'crow free' }, el('div', { class: 'cbranches' },
            el('div', { class: 'branch' }, el('span', { class: 'lane-name' }, u.lane.name),
              el('div', { class: 'bline' }, u.parts.map(function (p) { return station(p, -1); }))))));
        });
      }
      box.appendChild(core);
    }

    function renderPhone() {
      lanes.forEach(function (lane, i) {
        var parts = B.laneParts(lane.id);
        // every need the lane's own line does not already show
        function needs(p) {
          return namesText((p.after || []).map(B.part).filter(function (q) { return q && (q.lane !== p.lane || order(q) > order(p)); })
            .map(function (q) { return q.name; }));
        }
        box.appendChild(el('p', { class: 'lane-name' }, lane.name));
        if (i && parts.length) box.appendChild(el('p', { class: 'lane-start' }, needs(parts[0]) ? 'starts after ' + needs(parts[0]) : 'starts after no other part'));
        box.appendChild(el('div', { class: 'vline' }, parts.map(function (p, k) {
          var after = k || !i ? needs(p) : '';
          return el('button', { class: 'st', type: 'button', 'data-part': p.id, 'aria-expanded': String(p.id === openId) },
            B.mark(p), el('span', { class: 'st-name' }, p.name), B.stateWords(p), after ? el('span', { class: 'st-sub' }, 'after ' + after) : null);
        })));
      });
    }

    function open(id, move) {
      var p = id ? B.part(id) : null, btn = p ? box.querySelector('[data-part="' + id.replace(/["\\]/g, '\\$&') + '"]') : null;
      var old = document.getElementById('part-card'), note = box.querySelector('.empty'), card;
      if (p && !btn && wide && folded) { folded = false; render(); return; } // a folded part named by the hash
      openId = btn ? id : '';
      box.querySelectorAll('[data-part]').forEach(function (b) { b.setAttribute('aria-expanded', String(b === btn)); });
      if (old && old.parentNode) old.parentNode.removeChild(old);
      if (note && note.parentNode) note.parentNode.removeChild(note);
      try { window.history.replaceState(null, '', openId ? '#' + encodeURIComponent(openId) : window.location.pathname + window.location.search); } catch (e) { /* some file pages refuse */ }
      if (!btn) {
        if (id) box.insertBefore(el('p', { class: 'empty' }, 'No part found for “' + id + '”.'), box.firstChild);
        return;
      }
      card = el('section', { class: 'part-card', id: 'part-card', tabindex: '-1', 'aria-label': p.name }, B.partCard(p));
      if (wide) btn.closest('.crow').appendChild(card); else btn.parentNode.insertBefore(card, btn.nextSibling);
      B.autoDir(card);
      if (move) card.focus();
    }

    function render() {
      var h = hash();
      wide = mq ? mq.matches : true;
      box.textContent = '';
      if (!(B.parts || []).length) { box.appendChild(el('p', { class: 'empty' }, 'No parts are recorded yet.')); return; }
      if (wide) renderWide(model()); else renderPhone();
      B.autoDir(box);
      if (h) open(h, false);
    }

    if (!box) return;
    box.onclick = function (e) {
      var b = e.target.closest ? e.target.closest('[data-part]') : null;
      if (b) open(b.getAttribute('data-part') === openId ? '' : b.getAttribute('data-part'), true);
    };
    if (lead) {
      var firstLane = lanes.length ? lanes[0] : null, anySerial = lanes.some(function (l) { return l.serial; });
      lead.textContent = (firstLane && firstLane.serial) || anySerial
        ? (firstLane ? firstLane.name : '') + ': one after another. The others can run beside it.'
        : 'All lanes can run side by side.';
    }
    if (legend) {
      [[{ state: 'merged' }, 'finished'], [{ state: 'building' }, 'being built'], [{ state: 'idea' }, 'planned'],
        [{ state: 'merged', bug: {} }, 'broken'], [{ state: 'building', bug: {} }, el('span', { class: 'bad' }, 'has a bug')]]
        .forEach(function (x) { legend.appendChild(el('span', null, B.mark(x[0]), x[1])); });
    }
    var extra = document.querySelector('[data-extras]');
    if (extra) {
      var lists = B.lists || [], runs = B.tests || [];
      if (lists.length) {
        extra.appendChild(el('details', { class: 'side' },
          el('summary', null, 'Checklists', el('span', { class: 'count' }, String(lists.length))),
          el('div', { class: 'rows' }, lists.map(function (l) {
            var done = l.done === null || l.done === undefined ? 0 : l.done, total = l.total === null || l.total === undefined ? 0 : l.total;
            return el('div', { class: 'row' }, el('span', { class: 'row-main' }, l.name),
              el('span', { class: 'row-sub' }, done + ' of ' + total + ' done', l.next ? ' · ' + l.next : null,
                l.url ? ' · ' : null, l.url ? B.link('Open', l.url) : null));
          }))));
      }
      if (runs.length) {
        extra.appendChild(el('details', { class: 'side' },
          el('summary', null, 'Test runs', el('span', { class: 'count' }, String(runs.length))),
          el('div', { class: 'rows' }, runs.map(function (t) {
            var word = t.ok === true ? 'passed' : t.ok === false ? 'failed' : 'unknown', cls = t.ok === false ? 'bad' : word === 'unknown' ? 'miss' : null;
            return el('div', { class: 'row' }, el('span', { class: 'row-main' }, t.name),
              el('span', { class: 'row-sub' }, el('span', { class: cls }, word), ' · ' + (B.ago(t.at) || 'at an unknown time'),
                ' · ', el('code', { class: 'commit' }, String(t.commit || '') || 'unknown')));
          }))));
      }
    }
    if (mq) {
      if (mq.addEventListener) mq.addEventListener('change', render);
      else if (mq.addListener) mq.addListener(render);
    }
    window.addEventListener('hashchange', function () { open(hash(), true); });
    render();
  });
})();