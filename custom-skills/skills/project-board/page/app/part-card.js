/* The card of one part: goal, state with evidence, bug, conflict, steps, neighbours, links. */
(function () {
  'use strict';
  var B = window.BOARD, el = B.el;

  function fact(dl, key, value) { dl.appendChild(el('dt', null, key)); dl.appendChild(el('dd', null, value)); }
  function stateWords(p) {
    var w = el('span', { class: 'st-state' }), note = p.stateNote, st = p.state;
    if (B.broken(p)) {
      w.appendChild(el('span', { class: 'bad' }, 'broken'));
      if (note) w.appendChild(document.createTextNode(' · ' + note));
    } else {
      if (note && (st === 'merged' || st === 'completed' || st === 'released') && !(st === 'merged' && note === 'partly merged')) w.appendChild(document.createTextNode(st + ' · ' + note));
      else w.appendChild(document.createTextNode(B.stateWord(p)));
      if (p.bug) { w.appendChild(document.createTextNode(' · ')); w.appendChild(el('span', { class: 'bad' }, 'has a bug')); }
    }
    return w;
  }

  B.partCard = function (p) {
    var c = el('article', { class: 'card' }), dl = el('dl', { class: 'facts' }), dl2 = el('dl', { class: 'facts' });
    var before = (p.after || []).map(B.partName).filter(Boolean);
    var waits = (B.parts || []).filter(function (q) { return (q.after || []).indexOf(p.id) > -1; }).map(function (q) { return q.name; });
    var steps = p.steps || [], links = (p.links || []).filter(function (l) { return l && l.label; });
    var bug = p.bug && p.bug.what ? p.bug : null, broken = B.broken(p);
    c.appendChild(el('h3', { class: 'card-q' }, p.name));
    if (p.goal) c.appendChild(el('p', { class: 'goal' }, p.goal));
    if (bug) {
      c.appendChild(el('p', { class: broken ? 'bad' : null }, (broken ? 'Broken: ' : 'Has a bug: ') + bug.what +
        (bug.since ? ' Known for ' + (B.ago(bug.since) || 'an unknown time').replace(/ ago$/, '') : '') + '.',
        bug.label ? [' ', B.link(bug.label, bug.url)] : null));
    }
    if (p.conflict) c.appendChild(el('p', { class: 'needline' }, 'Two sources disagree: ' + p.conflict));
    if (p.tests === 'passed' || p.tests === 'failed' || p.tests === 'unknown') {
      c.appendChild(el('p', { class: p.tests === 'failed' ? 'bad' : p.tests === 'unknown' ? 'miss' : null }, 'tests ' + p.tests));
    }
    fact(dl, 'State', [stateWords(p), '. ', p.evidence || el('span', { class: 'miss' }, 'no evidence yet')]);
    fact(dl, 'Last moved', B.ago(p.moved) || el('span', { class: 'miss' }, 'not known'));
    c.appendChild(dl);
    if (steps.length) {
      c.appendChild(el('div', null, el('h4', { class: 't' }, 'Steps'),
        el('ol', { class: 'steps' }, steps.map(function (s) {
          var word = s.counted === null ? 'planning' : (s.state || 'state not known');
          return el('li', null, el('span', null, s.name), el('span', { class: 'step-state' }, word));
        }))));
    }
    fact(dl2, 'Needs first', before.length ? before.join(', ') : 'nothing');
    fact(dl2, 'Waiting for this part', waits.length ? waits.join(', ') : 'nothing');
    if (links.length) fact(dl2, 'Links', links.map(function (l, i) { return [i ? ', ' : null, B.link(l.label, l.url)]; }));
    c.appendChild(dl2);
    return c;
  };
})();