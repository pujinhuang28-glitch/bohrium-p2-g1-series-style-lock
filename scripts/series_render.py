#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""series_render.py — 系列图渲染核心（布局模型 → 可编辑 SVG → 生图提示词 → 预览 PNG）。

设计要点：
  * 所有图共用同一份 style.json 令牌：颜色只取角色、只用同一字体栈、同一描边与圆角。
  * 三种图稿模式：
      - build    ：按 spec 的 objects / relations / groups 确定性生成矢量示意图；
      - restyle  ：保留已有 SVG 的几何与文字，只把颜色/字体/描边对齐到锁定样式；
      - image    ：把原图（位图或矢量）原样嵌入统一外框/标题/图注，仅统一版式。
  * 每张 SVG 都带 data-style-lock，便于校验与复用。
  * 只依赖标准库；预览 PNG 需要 Pillow（或其他 SVG 栅格化器），缺失时优雅跳过。

命令行（只用于自检与版本）：
    python series_render.py --self-test
    python series_render.py --version
"""
from __future__ import annotations

import argparse
import base64
import copy
import json
import math
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape
from xml.sax.saxutils import quoteattr

from series_core import (
    SKILL_NAME, VERSION, SpecError, allowed_colors, asset_data_uri, audit_svg_style,
    blend, canonical_json, compute_style_lock, contrast_text, default_style, find_fonts,
    html_unescape, image_dimensions, normalize_color, normalize_label, now_utc,
    resolve_color_role, resolve_path, sha256_file, sniff_kind, svg_colors,
    svg_font_families, svg_font_sizes, svg_stroke_widths, svg_texts, text_width, wrap_text,
)


class PreviewUnavailable(Exception):
    """无法生成位图预览（缺 Pillow / 缺字体），调用方据此记录限制。"""


# ---------------------------------------------------------------------------
# spec 级别工具
# ---------------------------------------------------------------------------

FIGURE_MODES = ("build", "restyle", "image")


def figure_mode(fig: dict) -> str:
    mode = str(fig.get("mode") or "").strip().lower()
    if mode in FIGURE_MODES:
        return mode
    if not mode:
        if fig.get("source_svg"):
            return "restyle"
        if fig.get("source_image"):
            return "image"
        return "build"
    raise SpecError(f"未知的 figure mode：{mode!r}（可用：build / restyle / image）")


def safe_stem(text) -> str:
    s = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff._-]+", "_", str(text or "")).strip("._-")
    return s or "figure"


def figure_stem(fig: dict) -> str:
    return safe_stem(fig.get("file_stem") or fig.get("id") or "figure")


def object_label(o: dict) -> str:
    """对象显示文字的宽松读取：label 为准，兼容 name/text/object。"""
    if not isinstance(o, dict):
        return ""
    for k in ("label", "name", "text", "object"):
        v = o.get(k)
        if v is not None and str(v) != "":
            return str(v)
    return ""


def object_asset_ref(o: dict) -> str:
    """对象引用的素材 id 的宽松读取：asset 为准，兼容 file/asset_id/icon。"""
    if not isinstance(o, dict):
        return ""
    for k in ("asset", "file", "asset_id", "icon"):
        v = o.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _num(value, default=None):
    if value is None or isinstance(value, bool):
        return default
    try:
        f = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(f) or math.isinf(f):
        return default
    return f


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def figure_canvas(fig: dict, style: dict):
    c = fig.get("canvas")
    if isinstance(c, dict) and _num(c.get("width")) and _num(c.get("height")):
        return _clamp(_num(c["width"]), 320, 4096), _clamp(_num(c["height"]), 240, 4096)
    if isinstance(c, (list, tuple)) and len(c) == 2 and _num(c[0]) and _num(c[1]):
        return _clamp(_num(c[0]), 320, 4096), _clamp(_num(c[1]), 240, 4096)
    aspect = fig.get("aspect")
    W = float(style.get("canvas", {}).get("width", 1280) or 1280)
    H = float(style.get("canvas", {}).get("height", 720) or 720)
    if isinstance(aspect, str) and ":" in aspect:
        try:
            a, b = aspect.split(":", 1)
            H = W * float(b) / float(a)
        except (ValueError, ZeroDivisionError):
            pass
    return _clamp(round(W), 320, 4096), _clamp(round(H), 240, 4096)


def validate_spec(spec) -> list:
    errors = []
    if not isinstance(spec, dict):
        return ["spec 必须是 JSON 对象"]
    figs = spec.get("figures")
    if not isinstance(figs, list) or not figs:
        return ["spec.figures 缺失或为空：至少需要一张图（build / restyle / image）"]
    ids = set()
    stems = set()
    for i, fig in enumerate(figs):
        if not isinstance(fig, dict):
            errors.append(f"figures[{i}] 不是对象")
            continue
        fid = fig.get("id")
        if not fid:
            errors.append(f"figures[{i}] 缺少 id")
        elif str(fid) in ids:
            errors.append(f"figure id 重复：{fid}")
        else:
            ids.add(str(fid))
            st = figure_stem(fig)
            if st in stems:
                errors.append(f"figure 文件名冲突：{st}（可用 file_stem 指定不同文件名）")
            stems.add(st)
        try:
            mode = figure_mode(fig)
        except SpecError as exc:
            errors.append(str(exc))
            continue
        if mode == "build":
            objs = fig.get("objects")
            if not isinstance(objs, list) or not objs:
                errors.append(f"图 {fid}：build 模式需要非空 objects（或改用 restyle / image 模式）")
                continue
            oids = set()
            for j, o in enumerate(objs):
                if not isinstance(o, dict):
                    errors.append(f"图 {fid} 的 objects[{j}] 不是对象")
                    continue
                oid = o.get("id")
                if not oid:
                    errors.append(f"图 {fid} 的 objects[{j}] 缺少 id")
                elif str(oid) in oids:
                    errors.append(f"图 {fid} 对象 id 重复：{oid}")
                else:
                    oids.add(str(oid))
                if (o.get("kind") or "") == "asset" and not object_asset_ref(o):
                    errors.append(f"图 {fid} 对象 {oid} 的 kind=asset 但缺少 asset 字段")
            for k, r in enumerate(fig.get("relations") or []):
                if not isinstance(r, dict):
                    errors.append(f"图 {fid} 的 relations[{k}] 不是对象")
                    continue
                if str(r.get("from")) not in oids or str(r.get("to")) not in oids:
                    errors.append(f"图 {fid} 的 relations[{k}] 引用了不存在的对象：{r.get('from')} → {r.get('to')}")
            for k, g in enumerate(fig.get("groups") or []):
                if not isinstance(g, dict):
                    errors.append(f"图 {fid} 的 groups[{k}] 不是对象")
                    continue
                for m in g.get("members") or []:
                    if str(m) not in oids:
                        errors.append(f"图 {fid} 的 groups[{k}] 成员不存在：{m}")
        elif mode == "restyle":
            if not fig.get("source_svg"):
                errors.append(f"图 {fid}：restyle 模式需要 source_svg")
        elif mode == "image":
            if not fig.get("source_image"):
                errors.append(f"图 {fid}：image 模式需要 source_image")
    return errors


def collect_referenced_assets(spec: dict) -> list:
    """把对象里直接引用的、未在 spec.assets 声明的素材补成 asset 条目（宽松入口）。"""
    declared = set()
    for a in spec.get("assets") or []:
        if isinstance(a, dict) and a.get("id"):
            declared.add(str(a["id"]))
    if isinstance(spec.get("assets"), list):
        for a in spec["assets"]:
            if isinstance(a, dict) and a.get("path") and not a.get("id"):
                declared.add(str(Path(str(a["path"])).stem))
    found, seen = [], set()
    for fig in spec.get("figures") or []:
        if not isinstance(fig, dict) or figure_mode(fig) != "build":
            continue
        for o in fig.get("objects") or []:
            if not isinstance(o, dict):
                continue
            ref = o.get("asset") or o.get("file") or o.get("asset_id")
            if not ref and str(o.get("kind") or "") == "asset":
                ref = o.get("icon")
            if ref and str(ref) not in declared and str(ref) not in seen:
                seen.add(str(ref))
                found.append({"id": str(ref), "file": str(ref), "object": object_label(o)})
    return found


def assign_object_roles(spec: dict, style: dict) -> list:
    """为每个对象确定颜色角色并写入 style['object_roles']（同一对象同名同色）。

    返回 notes；发现同名对象被指定了不同颜色时抛 SpecError。
    """
    notes = []
    palette = style.get("palette", {})
    roles = style.setdefault("object_roles", {})
    cat = [r for r in (style.get("categorical") or []) if r in palette] or ["primary"]
    for r in list(roles.values()):
        if r not in palette:
            raise SpecError(f"style.object_roles 引用了不存在的颜色角色：{r}")
    for fig in spec.get("figures") or []:
        if not isinstance(fig, dict) or figure_mode(fig) != "build":
            continue
        for o in fig.get("objects") or []:
            if not isinstance(o, dict):
                continue
            label = object_label(o).strip()
            key = label or object_asset_ref(o) or str(o.get("id") or "")
            if not key:
                continue
            explicit = o.get("color")
            if explicit:
                hexv, role = resolve_color_role(style, explicit)
                if hexv is None or role is None:
                    raise SpecError(
                        f"图 {fig.get('id')} 对象 {o.get('id')} 的颜色 {explicit!r} 不在锁定调色板中；"
                        f"可用角色：{', '.join(sorted(palette))}（或等值的 hex）")
                if key in roles and roles[key] != role:
                    raise SpecError(
                        f"同一对象“{key}”在不同图中颜色不一致（{roles[key]} vs {role}，图 {fig.get('id')}）；"
                        "系列图要求同一对象的颜色角色全系列一致")
                roles[key] = role
            elif key not in roles:
                counts = {}
                for r in roles.values():
                    counts[r] = counts.get(r, 0) + 1
                role = min(cat, key=lambda r: (counts.get(r, 0), cat.index(r)))
                roles[key] = role
                notes.append(f"对象“{key}”自动分配颜色角色 {role}")
    return notes


# ---------------------------------------------------------------------------
# SVG 文本块模型
# ---------------------------------------------------------------------------

def text_block(lines, x, baselines, size, weight, fill, anchor="start", role="", object_id=None, lh=1.35, extra=None):
    return {
        "lines": list(lines), "x": float(x), "baselines": [float(b) for b in baselines],
        "size": float(size), "weight": int(weight), "fill": str(fill), "anchor": anchor,
        "role": role, "object_id": object_id, "line_height": lh,
        "extra": dict(extra or {}),
    }


def block_height(lines, size, lh=1.35) -> float:
    return len(lines) * float(size) * float(lh)


def block_bounds(blk: dict):
    if not blk or not blk.get("lines"):
        return None
    size = blk["size"]
    w = max(text_width(line, size, blk["weight"]) for line in blk["lines"])
    x = blk["x"]
    if blk["anchor"] == "middle":
        x0, x1 = x - w / 2, x + w / 2
    elif blk["anchor"] == "end":
        x0, x1 = x - w, x
    else:
        x0, x1 = x, x + w
    y0 = blk["baselines"][0] - size * 0.88
    y1 = blk["baselines"][-1] + size * 0.30
    return {"x0": x0, "y0": y0, "x1": x1, "y1": y1}


def _union(*boxes):
    boxes = [b for b in boxes if b]
    if not boxes:
        return None
    return {
        "x0": min(b["x0"] for b in boxes), "y0": min(b["y0"] for b in boxes),
        "x1": max(b["x1"] for b in boxes), "y1": max(b["y1"] for b in boxes),
    }


# ---------------------------------------------------------------------------
# SVG 片段输出
# ---------------------------------------------------------------------------

def _fmt(v) -> str:
    return f"{float(v):.2f}".rstrip("0").rstrip(".") if abs(float(v)) > 1e-9 else "0"


def _attr(name, value) -> str:
    return f" {name}={quoteattr(str(value))}"


def svg_text_block(blk: dict, default_family: str) -> str:
    if not blk or not blk.get("lines"):
        return ""
    family = blk.get("extra", {}).get("font_family") or default_family
    attrs = (" font-family=" + quoteattr(family) +
             f' font-size="{_fmt(blk["size"])}" font-weight="{int(blk["weight"])}"' +
             f' fill="{blk["fill"]}" text-anchor="{blk["anchor"]}"')
    if blk.get("role"):
        attrs += _attr("data-role", blk["role"])
    if blk.get("object_id"):
        attrs += _attr("data-object-id", blk["object_id"])
    lines = blk["lines"]
    if len(lines) == 1:
        return f'<text x="{_fmt(blk["x"])}" y="{_fmt(blk["baselines"][0])}"{attrs}>{xml_escape(lines[0])}</text>'
    parts = "".join(
        f'<tspan x="{_fmt(blk["x"])}" y="{_fmt(base)}">{xml_escape(line)}</tspan>'
        for line, base in zip(lines, blk["baselines"]))
    return f"<text{attrs}>{parts}</text>"


def svg_root_open(W, H, style, ctx, figure, extra_attrs=None) -> str:
    family = style["typography"]["font_family"]
    attrs = [
        ("xmlns", "http://www.w3.org/2000/svg"),
        ("xmlns:xlink", "http://www.w3.org/1999/xlink"),
        ("width", _fmt(W)), ("height", _fmt(H)), ("viewBox", f"0 0 {_fmt(W)} {_fmt(H)}"),
        ("font-family", family),
        ("data-skill", f"{SKILL_NAME}/{VERSION}"),
        ("data-series-id", str(ctx.get("series_id") or "")),
        ("data-figure-id", str(figure.get("id") or "")),
        ("data-style-lock", style.get("style_lock_sha256") or ""),
    ]
    for k, v in (extra_attrs or {}).items():
        attrs.append((k, v))
    attr_text = "".join(f" {k}={quoteattr(str(v))}" for k, v in attrs)
    title = str(figure.get("title") or figure.get("id") or "")
    desc = str(figure.get("caption") or figure.get("subtitle") or "")
    out = [f"<svg{attr_text}>"]
    if title:
        out.append(f"<title>{xml_escape(title)}</title>")
    if desc:
        out.append(f"<desc>{xml_escape(desc)}</desc>")
    return "\n".join(out)


def svg_shape(shape, cx, cy, w, h, style_attrs, corner_radius) -> str:
    x0, y0 = cx - w / 2, cy - h / 2
    if shape in ("circle", "ellipse"):
        return (f'<ellipse cx="{_fmt(cx)}" cy="{_fmt(cy)}" rx="{_fmt(w / 2)}" ry="{_fmt(h / 2)}"'
                f"{style_attrs}/>")
    if shape == "hexagon":
        rx, ry = w / 2, h / 2
        pts = []
        for k in range(6):
            ang = math.radians(60 * k)
            pts.append(f"{_fmt(cx + rx * math.cos(ang))},{_fmt(cy + ry * math.sin(ang))}")
        return f'<polygon points="{" ".join(pts)}"{style_attrs}/>'
    if shape == "diamond":
        pts = [(cx, cy - h / 2), (cx + w / 2, cy), (cx, cy + h / 2), (cx - w / 2, cy)]
        return f'<polygon points="{" ".join(f"{_fmt(x)},{_fmt(y)}" for x, y in pts)}"{style_attrs}/>'
    rx = corner_radius
    if shape == "pill":
        rx = min(w, h) / 2
    return (f'<rect x="{_fmt(x0)}" y="{_fmt(y0)}" width="{_fmt(w)}" height="{_fmt(h)}"'
            f' rx="{_fmt(rx)}" ry="{_fmt(rx)}"{style_attrs}/>')


def _marker_defs(relations, arrow_head):
    out = []
    seen = set()
    for rel in relations:
        color = rel["color"]
        if color in seen:
            continue
        seen.add(color)
        cid = color.lstrip("#")
        out.append(
            f'<marker id="ah-{cid}" viewBox="0 0 10 10" refX="9.2" refY="5" markerWidth="{_fmt(arrow_head)}" '
            f'markerHeight="{_fmt(arrow_head)}" markerUnits="userSpaceOnUse" orient="auto">'
            f'<path d="M 0 0 L 10 5 L 0 10 Z" fill="{color}"/></marker>')
        out.append(
            f'<marker id="as-{cid}" viewBox="0 0 10 10" refX="0.8" refY="5" markerWidth="{_fmt(arrow_head)}" '
            f'markerHeight="{_fmt(arrow_head)}" markerUnits="userSpaceOnUse" orient="auto">'
            f'<path d="M 10 0 L 0 5 L 10 10 Z" fill="{color}"/></marker>')
    return out


def _relation_path_d(geom: dict) -> str:
    s, c, e = geom["start"], geom["control"], geom["end"]
    if geom.get("quadratic"):
        return f"M {_fmt(s[0])} {_fmt(s[1])} Q {_fmt(c[0])} {_fmt(c[1])} {_fmt(e[0])} {_fmt(e[1])}"
    return f"M {_fmt(s[0])} {_fmt(s[1])} L {_fmt(e[0])} {_fmt(e[1])}"


def _relation_attr(rel: dict) -> str:
    color = rel["color"]
    cid = color.lstrip("#")
    attrs = [f'd="{_relation_path_d(rel["geom"])}"', 'fill="none"', f'stroke="{color}"',
             f'stroke-width="{_fmt(rel["width"])}"', 'stroke-linecap="round"', 'stroke-linejoin="round"']
    if rel.get("dash"):
        attrs.append(f'stroke-dasharray="{rel["dash"]}"')
    if rel.get("marker_end"):
        attrs.append(f'marker-end="url(#ah-{cid})"')
    if rel.get("marker_start"):
        attrs.append(f'marker-start="url(#as-{cid})"')
    attrs.append('data-role="relation"')
    if rel.get("from") and rel.get("to"):
        attrs.append(f'data-from={quoteattr(str(rel["from"]))}')
        attrs.append(f'data-to={quoteattr(str(rel["to"]))}')
    return " ".join(attrs)


# ---------------------------------------------------------------------------
# 画布竖向布局（标题 / 副标题 / 图注 / 图例 / 内容区）
# ---------------------------------------------------------------------------

def vertical_layout(figure: dict, style: dict, W: float, H: float) -> dict:
    sizes = style["typography"]["sizes"]
    lh = float(style["typography"].get("line_height", 1.35))
    palette = style["palette"]
    margin = float(style["spacing"].get("margin", 64))
    ink = normalize_color(palette["ink"])
    muted = normalize_color(palette["muted"])
    border = normalize_color(palette["border"])
    panel = figure.get("panel_label")
    text_x = margin + 54 if panel else margin

    title = None
    header_bottom = margin
    if figure.get("title"):
        tsize = float(sizes.get("title", 30))
        tlines = wrap_text(str(figure["title"]), tsize, max(120.0, W - margin - text_x), 700)
        th = block_height(tlines, tsize, lh)
        bases = [margin + tsize * 0.86 + i * tsize * lh for i in range(len(tlines))]
        title = text_block(tlines, text_x, bases, tsize, 700, ink, "start", role="title")
        header_bottom = margin + th
    subtitle = None
    if figure.get("subtitle"):
        ssize = float(sizes.get("subtitle", 18))
        top = header_bottom + (8 if title else 0)
        slines = wrap_text(str(figure["subtitle"]), ssize, max(120.0, W - 2 * margin), 400)
        sh = block_height(slines, ssize, lh)
        bases = [top + ssize * 0.86 + i * ssize * lh for i in range(len(slines))]
        subtitle = text_block(slines, margin, bases, ssize, 400, muted, "start", role="subtitle")
        header_bottom = top + sh
    if title or subtitle:
        header_bottom += float(style["spacing"].get("header_gap", 28))

    caption = None
    bottom = H - margin
    if figure.get("caption"):
        csize = float(sizes.get("caption", 14))
        clines = wrap_text(str(figure["caption"]), csize, max(160.0, W - 2 * margin), 400)
        ch = block_height(clines, csize, lh)
        top = bottom - ch
        bases = [top + csize * 0.86 + i * csize * lh for i in range(len(clines))]
        caption = text_block(clines, margin, bases, csize, 400, muted, "start", role="caption")
        bottom = top - 16

    legend = None
    legend_items = figure.get("legend") or []
    if isinstance(legend_items, list) and legend_items:
        lsize = float(sizes.get("legend", 14))
        row_h = max(24.0, lsize * 1.85)
        maxw = 0.0
        rows = []
        for it in legend_items:
            if not isinstance(it, dict):
                continue
            color = it.get("color") or "primary"
            hexv, _role = resolve_color_role(style, color)
            if not hexv:
                continue
            lab = str(it.get("label") or "")
            maxw = max(maxw, text_width(lab, lsize, 500))
            rows.append({"hex": hexv, "label": lab})
        if rows:
            box_h = 2 * 12 + row_h * len(rows)
            box_w = 2 * 12 + 16 + 10 + maxw + 8
            box_y = bottom - box_h
            entries = []
            for i, row in enumerate(rows):
                sy = box_y + 12 + i * row_h + (row_h - 16) / 2
                base = box_y + 12 + i * row_h + row_h / 2 + lsize * 0.35
                entries.append({
                    "hex": row["hex"], "label": row["label"],
                    "swatch": {"x": margin + 12, "y": sy, "w": 16, "h": 16},
                    "text": text_block([row["label"]], margin + 12 + 16 + 10, [base], lsize, 500,
                                       normalize_color(palette["ink"]), "start", role="legend"),
                })
            legend = {"x": margin, "y": box_y, "w": box_w, "h": box_h,
                      "fill": normalize_color(palette["background"]),
                      "stroke": border, "radius": 12.0, "entries": entries}
            bottom = box_y - 14

    accent = None
    if title and not panel:
        th = title["baselines"][-1] + title["size"] * 0.28 - margin
        accent = {"x": margin, "y": margin + 2, "w": 5.0, "h": max(16.0, min(th, title["size"] * 2.4)),
                  "fill": normalize_color(palette["primary"])}
    panel_blk = None
    if panel:
        panel_blk = {"x": margin, "y": margin, "w": 40.0, "h": 40.0, "r": 12.0,
                     "fill": normalize_color(palette["primary"]),
                     "label": text_block([str(panel)], margin + 20, [margin + 20 + float(sizes.get("panel", 22)) * 0.35],
                                         float(sizes.get("panel", 22)), 700, "#FFFFFF", "middle", role="panel")}
    return {
        "title": title, "subtitle": subtitle, "caption": caption, "legend": legend,
        "accent": accent, "panel": panel_blk,
        "content": {"x": margin, "y": header_bottom, "w": W - 2 * margin, "h": max(20.0, bottom - header_bottom)},
        "margin": margin,
    }


def _layout_with_autoheight(figure, style, W, H, explicit_height):
    lay = vertical_layout(figure, style, W, H)
    if lay["content"]["h"] < 140 and not explicit_height:
        lay = vertical_layout(figure, style, W, H + (140 - lay["content"]["h"]))
        H = H + (140 - vertical_layout(figure, style, W, H)["content"]["h"])
        lay = vertical_layout(figure, style, W, H)
    return lay, H


# ---------------------------------------------------------------------------
# build 模式
# ---------------------------------------------------------------------------

def _rect_exit(center, half_w, half_h, direction):
    dx, dy = direction
    tx = half_w / abs(dx) if abs(dx) > 1e-9 else float("inf")
    ty = half_h / abs(dy) if abs(dy) > 1e-9 else float("inf")
    return min(tx, ty)


def relation_geometry(a: dict, b: dict, curve: float) -> dict:
    ax, ay = a["cx"], a["cy"]
    bx, by = b["cx"], b["cy"]
    dx, dy = bx - ax, by - ay
    dist = math.hypot(dx, dy)
    if dist < 1e-6:
        dist = 1.0
        dx, dy = 1.0, 0.0
    ahw, ahh = (a["anchor_box"]["x1"] - a["anchor_box"]["x0"]) / 2, (a["anchor_box"]["y1"] - a["anchor_box"]["y0"]) / 2
    bhw, bhh = (b["anchor_box"]["x1"] - b["anchor_box"]["x0"]) / 2, (b["anchor_box"]["y1"] - b["anchor_box"]["y0"]) / 2
    if abs(curve) > 1e-6:
        nx, ny = -dy / dist, dx / dist
        mx, my = (ax + bx) / 2 + nx * curve * dist, (ay + by) / 2 + ny * curve * dist
        sd = (mx - ax, my - ay)
        sdn = math.hypot(*sd) or 1.0
        sdir = (sd[0] / sdn, sd[1] / sdn)
        ed = (bx - mx, by - my)
        edn = math.hypot(*ed) or 1.0
        edir = (ed[0] / edn, ed[1] / edn)
        da = _rect_exit(a, ahw, ahh, sdir) + 4
        db = _rect_exit(b, bhw, bhh, edir) + 4
        start = (ax + sdir[0] * da, ay + sdir[1] * da)
        end = (bx - edir[0] * db, by - edir[1] * db)
        return {"start": start, "control": (mx, my), "end": end, "quadratic": True}
    ux, uy = dx / dist, dy / dist
    da = _rect_exit(a, ahw, ahh, (ux, uy)) + 4
    db = _rect_exit(b, bhw, bhh, (ux, uy)) + 4
    start = (ax + ux * da, ay + uy * da)
    end = (bx - ux * db, by - uy * db)
    return {"start": start, "control": ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2),
            "end": end, "quadratic": False}


def _box_distance(px: float, py: float, box: dict) -> float:
    """点到轴对齐矩形的距离（点在矩形内为 0）。"""
    dx = max(box["x0"] - px, 0.0, px - box["x1"])
    dy = max(box["y0"] - py, 0.0, py - box["y1"])
    return math.hypot(dx, dy)


def _point_on_geom(geom: dict, t: float):
    s, c, e = geom["start"], geom["control"], geom["end"]
    if geom.get("quadratic"):
        x = (1 - t) ** 2 * s[0] + 2 * (1 - t) * t * c[0] + t ** 2 * e[0]
        y = (1 - t) ** 2 * s[1] + 2 * (1 - t) * t * c[1] + t ** 2 * e[1]
        return x, y
    return s[0] + (e[0] - s[0]) * t, s[1] + (e[1] - s[1]) * t


def layout_build(figure: dict, ctx: dict) -> dict:
    style = ctx["style"]
    palette = style["palette"]
    sizes = style["typography"]["sizes"]
    lh = float(style["typography"].get("line_height", 1.35))
    rule = style["objects"]["node"]
    asset_rule = style["objects"]["asset"]
    rel_rule = style["relations"]
    issues = []
    fig_id = str(figure.get("id") or "figure")
    W, H = figure_canvas(figure, style)
    explicit_height = bool((isinstance(figure.get("canvas"), dict) and figure["canvas"].get("height"))
                           or isinstance(figure.get("canvas"), (list, tuple))
                           or (isinstance(figure.get("aspect"), str) and ":" in figure.get("aspect")))
    lay, H = _layout_with_autoheight(figure, style, W, H, explicit_height)
    content = lay["content"]
    margin = lay["margin"]

    objs_raw = [o for o in (figure.get("objects") or []) if isinstance(o, dict)]
    n = len(objs_raw)
    layout_cfg = figure.get("layout") if isinstance(figure.get("layout"), dict) else {}
    cols = int(_num(layout_cfg.get("cols"), 0) or 0)
    if cols <= 0:
        cols = n if n <= 4 else (3 if n <= 6 else (4 if n <= 8 else 5))
    cols = max(1, min(cols, max(1, n)))
    rows = max(1, int(math.ceil(n / cols)))
    cell_w = content["w"] / cols
    cell_h = content["h"] / rows

    def default_size(kind):
        if kind == "asset":
            return (min(176.0, max(104.0, cell_w * 0.58)), min(150.0, max(96.0, cell_h * 0.60)))
        if kind == "text":
            return (min(240.0, max(120.0, cell_w * 0.80)), 40.0)
        return (min(216.0, max(124.0, cell_w * 0.64)), min(132.0, max(76.0, cell_h * 0.56)))

    cell_centers = {}
    for r in range(rows):
        for c in range(cols):
            cell_centers[(c, r)] = (content["x"] + cell_w * (c + 0.5), content["y"] + cell_h * (r + 0.5))

    placed, occupied = [], set()
    for o in objs_raw:
        kind = str(o.get("kind") or ("asset" if o.get("asset") else "node"))
        dw, dh = default_size(kind)
        w = _clamp(_num(o.get("w"), dw), 24.0, max(24.0, content["w"]))
        h = _clamp(_num(o.get("h"), dh), 20.0, max(20.0, content["h"]))
        cx, cy = _num(o.get("x")), _num(o.get("y"))
        if cx is not None and cy is not None:
            c = int(math.floor((cx - content["x"]) / cell_w)) if cell_w > 0 else 0
            r = int(math.floor((cy - content["y"]) / cell_h)) if cell_h > 0 else 0
            if 0 <= c < cols and 0 <= r < rows:
                occupied.add((c, r))
        placed.append({"o": o, "kind": kind, "w": w, "h": h, "cx": cx, "cy": cy})
    free_cells = [(c, r) for r in range(rows) for c in range(cols) if (c, r) not in occupied]
    fi = 0
    for item in placed:
        if item["cx"] is None or item["cy"] is None:
            if fi < len(free_cells):
                c, r = free_cells[fi]
                fi += 1
            else:
                c, r = fi % cols, (fi // cols) % rows
                fi += 1
                issues.append(f"自动布局单元格不足，对象 {item['o'].get('id')} 可能与其它对象重叠")
            item["cx"], item["cy"] = cell_centers[(c, r)]

    objects, obj_by_id = [], {}
    for idx, item in enumerate(placed):
        o, kind = item["o"], item["kind"]
        oid = str(o.get("id") or f"obj{idx + 1}")
        cx, cy, w, h = float(item["cx"]), float(item["cy"]), float(item["w"]), float(item["h"])
        label = object_label(o)
        subtitle = str(o.get("subtitle") or "")
        key = label.strip() or object_asset_ref(o) or oid
        explicit = o.get("color")
        if explicit:
            hexv, role = resolve_color_role(style, explicit)
            if hexv is None or role is None:
                raise SpecError(f"图 {fig_id} 对象 {oid} 的颜色 {explicit!r} 不在锁定调色板中")
        else:
            role = (ctx.get("object_roles") or {}).get(key)
            if role not in palette:
                cat = [r for r in (style.get("categorical") or []) if r in palette] or ["primary"]
                role = cat[idx % len(cat)]
            hexv = normalize_color(palette[role])
        label_size = float(_num(o.get("font_size"), sizes.get("label", 18)))
        sub_size = float(_num(o.get("subtitle_size"), sizes.get("sublabel", 14)))
        label_pos = str(o.get("label_position") or ("below" if kind == "asset" else "inside"))
        label_weight = int(rule.get("label_weight", 600))
        sub_weight = int(rule.get("subtitle_weight", 400))
        shape = str(o.get("shape") or rule.get("shape") or "rounded")
        fill_mode = str(o.get("fill") or ("solid" if kind == "asset" else rule.get("fill", "tint")))
        padding = float(rule.get("padding", 16))
        gap = float(o.get("label_gap") if o.get("label_gap") is not None else
                    (asset_rule.get("label_gap", 10) if kind == "asset" else style["spacing"].get("label_gap", 10)))
        if kind == "text":
            fill_color = hexv if explicit else normalize_color(palette["ink"])
            wrap_w = max(60.0, min(_num(o.get("label_width"), max(120.0, w)), max(120.0, content["w"])))
            lines = wrap_text(label, label_size, wrap_w, int(style["objects"]["text"].get("weight", 600)))
            bh = block_height(lines, label_size, lh)
            sub_lines = wrap_text(subtitle, sub_size, wrap_w, sub_weight) if subtitle else []
            total_h = bh + (block_height(sub_lines, sub_size, lh) + 4 if sub_lines else 0)
            top = cy - total_h / 2
            bases = [top + label_size * 0.86 + i * label_size * lh for i in range(len(lines))]
            lbl = text_block(lines, cx, bases, label_size, int(style["objects"]["text"].get("weight", 600)),
                             fill_color, "middle", role="object-label", object_id=oid)
            sblk = None
            if sub_lines:
                stop = top + bh + 4
                sbases = [stop + sub_size * 0.86 + i * sub_size * lh for i in range(len(sub_lines))]
                sblk = text_block(sub_lines, cx, sbases, sub_size, sub_weight,
                                  normalize_color(palette["muted"]), "middle", role="object-subtitle", object_id=oid)
            tb = _union(block_bounds(lbl), block_bounds(sblk))
            obj = {"id": oid, "kind": "text", "label": label, "subtitle": subtitle, "color_role": role,
                   "color_hex": hexv, "shape": "text", "fill": "none", "cx": cx, "cy": cy, "w": w, "h": h,
                   "anchor_box": tb, "bbox": tb, "label_block": lbl, "sub_block": sblk,
                   "asset": None, "asset_entry": None, "z": idx}
        else:
            bbs = {"node": {"x0": cx - w / 2, "y0": cy - h / 2, "x1": cx + w / 2, "y1": cy + h / 2}}
            anchor_box = dict(bbs["node"])
            lbl = sblk = None
            if kind == "asset":
                asset_id = object_asset_ref(o)
                entry = (ctx.get("asset_map") or {}).get("assets_by_id", {}).get(asset_id)
                if entry is None:
                    raise SpecError(f"图 {fig_id} 对象 {oid} 引用了不存在的素材 id：{asset_id!r}（请先在 spec.assets 声明）")
                if entry.get("status") != "ok":
                    issues.append(f"图 {fig_id} 对象 {oid} 的素材 {asset_id} 文件缺失，已保留占位框")
                if label_pos in ("below", "above"):
                    wrap_w = max(w, _num(o.get("label_width"), max(140.0, w + 30)))
                    lines = wrap_text(label, label_size, wrap_w, label_weight) if label else []
                    sub_lines = wrap_text(subtitle, sub_size, wrap_w, sub_weight) if subtitle else []
                    bh = block_height(lines, label_size, lh) if lines else 0.0
                    sbh = block_height(sub_lines, sub_size, lh) if sub_lines else 0.0
                    total = bh + (sbh + 4 if sub_lines else 0)
                    if label_pos == "below":
                        top = cy + h / 2 + gap
                    else:
                        top = cy - h / 2 - gap - total
                    y = top
                    if lines:
                        bases = [y + label_size * 0.86 + i * label_size * lh for i in range(len(lines))]
                        lbl = text_block(lines, cx, bases, label_size, label_weight,
                                         normalize_color(palette["ink"]), "middle", role="object-label", object_id=oid)
                        y += bh
                    if sub_lines:
                        y += 4
                        sbases = [y + sub_size * 0.86 + i * sub_size * lh for i in range(len(sub_lines))]
                        sblk = text_block(sub_lines, cx, sbases, sub_size, sub_weight,
                                          normalize_color(palette["muted"]), "middle", role="object-subtitle", object_id=oid)
                else:
                    lines = wrap_text(label, label_size, max(40.0, w - 2 * padding), label_weight) if label else []
                    if lines:
                        sub_lines = wrap_text(subtitle, sub_size, max(40.0, w - 2 * padding), sub_weight) if subtitle else []
                        bh = block_height(lines, label_size, lh)
                        sbh = block_height(sub_lines, sub_size, lh) if sub_lines else 0.0
                        total = bh + (sbh + 2 if sub_lines else 0)
                        top = cy - total / 2
                        bases = [top + label_size * 0.86 + i * label_size * lh for i in range(len(lines))]
                        lbl = text_block(lines, cx, bases, label_size, label_weight,
                                         normalize_color(palette["ink"]), "middle", role="object-label", object_id=oid)
                        if sub_lines:
                            stop = top + bh + 2
                            sbases = [stop + sub_size * 0.86 + i * sub_size * lh for i in range(len(sub_lines))]
                            sblk = text_block(sub_lines, cx, sbases, sub_size, sub_weight,
                                              normalize_color(palette["muted"]), "middle", role="object-subtitle", object_id=oid)
                bbox = _union(anchor_box, block_bounds(lbl), block_bounds(sblk))
                obj = {"id": oid, "kind": "asset", "label": label, "subtitle": subtitle, "color_role": role,
                       "color_hex": hexv, "shape": "asset", "fill": fill_mode, "cx": cx, "cy": cy, "w": w, "h": h,
                       "anchor_box": anchor_box, "bbox": bbox, "label_block": lbl, "sub_block": sblk,
                       "asset": asset_id, "asset_entry": entry, "z": idx,
                       "frame": asset_rule}
            else:
                lines = []
                sub_lines = []
                if label_pos == "inside":
                    inner_w = max(40.0, w - 2 * padding)
                    if shape in ("hexagon", "diamond"):
                        inner_w = max(56.0, w * 0.82 - padding)
                    elif shape in ("circle", "ellipse"):
                        inner_w = max(56.0, w * 0.78 - padding)
                    lines = wrap_text(label, label_size, inner_w, label_weight) if label else []
                    sub_lines = wrap_text(subtitle, sub_size, inner_w, sub_weight) if subtitle else []
                    bh = block_height(lines, label_size, lh) if lines else 0.0
                    sbh = block_height(sub_lines, sub_size, lh) if sub_lines else 0.0
                    total = bh + (sbh + 2 if sub_lines else 0)
                    top = cy - total / 2
                    text_fill = "#FFFFFF" if fill_mode == "solid" else normalize_color(palette["ink"])
                    sub_fill = "#FFFFFF" if fill_mode == "solid" else normalize_color(palette["muted"])
                    if lines:
                        bases = [top + label_size * 0.86 + i * label_size * lh for i in range(len(lines))]
                        lbl = text_block(lines, cx, bases, label_size, label_weight, text_fill, "middle",
                                         role="object-label", object_id=oid)
                    if sub_lines:
                        stop = top + bh + 2
                        sbases = [stop + sub_size * 0.86 + i * sub_size * lh for i in range(len(sub_lines))]
                        sblk = text_block(sub_lines, cx, sbases, sub_size, sub_weight, sub_fill, "middle",
                                          role="object-subtitle", object_id=oid)
                elif label_pos in ("below", "above"):
                    lines = wrap_text(label, label_size, max(w + 30, 140.0), label_weight) if label else []
                    sub_lines = wrap_text(subtitle, sub_size, max(w + 30, 140.0), sub_weight) if subtitle else []
                    bh = block_height(lines, label_size, lh) if lines else 0.0
                    sbh = block_height(sub_lines, sub_size, lh) if sub_lines else 0.0
                    total = bh + (sbh + 4 if sub_lines else 0)
                    top = (cy + h / 2 + gap) if label_pos == "below" else (cy - h / 2 - gap - total)
                    y = top
                    if lines:
                        bases = [y + label_size * 0.86 + i * label_size * lh for i in range(len(lines))]
                        lbl = text_block(lines, cx, bases, label_size, label_weight,
                                         normalize_color(palette["ink"]), "middle", role="object-label", object_id=oid)
                        y += bh + 4
                    if sub_lines:
                        sbases = [y + sub_size * 0.86 + i * sub_size * lh for i in range(len(sub_lines))]
                        sblk = text_block(sub_lines, cx, sbases, sub_size, sub_weight,
                                          normalize_color(palette["muted"]), "middle", role="object-subtitle", object_id=oid)
                bbox = _union(anchor_box, block_bounds(lbl), block_bounds(sblk))
                obj = {"id": oid, "kind": "node", "label": label, "subtitle": subtitle, "color_role": role,
                       "color_hex": hexv, "shape": shape, "fill": fill_mode, "cx": cx, "cy": cy, "w": w, "h": h,
                       "anchor_box": anchor_box, "bbox": bbox, "label_block": lbl, "sub_block": sblk,
                       "asset": None, "asset_entry": None, "z": idx}
        objects.append(obj)
        obj_by_id[oid] = obj

    # 组
    groups = []
    for g in figure.get("groups") or []:
        if not isinstance(g, dict):
            continue
        members = [obj_by_id[str(m)] for m in (g.get("members") or []) if str(m) in obj_by_id]
        if not members:
            issues.append(f"组 {g.get('id') or g.get('label')} 没有有效成员")
            continue
        pad = float(style["spacing"].get("group_padding", 24))
        asize = float(sizes.get("annotation", 15))
        top_extra = (asize * 1.2 + 12) if g.get("label") else 0.0
        box = _union(*[m["bbox"] for m in members])
        x0, y0, x1, y1 = box["x0"] - pad, box["y0"] - pad - top_extra, box["x1"] + pad, box["y1"] + pad
        color_role = g.get("color") or "surface"
        hexv, role = resolve_color_role(style, color_role)
        if hexv is None or role is None:
            raise SpecError(f"组 {g.get('id')} 的颜色 {color_role!r} 不在锁定调色板中")
        border_role = g.get("border") or "border"
        bhex, brole = resolve_color_role(style, border_role)
        if bhex is None or brole is None:
            raise SpecError(f"组 {g.get('id')} 的边框色 {border_role!r} 不在锁定调色板中")
        blk = None
        if g.get("label"):
            blk = text_block([str(g["label"])], x0 + 16, [y0 + 14 + asize * 0.86], asize, 600,
                             normalize_color(palette["muted"]), "start", role="group-label")
        groups.append({"id": str(g.get("id") or f"group{len(groups) + 1}"), "x": x0, "y": y0,
                       "w": max(1.0, x1 - x0), "h": max(1.0, y1 - y0), "fill": hexv, "stroke": bhex,
                       "radius": float(style["strokes"].get("group_radius", 24)), "label": blk})

    # 关系
    relations = []
    arrow_head = float(rel_rule.get("arrow_head", 11))
    for r in figure.get("relations") or []:
        if not isinstance(r, dict):
            continue
        a = obj_by_id.get(str(r.get("from")))
        b = obj_by_id.get(str(r.get("to")))
        if not a or not b:
            issues.append(f"关系 {r.get('from')} → {r.get('to')} 引用了不存在的对象")
            continue
        if a["id"] == b["id"]:
            issues.append(f"关系 {a['id']} → {b['id']} 是自环，已跳过")
            continue
        st = str(r.get("style") or rel_rule.get("style", "arrow")).lower()
        dashed_flag = bool(r.get("dashed")) or st in ("dashed", "dotted")
        marker_end = st not in ("line", "plain")
        marker_start = st == "bidirectional"
        dash = None
        if st == "dotted":
            dash = "2 6"
        elif st == "dashed" or (dashed_flag and st not in ("dotted",)):
            dash = "8 6"
        cval = r.get("color") or "slate"
        chex, crole = resolve_color_role(style, cval)
        if chex is None or crole is None:
            raise SpecError(f"图 {fig_id} 的关系 {r.get('from')}→{r.get('to')} 颜色 {cval!r} 不在锁定调色板中")
        curve = float(_num(r.get("curve"), 0.0) or 0.0)
        geom = relation_geometry(a, b, curve)
        rel = {"from": a["id"], "to": b["id"], "label": str(r.get("label") or ""),
               "style": st, "color": chex, "role": crole,
               "width": float(_num(r.get("width"), rel_rule.get("stroke_width", 2.2))),
               "dash": dash, "marker_start": marker_start, "marker_end": marker_end,
               "geom": geom, "arrow_head": arrow_head, "label_block": None, "label_bg": None}
        if rel["label"]:
            lsize = float(rel_rule.get("label_size", 15))
            lweight = int(rel_rule.get("label_weight", 500))
            pad = float(rel_rule.get("label_pad", 7))
            # 在路径中段选一个尽量不压住其它对象的位置放标签（默认仍倾向中点）
            best_t, best_score = 0.5, None
            others = [o for o in objects if o["id"] not in (a["id"], b["id"])]
            for t in (0.28, 0.34, 0.4, 0.45, 0.5, 0.55, 0.6, 0.66, 0.72):
                qx, qy = _point_on_geom(geom, t)
                score = (min(_box_distance(qx, qy, o["anchor_box"]) for o in others) if others else 60.0)
                score -= abs(t - 0.5) * 12.0
                if best_score is None or score > best_score:
                    best_score, best_t = score, t
            lx, ly = _point_on_geom(geom, best_t)
            tw = text_width(rel["label"], lsize, lweight)
            bgw = tw + 2 * pad
            bgh = lsize * 1.35 + pad * 0.9
            rel["label_bg"] = {"x": lx - bgw / 2, "y": ly - bgh / 2, "w": bgw, "h": bgh,
                               "r": float(rel_rule.get("label_radius", 7)),
                               "fill": normalize_color(palette["background"]), "opacity": 0.94}
            rel["label_block"] = text_block([rel["label"]], lx, [ly + lsize * 0.35], lsize, lweight,
                                            normalize_color(palette["ink"]), "middle", role="relation-label")
        relations.append(rel)

    # 注释
    annotations = []
    asize = float(sizes.get("annotation", 15))
    for k, a in enumerate(figure.get("annotations") or []):
        if isinstance(a, str):
            a = {"text": a}
        if not isinstance(a, dict) or not a.get("text"):
            continue
        color = a.get("color") or "muted"
        ahex, arole = resolve_color_role(style, color)
        if ahex is None or arole is None:
            raise SpecError(f"注释颜色 {color!r} 不在锁定调色板中")
        ax = float(_num(a.get("x"), content["x"]))
        ay = float(_num(a.get("y"), content["y"] + asize))
        asz = float(_num(a.get("font_size"), asize))
        aweight = int(_num(a.get("weight"), 500))
        alines = wrap_text(str(a["text"]), asz, max(80.0, W - margin - ax), aweight)
        abases = [ay + asz * 0.86 + i * asz * lh for i in range(len(alines))]
        annotations.append(text_block(alines, ax, abases, asz, aweight, ahex,
                                      str(a.get("anchor") or "start"), role="annotation"))

    assets_used = Counter()
    for obj in objects:
        if obj["kind"] == "asset" and obj.get("asset"):
            assets_used[obj["asset"]] += 1

    return {
        "mode": "build", "figure_id": fig_id, "canvas": {"width": W, "height": H},
        "background": normalize_color(palette["background"]),
        "objects": objects, "relations": relations, "groups": groups,
        "annotations": annotations, "legend": lay["legend"], "title": lay["title"],
        "subtitle": lay["subtitle"], "caption": lay["caption"], "accent": lay["accent"],
        "panel": lay["panel"], "frame": None, "image": None,
        "assets_used": [{"asset_id": k, "count": v} for k, v in assets_used.items()],
        "issues": issues, "preview_approximations": [],
        "meta": {"margin": margin, "content": content},
    }


def svg_from_build(model: dict, style: dict, ctx: dict, figure: dict) -> str:
    W, H = model["canvas"]["width"], model["canvas"]["height"]
    family = style["typography"]["font_family"]
    out = [svg_root_open(W, H, style, ctx, figure)]
    defs = _marker_defs(model["relations"], float(style["relations"].get("arrow_head", 11)))
    if defs:
        out.append("<defs>\n" + "\n".join(defs) + "\n</defs>")
    out.append(f'<rect x="0" y="0" width="{_fmt(W)}" height="{_fmt(H)}" fill="{model["background"]}"/>')

    for g in model["groups"]:
        out.append(
            f'<rect x="{_fmt(g["x"])}" y="{_fmt(g["y"])}" width="{_fmt(g["w"])}" height="{_fmt(g["h"])}" '
            f'rx="{_fmt(g["radius"])}" ry="{_fmt(g["radius"])}" fill="{g["fill"]}" stroke="{g["stroke"]}" '
            f'stroke-width="{_fmt(style["objects"]["asset"].get("frame_stroke_width", 1.5))}" data-role="group"/>')
        if g.get("label"):
            out.append(svg_text_block(g["label"], family))

    for rel in model["relations"]:
        out.append(f'<path {_relation_attr(rel)}/>')

    node_rule = style["objects"]["node"]
    for obj in model["objects"]:
        if obj["kind"] == "text":
            if obj.get("label_block"):
                out.append(svg_text_block(obj["label_block"], family))
            if obj.get("sub_block"):
                out.append(svg_text_block(obj["sub_block"], family))
            continue
        if obj["kind"] == "asset":
            entry = obj.get("asset_entry") or {}
            fr = style["objects"]["asset"]
            x0, y0 = obj["cx"] - obj["w"] / 2, obj["cy"] - obj["h"] / 2
            r = float(fr.get("tile_radius", 14))
            sw = float(fr.get("frame_stroke_width", 1.5))
            border_hex = normalize_color(style["palette"].get(fr.get("frame_stroke", "border"), style["palette"]["border"]))
            out.append(f'<rect x="{_fmt(x0)}" y="{_fmt(y0)}" width="{_fmt(obj["w"])}" height="{_fmt(obj["h"])}" '
                       f'rx="{_fmt(r)}" ry="{_fmt(r)}" fill="{fr.get("frame_fill", "#FFFFFF")}" '
                       f'stroke="{border_hex}" stroke-width="{_fmt(sw)}" data-role="asset-frame"'
                       f' data-asset-id={quoteattr(str(obj["asset"]))}/>')
            if entry.get("status") == "ok" and entry.get("resolved_path"):
                src = Path(entry["resolved_path"])
                try:
                    uri = asset_data_uri(src)
                    iw, ih = entry.get("width"), entry.get("height")
                    pad = float(fr.get("padding", 14))
                    iw = float(iw) if iw else 100.0
                    ih = float(ih) if ih else 100.0
                    avail_w, avail_h = max(1.0, obj["w"] - 2 * pad), max(1.0, obj["h"] - 2 * pad)
                    sc = min(avail_w / iw, avail_h / ih)
                    dw, dh = iw * sc, ih * sc
                    px, py = obj["cx"] - dw / 2, obj["cy"] - dh / 2
                    out.append(f'<image x="{_fmt(px)}" y="{_fmt(py)}" width="{_fmt(dw)}" height="{_fmt(dh)}" '
                               f'preserveAspectRatio="xMidYMid meet" href={quoteattr(uri)} xlink:href={quoteattr(uri)} '
                               f'data-role="asset-image" data-asset-id={quoteattr(str(obj["asset"]))} '
                               f'data-asset-sha256={quoteattr(str(entry.get("sha256") or ""))} '
                               f'data-asset-file={quoteattr(str(entry.get("file") or ""))}/>')
                except OSError:
                    out.append(f'<rect x="{_fmt(x0)}" y="{_fmt(y0)}" width="{_fmt(obj["w"])}" height="{_fmt(obj["h"])}" '
                               f'rx="{_fmt(r)}" ry="{_fmt(r)}" fill="none" stroke="{border_hex}" stroke-width="{_fmt(sw)}" '
                               f'stroke-dasharray="6 5"/>')
            else:
                out.append(f'<rect x="{_fmt(x0)}" y="{_fmt(y0)}" width="{_fmt(obj["w"])}" height="{_fmt(obj["h"])}" '
                           f'rx="{_fmt(r)}" ry="{_fmt(r)}" fill="none" stroke="{border_hex}" stroke-width="{_fmt(sw)}" '
                           f'stroke-dasharray="6 5" data-role="asset-missing"/>')
            if obj.get("label_block"):
                out.append(svg_text_block(obj["label_block"], family))
            if obj.get("sub_block"):
                out.append(svg_text_block(obj["sub_block"], family))
        else:
            sw = float(node_rule.get("stroke_width", 2.0))
            tint_opacity = float(node_rule.get("tint_opacity", 0.10))
            color = obj["color_hex"]
            fill_mode = obj["fill"]
            if fill_mode == "solid":
                style_attrs = f' fill="{color}" stroke="{color}" stroke-width="{_fmt(sw)}"'
            elif fill_mode == "outline":
                style_attrs = f' fill="#FFFFFF" stroke="{color}" stroke-width="{_fmt(sw)}"'
            elif fill_mode == "none":
                style_attrs = f' fill="none" stroke="{color}" stroke-width="{_fmt(sw)}"'
            else:
                style_attrs = (f' fill="{color}" fill-opacity="{_fmt(tint_opacity)}" stroke="{color}" '
                               f'stroke-width="{_fmt(sw)}"')
            out.append(svg_shape(obj["shape"], obj["cx"], obj["cy"], obj["w"], obj["h"], style_attrs +
                                 f' data-role="object" data-object-id={quoteattr(obj["id"])}',
                                 float(style["strokes"].get("corner_radius", 18))))
            if obj.get("label_block"):
                out.append(svg_text_block(obj["label_block"], family))
            if obj.get("sub_block"):
                out.append(svg_text_block(obj["sub_block"], family))

    for rel in model["relations"]:
        if rel.get("label_bg"):
            bg = rel["label_bg"]
            out.append(f'<rect x="{_fmt(bg["x"])}" y="{_fmt(bg["y"])}" width="{_fmt(bg["w"])}" height="{_fmt(bg["h"])}" '
                       f'rx="{_fmt(bg["r"])}" ry="{_fmt(bg["r"])}" fill="{bg["fill"]}" fill-opacity="{_fmt(bg["opacity"])}" '
                       f'data-role="relation-label-bg"/>')
        if rel.get("label_block"):
            out.append(svg_text_block(rel["label_block"], family))

    for ann in model["annotations"]:
        out.append(svg_text_block(ann, family))

    if model.get("accent"):
        a = model["accent"]
        out.append(f'<rect x="{_fmt(a["x"])}" y="{_fmt(a["y"])}" width="{_fmt(a["w"])}" height="{_fmt(a["h"])}" '
                   f'rx="{_fmt(a["w"] / 2)}" fill="{a["fill"]}" data-role="title-accent"/>')
    if model.get("panel"):
        p = model["panel"]
        out.append(f'<rect x="{_fmt(p["x"])}" y="{_fmt(p["y"])}" width="{_fmt(p["w"])}" height="{_fmt(p["h"])}" '
                   f'rx="{_fmt(p["r"])}" fill="{p["fill"]}" data-role="panel-badge"/>')
        out.append(svg_text_block(p["label"], family))
    for blk in (model.get("title"), model.get("subtitle")):
        if blk:
            out.append(svg_text_block(blk, family))
    if model.get("caption"):
        out.append(svg_text_block(model["caption"], family))
    if model.get("legend"):
        lg = model["legend"]
        out.append(f'<rect x="{_fmt(lg["x"])}" y="{_fmt(lg["y"])}" width="{_fmt(lg["w"])}" height="{_fmt(lg["h"])}" '
                   f'rx="{_fmt(lg["radius"])}" fill="{lg["fill"]}" stroke="{lg["stroke"]}" stroke-width="1.5" '
                   f'data-role="legend"/>')
        for e in lg["entries"]:
            s = e["swatch"]
            out.append(f'<rect x="{_fmt(s["x"])}" y="{_fmt(s["y"])}" width="{_fmt(s["w"])}" height="{_fmt(s["h"])}" '
                       f'rx="4" fill="{e["hex"]}"/>')
            out.append(svg_text_block(e["text"], family))
    out.append("</svg>")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# image 模式：原图 + 统一外框/标题/图注
# ---------------------------------------------------------------------------

def layout_image(figure: dict, ctx: dict) -> dict:
    style = ctx["style"]
    palette = style["palette"]
    fig_id = str(figure.get("id") or "figure")
    ref = figure.get("source_image")
    bases = ctx.get("bases") or []
    src = resolve_path(ref, bases)
    if src is None or not src.is_file():
        raise SpecError(f"图 {fig_id} 的 source_image 不存在：{ref}（已按 spec 目录与输入目录解析）")
    kind = sniff_kind(src)
    iw, ih = image_dimensions(src)
    if not iw or not ih:
        iw, ih = 1000, 600
    explicit_canvas = bool(figure.get("canvas") or figure.get("aspect"))
    if explicit_canvas:
        W, H = figure_canvas(figure, style)
    else:
        W = float(style.get("canvas", {}).get("width", 1280) or 1280)
        H = _clamp(round(W * ih / iw), 360, 2400)
    lay, H = _layout_with_autoheight(figure, style, W, H, explicit_canvas)
    content = lay["content"]
    sc = min(content["w"] / iw, content["h"] / ih)
    dw, dh = iw * sc, ih * sc
    x0 = content["x"] + (content["w"] - dw) / 2
    y0 = content["y"] + (content["h"] - dh) / 2
    issues = []
    try:
        uri = asset_data_uri(src)
    except OSError as exc:
        raise SpecError(f"图 {fig_id} 无法读取 source_image：{exc}")
    approximations = []
    if kind == "svg":
        approximations.append("image 模式：source_image 是 SVG，位图预览中无法直接栅格化该矢量素材（仅矢量图稿保留原样）")
    return {
        "mode": "image", "figure_id": fig_id, "canvas": {"width": W, "height": H},
        "background": normalize_color(palette["background"]),
        "objects": [], "relations": [], "groups": [], "annotations": [],
        "legend": lay["legend"], "title": lay["title"], "subtitle": lay["subtitle"],
        "caption": lay["caption"], "accent": lay["accent"], "panel": lay["panel"],
        "frame": {"x": x0, "y": y0, "w": dw, "h": dh,
                  "radius": float(style["strokes"].get("tile_radius", 14)),
                  "fill": "#FFFFFF", "stroke": normalize_color(palette["border"]),
                  "stroke_width": float(style["objects"]["asset"].get("frame_stroke_width", 1.5))},
        "image": {"path": str(src), "data_uri": uri, "x": x0, "y": y0, "w": dw, "h": dh,
                  "iw": iw, "ih": ih, "kind": kind, "sha256": sha256_file(src),
                  "source": str(ref), "bytes": src.stat().st_size},
        "assets_used": [], "issues": issues, "preview_approximations": approximations,
        "meta": {"margin": lay["margin"], "content": content},
    }


def svg_from_image(model: dict, style: dict, ctx: dict, figure: dict) -> str:
    W, H = model["canvas"]["width"], model["canvas"]["height"]
    family = style["typography"]["font_family"]
    out = [svg_root_open(W, H, style, ctx, figure)]
    fr = model["frame"]
    img = model["image"]
    out.append("<defs>")
    out.append(f'<clipPath id="clip-frame"><rect x="{_fmt(fr["x"])}" y="{_fmt(fr["y"])}" '
               f'width="{_fmt(fr["w"])}" height="{_fmt(fr["h"])}" rx="{_fmt(fr["radius"])}" ry="{_fmt(fr["radius"])}"/></clipPath>')
    out.append("</defs>")
    out.append(f'<rect x="0" y="0" width="{_fmt(W)}" height="{_fmt(H)}" fill="{model["background"]}"/>')
    out.append(f'<rect x="{_fmt(fr["x"])}" y="{_fmt(fr["y"])}" width="{_fmt(fr["w"])}" height="{_fmt(fr["h"])}" '
               f'rx="{_fmt(fr["radius"])}" ry="{_fmt(fr["radius"])}" fill="{fr["fill"]}" stroke="{fr["stroke"]}" '
               f'stroke-width="{_fmt(fr["stroke_width"])}" data-role="source-frame"/>')
    out.append(f'<image x="{_fmt(img["x"])}" y="{_fmt(img["y"])}" width="{_fmt(img["w"])}" height="{_fmt(img["h"])}" '
               f'preserveAspectRatio="xMidYMid meet" href={quoteattr(img["data_uri"])} xlink:href={quoteattr(img["data_uri"])} '
               f'clip-path="url(#clip-frame)" data-role="source-image" data-source={quoteattr(img["source"])} '
               f'data-sha256={quoteattr(img["sha256"])}/>')
    if model.get("accent"):
        a = model["accent"]
        out.append(f'<rect x="{_fmt(a["x"])}" y="{_fmt(a["y"])}" width="{_fmt(a["w"])}" height="{_fmt(a["h"])}" '
                   f'rx="{_fmt(a["w"] / 2)}" fill="{a["fill"]}" data-role="title-accent"/>')
    if model.get("panel"):
        p = model["panel"]
        out.append(f'<rect x="{_fmt(p["x"])}" y="{_fmt(p["y"])}" width="{_fmt(p["w"])}" height="{_fmt(p["h"])}" '
                   f'rx="{_fmt(p["r"])}" fill="{p["fill"]}" data-role="panel-badge"/>')
        out.append(svg_text_block(p["label"], family))
    for blk in (model.get("title"), model.get("subtitle"), model.get("caption")):
        if blk:
            out.append(svg_text_block(blk, family))
    if model.get("legend"):
        lg = model["legend"]
        out.append(f'<rect x="{_fmt(lg["x"])}" y="{_fmt(lg["y"])}" width="{_fmt(lg["w"])}" height="{_fmt(lg["h"])}" '
                   f'rx="{_fmt(lg["radius"])}" fill="{lg["fill"]}" stroke="{lg["stroke"]}" stroke-width="1.5"/>')
        for e in lg["entries"]:
            s = e["swatch"]
            out.append(f'<rect x="{_fmt(s["x"])}" y="{_fmt(s["y"])}" width="{_fmt(s["w"])}" height="{_fmt(s["h"])}" '
                       f'rx="4" fill="{e["hex"]}"/>')
            out.append(svg_text_block(e["text"], family))
    out.append("</svg>")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# restyle 模式：保留几何/文字，只换颜色、字体、描边
# ---------------------------------------------------------------------------

COLOR_TOKEN_RE = re.compile(
    r"(?P<prefix>(?:fill|stroke|stop-color|flood-color|color|solid-color|lighting-color)\s*[:=]\s*[\"']?\s*)"
    r"(?P<val>#[0-9A-Fa-f]{3,8}|rgba?\([^)]*\))", re.I)
FONT_FAMILY_ATTR_RE = re.compile(r"(?P<prefix>font-family\s*=\s*)(?P<q>[\"'])(?P<val>.*?)(?P=q)", re.I | re.S)
FONT_FAMILY_CSS_RE = re.compile(r"(?P<prefix>font-family\s*:\s*)(?P<val>[^;\"'}]+)", re.I)
FONT_LEGACY_RE = re.compile(r"(?P<prefix>\bfont\s*=\s*)(?P<q>[\"'])(?P<val>.*?)(?P=q)", re.I | re.S)
FONT_SIZE_RE2 = re.compile(r"(?P<prefix>font-size\s*[:=]\s*)(?P<q>[\"']?)(?P<val>[0-9.]+)(?P<unit>px|pt)?(?P=q)", re.I)
STROKE_WIDTH_RE2 = re.compile(r"(?P<prefix>stroke-width\s*[:=]\s*)(?P<q>[\"']?)(?P<val>[0-9.]+)(?P<unit>px|pt)?(?P=q)", re.I)
IMAGE_TAG_RE = re.compile(r"<image\b[^>]*>", re.S | re.I)
HREF_RE = re.compile(r"((?:xlink:href|href)\s*=\s*)([\"'])(.*?)\2", re.I | re.S)
SVG_ROOT_RE = re.compile(r"<svg\b[^>]*>", re.S | re.I)


def _replace_colors(svg: str, mapping: dict):
    count = {"n": 0}

    def repl(m):
        c = normalize_color(m.group("val"))
        if c and c in mapping and mapping[c] != c:
            count["n"] += 1
            return m.group("prefix") + mapping[c]
        if c and m.group("val").lower().startswith("rgb"):
            count["n"] += 1
            return m.group("prefix") + c
        return m.group(0)

    return COLOR_TOKEN_RE.sub(repl, svg), count["n"]


def _replace_font_family(svg: str, stack: str):
    count = {"n": 0}

    def repl_attr(m):
        count["n"] += 1
        return m.group("prefix") + '"' + stack.replace('"', "'") + '"'

    def repl_css(m):
        if m.group("val").strip() == stack:
            return m.group(0)
        count["n"] += 1
        return m.group("prefix") + stack

    def repl_legacy(m):
        count["n"] += 1
        return "font-family=" + '"' + stack.replace('"', "'") + '"'

    svg = FONT_LEGACY_RE.sub(repl_legacy, svg)
    svg = FONT_FAMILY_ATTR_RE.sub(repl_attr, svg)
    svg = FONT_FAMILY_CSS_RE.sub(repl_css, svg)
    return svg, count["n"]


def _replace_numeric(svg: str, regex, mapping: dict, scale: float):
    count = {"n": 0}

    def repl(m):
        raw = m.group("val")
        try:
            old = float(raw)
        except ValueError:
            return m.group(0)
        new = None
        for k, v in mapping.items():
            try:
                if abs(float(k) - old) < 1e-6:
                    new = float(v)
                    break
            except (TypeError, ValueError):
                continue
        if new is None:
            new = old * scale
        else:
            new = new * (scale if scale != 1.0 else 1.0)
        if abs(new - old) < 1e-9:
            return m.group(0)
        count["n"] += 1
        q = m.group("q") or ""
        unit = m.group("unit") or ""
        txt = f"{new:.3f}".rstrip("0").rstrip(".")
        return f"{m.group('prefix')}{q}{txt}{unit}{q}"

    # 对 font-size / stroke-width 的 CSS 形式，需要重建（regex 已覆盖 attr 与 CSS）
    return regex.sub(repl, svg), count["n"]


def _replace_images(svg: str, figure: dict, style: dict, ctx: dict, src_path: Path):
    counts = {"embedded": 0, "remapped": 0, "kept": 0, "failed": 0}
    remap = figure.get("remap_assets") or {}
    embed = figure.get("embed_images", True)
    assets_by_id = (ctx.get("asset_map") or {}).get("assets_by_id", {})
    bases = ctx.get("bases") or []
    out_tags = []

    def repl_tag(m):
        tag = m.group(0)
        hm = HREF_RE.search(tag)
        if not hm:
            return tag
        ref = hm.group(3).strip()
        if ref.startswith("data:"):
            counts["kept"] += 1
            return tag
        base = Path(ref.split("?")[0].split("#")[0]).name
        target_uri = None
        asset_id = None
        if isinstance(remap, dict):
            for key in (ref, base, Path(base).stem):
                if key in remap:
                    aid = str(remap[key])
                    entry = assets_by_id.get(aid)
                    if entry and entry.get("status") == "ok" and entry.get("resolved_path"):
                        target_uri = asset_data_uri(entry["resolved_path"])
                        asset_id = aid
                        counts["remapped"] += 1
                    else:
                        counts["failed"] += 1
                    break
        if target_uri is None and embed:
            resolved = resolve_path(ref, [src_path.parent] + list(bases))
            if resolved and resolved.is_file():
                try:
                    target_uri = asset_data_uri(resolved)
                    counts["embedded"] += 1
                except OSError:
                    counts["failed"] += 1
        if target_uri is None:
            counts["kept"] += 1
            return tag
        new_tag = HREF_RE.sub(lambda mm: mm.group(1) + '"' + target_uri + '"', tag)
        if asset_id:
            entry = assets_by_id.get(asset_id) or {}
            if "data-asset-id" not in new_tag:
                new_tag = new_tag[:-1].rstrip()
                if new_tag.endswith("/"):
                    new_tag = new_tag[:-1].rstrip() + f' data-asset-id={quoteattr(asset_id)} data-asset-sha256={quoteattr(str(entry.get("sha256") or ""))}/>'
                else:
                    new_tag = new_tag.rstrip() + f' data-asset-id={quoteattr(asset_id)} data-asset-sha256={quoteattr(str(entry.get("sha256") or ""))}>'
        return new_tag

    svg2 = IMAGE_TAG_RE.sub(repl_tag, svg)
    return svg2, counts


def set_root_attrs(svg: str, attrs: dict) -> str:
    m = SVG_ROOT_RE.search(svg)
    if not m:
        return svg
    tag = m.group(0)
    new_tag = tag
    for k, v in attrs.items():
        pat = re.compile(r"\s" + re.escape(k) + r"\s*=\s*([\"'])(.*?)\1", re.I | re.S)
        if pat.search(new_tag):
            new_tag = pat.sub(" " + k + "=" + quoteattr(str(v)), new_tag, count=1)
        else:
            body = new_tag.rstrip()
            if body.endswith("/>"):
                body = body[:-2].rstrip() + " " + k + "=" + quoteattr(str(v)) + "/>"
            else:
                body = body[:-1].rstrip() + " " + k + "=" + quoteattr(str(v)) + ">"
            new_tag = body
    return svg[:m.start()] + new_tag + svg[m.end():]


def _viewbox(svg: str):
    m = SVG_ROOT_RE.search(svg)
    if not m:
        return None
    tag = m.group(0)
    vb = re.search(r"viewBox\s*=\s*[\"']([^\"']+)[\"']", tag)
    w = re.search(r"\bwidth\s*=\s*[\"']([^\"']+)[\"']", tag)
    h = re.search(r"\bheight\s*=\s*[\"']([^\"']+)[\"']", tag)
    return {"viewBox": vb.group(1).strip() if vb else None,
            "width": w.group(1).strip() if w else None,
            "height": h.group(1).strip() if h else None}


def svg_canvas_size(svg: str):
    """从 <svg> 根的 width/height 或 viewBox 读画布尺寸（像素）。"""
    info = _viewbox(svg)
    if not info:
        return None, None

    def first_num(v):
        if not v:
            return None
        m = re.match(r"\s*([0-9.]+)", str(v))
        return float(m.group(1)) if m else None

    w = first_num(info.get("width"))
    h = first_num(info.get("height"))
    if w and h:
        return w, h
    vb = info.get("viewBox")
    if vb:
        vals = re.findall(r"[-+]?(?:\d*\.\d+|\d+\.?)", vb)
        if len(vals) == 4:
            return float(vals[2]), float(vals[3])
    return None, None


def restyle_svg(svg: str, figure: dict, style: dict, ctx: dict, src_path: Path):
    fig_id = str(figure.get("id") or "figure")
    issues = []
    before = {
        "colors": svg_colors(svg), "font_families": svg_font_families(svg),
        "font_sizes": svg_font_sizes(svg), "stroke_widths": svg_stroke_widths(svg),
        "viewbox": _viewbox(svg),
    }
    src_texts = svg_texts(svg)
    svg2 = svg

    # 1) 颜色
    cmap = {}
    for k, v in (figure.get("color_map") or {}).items():
        old = normalize_color(k)
        if not old:
            issues.append(f"color_map 的源颜色无法解析：{k!r}")
            continue
        try:
            hexv, _role = resolve_color_role(style, v)
        except SpecError as exc:
            issues.append(f"color_map 目标无法解析：{k} → {v}（{exc}）")
            continue
        if not hexv:
            issues.append(f"color_map 目标无法解析：{k} → {v}")
            continue
        cmap[old] = hexv
    if figure.get("map_neutrals", True):
        palette = style["palette"]
        for c in svg_colors(svg2):
            if c in cmap or c == "#ffffff":
                continue
            r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
            if r == g == b:
                lum = r / 255.0
                if lum < 0.30:
                    target = palette["ink"]
                elif lum < 0.62:
                    target = palette["muted"]
                elif lum < 0.88:
                    target = palette["border"]
                else:
                    target = palette["surface"]
                cmap[c] = normalize_color(target)
    svg2, n_colors = _replace_colors(svg2, cmap)
    if figure.get("snap_colors"):
        allowed = allowed_colors(style)
        cand = sorted(allowed - {"#ffffff"})
        snap = {}
        for c in svg_colors(svg2):
            if c not in allowed:
                snap[c] = _nearest(c, cand)
        if snap:
            svg2, n2 = _replace_colors(svg2, snap)
            n_colors += n2
            issues.append(f"snap_colors 把 {len(snap)} 个调色板外颜色吸附到最近的角色色")
    else:
        leftover = [c for c in svg_colors(svg2) if c not in allowed_colors(style)]
        if leftover:
            issues.append("仍有调色板外颜色：" + ", ".join(leftover[:8]) +
                          "（写入 color_map 或设置 snap_colors: true）")

    # 2) 字体
    n_fonts = 0
    if figure.get("restyle_fonts", True):
        stack = style["typography"]["font_family"]
        svg2, n_fonts = _replace_font_family(svg2, stack)
        svg2 = set_root_attrs(svg2, {"font-family": stack})

    # 3) 字号 / 描边
    n_sizes = 0
    size_map = figure.get("size_map") or {}
    fscale = float(_num(figure.get("font_scale"), 1.0) or 1.0)
    if size_map or fscale != 1.0:
        svg2, n_sizes = _replace_numeric(svg2, FONT_SIZE_RE2, size_map, fscale)
    n_strokes = 0
    stroke_map = figure.get("stroke_map") or {}
    sscale = float(_num(figure.get("stroke_scale"), 1.0) or 1.0)
    if stroke_map or sscale != 1.0:
        svg2, n_strokes = _replace_numeric(svg2, STROKE_WIDTH_RE2, stroke_map, sscale)

    # 4) 图片
    svg2, img_counts = _replace_images(svg2, figure, style, ctx, src_path)

    # 5) 根属性
    svg2 = set_root_attrs(svg2, {
        "data-skill": f"{SKILL_NAME}/{VERSION}",
        "data-series-id": str(ctx.get("series_id") or ""),
        "data-figure-id": fig_id,
        "data-style-lock": style.get("style_lock_sha256") or "",
    })

    after_texts = svg_texts(svg2)
    texts_equal = Counter(src_texts) == Counter(after_texts)
    if not texts_equal:
        issues.append("换肤后文本内容或数量发生变化（必须在 restyle 中保持全部 <text> 文本）")
    after = {
        "colors": svg_colors(svg2), "font_families": svg_font_families(svg2),
        "font_sizes": svg_font_sizes(svg2), "stroke_widths": svg_stroke_widths(svg2),
        "viewbox": _viewbox(svg2),
    }
    if before["viewbox"] != after["viewbox"]:
        issues.append("换肤改变了 width/height/viewBox（几何画布必须保持不变）")
    return svg2, {
        "source_svg": str(figure.get("source_svg")),
        "source_sha256": sha256_file(src_path),
        "colors_before": before["colors"], "colors_after": after["colors"],
        "fonts_before": before["font_families"], "fonts_after": after["font_families"],
        "font_sizes_before": before["font_sizes"], "font_sizes_after": after["font_sizes"],
        "stroke_widths_before": before["stroke_widths"], "stroke_widths_after": after["stroke_widths"],
        "viewbox_before": before["viewbox"], "viewbox_after": after["viewbox"],
        "texts_equal": texts_equal, "texts_before": len(src_texts), "texts_after": len(after_texts),
        "color_map_applied": cmap,
        "modified": {"color_tokens": n_colors, "font_family_tokens": n_fonts,
                     "font_size_tokens": n_sizes, "stroke_width_tokens": n_strokes,
                     "images_embedded": img_counts["embedded"], "images_remapped": img_counts["remapped"],
                     "images_kept": img_counts["kept"], "images_failed": img_counts["failed"]},
        "issues": list(issues),
    }


def _nearest(color: str, candidates):
    def dist(a, b):
        ra, ga, ba = (int(a[i:i + 2], 16) for i in (1, 3, 5))
        rb, gb, bb = (int(b[i:i + 2], 16) for i in (1, 3, 5))
        return (ra - rb) ** 2 * 3 + (ga - gb) ** 2 * 4 + (ba - bb) ** 2 * 2
    return min(candidates, key=lambda c: dist(color, c))


# ---------------------------------------------------------------------------
# 生成提示词（给平台的生图模型）
# ---------------------------------------------------------------------------

def _negative_list() -> list:
    return [
        "不得改动物体名称、数量、顺序、单位、上下标、数值或坐标轴含义",
        "不得新增或删除对象、不得改变连线方向与标签",
        "不得使用锁定调色板之外的任何颜色；不得替换字体族",
        "不得添加水印、签名、装饰性边框、渐变、3D 材质、照片级纹理",
        "不得把文字改写成另一种语言（除非案例明确要求）",
        "不得裁掉画布边缘、标题、图注或图例",
    ]


def reference_files(figure: dict, ctx: dict) -> list:
    stem = figure_stem(figure)
    fig_dir = ctx.get("figure_dir", "figures")
    return [f"{fig_dir}/{stem}.svg", "style.json", "asset_map.json", "prompts/series_style_brief.md"]


def build_prompt(figure: dict, info: dict, style: dict, ctx: dict):
    fig_id = str(figure.get("id") or "figure")
    mode = info.get("mode", "build")
    stem = figure_stem(figure)
    fig_dir = ctx.get("figure_dir", "figures")
    palette = style["palette"]
    sizes = style["typography"]["sizes"]
    strokes = style["strokes"]
    categorical = style.get("categorical", [])
    lines = []
    add = lines.append
    add(f"# 系列图生图提示：{fig_id}")
    add("")
    add("> 由 series-figure-style-lock Skill 生成。把下列内容连同 `style.json`、`asset_map.json` 交给生图模型；"
        f"以可编辑矢量基准 `{fig_dir}/{stem}.svg` 为准，位图只作预览。")
    add("")
    add("## 角色与目标")
    add("你是科研系列图的绘制助手。保持已有科学内容逐字不变，只按锁定的视觉规则生成/修改这一张图，"
        "使它和同系列其它图的画法、图标、配色、字体完全一致。")
    add("")
    add("## 画布")
    cv = info.get("canvas") or {}
    add(f"- 尺寸：{cv.get('width')} × {cv.get('height')} px；背景 {palette.get('background')}；四周留白 {style['spacing'].get('margin')} px。")
    add(f"- 图稿模式：{ {'build': '按对象/关系绘制示意图', 'restyle': '在已有 SVG 上换肤（不改几何与文字）', 'image': '原图原样嵌入统一外框与标题'}.get(mode, mode) }")
    add("")
    add("## 锁定样式（不可偏离）")
    add("- 调色板（角色 → 颜色）：" + "；".join(f"{k} {v}" for k, v in palette.items()))
    add(f"- 对象颜色角色顺序：{'、'.join(categorical)}（同一对象在所有图中使用同一角色）")
    add(f"- 字体族：{style['typography']['font_family']}")
    add("- 字号：" + " / ".join(f"{k} {v}" for k, v in sizes.items()))
    add(f"- 描边：对象 {strokes.get('default')} px，关系 {strokes.get('relation')} px，箭头高 {strokes.get('arrow_head')} px，圆角 {strokes.get('corner_radius')} px")
    add("- 画法规则：")
    for r in style.get("rules", []):
        add(f"  - {r}")
    add("")
    if mode == "restyle":
        add("## 编辑指令（换肤，不改内容）")
        add(f"- 底稿：`{figure.get('source_svg')}`；只把颜色映射到锁定调色板、字体替换为锁定字体族、按需统一描边宽度。")
        add("- 必须保留：全部 `<text>` 文案与数量、所有图形几何、节点数量、连线方向、`width/height/viewBox`。")
        if figure.get("color_map"):
            add("- 颜色映射：" + "；".join(f"{k} → {v}" for k, v in figure["color_map"].items()))
        rinfo = info.get("restyle") or {}
        if rinfo.get("colors_after"):
            add("- 改后颜色：" + "、".join(rinfo["colors_after"]))
        add("- 禁止：移动/增删节点、改字、改变画布尺寸。")
        add("")
    elif mode == "image":
        add("## 原图约束")
        add(f"- 原图：`{figure.get('source_image')}`（sha256 {info.get('image', {}).get('sha256', '')[:16]}…）；像素内容保持不变，不得重绘或裁剪。")
        add("- 只允许统一：背景、外框（白底 + 1.5 px 边框 + 圆角）、标题/副标题/图注的字体与位置。")
        add("")
    else:
        add("## 本图内容（逐字保留）")
        add(f"- 标题：{figure.get('title') or '（无）'}")
        if figure.get("subtitle"):
            add(f"- 副标题：{figure['subtitle']}")
        add(f"- 对象（{len(info.get('objects', []))} 个）：")
        add("")
        add("| id | 标签（逐字） | 类型 | 素材 | 颜色角色 |")
        add("|---|---|---|---|---|")
        for o in info.get("objects", []):
            add(f"| {o.get('id')} | {o.get('label') or ''} | {o.get('kind')} | {o.get('asset') or '-'} | {o.get('color_role') or '-'} |")
        add("")
        if info.get("relations"):
            add(f"- 关系（{len(info['relations'])} 条）：")
            for r in info["relations"]:
                add(f"  - {r.get('from')} → {r.get('to')}：标签「{r.get('label') or '（无）'}」（{r.get('style')}）")
            add("")
        if info.get("assets_used"):
            add("- 必须使用的素材（不得替换成相似图标）：")
            by_id = (ctx.get("asset_map") or {}).get("assets_by_id", {})
            for a in info["assets_used"]:
                e = by_id.get(a["asset_id"], {})
                add(f"  - {a['asset_id']}（{e.get('object') or '对象'}）：文件 `{e.get('file')}`，共 {a['count']} 处，sha256 {str(e.get('sha256') or '')[:16]}…")
            add("")
        if figure.get("groups"):
            add("- 分组：" + "；".join(f"{g.get('label') or g.get('id')} = {', '.join(map(str, g.get('members') or []))}" for g in figure["groups"]))
        if figure.get("legend"):
            add("- 图例：" + "；".join(f"{it.get('label')}（{it.get('color')}）" for it in figure["legend"] if isinstance(it, dict)))
        if figure.get("annotations"):
            add("- 注释：" + "；".join((a if isinstance(a, str) else str(a.get("text"))) for a in figure["annotations"]))
        add("")
    req = info.get("required_labels") or []
    add("## 必须保留的文字（逐字、不得翻译或改写）")
    if req:
        for lab in req:
            add(f"- {lab}")
    else:
        add("- （本图无强制文字标签，但仍需保留参考文件中的全部文字）")
    add("")
    add("## 必须保留的约束")
    for p in info.get("preserve") or []:
        add(f"- {p}")
    add("")
    add("## 禁止")
    for n in _negative_list():
        add(f"- {n}")
    add("")
    add("## 参考文件")
    for rf in reference_files(figure, ctx):
        add(f"- `{rf}`")
    add(f"- 生图提示文件：`prompts/{stem}.prompt.md`；本图内容清单：`figure_manifest.json`")
    add("")
    add("## 交付要求")
    add(f"- 输出可编辑 SVG 到 `{fig_dir}/{stem}.svg`（样式属性齐全、文字为真实文本）；如需位图预览另存 `{fig_dir}/{stem}.png`。")
    add("- 生成后对照 `style.json` 的调色板、字体与描边逐项核对；不得声称未做过的检查。")
    md = "\n".join(lines) + "\n"
    struct = {
        "figure_id": fig_id, "mode": mode, "stem": stem,
        "file": f"prompts/{stem}.prompt.md",
        "required_labels": req, "palette_hex": [v for v in palette.values()],
        "reference_files": reference_files(figure, ctx),
        "negative": _negative_list(), "positive": md,
        "style_lock_sha256": style.get("style_lock_sha256"),
    }
    return md, struct


def build_series_style_brief(style: dict, spec: dict, ctx: dict) -> str:
    series = spec.get("series") or {}
    lines = [
        "# 系列图样式基准（style brief）",
        "",
        f"- series_id：{series.get('id') or '(未命名)'}",
        f"- 标题：{series.get('title') or ''}",
        f"- style_lock_sha256：{style.get('style_lock_sha256')}",
        f"- 样式版本：{style.get('version')}",
        "",
        "## 调色板（角色 → 颜色）",
    ]
    for k, v in style["palette"].items():
        lines.append(f"- {k}: {v}")
    lines += ["", "## 字体与字号", f"- 字体族：{style['typography']['font_family']}",
              "- 字号：" + " / ".join(f"{k} {v}" for k, v in style["typography"]["sizes"].items()),
              "", "## 线条与圆角",
              f"- {json.dumps(style['strokes'], ensure_ascii=False)}",
              "", "## 规则"]
    for r in style.get("rules", []):
        lines.append(f"- {r}")
    lines += ["", "## 复用方式",
              "- 新增或替换图稿：`python /skills/weekly-skill/scripts/update_series.py --out /app/output --figure new_figure.json --replace <图id>`",
              "- 样式锁定后不允许单图改色/改字体；确需改样式用 `render_series.py --new-style` 生成新版本并重渲染全部图稿。", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 预览 PNG（Pillow 直绘；无 Pillow 时抛 PreviewUnavailable）
# ---------------------------------------------------------------------------

def _sample_polyline(rel: dict, steps: int = 24):
    g = rel["geom"]
    s, c, e = g["start"], g["control"], g["end"]
    if g.get("quadratic"):
        pts = []
        for i in range(steps + 1):
            t = i / steps
            pts.append(((1 - t) ** 2 * s[0] + 2 * (1 - t) * t * c[0] + t * t * e[0],
                        (1 - t) ** 2 * s[1] + 2 * (1 - t) * t * c[1] + t * t * e[1]))
        return pts
    return [tuple(s), tuple(e)]


def _dash_polyline(points, dash=8.0, gap=6.0):
    out, cur, on, remain = [], [points[0]], True, dash
    for (x0, y0), (x1, y1) in zip(points[:-1], points[1:]):
        seg = math.hypot(x1 - x0, y1 - y0)
        if seg < 1e-9:
            continue
        pos = 0.0
        while pos < seg:
            step = min(remain, seg - pos)
            nx = x0 + (x1 - x0) * (pos + step) / seg
            ny = y0 + (y1 - y0) * (pos + step) / seg
            if on:
                cur.append((nx, ny))
            pos += step
            remain -= step
            if remain <= 1e-9:
                if on:
                    out.append(cur)
                    cur = [(nx, ny)]
                on = not on
                remain = dash if on else gap
    if on and len(cur) > 1:
        out.append(cur)
    return out


def _arrow_head(tip, direction, head, ratio=0.42):
    dx, dy = direction
    n = math.hypot(dx, dy) or 1.0
    ux, uy = dx / n, dy / n
    bx, by = tip[0] - ux * head, tip[1] - uy * head
    px, py = -uy, ux
    half = head * ratio
    return [tuple(tip), (bx + px * half, by + py * half), (bx - px * half, by - py * half)]


def render_png_pillow(model: dict, style: dict, out_path, scale: float = 2.0):
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception as exc:  # noqa: BLE001
        raise PreviewUnavailable(f"未安装 Pillow（{exc}）")
    W, H = model["canvas"]["width"], model["canvas"]["height"]
    S = float(scale)
    fonts = find_fonts()
    cache = {}
    approx = []

    tofu_cache = {}

    def _get_font(path, size_px):
        key = (path, max(6, int(round(size_px))))
        if key not in cache:
            cache[key] = ImageFont.truetype(path, key[1])
        return cache[key]

    def _glyph_sig(font, ch):
        try:
            return (round(font.getlength(ch), 2), bytes(font.getmask(ch)))
        except Exception:
            return None

    def _tofu_sig(font):
        key = id(font)
        if key not in tofu_cache:
            tofu_cache[key] = _glyph_sig(font, "\uffff")
        return tofu_cache[key]

    def font_for_char(ch, size_px, weight):
        bold = bool(weight and weight >= 600)
        if ord(ch) > 0x2E7F:
            order = [fonts.get("cjk_bold") if bold else None, fonts.get("cjk"),
                     fonts.get("latin_bold") if bold else None, fonts.get("latin"),
                     fonts.get("symbol")]
        else:
            order = [fonts.get("latin_bold") if bold else None, fonts.get("latin"),
                     fonts.get("symbol"), fonts.get("cjk_bold") if bold else None, fonts.get("cjk")]
        order = [p for p in order if p]
        if not order:
            raise PreviewUnavailable("本机没有可用字体文件")
        chosen = _get_font(order[0], size_px)
        if len(order) > 1 and _glyph_sig(chosen, ch) == _tofu_sig(chosen):
            for path in order[1:]:
                cand = _get_font(path, size_px)
                if _glyph_sig(cand, ch) != _tofu_sig(cand):
                    return cand
        return chosen

    def rgba(color, opacity=1.0):
        c = normalize_color(color) or "#000000"
        return (int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16), int(round(255 * opacity)))

    img = Image.new("RGB", (max(1, int(round(W * S))), max(1, int(round(H * S)))), rgba(model["background"])[:3])
    draw = ImageDraw.Draw(img, "RGBA")

    def P(v):
        return v * S

    def text_block_pillow(blk):
        if not blk or not blk.get("lines"):
            return
        size_px = max(6, int(round(blk["size"] * S)))
        for line, base in zip(blk["lines"], blk["baselines"]):
            if not line:
                continue
            pairs = []
            for ch in line:
                f = font_for_char(ch, size_px, blk["weight"])
                pairs.append((ch, f))
            total = sum(f.getlength(ch) for ch, f in pairs)
            if blk["anchor"] == "middle":
                cx = P(blk["x"]) - total / 2.0
            elif blk["anchor"] == "end":
                cx = P(blk["x"]) - total
            else:
                cx = P(blk["x"])
            for ch, f in pairs:
                if not ch.isspace():
                    draw.text((cx, P(base)), ch, font=f, fill=rgba(blk["fill"]), anchor="ls")
                cx += f.getlength(ch)

    # 组
    for g in model["groups"]:
        draw.rounded_rectangle([P(g["x"]), P(g["y"]), P(g["x"] + g["w"]), P(g["y"] + g["h"])],
                               radius=P(g["radius"]), fill=rgba(g["fill"]), outline=rgba(g["stroke"]),
                               width=max(1, int(round(1.5 * S))))
        text_block_pillow(g.get("label"))

    # 关系
    for rel in model["relations"]:
        pts = _sample_polyline(rel)
        wpx = max(1, int(round(rel["width"] * S)))
        if rel.get("dash"):
            dash, gap = (2.0, 6.0) if rel["dash"].startswith("2") else (8.0, 6.0)
            for seg in _dash_polyline(pts, dash, gap):
                if len(seg) > 1:
                    draw.line([(P(x), P(y)) for x, y in seg], fill=rgba(rel["color"]), width=wpx, joint="curve")
        else:
            draw.line([(P(x), P(y)) for x, y in pts], fill=rgba(rel["color"]), width=wpx, joint="curve")
        head = float(rel.get("arrow_head", 11))
        if rel.get("marker_end"):
            tip = pts[-1]
            prev = pts[-2] if len(pts) > 1 else pts[0]
            draw.polygon([(P(x), P(y)) for x, y in _arrow_head(tip, (tip[0] - prev[0], tip[1] - prev[1]), head)],
                         fill=rgba(rel["color"]))
        if rel.get("marker_start"):
            tip = pts[0]
            nxt = pts[1] if len(pts) > 1 else pts[-1]
            draw.polygon([(P(x), P(y)) for x, y in _arrow_head(tip, (tip[0] - nxt[0], tip[1] - nxt[1]), head)],
                         fill=rgba(rel["color"]))

    # 对象
    node_rule = style["objects"]["node"]
    for obj in model["objects"]:
        if obj["kind"] == "text":
            text_block_pillow(obj.get("label_block"))
            text_block_pillow(obj.get("sub_block"))
            continue
        if obj["kind"] == "asset":
            x0, y0 = obj["cx"] - obj["w"] / 2, obj["cy"] - obj["h"] / 2
            r = float(style["objects"]["asset"].get("tile_radius", 14))
            sw = max(1, int(round(float(style["objects"]["asset"].get("frame_stroke_width", 1.5)) * S)))
            draw.rounded_rectangle([P(x0), P(y0), P(x0 + obj["w"]), P(y0 + obj["h"])], radius=P(r),
                                   fill=(255, 255, 255, 255),
                                   outline=rgba(style["palette"].get(style["objects"]["asset"].get("frame_stroke", "border"), "#E2E8F0")),
                                   width=sw)
            entry = obj.get("asset_entry") or {}
            drawn = False
            kind = entry.get("kind")
            if entry.get("status") == "ok" and entry.get("resolved_path"):
                pad = float(style["objects"]["asset"].get("padding", 14))
                aw, ah = max(1.0, obj["w"] - 2 * pad), max(1.0, obj["h"] - 2 * pad)
                iw, ih = float(entry.get("width") or 100), float(entry.get("height") or 100)
                sc = min(aw / iw, ah / ih)
                dw, dh = iw * sc, ih * sc
                px0 = int(round(P(obj["cx"] - dw / 2)))
                py0 = int(round(P(obj["cy"] - dh / 2)))
                if kind in ("png", "jpeg", "webp", "gif", "bmp"):
                    try:
                        with Image.open(entry["resolved_path"]) as im:
                            im = im.convert("RGBA")
                            im2 = im.resize((max(1, int(round(dw * S))), max(1, int(round(dh * S)))), Image.LANCZOS)
                            img.paste(im2, (px0, py0), im2)
                            drawn = True
                    except Exception:
                        drawn = False
                elif kind == "svg":
                    try:
                        from svg_raster import rasterize_svg_file
                        icon = rasterize_svg_file(entry["resolved_path"], max(1, int(round(dw * S))),
                                                  max(1, int(round(dh * S))), supersample=2, fonts=fonts)
                        img.paste(icon, (px0, py0), icon)
                        drawn = True
                    except Exception as exc:  # noqa: BLE001
                        drawn = False
                        approx.append(f"素材 {obj.get('asset')}（svg）栅格化失败，预览用占位块：{exc}")
                if not drawn:
                    bx0, by0 = P(x0 + pad), P(y0 + pad)
                    bx1, by1 = P(x0 + obj["w"] - pad), P(y0 + obj["h"] - pad)
                    draw.rounded_rectangle([bx0, by0, bx1, by1], radius=P(6), fill=(241, 245, 249, 255),
                                           outline=(203, 213, 225, 255), width=max(1, int(round(S))))
                    mx, my = (bx0 + bx1) / 2, (by0 + by1) / 2
                    bw, bh = (bx1 - bx0), (by1 - by0)
                    draw.polygon([(mx - bw * 0.28, my + bh * 0.22), (mx - bw * 0.04, my - bh * 0.18),
                                  (mx + bw * 0.14, my + bh * 0.06), (mx + bw * 0.28, my - bh * 0.06),
                                  (mx + bw * 0.30, my + bh * 0.22)], fill=(148, 163, 184, 255))
                    if not any("栅格化失败" in a for a in approx):
                        approx.append(f"素材 {obj.get('asset')}（{kind}）在 PNG 预览中为占位图形")
            text_block_pillow(obj.get("label_block"))
            text_block_pillow(obj.get("sub_block"))
            continue
        color = obj["color_hex"]
        sw = max(1, int(round(float(node_rule.get("stroke_width", 2.0)) * S)))
        fill_mode = obj["fill"]
        if fill_mode == "solid":
            fill, opacity = color, 1.0
        elif fill_mode == "outline":
            fill, opacity = "#FFFFFF", 1.0
        elif fill_mode == "none":
            fill, opacity = None, 0.0
        else:
            fill, opacity = blend("#FFFFFF", color, float(node_rule.get("tint_opacity", 0.10))), 1.0
        x0, y0 = obj["cx"] - obj["w"] / 2, obj["cy"] - obj["h"] / 2
        box = [P(x0), P(y0), P(x0 + obj["w"]), P(y0 + obj["h"])]
        if obj["shape"] in ("circle", "ellipse"):
            if fill is not None:
                draw.ellipse(box, fill=rgba(fill, opacity), outline=rgba(color), width=sw)
            else:
                draw.ellipse(box, outline=rgba(color), width=sw)
        elif obj["shape"] in ("hexagon", "diamond"):
            if obj["shape"] == "hexagon":
                pts = [(obj["cx"] + obj["w"] / 2 * math.cos(math.radians(60 * k)),
                        obj["cy"] + obj["h"] / 2 * math.sin(math.radians(60 * k))) for k in range(6)]
            else:
                pts = [(obj["cx"], obj["cy"] - obj["h"] / 2), (obj["cx"] + obj["w"] / 2, obj["cy"]),
                       (obj["cx"], obj["cy"] + obj["h"] / 2), (obj["cx"] - obj["w"] / 2, obj["cy"])]
            if fill is not None:
                draw.polygon([(P(x), P(y)) for x, y in pts], fill=rgba(fill, opacity),
                             outline=rgba(color), width=sw)
            else:
                draw.polygon([(P(x), P(y)) for x, y in pts], outline=rgba(color), width=sw)
        else:
            r = float(style["strokes"].get("corner_radius", 18))
            if obj["shape"] == "pill":
                r = min(obj["w"], obj["h"]) / 2
            if fill is not None:
                draw.rounded_rectangle(box, radius=P(r), fill=rgba(fill, opacity), outline=rgba(color), width=sw)
            else:
                draw.rounded_rectangle(box, radius=P(r), outline=rgba(color), width=sw)
        text_block_pillow(obj.get("label_block"))
        text_block_pillow(obj.get("sub_block"))

    # 关系标签
    for rel in model["relations"]:
        if rel.get("label_bg"):
            bg = rel["label_bg"]
            draw.rounded_rectangle([P(bg["x"]), P(bg["y"]), P(bg["x"] + bg["w"]), P(bg["y"] + bg["h"])],
                                   radius=P(bg["r"]), fill=rgba(bg["fill"], bg.get("opacity", 0.94)))
        text_block_pillow(rel.get("label_block"))

    for ann in model["annotations"]:
        text_block_pillow(ann)

    # 图像模式：外框 + 原图
    if model.get("frame") and model.get("image"):
        fr, im = model["frame"], model["image"]
        tw, th = max(1, int(round(fr["w"] * S))), max(1, int(round(fr["h"] * S)))
        if im["kind"] in ("png", "jpeg", "webp", "gif", "bmp"):
            try:
                with Image.open(im["path"]) as src_img:
                    src_img = src_img.convert("RGBA")
                    src_img = src_img.resize((tw, th), Image.LANCZOS)
                    img.paste(src_img, (int(round(P(fr["x"]))), int(round(P(fr["y"])))), src_img)
            except Exception:
                approx.append("原图在 PNG 预览中未能嵌入")
        elif im["kind"] == "svg":
            try:
                from svg_raster import rasterize_svg_file
                vector = rasterize_svg_file(im["path"], tw, th, supersample=2, fonts=fonts)
                img.paste(vector, (int(round(P(fr["x"]))), int(round(P(fr["y"])))), vector)
            except Exception as exc:  # noqa: BLE001
                draw.rounded_rectangle([P(fr["x"]), P(fr["y"]), P(fr["x"] + fr["w"]), P(fr["y"] + fr["h"])],
                                       radius=P(fr["radius"]), fill=(241, 245, 249, 255),
                                       outline=rgba(fr["stroke"]), width=max(1, int(round(fr["stroke_width"] * S))))
                approx.append(f"image 模式：SVG 原图栅格化失败，预览用占位块：{exc}")
        else:
            approx.append(f"image 模式：原图格式 {im['kind']} 在 PNG 预览中未嵌入")
        draw.rounded_rectangle([P(fr["x"]), P(fr["y"]), P(fr["x"] + fr["w"]), P(fr["y"] + fr["h"])],
                               radius=P(fr["radius"]), outline=rgba(fr["stroke"]),
                               width=max(1, int(round(fr["stroke_width"] * S))))

    if model.get("accent"):
        a = model["accent"]
        draw.rounded_rectangle([P(a["x"]), P(a["y"]), P(a["x"] + a["w"]), P(a["y"] + a["h"])],
                               radius=P(a["w"] / 2), fill=rgba(a["fill"]))
    if model.get("panel"):
        p = model["panel"]
        draw.rounded_rectangle([P(p["x"]), P(p["y"]), P(p["x"] + p["w"]), P(p["y"] + p["h"])],
                               radius=P(p["r"]), fill=rgba(p["fill"]))
        text_block_pillow(p["label"])
    for blk in (model.get("title"), model.get("subtitle"), model.get("caption")):
        text_block_pillow(blk)
    if model.get("legend"):
        lg = model["legend"]
        draw.rounded_rectangle([P(lg["x"]), P(lg["y"]), P(lg["x"] + lg["w"]), P(lg["y"] + lg["h"])],
                               radius=P(lg["radius"]), fill=rgba(lg["fill"]), outline=rgba(lg["stroke"]),
                               width=max(1, int(round(1.5 * S))))
        for e in lg["entries"]:
            s = e["swatch"]
            draw.rounded_rectangle([P(s["x"]), P(s["y"]), P(s["x"] + s["w"]), P(s["y"] + s["h"])],
                                   radius=P(4), fill=rgba(e["hex"]))
            text_block_pillow(e["text"])

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG", optimize=True)
    return {"method": "pillow-direct", "width": img.width, "height": img.height,
            "scale": S, "approximations": approx}


# ---------------------------------------------------------------------------
# 单个图稿渲染入口
# ---------------------------------------------------------------------------

def _required_labels(figure: dict, mode: str, texts: list) -> list:
    explicit = figure.get("required_labels")
    if isinstance(explicit, list) and explicit:
        return [str(x) for x in explicit if str(x).strip()]
    out = []
    if mode == "build":
        for o in figure.get("objects") or []:
            if isinstance(o, dict) and object_label(o):
                out.append(object_label(o))
        for r in figure.get("relations") or []:
            if isinstance(r, dict) and r.get("label"):
                out.append(str(r["label"]))
    elif mode == "restyle":
        out = [t for t in texts if t.strip()]
    if not out:
        t = figure.get("title")
        if t:
            out = [str(t)]
    dedup = []
    for x in out:
        if x not in dedup:
            dedup.append(x)
    return dedup


def _preserve_list(figure: dict, mode: str, info: dict) -> list:
    user = [str(x) for x in (figure.get("preserve") or []) if str(x).strip()]
    if mode == "build":
        auto = [
            f"对象数量 {len(info.get('objects', []))} 个：名称、顺序与数量必须与输入一致",
            f"关系数量 {len(info.get('relations', []))} 条：箭头方向、线型与标签不得改变",
        ]
    elif mode == "restyle":
        auto = ["保留原图全部图形几何、节点数量、布局、连线方向与全部文字（不做增删）",
                "只把颜色、字体、描边对齐到锁定样式", "width / height / viewBox 保持不变"]
    else:
        auto = ["原图像素内容保持不变（不重绘、不裁剪）", "仅统一外框、背景、标题与图注排版"]
    return auto + user


def render_figure(figure: dict, ctx: dict) -> dict:
    """渲染一张图，返回 {svg, info, prompt, prompt_struct, model}。"""
    style = ctx["style"]
    fig_id = str(figure.get("id") or "figure")
    mode = figure_mode(figure)
    model = None
    restyle_info = None
    image_info = None
    if mode == "build":
        model = layout_build(figure, ctx)
        svg = svg_from_build(model, style, ctx, figure)
        issues = list(model["issues"])
        canvas = model["canvas"]
        assets_used = model["assets_used"]
        objects_info = [{"id": o["id"], "label": o["label"], "kind": o["kind"],
                         "asset": o.get("asset"), "color_role": o.get("color_role")} for o in model["objects"]]
        relations_info = [{"from": r["from"], "to": r["to"], "label": r["label"], "style": r["style"]}
                          for r in model["relations"]]
        approximations = list(model.get("preview_approximations") or [])
    elif mode == "restyle":
        src = resolve_path(figure.get("source_svg"), ctx.get("bases") or [])
        if src is None or not src.is_file():
            raise SpecError(f"图 {fig_id} 的 source_svg 不存在：{figure.get('source_svg')}")
        try:
            raw = src.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise SpecError(f"图 {fig_id} 的 source_svg 不是 UTF-8 文本：{exc}")
        svg, restyle_info = restyle_svg(raw, figure, style, ctx, src)
        issues = list(restyle_info.get("issues") or [])
        canvas = {"width": None, "height": None}
        assets_used = []
        objects_info = []
        relations_info = []
        approximations = []
        image_info = None
    else:
        model = layout_image(figure, ctx)
        svg = svg_from_image(model, style, ctx, figure)
        issues = list(model["issues"])
        canvas = model["canvas"]
        assets_used = []
        objects_info = []
        relations_info = []
        approximations = list(model.get("preview_approximations") or [])
        image_info = {"source": model["image"]["source"], "source_sha256": model["image"]["sha256"],
                      "kind": model["image"]["kind"], "width": model["image"]["iw"],
                      "height": model["image"]["ih"], "embedded": True}
    texts = svg_texts(svg)
    info = {
        "mode": mode, "title": figure.get("title"), "subtitle": figure.get("subtitle"),
        "caption": figure.get("caption"), "canvas": canvas,
        "objects": objects_info, "relations": relations_info,
        "assets_used": assets_used, "restyle": restyle_info, "image": image_info,
        "issues": issues, "preview_approximations": approximations, "texts": texts,
    }
    info["required_labels"] = _required_labels(figure, mode, texts)
    info["preserve"] = _preserve_list(figure, mode, info)
    prompt_md, prompt_struct = build_prompt(figure, info, style, ctx)
    return {"svg": svg, "info": info, "prompt": prompt_md, "prompt_struct": prompt_struct, "model": model}


# ---------------------------------------------------------------------------
# self-test
# ---------------------------------------------------------------------------

def _self_test() -> int:
    checks = []

    def ok(cond, label):
        checks.append(bool(cond))
        if not cond:
            print(f"  FAIL: {label}")

    style = default_style()
    tmp = tempfile.TemporaryDirectory()
    td = Path(tmp.name)
    (td / "assets").mkdir()
    (td / "assets" / "icon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">'
        '<rect x="2" y="2" width="36" height="36" rx="8" fill="#2563eb"/></svg>', encoding="utf-8")
    (td / "src.svg").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300" viewBox="0 0 400 300" font-family="Times New Roman">'
        '<rect x="20" y="20" width="120" height="60" fill="#ff0000" stroke="#000000" stroke-width="1.5"/>'
        '<text x="40" y="120" font-size="14" fill="#333333">Node A</text>'
        '<text x="200" y="120" font-size="12" fill="#00aa00">Node B</text>'
        '<image x="220" y="200" width="40" height="40" href="assets/icon.svg"/></svg>', encoding="utf-8")

    from series_core import build_asset_map
    spec = {
        "case_id": "selftest-render",
        "series": {"id": "s-test", "title": "自检系列"},
        "assets": [{"id": "icon-a", "file": "assets/icon.svg", "object": "颗粒", "required_count": 2}],
        "figures": [
            {"id": "fig1", "title": "图 1 流程", "caption": "自检用示例图注",
             "objects": [
                 {"id": "o1", "label": "正极颗粒", "kind": "asset", "asset": "icon-a"},
                 {"id": "o2", "label": "负极颗粒", "kind": "node"},
                 {"id": "o3", "label": "电解液", "kind": "node", "color": "secondary"},
             ],
             "relations": [{"from": "o1", "to": "o2", "label": "电子传输"},
                           {"from": "o2", "to": "o3", "label": "离子迁移", "style": "dashed", "curve": 0.2}],
             "legend": [{"color": "primary", "label": "正极"}, {"color": "secondary", "label": "电解液"}]},
            {"id": "fig2", "mode": "restyle", "source_svg": "src.svg",
             "color_map": {"#ff0000": "primary", "#00aa00": "secondary"},
             "title": "图 2 换肤"},
            {"id": "fig3", "mode": "image", "source_image": "src.svg", "title": "图 3 原图"},
        ],
        "style_requirements": {"palette": ["#2563EB", "#0D9488"], "stroke_width": 2},
    }
    am, errs, _ = build_asset_map(spec, td, [td], None)
    ok(not errs, "asset map for render self-test")
    am["assets_by_id"] = {a["id"]: a for a in am["assets"]}
    spec["figures"][0]["objects"][0]["asset"] = "icon-a"
    style["object_roles"] = {}
    notes = assign_object_roles(spec, style)
    ok(any("自动分配" in n for n in notes), "assign roles")
    ctx = {"style": style, "asset_map": am, "series_id": "s-test", "object_roles": style["object_roles"],
           "bases": [td], "figure_dir": "figures"}
    ok(validate_spec(spec) == [], "validate spec")

    r1 = render_figure(spec["figures"][0], ctx)
    svg1 = r1["svg"]
    ok(svg1.startswith("<svg"), "build svg starts")
    ok('data-style-lock="' + style["style_lock_sha256"] + '"' in svg1, "build svg style lock attr")
    ok("正极颗粒" in svg1 and "电子传输" in svg1, "build labels present")
    ok("data:image/svg+xml;base64," in svg1, "asset embedded")
    ok(svg1.count("data-role=\"asset-image\"") == 1, "asset count 1")
    ok("Node" not in svg1, "no foreign text")
    aud = audit_svg_style(svg1, style)
    ok(aud["font_family_uniform"], "build font uniform")
    ok(aud["palette_ok"], "build palette ok")
    ok(aud["font_sizes_in_tokens"], "build sizes in tokens")
    ok(r1["info"]["assets_used"] == [{"asset_id": "icon-a", "count": 1}], "assets used counted")
    ok(all(x in r1["prompt"] for x in r1["info"]["required_labels"]), "prompt has required labels")
    ok(style["palette"]["primary"] in r1["prompt"], "prompt has palette hex")
    ok(svg_texts(svg1) and all(t in r1["info"]["texts"] for t in r1["info"]["texts"]), "texts extracted")

    r2 = render_figure(spec["figures"][1], ctx)
    svg2 = r2["svg"]
    ok("Node A" in svg2 and "Node B" in svg2, "restyle keeps text")
    ok("#2563eb" in svg2 and "#0d9488" in svg2, "restyle mapped colors")
    ok("Times New Roman" not in svg2, "restyle replaced fonts")
    ok(r2["info"]["restyle"]["texts_equal"] is True, "restyle text preserved")
    ok("data:image/svg+xml;base64," in svg2, "restyle embedded image")
    aud2 = audit_svg_style(svg2, style)
    ok(aud2["palette_ok"], "restyle palette after map")
    ok(aud2["font_family_uniform"], "restyle font uniform")
    ok(r2["info"]["restyle"]["viewbox_before"] == r2["info"]["restyle"]["viewbox_after"], "restyle viewbox unchanged")

    r3 = render_figure(spec["figures"][2], ctx)
    ok(r3["svg"].startswith("<svg") and "图 3 原图" in r3["svg"], "image mode svg")
    ok("data:image/svg+xml;base64," in r3["svg"], "image embedded")
    ok(r3["info"]["image"]["source_sha256"] == sha256_file(td / "src.svg"), "image sha recorded")

    # 预览（有 Pillow + 字体则必须成功；本机没有则跳过）
    try:
        png = td / "fig1.png"
        pinfo = render_png_pillow(r1["model"], style, png, 1.0)
        ok(png.is_file() and png.stat().st_size > 1000 and pinfo["method"] == "pillow-direct", "pillow preview png")
        ok(r1["info"]["required_labels"][0] == "正极颗粒", "required labels order")
    except PreviewUnavailable as exc:
        print(f"  (Pillow preview skipped: {exc})")

    # 自动布局与关系几何
    o = r1["model"]["objects"]
    ok(len(o) == 3, "3 objects laid out")
    ok(all(x["cx"] is not None for x in o), "auto positions assigned")
    rels = r1["model"]["relations"]
    ok(len(rels) == 2 and all(r["geom"]["start"] != r["geom"]["end"] for r in rels), "relation geometry")
    ok("Q " in _relation_path_d(rels[1]["geom"]) and "L " in _relation_path_d(rels[0]["geom"]), "curve vs line path")

    # 坏 spec
    bad = copy.deepcopy(spec)
    bad["figures"] = [{"id": "x", "objects": []}]
    ok(len(validate_spec(bad)) >= 1, "validate rejects empty objects")
    bad2 = copy.deepcopy(spec)
    bad2["figures"][0]["relations"].append({"from": "o1", "to": "nope"})
    ok(any("不存在" in e for e in validate_spec(bad2)), "validate rejects bad relation")

    # 同名对象颜色冲突
    bad3 = copy.deepcopy(spec)
    bad3["figures"].append({"id": "fig4", "objects": [{"id": "z", "label": "正极颗粒", "color": "secondary"}]})
    st3 = copy.deepcopy(style)
    st3["object_roles"] = {}
    try:
        assign_object_roles(bad3, st3)
        ok(False, "object color conflict detected")
    except SpecError:
        ok(True, "object color conflict detected")

    tmp.cleanup()
    passed = sum(1 for c in checks if c)
    if passed == len(checks):
        print(f"SELF-TEST OK series_render {VERSION} ({passed}/{len(checks)} checks passed)")
        return 0
    print(f"SELF-TEST FAILED series_render {VERSION} ({passed}/{len(checks)})")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(prog="series_render.py", description="系列图渲染核心库（自检 / 版本）")
    ap.add_argument("--self-test", action="store_true", help="运行内置自检，退出码 0 表示通过")
    ap.add_argument("--version", action="store_true", help="打印版本号")
    args = ap.parse_args()
    if args.version:
        print(f"{SKILL_NAME} series_render {VERSION}")
        return 0
    if args.self_test:
        return _self_test()
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
