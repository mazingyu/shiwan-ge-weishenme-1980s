/* 十万个为什么 · 电子版阅读器：目录 / 拼音 / 注记分层 / 跨学科关联 / 当代科学进展 */
(function () {
  'use strict';
  var M = window.SWHY_MANIFEST, C = window.SWHY_CONCEPTS, CAT = window.SWHY_CATALOG;
  var $ = function (id) { return document.getElementById(id); };
  var state = { v: M.builtIds[0], n: 22, py: 1, size: 2, notes: 1, kids: 1, toc: 1 };
  var legacyPage = 0;
  var conceptMap = {};
  C.concepts.forEach(function (c) { conceptMap[c.id] = c; });
  var volCache = {}, searchData = null, loadingSearch = null, progressOpen = false;

  /* 阅读主题：纸 / 白，记忆在本机（与静态书页共用同一个键） */
  var THEME_KEY = 'swhy-site-theme', themeBtn = null;
  function applyTheme(t) {
    document.documentElement.dataset.theme = t;
    if (themeBtn) themeBtn.textContent = t === 'paper' ? '白' : '纸';
    try { localStorage.setItem(THEME_KEY, t); } catch (e) { /* 隐私模式等 */ }
  }
  try { applyTheme(localStorage.getItem(THEME_KEY) === 'paper' ? 'paper' : 'white'); }
  catch (e) { applyTheme('white'); }

  /* ADHD 友好阅读：无衬线排版优化 + 视觉引导（段落聚焦 / 阅读尺），与静态书页共用存储键 */
  var ADHD_KEY = 'swhy-adhd', GUIDE_KEY = 'swhy-adhd-guide', IMM_KEY = 'swhy-adhd-immersive';
  var adhd = { on: false, guide: 'off', immersive: false };
  var adhdBtn = null, guideBtn = null, immBtn = null, ruler = null;
  var focusedP = null;
  var GUIDE_LABELS = { off: '关', focus: '段落聚焦', ruler: '阅读尺' };
  try {
    adhd.on = localStorage.getItem(ADHD_KEY) === '1';
    adhd.immersive = localStorage.getItem(IMM_KEY) === '1';
    var g0 = localStorage.getItem(GUIDE_KEY);
    adhd.guide = (g0 === 'focus' || g0 === 'ruler') ? g0 : 'off';
  } catch (e) { /* 隐私模式等 */ }
  function ensureRuler() {
    if (ruler) return ruler;
    ruler = document.createElement('div');
    ruler.className = 'adhd-ruler';
    ruler.id = 'adhd-ruler';
    document.body.appendChild(ruler);
    return ruler;
  }
  function sizeRuler() {
    if (!ruler) return;
    var c = $('content');
    var lh = c ? parseFloat(getComputedStyle(c).lineHeight) || 60 : 60;
    ruler.style.height = Math.round(lh * 1.9) + 'px';
  }
  function moveRuler(y) {
    var el = ensureRuler();
    var h = el.offsetHeight || 100;
    el.style.transform = 'translateY(' + Math.max(0, Math.round(y - h / 2)) + 'px)';
    el.dataset.pos = '1';
    el.classList.toggle('show', adhd.guide === 'ruler');
  }
  /* ---------- 语义锚点：摘要结论/转折词（琥珀）、核心实体（深蓝） ---------- */
  function baseTextOf(node) {
    if (node.nodeType === 3) return node.nodeValue || '';
    if (node.nodeType !== 1) return '';
    var tag = node.tagName;
    if (tag === 'RT' || tag === 'WBR') return '';
    var s = '';
    for (var i = 0; i < node.childNodes.length; i++) s += baseTextOf(node.childNodes[i]);
    return s;
  }
  function paraUnits(p) {
    var units = [], text = '', pos = 0;
    for (var i = 0; i < p.childNodes.length; i++) {
      var n = p.childNodes[i];
      if (n.nodeType === 1 && (n.tagName === 'WBR' || n.tagName === 'RT')) continue;
      var t = baseTextOf(n);
      if (!t) continue;
      units.push({ node: n, start: pos, end: pos + t.length });
      text += t; pos += t.length;
    }
    return { text: text, units: units };
  }
  function wrapAdhdRange(p, s, e, cls) {
    var info = paraUnits(p), units = info.units, over = [];
    for (var i = 0; i < units.length; i++) {
      var u = units[i];
      if (u.end <= s || u.start >= e) continue;
      var node = u.node;
      if (node.nodeType === 3) {
        var a = Math.max(0, s - u.start), b = Math.min(node.nodeValue.length, e - u.start);
        if (a > 0) { node = node.splitText(a); b -= a; }
        if (b < node.nodeValue.length) node.splitText(b);
        over.push(node);
      } else {
        over.push(node);
      }
    }
    if (!over.length) return;
    var first = over[0], last = over[over.length - 1];
    var span = document.createElement('span');
    span.className = 'adhd-mark ' + cls;
    p.insertBefore(span, first);
    var cur = first;
    while (cur) {
      var nxt = cur.nextSibling;
      span.appendChild(cur);
      if (cur === last) break;
      cur = nxt;
    }
  }
  function conclusionClause(text, summary) {
    var s = String(summary || '').replace(/[。！？；，、\s…]+$/, '');
    if (s.length < 8) return null;
    var i = text.indexOf(s.slice(0, 24));
    if (i < 0) return null;
    var end = text.indexOf('。', i);
    var sent = text.slice(i, end > 0 ? end : i + s.length);
    var clauses = sent.split(/[，；：]/).filter(function (c) { return c.length >= 4; });
    if (!clauses.length) return null;
    var pick = null;
    for (var k = 0; k < clauses.length; k++) {
      if (/因为|由于|所以|因此|其实|原来|就是|是指|主要|靠|才能|就会|便能/.test(clauses[k])) { pick = clauses[k]; break; }
    }
    pick = pick || clauses[clauses.length - 1];
    return (pick.length >= 4 && pick.length <= 34) ? pick : null;
  }
  function decorateParagraphs(root, summary, terms, anchors) {
    if (!root) return;
    var ps = root.querySelectorAll('p');
    var sum = String(summary || '');
    var termList = [];
    (terms || []).forEach(function (t) {
      t = String(t || '').trim();
      if (t.length >= 2 && termList.indexOf(t) < 0) termList.push(t);
    });
    anchors = anchors || [];
    var TRANS = /(但是|可是|不过|然而|因此|所以|因而|于是|总之|其实|原来|可见)/g;
    for (var pi = 0; pi < ps.length; pi++) {
      var p = ps[pi];
      if (p.getAttribute('data-adhd-done')) continue;
      p.setAttribute('data-adhd-done', '1');
      var an = anchors[pi] || null;
      if (!an && p.getAttribute('data-anchors')) {
        try { an = JSON.parse(p.getAttribute('data-anchors')); } catch (e) { an = null; }
      }
      var marks = [];
      var marked = function (s, e) {
        for (var k = 0; k < marks.length; k++) if (s < marks[k][1] && e > marks[k][0]) return true;
        return false;
      };
      var info = paraUnits(p);
      var markText = function (str, cls) {
        if (!str || str.length < 2) return 0;
        var idx = 0;
        while (true) {
          info = paraUnits(p);
          var i = info.text.indexOf(str, idx);
          if (i < 0) return 0;
          idx = i + str.length;
          if (marked(i, idx)) continue;
          wrapAdhdRange(p, i, idx, cls);
          marks.push([i, idx]);
          return 1;
        }
      };
      var ambers = [], blues = [];
      if (an) {
        ambers = (an.a || []).slice(0, 3);
        blues = (an.b || []).slice(0, 3);
      } else {
        var cl = conclusionClause(info.text, sum);
        if (cl) ambers.push(cl);
        var m, cc = 0;
        while ((m = TRANS.exec(info.text)) && cc < 2) {
          var ts = m.index, te = ts + m[0].length;
          if (marked(ts, te)) continue;
          ambers.push(m[0]);
          cc++;
        }
        blues = termList.slice(0, 3);
      }
      ambers.forEach(function (str) { markText(str, 'adhd-mark--amber'); });
      var bc = 0;
      blues.forEach(function (str) { if (bc < 3) bc += markText(str, 'adhd-mark--blue'); });
    }
  }
  function markLongParagraphs() {
    var ps = listParagraphs();
    for (var i = 0; i < ps.length; i++) {
      var p = ps[i];
      var lh = parseFloat(getComputedStyle(p).lineHeight) || 40;
      var lines = p.getBoundingClientRect().height / lh;
      p.classList.toggle('adhd-long', lines > 5.35);
    }
  }

  function clearFocus() {
    Array.prototype.forEach.call(document.querySelectorAll('.adhd-focus,.adhd-read,.adhd-unread'), function (p) {
      p.classList.remove('adhd-focus', 'adhd-read', 'adhd-unread');
    });
    focusedP = null;
    document.body.classList.remove('adhd-has-focus');
  }
  function listParagraphs() {
    var c = $('content');
    return c ? [].slice.call(c.querySelectorAll('p')) : [];
  }
  function setFocus(p) {
    var list = listParagraphs();
    var idx = list.indexOf(p);
    if (idx < 0) return;
    for (var i = 0; i < list.length; i++) {
      list[i].classList.remove('adhd-focus', 'adhd-read', 'adhd-unread');
      list[i].classList.add(i === idx ? 'adhd-focus' : (i < idx ? 'adhd-read' : 'adhd-unread'));
    }
    focusedP = p;
    document.body.classList.add('adhd-has-focus');
  }
  function autoFocus() {
    var ps = listParagraphs();
    if (!ps.length) return;
    var main = $('main');
    var mr = main ? main.getBoundingClientRect() : { top: 0, bottom: window.innerHeight, height: window.innerHeight };
    var line = mr.top + mr.height * 0.4;
    var pick = null, bd = 1e9;
    for (var i = 0; i < ps.length; i++) {
      var r = ps[i].getBoundingClientRect();
      if (r.bottom < mr.top + 8 || r.top > mr.bottom - 8) continue;
      var d = (r.top <= line && r.bottom >= line) ? -1 : Math.min(Math.abs(r.top - line), Math.abs(r.bottom - line));
      if (d < bd) { bd = d; pick = ps[i]; }
    }
    if (!pick) pick = ps[0];
    if (pick && pick !== focusedP) setFocus(pick);
  }
  function applyGuide(g) {
    adhd.guide = (g === 'focus' || g === 'ruler') ? g : 'off';
    document.documentElement.dataset.adhdGuide = adhd.guide;
    if (adhd.guide === 'off') clearFocus();
    if (adhd.guide === 'ruler') {
      var el = ensureRuler();
      sizeRuler();
      if (!el.dataset.pos) moveRuler(window.innerHeight * 0.35);
      el.classList.add('show');
    } else if (ruler) {
      ruler.classList.remove('show');
    }
    if (adhd.on && adhd.guide !== 'off' && !focusedP) autoFocus();
    if (guideBtn) {
      guideBtn.textContent = '视觉引导：' + GUIDE_LABELS[adhd.guide];
      guideBtn.className = 'tool' + (adhd.guide !== 'off' ? ' on' : '');
      guideBtn.title = '切换视觉引导：段落聚焦 / 阅读尺 / 关';
    }
    try { localStorage.setItem(GUIDE_KEY, adhd.guide); } catch (e) { /* ignore */ }
    markLongParagraphs();
  }
  function applyImmersive(on) {
    adhd.immersive = !!on;
    document.documentElement.dataset.adhdImmersive = adhd.immersive ? '1' : '';
    if (immBtn) {
      immBtn.textContent = '沉浸长读：' + (adhd.immersive ? '开' : '关');
      immBtn.className = 'tool' + (adhd.immersive ? ' on' : '');
      immBtn.title = '为长段落基础文字叠加极低对比的灰蓝→灰紫渐变';
    }
    try { localStorage.setItem(IMM_KEY, adhd.immersive ? '1' : '0'); } catch (e) { /* ignore */ }
    markLongParagraphs();
  }
  function applyAdhd(on, keepGuide) {
    adhd.on = !!on;
    document.documentElement.dataset.adhd = adhd.on ? '1' : '';
    if (adhdBtn) {
      adhdBtn.textContent = 'ADHD 友好' + (adhd.on ? ' ✓' : '');
      adhdBtn.className = 'tool' + (adhd.on ? ' on' : '');
      adhdBtn.title = adhd.on ? '已开启：无衬线字体、语义焦点着色、窄栏宽行距' : '开启 ADHD 友好排版与语义焦点着色';
    }
    var more = $('btn-more');
    if (more) more.classList.toggle('has-on', adhd.on);
    if (!keepGuide) {
      if (!adhd.on) applyGuide('off');
      else if (adhd.guide === 'off') applyGuide('focus');
    }
    if (adhd.on && adhd.guide !== 'off' && !focusedP) autoFocus();
    if (ruler) sizeRuler();
    try { localStorage.setItem(ADHD_KEY, adhd.on ? '1' : '0'); } catch (e) { /* ignore */ }
    requestAnimationFrame(markLongParagraphs);
  }
  function initAdhd() {
    document.addEventListener('pointermove', function (e) {
      if (adhd.guide === 'ruler') moveRuler(e.clientY);
    }, { passive: true });
    $('content').addEventListener('click', function (e) {
      if (!adhd.on || adhd.guide === 'off') return;
      if (e.target.closest('a')) return;
      var sel = window.getSelection && window.getSelection().toString();
      if (sel) return;
      var p = e.target.closest('p');
      if (!p || !$('content').contains(p)) return;
      if (p === focusedP) clearFocus(); else setFocus(p);
    });
    var tickingF = false;
    $('main').addEventListener('scroll', function () {
      if (tickingF) return;
      tickingF = true;
      requestAnimationFrame(function () {
        tickingF = false;
        if (adhd.on && adhd.guide !== 'off') autoFocus();
      });
    }, { passive: true });
    window.addEventListener('resize', function () {
      if (ruler) sizeRuler();
      markLongParagraphs();
    });
  }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  // 大体积数据（单册正文约 0.8MB、检索索引约 4MB）按构建指纹 stamp 定版本号：
  // stamp 由各册正文哈希而来，数据不变则 URL 不变，浏览器可复用缓存；数据一变 URL 随之变化。
  // 检索索引全部取自已上线册正文，因此同样由 stamp 覆盖。其余小文件仍用页面加载时间戳。
  var STAMPED = /^data\/(vols\/|search\.js$)/;
  function versionOf(src, force) {
    if (force) return String(Date.now());
    if (M.stamp && STAMPED.test(src)) return M.stamp;
    return window.SWHY_VER || '';
  }
  function loadScript(src, force) {
    return new Promise(function (res, rej) {
      var s = document.createElement('script');
      var ver = versionOf(src, force);
      s.src = src + (ver ? '?v=' + ver : '');
      s.onload = res;
      s.onerror = function () { rej(new Error('无法加载 ' + src)); };
      document.head.appendChild(s);
    });
  }
  function volFile(v) {
    var m = /《十万个为什么》(.+)_([12])/.exec(v);
    return 'data/vols/' + (m ? m[1] + '_' + m[2] : v) + '.js';
  }
  function getVol(v) {
    if (volCache[v]) return Promise.resolve(volCache[v]);
    return loadScript(volFile(v)).then(function () {
      volCache[v] = window.SWHY_VOL[v];
      if (!volCache[v]) throw new Error('册数据为空：' + v);
      return volCache[v];
    });
  }
  function volName(v) { return (CAT[v] || {}).name || v; }
  function pdfUrl(v, p) {
    var c = CAT[v]; if (!c) return '#';
    return '../' + encodeURIComponent(c.pdf) + '#page=' + (Number(p) + c.offset);
  }
  function openPdf(v, p) { window.open(pdfUrl(v, p), '_blank'); }
  // 长期开着的标签页可能还停留在旧数据上：回到页面时核对构建指纹
  var checking = false, stampAtLoad = M.stamp || '';
  function checkUpdate() {
    if (checking) return;  // 旧页面可能没有 stamp，也要能检测
    checking = true;
    loadScript('data/manifest.js', true).then(function () {
      checking = false;
      var fresh = window.SWHY_MANIFEST;
      if (!fresh || (fresh.stamp || '') === stampAtLoad) return;
      var b = document.getElementById('update-bar');
      if (!b) {
        b = document.createElement('div'); b.id = 'update-bar';
        b.textContent = '数据已更新，点击刷新到最新版';
        b.onclick = function () { location.reload(); };
        document.body.appendChild(b);
      }
    }).catch(function () { checking = false; /* 离线或尚未构建，忽略 */ });
  }
  function toast(msg) {
    var t = $('toast'); t.textContent = msg; t.classList.add('show');
    clearTimeout(toast._t); toast._t = setTimeout(function () { t.classList.remove('show'); }, 1900);
  }
  // 续读：链接不带位置时，回到本机上次读到的册、篇与阅读设置
  var LAST_KEY = 'swhy-last';
  function savedPosition() {
    try { return localStorage.getItem(LAST_KEY) || ''; } catch (e) { return ''; }
  }
  function parseHash(raw) {
    var h = String(raw == null ? location.hash : raw).replace(/^#/, '');
    if (!h) return;
    h.split('&').forEach(function (kv) {
      var i = kv.indexOf('='), k = kv.slice(0, i), v;
      if (i < 0) return;
      try { v = decodeURIComponent(kv.slice(i + 1)); } catch (e) { return; }  // 残缺链接：跳过该项
      if (k === 'p') { legacyPage = +v || 0; return; }  // 旧链接里的印刷页码
      if (!(k in state)) return;
      if (k === 'v') { if (M.builtIds.indexOf(v) >= 0) state.v = v; }
      else state[k] = /^\d+$/.test(v) ? +v : v;
    });
  }
  function writeHash() {
    var q = [];
    for (var k in state) if (k !== 'toc') q.push(k + '=' + encodeURIComponent(state[k]));
    var hash = '#' + q.join('&');
    history.replaceState(null, '', hash);
    try { localStorage.setItem(LAST_KEY, hash); } catch (e) { /* 隐私模式等 */ }
  }

  /* ---------- 拼音（逐字对齐） ---------- */
  var CJK = /[\u4e00-\u9fff]/;
  // 避头：这些标点不能出现在行首；避尾：这些开括号不能留在行尾
  var NO_LINE_START = '，。、；：？！）》」』”’…—·．,.;:?!)%';
  var NO_LINE_END = '（《「『“‘(';
  function canBreakBetween(ch, next) {
    if (!next || !(CJK.test(ch) || CJK.test(next))) return false;
    return NO_LINE_START.indexOf(next) < 0 && NO_LINE_END.indexOf(ch) < 0;
  }
  function rich(text, py) {
    if (!py) return esc(text);
    var syl = py.split(' '), i = 0, out = '';
    for (var k = 0; k < text.length; k++) {
      var ch = text[k];
      out += CJK.test(ch) ? '<ruby>' + esc(ch) + '<rt>' + esc(syl[i++] || '') + '</rt></ruby>' : esc(ch);
      // 相邻 ruby 之间没有天然断点，补 wbr 保证各引擎都能逐字换行；标点前不给断点，避免落到行首
      if (canBreakBetween(ch, text[k + 1])) out += '<wbr>';
    }
    return out;
  }

  /* ---------- 渲染 ---------- */
  function renderToc(data, q) {
    var cur = currentArticle(data);
    var list = data.toc.filter(function (t) { return !q || t[1].indexOf(q) >= 0; });
    $('toc-count').textContent = data.toc.length + ' 篇';
    $('toc-list').innerHTML = list.map(function (t) {
      return '<div class="toc-item' + (cur && cur.n === t[0] ? ' active' : '') + '" data-n="' + t[0] + '" tabindex="0" role="button">' +
        '<span class="t">' + esc(t[1]) + '</span><span class="p">' + t[2] + '</span></div>';
    }).join('') || '<div class="global-head">本册没有匹配的题目</div>';
    Array.prototype.forEach.call($('toc-list').querySelectorAll('.toc-item'), function (el) {
      el.onclick = function () { go(+el.dataset.n); };
    });
    // 目录跟随当前篇：只调整侧栏滚动，不动正文滚动位置
    if (!q && state.toc) {
      var box = $('toc-list'), act = box.querySelector('.toc-item.active');
      if (act) {
        var r = act.getBoundingClientRect(), b = box.getBoundingClientRect();
        if (r.top < b.top + 8 || r.bottom > b.bottom - 8) {
          box.scrollTop += (r.top - b.top) - (box.clientHeight - r.height) / 2;
        }
      }
    }
  }
  function currentArticle(data) { return data.articles[state.n - 1] || null; }
  function articleAtPage(data, p) {
    var aid = (data.pageMap || [])[p];
    if (aid >= 0) return aid + 1;
    for (var i = data.articles.length - 1; i >= 0; i--) {
      if (data.articles[i].page <= p) return i + 1;
    }
    return 1;
  }
  function ownNotesHtml(a) {
    return (a.notes || []).map(function (x) {
      var host = (x.sources || []).map(function (u) {
        var m = /^https?:\/\/([^/]+)/.exec(u); return m ? m[1] : u;
      }).join('、');
      return '<div class="progress-item own"><div><span class="yr">' + esc(x.year || '今天') + '</span>' +
        '<span class="pt">' + (x.kind === 'correction' ? '今天的认识（更正）：' : '') + esc(x.title) + '</span></div>' +
        (x.kind === 'correction' && x.quote ? '<div class="src">原文：「' + esc(x.quote) + '」</div>' : '') +
        '<div class="ptext">' + esc(x.text) + '</div>' +
        (state.kids ? '' : '<div class="src">来源：' + esc(host) + '</div>') + '</div>';
    }).join('');
  }
  function progressHtml(a, v) {
    var items = (a.progress || []).map(function (cid) { return conceptMap[cid]; }).filter(Boolean);
    var sub = C.subjects[(CAT[v] || {}).subject];
    var own = (a.notes || []).length;
    var total = own + items.length + ((sub && !state.kids) ? 1 : 0);
    var html = '<div class="progress-card"><div class="note-head"><span>当代科学进展 · 按主题补注</span>' +
      '<button class="prog-toggle" id="prog-toggle">' + (progressOpen ? '收起' : '展开 ' + total + ' 条补注') + '</button></div>';
    if (!progressOpen) {
      var c = items[0], n = own ? a.notes[0] : (c && c.note);
      html += '<div class="progress-intro">本书成书于 1980 年代，此处按本篇主题补入此后确立的科学进展。</div>' +
        (n ? '<div class="progress-item compact"><span class="yr">' + esc(n.year || '今天') + '</span>' +
          '<span class="pt">' + esc(n.title) + '</span><span class="ptext"> ' +
          esc((state.kids ? n.text.split('。')[0] + '。' : n.text).slice(0, 64)) + '…</span></div>' : '');
      return html + '</div>';
    }
    html += '<div class="progress-intro">本书成书于 1980 年代，以下按本篇主题补入此后确立的科学与医学进展。</div>';
    html += ownNotesHtml(a);
    items.forEach(function (c) {
      var n = c.note;
      var text = state.kids ? n.text.split('。')[0] + '。' : n.text;
      html += '<div class="progress-item"><div><span class="yr">' + esc(n.year) + '</span>' +
        '<span class="pt">' + esc(n.title) + '</span> <span class="src">· ' + esc(c.name) + '</span></div>' +
        '<div class="ptext">' + esc(text) + '</div>' +
        (state.kids ? '' : '<div class="src">来源：' + esc(n.source) + '</div>') + '</div>';
    });
    if (sub && !state.kids) {
      html += '<div class="progress-item"><div><span class="yr">' + esc(sub.year) + '</span>' +
        '<span class="pt">' + esc(sub.title) + '</span></div><div class="ptext">' + esc(sub.text) +
        '</div><div class="src">来源：' + esc(sub.source) + '</div></div>';
    }
    return html + '</div>';
  }
  function notesHtml(data, a) {
    if (!a) return '';
    var html = '<div class="note-card"><div class="note-head"><span>知识导读 <span class="who">第 ' +
      a.n + ' 篇 · ' + esc(a.title) + '</span></span><span class="badge' + (a.easy ? '' : ' warn') + '">' +
      (a.easy ? '低频友好' : '低频提示') + '</span></div>' +
      '<p class="guide-text">' + esc(a.summary) + '</p>' +
      '<div class="kv"><span class="k">核心概念</span><span class="tags">' +
      a.core.map(function (t) { return '<span class="tag">' + esc(t) + '</span>'; }).join('') + '</span></div>';
    if (a.links && a.links.length) {
      html += '<div class="readmore"><div class="lab">延伸阅读 · 相关篇目（点击直达）</div>';
      a.links.forEach(function (l, i) {
        html += '<div class="link-row" data-i="' + i + '" tabindex="0" role="button"><span class="lt">' + esc(l.t) +
          '</span><span class="lm">另见《' + esc(volName(l.v)) + '》· ' +
          (l.n ? '第 ' + l.n + ' 篇' : '第 ' + l.p + ' 页') + ' · 关联「' + esc(l.c) + '」</span></div>';
      });
      html += '</div>';
    }
    html += '</div>';
    if (state.kids) {
      html += '<div class="kids-card"><b>一句话说清：</b>' + esc(a.summary) +
        (a.rare && a.rare.length ? '<br><b>难字提示：</b>' + a.rare.slice(0, 6).map(function (c) {
          return '<span class="rare">' + esc(c) + '</span>';
        }).join('') + '（打开拼音就能读出它们）' : '') + '</div>';
    }
    if (state.notes) html += progressHtml(a, state.v);
    return html;
  }
  function illusOf(a) {
    var m = window.SWHY_ILLUS || {};
    return (m[state.v] || {})[a ? a.n : 0] || [];
  }
  function cleanCaption(s) {
    // 图注是扫描小字的 OCR，只保留可读的中文词
    return String(s || '').split(' · ').filter(function (t) {
      return /^[\u4e00-\u9fff]{2,8}$/.test(t);
    }).slice(0, 4).join(' · ');
  }
  function illusHtml(list) {
    if (!list.length) return '';
    return '<div class="illus-head"><span>本篇插图 · ' + list.length + ' 幅</span>' +
      '<span>按印刷页归集</span></div><div class="illus-grid">' +
      list.map(function (x) {
        var cap = cleanCaption(x.caption);
        return '<figure><img loading="lazy" src="' + esc(x.src) + '" alt="' + esc(cap || '插图') + '">' +
          '<figcaption>' + (cap ? '图注（识别）：' + esc(cap) + '<br>' : '') +
          '原页第 ' + x.page + ' 页</figcaption></figure>';
      }).join('') + '</div>';
  }
  function contentHtml(a) {
    if (!a || !a.paras || !a.paras.length)
      return '<p style="text-indent:0;color:#999">这一篇没有可用的文字。</p>';
    var pyOn = state.py || state.kids;
    var out = '';
    a.paras.forEach(function (txt, i) {
      out += '<p>' + rich(txt, pyOn ? a.py[i] : null) + '</p>';
    });
    if (a.author) out += '<div class="author">（' + esc(a.author) + '）</div>';
    return out;
  }
  function render() {
    var v = state.v, data = volCache[v];
    if (!data) return;
    clearFocus();
    var cat = CAT[v], a = currentArticle(data);
    $('vol-name').textContent = cat.name;
    var sel = $('vol-select');
    if (!sel.options.length) {
      M.volumes.forEach(function (m) {
        var o = document.createElement('option');
        o.value = m.id;
        o.textContent = '《' + m.name + '》' + (M.builtIds.indexOf(m.id) < 0 ? ' · 目录' : '');
        sel.appendChild(o);
      });
      sel.onchange = function () {
        var v = sel.value;
        if (M.builtIds.indexOf(v) >= 0) switchVol(v, 1, 1);
        else { window.open('export/' + volFile(v).split('/').pop().replace('.js', '') + '/index.html', '_blank');
               sel.value = state.v; toast('该册尚未电子化，已打开它的目录（可跳扫描原页）'); }
      };
    }
    sel.value = v;
    document.title = '十万个为什么 · ' + cat.name + ' · 第 ' + state.n + ' 篇';
    renderToc(data, ($('search').value || '').trim());
    $('page-title').textContent = a ? '第 ' + a.n + ' 篇 · ' + a.title : cat.name;
    $('article-title').textContent = a ? a.title : '';
    $('article-title').style.display = a ? '' : 'none';
    $('page-no').value = state.n;
    $('page-total').textContent = ' / ' + data.articles.length;
    var i = M.builtIds.indexOf(v), nb = M.builtIds.length;
    $('btn-prev').disabled = $('btn-prev2').disabled = (state.n <= 1 && i <= 0);
    $('btn-next').disabled = $('btn-next2').disabled = (state.n >= data.articles.length && i >= nb - 1);
    $('notes').innerHTML = state.notes ? notesHtml(data, a) : '';
    var content = $('content');
    content.className = 'content' + (state.size === 2 ? ' size2' : '') + (state.kids ? ' kids' : '') + ((state.py || state.kids) ? ' pinyin' : '');
    content.innerHTML = contentHtml(a);
    if (a) decorateParagraphs(content, a.summary, a.core || [], a.anchors || []);
    var imgs = illusOf(a);
    $('illus').innerHTML = illusHtml(imgs);
    $('illus').style.display = imgs.length ? '' : 'none';
    var pages = a ? '印刷页 ' + a.page + ((a.last || a.page) > a.page ? '—' + a.last : '') : '';
    $('page-foot').innerHTML = '<span>《' + esc(cat.name) + '》· 第 ' + state.n + ' 篇 · ' + pages + '</span>' +
      (a ? '<a href="' + pdfUrl(v, a.page) + '" target="_blank">对照扫描原页 ↗</a>' : '');
    $('bottom-label').textContent = a ? '第 ' + a.n + ' / ' + data.articles.length + ' 篇' : cat.name;
    $('side-foot').textContent = '文本由扫描件识别生成 · 可对照原页 · 版本 ' + (M.stamp || '—');
    $('layout').className = 'layout' + (state.toc ? '' : ' no-toc');
    $('btn-pinyin').className = 'tool' + ((state.py || state.kids) ? ' on' : '');
    $('btn-notes').className = 'tool' + (state.notes ? ' primary' : '');
    $('btn-kids').className = 'tool' + (state.kids ? ' on' : '');
    Array.prototype.forEach.call(document.querySelectorAll('.size-btn'), function (b) {
      b.classList.toggle('active', +b.dataset.size === state.size);
    });
    var pt = $('prog-toggle');
    if (pt) pt.onclick = function () { progressOpen = !progressOpen; render(); };
    Array.prototype.forEach.call($('notes').querySelectorAll('.link-row'), function (el) {
      el.onclick = function () {
        var l = a.links[+el.dataset.i];
        if (l.built) switchVol(l.v, l.p, l.n || null);
        else openPdf(l.v, l.p);
      };
    });
    var paper = $('paper');
    paper.classList.remove('fade'); void paper.offsetWidth; paper.classList.add('fade');
    if (adhd.on && adhd.guide !== 'off') autoFocus();
    requestAnimationFrame(markLongParagraphs);
  }
  function go(n) {
    var d = volCache[state.v]; if (!d) return;
    n = +n || 1;
    var ids = M.builtIds, i = ids.indexOf(state.v);
    if (n < 1 && i > 0) { switchVol(ids[i - 1], 1, 0); return; }   // 上一篇跨到上一册末篇
    if (n > d.articles.length && i < ids.length - 1) { switchVol(ids[i + 1], 1, 1); return; }
    state.n = Math.max(1, Math.min(d.articles.length, n));
    progressOpen = false;
    writeHash(); render(); $('main').scrollTop = 0;
  }
  function switchVol(v, p, nOverride) {
    if (M.builtIds.indexOf(v) < 0) { openPdf(v, p); return; }
    state.v = v; writeHash();
    getVol(v).then(function (d) {
      state.n = nOverride === 0 ? d.articles.length :
                (nOverride != null ? nOverride : articleAtPage(d, +p || 1));
      progressOpen = false;
      writeHash(); render(); $('main').scrollTop = 0;
    }).catch(function (e) { toast(e.message); });
  }

  /* ---------- 全库检索 ---------- */
  var SEARCH_LIMIT = 18;
  function ensureSearch() {
    if (searchData) return Promise.resolve(searchData);
    if (loadingSearch) return loadingSearch;
    loadingSearch = loadScript('data/search.js').then(function () {
      searchData = window.SWHY_SEARCH || []; return searchData;
    });
    return loadingSearch;
  }
  function snippet(text, q) {
    var i = text.indexOf(q); if (i < 0) return '';
    var s = text.slice(Math.max(0, i - 22), i + 46);
    return esc(s).split(esc(q)).join('<em>' + esc(q) + '</em>');
  }
  function globalSearch(q) {
    if (!q) { render(); return; }
    var list = $('toc-list');
    list.insertAdjacentHTML('beforeend', '<div class="global-head">全库检索中…</div>');
    ensureSearch().then(function (rows) {
      // 篇名命中优先：先扫完全库篇名，再用正文命中补足，避免靠前册的正文命中挤掉后面册的篇名
      var titleHits = [], bodyHits = [];
      for (var i = 0; i < rows.length && titleHits.length < SEARCH_LIMIT; i++) {
        var r = rows[i];
        if (r[2].indexOf(q) >= 0) titleHits.push({ r: r, s: '' });
        else if (bodyHits.length < SEARCH_LIMIT && r[3] && r[3].indexOf(q) >= 0) bodyHits.push({ r: r, s: snippet(r[3], q) });
      }
      var hits = titleHits.concat(bodyHits).slice(0, SEARCH_LIMIT);
      var d = volCache[state.v];
      renderToc(d, q);
      list.insertAdjacentHTML('beforeend', '<div class="global-head">全库检索 · ' + hits.length + ' 条（含未上线册的篇名）</div>');
      list.insertAdjacentHTML('beforeend', hits.map(function (h, i) {
        return '<div class="global-item" data-v="' + esc(h.r[0]) + '" data-p="' + h.r[1] + '" tabindex="0" role="button">' +
          esc(h.r[2]) + '<span class="meta">《' + esc(volName(h.r[0])) + '》· 第 ' + h.r[1] + ' 页' +
          (M.builtIds.indexOf(h.r[0]) < 0 ? ' · 跳转扫描原页' : '') + '</span>' +
          (h.s ? '<span class="snip">…' + h.s + '…</span>' : '') + '</div>';
      }).join('') || '<div class="global-head">没有找到相关内容</div>');
      Array.prototype.forEach.call(list.querySelectorAll('.global-item'), function (el) {
        el.onclick = function () { switchVol(el.dataset.v, +el.dataset.p); };
      });
    }).catch(function () {
      var h = list.querySelector('.global-head:last-child'); if (h) h.textContent = '检索数据加载失败';
    });
  }

  /* ---------- 打印本篇 ---------- */
  function printArticle() {
    var d = volCache[state.v], a = currentArticle(d);
    if (!a) { toast('当前页没有可打印的篇目'); return; }
    var html = '<div class="meta">十万个为什么 · 《' + esc(volName(state.v)) + '》 · 第 ' + a.n +
      ' 篇 · 印刷页 ' + a.page + ((a.last || a.page) > a.page ? '—' + a.last : '') + ' · 电子版整理</div>' +
      '<h1>' + esc(a.title) + '</h1>' +
      '<h2>正文</h2>';
    a.paras.forEach(function (txt, i) {
      html += '<p>' + rich(txt, (state.py || state.kids) ? a.py[i] : null) + '</p>';
    });
    if (a.author) html += '<p style="text-align:right;text-indent:0">（' + esc(a.author) + '）</p>';
    var imgs = illusOf(a);
    if (imgs.length) {
      html += '<h2>本篇插图</h2>' + imgs.map(function (x) {
        var cap = cleanCaption(x.caption);
        return '<div class="pfig"><img src="' + esc(x.src) + '"><div>' +
          (cap ? '图注（识别）：' + esc(cap) + ' · ' : '') + '原页第 ' + x.page + ' 页</div></div>';
      }).join('');
    }
    html += '<h2>知识导读</h2><div class="pi">' + esc(a.summary) + '</div>' +
      '<div class="pi">核心概念：' + a.core.map(esc).join(' / ') + '</div>' +
      (a.links && a.links.length ? '<div class="pi">延伸阅读：' + a.links.map(function (l) {
        return '《' + esc(volName(l.v)) + '》第 ' + l.p + ' 页 ' + esc(l.t) + '（关联「' + esc(l.c) + '」）';
      }).join('；') + '</div>' : '') +
      '<h2>当代科学进展</h2>' + (a.notes || []).map(function (x) {
        return '<div class="pi">' + esc(x.year || '') + ' ' + esc(x.title) + '：' + esc(x.text) +
          '（来源：' + (x.sources || []).map(esc).join('；') + '）</div>';
      }).join('') + (a.progress || []).map(function (cid) {
        var c = conceptMap[cid]; return c ? '<div class="pi">' + esc(c.note.year) + ' ' +
          esc(c.note.title) + '：' + esc(c.note.text) + '（来源：' + esc(c.note.source) + '）</div>' : '';
      }).join('');
    $('print-area').innerHTML = html;
    // 等插图加载完再打印，保证「另存为 PDF」时不丢图
    var pics = [].slice.call($('print-area').querySelectorAll('img'));
    var left = pics.filter(function (i) { return !i.complete; }).length, done = false;
    function doPrint() { if (!done) { done = true; window.print(); } }
    if (!left) { setTimeout(doPrint, 30); return; }
    pics.forEach(function (i) {
      i.onload = i.onerror = function () { if (--left <= 0) setTimeout(doPrint, 60); };
    });
    setTimeout(doPrint, 3000);
  }

  /* ---------- 事件 ---------- */
  function buildTools() {
    themeBtn = document.createElement('button');
    themeBtn.className = 'tool';
    themeBtn.id = 'btn-theme';
    themeBtn.title = '切换纸色 / 白底阅读主题';
    themeBtn.textContent = document.documentElement.dataset.theme === 'paper' ? '白' : '纸';
    themeBtn.onclick = function () {
      applyTheme(document.documentElement.dataset.theme === 'paper' ? 'white' : 'paper');
    };
    var tools = document.querySelector('.tools');
    var wrap = document.createElement('div');
    wrap.className = 'more-wrap';
    var more = document.createElement('button');
    more.className = 'tool';
    more.id = 'btn-more';
    more.textContent = '更多';
    more.title = '更多阅读设置';
    var menu = document.createElement('div');
    menu.className = 'more-menu';
    adhdBtn = document.createElement('button');
    adhdBtn.className = 'tool';
    adhdBtn.id = 'btn-adhd';
    adhdBtn.onclick = function () {
      applyAdhd(!adhd.on);
      toast(adhd.on ? 'ADHD 友好已开启：语义焦点着色 + 已读/未读动态衰减' : '已关闭 ADHD 友好');
    };
    guideBtn = document.createElement('button');
    guideBtn.className = 'tool';
    guideBtn.id = 'btn-guide';
    guideBtn.onclick = function () {
      var order = ['off', 'focus', 'ruler'];
      applyGuide(order[(order.indexOf(adhd.guide) + 1) % 3]);
      if (adhd.guide === 'focus') toast('视觉引导：段落聚焦（滚动或点段落，其余变淡）');
      else if (adhd.guide === 'ruler') toast('视觉引导：阅读尺（移动鼠标或手指跟随）');
      else toast('视觉引导已关闭');
    };
    immBtn = document.createElement('button');
    immBtn.className = 'tool';
    immBtn.id = 'btn-immersive';
    immBtn.onclick = function () {
      applyImmersive(!adhd.immersive);
      if (adhd.immersive && !adhd.on) applyAdhd(true);
      toast(adhd.immersive ? '沉浸长读已开启：基础文字叠加微弱灰蓝→灰紫渐变' : '沉浸长读已关闭');
    };
    [themeBtn, $('btn-notes'), $('btn-kids'), adhdBtn, guideBtn, immBtn, $('btn-print'), $('btn-share')].forEach(function (el) {
      menu.appendChild(el);
    });
    wrap.appendChild(more);
    wrap.appendChild(menu);
    tools.appendChild(wrap);
    initAdhd();
    applyAdhd(adhd.on, true);
    applyImmersive(adhd.immersive);
    applyGuide(adhd.guide);
    function close() { menu.classList.remove('open'); }
    more.onclick = function (e) {
      e.stopPropagation();
      menu.classList.toggle('open');
    };
    menu.addEventListener('click', function (e) {
      if (e.target.closest('button')) close();
    });
    document.addEventListener('click', close);
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') close(); });
  }
  function setToc(v) {
    state.toc = v ? 1 : 0;
    $('layout').className = 'layout' + (state.toc ? '' : ' no-toc');
  }
  function bind() {
    buildTools();
    $('btn-prev').onclick = $('btn-prev2').onclick = function () { go(state.n - 1); };
    $('btn-next').onclick = $('btn-next2').onclick = function () { go(state.n + 1); };
    $('page-no').onchange = function () { go(+this.value); };
    $('page-no').onkeydown = function (e) { if (e.key === 'Enter') { go(+this.value); this.blur(); } };
    $('btn-toc').onclick = function () { setToc(!state.toc); };
    $('btn-pinyin').onclick = function () { state.py = state.py ? 0 : 1; writeHash(); render(); };
    $('btn-notes').onclick = function () { state.notes = state.notes ? 0 : 1; writeHash(); render(); };
    $('btn-kids').onclick = function () {
      state.kids = state.kids ? 0 : 1; if (state.kids) state.notes = 1;
      writeHash(); render();
      toast(state.kids ? '已切换到少儿版：自动标注拼音、放大字号、给出一句话说清' : '已退出少儿版');
    };
    Array.prototype.forEach.call(document.querySelectorAll('.size-btn'), function (b) {
      b.onclick = function () { state.size = +b.dataset.size; writeHash(); render(); };
    });
    $('btn-print').onclick = printArticle;
    $('btn-share').onclick = function () {
      var url = location.href;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(url).then(function () { toast('链接已复制，可分享本页'); },
          function () { fallbackCopy(url); });
      } else fallbackCopy(url);
    };
    var timer;
    $('search').oninput = function () {
      clearTimeout(timer); var q = this.value.trim();
      timer = setTimeout(function () { renderToc(volCache[state.v], q); globalSearch(q); }, 180);
    };
    $('search').onkeydown = function (e) {
      if (e.key !== 'Escape') return;
      this.value = ''; renderToc(volCache[state.v], ''); globalSearch(''); this.blur();
    };
    document.addEventListener('keydown', function (e) {
      var ae = document.activeElement;
      // 输入框、下拉框里的方向键，以及 Alt/Ctrl/⌘ 组合键（如 Alt+← 浏览器后退）都不翻篇
      if (/INPUT|TEXTAREA|SELECT/.test(ae.tagName) || ae.isContentEditable) return;
      if (e.altKey || e.ctrlKey || e.metaKey) return;
      // 目录项、延伸阅读、检索结果是可聚焦的 div：回车 / 空格等同点击
      if ((e.key === 'Enter' || e.key === ' ') && ae.getAttribute('role') === 'button' && ae.tagName === 'DIV') {
        e.preventDefault();
        var fromToc = ae.classList.contains('toc-item');
        ae.click();
        // 目录会整体重绘，焦点回到新的当前篇，键盘用户不丢位置
        var act = fromToc && $('toc-list').querySelector('.toc-item.active');
        if (act) act.focus({ preventScroll: true });
        return;
      }
      if (e.key === '/') { e.preventDefault(); $('search').focus(); $('search').select(); }
      else if (e.key === 'ArrowLeft') go(state.n - 1);
      else if (e.key === 'ArrowRight') go(state.n + 1);
      else if (e.key === 'p' || e.key === 'P') $('btn-pinyin').click();
    });
    // 窄屏下侧栏是浮层，点正文即可收起
    $('main').addEventListener('click', function () {
      if (window.innerWidth < 900 && state.toc) setToc(0);
    });
    bindSwipe();
    var prog = document.createElement('div');
    prog.id = 'read-progress'; prog.appendChild(document.createElement('i'));
    document.body.appendChild(prog);
    var ticking = false;
    $('main').addEventListener('scroll', function () {
      if (ticking) return;
      ticking = true;
      requestAnimationFrame(function () {
        var m = $('main'), h = m.scrollHeight - m.clientHeight;
        prog.firstChild.style.width = (h > 0 ? Math.min(100, m.scrollTop / h * 100) : 0) + '%';
        ticking = false;
      });
    }, { passive: true });
    window.addEventListener('focus', checkUpdate);
    document.addEventListener('visibilitychange', function () { if (!document.hidden) checkUpdate(); });
    var wasNarrow = window.innerWidth < 900;
    window.addEventListener('resize', function () {
      var narrow = window.innerWidth < 900;
      if (narrow !== wasNarrow) { wasNarrow = narrow; setToc(!narrow); }
    });
    window.addEventListener('hashchange', function () {
      var old = state.v; legacyPage = 0; parseHash();
      if (legacyPage && volCache[state.v]) state.n = articleAtPage(volCache[state.v], legacyPage);
      if (old !== state.v) getVol(state.v).then(function () { render(); $('main').scrollTop = 0; });
      else render();
    });
  }
  /* 触屏左右滑动翻篇：横向位移够大且明显大于纵向时才算；
     屏幕边缘起手的滑动留给系统返回手势，选字时不翻篇 */
  var SWIPE_MIN_X = 70, SWIPE_EDGE = 24;
  function bindSwipe() {
    var sx = 0, sy = 0, tracking = false;
    $('main').addEventListener('touchstart', function (e) {
      var t = e.touches[0], w = window.innerWidth;
      tracking = e.touches.length === 1 && t.clientX > SWIPE_EDGE && t.clientX < w - SWIPE_EDGE;
      sx = t.clientX; sy = t.clientY;
    }, { passive: true });
    $('main').addEventListener('touchend', function (e) {
      if (!tracking) return;
      tracking = false;
      var t = e.changedTouches[0], dx = t.clientX - sx, dy = t.clientY - sy;
      if (Math.abs(dx) < SWIPE_MIN_X || Math.abs(dx) < Math.abs(dy) * 2) return;
      if (window.getSelection && window.getSelection().toString()) return;
      go(state.n + (dx < 0 ? 1 : -1));
    }, { passive: true });
  }
  function fallbackCopy(text) {
    var t = document.createElement('textarea'); t.value = text; document.body.appendChild(t);
    t.select(); try { document.execCommand('copy'); toast('链接已复制，可分享本页'); }
    catch (e) { toast('链接：' + text); } document.body.removeChild(t);
  }

  parseHash(location.hash || savedPosition());
  if (window.innerWidth < 900) state.toc = 0;
  getVol(state.v).then(function (d) {
    if (legacyPage) state.n = articleAtPage(d, legacyPage);
    state.n = Math.max(1, Math.min(d.articles.length, state.n));
    writeHash(); bind(); render(); checkUpdate();
  }).catch(function (e) {
    document.getElementById('content').innerHTML = '<p>数据加载失败：' + esc(e.message) + '</p>';
  });
})();
