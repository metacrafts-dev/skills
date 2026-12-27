/* What comes next: the rest of the big sentence and the next planned parts of the core line as a short vertical track. */
(function () {
  'use strict';
  var B = window.BOARD, el = B.el;

  B.ready(function () {
    var head = document.querySelector('[data-big-next]'), root = document.querySelector('[data-next]');
    var lanes = B.laneList(), parts = B.parts || [], line = B.coreLine(), coreId = lanes.length ? lanes[0].id : '';
    var n = parts.filter(function (p) { return p.state === 'building' || p.state === 'in review'; }).length;
    var planned = line.filter(function (p) { return !B.done(p) && !B.active(p); }).slice(0, 3);
    var next = planned[0] || parts.filter(function (p) { return !B.done(p) && !B.active(p); })[0];

    // Parts outside the core that can start as soon as core part i is finished.
    function starters(i) {
      var x = line[i];
      if (!x) return [];
      return parts.filter(function (p) {
        var after = p.after || [], k, j;
        if (p.lane === coreId || after.indexOf(x.id) < 0) return false;
        for (k = 0; k < after.length; k++) {
          if (after[k] === x.id) continue;
          j = line.indexOf(B.part(after[k]));
          if (j < 0 || j > i) return false;
        }
        return true;
      }).map(function (p) { return p.name; });
    }
    function second(p) {
      var i = line.indexOf(p), names = starters(i), then = names.length ? names.slice(0, 3).join(', ') + (names.length > 3 ? ' and ' + (names.length - 3) + ' more' : '') : '';
      return (i > 0 ? 'after ' + line[i - 1].name : 'first on the line') + (then ? ' · then ' + then : '');
    }
    function station(p) {
      return el('li', { class: 'st' }, el('a', { href: 'roadmap.html#' + encodeURIComponent(p.id || '') },
        B.mark(p), el('span', { class: 'st-name' }, p.name), el('span', { class: 'st-sub' }, second(p))));
    }

    if (head) {
      if (n) head.appendChild(el('a', { href: 'roadmap.html' }, String(n)));
      head.appendChild(document.createTextNode(n ? (n === 1 ? ' part is' : ' parts are') + ' being built. ' : 'Nothing is being built. '));
      if (next) {
        head.appendChild(document.createTextNode('Next: '));
        head.appendChild(el('a', { href: 'roadmap.html#' + encodeURIComponent(next.id || '') }, next.name));
        head.appendChild(document.createTextNode('.'));
      } else if (parts.length) head.appendChild(document.createTextNode('Nothing is planned next.'));
    }
    if (!root) return;
    if (!planned.length) {
      root.appendChild(el('p', { class: 'empty' }, line.length ? 'No part is planned on the core line.' : 'The core line has no stations yet.'));
      return;
    }
    root.appendChild(el('ol', { class: 'vline' }, planned.map(station)));
  });
})();