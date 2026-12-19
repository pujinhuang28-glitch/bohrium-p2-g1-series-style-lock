#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""series_core.py — 系列图风格锁定 Skill 的共享基础库（只依赖 Python 标准库）。

职责：
  * 通用工具：JSON/哈希/原子写/错误类型
  * 颜色与文字度量
  * 样式配置（style.json）：默认设计令牌、从 style_requirements 提取、锁定哈希
  * 素材映射（asset_map.json）：解析、校验哈希、读取尺寸、复制到输出
  * SVG 风格审计：颜色 / 字体 / 字号 / 描边
  * output_contract 规范化与 result.json 组装
  * 环境探测（可选库、字体、可用栅格化工具）

命令行（只用于自检与版本）：
    python series_core.py --self-test
    python series_core.py --version
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import html
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape
from xml.sax.saxutils import quoteattr

VERSION = "1.0.0"
SKILL_NAME = "series-figure-style-lock"

SCHEMA_STYLE = "series-style/1.0"
SCHEMA_ASSET_MAP = "series-asset-map/1.0"
SCHEMA_MANIFEST = "series-figure-manifest/1.0"
SCHEMA_PROMPTS = "series-prompts/1.0"
SCHEMA_QA = "series-qa/1.0"
SCHEMA_RESULT = "series-result/1.0"

TEXT_EXT = {".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".csv", ".tex",
            ".py", ".sh", ".js", ".html", ".css", ".svg"}
IMAGE_EXT = {".svg": "svg", ".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg",
             ".webp": "webp", ".gif": "gif", ".bmp": "bmp", ".ico": "ico"}


class SpecError(Exception):
    """规格/输入错误：可读的中文说明，直接展示给使用者。"""


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------

def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def ensure_dir(path) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def write_text(path, text: str) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp_writing")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)
    return p


def write_json(path, obj) -> Path:
    return write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def load_json(path, what: str = "JSON 文件"):
    p = Path(path)
    if not p.is_file():
        raise SpecError(f"找不到{what}：{p}")
    try:
        with open(p, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except json.JSONDecodeError as exc:
        raise SpecError(f"{what} 不是合法 JSON：{p}（第 {exc.lineno} 行第 {exc.colno} 列：{exc.msg}）")
    except OSError as exc:
        raise SpecError(f"无法读取{what}：{p}（{exc}）")


def rel_to(path, root) -> str:
    try:
        return Path(os.path.relpath(str(path), str(root))).as_posix()
    except ValueError:
        return Path(path).as_posix()


# ---------------------------------------------------------------------------
# 颜色
# ---------------------------------------------------------------------------

NAMED_COLORS = {
    "black": "#000000", "white": "#ffffff", "gray": "#808080", "grey": "#808080",
    "silver": "#c0c0c0", "red": "#ff0000", "green": "#008000", "lime": "#00ff00",
    "blue": "#0000ff", "navy": "#000080", "teal": "#008080", "aqua": "#00ffff",
    "cyan": "#00ffff", "yellow": "#ffff00", "orange": "#ffa500", "gold": "#ffd700",
    "brown": "#a52a2a", "maroon": "#800000", "olive": "#808000", "purple": "#800080",
    "violet": "#ee82ee", "pink": "#ffc0cb", "magenta": "#ff00ff", "fuchsia": "#ff00ff",
    "darkgray": "#a9a9a9", "darkgrey": "#a9a9a9", "lightgray": "#d3d3d3",
    "lightgrey": "#d3d3d3", "dimgray": "#696969", "dimgrey": "#696969",
}


def normalize_color(value):
    """把 #rgb / #rrggbb / #rrggbbaa / rgb() / 常见颜色名 统一成 #rrggbb（小写）。无法识别返回 None。"""
    if value is None:
        return None
    v = str(value).strip().strip("\"'").strip()
    if not v:
        return None
    low = v.lower()
    if low in ("none", "transparent", "currentcolor", "inherit", "url"):
        return None
    if low in NAMED_COLORS:
        return NAMED_COLORS[low]
    m = re.fullmatch(r"#([0-9a-fA-F]{3,8})", low)
    if m:
        h = m.group(1)
        if len(h) == 3:
            return "#" + "".join(c * 2 for c in h)
        if len(h) == 4:
            return "#" + "".join(c * 2 for c in h[:3])
        if len(h) == 6:
            return "#" + h
        if len(h) == 8:
            return "#" + h[:6]
        return None
    m = re.fullmatch(r"rgba?\(\s*([0-9.]+%?)\s*,\s*([0-9.]+%?)\s*,\s*([0-9.]+%?)\s*(?:,\s*[0-9.]+%?\s*)?\)", low)
    if m:
        parts = []
        for tok in m.groups():
            if tok.endswith("%"):
                parts.append(int(round(float(tok[:-1]) * 2.55)))
            else:
                parts.append(int(round(float(tok))))
        if all(0 <= p <= 255 for p in parts):
            return "#%02x%02x%02x" % tuple(parts)
    return None


def hex_to_rgb(color: str):
    c = normalize_color(color)
    if not c:
        raise ValueError(f"无法解析颜色：{color}")
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


def rgb_to_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(round(x)))) for x in rgb)


def blend(color_a: str, color_b: str, t: float) -> str:
    """t=0 → color_a，t=1 → color_b。"""
    a, b = hex_to_rgb(color_a), hex_to_rgb(color_b)
    return rgb_to_hex(tuple(a[i] + (b[i] - a[i]) * t for i in range(3)))


def color_distance(color_a: str, color_b: str) -> float:
    a, b = hex_to_rgb(color_a), hex_to_rgb(color_b)
    # 加权 RGB 距离（近似人眼对绿色的敏感度）
    return ((a[0] - b[0]) ** 2 * 3 + (a[1] - b[1]) ** 2 * 4 + (a[2] - b[2]) ** 2 * 2) ** 0.5


def nearest_color(color: str, candidates) -> str:
    cands = list(candidates)
    return min(cands, key=lambda c: color_distance(color, c))


def luminance(color: str) -> float:
    r, g, b = hex_to_rgb(color)
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0


def contrast_text(color: str, dark: str = "#0F172A", light: str = "#FFFFFF") -> str:
    return dark if luminance(color) > 0.55 else light


# ---------------------------------------------------------------------------
# 文字度量 / 换行（估算，不依赖字体）
# ---------------------------------------------------------------------------

WIDE_PUNCT = "，。、；：！？（）【】《》“”‘’…—·"


def _is_wide(ch: str) -> bool:
    return ord(ch) > 0x2E7F or ch in WIDE_PUNCT


def text_width(text: str, size: float, weight: int = 400) -> float:
    """估算单行文字宽度（SVG 用户单位 / px）。"""
    if not text:
        return 0.0
    w = 0.0
    for ch in text:
        if ch == " ":
            w += 0.30
        elif ch == "\t":
            w += 0.6
        elif _is_wide(ch):
            w += 1.0
        elif ch.isdigit():
            w += 0.56
        elif ch.isupper():
            w += 0.63
        elif ch in "iljI.,;:'|!()[]":
            w += 0.30
        else:
            w += 0.52
    factor = 1.0 + (0.05 if weight and weight >= 600 else 0.0) + (0.02 if weight and weight >= 700 else 0.0)
    return w * float(size) * factor


def wrap_text(text: str, size: float, max_width: float, weight: int = 400) -> list:
    """按估算宽度换行；保留原字符（换行处的空格留在上一行末尾，拼接后与原文一致）。"""
    text = "" if text is None else str(text)
    if not text:
        return [""]
    if max_width <= 0:
        return text.split("\n")
    lines: list = []
    for para in text.split("\n"):
        cur = ""
        for ch in para:
            trial = cur + ch
            if cur and text_width(trial, size, weight) > max_width:
                idx = cur.rfind(" ")
                if idx > 0 and not _is_wide(ch):
                    lines.append(cur[:idx + 1])
                    cur = cur[idx + 1:] + ch
                else:
                    lines.append(cur)
                    cur = ch
            else:
                cur = trial
        lines.append(cur)
    return lines or [""]


def escape_xml_text(text: str) -> str:
    return xml_escape("" if text is None else str(text))


