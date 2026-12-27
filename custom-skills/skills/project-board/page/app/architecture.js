/* The architecture: layers of components, each with the counted steps of its parts. */
(function () {
  'use strict';
  var B = window.BOARD, el = B.el;

  function layers() { return B.architecture || []; }

  function hash() { try { return decodeURIComponent(window.location.hash.slice(1)); } catch (e) { return ''; } }

  // Every part that sits in at least one component, once, in the order of the data.
  function usedIds() {
    var seen = {}, out = [];
    layers().forEach(function (layer) {
      (layer.components || []).forEach(function (c) {
        (c.parts || []).forEach(function (id) {
          if (id && !seen[id]) { seen[id] = true; out.push(id); }
        });
      });
    });
    return out;
  }

  // The counted steps of one part: a step that only plans does not count.
  function counted(p) {
    var total = 0, done = 0;
    ((p && p.steps) || []).forEach(function (s) {
      if (!s || s.counted === null) return;
      total++;
      if (s.counted === true) done++;
    });
    return { total: total, done: done };
  }

  function hasBug(c) {
    return (c.parts || []).some(function (id) { var p = B.part(id); return !!(p && p.bug); });
  }

  function subLine(c) {
    var words = [];
    if (c.inUse) words.push('in use');
    if (c.percent !== null && c.percent !== undefined) words.push(c.percent + '% · ' + c.done + ' of ' + c.total + ' steps');
    if (!words.length) words.push('no steps yet');
    var line = el('span', { class: 'comp-sub' }, words.join(' · '));
    if (hasBug(c)) {
      line.appendChild(document.createTextNode(' · '));
      line.appendChild(el('span', { class: 'bad' }, 'has a bug'));
    }
    return line;
  }

  function button(c) {
    var kids = [el('span', { class: 'comp-name' }, c.name)];
    if (c.percent !== null && c.percent !== undefined) {
      kids.push(el('span', { class: 'bar', 'aria-hidden': 'true' }, el('i', { style: 'width:' + c.percent + '%' })));
    }
    kids.push(subLine(c));
    return el('button', { class: 'comp', type: 'button', 'data-comp': c.id, 'aria-expanded': 'false', 'aria-controls': 'arch-' + c.id }, kids);
  }

  function stepWord(s) {
    if (s.counted === null) return 'planning, not counted';
    if (s.state === 'done' && s.counted === false) return 'ticket still open';
    return s.state || 'state not known';
  }

  function panel(c) {
    var card = el('div', { class: 'card' });
    if (c.what) card.appendChild(el('p', null, c.what));
    (c.parts || []).forEach(function (id) {
      var p = B.part(id);
      if (!p) return;
      card.appendChild(el('h3', { class: 't' }, el('a', { href: 'roadmap.html#' + encodeURIComponent(p.id || '') }, p.name)));
      card.appendChild(el('p', { class: 'comp-state' }, B.stateWords(p)));
      var steps = p.steps || [];
      if (steps.length) {
        card.appendChild(el('ol', { class: 'steps' }, steps.map(function (s) {
          return el('li', null, el('span', null, s.name), el('span', { class: 'step-state' }, stepWord(s)));
        })));
      }
    });
    var docs = (c.docs || []).filter(function (d) { return d && d.label; });
    if (docs.length) {
      var line = el('p', { class: 'comp-docs' }, 'Documents: ');
      docs.forEach(function (d, i) {
        if (i) line.appendChild(document.createTextNode(', '));
        line.appendChild(B.link(d.label, d.url));
      });
      card.appendChild(line);
    }
    return el('div', { class: 'unfold', id: 'arch-' + c.id, hidden: true }, card);
  }

  B.ready(function () {
    var box = document.querySelector('[data-layers]'), loose = document.querySelector('[data-loose]');
    if (!box) return;
    var openId = '';

    function btnOf(id) { return box.querySelector('[data-comp="' + id.replace(/["\\]/g, '\\$&') + '"]'); }
    function panelOf(id) { return document.getElementById('arch-' + id); }
    function known(id) {
      return layers().some(function (layer) { return (layer.components || []).some(function (c) { return c.id === id; }); });
    }

    // One open panel at a time; it sits below the grid of its layer.
    function setOpen(id, scroll) {
      var prev = openId ? panelOf(openId) : null, prevBtn = openId ? btnOf(openId) : null;
      if (prev) { prev.classList.remove('open'); prev.hidden = true; }
      if (prevBtn) prevBtn.setAttribute('aria-expanded', 'false');
      openId = known(id) && btnOf(id) ? id : '';
      var btn = openId ? btnOf(id) : null;
      var panel = openId ? panelOf(id) : null;
      if (btn && panel) {
        btn.setAttribute('aria-expanded', 'true');
        panel.hidden = false;
        void panel.offsetWidth;
        panel.classList.add('open');
        if (scroll) { btn.focus({ preventScroll: true }); btn.scrollIntoView(); }
      }
      try { window.history.replaceState(null, '', openId ? '#' + encodeURIComponent(openId) : window.location.pathname + window.location.search); } catch (e) { /* some file pages refuse */ }
    }

    layers().forEach(function (layer) {
      var comps = layer.components || [];
      box.appendChild(el('h2', { class: 't' }, layer.name || layer.id));
      box.appendChild(el('div', { class: 'compgrid' }, comps.map(button)));
      box.appendChild(el('div', { class: 'comp-panels' }, comps.map(panel)));
    });

    if (loose) {
      var used = {};
      usedIds().forEach(function (id) { used[id] = true; });
      var names = (B.parts || []).filter(function (p) { return p && p.id && !used[p.id]; }).map(function (p) { return p.name; });
      if (layers().length && names.length) { loose.textContent = 'Not counted here: ' + names.join(', ') + '.'; loose.hidden = false; }
    }

    var lead = document.querySelector('[data-lead]');
    if (lead) {
      if (!layers().length) { lead.textContent = 'The components of this project are not described yet.'; }
      else {
        var total = 0, done = 0;
        usedIds().forEach(function (id) { var c = counted(B.part(id)); total += c.total; done += c.done; });
        lead.textContent = total
          ? done + ' of ' + total + ' steps of the first version are merged: ' + Math.floor(done * 100 / total) + '%.'
          : 'No step is counted yet.';
      }
    }

    box.addEventListener('click', function (e) {
      var b = e.target.closest ? e.target.closest('[data-comp]') : null;
      if (!b) return;
      var id = b.getAttribute('data-comp');
      setOpen(id === openId ? '' : id, false);
    });
    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape' || !openId) return;
      var btn = btnOf(openId);
      setOpen('', false);
      if (btn) btn.focus();
    });
    window.addEventListener('hashchange', function () { if (hash()) setOpen(hash(), true); });
    if (hash()) setOpen(hash(), true);
  });
})();
