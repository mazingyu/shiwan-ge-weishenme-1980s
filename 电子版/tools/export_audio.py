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



# 内置与 Edge-TTS 逐帧一致的 24kHz/48kbps 单声道柔和过场音（C5→G5）与集尾 1.45s 停顿（零 ffmpeg 依赖）
_CHIME_INTRO_Z = (
    "eNrt2Hk01O+jB/DPLDQ01uxZBoMhy9jpK3uRLftedqEsiYRkxlLSiLKTLUvIkgiRGhJly66RNcKor5F9/9ym372/c88995z7"
    "3+937jk9fzzP5zx/vc7zPs/nPOcNrru3AwAA0/81AUZaxmetrKyoi7y0LBZr9a8f4C/Prf/y/OfeH8//L8+vL5wp9iSRKAJg"
    "1wWIS6cCVMf9iZ0fiPKA4aoiqhRZcg0mhAeJ3bPM2FUvjXkNkO/bO5cUIYEjSbos9uMLIJg9ZEyrA4JmBcwyeep9/iB45OjO"
    "hjfrV8ui+QSC4Nqs6VoCXa9+ya0B+aXIXxvgnueyG/QrR0ndPz0QTQAYjh3NbCtogkCYkznqnOmBVA4sHIjHQog8WLjmJawQ"
    "4IhVAEhYCM4WGxalg0UCmdiQY7pYgvYVbADxpXw8vQ/2hOa0En+0ODYPtwNjL+GNEkVAaZE0HWLPFntflkCgCwqiYtseHefi"
    "hbUcTZ9DuIvc6WhooOTkwtZ0z7gAA9clqgdEVai2C6SWAu6ecgvO+WwjT06kLIgAp+yTxWedK3eeSeU/rvYPnf0Scn1/uOlt"
    "4MiXsIVXB4saeVPfbDLmAry336wKZ+Vj14ov2h1SSGbeTypeXX5HjjpBxk37xuvoI5LTb4GkcYGZWw+FPwKKRQVdniIghU83"
    "OUMbcQeOeuw8SE/Mt8bS0bgxyXbJ/faoFASiK/OWAP9Tc622hQpYqWTOmUysJlALCVDCigBEgOYuYBhVIs7srI04h3Tj8sDy"
    "l7ADy5dLO+z16eVMyhpo0qpsQ4Th83IsONPAprzi2iqKk158UORmODv5pcBhLzhp5bDpOn30qSHh7NSzfsEJIhw+TAQgCAko"
    "Fxu0EKIAFMIQ0DlE0QmqJw+FqcfyTX0G1kv1r7hxzTPW0mTA3aAxUHmILaQQeA2pBRSAwa/yTzQh3cAJVgg9RhYfg2X6iOOH"
    "Oj/P73PPX8Y+V0yWe8R8LarjfQ6WaLns9+jqLPM961eD3vtc/vFrkwLFUQwpL5sKgm5MKvB0pQhPvLeTCiv8fNd6gM8mQvFM"
    "Zt9YsHpp5MW0b/xUT4Fc8x4CAOmX7npWbmXmLFZWCjWJm8wbWC9TvO9JCBlabZxuVrK+oZ1SHqZRq8shUudqCrY1feA+jeSk"
    "M2JE4FDiUcRrD4rEq1nxbRy3teIc6VvxU7BMXD+kBucHocOpAK04OGDmM6pdj9eEYmkAeayQriT2SLPyGMSSRhvlktTI7Yg8"
    "6fUVDS+heuyk6TyRAGX5KgIqpAgtwCoFo5GiJ5hw+GRaL9HDUrlUG8uivLAIdJBdcCVnX+0GMbnfq0ynL9zk/l1mvAGdhjqM"
    "735WWvgjW5OCJJYxemRuvL1BZ/FTfRPTe0H2tEqYAcvxbJr4PJaRA/k2GDuUjcgGMMOBXSwUjWPOgBO1uDhmebIe3MvI0JzJ"
    "pHqEBV1c2QDQICmDASfHZc6RgabjYoWltfByNivYfQMKEk7J/pwduDPDhT5OS4Ny5mEoeyw3/2KWC6HpDo15ioayy4ZHvL18"
    "GHSYtzP4Zi7PMCy1p8bExuYcqwjYvNcwomJe/aFus4h00bVBPVVsOyeNBjBlBF7HQQFT+DkAQxOFFTaCayYTvqYSCMepHhSq"
    "9IgN8csDGCMhq9xGcHocKo4ZqvcehBKPM8IhhDNok3sCSE6oobqzqToa0NlInYm1Tmks4ccVablLYkOdnMqPal7HbjGNioYE"
    "Xwgffvqq+A2427zVfMG4qnpyvopzj6N3V7Hl7pclVxyAsnfYfGPPjNfDPSGiAtiI+OtAMoH9ikLVqvyxmZrfnpONTwQ3Fuud"
    "sRCYoOYGvbv/FxJnipa3Cme3qkXx1mF6LBdmd/8RKdoIkyuGa6j0v8Gz5E+J1D5tmfL3dvsmT2unr8d2i319841UaUpp3PTK"
    "i+Khmn3HUzhksd0n8EWKMRIGw6FQZtE6tByimUrP3WV/dIgU6Drb0pTQsyViLa327no/OQWH9yoXxFI9CnyoXD7LX57v/F50"
    "8ldyOipLk2YGjxjuX2O1KzDpVTYYeqj2pu5AsnHrTKHS4I/caofvPhSVI+0Jt7OcVxD145O+492HSNc1rc3JsFDHxzyYS+ab"
    "CIiRKbLdJGGojiTD2+OERxJ56QnHoah21HmCLuxDKzEf2ReHa0VbGEkRNa2CfBAsrKxfH8xoUj3a4oKsvMB0vRcAQHlEhRil"
    "YMw8kiwZdLPtD7ODf3bRcZdlMtuiaSLLsrfGBO/+PCAo3t3sMCd66XOpdB2HaKNmdnyrh95tiYtjSxFQYEedKXaKWVPLdGfz"
    "qK4Y/CYDgvvby/7fa4/OfTr6Bjwx7q7s5if1urc/5vJ2Ey+LQhV0PHK5PwNhxjAyE37/D1EC/Wu6lyiN+YJIDRGCmFXcEIJL"
    "D9+DpK1kOBXGq1oHukjPP1O6haQRg8TGiNHw4UrQmmjBWzMOIc9XLlYSFBl1fPrg9LwmrAms+5A5P7nLh2f2325LV4PNL9Xb"
    "p1ZecICH7GDki+8jxCQou0L9lwszqcc9Q18qv9j4maAmXIgPmIvo1kA9RJVkMxn+vl/smiuB6hwL9h7mApNXQTX5qB8tnlhP"
    "cNjYEJSuLb1M/NhK9xF37Y3SYnjk2F7DELhNAcmUfUlww19uYFGbAScUxBq0hBWErJvimrEPAbYhrAJE53iAuCyaUxjydlqO"
    "C1ULC4jHcsCSIVo4TVZBBOsU/RP823qPLqgCPR4vDNGFMXgJs7fOQ2upHjM+xJokMr0JW+ppZeMEgqVheamjeMRKq/iqIgkc"
    "mwYH9sG9yKNp/+qWTQkcBC5wcMgBU/WfT5ihj5a3YOAwBFo/MyCPEeuIpVxI3o6U9kbAmDV3+Msw1kgGwHjxddHQAAHPEXE2"
    "jAai5IbA0zkdMAYUGR8lOpsdo2B6b+S+yfQiBdxWvbPLlEH1OJ1MWpEyGmv0cnw8/VmhGvQ0BMFDDXBfAgR7Uk7FHX7M5sLJ"
    "Ji575ecs0KOseeGisBlH52EZT4ibtFdOpB5kztKln9nzuHOQaz4pRotmACl81jvvi61NHOYmzmSPg7Cof10MZyF37HGDmxoI"
    "3rSYS90pIxxb8VgXAQ/uJIIre5F7WyNEAEh4hT6keq7zfFhBA788kQcsep5ZPJ4ipkmDrzLh50udvRhdmYvcVZZdqoZp+Vrj"
    "aKDm+RCptHaSffCtH+DRDe4YO10CUxtLrvFj+7cjPTh+dcoW2By5pwEeTXR8GjqaBn8cRnTNAMC9p7zTsJzctGYJSSx7Ru+F"
    "DCQiCQIJiCHOYTqer84FZzgRENLRUQP5VE88p+3ymSNKfgXdpcY1ur29TpDbYpOx1IsQzgpx0y8GnWQBrTNHk1lgCKhHAX0b"
    "zIacLoPPwOApPyOoMjoZBBd87UpSlVkQ+p+ccKZZ1umiAiiupB2XlRxPLbycszmsA8DRxnfXS67Nx+svSxK8b17H7eY3vrfx"
    "32uKuQo2JVbb+INONRdBMGSf6qnmxC6rHnHaq1U6gb03gpeMtI6upN7VkkvTfWWm245TSu1ZH7NEypUgUOrOzxloTwqfc3Pn"
    "74hy6rgydUaUFTfhfA7uCWe+eANxp+Irb17Ljs3NY9piQ0nLjlEMfKEer+XHNMBQt0/DQXGufY9kJgfmr5NunZtOJK3Aycp6"
    "NoFNfmdCS9xHIk+qddDZGVM9wxzAshr/YknRoBRINhgQJEIiw7f16YKyDBn187FPfWkfdrq7+EE7oIABJ60gnoJtYx2ydN9Q"
    "VWXQYcYZYt2gMEkGCDsdvF/54UfjqhC6LdrlR0CW4rJXZ/n3SLAHXO3eTGhPHlXW8S8Iqz/j0WdKDjr0rtqXmiTVeIeHnySM"
    "z5tXhekk0Vpqmt2jeg5RKitswFi9l+5LxQbvg4qwfz7oy3GQOz5HkWTxUi+JbgeVJOxNcpOavRYEb0fAkZLF7t1x3+dGx7Pg"
    "8zEZx3AzAKT7oM+5vL5i+/GIzZbCBxwuP8l8KCGSlF6K1LDwbnmZ+mMo/sfol9GPjGQ+/prr9YFfJDxoA7fcWzCXZMu4UrhF"
    "+QL/8V5dWmbX/lTvJdQIj8DU5Rhp4RK7nfYlAJlCihmoKRgteH67S/wBajdaczbmyfkEA8H8ArusKxSeHNqCGAxDNJ7ZCzYc"
    "rRSv820dvplGc7M9Cl/GjwQc1MCw8iWWHaamccuRj46X2sLAxRAX5KXuwYsYM2+4ONmXXaRaa9nMw1cXafz16/ZT7w9inFTP"
    "Bt/SgqAl5UGFIUfPKfNPEk8qUVnRD+nudY9/RgAIQKX1syxhvVefqMLYEaVGRDD1sJwNID42Ru65WE5kGBrJaTm3ctH1nUDi"
    "DK+ufDLqLgtcqKp36Ocm2Y8VadyQG5YpYTnd0uvn0/CiqlbA4Psrxf4dOovE2mvLX2o2bTktrMqWvlUWbHJJd3u9iW/4R16I"
    "Ba5ySmmRY5aOCqvYWbivz2Juk9h6Vkk2jmX3UN8Cch9x/5ymTEaGLW+WbJLzoOf6bS2CqmwRkeCmPdOOhGIb4ZwjoWpy99lu"
    "XO9UNzfMLQSYT0eWZ61UJOr5vY9ocSeN1Dc0DdXzht7nNsB94F8/sE16e//z+0bX9HPBfWRZC869ar7SVQ1FOuXfeQkJ3mYG"
    "tkw+VKwhUF7F859Leq3Axe/IH/ZZN0lQ5VgILYwlw5nokUPqPO75qNvEX45h/p02L0ubpo8C5GNb5+R53T6nKsc7ZU4WALOM"
    "pVL27ZHl0gcVdZ+nPpCN6/XcpXcUJro6zy9XjiTIjRzdmH29WBEroJ69Oi5Cmfp0h7KrnByZdJ6xw3f9XoQD1bOLorvNjFiM"
    "qQipXy4HVYMcNSDXtwVqptvZLV6yR0cmzu51Wg5+rl3rToI6C0E66LXKnW8Ie5qzEn2gGFpm4gtnV7geDY7wUCrMwT5tTGOl"
    "M/CN1DH19aExn2tOTVKnFTPjWiK4U/tPhj0lh5i8uMjCn0Pqul9YHlk/linz4tSkjl+/KuZmfiVu4pZRH9WzLzTIgQAWYyoz"
    "R+VEMPtdn4NNgPd9KxHl06Fp2z2r1YzyLwEp1Sj8HXHuLJaKgGBSUm8Qtzf9NXwjGg+YugPWOtdxgk3hfJTFcsYeLghOt3Zg"
    "ZMgpsJ8tqyjGh3fYs2+l3nJLryNKfvqMnYJ3TkVvIPmCaXO69Tkrd6OGl89e8Nl/SV8MHz1nU5P1g+pZE8gqR+ZvwbvKewuv"
    "doUIV2aPXz7/JXWqd9cPtXHOf+XeCmbjL5cH97VtvFBKMwVfccyc0HXAhRUbeeydTFKLIhp2AhHACIHGaR7n/BZ+piZsW3Zs"
    "XfJnuQpQ+6Zo6MOb/CWLsvm6GA/db5XT7plXOr3uDix7/HiwL94sknytL27lXhmfdPrh2HCF9twI1bMl/G781/nEVxqoTHvv"
    "uTjtlolt1aiRI4LGnW5vtxiDynxTX6dFwFrj7hcMWaqwvmEWQga9EYeWfmv/aaS5u273cwMjVi0M0ZTWCCCyAM+QP0Y7RjV6"
    "lG0kPnKLbYjeOXJETAsNIP7+9so44+PV0mFk3dAr0ZH+7YdW8dUef3cI9wY9kxA+ISza67fy+3yWBZuqkPRM8XZZD/8OaVHr"
    "9bAuS83a/Jvn68XK15PPG067SwXJ++lVRdy9JgCuBP/39gOHTvQ4lf69S7D+eaIzgGmTfd2B8hqqJkzVxLQBdLwT+rftLuAf"
    "5GagHYqlv1ASvoSLnuY7iE2/lF79dOLWWzN0iMLzqIq2vNo3DRotN4LN/n7tRPUsCM5pI4BfHqmWfpOO8oixgIPQvZfG8uir"
    "p7xwkLOa+UQuXSMWGFsPt3iCg3Z+m+bxHqSmChwuCMBzpOrm31+8YrtC2cuY3M6OadE7CCqKio2vbIwXd5vrJP8l1WDzU+kJ"
    "dCOoBX2W7sTTszaWIeQqvTbWzsvn+d/dOWrJiY8tTT6TUuNbOEomPxb+SfWMcGAXuAaZTEw/XesSuXxvfuNkiQmd+IqYzKrD"
    "6V2+Z4VXR2cV5Hrm4tHGp6NWc0DwU1ZnTo3MXZ4wa2hsL4J54pt2wpLLC54OgGjPAMT4Opv0lFOuLm9F5vJ9d6VQvP8qtMQr"
    "y6liLIvjg4IchArCiyov04fokG6N21sNTH0S2Xsske7h+3DZe6W75HdeIEZBAgDWjslOtLQryvw1uO23YJ16ZbPdnOw5YHxx"
    "+lyolKdMCMFRLDlH1Ecy9H+2VQEAwrW82GgRFyzkB9XDHYtuL3SbfFDEyM9UQ/RqDex8Fpk7fsV/90Ki9HsJ8d2TJy/i45X7"
    "3UJ/Hn54RdIpkorJ/b6cXtCWd1HKKNYoKIDqmUXVjiKA6fiKxreut0e3a45cmh5POXa8lCwjWc9owjKYYoi2GELwCLx355QR"
    "OzGfaAvV0kQmVjTxFU4q5oAtL45VJT4Laj6jyyINVZzoPltBPpEQaVmemTq0m0qQntiaGBZj2r9gsfDdnwmTK2LrVNkzc19O"
    "5+Z2wgT3SnaXasNWrYg2iZyZnjs/4kL1DLBjFwRTmBi9eJMk9MOs7tbOe7zbaU4nl6W4TpC83Rl0mSoMlCUXj1QOx7NHXrkd"
    "9Z3gJXJBkAxayNbnnATJNMt3aEwroIDnuLXTifHhui7l9fCkRVaz6uITc8aE0a6xoKUR7w9lpARst+wc5uV9B9ai3RqJGh/f"
    "pc5DwwtCRmm8t9kH3YefRgr1x1z/nZeoGpSaFx9ZxmAwm5v7wOPVRolj8Hr31KvLSPTAWydeu58DF6RxmP60W4YN/2u7mAAA"
    "TxBdzQuhfh455+tn5JOisl1IRlmSr4fqCSmGfTaVb2nS6pw5PmBCvkeemr5QaNFi5OE2IbvsyuNGLlZqavHxKf2cyi1dGEf1"
    "kIWa78CBnx2724oRJtx+xv9Hn0k8dvr7/HidL06R0lejKMsDRVzp+H48Grfqzin9eDF32E+X5DB2YCG9SDJ43wD6kayrjS9R"
    "bo683m84FKCdb44oGlX3Wy5+AvOTCKulfX6T6Q3aBdpfMJwuN3Be24jq6Tmx6irhyKjknr85ccMkVoLqKQcepvnno109XWs+"
    "szcV5sNZXWbNKmyBNFmidWtn4BoM32eRwPMoGhW6lpo0Yp4WK25gX1POx34YmFIs/hbMGPEQ9zZPTylLS+xxO7n/jTHlh8GM"
    "zUypBH1zu5hBM2tUIX8De2qAxN+2+jy00VWsjafzrcOLdH/+7sdmuLpYURtM8Kut+d7OZYP/9r53T8Cee4dNgN70Tx/+x/PH"
    "88fzx/PH88fzx/Mv8vw7x38A8use5A=="
)
_CHIME_OUTRO_Z = (
    "eNrtzrEJgDAUBNCA+0jECSwECy3/Bo7heG7kADGCghNo8664g6teOdY9pdRMtdI8LGNEXNO3Xc7xfUr1bI/n/nh4eHh4eHh4"
    "eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHjenj9zAoG1b20="
)
_CHIME_CACHE = None

