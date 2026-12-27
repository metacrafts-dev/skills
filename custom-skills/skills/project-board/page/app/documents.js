/* Documents: the grouped list with search on the left, the reader on the right. */
(function () {
  'use strict';
  var B = window.BOARD, el = B.el, texts = {}, diagrams = [], md = null, listRoot = null, current = '', q = '', opened = {};
  var NAMES = { runbook: 'Runbooks', plan: 'Plans', decision: 'Decisions', architecture: 'Architecture', research: 'Research', guide: 'Guides' };
  var DANGER = [
    [/(^|[^a-z])rm([^a-z]|$)/i, 'deletes files'],
    [/(^|[^a-z])drop([^a-z]|$)/i, 'drops a table'],
    [/(^|[^a-z])delete([^a-z]|$)/i, 'deletes data'],
    [/(^|[^a-z])prune([^a-z]|$)/i, 'removes old data'],
    [/(^|[^a-z])deploy([^a-z]|$)/i, 'changes the live app'],
    [/(^|[^a-z])restore([^a-z]|$)/i, 'replaces current data'],
    [/(^|[^a-z])reset([^a-z]|$)/i, 'throws away changes'],
    [/down\s+-v/, 'removes stored data'],
    [/--force/, 'does not ask first'],
    [/<[^>]+>/, 'has a placeholder to fill in']
  ];
  function script(src, done) {
    var s = document.createElement('script');
    s.src = src;
    s.onload = function () { done(true); };
    s.onerror = function () { done(false); };
    document.head.appendChild(s);
  }
  function hash() { try { return decodeURIComponent(window.location.hash.slice(1)); } catch (e) { return ''; } }
  function docs() { return (B.docs || []).filter(function (d) { return d && d.id; }); }
  function danger(text) {
    var hits = DANGER.filter(function (d) { return d[0].test(text); }).map(function (d) { return d[1]; });
    if (!hits.length) return '';
    return hits.length > 2 ? hits.slice(0, -1).join(', ') + ' and ' + hits[hits.length - 1] : hits.join(' and ');
  }
  function fail(d, note) {
    var box = el('div', { class: 'mermaid' });
    if (note) box.appendChild(el('p', { class: 'miss' }, note));
    box.appendChild(el('pre', null, el('code', null, d.src)));
    d.box.replaceWith(box); d.box = box;
  }
  function draw() {
    var m = window.mermaid;
    if (!m) return;
    var css = getComputedStyle(document.documentElement), v = function (n) { return css.getPropertyValue(n).trim(); };
    var paper = v('--page'), ink = v('--text'), track = v('--track'), rule = v('--line');
    m.initialize({
      startOnLoad: false, securityLevel: 'strict', suppressErrorRendering: true, theme: B.dark() ? 'dark' : 'default', fontFamily: '"Readex Pro", system-ui, sans-serif',
      themeVariables: { // the drawing takes the page colours, so that no colour on it means nothing
        background: paper, primaryColor: paper, primaryTextColor: ink, primaryBorderColor: track, secondaryColor: paper, tertiaryColor: paper,
        mainBkg: paper, nodeBorder: track, nodeTextColor: ink, clusterBkg: paper, clusterBorder: rule,
        lineColor: track, textColor: ink, edgeLabelBackground: paper
      }
    });
    diagrams.forEach(function (d, i) {
      if (d.done) return;
      d.done = true;
      m.render('board-diagram-' + i, d.src).then(function (out) {
        var parsed = new DOMParser().parseFromString(out.svg, 'text/html'), node = parsed.body.firstChild;
        if (!node || node.nodeName.toLowerCase() !== 'svg') { fail(d); return; }
        var vb = node.getAttribute('viewBox'), size = vb ? vb.trim().split(/[\s,]+/) : [];
        if (size.length === 4 && +size[2] > 0 && +size[3] > 0) { // natural size: mermaid otherwise scales the drawing down to the column until its words are too small to read
          node.setAttribute('width', size[2]);
          node.setAttribute('height', size[3]);
          node.style.maxWidth = 'none';
        }
        d.box.textContent = '';
        d.box.appendChild(document.importNode(node, true));
      }, function () { fail(d); });
    });
  }
  function diagram(pre, src) {
    var d = { box: el('div', { class: 'mermaid' }, src), src: src, done: false };
    pre.replaceWith(d.box);
    diagrams.push(d);
    if (window.mermaid) draw(); else script('lib/mermaid.min.js', function (ok) { if (ok) draw(); else fail(d, 'The diagram program is not loaded yet.'); });
  }
  function render(body, src) {
    var box = el('div'); // detached, so that no remote image is requested before it is replaced by its alt text
    if (!md) {
      md = window.markdownit({ html: false, linkify: false });
      md.validateLink = function () { return true; }; // every destination is checked below against B.safeUrl
      md.renderer.rules.image = function (tokens, idx, options, env, self) { // a remote image is never requested: its alt text is shown
        var t = tokens[idx], src = t.attrGet('src') || '', alt = self.renderInlineAsText(t.children, options, env);
        if ((/^[a-z][a-z0-9+.-]*:/i.test(src) && !/^data:/i.test(src)) || src.charAt(0) === '/') return '<span class="miss">' + md.utils.escapeHtml(alt || 'image') + '</span>';
        t.attrs[t.attrIndex('alt')][1] = alt;
        return self.renderToken(tokens, idx, options);
      };
    }
    box.innerHTML = md.render(src); // the one place where rendered HTML is inserted
    box.querySelectorAll('h1,h2,h3,h4,h5').forEach(function (h) { // keep one h1 per page
      var n = el('h' + (+h.tagName.charAt(1) + 1));
      while (h.firstChild) n.appendChild(h.firstChild);
      h.replaceWith(n);
    });
    box.querySelectorAll('a[href]').forEach(function (a) {
      var u = B.safeUrl(a.getAttribute('href'));
      if (u) { a.setAttribute('href', u); a.setAttribute('rel', 'noopener noreferrer'); }
      else a.replaceWith(document.createTextNode(a.textContent));
    });
    box.querySelectorAll('img').forEach(function (img) {
      var s = img.getAttribute('src') || '';
      if ((/^[a-z][a-z0-9+.-]*:/i.test(s) && !/^data:/i.test(s)) || s.slice(0, 2) === '//') {
        img.replaceWith(el('span', { class: 'miss' }, img.getAttribute('alt') || 'image'));
      }
    });
    box.querySelectorAll('table').forEach(function (t) { var w = el('div', { class: 'tablewrap' }); t.replaceWith(w); w.appendChild(t); });
    box.querySelectorAll('pre').forEach(function (pre) {
      var code = pre.querySelector('code'), text = code ? code.textContent : pre.textContent, wrap, live, copy, warn, host = pre.parentNode, next = pre.nextSibling;
      if (code && /language-mermaid/.test(code.className)) { diagram(pre, text); return; }
      warn = danger(text);
      if (warn) pre.parentNode.insertBefore(el('p', { class: 'warn' }, 'Careful: this command ' + warn + '.'), pre);
      live = el('span', { class: 'live', role: 'status' });
      copy = el('button', { class: 'btn', type: 'button' }, 'Copy');
      copy.onclick = function () { B.copy(text, live); };
      wrap = el('div', { class: 'code' }, el('div', { class: 'code-tools' }, live, copy), pre); // the block scrolls sideways inside its own tinted box, with Copy at its upper right
      host.insertBefore(wrap, next);
    });
    B.autoDir(box, 'p,h1,h2,h3,h4,h5,h6,li,dt,dd,td,th,blockquote,pre,figcaption,summary');
    body.appendChild(box);
  }
  function paint(body, id) {
    body.textContent = '';
    if (texts[id] === null) { body.appendChild(el('p', { class: 'miss' }, 'This document could not be loaded (data/docs/' + id + '.js).')); return; }
    render(body, texts[id]);
  }

  // One closed group with its count; runbooks stand open, a search opens the groups that match.
  function group(key, title, rows, isOpen, emptyText) {
    var box = el('details', { class: 'side', open: isOpen });
    box.ontoggle = function () { if (!q) opened[key] = box.open; };
    box.appendChild(el('summary', null, title, el('span', { class: 'count' }, String(rows.length))));
    box.appendChild(rows.length ? el('div', { class: 'rows' }, rows) : el('p', { class: 'empty' }, emptyText));
    return box;
  }
  function docRow(d) {
    return el('a', { class: 'row', href: '#' + encodeURIComponent(d.id), 'aria-current': d.id === current ? 'true' : null },
      el('span', { class: 'row-main' }, d.title), el('span', { class: 'row-sub' }, d.line));
  }
  function noteRow(n) {
    return el('div', { class: 'row' }, el('span', { class: 'row-main' }, n.text),
      el('span', { class: 'row-sub' }, n.kind === 'task' ? 'task, ' + (n.done ? 'done' : 'not done') : 'note', ' · ' + (B.ago(n.at) || 'no date')));
  }
  function drawList() {
    var hits = docs().filter(function (d) {
      return !q || (String(d.title) + ' ' + (d.line || '') + ' ' + (texts[d.id] || '')).toLowerCase().indexOf(q) > -1;
    });
    var order = [], by = {}, notes = (B.notes || []).filter(function (n) { return !q || (String(n.text) + ' ' + (n.kind || '')).toLowerCase().indexOf(q) > -1; });
    hits.forEach(function (d) {
      var k = String(d.purpose || 'other');
      if (!by[k]) { by[k] = []; order.push(k); }
      by[k].push(d);
    });
    order.sort(function (a, b) { return (b === 'runbook') - (a === 'runbook'); });
    listRoot.textContent = '';
    if (!hits.length) listRoot.appendChild(el('p', { class: 'empty' }, q ? 'No document found for “' + q + '”.' : 'No documents yet.'));
    order.forEach(function (k) {
      var title = NAMES[k] || k.charAt(0).toUpperCase() + k.slice(1) + 's';
      listRoot.appendChild(group(k, title, by[k].map(docRow), q ? true : (k in opened ? opened[k] : k === 'runbook'), 'No documents yet.'));
    });
    if (notes.length || !q) listRoot.appendChild(group('notes', 'Side notes and side tasks', notes.map(noteRow), q ? true : opened.notes === true, 'No side notes or tasks.'));
    var denied = B.meta && typeof B.meta.deniedDocs === 'number' && isFinite(B.meta.deniedDocs) ? Math.floor(B.meta.deniedDocs) : 0;
    if (denied > 0) listRoot.appendChild(el('p', { class: 'denied' }, denied + (denied === 1 ? ' file is left out on purpose.' : ' files are left out on purpose.')));
    B.autoDir(listRoot);
  }

  function open(id, move) {
    var reader = document.querySelector('[data-reader]'), d = docs().filter(function (x) { return x.id === id; })[0];
    var body = el('div', { class: 'doc-body' });
    current = d && /^[A-Za-z0-9_-]+$/.test(d.id) ? d.id : '';
    reader.textContent = '';
    reader.setAttribute('aria-label', d ? String(d.title) : 'Document');
    if (!current) { var gone = id && /^[A-Za-z0-9_-]+$/.test(id); reader.appendChild(el('p', { class: 'empty' }, !id ? 'Choose a document to read.' : gone ? 'This document is no longer on the board.' : 'No document found for “' + id + '”.')); }
    else {
      var head = el('p', { class: 'doc-meta' },
        d.path ? el('code', null, d.path) : el('span', { class: 'plain' }, 'Put together by the script from the project\'s own files.'));
      if (d.ref) { head.appendChild(document.createTextNode(' · ')); head.appendChild(el('code', null, d.ref)); }
      if (d.updated) { var changed = B.ago(d.updated); if (changed) head.appendChild(document.createTextNode(' · changed ' + changed)); }
      reader.appendChild(head);
      if (d.risky) reader.appendChild(el('p', { class: 'doc-meta' }, 'Has commands that can delete or deploy.'));
      reader.appendChild(body);
      if (texts[current] !== undefined) paint(body, current);
      else {
        body.appendChild(el('p', { class: 'empty' }, 'Loading…'));
        script('data/docs/' + current + '.js', function (ok) {
          texts[current] = ok && B.doc && typeof B.doc[current] === 'string' ? B.doc[current] : null;
          if (current === d.id) paint(body, current);
          drawList();
        });
      }
    }
    drawList();
    if (move) { reader.scrollIntoView(); reader.focus(); }
  }

  B.ready(function () {
    var box = document.querySelector('[data-search]');
    listRoot = document.querySelector('[data-doclist]');
    if (!listRoot || !document.querySelector('[data-reader]')) return;
    if (box) box.oninput = function () { q = box.value.trim().toLowerCase(); drawList(); };
    window.addEventListener('hashchange', function () { open(hash(), true); });
    B.onTheme(function () { diagrams.forEach(function (d) { d.done = false; }); draw(); });
    open(hash() || (docs()[0] || {}).id || '', false);
  });
})();