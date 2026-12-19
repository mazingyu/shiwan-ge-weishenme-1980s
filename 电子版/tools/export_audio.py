#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把已构建的《十万个为什么》数据导出为按册分目录的 MP3 有声书。

特性：
  - 零代码中文交互向导：直接运行（或双击「生成有声书.bat / .command」）按数字选择即可
  - 自动检测并一键安装免费语音组件 edge-tts（无需注册、无需 API Key）
  - 支持先生成 1 篇试听样本，满意后再批量导出单册或全套 14 册
  - 基于正文 SHA-1 哈希的智能增量更新与断点续传（上游校对/补篇后自动改名顺延、仅重转变动篇目）
  - 可插拔语音引擎：免费微软 Edge-TTS / 任意 OpenAI 兼容接口 / 自定义 API 钩子
  - 自动生成封面 cover.jpg、简介 desc.txt、演播者 reader.txt 及带每集精确时长的 metadata.json
    （兼容手机播放器、智能音箱与 Audiobookshelf 等主流有声书软件）

默认输出：export/books/有声书/<序号>_十万个为什么·<册名>/

命令行用法（进阶可选）：
  python3 tools/export_audio.py                       # 进入零代码中文交互向导
  python3 tools/export_audio.py --sample              # 快速生成 1 篇试听样本
  python3 tools/export_audio.py --vol 动物_1          # 导出指定分册
  python3 tools/export_audio.py --all                 # 静默导出全套 14 册
  python3 tools/export_audio.py --provider openai --api-base https://.../v1 --api-key KEY --model tts-1 --openai-voice alloy --vol 动物_1 --force
