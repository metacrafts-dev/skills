/* The project list: one row per project on this computer, from projects.js. */
(function () {
  'use strict';
  var B = window.BOARD, el = B.el;

  function needWord(n) {
    n = Math.max(0, parseInt(n, 10) || 0);
    if (!n) return 'Nothing needs you';
    return n + (n === 1 ? ' thing needs you' : ' things need you');
  }
  function row(p) {
    var slug = typeof p.slug === 'string' ? p.slug : '';
    var href = B.safeUrl(slug ? slug + '/index.html' : '');
    var age = p.generated ? (B.ago(p.generated, Date.now()) || 'at an unknown time') : el('span', { class: 'miss' }, 'no facts time');
    var body = [el('span', { class: 'row-main' }, p.name || slug || 'Project'), el('span', { class: 'row-sub' }, needWord(p.waiting), ' · ', age)];
    return href ? el('a', { class: 'row', href: href }, body) : el('div', { class: 'row' }, body);
  }
  function draw(root, list) {
    root.textContent = '';
    if (!list.length) { root.appendChild(el('p', { class: 'empty' }, 'No projects yet.')); return; }
    list.forEach(function (p) { if (p && typeof p === 'object') root.appendChild(row(p)); });
    B.autoDir(root);
  }

  B.ready(function () {
    var root = document.querySelector('[data-projects]');
    if (!root) return;
    var s = el('script', { src: 'projects.js' });
    s.onload = function () { draw(root, Array.isArray(window.BOARD_PROJECTS) ? window.BOARD_PROJECTS : []); };
    s.onerror = function () { root.appendChild(el('p', { class: 'empty' }, 'The project list could not be loaded.')); };
    document.head.appendChild(s);
  });
})();
