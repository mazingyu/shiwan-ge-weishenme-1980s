#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 OCR 缓存生成《十万个为什么》电子版数据。
用法：python3 tools/build.py
  构建 tools/pipeline.json 中列出、且 OCR 已完成（220dpi）的所有册，并合入 corrections/ 下的修正。
依赖：.work/ocr（tools/ocr_all.py 生成）、.work/vendor（pypinyin；可选 jieba，用于摘要/核心概念/关联章节的准确提取，缺失时回退旧算法）。
"""
import argparse, collections, difflib, glob, json, logging, math, os, re, sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
ROOT = APP.parent
WORK = APP / '.work'
CACHE = WORK / 'ocr'
OUT = APP / 'data'
CORR = APP / 'corrections'
PIPELINE = APP / 'tools' / 'pipeline.json'
sys.path.insert(0, str(WORK / 'vendor'))
from pypinyin import pinyin, Style
try:
    import jieba
    import jieba.posseg as pseg
    jieba.setLogLevel(logging.WARNING)
    _HAS_JIEBA = True
except Exception:  # 未安装 jieba 时回退到旧的启发式逻辑
    jieba = pseg = None
    _HAS_JIEBA = False


def vol_key(stem):
    return stem.split('》')[-1]


def pipeline_conf():
    return json.loads(PIPELINE.read_text())


def ocr_meta(stem):
    f = CACHE / stem / 'meta.json'
    return json.loads(f.read_text()) if f.exists() else {}


def ocr_ready(stem):
    m = ocr_meta(stem)
    return bool(m.get('complete')) and m.get('dpi', 0) >= pipeline_conf().get('min_dpi', 200)


def read_corr(stem, kind):
    f = CORR / vol_key(stem) / f'{kind}.json'
    return json.loads(f.read_text()) if f.exists() else {}

DOTS = re.compile(r'[•·．.]+')
LEADER = re.compile(r'(?:[•·．]{2,}|\.{3,})')  # 目录点线，避免把正文里的小数点/序号当成目录
CJK = re.compile(r'[\u4e00-\u9fff]')
CJK_RUN = re.compile(r'[\u4e00-\u9fff]+')
FIX = [
    ('旳', '的'), ('約', '的'), ('钓', '的'), ('洙', '沫'), ('屆', '爬'),
    ('売', '壳'), ('蜈松', '蜈蚣'), ('逃遲', '逃避'), ('相隅', '相隔'),
    ('相很', '相隔'), ('螂蛛', '蜘蛛'), ('会被蛇', '会被蛀'), ('愁霸', '称霸'),
    ('舍物', '食物'), ('好蝣', '蜉蝣'), ('稍子', '箱子'), ('鱗', '鳞'),
    ('鮭', '鲢'), ('動', '动'), ('圓', ''), ('頁', ''), ('・', ''),
]
TITLE_FIX = FIX + [('动约', '动物'), ('小虫子是怎样到琥珀里去明', '小虫子是怎样到琥珀里去的'),
                   ('螺売', '螺壳'), ('到琥珀里去明', '到琥珀里去的')]
# 高频漏字/误识：只做有把握的局部修补
FIX_RE = [
    (r'螃蟹鳃', '螃蟹的鳃'), (r'[—–−]样', '一样'), (r'坚硬头', '坚硬的头'),
    (r'水里时候', '水里的时候'), (r'水[！!]1溶解氧', '水里溶解的氧'),
    (r'水丝\s*溶解', '水里溶解'), (r'上面两侧：', '上面的两侧；'),
    (r'自色', '白色'), (r'自沫', '白沫'), (r'两例', '两侧'), (r'個匐', '匍匐'),
    (r'己经', '已经'), (r'漂穆', '漂移'), (r'松软鳃', '松软的鳃'),
]


def postfix(s):
    for pat, rep in FIX_RE:
        s = re.sub(pat, rep, s)
    return s


def clean(s, title=False):
    for a, b in (TITLE_FIX if title else FIX):
        s = s.replace(a, b)
    s = re.sub(r'\s+', '', s)
    if not title:
        s = postfix(s)
    if title:
        return s.strip('，,、；;：:•·.。！？?()"“”‘’ ')
    return s.strip('，,、：:•·. ')


def vol_meta(stem, all_stems):
    subj, part = re.match(r'《十万个为什么》(.+)_([12])', stem).groups()
    has_pair = any(re.match(r'《十万个为什么》' + re.escape(subj) + r'_(%s)' % ('2' if part == '1' else '1') + r'$', s) for s in all_stems)
    name = subj + ('（上）' if part == '1' else '（下）') if has_pair else subj
    return {'id': stem, 'name': name, 'subject': subj, 'part': part, 'pdf': stem + '.pdf'}


def load_pages(stem, use_toc_hi=True):
    pages = {}
    for f in glob.glob(str(CACHE / stem / 'chunks' / '*.json')):
        pages.update({int(k): v for k, v in json.loads(Path(f).read_text()).items()})
    f = CACHE / stem / 'toc_hi.json'
    if use_toc_hi and f.exists():
        pages.update({int(k): v for k, v in json.loads(f.read_text()).items()})
    return pages


def toc_pages(pages):
    def dots(pg):
        return sum(1 for y, x, h, t in pages.get(pg, []) if LEADER.search(t) and 0.15 < y < 0.9)
    hits = [pg for pg, lines in pages.items() if dots(pg) >= 5 and pg < 40]
    if not hits:
        return []
    a, b = min(hits), max(hits)
    # 最后一页目录的点线行可能只有 5～7 条，从已知目录页向两侧延伸补齐
    while a - 1 >= 1 and dots(a - 1) >= 3:
        a -= 1
    while b + 1 < 40 and dots(b + 1) >= 3:
        b += 1
    return [p for p in range(a, b + 1) if dots(p) >= 3]


def parse_toc(pages, tocpgs):
    entries = []
    for pg in tocpgs:
        rows = sorted(pages[pg], key=lambda r: (r[0], r[1]))
        nums = []
        for y, x, h, t in rows:
            if x > 0.6 and len(DOTS.sub('', t)) <= 8:
                ms = re.findall(r'\d{1,3}', t)
                if ms:
                    nums.append([y, int(ms[-1]), False])
        titles = []
        for r in rows:
            y, x, h, t = r
            if not (x < 0.45 and 0.1 < y < 0.88):
                continue
            s = DOTS.sub(' ', t).strip()
            s = re.sub(r'\s+', '', s)
            m = re.search(r'(\d{1,3})$', s)
            inline = int(m.group(1)) if m else None
            s = re.sub(r'\d{1,3}$', '', s) if m else s
            if len(clean(s, True)) < 4:
                continue
            titles.append({'y': y, 's': s, 'inline': inline, 'n': None, 'dy': 0})
        for t in titles:
            if t['inline'] is not None:
                t['n'] = t['inline']
                continue
            best = None
            for nu in nums:
                d = nu[0] - t['y']
                if -0.010 <= d <= 0.048 and (best is None or abs(d) < best[0]):
                    best = (abs(d), nu)
            if best:
                t['n'] = best[1][1]; t['dy'] = best[1][0] - t['y']; best[1][2] = True
        for t in titles:
            if t['n'] is None:
                continue
            s = t['s']
            if t['dy'] > 0.02:
                for y, x, h, tt in rows:
                    if t['y'] + 0.005 < y < t['y'] + t['dy'] + 0.012 and x < 0.5:
                        extra = clean(DOTS.sub('', tt), True)
                        extra = re.sub(r'\d{1,3}$', '', extra)
                        if 1 <= len(extra) <= 22:
                            s += extra
            title = clean(s, True)
            if len(title) < 4 or title.isdigit():
                continue
            entries.append([title, t['n'], pg])
    out, last = [], -1
    for t, n, pg in entries:
        if n <= last or n > 400 or (out and t == out[-1][0]):
            continue
        out.append([t, n, pg]); last = n
    return out


def _toc_title_rows(pages, tp):
    out = []
    for pg in tp:
        for y, x, h, t in sorted(pages[pg], key=lambda r: (r[0], r[1])):
            if x < 0.45 and 0.1 < y < 0.88:
                s = re.sub(r'\s+', '', DOTS.sub(' ', t))
                s = re.sub(r'\d{1,3}$', '', s)
                s = clean(s, True)
                if len(s) >= 4:
                    out.append(s)
    return out


def _body_title_candidates(pages, off, maxp):
    import statistics
    out = []
    for pg, rows in pages.items():
        printed = pg - off
        if printed < 1 or printed > maxp:
            continue
        hs = [r[2] for r in rows if r[1] <= 0.7 and 0.1 < r[0] < 0.88 and r[2] > 0.0185]
        med = statistics.median(hs) if hs else 0.025
        xs = [r[1] for r in rows if r[1] <= 0.7 and 0.1 < r[0] < 0.88]
        lo = min(xs) if xs else 0.1
        for y, x, h, t in rows:
            z = DOTS.sub('', t).strip()
            if (0.1 < y < 0.88 and x > max(0.19, lo + 0.04) and h >= max(med * 1.02, 0.025)
                    and 6 <= len(z) <= 34 and z.endswith(('？', '?')) and '。' not in z):
                out.append((printed, z))
    return out


def catalog_entries(stem, pages=None):
    """目录条目 = 目录页解析结果 + 用正文篇名补齐漏掉页码的目录标题。
    扫描件有些目录页右侧页码列太淡，整列漏识别；这里把「有标题、没页码」的条目
    与正文里居中的篇名行配对，从正文页反推印刷页码，保证目录与正文共用同一套条目。
    """
    pages = pages if pages is not None else load_pages(stem)
    tp = toc_pages(pages)
    base = [[t, n, pg] for t, n, pg in parse_toc(pages, tp)]
    off = offset_of(pages)
    maxp = max(pages) - off
    got = [t for t, _, _ in base]
    unmatched = [z for z in _toc_title_rows(pages, tp)
                 if not any(difflib.SequenceMatcher(None, z, g).ratio() >= 0.78 for g in got)]
    if not unmatched:
        return base
    bt = _body_title_candidates(pages, off, maxp)
    best = {}
    for z in unmatched:
        r, pg, _ = max(((difflib.SequenceMatcher(None, z, b).ratio(), pg, b) for pg, b in bt),
                       default=(0, 0, ''))
        if r < 0.68 or pg < 1 or pg > maxp:
            continue
        if pg not in best or r > best[pg][0]:
            best[pg] = (r, z)
    for pg, (r, z) in best.items():
        if any(abs(n - pg) <= 2 and difflib.SequenceMatcher(None, z, t).ratio() >= 0.6
               for t, n, _ in base):
            continue
        base.append([z, pg, tp[0] if tp else 0])
    base.sort(key=lambda e: (e[1], e[2]))
    out, last = [], -1
    for t, n, pg in base:
        if n <= last or n > 400 or (out and t == out[-1][0]):
            continue
        out.append([t, n, pg]); last = n
    return out


def offset_of(pages):
    c = collections.Counter()
    for pg, lines in pages.items():
        for y, x, h, t in lines:
            s = DOTS.sub('', t).strip()
            if y > 0.82 and re.fullmatch(r'\d{1,3}', s) and (x < 0.3 or x > 0.7):
                c[pg - int(s)] += 1
    return c.most_common(1)[0][0] if c else 14


def offset_stats(pages):
    c = collections.Counter()
    for pg, lines in pages.items():
        for y, x, h, t in lines:
            s = DOTS.sub('', t).strip()
            if y > 0.82 and re.fullmatch(r'\d{1,3}', s) and (x < 0.3 or x > 0.7):
                c[pg - int(s)] += 1
    tot = sum(c.values())
    return (c.most_common(1)[0][1] / tot) if tot else 0.0, tot


def display_title(t):
    return t if t.endswith(('？', '?', '！')) else t + '？'


def concept_scores(text, concepts):
    sc = collections.Counter()
    for c in concepts:
        for k in c['keys']:
            n = text.count(k)
            if n:
                sc[c['id']] += n * min(len(k), 3)
    return sc


def topics_of(title, body, concepts):
    scored = collections.Counter()
    for cid, s in concept_scores(title, concepts).items():
        scored[cid] += s * 5
    for cid, s in concept_scores(body[:600], concepts).items():
        scored[cid] += min(s, 5)
    return [cid for cid, _ in scored.most_common(4) if scored[cid] >= 4]


def syllables(s):
    out = []
    for run in CJK_RUN.findall(s):
        out.extend(x[0] for x in pinyin(run, style=Style.TONE, heteronym=False))
    return ' '.join(out)


def common_chars():
    s = set()
    for b1 in range(0xB0, 0xD8):
        for b2 in range(0xA1, 0xFF):
            try:
                s.add(bytes([b1, b2]).decode('gb2312'))
            except UnicodeDecodeError:
                pass
    return s


STOP_TITLE = set('''什么 为什么 怎样 怎么样 怎么 如何 哪些 哪个 哪里 哪儿 是不是 能不能 有没有 可以 能够
应该 需要 可能 已经 还是 只是 这样 那样 时候 地方 东西 人们 我们 他们 这个 那个 一个 一种 许多
很多 非常 十分 一般 通常 常常 经常 总是 有时 有时候 因为 所以 如果 就是 但是 而且 或者 不过
虽然 然后 于是 因此 由于 其实 原来 现在 知道 觉得 认为 表示 说明 发现 利用 进行 产生 变成 成为
叫做 称为 属于 具有 没有 不是 不能 不会 不用 起来 出来 下来 上来 过去 过来 有些 有的 之一 等等
怎么回事 一回事 能测 是从 人会 结在 好像 好象'''.split())
LIGHT_WORDS = set('''是 有 会 能 要 说 来 去 到 在 用 做 使 让 把 被 给 对 从 向 与 和 及 或 而 但 却 就 也 都
还 又 才 只 不 没 很 最 更 比 再 为 以 之 其 这 那 它 他 她 我 你 们 时 后 前 中 里 上 下 内 外 面 边 头
知道 看到 看见 发现 利用 表示 说明 认为 需要 应该 可能 可以 能够 进行 产生 变成 成为 开始 出现 存在
发生 得到 处理 形成 变化'''.split())
ALLOW_SINGLE = set('''冰水声电光热风气力盐糖油酒醋茶药血骨牙眼耳鼻舌手脚脑心肺肝胃肠皮毛根叶花果种土石沙泥
金铁铜钢煤纸布丝棉米豆菜瓜肉鱼虾蟹蜂蛋奶鸟虫蛇兽树草苗木竹''')
GENERIC_VERBS = set('坏 来 去 有 是 说 做 用 到 成 生 变 看 听 想 要 能 会'.split())


def title_keywords(title):
    """题目里的实词：[{'text','weight'}]，供摘要打分与核心概念提取。"""
    out = []
    if not _HAS_JIEBA:
        for w in re.findall(r'[\u4e00-\u9fff]{2,4}', title):
            if w not in STOP_TITLE and w not in [x['text'] for x in out]:
                out.append({'text': w, 'weight': 2.4})
        return out
    for w, f in pseg.cut(title):
        if not re.search(r'[\u4e00-\u9fff]', w) or w in STOP_TITLE:
            continue
        if len(w) == 1:
            if w in ALLOW_SINGLE and f == 'n':
                out.append({'text': w, 'weight': 1.2})
            continue
        if f.startswith('n') or f in ('vn', 'an', 'a', 'v'):
            if any(x['text'] == w for x in out):
                continue
            out.append({'text': w, 'weight': 2.4})
    return out


def _summary_fallback(title, paras):
    text = ''.join(paras)[:3000]
    sents = [s.strip() for s in re.split(r'[。！？；]', text)
             if 10 <= len(s.strip()) <= 90 and s.count('“') == s.count('”')
             and not s.startswith(('，', '、', '：', '；'))]
    if not sents:
        return '本篇讲「' + display_title(title) + '」，答案就藏在正文里。'
    kws = set(re.findall(r'[\u4e00-\u9fff]{2,4}', title))
    best, bs = None, -1
    for s in sents:
        if difflib.SequenceMatcher(None, s, title).ratio() > 0.55:
            continue
        score = sum(1 for k in kws if k in s) * 2
        score += sum(1 for w in ('原来', '因为', '由于', '这是', '所以', '因此', '其实', '就', '主要', '靠', '是') if w in s)
        score -= abs(len(s) - 42) / 25
        if score > bs:
            best, bs = s, score
    s = best or sents[0]
    if len(s) > 76:
        cut = s.rfind('，', 0, 76)
        s = s[:cut if cut > 30 else 74] + '…'
    return s + '。'


def summary_of(title, paras, key=None):
    """从正文挑选一句最像「答案」的句子作知识导读摘要。"""
    if not _HAS_JIEBA:
        return _summary_fallback(title, paras)
    kws = title_keywords(title)
    tclean = re.sub(r'[^\u4e00-\u9fff]', '', title)
    is_how = bool(re.search(r'怎样|怎么|如何|方法', title))
    is_def = bool(re.search(r'什么是|什么叫|是什么|什么叫作|是哪|是指', title))
    cands = []
    for pi, para in enumerate(paras):
        for si, s in enumerate(re.findall(r'[^。！？；]+[。！？；]?', para)):
            s = s.strip()
            if len(s) < 14 or len(s) > 110:
                continue
            if s.endswith(('？', '?')) or '为什么' in s:
                continue
            if s.count('“') != s.count('”'):
                continue
            if s[0] in '，、：；':
                continue
            if difflib.SequenceMatcher(None, s, title).ratio() > 0.55:
                continue
            if any(x in s for x in ('〔', '…', '。。')):
                continue
            score = 0.0
            hit = 0
            for kw in kws:
                if kw['text'] in s:
                    score += kw['weight']
                    hit += 1
            bg_hit = 0
            for i in range(len(tclean) - 1):
                bg = tclean[i:i + 2]
                if bg in s and bg not in ('什么', '怎样', '怎么', '如何', '为什'):
                    bg_hit += 1
            score += min(2.0, bg_hit * 0.35)
            if hit == 0 and bg_hit == 0:
                continue  # 与题目毫无关系、只是碰巧带因果词的句子不要
            for pat, wt in (('是因为', 4.0), ('这是因为', 3.2), ('这是由于', 4.0), ('因为', 2.4),
                            ('由于', 2.4), ('所以', 1.0), ('因此', 1.0), ('原来', 2.0), ('其实', 1.4),
                            ('主要', 1.0), ('靠', 0.8), ('可以', 0.4), ('能够', 0.4), ('能', 0.3),
                            ('会', 0.3), ('是', 0.3)):
                if pat in s:
                    score += wt
            if is_how:
                for pat, wt in (('先', 1.2), ('再', 0.8), ('然后', 0.6), ('利用', 1.4), ('应用', 1.6),
                                ('方法', 1.6), ('通过', 1.2), ('原理', 1.6), ('步骤', 1.2), ('把', 0.3),
                                ('用', 0.3)):
                    if pat in s:
                        score += wt
            if is_def:
                for pat, wt in (('叫做', 2.6), ('称为', 2.4), ('就是', 2.0), ('是指', 2.4), ('叫', 1.2),
                                ('是一种', 1.5)):
                    if pat in s:
                        score += wt
                        break
            for pat, wt in (('实际上', 0.8), ('首先', 1.2), ('其次', 0.8), ('再次', 0.6), ('终于', 0.5),
                            ('表明', 0.6), ('证明', 0.6), ('说明', 0.4)):
                if pat in s:
                    score += wt
            if '：' in s or ':' in s:
                score -= 1.0
            score -= min(si, 3) * 0.1
            if re.match(r'^(所以|因此|于是|总之|可见|由此可见|这就是说|也就是说|所以说|换句话说)', s):
                score -= 1.8
            elif re.match(r'^(但|而|不过|可是|然而)', s):
                score -= 1.0
            elif re.match(r'^(这|那|它|他|她|其|此)', s):
                score -= 0.3
            if re.match(r'^(如果|假如|要是|我们|你看|大家|此外|另外|还有)', s):
                score -= 1.0
            if re.search(r'(大帝|国王|皇帝|传说|故事|神话|魔法|笑话|据说)', s):
                score -= 1.4
            if re.match(r'^(在.{0,6}(世纪|年代|以前|年前|古代|古时|从前)|很久以前|古时候|从前|传说)', s):
                score -= 2.6
            if re.search(r'(传说|据说|很久以前|古时候|从前|在.{1,4}世纪)', s):
                score -= 1.4
            if re.search(r'(还认为|曾认为|曾经认为|错误地认为|以为|假说)', s):
                score -= 1.8
            if re.search(r'(要想知道|想知道|该怎样|怎样测量|故事)', s):
                score -= 1.4
            if re.search(r'(我们在.{0,8}看到|从来没有看到|你看|大家知道|我们知道)', s):
                score -= 1.0
            score -= abs(len(s) - 42) / 18.0
            score -= len(re.findall(r'[A-Za-z0-9%°～—〔〕|]', s)) * 0.25
            cands.append((score, s))
    if not cands:
        return '本篇讲「' + display_title(title) + '」，答案就藏在正文里。'
    cands.sort(key=lambda x: -x[0])
    best = cands[0][1]
    best = re.sub(r'^(所以|因此|于是|总之|可见|由此可见|这就是说|也就是说|所以说|换句话说)[，,、]?', '', best).strip()
    best = re.sub(r'[；，、]+$', '', best)
    if len(best) > 76:
        cut = max(best.rfind('，', 0, 72), best.rfind('；', 0, 72))
        if cut < 28:
            cut = 72
        best = best[:cut].rstrip('，；、') + '…'
    elif not re.search(r'[。！？…]$', best):
        best = best.rstrip('；，、') + '。'
    return best


def core_of(title, paras, cids, concepts, meta):
    """按篇提取 2～3 个核心概念词：优先题目实词，不足时从正文前两段补。"""
    if not _HAS_JIEBA:
        c0 = next((c for c in concepts if c['id'] == (cids[0] if cids else None)), None)
        return c0['tags'][:3] if c0 else [meta['subject'], '观察与实验']
    out = []
    for kw in title_keywords(title):
        w = kw['text']
        if len(w) == 1 and w not in ALLOW_SINGLE:
            continue
        if w in GEN_TAGS_SKIP or w in out:
            continue
        if any(w in x or x in w for x in out):
            continue
        out.append(w)
        if len(out) >= 3:
            break
    if len(out) < 2:
        body = ''.join(paras[:2])[:500]
        cnt = collections.Counter()
        for w, f in pseg.cut(body):
            if len(w) < 2 or not re.search(r'[\u4e00-\u9fff]', w):
                continue
            if w in STOP_TITLE or w in LIGHT_WORDS or w in GEN_TAGS_SKIP:
                continue
            if not (f.startswith('n') or f in ('vn', 'an')):
                continue
            if w not in out and not any(w in x or x in w for x in out):
                cnt[w] += 1
        for w, n in cnt.most_common(8):
            if len(out) >= 2:
                break
            if len(out) == 1 and n < 2:
                break
            if w not in out and not any(w in x or x in w for x in out):
                out.append(w)
    return out[:3]


GEN_TAGS_SKIP = set('处理 形成 发生 变化 出现 开始 进行 能测 是从 作用 结果 原因 问题 方法 情况 过程'.split())
ANCHOR_TRANS = ('但是', '可是', '不过', '然而', '因此', '所以', '因而', '于是', '总之', '其实', '原来', '可见')


def conclusion_clause(text, summary):
    """摘要句所在段落里最像结论的那个子句（含因果/解释提示词，否则取末句），过长不要。"""
    s = re.sub(r'[。！？；，、\s…]+$', '', str(summary or ''))
    if len(s) < 8:
        return None
    head = s[:24]
    i = text.find(head)
    if i < 0:
        return None
    end = text.find('。', i)
    sent = text[i:(end if end > 0 else i + len(s))]
    clauses = [c for c in re.split(r'[，；：]', sent) if len(c) >= 4]
    if not clauses:
        return None
    pick = None
    for c in clauses:
        if re.search(r'因为|由于|所以|因此|其实|原来|就是|是指|主要|靠|才能|就会|便能', c):
            pick = c
            break
    pick = pick or clauses[-1]
    return pick if 4 <= len(pick) <= 34 else None


def para_anchors(paras, summary, core):
    """每段的语义锚点：a=结论子句/转折词（琥珀），b=关键实体（深蓝）。由 jieba 在构建期计算。"""
    if not _HAS_JIEBA:
        return []
    try:
        import jieba.analyse
    except Exception:
        return []
    entities = [c for c in (core or []) if len(c) >= 2]
    out = []
    for text in paras:
        amber, blue = [], []
        cl = conclusion_clause(text, summary)
        if cl:
            amber.append(cl)
        for w in ANCHOR_TRANS:
            if len(amber) >= 3:
                break
            i = text.find(w)
            if i < 0:
                continue
            if any(i >= text.find(a) and i < text.find(a) + len(a) for a in amber):
                continue
            amber.append(w)
        cands = list(entities)
        try:
            for w in jieba.analyse.extract_tags(text, topK=6, allowPOS=('n', 'nr', 'ns', 'nt', 'nz', 'vn', 'an')):
                if w not in cands:
                    cands.append(w)
        except Exception:
            pass
        for w in cands:
            if len(blue) >= 3:
                break
            if len(w) < 2 or w in LIGHT_WORDS or w in STOP_TITLE or w in GEN_TAGS_SKIP or w in amber:
                continue
            if w in text and w not in blue and not any(w in a for a in amber):
                blue.append(w)
        out.append({'a': amber, 'b': blue})
    return out


def build_volume(stem, meta, catalog_all, concepts, subj_notes, common):
    pages = load_pages(stem)
    tp = toc_pages(pages)
    toc = catalog_entries(stem, pages)
    off = offset_of(pages)
    maxp = max([t[1] for t in toc] + [pg - off for pg in pages]) if toc else max(pg - off for pg in pages)
    print(f'  {meta["name"]}: 目录 {len(toc)} 篇, 目录页 {tp}, 偏移 {off}, 正文 {maxp} 页', flush=True)

    # 1) 逐页抽取正文行
    body = {}
    for pg, lines in pages.items():
        printed = pg - off
        if printed < 1 or printed > maxp + 1:
            continue
        rows = []
        for y, x, h, t in sorted(lines, key=lambda r: (r[0], r[1])):
            # 部分扫描页左边界偏移到 x≈0.02~0.09，旧阈值 0.09 会整页丢掉正文；
            # 放宽后由下面的字数/字高过滤继续挡掉页边噪声
            if not (0.07 < y < 0.89 and 0.02 < x < 0.95 and 0.0185 < h < 0.05):
                continue
            s = clean(t)
            s = re.sub(r'^\d{1,3}$', '', s)
            if len(CJK.findall(s)) < 2:
                continue
            if x > 0.70:
                rows.append({'y': y, 'x': x, 'h': h, 's': s, 'kind': 'author'})
            else:
                rows.append({'y': y, 'x': x, 'h': h, 's': s, 'kind': 'line'})
        if rows:
            body[printed] = rows

    # 2) 找每篇标题在正文中的位置
    anchors = []
    anchor_hits = 0
    title_cont = set()   # 折成两行的篇名，第二行不进正文
    anchor_off = []
    for i, (title, page, _) in enumerate(toc):
        cand = []
        a = re.sub(r'[^\u4e00-\u9fff]', '', title)
        for printed in (page - 1, page, page + 1):
            rows = body.get(printed, [])
            for j, r in enumerate(rows):
                if r['kind'] != 'line' or r['x'] > 0.7 or len(r['s']) < 5:
                    continue
                b = re.sub(r'[^\u4e00-\u9fff]', '', r['s'])
                # 篇名居中排、单独成行；正文里的小标题通常和段首缩进对齐
                bonus = 0.06 if r['x'] > 0.25 else 0.0
                pen = abs(printed - page) * 0.08
                ratio = difflib.SequenceMatcher(None, a, b).ratio()
                if ratio >= 0.52:
                    cand.append((ratio + bonus - pen, printed, j, ratio, False))
                if j + 1 < len(rows):
                    r2 = rows[j + 1]
                    if (r2['kind'] == 'line' and r['x'] > 0.25 and r2['x'] > 0.25 and
                            0 < r2['y'] - r['y'] < 0.06 and len(r['s']) <= 22 and len(r2['s']) <= 22):
                        b2 = b + re.sub(r'[^\u4e00-\u9fff]', '', r2['s'])
                        ratio2 = difflib.SequenceMatcher(None, a, b2).ratio()
                        if ratio2 >= 0.52 and ratio2 > ratio:
                            cand.append((ratio2 + bonus - pen, printed, j, ratio2, True))
        if cand:
            _, printed, j, _, two = max(cand)
            anchor = (printed, j)
            anchor_hits += 1
            if two:
                title_cont.add((printed, j + 1))
            if printed != page:
                anchor_off.append(i + 1)
        else:
            rows = body.get(page, [])
            anchor = (page, 0) if rows else (page, -1)
        anchors.append(anchor)
    # 单调递增
    for i in range(1, len(anchors)):
        if anchors[i] <= anchors[i - 1]:
            anchors[i] = (max(anchors[i - 1][0], toc[i][1]), -1)

    # 3) 顺序切分：标题行 -> 篇，缩进 -> 段落
    order = sorted(body)
    structure = {p: {'paras': [], 'marks': [], 'author': '', 'aid': -1} for p in order}
    flat = []
    for p in order:
        for j, r in enumerate(body[p]):
            flat.append((p, j, r))
    amap = {(p, j): i for i, (p, j) in enumerate(anchors) if j >= 0}
    for i, (p, j) in enumerate(anchors):
        if j < 0 and p in body and body[p]:
            amap.setdefault((p, 0), i)
    # 绕图/双栏页不能用全页统一缩进阈值：先按 x 聚类找「栏基线」，
    # 一行相对所属基线右移 >0.028 才是段落首行；栏切换时强制另起一段。
    def classify(pg, rows, mode):
        xs = [r['x'] for j, r in enumerate(rows)
              if r['kind'] == 'line' and (pg, j) not in amap and (pg, j) not in title_cont]
        clusters = []
        for x in sorted(xs):
            if clusters and x - clusters[-1][-1] <= 0.012:
                clusters[-1].append(x)
            else:
                clusters.append([x])
        cs = sorted((sum(c) / len(c), len(c)) for c in clusters)
        cnt = dict(cs)
        if mode == 0:
            # 简易规则：出现次数多的簇为栏，右侧约两字宽的簇视为缩进
            bases = []
            for b, _ in cs:
                if any(0.025 < b - z <= 0.11 for z in bases):
                    continue
                bases.append(b)
            out = {}
            for j, r in enumerate(rows):
                if r['kind'] != 'line' or (pg, j) in amap or (pg, j) in title_cont:
                    continue
                b = min(bases, key=lambda z: abs(r['x'] - z))
                out[j] = ('start' if r['x'] - b > 0.028 else 'cont', b)
            return out
        # 缩进簇：位于某个高频簇右侧约两个字宽（0.03~0.09），行数明显更少
        indent = {}
        for b, n in cs:
            par = [(z, m) for z, m in cs if 0.03 <= b - z <= 0.09 and m >= max(2 * n, 3)]
            if par and n <= 4:
                indent[b] = min(par, key=lambda t: abs(b - t[0] - 0.058))[0]
        bases = []
        for b, _ in cs:
            if b in indent:
                continue
            if bases and b - bases[-1] <= 0.04:
                if cnt[b] > cnt[bases[-1]]:
                    bases[-1] = b
            else:
                bases.append(b)
        if not bases:
            bases = [0.15]
        out = {}
        for j, r in enumerate(rows):
            if r['kind'] != 'line' or (pg, j) in amap or (pg, j) in title_cont:
                continue
            c = min(cs, key=lambda t: abs(r['x'] - t[0]))[0]
            b = min(bases, key=lambda z: abs(r['x'] - z))
            kind = 'start' if (c in indent or r['x'] - b > 0.042) else 'cont'
            out[j] = (kind, b)
        return out
    def seg_score(rows, cs):
        # 真实的短段落一般以句末标点收尾；被切碎的 OCR 行通常不是
        paras, cur, prev = [], '', None
        for j, r in enumerate(rows):
            if r['kind'] != 'line' or (cs.get(j) is None):
                if cur: paras.append(cur); cur = ''
                prev = None
                continue
            kind, base = cs[j]
            if kind == 'start' or (prev is not None and abs(base - prev) > 0.03):
                if cur: paras.append(cur); cur = ''
            prev = base
            cur += r['s']
        if cur: paras.append(cur)
        bad = sum(1 for s in paras if len(s) < 45 and not s.endswith(('。', '！', '？', '”', '’', '）')))
        huge = sum(1 for s in paras if len(s) > 450)
        return bad * 2 + huge * 3 + len(paras) * 0.15
    cls = {}
    med_h = {}
    for p in order:
        cand = [classify(p, body[p], m) for m in (0, 1)]
        cls[p] = min(cand, key=lambda c: seg_score(body[p], c))
        hs = sorted(r['h'] for r in body[p] if r['kind'] == 'line')
        med_h[p] = hs[len(hs) // 2] if hs else 0.025

    cur_aid, para, last_p = -1, '', None
    article_paras = collections.defaultdict(list)

    def flush(p):
        nonlocal para
        if para:
            para = postfix(para)
            if p in structure:
                structure[p]['paras'].append(para)
            article_paras[cur_aid].append(para)
        para = ''

    prev_base = None
    for p, j, r in flat:
        if last_p is not None and p != last_p:
            flush(last_p); prev_base = None
        if last_p != p:
            structure[p]['aid'] = cur_aid
        last_p = p
        key = (p, j)
        if key in title_cont:
            continue
        if key in amap:
            flush(p); prev_base = None
            cur_aid = amap[key]
            structure[p]['marks'].append({'at': len(structure[p]['paras']),
                                          'n': cur_aid + 1,
                                          't': display_title(toc[cur_aid][0])})
            continue
        if r['kind'] == 'author' or re.fullmatch(r'（[\u4e00-\u9fff]{2,10}）', r['s']):
            flush(p); prev_base = None
            structure[p]['author'] = r['s'].strip('（）()')
            continue
        kind, base = cls[p].get(j, ('cont', None))
        # 清掉混入正文的插图标注与篇名残片
        cc = len(CJK.findall(r['s']))
        # 图注字号明显小于本页正文；用相对字高。宁可放进个别图注（校对任务可删），也不误删正文
        if cc <= 6 and r.get('h', 0.03) < 0.70 * med_h[p] and not r['s'].endswith(('。', '！', '？', '”', '’', '）')):
            continue
        if cc <= 9 and not r['s'].endswith(('。', '！', '？', '”', '’', '）', '，')) and abs(r['x'] - base) > 0.10:
            continue
        if 5 <= cc <= 18:
            a = re.sub(r'[^\u4e00-\u9fff]', '', r['s'])
            isfrag = any(difflib.SequenceMatcher(None, a,
                         re.sub(r'[^\u4e00-\u9fff]', '', t)[:len(a)]).ratio() >= 0.78
                         for t, _, _ in toc)
            if isfrag:
                continue
        if kind == 'start' or (prev_base is not None and base is not None and abs(base - prev_base) > 0.03):
            flush(p)
        prev_base = base
        para += r['s']
    flush(last_p)

    # 4) 拼音与每页结构
    page_data = []
    for p in order:
        d = structure[p]
        if not d['paras'] and not d['marks']:
            continue
        page_data.append({'p': p, 'aid': d['aid'], 'marks': d['marks'],
                         'author': d['author'], 'paras': d['paras'],
                         'py': [syllables(s) for s in d['paras']]})

    # 5) 篇章正文（用于连续排版、导读、检索、低频字）
    END = ('。', '！', '？', '；', '”', '’', '…', '）')
    def merge_continuations(paras):
        # 原书段落跨印刷页时被切断，按篇重排要把续句接回去
        out = []
        for s in paras:
            if out and not out[-1].endswith(END):
                out[-1] += s
            else:
                out.append(s)
        return out
    proof = read_corr(stem, 'proof')
    annot = read_corr(stem, 'annotate')
    notes = read_corr(stem, 'notes')
    cid_set = {c['id'] for c in concepts}
    applied, stale = 0, []
    done_edits = set()
    articles = []
    for i, (title, page, _) in enumerate(toc):
        end = toc[i + 1][1] if i + 1 < len(toc) else maxp + 1
        paras = merge_continuations(article_paras[i])
        # 跨页拼接偶尔把上一页的句末标点留在篇首，去掉（段落不会以这些标点开头）
        if paras:
            paras[0] = paras[0].lstrip('，。？！、；：”）」')
            if not paras[0]:
                paras.pop(0)
        # 篇尾若混入下一篇标题的残片，去掉它
        if paras and len(paras[-1]) <= 26 and not paras[-1].endswith(END):
            tail = re.sub(r'[^\u4e00-\u9fff]', '', paras[-1])
            if any(difflib.SequenceMatcher(None, tail,
                   re.sub(r'[^\u4e00-\u9fff]', '', t)[:len(tail)]).ratio() >= 0.8
                   for t, _, _ in toc):
                paras.pop()
        # 校对修正：按上下文定位，只在上下文内替换。篇目边界调整后，相邻篇的条目也可能落在本篇
        # 先在原文上定位全部条目，再从右往左一次性替换，避免上下文互相重叠的条目彼此失效
        spans = []
        for nn in (i + 1, i, i + 2):
            for k_e, e in enumerate(proof.get(str(nn), [])):
                if (nn, k_e) in done_edits:
                    continue
                hit = [k for k, s in enumerate(paras) if s.count(e['context']) == 1]
                if len(hit) != 1:
                    continue
                k = hit[0]
                pos = paras[k].index(e['context']) + e['context'].index(e['from'])
                spans.append((k, pos, pos + len(e['from']), e['to'], (nn, k_e)))
        last_start = {}
        for k, s0, s1, to, key in sorted(spans, key=lambda t: (t[0], t[1]), reverse=True):
            if s1 > last_start.get(k, 10 ** 9):
                continue  # 与右侧已替换的片段重叠
            paras[k] = paras[k][:s0] + to + paras[k][s1:]
            last_start[k] = s0
            done_edits.add(key)
            applied += 1
        text = ''.join(paras)
        ann = annot.get(str(i + 1), {})
        cids = [c for c in ann.get('concepts', []) if c in cid_set] or topics_of(title, text, concepts)
        sm = summary_of(title, paras)
        cjk = CJK.findall(text[:1500])
        rare = collections.Counter(c for c in cjk if c not in common)
        ratio = sum(rare.values()) / max(1, len(cjk))
        core = core_of(title, paras, cids, concepts, meta)
        authors = [d['author'] for d in page_data if page <= d['p'] < end and d['author']]
        last = max([d['p'] for d in page_data if d['aid'] == i] or [page])
        articles.append({
            'n': i + 1, 'title': display_title(title), 'page': page,
            'end': end, 'last': last, 'summary': sm, 'cids': cids[:3],
            'core': core, 'rare': [c for c, _ in rare.most_common(8)],
            'easy': ratio <= 0.03, 'ratio': round(ratio, 4),
            'chars': len(text), 'text': text,
            'paras': paras, 'py': [syllables(s) for s in paras],
            'author': authors[-1] if authors else '',
            'annLinks': ann.get('links'),
            'anchors': para_anchors(paras, sm, core),
            'notes': [x for x in notes.get(str(i + 1), []) if x.get('status') == 'approved'],
        })
    alltext = ''.join(a['text'] for a in articles)
    for nn, lst in proof.items():
        for k_e, e in enumerate(lst):
            if (int(nn), k_e) not in done_edits and e['context'].replace(e['from'], e['to'], 1) not in alltext:
                stale.append({'n': int(nn), **e})
    page_map = [-1] * (maxp + 1)
    for d in page_data:
        if 0 <= d['p'] <= maxp:
            page_map[d['p']] = d['aid']
    oratio, ovotes = offset_stats(pages)
    diag = {'toc_count': len(toc), 'toc_pages': tp, 'offset': off,
            'offset_ratio': round(oratio, 3), 'offset_votes': ovotes,
            'anchor_hits': anchor_hits, 'anchor_offpage': anchor_off, 'max_page': maxp,
            'pdf_pages': ocr_meta(stem).get('pages'),
            'proof_applied': applied, 'proof_stale': stale}
    return {'meta': meta, 'toc': toc, 'offset': off, 'maxPage': maxp,
            'pageMap': page_map, 'articles': articles, 'diag': diag}


def concept_index(catalog_all, concepts):
    inv = collections.defaultdict(list)
    for stem, cat in catalog_all.items():
        for title, page in cat['entries']:
            for cid in topics_of(title, '', concepts)[:3]:
                inv[cid].append((stem, page, title))
    return inv


def score_targets(a, stem, inv):
    cids = a['cids'][:3] or ['animal']
    scored = {}
    kws = set(re.findall(r'[\u4e00-\u9fff]{2}', a['title']))
    for w, cid in enumerate(cids):
        for tgt in inv.get(cid, []):
            if tgt[0] == stem and tgt[1] == a['page']:
                continue
            s = 5 - w * 1.5
            s += min(4, sum(1 for k in kws if k in tgt[2]) * 0.8)
            s += difflib.SequenceMatcher(None, a['title'], tgt[2]).ratio() * 2
            old = scored.get((tgt[0], tgt[1]))
            if old is None or s > old[0]:
                scored[(tgt[0], tgt[1])] = (s, tgt, cid)
    return scored


def link_candidates(a, stem, inv, catalog_all, k=12):
    """供「关联标注」任务使用：跨学科候选，每个学科最多 3 条。"""
    out, per = [], collections.Counter()
    for s, tgt, cid in sorted(score_targets(a, stem, inv).values(), key=lambda v: -v[0]):
        sub = catalog_all[tgt[0]]['subject']
        if tgt[0] == stem or per[sub] >= 3:
            continue
        per[sub] += 1
        out.append({'v': tgt[0], 'p': tgt[1], 't': display_title(tgt[2]), 'cid': cid})
        if len(out) >= k:
            break
    return out


def _link_words(text, posmap):
    out = []
    if not _HAS_JIEBA:
        return out
    for w, f in pseg.cut(text):
        if len(w) < 2 or not re.search(r'[\u4e00-\u9fff]', w):
            continue
        if w in STOP_TITLE or w in LIGHT_WORDS:
            continue
        if f.startswith('n') or f in ('vn', 'an', 'v', 'a', 'ad'):
            out.append(w)
            if w not in posmap:
                posmap[w] = f
    return out


def tfidf_links(items, catalog_all, built_ids):
    """基于全篇 TF-IDF 余弦相似度挑选跨学科关联篇目，并给出共同的题目词作关联理由。"""
    posmap = {}
    docs, vects, norms = {}, {}, {}
    df = collections.Counter()
    for stem, a in items:
        text = (a['title'] + '。') * 3 + (a['summary'] + '。') * 2 + ''.join(a['paras'][:2])[:360]
        docs[id(a)] = collections.Counter(_link_words(text, posmap))
    for c in docs.values():
        for t in c:
            df[t] += 1
    N = len(docs)
    df_cap = max(30, int(N * 0.04))
    idf = {t: math.log(N / (d + 1)) + 1 for t, d in df.items() if 2 <= d <= df_cap}
    inv = collections.defaultdict(list)
    for key, c in docs.items():
        v = {}
        for t, tf in c.items():
            if t in idf:
                v[t] = (1 + math.log(tf)) * idf[t]
        vects[key] = v
        norms[key] = math.sqrt(sum(w * w for w in v.values())) or 1.0
        for t, w in v.items():
            inv[t].append((key, w))
    titlesets, coresets, idx = {}, {}, {}
    for stem, a in items:
        key = id(a)
        idx[key] = (stem, a)
        titlesets[key] = set(_link_words(a['title'], posmap))
        coresets[key] = set(_link_words(a['title'] + '。' + a['summary'], posmap))
    out = {}
    for stem, a in items:
        key = id(a)
        vi = vects[key]
        accum = collections.defaultdict(float)
        shared = collections.defaultdict(list)
        for t, w in vi.items():
            lst = inv[t]
            if len(lst) > 200:
                continue
            for other, wo in lst:
                if other == key:
                    continue
                accum[other] += w * wo
                shared[other].append((w * wo, t))
        scored = []
        for other, dot in accum.items():
            sim = dot / (norms[key] * norms[other])
            ostem, b = idx[other]
            same_subject = catalog_all.get(stem, {}).get('subject') == catalog_all.get(ostem, {}).get('subject')
            if not same_subject:
                sim *= 1.06
            scored.append((sim, other))
        scored.sort(key=lambda x: -x[0])
        picks, subs = [], set()
        for sim, other in scored:
            if len(picks) >= 3:
                break
            if sim < 0.14:
                continue
            ostem, b = idx[other]
            sub = catalog_all.get(ostem, {}).get('subject', ostem)
            if sub in subs and len(picks) < 2:
                continue
            sh = shared[other]
            sh_terms = [t for _, t in sh]
            if not any(t in coresets[key] and t in coresets[other] for t in sh_terms):
                continue
            top_sh = [t for _, t in sorted(sh, key=lambda x: -x[0])[:8]]
            if not any(t in titlesets[key] or t in titlesets[other] for t in top_sh):
                continue
            picks.append((other, ostem, b, sh))
            subs.add(sub)
        links = []
        for other, ostem, b, sh in picks:
            title_union = titlesets[key] | titlesets[other]
            terms = []
            for _, t in sorted(sh, key=lambda x: -x[0]):
                if t in terms or len(t) < 2 or t not in title_union:
                    continue
                pos = posmap.get(t, '')
                if not (pos.startswith('n') or pos in ('vn', 'an', 'v', 'a')):
                    continue
                terms.append(t)
                if len(terms) >= 2:
                    break
            if not terms:
                for _, t in sorted(sh, key=lambda x: -x[0]):
                    if t in terms or len(t) < 2:
                        continue
                    pos = posmap.get(t, '')
                    if not (pos.startswith('n') or pos in ('vn', 'an')):
                        continue
                    terms.append(t)
                    if len(terms) >= 2:
                        break
            why = '·'.join(terms) if terms and len('·'.join(terms)) <= 9 else (terms[0] if terms else '相关主题')
            links.append({'v': ostem, 'p': b['page'], 't': display_title(b['title']),
                          'c': why, 'built': ostem in built_ids})
        out[key] = links
    return out


def _fill_link_n(built):
    """给每条关联篇目补上目标篇号 n，供阅读器直接跳转到该篇（避免按页反查的偏差）。"""
    page_n = {}
    for stem, vol in built.items():
        for a in vol['articles']:
            page_n[(stem, a['page'])] = a['n']
    for stem, vol in built.items():
        for a in vol['articles']:
            for l in a.get('links', []):
                n = page_n.get((l['v'], l['p']))
                if l.get('built') and n:
                    l['n'] = n


def build_links(built, catalog_all, concepts, built_ids):
    cmap = {c['id']: c for c in concepts}
    inv = concept_index(catalog_all, concepts)
    titles = {(s, p): t for s, c in catalog_all.items() for t, p in c['entries']}
    pending = []
    for stem, vol in built.items():
        for a in vol['articles']:
            cids = a['cids'][:3] or ['animal']
            a['progress'] = cids[:2]
            if a.get('annLinks') is not None:
                a['links'] = [{'v': l['v'], 'p': l['p'],
                               't': display_title(titles.get((l['v'], l['p']), l.get('t', ''))),
                               'c': l['why'], 'built': l['v'] in built_ids}
                              for l in a['annLinks'] if (l['v'], l['p']) in titles][:3]
                continue
            pending.append((stem, a))
    if not pending:
        _fill_link_n(built)
        return
    if _HAS_JIEBA:
        all_items = [(stem, a) for stem, vol in built.items() for a in vol['articles']]
        res = tfidf_links(all_items, catalog_all, built_ids)
        for stem, a in pending:
            a['links'] = res.get(id(a), [])
        _fill_link_n(built)
        return
    # 未安装 jieba 时回退到旧的概念关键词算法
    for stem, a in pending:
        scored = score_targets(a, stem, inv)
        cross = sorted((v for v in scored.values() if v[1][0] != stem), key=lambda v: -v[0])
        same = sorted((v for v in scored.values() if v[1][0] == stem), key=lambda v: -v[0])
        picks, subs = [], set()
        for s, tgt, cid in cross:
            sub = catalog_all[tgt[0]]['subject']
            if sub in subs:
                continue
            picks.append((s, tgt, cid)); subs.add(sub)
            if len(picks) >= 2:
                break
        for s, tgt, cid in cross:
            if len(picks) >= 3:
                break
            if (s, tgt, cid) not in picks:
                picks.append((s, tgt, cid))
        if same and len(picks) < 3:
            picks.append(same[0])
        a['links'] = [{'v': t[0], 'p': t[1], 't': display_title(t[2]),
                       'c': cmap[cid]['name'] if cid in cmap else '相关主题',
                       'built': t[0] in built_ids} for _, t, cid in picks[:3]]
    _fill_link_n(built)


def write_js(path, var, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('window.' + var + '=' + json.dumps(obj, ensure_ascii=False, separators=(',', ':')) + ';\n')


def all_stems():
    return sorted(re.sub(r'\.pdf$', '', p.name) for p in ROOT.glob('*.pdf'))


def load_env():
    stems = all_stems()
    metas = {s: vol_meta(s, stems) for s in stems}
    conf = json.loads((APP / 'tools' / 'concepts.json').read_text())
    return stems, metas, conf['concepts'], conf['subjects']


def catalog_of(stems, metas):
    catalog = {}
    for s in stems:
        p = load_pages(s)
        catalog[s] = {'name': metas[s]['name'], 'subject': metas[s]['subject'],
                      'pdf': metas[s]['pdf'], 'offset': offset_of(p) if p else 14,
                      'entries': [[t, n] for t, n, _ in catalog_entries(s, p)] if p else []}
    return catalog


def main():
    ap = argparse.ArgumentParser()
    ap.parse_args()
    if not CACHE.exists():
        sys.exit('缺少 OCR 缓存，请先运行 tools/ocr_all.py')
    stems = all_stems()
    wanted = [s for s in stems if vol_key(s) in pipeline_conf()['volumes']]
    targets = [s for s in wanted if ocr_ready(s)]
    for s in wanted:
        if s not in targets:
            print(f'跳过 {vol_key(s)}：OCR 未完成或分辨率不足（先运行 ocr）', flush=True)
    if not targets:
        sys.exit('没有可构建的册')
    _, metas, concepts, subj_notes = load_env()
    common = common_chars()

    # 全 14 册目录（用于跨学科关联 / 搜索 / 未上线册的原页跳转）
    catalog = catalog_of(stems, metas)
    write_js(OUT / 'catalog.js', 'SWHY_CATALOG', catalog)
    write_js(OUT / 'concepts.js', 'SWHY_CONCEPTS', {'concepts': concepts, 'subjects': subj_notes})

    built = {}
    for s in targets:
        built[s] = build_volume(s, metas[s], catalog, concepts, subj_notes, common)
    build_links(built, catalog, concepts, set(built))
    keep = {f.name for f in (OUT / 'vols').glob('*.js')} if (OUT / 'vols').exists() else set()
    for s, v in built.items():
        d = {'meta': v['meta'], 'offset': v['offset'], 'maxPage': v['maxPage'],
             'toc': [[i + 1, a['title'], a['page']] for i, a in enumerate(v['articles'])],
             'articles': [{k: val for k, val in a.items() if k not in ('text', 'annLinks')}
                          for a in v['articles']],
             'pageMap': v['pageMap']}
        name = v['meta']['subject'] + '_' + v['meta']['part'] + '.js'
        write_js(OUT / 'vols' / name, 'SWHY_VOL[' + json.dumps(s, ensure_ascii=False) + ']', d)
        keep.discard(name)
        (WORK / 'diag').mkdir(parents=True, exist_ok=True)
        (WORK / 'diag' / f'{vol_key(s)}.json').write_text(json.dumps(v['diag'], ensure_ascii=False, indent=1))
    for name in keep:  # 已移出发布清单的册
        (OUT / 'vols' / name).unlink()
    # 检索数据：已上线册全文 + 全部册篇名
    search = []
    for s, v in built.items():
        for a in v['articles']:
            search.append([s, a['page'], a['title'], a['text']])
    for s, cat in catalog.items():
        if s not in built:
            for t, p in cat['entries']:
                search.append([s, p, display_title(t), ''])
    write_js(OUT / 'search.js', 'SWHY_SEARCH', search)
    import hashlib
    h = hashlib.md5()
    # 阅读器按 stamp 给单册正文与检索索引定缓存版本，因此所有会变的数据文件都要计入指纹
    for f in sorted((OUT / 'vols').glob('*.js')) + [OUT / 'concepts.js', OUT / 'illus.js',
                                                    OUT / 'catalog.js', OUT / 'search.js']:
        if f.exists():
            h.update(f.read_bytes())
    manifest = {
        'stamp': h.hexdigest()[:12],
        'built': [metas[s]['name'] for s in built],
        'builtIds': list(built),
        'volumes': [metas[s] for s in stems],
        'stats': {'volumes': len(stems), 'builtVolumes': len(built),
                  'catalogTitles': sum(len(c['entries']) for c in catalog.values()),
                  'digitizedArticles': sum(len(v['articles']) for v in built.values()),
                  'digitizedPages': sum(len(v['pageMap']) - 1 for v in built.values()),
                  'concepts': len(concepts)},
    }
    write_js(OUT / 'manifest.js', 'SWHY_MANIFEST', manifest)
    print('统计', manifest['stats'], flush=True)
    for s, v in built.items():
        print(f'完成 {metas[s]["name"]}: {len(v["articles"])} 篇 / {len(v["pageMap"])-1} 页', flush=True)


if __name__ == '__main__':
    main()