def _get_chime_bytes():
    global _CHIME_CACHE
    if _CHIME_CACHE is None:
        import base64, zlib
        _CHIME_CACHE = (
            zlib.decompress(base64.b64decode(_CHIME_INTRO_Z)),
            zlib.decompress(base64.b64decode(_CHIME_OUTRO_Z)),
        )
    return _CHIME_CACHE

def apply_episode_chime(mp3_path):
    """无损拼接柔和集前提示音 + 集尾停顿，连播时一眼/一耳分辨换集（仅 24kHz/48kbps 原始帧生效）。"""
    intro, outro = _get_chime_bytes()
    p = str(mp3_path)
    with open(p, 'rb') as f:
        data = f.read()
    if len(data) < 256 or data.startswith(intro):
        return
    if data[:4] != b'\xff\xf3\x64\xc4':
        return
    tmp = p + '.chime_tmp'
    with open(tmp, 'wb') as f:
        f.write(intro)
        f.write(data)
        f.write(outro)
    os.replace(tmp, p)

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
            if cfg.get('chime', True):
                apply_episode_chime(out_mp3)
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
        "chime": True,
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
    p.add_argument("--no-chime", action="store_true", help="关闭集前柔和提示音与集尾停顿")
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
        "chime": not args.no_chime,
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