def normalize_label(text: str) -> str:
    """校验文本时忽略空白差异（换行/空格不参与比较）。"""
    return re.sub(r"\s+", "", html.unescape("" if text is None else str(text)))


# ---------------------------------------------------------------------------
# SVG 文本与风格审计（基于正则；不重排原文件）
# ---------------------------------------------------------------------------

_SVG_TEXT_RE = re.compile(r"<text\b[^>]*>(.*?)</text>", re.S | re.I)
_SVG_TAG_RE = re.compile(r"<[^>]+>", re.S)
_COLOR_ATTR_RE = re.compile(
    r"(?:fill|stroke|stop-color|flood-color|color|solid-color|lighting-color)\s*[:=]\s*"
    r"(\"[^\"]*\"|'[^']*'|[^\s;>]+)", re.I)
_FONT_FAMILY_ATTR_RE = re.compile(r"font-family\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)
_FONT_FAMILY_ATTR_NAME_RE = re.compile(r"\bfont\s*=\s*(\"[^\"]*\"|'[^']*')", re.I)
_FONT_FAMILY_CSS_RE = re.compile(r"font-family\s*:\s*([^;\"'}]+)", re.I)
_FONT_SIZE_RE = re.compile(r"font-size\s*[:=]\s*[\"']?\s*([0-9.]+)", re.I)
_STROKE_WIDTH_RE = re.compile(r"stroke-width\s*[:=]\s*[\"']?\s*([0-9.]+)", re.I)


def html_unescape(text: str) -> str:
    return html.unescape(text or "")


def svg_texts(svg: str) -> list:
    """返回每个 <text> 元素的纯文本（tspan 拼接），跳过 title/desc 等非 text 元素。"""
    out = []
    for inner in _SVG_TEXT_RE.findall(svg):
        raw = _SVG_TAG_RE.sub("", inner)
        txt = re.sub(r"\s+", " ", html.unescape(raw)).strip()
        if txt:
            out.append(txt)
    return out


def svg_colors(svg: str) -> list:
    found = set()
    for raw in _COLOR_ATTR_RE.findall(svg):
        token = raw.strip().strip("\"'").strip().split()[0] if raw.strip() else ""
        if token.lower().startswith("url("):
            continue
        c = normalize_color(token)
        if c:
            found.add(c)
    return sorted(found)


def _split_font_stack(value: str):
    return [x.strip().strip("\"'").strip().lower() for x in str(value).split(",") if x.strip()]


def svg_font_families(svg: str) -> list:
    found = set()
    for raw in _FONT_FAMILY_ATTR_RE.findall(svg):
        v = raw.strip().strip("\"'").strip()
        if v:
            found.add(re.sub(r"\s+", " ", v))
    for raw in _FONT_FAMILY_ATTR_NAME_RE.findall(svg):
        v = raw.strip().strip("\"'").strip()
        if v:
            found.add(re.sub(r"\s+", " ", v))
    for raw in _FONT_FAMILY_CSS_RE.findall(svg):
        v = raw.strip().strip("\"'").strip()
        if v:
            found.add(re.sub(r"\s+", " ", v))
    return sorted(found)


def svg_font_sizes(svg: str) -> list:
    vals = set()
    for raw in _FONT_SIZE_RE.findall(svg):
        try:
            vals.add(round(float(raw), 2))
        except ValueError:
            pass
    return sorted(vals)


def svg_stroke_widths(svg: str) -> list:
    vals = set()
    for raw in _STROKE_WIDTH_RE.findall(svg):
        try:
            vals.add(round(float(raw), 2))
        except ValueError:
            pass
    return sorted(vals)


def allowed_colors(style: dict) -> set:
    out = {str(v).lower() for v in style.get("palette", {}).values() if normalize_color(v)}
    out.add("#ffffff")
    return out


def audit_svg_style(svg: str, style: dict) -> dict:
    palette = {str(v).lower() for v in style.get("palette", {}).values()}
    palette.add("#ffffff")
    colors = svg_colors(svg)
    unknown_colors = sorted(c for c in colors if c not in palette)
    fonts = svg_font_families(svg)
    expected = style.get("typography", {}).get("font_family", "")
    exp_stack = _split_font_stack(expected)
    font_ok = True
    for f in fonts:
        if _split_font_stack(f) != exp_stack:
            font_ok = False
    sizes = svg_font_sizes(svg)
    widths = svg_stroke_widths(svg)
    token_sizes = set(float(v) for v in style.get("typography", {}).get("sizes", {}).values())
    rel_size = style.get("relations", {}).get("label_size")
    if isinstance(rel_size, (int, float)):
        token_sizes.add(float(rel_size))
    token_sizes = sorted(token_sizes)
    sizes_ok = all(any(abs(s - t) <= 0.51 for t in token_sizes) for s in sizes) if token_sizes else True
    return {
        "colors": colors,
        "colors_outside_palette": unknown_colors,
        "palette_ok": not unknown_colors,
        "font_families": fonts,
        "expected_font_family": expected,
        "font_family_uniform": font_ok and bool(fonts),
        "font_sizes": sizes,
        "font_sizes_in_tokens": sizes_ok,
        "stroke_widths": widths,
    }


# ---------------------------------------------------------------------------
# 默认样式令牌
# ---------------------------------------------------------------------------

DEFAULT_PALETTE = {
    "background": "#FFFFFF",
    "surface": "#F8FAFC",
    "border": "#E2E8F0",
    "ink": "#0F172A",
    "muted": "#64748B",
    "primary": "#2563EB",
    "secondary": "#0D9488",
    "accent": "#D97706",
    "violet": "#7C3AED",
    "rose": "#E11D48",
    "green": "#16A34A",
    "sky": "#0284C7",
    "slate": "#475569",
}
NEUTRAL_ROLES = ["background", "surface", "border", "ink", "muted"]
SEMANTIC_ROLE_ORDER = ["primary", "secondary", "accent", "violet", "rose", "green", "sky", "slate"]
DEFAULT_CATEGORICAL = list(SEMANTIC_ROLE_ORDER)

DEFAULT_FONT_STACK = ("Arial, 'Noto Sans SC', 'Source Han Sans SC', 'Microsoft YaHei', "
                      "'PingFang SC', 'Helvetica Neue', sans-serif")

DEFAULT_TYPOGRAPHY = {
    "font_family": DEFAULT_FONT_STACK,
    "sizes": {
        "hero": 40, "title": 30, "subtitle": 18, "label": 18, "sublabel": 14,
        "annotation": 15, "caption": 14, "legend": 14, "panel": 22,
    },
    "weights": {"title": 700, "label": 600, "subtitle": 400, "caption": 400, "annotation": 500},
    "line_height": 1.35,
}

DEFAULT_STROKES = {
    "default": 2.0, "emphasis": 3.0, "hairline": 1.0, "relation": 2.2,
    "arrow_head": 11.0, "corner_radius": 18.0, "group_radius": 24.0, "tile_radius": 14.0,
}

DEFAULT_SPACING = {
    "margin": 64, "header_gap": 28, "label_gap": 10, "padding": 16,
    "group_padding": 24, "card_gap": 48, "content_gap": 16,
}

DEFAULT_CANVAS = {"width": 1280, "height": 720, "preview_scale": 2}

DEFAULT_OBJECTS = {
    "node": {
        "shape": "rounded", "fill": "tint", "tint_opacity": 0.10,
        "stroke_width": 2.0, "label_position": "inside", "label_weight": 600,
        "subtitle_weight": 400, "padding": 16,
    },
    "asset": {
        "frame": "rounded", "frame_fill": "#FFFFFF", "frame_stroke": "border",
        "frame_stroke_width": 1.5, "padding": 14, "tile_radius": 14.0,
        "label_position": "below", "label_gap": 10,
    },
    "text": {"weight": 600},
}

DEFAULT_RELATIONS = {
    "style": "arrow", "stroke_width": 2.2, "arrow_head": 11.0,
    "label_size": 15, "label_weight": 500, "label_pad": 7, "label_radius": 7,
}

DEFAULT_RULES = [
    "所有图共用同一调色板：对象颜色只能取 palette 中的角色，同一角色在所有图中的颜色值完全一致；不使用渐变与调色板外的颜色。",
    "所有图共用同一字体族与字号层级：标题 title、对象标签 label、副标签 sublabel、注释 annotation、图注 caption 各自使用固定字号。",
    "同类对象画法一致：节点为圆角卡片（角色色描边 + 低透明度同色填充）；素材图标统一放入白底圆角瓦片并保持原始宽高比；连线统一为圆角实线箭头。",
    "科学内容只做版式重排，不增删：对象名称与数量、连线方向与标签、单位、数值、上下标必须与输入完全一致。",
    "留白与对齐统一：画布四周留白、标题区高度、卡片间距、图例与图注位置在所有系列图中相同。",
    "新增或替换图稿时沿用 style.json（style_lock_sha256 不变）与 asset_map.json，不得为新图另起配色或字体。",
]

LOCK_POLICY = ("style.json 是系列图唯一的视觉事实源；style_lock_sha256 覆盖 palette/categorical/typography/"
               "strokes/spacing/canvas/objects/relations/rules。新增或替换图稿必须复用该文件；"
               "确需改样式时使用 render_series.py --new-style 生成新版本并重渲染全部图稿。")

STYLE_LOCK_KEYS = ("name", "palette", "categorical", "typography", "strokes",
                   "spacing", "canvas", "objects", "relations", "rules")


def default_style() -> dict:
    style = {
        "schema": SCHEMA_STYLE,
        "skill": SKILL_NAME,
        "skill_version": VERSION,
        "name": "locked-series-style",
        "version": 1,
        "style_lock_sha256": "",
        "palette": copy.deepcopy(DEFAULT_PALETTE),
        "categorical": list(DEFAULT_CATEGORICAL),
        "typography": copy.deepcopy(DEFAULT_TYPOGRAPHY),
        "strokes": copy.deepcopy(DEFAULT_STROKES),
        "spacing": copy.deepcopy(DEFAULT_SPACING),
        "canvas": copy.deepcopy(DEFAULT_CANVAS),
        "objects": copy.deepcopy(DEFAULT_OBJECTS),
        "relations": copy.deepcopy(DEFAULT_RELATIONS),
        "rules": list(DEFAULT_RULES),
        "allowed_colors": [],
        "object_roles": {},
        "provenance": {},
        "locked_at": None,
        "lock_policy": LOCK_POLICY,
    }
    style["style_lock_sha256"] = compute_style_lock(style)
    return style


def style_lock_payload(style: dict) -> dict:
    return {k: style.get(k) for k in STYLE_LOCK_KEYS}


def compute_style_lock(style: dict) -> str:
    payload = {"schema": SCHEMA_STYLE, "digest_scope": list(STYLE_LOCK_KEYS), "style": style_lock_payload(style)}
    return "sha256:" + sha256_text(canonical_json(payload))


def set_style_lock(style: dict) -> dict:
    style["style_lock_sha256"] = compute_style_lock(style)
    style["allowed_colors"] = sorted(allowed_colors(style))
    return style


def _first_key(d: dict, keys):
    for k in keys:
        if k in d and d[k] not in (None, ""):
            return d[k]
    # 忽略大小写与分隔符
    norm = {re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", str(k).lower()).strip("_"): k for k in d}
    for k in keys:
        nk = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "_", k.lower()).strip("_")
        if nk in norm:
            return d[norm[nk]]
    return None


def _collect_hexes(obj):
    out = []
    if isinstance(obj, str):
        for m in re.findall(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", obj):
            c = normalize_color(m)
            if c and c not in out:
                out.append(c)
    elif isinstance(obj, list):
        for it in obj:
            for c in _collect_hexes(it):
                if c not in out:
                    out.append(c)
    elif isinstance(obj, dict):
        for v in obj.values():
            for c in _collect_hexes(v):
                if c not in out:
                    out.append(c)
    return out


def _with_unicode_fallback(font: str) -> str:
    f = str(font).strip().strip("\"'")
    if not f:
        return DEFAULT_FONT_STACK
    low = f.lower()
    if "sans-serif" in low:
        return f
    return f + ", 'Noto Sans SC', 'Source Han Sans SC', 'Microsoft YaHei', 'PingFang SC', sans-serif"


def build_style(spec: dict, spec_path=None, existing: dict = None, new_style: bool = False):
    """返回 (style, notes)。已有 style 且未指定 new_style 时原样复用（锁定）。"""
    notes = []
    if existing and not new_style:
        style = copy.deepcopy(existing)
        notes.append("复用已锁定的 style.json（style_lock_sha256 未改变）")
        return style, notes

    req = spec.get("style_requirements")
    if not isinstance(req, dict):
        req = {"text": str(req)} if req else {}
    style = default_style()
    requested = {}

    # --- 调色板 ---
    raw_palette = _first_key(req, ["palette", "colors", "colours", "color_palette",
                                   "color_scheme", "配色", "主色", "palette_hex"])
    palette_given = False
    semantic_roles = None
    if isinstance(raw_palette, dict):
        assigned = []
        for k, v in raw_palette.items():
            c = normalize_color(v)
            if not c:
                continue
            role = re.sub(r"[^a-zA-Z0-9_]+", "_", str(k)).strip("_") or f"color{len(assigned) + 1}"
            role = role.lower() if role.isascii() else role
            style["palette"][role] = c
            palette_given = True
            if role not in NEUTRAL_ROLES:
                assigned.append(role)
        if assigned:
            semantic_roles = assigned
    elif isinstance(raw_palette, list):
        assigned = []
        for i, v in enumerate(raw_palette):
            c = normalize_color(v)
            if not c:
                continue
            role = SEMANTIC_ROLE_ORDER[i] if i < len(SEMANTIC_ROLE_ORDER) else f"color{i + 1}"
            style["palette"][role] = c
            assigned.append(role)
        if assigned:
            palette_given = True
            semantic_roles = assigned
    else:
        # 直接给出 primary/secondary/... 或任意 hex
        assigned = []
        for k, v in req.items():
            nk = re.sub(r"[^a-zA-Z0-9_]+", "_", str(k)).strip("_").lower()
            if nk in ("primary", "secondary", "accent", "violet", "rose", "green", "sky", "slate"):
                c = normalize_color(v)
                if c:
                    style["palette"][nk] = c
                    assigned.append(nk)
                    palette_given = True
        if assigned:
            semantic_roles = assigned
        else:
            hexes = _collect_hexes(req)
            if len(hexes) >= 2:
                assigned = []
                for i, c in enumerate(hexes):
                    role = SEMANTIC_ROLE_ORDER[i] if i < len(SEMANTIC_ROLE_ORDER) else f"color{i + 1}"
                    style["palette"][role] = c
                    assigned.append(role)
                palette_given = True
                semantic_roles = assigned
                notes.append(f"从 style_requirements 文本中提取到 {len(assigned)} 个颜色")
    if semantic_roles:
        style["categorical"] = semantic_roles
    elif not palette_given and req:
        notes.append("style_requirements 未给出可识别调色板，使用默认调色板")

    # --- 背景 ---
    bg = _first_key(req, ["background", "background_color", "bg", "背景", "底色"])
    if isinstance(bg, str) and normalize_color(bg):
        style["palette"]["background"] = normalize_color(bg)
        requested["background"] = normalize_color(bg)

    # --- 字体 ---
    raw_font = _first_key(req, ["font_family", "font", "fonts", "typeface", "字体", "字体族"])
    if isinstance(raw_font, list) and raw_font:
        raw_font = raw_font[0]
    if isinstance(raw_font, str) and raw_font.strip():
        style["typography"]["font_family"] = _with_unicode_fallback(raw_font)
        requested["font_family"] = raw_font

    # --- 字号 ---
    raw_sizes = _first_key(req, ["font_sizes", "sizes", "font_size", "字号"])
    if isinstance(raw_sizes, dict):
        for k, v in raw_sizes.items():
            nk = re.sub(r"[^a-z0-9_]+", "_", str(k).lower()).strip("_")
            try:
                val = float(v)
            except (TypeError, ValueError):
                continue
            if 6 <= val <= 200 and nk:
                style["typography"]["sizes"][nk] = int(val) if float(val).is_integer() else val
                requested.setdefault("font_sizes", {})[nk] = val
    elif isinstance(raw_sizes, (int, float)) and 6 <= float(raw_sizes) <= 200:
        base = float(raw_sizes)
        style["typography"]["sizes"].update({
            "label": int(base), "subtitle": max(8, int(base + 4)),
            "sublabel": max(8, int(base - 4)), "annotation": max(8, int(base - 2)),
            "caption": max(8, int(base - 4)),
        })
        requested["font_sizes"] = {"label": base}

    # --- 描边 ---
    raw_stroke = _first_key(req, ["stroke_width", "line_width", "stroke", "线宽"])
    if isinstance(raw_stroke, (int, float)) and 0.2 <= float(raw_stroke) <= 30:
        sw = float(raw_stroke)
        style["strokes"].update({
            "default": round(sw, 2), "relation": round(sw * 1.1, 2),
            "emphasis": round(sw * 1.5, 2), "hairline": round(sw * 0.5, 2),
        })
        style["objects"]["node"]["stroke_width"] = round(sw, 2)
        style["objects"]["asset"]["frame_stroke_width"] = round(max(0.75, sw * 0.75), 2)
        style["relations"]["stroke_width"] = round(sw * 1.1, 2)
        requested["stroke_width"] = sw

    raw_radius = _first_key(req, ["corner_radius", "radius", "圆角"])
    if isinstance(raw_radius, (int, float)) and 0 <= float(raw_radius) <= 120:
        style["strokes"]["corner_radius"] = float(raw_radius)
        style["objects"]["asset"]["tile_radius"] = float(raw_radius) * 0.8
        requested["corner_radius"] = float(raw_radius)

    # --- 规则文本 ---
    raw_rules = _first_key(req, ["rules", "style_rules", "style_notes", "requirements",
                                 "notes", "text", "规则"])
    extra_rules = []
    if isinstance(raw_rules, str):
        extra_rules = [raw_rules.strip()] if raw_rules.strip() else []
    elif isinstance(raw_rules, list):
        extra_rules = [str(x).strip() for x in raw_rules if str(x).strip()]
    for r in extra_rules:
        if r not in style["rules"]:
            style["rules"].append(r)

    style["version"] = int((existing or {}).get("version", 0)) + 1 if (existing and new_style) else 1
    style["locked_at"] = now_utc()
    style["provenance"] = {
        "derived_from": str(spec_path) if spec_path else None,
        "requirements_keys": sorted(req.keys()) if isinstance(req, dict) else [],
        "requested": requested,
        "notes": notes,
        "created_at": now_utc(),
    }
    if existing and new_style:
        style["previous_style_lock"] = existing.get("style_lock_sha256")
    set_style_lock(style)
    return style, notes


def verify_style_lock(style: dict):
    """返回 (ok, expected, stored)。"""
    stored = style.get("style_lock_sha256")
    expected = compute_style_lock(style)
    return stored == expected, expected, stored


def resolve_color_role(style: dict, value):
    """把角色名或 hex 解析为 (hex, role)。未知角色名抛 SpecError；hex 不在调色板时 role=None。"""
    if value is None:
        return None, None
    v = str(value).strip()
    palette = style.get("palette", {})
    if v in palette:
        return normalize_color(palette[v]), v
    c = normalize_color(v)
    if c:
        for role, h in palette.items():
            if normalize_color(h) == c:
                return c, role
        return c, None
    raise SpecError(f"无法识别的颜色：{value!r}（可用角色：{', '.join(sorted(palette))}）")


# ---------------------------------------------------------------------------
# 素材
# ---------------------------------------------------------------------------

def sniff_kind(path) -> str:
    p = Path(path)
    ext = p.suffix.lower()
    if ext in IMAGE_EXT:
        return IMAGE_EXT[ext]
    try:
        with open(p, "rb") as fh:
            head = fh.read(512)
    except OSError:
        return "missing"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8"):
        return "jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if b"<svg" in head.lower():
        return "svg"
    return "other"


def image_dimensions(path):
    """只读文件头解析宽高；无法解析返回 (None, None)。"""
    p = Path(path)
    kind = sniff_kind(p)
    try:
        if kind == "png":
            with open(p, "rb") as fh:
                head = fh.read(24)
            if len(head) >= 24 and head[:8] == b"\x89PNG\r\n\x1a\n":
                w, h = struct.unpack(">II", head[16:24])
                return int(w), int(h)
        if kind == "jpeg":
            with open(p, "rb") as fh:
                data = fh.read(256 * 1024)
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return int(w), int(h)
                if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
                i += 2 + seg_len
        if kind == "gif":
            with open(p, "rb") as fh:
                head = fh.read(10)
            w, h = struct.unpack("<HH", head[6:10])
            return int(w), int(h)
        if kind == "svg":
            text = p.read_text(encoding="utf-8", errors="ignore")
            m = re.search(r"<svg\b[^>]*>", text, re.S | re.I)
            if m:
                tag = m.group(0)
                vb = re.search(r"viewBox\s*=\s*[\"']\s*([-0-9.eE]+)[\s,]+([-0-9.eE]+)[\s,]+([-0-9.eE]+)[\s,]+([-0-9.eE]+)", tag)
                if vb:
                    w, h = float(vb.group(3)), float(vb.group(4))
                    if w > 0 and h > 0:
                        return int(round(w)), int(round(h))
                mw = re.search(r"\bwidth\s*=\s*[\"']\s*([0-9.]+)", tag)
                mh = re.search(r"\bheight\s*=\s*[\"']\s*([0-9.]+)", tag)
                if mw and mh:
                    return int(round(float(mw.group(1)))), int(round(float(mh.group(1))))
        if kind == "webp":
            with open(p, "rb") as fh:
                data = fh.read(64)
            if data[12:16] == b"VP8X" and len(data) >= 30:
                w = 1 + int.from_bytes(data[24:27], "little")
                h = 1 + int.from_bytes(data[27:30], "little")
                return w, h
    except Exception:
        pass
    return None, None


def asset_data_uri(path) -> str:
    data = Path(path).read_bytes()
    kind = sniff_kind(path)
    mime = {"svg": "image/svg+xml", "png": "image/png", "jpeg": "image/jpeg",
            "webp": "image/webp", "gif": "image/gif", "bmp": "image/bmp", "ico": "image/x-icon"}.get(kind, "application/octet-stream")
    import base64
    return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")


def resolve_path(ref, bases):
    if not ref:
        return None
    p = Path(str(ref))
    if p.is_absolute():
        return p if p.exists() else None
    for b in bases:
        try:
            q = Path(b) / p
        except (TypeError, ValueError):
            continue
        if q.exists():
            return q
    return None


def _sanitize_id(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", str(text)).strip("-")
    return s or "asset"


def build_asset_map(spec: dict, spec_dir, input_roots, existing: dict = None):
    """返回 (asset_map, errors, notes)。已有条目保留；同 id 不同内容报冲突。"""
    spec = spec or {}
    bases = [Path(spec_dir)] + [Path(p) for p in input_roots]
    asset_map = copy.deepcopy(existing) if existing else {
        "schema": SCHEMA_ASSET_MAP, "skill": SKILL_NAME, "skill_version": VERSION,
        "series_id": (spec.get("series") or {}).get("id", ""),
        "generated_at": now_utc(), "assets": [], "rules": [], "summary": {},
        "provenance": {},
    }
    entries = {a["id"]: a for a in asset_map.get("assets", []) if a.get("id")}
    errors, notes = [], []
    for item in spec.get("assets") or []:
        if not isinstance(item, dict):
            errors.append(f"assets 条目不是对象：{item!r}")
            continue
        ref = item.get("file") or item.get("path") or item.get("source")
        aid = item.get("id")
        if not aid:
            aid = _sanitize_id(Path(str(ref)).stem) if ref else None
        if not aid:
            errors.append(f"素材缺少 id 与 file：{item!r}")
            continue
        aid = str(aid)
        resolved = resolve_path(ref, bases) if ref else None
        if ref and resolved is None:
            entry = {
                "id": aid, "file": str(ref), "sha256": None, "kind": "missing",
                "width": None, "height": None, "bytes": None, "status": "missing",
                "object": item.get("object", ""), "meaning": item.get("meaning", ""),
                "role": item.get("role", "object-icon"),
                "required_count": item.get("required_count"),
                "per_figure": item.get("per_figure") or {},
                "style_treatment": item.get("style_treatment", ""),
                "copied_to": None,
            }
            if aid in entries and entries[aid].get("status") == "ok":
                errors.append(f"素材 {aid} 的文件丢失：{ref}")
            else:
                entries[aid] = entry
                errors.append(f"素材 {aid} 的文件不存在（按 {bases[0]} 与输入根目录解析）：{ref}")
            continue
        kind = sniff_kind(resolved) if resolved else "missing"
        sha = sha256_file(resolved) if resolved else None
        old = entries.get(aid)
        if old and old.get("sha256") and sha and old.get("sha256") != sha:
            errors.append(f"素材 {aid} 的内容与已锁定 asset_map 不一致（sha256 变化）；请改用新 id 或确认素材后重跑 --new-style 流程")
            continue
        w, h = image_dimensions(resolved) if resolved and kind in ("svg", "png", "jpeg", "gif", "webp") else (None, None)
        entry = {
            "id": aid, "file": str(ref), "resolved_path": str(resolved) if resolved else None,
            "sha256": sha, "kind": kind, "width": w, "height": h,
            "bytes": resolved.stat().st_size if resolved else None, "status": "ok" if resolved else "missing",
            "object": item.get("object", (old or {}).get("object", "")),
            "meaning": item.get("meaning", (old or {}).get("meaning", "")),
            "role": item.get("role", (old or {}).get("role", "object-icon")),
            "required_count": item.get("required_count", (old or {}).get("required_count")),
            "per_figure": item.get("per_figure", (old or {}).get("per_figure") or {}),
            "style_treatment": item.get("style_treatment", (old or {}).get("style_treatment", "")),
            "copied_to": (old or {}).get("copied_to"),
        }
        if entry["required_count"] is not None:
            try:
                entry["required_count"] = int(entry["required_count"])
            except (TypeError, ValueError):
                errors.append(f"素材 {aid} 的 required_count 不是整数：{item.get('required_count')!r}")
        if kind in ("other",) and resolved:
            notes.append(f"素材 {aid} 的格式无法识别为 svg/png/jpeg，将仅作为文件引用：{ref}")
        entries[aid] = entry
    asset_map["assets"] = list(entries.values())
    asset_map["generated_at"] = now_utc()
    asset_map["series_id"] = (spec.get("series") or {}).get("id", asset_map.get("series_id", ""))
    asset_map.setdefault("rules", [
        "一个对象对应一个素材条目；同一对象在系列图的所有图中必须使用同一个素材 id。",
        "素材以原始字节嵌入图稿（data URI）并记录 sha256；不重绘、不改写素材内部内容。",
        "素材数量按对象条目计数：需要 N 个对象就声明 N 个对象条目，校验时与 required_count / per_figure 对照。",
    ])
    asset_map["provenance"] = {"spec": str(spec_dir), "updated_at": now_utc()}
    return asset_map, errors, notes


def copy_asset_files(asset_map: dict, out_dir) -> dict:
    """把可用素材复制到 <out>/assets/ 以便复用；返回更新后的 asset_map。"""
    out_dir = Path(out_dir)
    dest_dir = ensure_dir(out_dir / "assets")
    used_names = set()
    for entry in asset_map.get("assets", []):
        if entry.get("status") != "ok" or not entry.get("resolved_path"):
            continue
        src = Path(entry["resolved_path"])
        if not src.is_file():
            continue
        safe = _sanitize_id(src.stem) + src.suffix.lower()
        name = f"{_sanitize_id(entry['id'])}__{safe}" if safe in used_names or src.stem != _sanitize_id(entry.get("id", "")) else safe
        used_names.add(name)
        target = dest_dir / name
        try:
            ensure_dir(target.parent)
            if not target.exists() or target.stat().st_size != src.stat().st_size:
                shutil.copyfile(src, target)
            entry["copied_to"] = rel_to(target, out_dir)
        except OSError:
            entry["copied_to"] = entry.get("copied_to")
    return asset_map


def update_asset_usage(asset_map: dict, manifest: dict) -> dict:
    usage = {}
    for fig in (manifest or {}).get("figures", []):
        for used in fig.get("assets_used", []) or []:
            u = usage.setdefault(used["asset_id"], {"figures": [], "count": 0})
            if fig["id"] not in u["figures"]:
                u["figures"].append(fig["id"])
            u["count"] += int(used.get("count", 0))
    for entry in asset_map.get("assets", []):
        entry["usage"] = usage.get(entry["id"], {"figures": [], "count": 0})
    asset_map["summary"] = {
        "assets": len(asset_map.get("assets", [])),
        "ok": sum(1 for a in asset_map.get("assets", []) if a.get("status") == "ok"),
        "missing": sum(1 for a in asset_map.get("assets", []) if a.get("status") != "ok"),
        "usage": usage,
    }
    return asset_map


# ---------------------------------------------------------------------------
# output_contract
# ---------------------------------------------------------------------------

FILE_PATTERN_RE = re.compile(r"(?:^|[\s/])([A-Za-z0-9_.*-]+/)?\*?[A-Za-z0-9_.*-]+\.(?:svg|png|jpe?g|pdf|json|ya?ml|md|csv|txt|py)\b", re.I)


def looks_like_file_pattern(s: str) -> bool:
    s = str(s or "").strip()
    if not s or " " in s:
        return False
    ext = Path(s).suffix.lower()
    return ext in (TEXT_EXT | {".png", ".jpg", ".jpeg", ".pdf", ".webp", ".gif"}) or ("*" in s and "." in s)


def _add_file_pattern(files: list, value):
    if isinstance(value, str):
        for tok in re.split(r"[\s,;]+", value.strip()):
            if tok and looks_like_file_pattern(tok) and tok not in files:
                files.append(tok)
    elif isinstance(value, list):
        for it in value:
            _add_file_pattern(files, it)
    elif isinstance(value, dict):
        for k in ("path", "name", "file", "pattern", "glob", "filename"):
            if isinstance(value.get(k), str):
                _add_file_pattern(files, value[k])
        for v in value.values():
            if isinstance(v, (list, dict)):
                _add_file_pattern(files, v)


def normalize_contract(raw) -> dict:
    """把 output_contract 规范化为 {raw, fields:[{name,type,description}], files:[pattern]}。

    支持：{field: {"type": ...}}、{field: "说明"}、[field, ...]、JSON Schema（properties/required）、
    required_fields / fields / files 等包装键。识别不了的内容原样保留在 raw。
    """
    fields, files = [], []

    def add_field(name, typ=None, desc=None):
        name = str(name).strip()
        if not name:
            return
        name = re.sub(r"^(result\.json\s*[:：]\s*)", "", name)
        for f in fields:
            if f["name"] == name:
                if typ and not f.get("type"):
                    f["type"] = typ
                if desc and not f.get("description"):
                    f["description"] = desc
                return
        fields.append({"name": name, "type": typ, "description": desc})

    def parse_nested_fields(v):
        if isinstance(v, dict):
            for k, spec in v.items():
                if isinstance(spec, dict):
                    add_field(k, spec.get("type"), spec.get("description") or spec.get("desc"))
                else:
                    add_field(k, None, spec if isinstance(spec, str) else None)
        elif isinstance(v, list):
            for it in v:
                if isinstance(it, str):
                    add_field(it)
                elif isinstance(it, dict):
                    nm = it.get("name") or it.get("field") or it.get("key")
                    if nm:
                        add_field(nm, it.get("type"), it.get("description"))
                    else:
                        _add_file_pattern(files, it)

    if raw is None:
        return {"raw": None, "fields": fields, "files": files}
    if isinstance(raw, list):
        parse_nested_fields(raw)
    elif isinstance(raw, dict):
        if isinstance(raw.get("properties"), dict):
            for name in (raw.get("required") or list(raw["properties"].keys())):
                p = raw["properties"].get(name)
                if isinstance(p, dict):
                    add_field(name, p.get("type"), p.get("description"))
                else:
                    add_field(name)
        else:
            for k, v in raw.items():
                lk = re.sub(r"[^a-z0-9]+", "_", str(k).lower()).strip("_")
                if lk in ("required_fields", "fields", "output_fields", "result_fields", "keys"):
                    parse_nested_fields(v)
                elif lk in ("required_files", "files", "artifacts", "deliverables", "outputs", "output_files"):
                    _add_file_pattern(files, v)
                elif lk in ("type", "properties", "required", "description", "notes", "note", "$schema"):
                    continue
                elif isinstance(v, dict) and ("type" in v or "description" in v or "desc" in v):
                    add_field(k, v.get("type"), v.get("description") or v.get("desc"))
                elif isinstance(v, str) and looks_like_file_pattern(k):
                    _add_file_pattern(files, k)
                    _add_file_pattern(files, v)
                else:
                    add_field(k, None, v if isinstance(v, str) else None)
            # 额外扫描缩进字符串里的文件通配符（如 "figures/*.svg"）
            def scan(obj):
                if isinstance(obj, str):
                    _add_file_pattern(files, obj)
                elif isinstance(obj, list):
                    for it in obj:
                        scan(it)
                elif isinstance(obj, dict):
                    for v in obj.values():
                        scan(v)
            scan(raw)
    elif isinstance(raw, str):
        _add_file_pattern(files, raw)
        if "\n" in raw:
            for line in raw.splitlines():
                if line.strip():
                    add_field(line.strip())
    return {"raw": raw, "fields": fields, "files": files}


def _coerce(value, typ):
    if value is None:
        return None
    t = (typ or "").lower()
    if t == "array":
        return value if isinstance(value, list) else [value]
    if t in ("string", "str", "text"):
        if isinstance(value, list):
            return ", ".join(str(v) for v in value)
        if isinstance(value, (dict,)):
            return json.dumps(value, ensure_ascii=False)
        return str(value)
    if t in ("boolean", "bool"):
        return bool(value)
    if t in ("number", "integer", "int", "float"):
        try:
            f = float(value) if not isinstance(value, bool) else float(int(value))
            return int(f) if (t in ("integer", "int") or f.is_integer()) else f
        except (TypeError, ValueError):
            return value
    if t == "object":
        return value if isinstance(value, dict) else {"value": value}
    return value


def default_contract_value(name, typ, ctx: dict):
    """按字段名与类型给出默认值；返回 (value, source)。source=heuristic / typeless / unmapped。"""
    n = re.sub(r"[^a-z0-9]+", "_", str(name).lower()).strip("_")

    def has(*words):
        return any(w in n for w in words)

    if has("case") and has("id"):
        return _coerce(ctx.get("case_id"), typ), "heuristic"
    if has("uncertaintim", "uncertaint", "limitation", "caveat", "open_issue", "risk"):
        return _coerce(ctx.get("uncertainty", []), typ), "heuristic"
    if has("prompt"):
        return _coerce(ctx.get("prompt_paths", []), typ), "heuristic"
    if has("qa", "preflight", "valid", "check"):
        return _coerce(ctx.get("qa_path"), typ), "heuristic"
    if has("manifest"):
        return _coerce(ctx.get("manifest_path"), typ), "heuristic"
    if has("asset", "material", "mapping", "correspond"):
        if has("count", "num", "num_"):
            return _coerce(ctx.get("asset_count", 0), typ), "heuristic"
        return _coerce(ctx.get("asset_map_path"), typ), "heuristic"
    if has("style"):
        if has("version", "lock"):
            return _coerce(ctx.get("style_lock"), typ), "heuristic"
        if has("count"):
            return _coerce(ctx.get("style_count", 1), typ), "heuristic"
        return _coerce(ctx.get("style_path"), typ), "heuristic"
    if has("figure", "fig", "image", "artwork", "plate", "panel"):
        if has("count", "num"):
            return _coerce(ctx.get("figure_count", 0), typ), "heuristic"
        if has("svg"):
            base = ctx.get("svg_paths", [])
        elif has("png") or has("preview") or has("raster"):
            base = ctx.get("png_paths", [])
        else:
            base = ctx.get("figure_paths", [])
        if (typ or "").lower() in ("string", "str", "text") and isinstance(base, list):
            base = base[0] if base else None
        return _coerce(base, typ), "heuristic"
    if has("output", "artifact", "deliverable", "file"):
        return _coerce(ctx.get("output_paths", []), typ), "heuristic"
    if has("status", "state"):
        return _coerce(ctx.get("status"), typ), "heuristic"
    if has("caption", "summary", "description", "abstract", "readme"):
        return _coerce(ctx.get("summary"), typ), "heuristic"
    if has("series") and has("title"):
        return _coerce(ctx.get("series_title"), typ), "heuristic"
    if has("title", "name"):
        return _coerce(ctx.get("series_title"), typ), "heuristic"
    if has("generated", "created", "timestamp", "time", "date", "as_of"):
        return _coerce(ctx.get("generated_at"), typ), "heuristic"
    if has("tool", "generator", "model", "engine", "skill"):
        return _coerce(ctx.get("generator", ""), typ), "heuristic"
    if has("environment", "env", "python"):
        return _coerce(ctx.get("environment_brief", {}), typ), "heuristic"
    if has("output") and has("dir"):
        return _coerce(".", typ), "heuristic"
    if has("notes", "note", "remark", "comment"):
        return _coerce(ctx.get("summary"), typ), "heuristic"
    if has("code", "script"):
        return _coerce([], typ), "heuristic"
    return None, "unmapped"


def fallback_contract_value(name, typ, ctx: dict):
    """未识别字段的兜底：按类型给出真实存在的内容，不编造语义。"""
    if typ == "array":
        return [], "fallback"
    if typ == "string":
        return (ctx.get("summary") or ""), "fallback"
    if typ in ("boolean", "bool"):
        return False, "fallback"
    if typ in ("number", "integer", "int", "float"):
        return 0, "fallback"
    if typ == "object":
        return {"note": "unmapped contract field", "artifact_index": ctx.get("output_paths", [])}, "fallback"
    return None, "fallback"


def build_contract_fields(contract: dict, ctx: dict, overrides: dict = None) -> tuple:
    """返回 (values, fills)。values 含每个字段的值；fills 记录来源。"""
    overrides = overrides or {}
    values, fills = {}, {}
    for f in contract.get("fields", []):
        name, typ = f["name"], f.get("type")
        if name in overrides:
            values[name] = _coerce(overrides[name], typ)
            fills[name] = {"value": values[name], "source": "contract_values", "type": typ}
            continue
        value, source = default_contract_value(name, typ, ctx)
        if source == "unmapped" and value is None:
            value, source = fallback_contract_value(name, typ, ctx)
        value = _coerce(value, typ)
        values[name] = value
        fills[name] = {"value": value, "source": source, "type": typ}
    for name, value in overrides.items():
        if name not in values:
            values[name] = value
            fills[name] = {"value": value, "source": "contract_values", "type": None}
    return values, fills


def list_output_files(out_dir) -> list:
    out = []
    root = Path(out_dir)
    for p in sorted(root.rglob("*")):
        if p.is_file():
            rel = rel_to(p, root)
            if rel.endswith(".tmp_writing"):
                continue
            out.append(rel)
    return out


def collect_limitations(manifest: dict, asset_map: dict, spec: dict = None) -> list:
    """汇总所有需要如实告知的限制（不编造，不夸大）。"""
    out = []

    def add(msg):
        if msg and msg not in out:
            out.append(msg)

    for a in (asset_map or {}).get("assets", []):
        if a.get("status") != "ok":
            add(f"素材 {a.get('id')} 不可用（{a.get('file')}）：只画出占位框，没有伪造素材内容")
    figs = (manifest or {}).get("figures", [])
    for f in figs:
        fid = f.get("id")
        if f.get("error"):
            add(f"图 {fid} 渲染失败：{f['error']}")
            continue
        for iss in f.get("issues") or []:
            add(f"图 {fid}：{iss}")
        prev = f.get("preview") or {}
        if prev.get("error"):
            add(f"图 {fid}：PNG 预览未生成（{prev['error']}）")
        for ap in (prev.get("approximations") or []):
            add(f"图 {fid}：{ap}")
        for ap in f.get("preview_approximations") or []:
            add(f"图 {fid}：{ap}")
        if f.get("mode") == "image":
            add(f"图 {fid}：image 模式把原图整体嵌入统一外框，未重绘图内元素，图内文字无法逐字校验")
        r = f.get("restyle") or {}
        if r and r.get("texts_equal") is False:
            add(f"图 {fid}：换肤后文本不一致")
    if spec:
        for x in spec.get("limitations") or []:
            add(str(x))
        if (spec.get("outputs") or {}).get("require_png") and not any(f.get("png") for f in figs):
            add("要求 PNG 预览但本次没有生成任何 PNG")
    return out


def assemble_result(spec: dict, out_dir, manifest: dict, style: dict, asset_map: dict,
                    qa: dict = None, contract_overrides: dict = None, environment: dict = None) -> dict:
    """组装 result.json：case_id + output_contract 的全部字段 + 真实产物与检查摘要。"""
    out_dir = Path(out_dir)
    spec = spec or {}
    manifest = manifest or {}
    case_id = spec.get("case_id") or manifest.get("case_id") or ""
    series = spec.get("series") or manifest.get("series") or {}
    entries = manifest.get("figures", [])
    ok_entries = [f for f in entries if f.get("svg") and (out_dir / f["svg"]).is_file()]
    figure_paths = []
    for f in ok_entries:
        figure_paths.append(f["svg"])
        if f.get("png") and (out_dir / f["png"]).is_file():
            figure_paths.append(f["png"])
    svg_paths = [f["svg"] for f in ok_entries]
    png_paths = [f["png"] for f in entries if f.get("png") and (out_dir / f["png"]).is_file()]
    prompt_paths = [f["prompt"] for f in entries if f.get("prompt") and (out_dir / f["prompt"]).is_file()]
    output_paths = list_output_files(out_dir)
    output_paths = sorted(set(output_paths + ["result.json"] + (["qa_report.json"] if qa else [])))
    limitations = collect_limitations(manifest, asset_map, spec)
    status = (qa or {}).get("result_status") or "partial"
    n_svg = len(svg_paths)
    n_png = len(png_paths)
    titles = [str(f.get("title") or f.get("id")) for f in ok_entries if f.get("title") or f.get("id")]
    title_text = "；".join(titles[:8]) + (" 等" if len(titles) > 8 else "")
    summary = (f"{series.get('title') or series.get('id') or case_id}：共 {n_svg} 张图稿"
               + (f"（{title_text}）" if title_text else "")
               + (f"，另有 {n_png} 张 PNG 预览" if n_png else "")
               + f"；样式锁定 {str((style or {}).get('style_lock_sha256') or '')[:19]}…；"
               f"素材 {len((asset_map or {}).get('assets', []))} 个；"
               f"校验 {'全部通过' if qa and qa.get('ok') else ('存在未通过项' if qa else '尚未校验')}。")
    ctx = {
        "case_id": case_id, "status": status, "summary": summary,
        "series_title": series.get("title") or "",
        "figure_paths": figure_paths, "svg_paths": svg_paths, "png_paths": png_paths,
        "prompt_paths": prompt_paths, "style_path": "style.json",
        "asset_map_path": "asset_map.json", "manifest_path": "figure_manifest.json",
        "qa_path": "qa_report.json" if qa else None, "output_paths": output_paths,
        "figure_count": len(ok_entries), "asset_count": len((asset_map or {}).get("assets", [])),
        "style_count": 1, "style_lock": (style or {}).get("style_lock_sha256"),
        "uncertainty": limitations, "generated_at": now_utc(),
        "generator": f"{SKILL_NAME} {VERSION}",
        "environment_brief": {"python": ((environment or {}).get("python") or {}).get("version")},
    }
    raw_contract = spec.get("output_contract")
    if raw_contract is None:
        raw_contract = manifest.get("output_contract")
    contract = normalize_contract(raw_contract)
    values, fills = build_contract_fields(contract, ctx, contract_overrides or {})
    result = {
        "schema": SCHEMA_RESULT, "skill": SKILL_NAME, "skill_version": VERSION,
        "case_id": case_id, "status": status, "summary": summary,
        "series": series,
        "figures": figure_paths,
        "figure_details": [{"id": f.get("id"), "mode": f.get("mode"), "title": f.get("title"),
                            "svg": f.get("svg"), "png": f.get("png"), "prompt": f.get("prompt")}
                           for f in entries],
        "style_config": "style.json", "asset_map": "asset_map.json",
        "figure_manifest": "figure_manifest.json",
        "qa_report": "qa_report.json" if qa else None,
        "prompts": prompt_paths,
        "checks": ({"checks": qa.get("counts", {}).get("checks"),
                    "errors": qa.get("counts", {}).get("errors"),
                    "warnings": qa.get("counts", {}).get("warnings"),
                    "all_pass": qa.get("ok")} if qa else None),
        "limitations": limitations, "uncertainty": limitations,
        "style_lock_sha256": (style or {}).get("style_lock_sha256"),
        "output_contract": {"raw": contract.get("raw"), "fields": contract.get("fields"),
                            "required_files": contract.get("files")},
        "contract_fields": [f["name"] for f in contract.get("fields", [])],
        "contract_fill": fills,
        "generated_at": manifest.get("created_at") or now_utc(), "updated_at": now_utc(),
        "generator": {"skill": SKILL_NAME, "version": VERSION,
                      "pipeline": "intake_inputs.py -> spec.json -> render_series.py -> validate_series.py"},
        "environment": environment or {},
    }
    for name, val in values.items():
        if val is not None:
            result[name] = val
        elif name not in result:
            result[name] = None
    result["output_contract_fill"] = fills
    return result


# ---------------------------------------------------------------------------
# 环境探测
# ---------------------------------------------------------------------------

FONT_CANDIDATES = {
    "latin": [
        "C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/segoeui.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
    ],
    "latin_bold": [
        "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
    ],
    "cjk": [
        "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf", "C:/Windows/Fonts/simsun.ttc",
        "C:/Windows/Fonts/Deng.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
        "/usr/share/fonts/truetype/arphic/uming.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
    ],
    "cjk_bold": [
        "C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ],
    "symbol": [
        "C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/seguisym.ttf",
        "C:/Windows/Fonts/cambria.ttc", "C:/Windows/Fonts/calibri.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansSymbols2-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansSymbols-Regular.ttf",
        "/System/Library/Fonts/Apple Symbols.ttf",
        "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
        "/Library/Fonts/Arial Unicode.ttf",
    ],
}


def find_fonts() -> dict:
    found = {}
    for key, cands in FONT_CANDIDATES.items():
        found[key] = next((c for c in cands if Path(c).is_file()), None)
    # Linux 上尝试用 fc-list 找中文字体
    if not found.get("cjk"):
        try:
            exe = shutil.which("fc-list")
            if exe:
                res = subprocess.run([exe, ":lang=zh", "-f", "%{file}\n"], capture_output=True, text=True, timeout=10)
                for line in res.stdout.splitlines():
                    line = line.strip()
                    if line and Path(line).is_file() and line.lower().endswith((".ttf", ".ttc", ".otf")):
                        found["cjk"] = line
                        break
        except Exception:
            pass
    return found


def find_rasterizers() -> dict:
    info = {"cairosvg": False, "cli": []}
    try:
        import cairosvg  # noqa: F401
        info["cairosvg"] = True
    except Exception:
        info["cairosvg"] = False
    for name in ("rsvg-convert", "inkscape", "magick"):
        exe = shutil.which(name)
        if exe:
            info["cli"].append({"name": name, "path": exe})
    return info


def probe_environment() -> dict:
    modules = {}
    for mod in ("PIL", "cairosvg", "matplotlib", "numpy", "yaml", "lxml"):
        try:
            m = __import__(mod)
            modules[mod] = {"available": True, "version": str(getattr(m, "__version__", ""))}
        except Exception:
            modules[mod] = {"available": False, "version": None}
    return {
        "schema": "series-environment/1.0",
        "skill": SKILL_NAME,
        "skill_version": VERSION,
        "python": {"version": sys.version.split()[0], "executable": sys.executable},
        "platform": sys.platform,
        "modules": modules,
        "rasterizers": find_rasterizers(),
        "fonts": find_fonts(),
        "env_flags": {k: True for k in os.environ if k.startswith(("DSH_", "HARBOR_"))},
        "probed_at": now_utc(),
    }


# ---------------------------------------------------------------------------
# self-test
# ---------------------------------------------------------------------------

def _self_test() -> int:
    import tempfile
    checks = []

    def ok(cond, label):
        checks.append((bool(cond), label))
        if not cond:
            print(f"  FAIL: {label}")

    # 颜色
    ok(normalize_color("#abc") == "#aabbcc", "normalize #abc")
    ok(normalize_color("rgb(255, 0, 16)") == "#ff0010", "normalize rgb()")
    ok(normalize_color("Red") == "#ff0000", "normalize named")
    ok(normalize_color("not-a-color") is None, "reject bad color")
    ok(blend("#000000", "#ffffff", 0.5) == "#808080", "blend midpoint")
    ok(nearest_color("#fefefe", ["#000000", "#ffffff"]) == "#ffffff", "nearest color")

    # 文字
    ok(abs(text_width("abc", 10) - 15.6) < 0.01, "text_width latin")
    ok(text_width("中文", 10) > text_width("ab", 10), "text_width cjk")
    lines = wrap_text("Cathode material layer", 12, 80)
    ok("".join(lines) == "Cathode material layer" and len(lines) > 1, "wrap preserves chars")
    ok(normalize_label("a b\nc") == "abc", "normalize_label")

    # SVG 审计
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" font-family="Arial, sans-serif">'
           '<text x="1" y="2" font-size="12" fill="#2563eb">Hello <tspan>World</tspan></text>'
           '<rect fill="#ffffff" stroke="rgb(0,0,0)" stroke-width="2"/></svg>')
    ok(svg_texts(svg) == ["Hello World"], "svg_texts tspan concat")
    cols = svg_colors(svg)
    ok("#2563eb" in cols and "#000000" in cols and "#ffffff" in cols, "svg_colors")
    ok(svg_font_sizes(svg) == [12.0], "svg_font_sizes")
    ok(svg_stroke_widths(svg) == [2.0], "svg_stroke_widths")
    aud = audit_svg_style(svg, default_style())
    ok(aud["palette_ok"] is False and aud["font_family_uniform"] is False, "audit detects drift")

    # 样式锁定
    st = default_style()
    ok(st["style_lock_sha256"].startswith("sha256:"), "default style lock")
    ok(verify_style_lock(st)[0], "verify lock")
    st2 = copy.deepcopy(st)
    st2["palette"]["primary"] = "#000000"
    ok(not verify_style_lock(st2)[0], "tamper detected")

    spec_req = {"style_requirements": {
        "palette": ["#1d4ed8", "#0f766e", "#b45309"],
        "font": "Arial",
        "stroke_width": 1.5,
        "rules": ["统一圆角"],
    }}
    built, notes = build_style(spec_req)
    ok(built["palette"]["primary"] == "#1d4ed8" and built["palette"]["secondary"] == "#0f766e", "palette list applied")
    ok(built["categorical"] == ["primary", "secondary", "accent"], "categorical from given palette")
    ok(built["typography"]["font_family"].startswith("Arial") and "sans-serif" in built["typography"]["font_family"], "font stack")
    ok(built["strokes"]["default"] == 1.5 and abs(built["objects"]["node"]["stroke_width"] - 1.5) < 1e-9, "stroke applied")
    ok("统一圆角" in built["rules"], "rules appended")
    reused, _ = build_style({"style_requirements": {"font": "Times"}}, existing=built)
    ok(reused["typography"]["font_family"] == built["typography"]["font_family"], "existing style reused")
    newone, _ = build_style({"style_requirements": {"font": "Times"}}, existing=built, new_style=True)
    ok(newone["version"] == 2 and newone["typography"]["font_family"].startswith("Times"), "new style version")

    # 素材
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        (td / "assets").mkdir()
        (td / "assets" / "icon.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10" fill="#2563eb"/></svg>', encoding="utf-8")
        am, errs, notes = build_asset_map(
            {"series": {"id": "s1"}, "assets": [
                {"id": "icon-a", "file": "assets/icon.svg", "object": "颗粒", "required_count": 1},
                {"id": "icon-missing", "file": "assets/nope.png", "object": "缺失"},
            ]},
            spec_dir=td, input_roots=[td], existing=None)
        ok(len(am["assets"]) == 2 and len(errs) == 1, "asset map built")
        ok(any("不存在" in e for e in errs), "missing asset reported")
        e = [a for a in am["assets"] if a["id"] == "icon-a"][0]
        ok(e["kind"] == "svg" and e["sha256"] and e["width"] == 24 and e["height"] == 24, "asset inspected")
        am2, errs2, _ = build_asset_map({"series": {"id": "s1"}, "assets": []}, td, [td], existing=am)
        ok(len(am2["assets"]) == 2 and not errs2, "asset map merged")
        am3, errs3, _ = build_asset_map({"series": {"id": "s1"}, "assets": [{"id": "icon-a", "file": "assets/icon.svg", "object": "颗粒"}]}, td, [td], existing=am)
        ok(not errs3, "same asset content accepted")
        (td / "assets" / "icon.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="5" height="5"/></svg>', encoding="utf-8")
        _, errs4, _ = build_asset_map({"series": {"id": "s1"}, "assets": [{"id": "icon-a", "file": "assets/icon.svg", "object": "颗粒"}]}, td, [td], existing=am)
        ok(any("不一致" in e for e in errs4), "asset conflict detected")

        # 素材复制与用量
        am = copy_asset_files(am, td / "out")
        man = {"figures": [{"id": "f1", "assets_used": [{"asset_id": "icon-a", "count": 2}]}]}
        am = update_asset_usage(am, man)
        ok(am["summary"]["usage"]["icon-a"]["count"] == 2 and (td / "out" / "assets").is_dir(), "asset copy + usage")
        uri = asset_data_uri(td / "assets" / "icon.svg")
        ok(uri.startswith("data:image/svg+xml;base64,"), "data uri")

    # 合同
    c1 = normalize_contract({"figure_paths": {"type": "array"}, "style_config_path": {"type": "string"},
                             "status": {"type": "string"}, "uncertainty": {"type": "array"}})
    ok([f["name"] for f in c1["fields"]] == ["figure_paths", "style_config_path", "status", "uncertainty"], "contract fields (type map)")
    ok(c1["fields"][0]["type"] == "array", "contract type")
    c2 = normalize_contract({"required_fields": ["a", "b"], "required_files": ["figures/*.svg", "style.json"]})
    ok([f["name"] for f in c2["fields"]] == ["a", "b"] and "figures/*.svg" in c2["files"], "contract wrapper keys")
    c3 = normalize_contract({"type": "object", "required": ["x"], "properties": {"x": {"type": "string"}}})
    ok([f["name"] for f in c3["fields"]] == ["x"], "contract json schema")
    ctx = {"case_id": "c1", "status": "complete", "summary": "s", "figure_paths": ["figures/a.svg"],
           "svg_paths": ["figures/a.svg"], "png_paths": ["figures/a.png"], "prompt_paths": ["prompts/a.prompt.md"],
           "style_path": "style.json", "asset_map_path": "asset_map.json", "manifest_path": "figure_manifest.json",
           "qa_path": "qa_report.json", "output_paths": ["figures/a.svg"], "uncertainty": [], "generated_at": "t"}
    vals, fills = build_contract_fields(c1, ctx)
    ok(vals["figure_paths"] == ["figures/a.svg"] and vals["style_config_path"] == "style.json" and vals["status"] == "complete", "contract values")
    v2, f2 = build_contract_fields({"fields": [{"name": "mystery_field", "type": "string"}]}, ctx)
    ok(v2["mystery_field"] == "s" and f2["mystery_field"]["source"] == "fallback", "contract fallback")

    # 环境探测
    env = probe_environment()
    ok("modules" in env and "rasterizers" in env and "fonts" in env, "probe environment")
    ok(sniff_kind(__file__) in ("other", "svg"), "sniff kind")

    passed = sum(1 for c, _ in checks if c)
    total = len(checks)
    if passed == total:
        print(f"SELF-TEST OK series_core {VERSION} ({passed}/{total} checks passed)")
        return 0
    print(f"SELF-TEST FAILED series_core {VERSION} ({passed}/{total})")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(prog="series_core.py", description="系列图风格锁定共享库（自检 / 版本）")
    ap.add_argument("--self-test", action="store_true", help="运行内置自检，退出码 0 表示通过")
    ap.add_argument("--version", action="store_true", help="打印版本号")
    args = ap.parse_args()
    if args.version:
        print(f"{SKILL_NAME} series_core {VERSION}")
        return 0
    if args.self_test:
        return _self_test()
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