"""

import argparse
import asyncio
import glob
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
VOLS_DIR = APP / "data" / "vols"
ILLUS_DIR = APP / "assets" / "illus"
PIPELINE_JSON = APP / "tools" / "pipeline.json"
DEFAULT_OUT = APP / "export" / "books" / "有声书"
MANIFEST_NAME = ".tts_manifest.json"

VOICE_PRESETS = [
    ("zh-CN-XiaoyiNeural",   "晓伊 · 故事女声", "亲切自然，讲故事感强（推荐亲子 / 睡前听）"),
    ("zh-CN-XiaoxiaoNeural", "晓晓 · 温暖女声", "音色柔和标准，通用性最强"),
    ("zh-CN-YunxiNeural",    "云希 · 科普男声", "沉稳阳光，适合百科科普讲解"),
    ("zh-CN-YunyangNeural",  "云扬 · 播音男声", "沉稳大气，纪录片与新闻风格"),
    ("zh-CN-YunxiaNeural",   "云夏 · 童声男声", "活泼可爱，低龄小朋友容易喜欢"),
]

RATE_PRESETS = [
    ("-10%", "舒缓讲故事（-10%，推荐听书 / 睡前）"),
    ("-5%",  "略慢清晰（-5%）"),
    ("+0%",  "标准语速（0%）"),
    ("+10%", "稍快高效（+10%）"),
]

# 人类阅读友好的默认展示顺序（自动补齐 pipeline.json 中的其他分册）
PREFERRED_ORDER = [
    "动物_1", "动物_2",
    "植物_1", "植物_2",
    "天文_1", "气象_1", "地学_1",
    "物理_1", "物理_2",
    "化学_1", "化学_2",
    "数学_1",
    "医学_1", "医学_2",
]


def setup_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def discover_volumes():
    """从 pipeline.json 读取已上线册清单，并按自然学科顺序排列。"""
    vols = []
    if PIPELINE_JSON.is_file():
        try:
            cfg = json.loads(PIPELINE_JSON.read_text(encoding="utf-8"))
            vols = [v for v in (cfg.get("volumes") or []) if (VOLS_DIR / f"{v}.js").is_file()]
        except Exception:
            vols = []
    if not vols:
        vols = sorted(p.stem for p in VOLS_DIR.glob("*.js"))

    ordered = [v for v in PREFERRED_ORDER if v in vols]
    for v in vols:
        if v not in ordered:
            ordered.append(v)
    return ordered


def load_volume(vol_id: str) -> dict:
    js_path = VOLS_DIR / f"{vol_id}.js"
    if not js_path.is_file():
        raise FileNotFoundError(f"找不到分册数据：{js_path}")
    raw = js_path.read_text(encoding="utf-8")
    m = re.search(r"=\s*(\{.*\})\s*;?\s*$", raw, re.S)
    if not m:
        raise ValueError(f"无法解析分册文件：{js_path}")
    return json.loads(m.group(1))


def sanitize_filename(s: str, max_len: int = 48) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(s or "")).strip()
    s = re.sub(r"\s+", " ", s).rstrip(". ")
    if len(s) > max_len:
        s = s[:max_len].rstrip(" .，。？！、")
    return s or "未命名"


def clean_text_for_tts(title: str, paras: list) -> str:
    lines = []
    t = str(title or "").strip()
    if t:
        lines.append(t)
    for p in (paras or []):
        s = re.sub(r"[ \t]+", " ", str(p or "").strip())
        if s:
            lines.append(s)
    return "\n\n".join(lines)


def sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def engine_signature(cfg: dict) -> str:
    if cfg["provider"] == "edge":
        return f"edge|{cfg['voice']}|{cfg['rate']}"
    if cfg["provider"] == "openai":
        return f"openai|{cfg['model']}|{cfg['openai_voice']}|{cfg['speed']}"
    return f"{cfg['provider']}|custom"


def narrator_label(cfg: dict) -> str:
    if cfg["provider"] == "edge":
        for vid, name, _desc in VOICE_PRESETS:
            if vid == cfg["voice"]:
                return name
        return cfg["voice"]
    return f"{cfg['provider']}:{cfg['openai_voice']}"


def estimate_mp3_duration_sec(mp3_path: Path, fallback_bitrate_kbps: int = 48) -> float:
    """读取 MP3 帧头估算时长（纯 Python，无需额外依赖）。"""
    try:
        size = mp3_path.stat().st_size
        if size <= 0:
            return 0.0
        with mp3_path.open("rb") as f:
            head = f.read(min(size, 65536))
        off = 0
        if head[:3] == b"ID3" and len(head) >= 10:
            tag_sz = (
                ((head[6] & 0x7F) << 21)
                | ((head[7] & 0x7F) << 14)
                | ((head[8] & 0x7F) << 7)
                | (head[9] & 0x7F)
            )
            off = 10 + tag_sz
        br_v1_l3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
        br_v2_l3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
        audio_bytes = max(0, size - off)
        for i in range(off, len(head) - 4):
            b0, b1, b2 = head[i], head[i + 1], head[i + 2]
            if b0 == 0xFF and (b1 & 0xE0) == 0xE0:
                ver_id = (b1 >> 3) & 0x03
                layer = (b1 >> 1) & 0x03
                br_idx = (b2 >> 4) & 0x0F
                if layer == 1 and br_idx not in (0, 15):
                    kbps = br_v1_l3[br_idx] if ver_id == 3 else br_v2_l3[br_idx]
                    if kbps > 0:
                        return round((audio_bytes * 8.0) / (kbps * 1000.0), 2)
        return round((audio_bytes * 8.0) / (fallback_bitrate_kbps * 1000.0), 2)
    except Exception:
        return 0.0


# ========================== 依赖检测与一键安装 ==========================

def ensure_edge_tts(interactive: bool = True) -> bool:
    try:
        import edge_tts  # noqa: F401
        return True
    except ImportError:
        pass

    print("\n检测到尚未安装免费微软语音组件「edge-tts」。")
    if interactive:
        ans = input("是否现在自动安装 edge-tts？（直接按回车=自动安装，输入 n 取消）：").strip().lower()
        if ans in ("n", "no"):
            print("已取消安装。你也可以手动运行：python3 -m pip install --user edge-tts")
            return False

    print("正在安装 edge-tts，请稍候（约 10~30 秒）...", flush=True)
    cmds = [
        [sys.executable, "-m", "pip", "install", "--user", "edge-tts"],
        [sys.executable, "-m", "pip", "install", "--user", "-i", "https://pypi.tuna.tsinghua.edu.cn/simple", "edge-tts"],
    ]
    for cmd in cmds:
        proc = subprocess.run(cmd)
        if proc.returncode == 0:
            try:
                import importlib
                importlib.invalidate_caches()
                import edge_tts  # noqa: F401
                print("安装成功！\n")
                return True
            except ImportError:
                pass
    print("自动安装失败，请检查网络后手动运行：python3 -m pip install --user edge-tts")
    return False


# ========================== 可插拔 TTS 引擎层 ==========================

async def synthesize_edge(text: str, out_mp3: Path, voice: str, rate: str):
    import edge_tts
    tmp = out_mp3.with_suffix(".mp3.part")
    comm = edge_tts.Communicate(text, voice=voice, rate=rate)
    await comm.save(str(tmp))
    if not tmp.is_file() or tmp.stat().st_size < 1024:
        raise RuntimeError("语音服务返回了空音频")
    os.replace(tmp, out_mp3)


def _openai_sync_call(text: str, out_mp3: Path, cfg: dict):
    url = cfg["api_base"].rstrip("/") + "/audio/speech"
    payload = json.dumps({
        "model": cfg["model"],
        "input": text,
        "voice": cfg["openai_voice"],
        "response_format": "mp3",
        "speed": float(cfg["speed"]),
    }, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = "Bearer " + cfg["api_key"]
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    tmp = out_mp3.with_suffix(".mp3.part")
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = resp.read()
    if len(data) < 1024:
        raise RuntimeError(f"接口返回音频过小：{len(data)} 字节")
    tmp.write_bytes(data)
    os.replace(tmp, out_mp3)


async def synthesize_openai(text: str, out_mp3: Path, cfg: dict):
    await asyncio.to_thread(_openai_sync_call, text, out_mp3, cfg)


async def synthesize_custom(text: str, out_mp3: Path, cfg: dict):
    """预留自定义语音接口钩子：如需接入火山豆包/阿里云/讯飞/MiniMax 等非 OpenAI 接口，可在此实现。"""
    raise NotImplementedError("请先在 export_audio.py 的 synthesize_custom() 中实现你的自定义语音接口")


async def synthesize_one(text: str, out_mp3: Path, cfg: dict):
    retries = int(cfg.get("retries", 6))
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            if cfg["provider"] == "edge":
                await synthesize_edge(text, out_mp3, cfg["voice"], cfg["rate"])
            elif cfg["provider"] == "openai":
                await synthesize_openai(text, out_mp3, cfg)
            elif cfg["provider"] == "custom":
                await synthesize_custom(text, out_mp3, cfg)
            else:
                raise ValueError(f"不支持的语音引擎：{cfg['provider']}")
            return
        except Exception as e:
            last_err = e
            part = out_mp3.with_suffix(".mp3.part")
            if part.exists():
                try:
                    part.unlink()
                except OSError:
                    pass
            wait_s = min(30.0, 2.0 * attempt + attempt * 0.7)
            print(f"  [自动重试 {attempt}/{retries}] {out_mp3.name}：{e}（{wait_s:.0f}秒后重试）", flush=True)
            await asyncio.sleep(wait_s)
    raise RuntimeError(f"重试 {retries} 次后仍失败：{last_err}")


# ========================== 元数据与封面 ==========================

def load_manifest(book_dir: Path) -> dict:
    p = book_dir / MANIFEST_NAME
    if not p.is_file():
        return {"engine": "", "files": {}}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"engine": "", "files": {}}


def save_manifest(book_dir: Path, eng_sig: str, files_map: dict):
    p = book_dir / MANIFEST_NAME
    p.write_text(json.dumps({"engine": eng_sig, "files": files_map}, ensure_ascii=False, indent=2), encoding="utf-8")


def pick_cover_image(vol_id: str, book_dir: Path):
    dst = book_dir / "cover.jpg"
    if dst.is_file():
        return
    src_dir = ILLUS_DIR / vol_id
    if not src_dir.is_dir():
        return
    cands = [p for p in sorted(src_dir.glob("*.jpg")) if 15000 <= p.stat().st_size <= 220000]
    if not cands:
        cands = sorted(src_dir.glob("*.jpg"))
    if cands:
        shutil.copy2(cands[0], dst)


def write_book_metadata(book_title: str, book_dir: Path, ep_records: list, cfg: dict):
    narr = narrator_label(cfg)
    chapters = []
    cur_sec = 0.0
    for rec in ep_records:
        dur = estimate_mp3_duration_sec(rec["path"])
        chapters.append({
            "id": rec["ep"] - 1,
            "start": round(cur_sec, 2),
            "end": round(cur_sec + dur, 2),
            "title": rec["title"],
        })
        cur_sec += dur

    sample_titles = "；".join(r["title"] for r in ep_records[:5])
    desc = (
        f"1980 年代经典版《十万个为什么》· {book_title}，共 {len(ep_records)} 篇科普问答，"
        f"总时长约 {int(round(cur_sec / 60.0))} 分钟。包含：{sample_titles} 等。"
    )
    meta = {
        "title": book_title,
        "subtitle": "1980年代经典版",
        "authors": ["少年儿童出版社"],
        "narrators": [narr],
        "series": ["十万个为什么（1980版）"],
        "genres": ["科普", "少儿", "百科"],
        "publishedYear": "1980",
        "publisher": "少年儿童出版社",
        "description": desc,
        "chapters": chapters,
    }
    (book_dir / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (book_dir / "desc.txt").write_text(desc + "\n", encoding="utf-8")
    (book_dir / "reader.txt").write_text(narr + "\n", encoding="utf-8")


# ========================== 转换执行 ==========================

async def generate_sample(cfg: dict) -> Path:
    """快速生成 1 篇约 3 分钟的试听样本，方便用户试听确认音色和语速。"""
    vols = discover_volumes()
    vol_id = "动物_1" if "动物_1" in vols else vols[0]
    data = load_volume(vol_id)
    arts = data.get("articles") or []
    art = arts[8] if len(arts) > 8 else arts[0]  # 优先选经典篇「为什么蚯蚓被切成两段后能再生？」
    title = str(art.get("title") or "试听篇目").strip()
    text = clean_text_for_tts(title, art.get("paras") or [])

    sample_dir = Path(cfg["out_root"]) / "试听样本"
    sample_dir.mkdir(parents=True, exist_ok=True)
    tag = sanitize_filename(narrator_label(cfg), 24)
    rate_tag = cfg["rate"] if cfg["provider"] == "edge" else f"x{cfg['speed']}"
    out_mp3 = sample_dir / f"{tag}_{rate_tag}_{sanitize_filename(title, 30)}.mp3"

    print(f"\n正在生成试听样本：《{title}》（约 {len(text)} 字，通常 3~8 秒）...", flush=True)
    t0 = time.time()
    await synthesize_one(text, out_mp3, cfg)
    dur = estimate_mp3_duration_sec(out_mp3)
    print(f"试听生成完成！耗时 {time.time() - t0:.1f} 秒，音频时长约 {int(dur // 60)} 分 {int(dur % 60)} 秒。")
    print(f"文件位置：{out_mp3}")
    return out_mp3


async def process_volume(vol_idx: int, total_vols: int, vol_id: str, cfg: dict) -> dict:
    data = load_volume(vol_id)
    meta = data.get("meta") or {}
    vol_name = meta.get("name") or vol_id
    book_title = f"十万个为什么·{vol_name}"
    folder_name = f"{vol_idx:02d}_{book_title}"
    book_dir = Path(cfg["out_root"]) / folder_name
    book_dir.mkdir(parents=True, exist_ok=True)
    pick_cover_image(vol_id, book_dir)

    articles = data.get("articles") or []
    total = len(articles)
    eng_sig = engine_signature(cfg)
    old_manifest = load_manifest(book_dir)
    same_engine = (not cfg["force"]) and (old_manifest.get("engine") == eng_sig)
    old_files = old_manifest.get("files") or {}

    plan = []
    expected_fnames = set()
    for ep_num, art in enumerate(articles, 1):
        title = str(art.get("title") or f"第{ep_num}篇").strip()
        safe_title = sanitize_filename(title)
        fname = f"{book_title}-第{ep_num:03d}集-{safe_title}.mp3"
        text = clean_text_for_tts(title, art.get("paras") or [])
        h = sha1_text(text)
        expected_fnames.add(fname)
        plan.append({
            "ep": ep_num,
            "title": title,
            "safe_title": safe_title,
            "fname": fname,
            "path": book_dir / fname,
            "text": text,
            "sha1": h,
        })

    in_place_keep = set()
    if same_engine:
        for item in plan:
            if (
                old_files.get(item["fname"]) == item["sha1"]
                and item["path"].is_file()
                and item["path"].stat().st_size > 4096
            ):
                in_place_keep.add(item["fname"])

    reusable_by_hash = {}
    if same_engine:
        for old_fn, old_h in old_files.items():
            if old_fn in in_place_keep:
                continue
            old_fp = book_dir / old_fn
            if old_fp.is_file() and old_fp.stat().st_size > 4096:
                reusable_by_hash.setdefault(old_h, []).append(old_fn)

    renames = []
    need_synth = []
    for item in plan:
        fn = item["fname"]
        if fn in in_place_keep:
            continue
        if same_engine and reusable_by_hash.get(item["sha1"]):
            old_fn = reusable_by_hash[item["sha1"]].pop(0)
            renames.append((old_fn, fn))
            continue
        if (
            not cfg["force"]
            and not old_files
            and item["path"].is_file()
            and item["path"].stat().st_size > 4096
        ):
            in_place_keep.add(fn)
            continue
        need_synth.append(item)

    if renames:
        for i, (old_fn, _new_fn) in enumerate(renames):
            os.replace(book_dir / old_fn, book_dir / f".mvtmp_{i}.mp3")
        for i, (_old_fn, new_fn) in enumerate(renames):
            os.replace(book_dir / f".mvtmp_{i}.mp3", book_dir / new_fn)

    stale_cnt = 0
    for fp in book_dir.glob("*.mp3"):
        if fp.name not in expected_fnames:
            try:
                fp.unlink()
                stale_cnt += 1
            except OSError:
                pass

    stats = {"done": 0, "skip": len(in_place_keep), "renamed": len(renames), "deleted": stale_cnt, "fail": 0}
    if not need_synth and not renames and not stale_cnt:
        print(f"[{vol_idx:02d}/{total_vols}] {book_title}：已是最新（跳过全部 {total} 篇）", flush=True)
        return stats

    print(
        f"\n[{vol_idx:02d}/{total_vols}] {book_title}（共 {total} 篇 | "
        f"需生成 {len(need_synth)}，改名复用 {len(renames)}，已跳过 {len(in_place_keep)}）",
        flush=True,
    )

    sem = asyncio.Semaphore(int(cfg["concurrency"]))
    t0 = time.time()

    async def run_ep(item: dict):
        async with sem:
            try:
                await synthesize_one(item["text"], item["path"], cfg)
                stats["done"] += 1
                if stats["done"] % 10 == 0 or stats["done"] == len(need_synth):
                    print(
                        f"  进度 {stats['done']:3d}/{len(need_synth)}（失败 {stats['fail']}）"
                        f" 已耗时 {time.time() - t0:.0f}秒 · {item['safe_title']}",
                        flush=True,
                    )
            except Exception as e:
                stats["fail"] += 1
                print(f"  [失败] 第{item['ep']:03d}集 {item['title']}：{e}", flush=True)

    if need_synth:
        await asyncio.gather(*[asyncio.create_task(run_ep(it)) for it in need_synth])

    new_manifest = {}
    valid_records = []
    for item in plan:
        if item["path"].is_file() and item["path"].stat().st_size > 1024:
            new_manifest[item["fname"]] = item["sha1"]
            valid_records.append(item)

    save_manifest(book_dir, eng_sig, new_manifest)
    write_book_metadata(book_title, book_dir, valid_records, cfg)
    print(
        f"  [本册完成] {book_title}：成功 {len(valid_records)}/{total} 篇"
        f"（新转 {stats['done']}，改名 {stats['renamed']}，跳过 {stats['skip']}，失败 {stats['fail']}）",
        flush=True,
    )
    return stats


def open_path_in_os(target: Path):
    """在系统文件管理器或默认播放器中打开文件/文件夹。"""
    try:
        sys_name = platform.system()
        if sys_name == "Windows":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys_name == "Darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except Exception:
        pass


# ========================== 零代码中文交互向导 ==========================

def ask_choice(prompt: str, valid_keys: list, default_key: str) -> str:
    while True:
        raw = input(prompt).strip().lower()
        if not raw:
            return default_key
        if raw in valid_keys:
            return raw
        print(f"  输入无效，请输入 {' / '.join(valid_keys)}（或直接按回车选默认）。")


def parse_volume_selection(raw: str, all_vols: list) -> list:
    s = raw.strip()
    if not s or s == "0":
        return list(all_vols)
    picked = []
    for part in re.split(r"[,，\s]+", s):
        if not part:
            continue
        if "-" in part:
            m = re.fullmatch(r"(\d+)-(\d+)", part)
            if not m:
                return []
            a, b = int(m.group(1)), int(m.group(2))
            if a < 1 or b > len(all_vols) or a > b:
                return []
            for idx in range(a, b + 1):
                if all_vols[idx - 1] not in picked:
                    picked.append(all_vols[idx - 1])
        elif part.isdigit():
            idx = int(part)
            if idx < 1 or idx > len(all_vols):
                return []
            if all_vols[idx - 1] not in picked:
                picked.append(all_vols[idx - 1])
        else:
            # 也允许直接输入册关键词，如「动物」「天文」
            matched = [v for v in all_vols if part in v]
            if not matched:
                return []
            for v in matched:
                if v not in picked:
                    picked.append(v)
    return picked


async def run_interactive_wizard():
    all_vols = discover_volumes()
    vol_infos = []
    total_articles = 0
    for vid in all_vols:
        d = load_volume(vid)
        nm = (d.get("meta") or {}).get("name") or vid
        cnt = len(d.get("articles") or [])
        total_articles += cnt
        vol_infos.append((vid, nm, cnt))

    print("=" * 56)
    print("  《十万个为什么》（1980年代版）· 有声书一键生成向导")
    print("=" * 56)
    print(f"已检测到 {len(all_vols)} 个分册，共 {total_articles} 篇科普文章。")
    print("全程按数字选择即可，支持随时中断、下次自动断点续传。\n")

    cfg = {
        "provider": "edge",
        "voice": VOICE_PRESETS[0][0],
        "rate": RATE_PRESETS[0][0],
        "api_base": os.environ.get("TTS_API_BASE", "https://api.openai.com/v1"),
        "api_key": os.environ.get("TTS_API_KEY", ""),
        "model": os.environ.get("TTS_MODEL", "tts-1"),
        "openai_voice": os.environ.get("TTS_VOICE", "alloy"),
        "speed": float(os.environ.get("TTS_SPEED", "0.95")),
        "out_root": str(DEFAULT_OUT),
        "concurrency": 4,
        "retries": 6,
        "force": False,
    }

    # 1. 选择语音来源
    print("【第 1 步】请选择语音合成来源：")
    print("  [1] 免费微软语音（推荐：无需注册账号，无需付费，打开就能用）")
    print("  [2] 自定义在线/本地语音接口（支持所有 OpenAI 兼容 TTS 服务）")
    src_pick = ask_choice("请输入数字 [默认 1]：", ["1", "2"], "1")

    if src_pick == "1":
        cfg["provider"] = "edge"
        if not ensure_edge_tts(interactive=True):
            return
    else:
        cfg["provider"] = "openai"
        print("\n请填入你的 OpenAI 兼容语音接口信息（例如本地 CosyVoice / Fish Audio / 硅基流动 / OpenAI）：")
        base = input(f"  接口地址 Base URL [默认 {cfg['api_base']}]：").strip()
        if base:
            cfg["api_base"] = base
        key = input("  API Key（本地服务无密钥可直接回车跳过）：").strip()
        if key:
            cfg["api_key"] = key
        model = input(f"  模型名称 [默认 {cfg['model']}]：").strip()
        if model:
            cfg["model"] = model
        ov = input(f"  音色名称 [默认 {cfg['openai_voice']}]：").strip()
        if ov:
            cfg["openai_voice"] = ov
        sp = input(f"  语速倍率（如 0.9 / 1.0）[默认 {cfg['speed']}]：").strip()
        if sp:
            try:
                cfg["speed"] = float(sp)
            except ValueError:
                pass

    while True:
        # 2. 若选免费微软语音，选择主播和语速
        if cfg["provider"] == "edge":
            print("\n【第 2 步】请选择朗读主播：")
            for idx, (_vid, nm, desc) in enumerate(VOICE_PRESETS, 1):
                print(f"  [{idx}] {nm} —— {desc}")
            vp = ask_choice("请输入数字 [默认 1]：", [str(i) for i in range(1, len(VOICE_PRESETS) + 1)], "1")
            cfg["voice"] = VOICE_PRESETS[int(vp) - 1][0]

            print("\n【第 3 步】请选择朗读语速：")
            for idx, (_r, desc) in enumerate(RATE_PRESETS, 1):
                print(f"  [{idx}] {desc}")
            rp = ask_choice("请输入数字 [默认 1]：", [str(i) for i in range(1, len(RATE_PRESETS) + 1)], "1")
            cfg["rate"] = RATE_PRESETS[int(rp) - 1][0]

        # 3. 选择操作：先试听 1 篇，还是直接导出分册/全套
        print("\n【第 4 步】请选择要生成的内容：")
        print("  [A] 先生成 1 篇试听样本（约 5 秒，听完满意再决定是否批量转换）")
        print(f"  [0] 导出全套 {len(all_vols)} 册（共 {total_articles} 篇，约 1.8 GB，支持断点续传）")
        for i in range(0, len(vol_infos), 2):
            left = f"  [{i + 1:2d}] {vol_infos[i][1]}（{vol_infos[i][2]}篇）"
            if i + 1 < len(vol_infos):
                right = f"[{i + 2:2d}] {vol_infos[i + 1][1]}（{vol_infos[i + 1][2]}篇）"
                print(f"{left:<26}{right}")
            else:
                print(left)
        print("  提示：输入 A 先试听、0 导出全套、单个数字（如 1）、多个（如 1,3,5）或范围（如 1-4）。")

        raw_sel = input("请输入选项 [默认 A 先试听]：").strip()
        if not raw_sel or raw_sel.lower() == "a":
            sample_mp3 = await generate_sample(cfg)
            open_ans = input("是否立刻用默认播放器打开试听？（直接回车=打开，输入 n 跳过）：").strip().lower()
            if open_ans not in ("n", "no"):
                open_path_in_os(sample_mp3)
            nxt = ask_choice("\n听完后请选择：[1] 用当前音色继续批量转换  [2] 重新选主播/语速  [3] 退出 [默认 1]：", ["1", "2", "3"], "1")
            if nxt == "3":
                return
            if nxt == "2":
                continue
            # 直接进入选册
            sel_raw2 = input("请输入要转换的分册编号（0 或直接回车=全套14册，也可输如 1 或 1,3,5）：").strip()
            selected_vols = parse_volume_selection(sel_raw2 or "0", all_vols)
        else:
            selected_vols = parse_volume_selection(raw_sel, all_vols)

        if not selected_vols:
            print("  未能识别分册编号，请重新选择。")
            continue
        break

    # 4. 确认并开始执行
    print("\n" + "-" * 56)
    print(f"即将开始生成：共 {len(selected_vols)} 个分册")
    print(f"  朗读配置：{narrator_label(cfg)} / 语速 {cfg['rate'] if cfg['provider']=='edge' else cfg['speed']}")
    print(f"  保存位置：{cfg['out_root']}")
    print("-" * 56)

    t_all = time.time()
    grand = {"done": 0, "skip": 0, "renamed": 0, "deleted": 0, "fail": 0}
    for idx, vid in enumerate(all_vols, 1):
        if vid not in selected_vols:
            continue
        st = await process_volume(idx, len(all_vols), vid, cfg)
        for k in grand:
            grand[k] += st[k]

    print("\n" + "=" * 56)
    print(
        f"转换结束！新生成 {grand['done']} 篇，改名复用 {grand['renamed']} 篇，"
        f"跳过已有 {grand['skip']} 篇，失败 {grand['fail']} 篇，总耗时 {(time.time() - t_all)/60.0:.1f} 分钟。"
    )
    print(f"音频保存在：{cfg['out_root']}")
    if grand["fail"] > 0:
        print("提示：有少量篇目因网络波动失败，重新双击运行本工具即可自动只补转失败篇目。")
    print("=" * 56)

    ans_open = input("\n是否现在打开音频所在文件夹？（直接回车=打开，输入 n 退出）：").strip().lower()
    if ans_open not in ("n", "no"):
        open_path_in_os(Path(cfg["out_root"]))


# ========================== 命令行入口 ==========================

def parse_args():
    p = argparse.ArgumentParser(description="《十万个为什么》1980版有声书导出工具（无参数运行将进入中文交互向导）")
    p.add_argument("--all", action="store_true", help="非交互模式：导出全部已上线分册")
    p.add_argument("--sample", action="store_true", help="非交互模式：仅生成 1 篇试听样本")
    p.add_argument("--vol", default="", help="非交互模式：按关键字或逗号指定分册，如 动物_1 或 动物_1,天文_1")
    p.add_argument("--provider", choices=["edge", "openai", "custom"], default="edge", help="语音引擎")
    p.add_argument("--voice", default=VOICE_PRESETS[0][0], help="Edge-TTS 音色名")
    p.add_argument("--rate", default=RATE_PRESETS[0][0], help="Edge-TTS 语速，如 -10%% / -5%% / +0%%")
    p.add_argument("--api-base", default=os.environ.get("TTS_API_BASE", "https://api.openai.com/v1"), help="OpenAI 兼容接口地址")
    p.add_argument("--api-key", default=os.environ.get("TTS_API_KEY", ""), help="OpenAI 兼容接口 API Key")
    p.add_argument("--model", default=os.environ.get("TTS_MODEL", "tts-1"), help="OpenAI 兼容模型名")
    p.add_argument("--openai-voice", default=os.environ.get("TTS_VOICE", "alloy"), help="OpenAI 兼容音色名")
    p.add_argument("--speed", type=float, default=float(os.environ.get("TTS_SPEED", "0.95")), help="OpenAI 兼容语速倍率")
    p.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录（默认 export/books/有声书/）")
    p.add_argument("--concurrency", type=int, default=4, help="并发数（默认 4，建议 3~5 防限流）")
    p.add_argument("--retries", type=int, default=6, help="单篇失败重试次数")
    p.add_argument("--force", action="store_true", help="忽略本地缓存，强制重转全部目标篇目")
    return p.parse_args()


async def main_async():
    setup_stdio()
    # 无命令行参数时自动进入零代码中文交互向导
    if len(sys.argv) == 1:
        await run_interactive_wizard()
        return

    args = parse_args()
    cfg = {
        "provider": args.provider,
        "voice": args.voice,
        "rate": args.rate,
        "api_base": args.api_base,
        "api_key": args.api_key,
        "model": args.model,
        "openai_voice": args.openai_voice,
        "speed": args.speed,
        "out_root": args.out,
        "concurrency": args.concurrency,
        "retries": args.retries,
        "force": args.force,
    }
    if cfg["provider"] == "edge" and not ensure_edge_tts(interactive=False):
        sys.exit(1)

    if args.sample:
        await generate_sample(cfg)
        return

    all_vols = discover_volumes()
    if args.vol:
        keys = [k.strip() for k in re.split(r"[,，]+", args.vol) if k.strip()]
        selected = [v for v in all_vols if any(k in v for k in keys)]
        if not selected:
            print(f"未找到匹配分册：{args.vol}，可选：{', '.join(all_vols)}")
            sys.exit(2)
    elif args.all:
        selected = list(all_vols)
    else:
        await run_interactive_wizard()
        return

    t_all = time.time()
    grand = {"done": 0, "skip": 0, "renamed": 0, "deleted": 0, "fail": 0}
    for idx, vid in enumerate(all_vols, 1):
        if vid not in selected:
            continue
        st = await process_volume(idx, len(all_vols), vid, cfg)
        for k in grand:
            grand[k] += st[k]

    print(
        f"\n全部完成：新转 {grand['done']} 篇，改名复用 {grand['renamed']} 篇，"
        f"跳过 {grand['skip']} 篇，失败 {grand['fail']} 篇，耗时 {(time.time() - t_all)/60.0:.1f} 分钟。"
    )


if __name__ == "__main__":
    try:
        asyncio.run(main_async())
    except KeyboardInterrupt:
        print("\n已手动中断。已生成的 MP3 均已保存，下次重新运行会自动从断点继续。")
