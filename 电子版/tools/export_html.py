#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从构建数据生成「打印导向」的静态 HTML：每篇一页 + 册目录 + 总目录。
输出 export/<册>/NNN.html、export/<册>/index.html、export/index.html。
由 tools/swhy.py export 调用；文件完全由数据生成，可随时重建。
"""
import hashlib, json, re, shutil, sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
OUT = APP / 'export'
sys.path.insert(0, str(APP / 'tools'))
import build as B

CJK = re.compile(r'[\u4e00-\u9fff]')


def esc(s):
    return (str(s or '').replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            .replace('"', '&quot;').replace("'", '&#39;'))


def load_js(p):
    s = Path(p).read_text()
    return json.loads(s[s.index('=') + 1:].rstrip().rstrip(';'))


# 避头：这些标点不能出现在行首；避尾：这些开括号不能留在行尾（与 assets/app.js 的 rich() 保持一致）
NO_LINE_START = '，。、；：？！）》」』”’…—·．,.;:?!)%'
NO_LINE_END = '（《「『“‘('


def can_break_between(ch, nxt):
    if not nxt or not (CJK.match(ch) or CJK.match(nxt)):
        return False
    return nxt not in NO_LINE_START and ch not in NO_LINE_END


def rich(text, py):
    if not py:
        return esc(text)
    syl = py.split(' ')
    i, out = 0, ''
    for k, ch in enumerate(text):
        if CJK.match(ch):
            out += f'<ruby>{esc(ch)}<rt>{esc(syl[i] if i < len(syl) else "")}</rt></ruby>'
            i += 1
        else:
            out += esc(ch)
        # 相邻 ruby 之间没有天然断点，补 wbr 逐字换行；标点前不给断点，避免落到行首
        if can_break_between(ch, text[k + 1] if k + 1 < len(text) else ''):
            out += '<wbr>'
    return out


def clean_caption(s):
    return ' · '.join([t for t in str(s or '').split(' · ') if re.fullmatch(r'[\u4e00-\u9fff]{2,8}', t)][:4])


CSS = """
@page { size: A4; margin: 18mm 16mm 16mm; }
* { box-sizing: border-box; }
.links a { color: inherit; text-decoration: none; }
.links a[href]:hover { color: #0f7a60; text-decoration: underline; }
html { -webkit-text-size-adjust: 100%; }
body { margin: 0 auto; max-width: 860px; padding: 30px 36px 60px;
  font-family: "Kaiti SC","STKaiti","KaiTi","楷体",serif; color: #20262a; background: #fff; }
.top { font-family: -apple-system,"PingFang SC",sans-serif; font-size: 12px; color: #7d8b88;
  display: flex; justify-content: space-between; border-bottom: 1px solid #e3e9e6; padding-bottom: 10px; }
h1 { font-family: -apple-system,"PingFang SC",sans-serif; font-size: 24px; font-weight: 600;
  text-align: center; margin: 30px 0 26px; line-height: 1.6; }
.card { font-family: -apple-system,"PingFang SC",sans-serif; background: #f7fbf9; border: 1px solid #e2efe9;
  border-left: 4px solid #0f7a60; border-radius: 4px; padding: 14px 18px; margin: 0 0 18px; font-size: 13px; line-height: 1.8; }
.card h2 { font-size: 13px; color: #0b604c; margin: 0 0 8px; display: flex; justify-content: space-between; }
.badge { background: #e2f2ea; color: #0b604c; border-radius: 3px; padding: 2px 8px; font-size: 11px; }
.tag { display: inline-block; background: #eaf3f0; color: #357266; border-radius: 3px; padding: 1px 8px; margin: 0 4px 4px 0; font-size: 11.5px; }
.links { border-top: 1px solid #e4eee9; margin-top: 10px; padding-top: 8px; }
.links div { display: flex; justify-content: space-between; gap: 10px; padding: 4px 0; }
.links small { color: #8b9995; white-space: nowrap; }
.prog { font-family: -apple-system,"PingFang SC",sans-serif; background: #fbfaf6; border: 1px solid #efe9d9;
  border-left: 4px solid #c9a227; border-radius: 4px; padding: 14px 18px; margin: 0 0 22px; font-size: 12.5px; }
.prog h2 { font-size: 13px; color: #8a6c17; margin: 0 0 8px; }
.prog p { margin: 6px 0; line-height: 1.8; }
.prog .yr { background: #f5eccf; color: #8a6c17; border-radius: 3px; padding: 1px 7px; font-size: 11px; margin-right: 6px; }
.prog .src { color: #a09a83; font-size: 11px; }
.body { font-size: 19px; line-height: 2.0; text-align: justify; }
.body p { margin: 0 0 .8em; text-indent: 2em; }
.author { text-align: right; font-size: .7em; color: #6a7470; }
ruby { ruby-position: over; -webkit-ruby-position: before; }
rt { font-family: "PingFang SC",sans-serif; font-size: .48em; color: #2b6f9c; letter-spacing: 0; }
body.pinyin-off rt { display: none; }
body.pinyin-on .body { line-height: 2.5; }
.figs { margin-top: 28px; padding-top: 16px; border-top: 1px solid #e3e9e6; }
.figs h2 { font-family: -apple-system,"PingFang SC",sans-serif; font-size: 13px; color: #7d8b88; margin: 0 0 12px; }
.figs figure { margin: 0 0 14px; text-align: center; break-inside: avoid; page-break-inside: avoid; }
.figs img { max-width: 72%; max-height: 380px; object-fit: contain; }
.figs figcaption { font-family: -apple-system,"PingFang SC",sans-serif; font-size: 11px; color: #8b9995; margin-top: 6px; }
.foot { font-family: -apple-system,"PingFang SC",sans-serif; font-size: 11px; color: #a3aeaa;
  border-top: 1px solid #e3e9e6; margin-top: 32px; padding-top: 10px; display: flex; justify-content: space-between; }
.foot a { color: #6a8b80; text-decoration: none; }
.ctrl { position: fixed; top: 12px; right: 16px; font-family: -apple-system,"PingFang SC",sans-serif; }
.ctrl button { border: 1px solid #dce4e0; background: #fff; border-radius: 4px; padding: 6px 12px;
  font-size: 12px; color: #4b5654; cursor: pointer; margin-left: 6px; }
.ctrl button:hover { border-color: #0f7a60; color: #0f7a60; }
.toc { font-family: -apple-system,"PingFang SC",sans-serif; font-size: 14px; }
.toc div { display: flex; justify-content: space-between; gap: 12px; padding: 7px 4px; border-bottom: 1px solid #f0f3f1; }
.toc a { color: #1f5f50; text-decoration: none; }
.toc a:hover { text-decoration: underline; }
.toc small { color: #9aa8a4; white-space: nowrap; }
.vol { margin: 26px 0 8px; padding: 8px 12px; background: #f1f7f4; border-left: 4px solid #0f7a60;
  font-family: -apple-system,"PingFang SC",sans-serif; font-size: 15px; font-weight: 600; color: #0b604c;
  display: flex; justify-content: space-between; }
.vol small { font-weight: 400; color: #7d8b88; }
.navbar { font-family: -apple-system,"PingFang SC",sans-serif; font-size: 12px; color: #7d8b88;
  line-height: 2; margin: 10px 0 18px; }
.navbar a { color: #1f5f50; text-decoration: none; margin-right: 10px; white-space: nowrap; display: inline-block; }
.navbar a:hover { text-decoration: underline; }
.pending { color: #9aa8a4; }
.pending a { color: #6a8b80; }
@media print {
  body { padding: 0; max-width: none; }
  .ctrl { display: none; }
  .card, .prog, .figs figure { break-inside: avoid; page-break-inside: avoid; }
  h1 { break-after: avoid; page-break-after: avoid; }
  rt { color: #333; }
  .foot a { color: #333; }
}
"""

CSS += """
.booktoc { font-family: -apple-system,"PingFang SC",sans-serif; font-size: 13px;
  columns: 2; column-gap: 30px; margin: 0 0 34px; }
.booktoc a { display: block; color: #1f5f50; text-decoration: none; padding: 3px 0; break-inside: avoid; }
.booktoc a:hover { text-decoration: underline; }
.article { border-top: 1px solid #dfe7e3; padding-top: 24px; margin-top: 46px; }
.article h1 { margin-top: 10px; }
.article .card, .article .prog { margin-top: 22px; }
.article .foot { margin-top: 22px; }
@media print { .article { break-before: page; page-break-before: always; } }
"""

CTRL = """
<div class="ctrl">

  <button id="py">隐藏拼音</button><button onclick="window.print()">打印 / 另存为 PDF</button>
</div>
<script>
(function(){
  var on = !/[?&]py=0/.test(location.search);   // 默认带拼音
  function set(v){ on=v; document.body.className = on?'pinyin-on':'pinyin-off';
    document.getElementById('py').textContent = on?'隐藏拼音':'显示拼音'; }
  set(on);
  document.getElementById('py').onclick=function(){set(!on);};
})();
</script>
"""

VIEWPORT = '<meta name="viewport" content="width=device-width,initial-scale=1">'


_ASSET_VER = None
LINK_VOLKEY = {}
LINK_PAGE_N = {}


def asset_ver():
    """按 site.css / site.js 内容计算短哈希，拼进 URL 防止手机浏览器与微信长期缓存旧样式。"""
    global _ASSET_VER
    if _ASSET_VER is None:
        h = hashlib.sha1()
        for name in ('site.css', 'site.js'):
            p = APP / 'assets' / name
            if p.exists():
                # 统一换行符再哈希：Windows 检出（CRLF）与 macOS 生成的版本号一致
                h.update(p.read_bytes().replace(b'\r\n', b'\n'))
        _ASSET_VER = h.hexdigest()[:8]
    return _ASSET_VER


def site_assets(up):
    """在线阅读增强层（仅屏幕生效，打印 / 合订本 PDF 版式不变）；up 为本页到 电子版/ 的前缀。"""
    v = asset_ver()
    return (f'<link rel="stylesheet" href="{up}assets/site.css?v={v}">'
            f'<script defer src="{up}assets/site.js?v={v}"></script>')


def article_html(art, cat, concepts, subj, illus, total, stamp, nav, img_prefix):
    """单篇内容：正文与插图在前，知识导读、当代科学进展在后。"""
    cmap = {c['id']: c for c in concepts}
    notes = [x for x in art.get('notes', []) if x.get('status') == 'approved']
    items = [cmap[x] for x in art.get('progress', []) if x in cmap]
    subject = subj.get(cat['subject'], {})
    pgs = f"印刷页 {art['page']}" + (f"—{art['last']}" if art.get('last', art['page']) > art['page'] else '')
    h = [f'<h1>{esc(art["title"])}</h1>']
    # 1) 正文（默认逐字拼音）
    h.append('<div class="body">')
    anchors = art.get('anchors') or []
    for i, (t, py) in enumerate(zip(art['paras'], art['py'])):
        an = anchors[i] if i < len(anchors) and (anchors[i].get('a') or anchors[i].get('b')) else None
        attr = f' data-anchors="{esc(json.dumps(an, ensure_ascii=False, separators=(",", ":")))}"' if an else ''
        h.append(f'<p{attr}>{rich(t, py)}</p>')
    if art.get('author'):
        h.append(f'<div class="author">（{esc(art["author"])}）</div>')
    h.append('</div>')
    # 2) 插图
    figs = illus.get(str(art['n']), [])
    if figs:
        h.append(f'<div class="figs"><h2>本篇插图 · {len(figs)} 幅</h2>')
        for x in figs:
            cap = clean_caption(x.get('caption'))
            h.append(f'<figure><img src="{esc(img_prefix + x["src"])}" alt="{esc(cap or "插图")}">' +
                     f'<figcaption>{(esc(cap) + " · ") if cap else ""}原页第 {x["page"]} 页</figcaption></figure>')
        h.append('</div>')
    # 3) 知识导读
    h.append('<div class="card"><h2><span>知识导读</span><span class="badge">' +
             ('低频友好' if art['easy'] else '低频提示') + '</span></h2>')
    h.append(f'<p style="font-size:14px;margin:0 0 10px">{esc(art["summary"])}</p>')
    h.append('<div>核心概念：' + ''.join(f'<span class="tag">{esc(t)}</span>' for t in art['core']) + '</div>')
    if art.get('links'):
        h.append('<div class="links">')
        for l in art['links']:
            name = (B.CATALOG_NAME.get(l['v']) if hasattr(B, 'CATALOG_NAME') else None) or l['v'].split('》')[-1]
            key = LINK_VOLKEY.get(l['v'])
            tgt_n = LINK_PAGE_N.get(l['v'], {}).get(l['p'])
            meta = f'另见《{esc(name)}》· ' + (f'第 {tgt_n} 篇 · ' if tgt_n else '') + f'关联「{esc(l["c"])}」'
            if key and tgt_n:
                h.append(f'<div><a href="../{esc(key)}/{tgt_n:03d}.html">{esc(l["t"])}</a><small>{meta}</small></div>')
            else:
                h.append(f'<div><a>{esc(l["t"])}</a><small>{meta}</small></div>')
        h.append('</div>')
    h.append('</div>')
    # 4) 当代科学进展
    if notes or items or subject:
        h.append('<div class="prog"><h2>当代科学进展 · 按主题补注</h2>')
        h.append('<p class="src">本书成书于 1980 年代，以下补入此后确立的科学进展。</p>')
        for x in notes:
            h.append(f'<p><span class="yr">{esc(x.get("year") or "今天")}</span><b>{esc(x["title"])}</b>' +
                     ('（今天的认识 · 更正）' if x.get('kind') == 'correction' else '') +
                     f'<br>{esc(x["text"])}' +
                     (f'<br><span class="src">来源：{esc("、".join(x.get("sources") or []))}</span>' if x.get('sources') else '') + '</p>')
        for c in items:
            n = c['note']
            h.append(f'<p><span class="yr">{esc(n["year"])}</span><b>{esc(n["title"])}</b> · {esc(c["name"])}' +
                     f'<br>{esc(n["text"])}<br><span class="src">来源：{esc(n["source"])}</span></p>')
        if subject:
            h.append(f'<p><span class="yr">{esc(subject.get("year",""))}</span><b>{esc(subject["title"])}</b>' +
                     f'<br>{esc(subject["text"])}<br><span class="src">来源：{esc(subject["source"])}</span></p>')
        h.append('</div>')
    # 5) 出处与导航
    pdf = '../../../' + cat['pdf'] + f'#page={art["page"] + cat["offset"]}'
    h.append(f'<div class="foot"><span>《{esc(cat["name"])}》第 {art["n"]}/{total} 篇 · {pgs} · 版本 {esc(stamp)}</span>' +
             f'<a href="{esc(pdf)}">对照扫描原页 ↗</a></div>')
    if nav:
        h.append(f'<div class="foot" style="font-size:12px">{nav}</div>')
    return '\n'.join(h)


def page(art, cat, concepts, subj, illus, total, stamp, nav):
    return ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{esc(art["title"])} · {esc(cat["name"])}</title>'
            f'<link rel="icon" href="data:,"><style>{CSS}</style>' + site_assets('../../') + '</head>'
            '<body class="pinyin-on">' + CTRL +
            f'<div class="top"><span>十万个为什么 · {esc(cat["name"])} · 第 {art["n"]} 篇</span>'
            f'<span>印刷页 {art["page"]}</span></div>' +
            article_html(art, cat, concepts, subj, illus, total, stamp, nav, '../../') +
            '</body></html>')


def book_html(key, arts, cat, concepts, subj, illus, stamp):
    """整册一份 HTML，供人工审阅：册目录 + 每篇（正文/插图在前，导读/进展在后）。"""
    toc = ''.join(f'<a href="#a{a["n"]:03d}">第 {a["n"]} 篇 {esc(a["title"])}</a>' for a in arts)
    body = ''.join(
        f'<section class="article" id="a{a["n"]:03d}">' +
        article_html(a, cat, concepts, subj, illus, len(arts), stamp, '', '../../') +
        '</section>' for a in arts)
    return ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>《{esc(cat["name"])}》· 全书审阅版</title>'
            f'<link rel="icon" href="data:,"><style>{CSS}</style>' + site_assets('../../') + '</head>'
            '<body class="pinyin-on">' + CTRL +
            f'<div class="top"><span>十万个为什么 · 《{esc(cat["name"])}》审阅版</span>'
            f'<span>{len(arts)} 篇 · 默认带拼音 · 版本 {esc(stamp)}</span></div>'
            f'<h1>《{esc(cat["name"])}》</h1>'
            '<div class="navbar"><a href="index.html">← 14 册审阅版目录</a>'
            '<span>正文与插图在前，知识导读、当代科学进展附于每篇之后</span></div>'
            f'<div class="booktoc">{toc}</div>{body}</body></html>')



def main():
    man = load_js(APP / 'data' / 'manifest.js')
    cat = load_js(APP / 'data' / 'catalog.js')
    conf = load_js(APP / 'data' / 'concepts.js')
    ill = load_js(APP / 'data' / 'illus.js') if (APP / 'data' / 'illus.js').exists() else {}
    concepts, subj = conf['concepts'], conf['subjects']
    B.CATALOG_NAME = {s: c['name'] for s, c in cat.items()}
    OUT.mkdir(parents=True, exist_ok=True)
    order = [m['id'] for m in man['volumes']]  # 全书册序，与阅读器一致
    built = set(man['builtIds'])
    made = 0
    vol_html = {}
    # 关联章节跳转所需的映射：册 stem -> 短 key；册 stem -> {印刷页: 篇号}
    for stem in order:
        vf = APP / 'data' / 'vols' / f'{B.vol_key(stem)}.js'
        if stem in built and vf.exists():
            LINK_VOLKEY[stem] = B.vol_key(stem)
            LINK_PAGE_N[stem] = {a['page']: a['n'] for a in load_js(vf)['articles']}
    for stem in order:
        key = B.vol_key(stem)
        c = cat[stem]
        vf = APP / 'data' / 'vols' / f'{key}.js'
        online = stem in built and vf.exists()
        arts = load_js(vf)['articles'] if online else []
        tot = len(arts)
        d = OUT / key
        d.mkdir(parents=True, exist_ok=True)  # 未上线册也生成册目录，保证 14 册之间导航不断
        if online:
            for f in d.glob('*.html'):
                f.unlink()
        # 相邻册（用于跨册连续阅读）
        i = order.index(stem)
        prev_v = order[i - 1] if i > 0 else None
        next_v = order[i + 1] if i + 1 < len(order) else None
        prev_last = len(load_js(APP / 'data' / 'vols' / (B.vol_key(prev_v) + '.js'))['articles']) \
            if prev_v and prev_v in built and (APP / 'data' / 'vols' / (B.vol_key(prev_v) + '.js')).exists() else 0

        # 册目录：已上线册列篇目链接，未上线册列篇名 + 原页链接
        rows = []
        for a in (arts if online else [{'n': k + 1, 'title': t + '？', 'page': p}
                                       for k, (t, p) in enumerate(c['entries'])]):
            t = a['title']
            if online:
                link = f'<a href="{a["n"]:03d}.html">{esc(t)}</a>'
                meta = f'第 {a["n"]} 篇 · 印刷页 {a["page"]}'
            else:
                link = f'<a href="../../../{esc(c["pdf"])}#page={a["page"] + c["offset"]}">{esc(t)}</a>'
                meta = f'第 {a["n"]} 篇 · 原页 {a["page"]} · 待电子化'
            rows.append(f'<div class="{"" if online else "pending"}">{link}<small>{meta}</small></div>')
        nav = [f'<a href="../index.html">全书总目录</a>']
        if prev_v:
            nav.append(f'<a href="../{B.vol_key(prev_v)}/index.html">← 《{esc(cat[prev_v]["name"])}》</a>')
        if next_v:
            nav.append(f'<a href="../{B.vol_key(next_v)}/index.html">《{esc(cat[next_v]["name"])}》→</a>')
        vol_html[key] = (
            '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">' + VIEWPORT +
            f'<title>{esc(c["name"])} · 目录</title><style>{CSS}</style>' + site_assets('../../') + '</head>' +
            f'<body><div class="top"><span>十万个为什么 · 《{esc(c["name"])}》</span>' +
            f'<span>{len(c["entries"])} 篇 · {"已电子化" if online else "目录已索引，正文待电子化"}</span></div>' +
            f'<h1>《{esc(c["name"])}》</h1><div class="navbar">{"".join(nav)}</div>' +
            f'<div class="toc">{"".join(rows)}</div>' +
            '<div class="foot"><a href="../index.html">← 全书总目录</a></div></body></html>')
        (d / 'index.html').write_text(vol_html[key])
        if online:
            for a in arts:
                n = a['n']
                if n > 1:
                    p = f'<a href="{n-1:03d}.html">← 上一篇</a>'
                elif prev_v and prev_v in built and prev_last:
                    p = f'<a href="../{B.vol_key(prev_v)}/{prev_last:03d}.html">← 上一篇（{esc(cat[prev_v]["name"])}）</a>'
                else:
                    p = ''
                if n < tot:
                    q = f'<a href="{n+1:03d}.html">下一篇 →</a>'
                elif next_v and next_v in built:
                    q = f'<a href="../{B.vol_key(next_v)}/001.html">下一篇（《{esc(cat[next_v]["name"])}》）→</a>'
                else:
                    q = ''
                nav2 = f'{p}　|　<a href="index.html">本册目录</a>　|　<a href="../index.html">全书总目录</a>　|　{q}'
                (d / f'{n:03d}.html').write_text(
                    page(a, c, concepts, subj, ill.get(stem, {}), tot, man.get('stamp', ''), nav2))
                made += 1

    # 全书总目录：14 册一览 + 每册完整篇目
    jump = ''.join(f'<a href="#vol-{B.vol_key(s)}">{esc(cat[s]["name"])}</a>' for s in order)
    sections = []
    total_titles = sum(len(c['entries']) for c in cat.values())
    for stem in order:
        key = B.vol_key(stem)
        c = cat[stem]
        online = stem in built and (APP / 'data' / 'vols' / f'{key}.js').exists()
        head = (f'<div class="vol" id="vol-{key}"><span>《{esc(c["name"])}》 · '
                f'<a href="{key}/index.html">本册目录</a></span>'
                f'<small>{len(c["entries"])} 篇 · {"已电子化" if online else "待电子化"}</small></div>')
        items = []
        for k, (t, p) in enumerate(c['entries'], 1):
            if online:
                link = f'<a href="{key}/{k:03d}.html">{esc(t + "？")}</a>'
            else:
                link = f'<a href="../../{esc(c["pdf"])}#page={p + c["offset"]}">{esc(t + "？")}</a>'
            items.append(f'<div class="{"" if online else "pending"}">{link}' +
                         f'<small>印刷页 {p}</small></div>')
        sections.append(head + '<div class="toc">' + ''.join(items) + '</div>')
    (OUT / 'index.html').write_text(
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">' + VIEWPORT +
        '<title>十万个为什么 · 全书总目录</title><style>' + CSS + '</style>' + site_assets('../') + '</head>' +
        '<body><div class="top"><span>十万个为什么 · 全书总目录（14 册）</span>' +
        f'<span>版本 {esc(man.get("stamp", ""))}</span></div>' +
        f'<h1>十万个为什么 · 全书总目录</h1>' +
        f'<p style="font-family:-apple-system,sans-serif;color:#7d8b88;font-size:12px">'
        f'共 {len(order)} 册 {total_titles} 篇；已电子化 {len(built)} 册 {made} 篇。'
        f'未电子化的册只列出目录篇名，点击可跳转到对应扫描原页。</p>' +
        f'<div class="navbar">{jump}</div>' + ''.join(sections) + '</body></html>')
    # 每册一份审阅版整本 HTML
    books = OUT / 'books'
    books.mkdir(parents=True, exist_ok=True)
    for f in books.glob('*.html'):
        f.unlink()
    nbooks = 0
    for stem in built:
        key = B.vol_key(stem)
        arts = load_js(APP / 'data' / 'vols' / f'{key}.js')['articles']
        (books / f'{key}.html').write_text(
            book_html(key, arts, cat[stem], concepts, subj, ill.get(stem, {}), man.get('stamp', '')))
        nbooks += 1
    links = ''.join(f'<div><a href="{B.vol_key(s)}.html">《{esc(cat[s]["name"])}》</a>' +
                    f'<small>{len(load_js(APP / "data" / "vols" / (B.vol_key(s) + ".js"))["articles"])} 篇</small></div>'
                    for s in man['builtIds'])
    (books / 'index.html').write_text(
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">' + VIEWPORT +
        '<title>十万个为什么 · 分册审阅版</title><style>' + CSS + '</style>' + site_assets('../../') + '</head>' +
        '<body><div class="top"><span>十万个为什么 · 分册审阅版</span>' +
        f'<span>{nbooks} 册 · 版本 {esc(man.get("stamp", ""))}</span></div>' +
        '<h1>分册审阅版</h1>' +
        '<p style="font-family:-apple-system,sans-serif;color:#7d8b88;font-size:12px">'
        '每册一份 HTML：正文与插图在前，知识导读与当代科学进展附在每篇之后；默认带逐字拼音，右上角可关闭。'
        '篇内目录可跳转，<code>?py=0</code> 可直接以无拼音方式打开。</p>' +
        f'<div class="toc">{links}</div></body></html>')
    print(f'生成 {made} 篇静态 HTML + {len(order)} 个册目录 + 全书总目录 + {nbooks} 份分册审阅版 HTML，位于 export/')


if __name__ == '__main__':
    main()
