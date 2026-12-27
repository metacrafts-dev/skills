/* The unfolded card of a waiting item: what is going on, words, options or steps, advice, copy buttons, then the rest. */
(function () {
  'use strict';
  var B = window.BOARD, el = B.el, SHOWN = 6, ALL = 8;
  var UNDO = { easy: 'Easy to undo', hard: 'Hard to undo', never: 'Cannot be undone' };

  function t(text) { return el('h4', { class: 't' }, text); }
  function fact(dl, key, value) { dl.appendChild(el('dt', null, key)); dl.appendChild(el('dd', null, value)); }
  function put(c, node) { if (node) c.appendChild(node); } // a block that has nothing to show stays out

  function words(item) {
    var keys = Object.keys(item.terms || {}), all = keys.length > ALL, more = null, dl;
    if (!keys.length) return null;
    dl = el('dl', { class: 'terms' }, keys.map(function (k, i) {
      return el('div', { class: 'term', hidden: all && i >= SHOWN }, el('dt', null, k), el('dd', null, item.terms[k]));
    }));
    if (all) {
      more = el('button', { class: 'btn', type: 'button' }, 'and ' + (keys.length - SHOWN) + ' more words');
      more.onclick = function () {
        dl.querySelectorAll('.term').forEach(function (d) { d.hidden = false; });
        more.parentNode.removeChild(more);
      };
    }
    return el('div', null, t('Words'), dl, more ? el('p', null, more) : null);
  }

  function options(item) {
    return el('div', { class: 'opts' }, (item.options || []).map(function (o) {
      return el('div', { class: item.pick === o.id ? 'opt pick' : 'opt' },
        el('p', { class: 'opt-do' }, el('span', { class: 'opt-id' }, o.id + '.'), o.do),
        o.gain ? el('p', { class: 'gain' }, '+ ' + o.gain) : null,
        o.cost ? el('p', { class: 'cost' }, '− ' + o.cost) : null);
    }));
  }

  // "My advice" with its reason for a decision; for an action, or a decision without a pick, only "Why".
  function advice(item, pick) {
    var from = item.adviceFrom && item.adviceFrom.label ? item.adviceFrom : null;
    if (!pick && !item.because) return null;
    return el('div', null, t(pick ? 'My advice' : 'Why'),
      pick ? el('p', { class: 'opt-do' }, pick.do) : null,
      item.because ? el('p', { class: 'because' }, pick ? el('strong', null, 'Why this advice. ') : null, item.because) : null,
      pick ? el('p', { class: 'row-sub' }, from ? ['From: ', B.link(from.label, from.url)] : '(written for this board, not from your documents)') : null);
  }

  function copies(item, live) {
    var row = el('p', { class: 'copyrow' });
    function button(label, text) {
      var b = el('button', { class: 'btn', type: 'button' }, label);
      b.onclick = function () { B.copy(text, live); };
      row.appendChild(b);
    }
    if (item.kind === 'action') button('Copy "done" for the chat', 'Done: ' + item.id);
    else (item.options || []).forEach(function (o) { button('Copy answer ' + o.id, 'Answer to ' + item.id + ': ' + o.id); });
    row.appendChild(live);
    return row;
  }

  function rest(item, src) {
    var dl = el('dl', { class: 'facts' });
    fact(dl, 'What it blocks', (item.blocks || []).length ? item.blocks.join(', ') : 'nothing');
    fact(dl, 'Undo', UNDO[item.undo] || el('span', { class: 'miss' }, 'not known'));
    if ((item.about || []).length) fact(dl, 'About', item.about.map(function (a, i) { return [i ? ', ' : null, B.link(a.label, a.url)]; }));
    fact(dl, 'Asked', B.ago(item.asked) || el('span', { class: 'miss' }, 'unknown'));
    fact(dl, 'Source', src ? B.link(src.label, src.url) : el('span', { class: 'miss' }, 'not known'));
    return dl;
  }

  B.card = function (item) {
    var c = el('article', { class: 'card' }), live = el('span', { class: 'live', role: 'status' });
    var opts = item.options || [], steps = item.steps || [], action = item.kind === 'action';
    var pick = opts.filter(function (o) { return o.id === item.pick; })[0] || null, src = item.source && item.source.label ? item.source : null;
    if (item.full === false) {
      var missing = item.missing || [], box = el('div', { class: 'notfull' }, el('p', { class: 'miss' }, 'Not fully explained yet'));
      if (missing.length) box.appendChild(el('ul', { class: 'misses' }, missing.map(function (m) { return el('li', { class: 'miss' }, m); })));
      c.appendChild(box);
    }
    if (item.explain) c.appendChild(el('div', null, t('What is going on'), el('p', null, item.explain)));
    if (item.maybeAnswered) c.appendChild(el('p', { class: 'needline' }, 'Maybe answered: ' + item.maybeAnswered));
    if (action) {
      put(c, advice(item, null));
      put(c, words(item));
      c.appendChild(el('div', null, t('Steps'), steps.length ? el('ol', { class: 'steps' }, steps.map(function (s) { return el('li', null, s); })) : el('p', { class: 'empty' }, 'No steps are written down yet.')));
    } else {
      put(c, words(item));
      c.appendChild(opts.length ? options(item) : el('p', { class: 'empty' }, 'No options are written down yet.'));
      put(c, advice(item, pick));
    }
    c.appendChild(copies(item, live));
    c.appendChild(rest(item, src));
    return c;
  };
})();