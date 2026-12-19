#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""svg_raster.py — 极小的 SVG 子集光栅化器（仅用于 PNG 预览，不用于交付主图）。

为什么需要它：评测容器或本机可能没有 cairosvg / rsvg-convert / inkscape，而图稿里嵌入的
素材常常是 SVG 图标。若预览 PNG 里图标变成占位块，会误导审阅。本模块用 Pillow 绘制
常规科研图标会用到的 SVG 子集：svg/g/use、rect（含圆角）、circle、ellipse、line、
polyline、polygon、path（M/L/H/V/C/S/Q/T/A/Z，含相对命令与弧线）、text、常见
transform（translate/scale/rotate/matrix/skewX/skewY）以及 fill/stroke/opacity 继承。

不处理：渐变、滤镜、蒙版、裁剪路径、外部图片（<image>）、字体度量细节。
遇到不支持的语法时跳过该元素并在返回值的 notes 中说明，不抛异常。

依赖 Pillow；缺失时调用方负责降级。

命令行（只用于自检与版本）：
    python svg_raster.py --self-test
    python svg_raster.py --version
"""
from __future__ import annotations

import argparse
import base64
import math
import re
import sys
import xml.etree.ElementTree as ET
from io import BytesIO
from pathlib import Path

VERSION = "1.0.0"
SKILL_NAME = "series-figure-style-lock"


class RasterUnavailable(Exception):
    """Pillow 不可用或 SVG 无法解析。"""


# ---------------------------------------------------------------------------
# 矩阵与变换
# ---------------------------------------------------------------------------

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def mat_mul(m, n):
    """返回 m∘n（先应用 n，再应用 m）。"""
    a1, b1, c1, d1, e1, f1 = m
    a2, b2, c2, d2, e2, f2 = n
    return (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
            a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)


def apply_matrix(m, x, y):
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def matrix_scale(m):
    sx = math.hypot(m[0], m[1])
    sy = math.hypot(m[2], m[3])
    return (sx + sy) / 2.0 if sx and sy else max(sx, sy, 1e-6)


_TRANSFORM_RE = re.compile(r"([a-zA-Z]+)\s*\(([^)]*)\)")


def parse_transform(text):
    if not text:
        return IDENTITY
    m = IDENTITY
    for name, args in _TRANSFORM_RE.findall(text):
        vals = [float(v) for v in re.findall(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", args)]
        lname = name.lower()
        if lname == "translate":
            tx = vals[0] if vals else 0.0
            ty = vals[1] if len(vals) > 1 else 0.0
            t = (1, 0, 0, 1, tx, ty)
        elif lname == "scale":
            sx = vals[0] if vals else 1.0
            sy = vals[1] if len(vals) > 1 else sx
            t = (sx, 0, 0, sy, 0, 0)
        elif lname == "rotate":
            ang = math.radians(vals[0] if vals else 0.0)
            ca, sa = math.cos(ang), math.sin(ang)
            t = (ca, sa, -sa, ca, 0, 0)
            if len(vals) >= 3:
                cx, cy = vals[1], vals[2]
                t = mat_mul((1, 0, 0, 1, cx, cy), mat_mul(t, (1, 0, 0, 1, -cx, -cy)))
        elif lname == "matrix" and len(vals) >= 6:
            t = tuple(vals[:6])
        elif lname == "skewx":
            t = (1, 0, math.tan(math.radians(vals[0] if vals else 0.0)), 1, 0, 0)
        elif lname == "skewy":
            t = (1, math.tan(math.radians(vals[0] if vals else 0.0)), 0, 1, 0, 0)
        else:
            continue
        m = mat_mul(m, t)
    return m


# ---------------------------------------------------------------------------
# 颜色
# ---------------------------------------------------------------------------

NAMED = {
    "black": "#000000", "white": "#ffffff", "red": "#ff0000", "green": "#008000",
    "blue": "#0000ff", "yellow": "#ffff00", "orange": "#ffa500", "purple": "#800080",
    "gray": "#808080", "grey": "#808080", "silver": "#c0c0c0", "teal": "#008080",
    "navy": "#000080", "maroon": "#800000", "olive": "#808000", "lime": "#00ff00",
    "aqua": "#00ffff", "cyan": "#00ffff", "magenta": "#ff00ff", "fuchsia": "#ff00ff",
    "pink": "#ffc0cb", "brown": "#a52a2a", "gold": "#ffd700", "lightgray": "#d3d3d3",
    "lightgrey": "#d3d3d3", "darkgray": "#a9a9a9", "darkgrey": "#a9a9a9",
}


def parse_color(value, current=None):
    """返回 (r,g,b) 或 None（none/未知）。"""
    if value is None:
        return None
    v = str(value).strip().strip("\"'").strip()
    if not v:
        return None
    low = v.lower()
    if low in ("none", "transparent"):
        return None
    if low == "currentcolor":
        return parse_color(current) if current and current.lower() != "currentcolor" else (0, 0, 0)
    if low in NAMED:
        v = NAMED[low]
        low = v
    if low.startswith("#"):
        h = low[1:]
        if len(h) == 3:
            return tuple(int(c * 2, 16) for c in h)
        if len(h) == 4:
            return tuple(int(c * 2, 16) for c in h[:3])
        if len(h) in (6, 8):
            return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    m = re.fullmatch(r"rgba?\(\s*([0-9.]+%?)\s*,\s*([0-9.]+%?)\s*,\s*([0-9.]+%?)\s*(?:,\s*[0-9.]+%?\s*)?\)", low)
    if m:
        out = []
        for tok in m.groups():
            out.append(int(round(float(tok[:-1]) * 2.55)) if tok.endswith("%") else int(round(float(tok))))
        return tuple(max(0, min(255, c)) for c in out)
    return None


def _num(value, default=0.0):
    if value is None:
        return default
    m = re.match(r"\s*([-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?)", str(value))
    if not m:
        return default
    try:
        return float(m.group(1))
    except ValueError:
        return default


# ---------------------------------------------------------------------------
# path / 形状 → 折线
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"[MmZzLlHhVvCcSsQqTtAa]|[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")
_ARGC = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "S": 4, "Q": 4, "T": 2, "A": 7, "Z": 0}


def _arc_points(x1, y1, rx, ry, phi_deg, large, sweep, x2, y2):
    rx, ry = abs(rx), abs(ry)
    if rx < 1e-9 or ry < 1e-9:
        return [(x2, y2)]
    phi = math.radians(phi_deg % 360.0)
    cosphi, sinphi = math.cos(phi), math.sin(phi)
    dx2, dy2 = (x1 - x2) / 2.0, (y1 - y2) / 2.0
    x1p = cosphi * dx2 + sinphi * dy2
    y1p = -sinphi * dx2 + cosphi * dy2
    lam = x1p * x1p / (rx * rx) + y1p * y1p / (ry * ry)
    if lam > 1:
        s = math.sqrt(lam)
        rx *= s
        ry *= s
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    coef = 0.0
    if den > 1e-12:
        coef = math.sqrt(max(0.0, num / den))
        if bool(large) == bool(sweep):
            coef = -coef
    cxp = coef * (rx * y1p / ry)
    cyp = coef * (-ry * x1p / rx)
    cx = cosphi * cxp - sinphi * cyp + (x1 + x2) / 2.0
    cy = sinphi * cxp + cosphi * cyp + (y1 + y2) / 2.0

    def ang(ux, uy, vx, vy):
        return math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)

    ux, uy = (x1p - cxp) / rx, (y1p - cyp) / ry
    vx, vy = (-x1p - cxp) / rx, (-y1p - cyp) / ry
    theta1 = ang(1, 0, ux, uy)
    dtheta = ang(ux, uy, vx, vy)
    if not sweep and dtheta > 0:
        dtheta -= 2 * math.pi
    elif sweep and dtheta < 0:
        dtheta += 2 * math.pi
    steps = max(4, int(math.ceil(abs(dtheta) / (math.pi / 16))))
    pts = []
    for i in range(1, steps + 1):
        t = theta1 + dtheta * i / steps
        x = cx + rx * cosphi * math.cos(t) - ry * sinphi * math.sin(t)
        y = cy + rx * sinphi * math.cos(t) + ry * cosphi * math.sin(t)
        pts.append((x, y))
    return pts


def parse_path(d):
    """返回子路径列表：[[(x,y), ...], ...]（Z 闭合时末点=首点）。"""
    if not d:
        return []
    tokens = _TOKEN_RE.findall(d)
    subpaths = []
    cur_pts = []
    cur = (0.0, 0.0)
    start = (0.0, 0.0)
    last_cmd = None
    last_ctrl = None
    i = 0
    cmd = None

    def flush():
        nonlocal cur_pts
        if len(cur_pts) >= 2:
            subpaths.append(cur_pts)
        cur_pts = []

    def read_nums(n):
        nonlocal i
        vals = []
        for _ in range(n):
            if i >= len(tokens) or tokens[i].isalpha():
                break
            vals.append(float(tokens[i]))
            i += 1
        return vals

    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("Z", "z"):
                if cur_pts:
                    if cur_pts[-1] != start:
                        cur_pts.append(start)
                    flush()
                cur = start
                last_cmd = "Z"
                last_ctrl = None
                continue
        if cmd is None:
            i += 1
            continue
        up = cmd.upper()
        rel = cmd.islower()
        vals = read_nums(_ARGC.get(up, 0))
        if up != "Z" and not vals:
            # 参数不足：跳过当前命令
            cmd = None
            continue
        if up == "M":
            if len(vals) < 2:
                cmd = None
                continue
            x, y = vals[0], vals[1]
            if rel:
                x += cur[0]
                y += cur[1]
            flush()
            cur = (x, y)
            start = cur
            cur_pts = [cur]
            cmd = "l" if rel else "L"
            last_cmd = "M"
            last_ctrl = None
            continue
        if up == "L":
            x, y = vals[0], vals[1]
            if rel:
                x += cur[0]
                y += cur[1]
            cur = (x, y)
            cur_pts.append(cur)
            last_cmd = "L"
            last_ctrl = None
        elif up == "H":
            x = vals[0] + (cur[0] if rel else 0.0)
            cur = (x, cur[1])
            cur_pts.append(cur)
            last_cmd = "H"
            last_ctrl = None
        elif up == "V":
            y = vals[0] + (cur[1] if rel else 0.0)
            cur = (cur[0], y)
            cur_pts.append(cur)
            last_cmd = "V"
            last_ctrl = None
        elif up in ("C", "S", "Q", "T") and len(vals) >= _ARGC[up]:
            if up == "C":
                x1, y1, x2, y2, x, y = vals[:6]
                if rel:
                    x1 += cur[0]; y1 += cur[1]; x2 += cur[0]; y2 += cur[1]; x += cur[0]; y += cur[1]
                c1, c2, end = (x1, y1), (x2, y2), (x, y)
            elif up == "S":
                x2, y2, x, y = vals[:4]
                if rel:
                    x2 += cur[0]; y2 += cur[1]; x += cur[0]; y += cur[1]
                if last_cmd in ("C", "S") and last_ctrl:
                    c1 = (2 * cur[0] - last_ctrl[0], 2 * cur[1] - last_ctrl[1])
                else:
                    c1 = cur
                c2, end = (x2, y2), (x, y)
            elif up == "Q":
                qx, qy, x, y = vals[:4]
                if rel:
                    qx += cur[0]; qy += cur[1]; x += cur[0]; y += cur[1]
                c1, c2, end = (qx, qy), (qx, qy), (x, y)
            else:  # T
                x, y = vals[:2]
                if rel:
                    x += cur[0]; y += cur[1]
                if last_cmd in ("Q", "T") and last_ctrl:
                    qx, qy = 2 * cur[0] - last_ctrl[0], 2 * cur[1] - last_ctrl[1]
                else:
                    qx, qy = cur
                c1, c2, end = (qx, qy), (qx, qy), (x, y)
            p0 = cur
            steps = 16 if up in ("C", "S") else 12
            for k in range(1, steps + 1):
                t = k / steps
                mt = 1 - t
                if up in ("C", "S"):
                    px = mt ** 3 * p0[0] + 3 * mt * mt * t * c1[0] + 3 * mt * t * t * c2[0] + t ** 3 * end[0]
                    py = mt ** 3 * p0[1] + 3 * mt * mt * t * c1[1] + 3 * mt * t * t * c2[1] + t ** 3 * end[1]
                else:
                    px = mt * mt * p0[0] + 2 * mt * t * c1[0] + t * t * end[0]
                    py = mt * mt * p0[1] + 2 * mt * t * c1[1] + t * t * end[1]
                cur_pts.append((px, py))
            cur = end
            last_ctrl = c2
            last_cmd = up
        elif up == "A" and len(vals) >= 7:
            rx, ry, phi, large, sweep, x, y = vals[:7]
            if rel:
                x += cur[0]; y += cur[1]
            pts = _arc_points(cur[0], cur[1], rx, ry, phi, int(large) != 0, int(sweep) != 0, x, y)
            cur_pts.extend(pts)
            cur = (x, y)
            last_cmd = "A"
            last_ctrl = None
        if up not in ("C", "S", "Q", "T"):
            last_cmd = up
            if up not in ("L", "H", "V", "A", "M"):
                last_ctrl = None
    flush()
    return subpaths


def _ellipse_pts(cx, cy, rx, ry, n=48):
    return [(cx + rx * math.cos(2 * math.pi * i / n), cy + ry * math.sin(2 * math.pi * i / n)) for i in range(n)]


def _rounded_rect_pts(x, y, w, h, rx, ry, n=6):
    rx = min(max(rx, 0.0), w / 2)
    ry = min(max(ry, 0.0), h / 2)
    if rx <= 1e-9 or ry <= 1e-9:
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    pts = []
    corners = [(x + w - rx, y + ry, -90), (x + w - rx, y + h - ry, 0),
               (x + rx, y + h - ry, 90), (x + rx, y + ry, 180)]
    for cx, cy, start in corners:
        for i in range(n + 1):
            ang = math.radians(start + 90.0 * i / n)
            pts.append((cx + rx * math.cos(ang), cy + ry * math.sin(ang)))
    return pts


def _points_attr(text):
    nums = [float(v) for v in re.findall(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?", text or "")]
    return [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]


def shape_subpaths(tag, el):
    if tag == "rect":
        x, y = _num(el.get("x")), _num(el.get("y"))
        w, h = _num(el.get("width")), _num(el.get("height"))
        if w <= 0 or h <= 0:
            return []
        rx = el.get("rx")
        ry = el.get("ry")
        rxv = _num(rx, _num(ry, 0.0)) if rx is not None or ry is not None else 0.0
        ryv = _num(ry, _num(rx, 0.0)) if rx is not None or ry is not None else 0.0
        return [_rounded_rect_pts(x, y, w, h, rxv, ryv)]
    if tag == "circle":
        cx, cy, r = _num(el.get("cx")), _num(el.get("cy")), _num(el.get("r"))
        if r <= 0:
            return []
        return [_ellipse_pts(cx, cy, r, r)]
    if tag == "ellipse":
        cx, cy = _num(el.get("cx")), _num(el.get("cy"))
        rx, ry = _num(el.get("rx")), _num(el.get("ry"))
        if rx <= 0 or ry <= 0:
            return []
        return [_ellipse_pts(cx, cy, rx, ry)]
    if tag == "line":
        return [[(_num(el.get("x1")), _num(el.get("y1"))), (_num(el.get("x2")), _num(el.get("y2")))]]
    if tag in ("polyline", "polygon"):
        pts = _points_attr(el.get("points"))
        if tag == "polygon" and pts and pts[0] != pts[-1]:
            pts = pts + [pts[0]]
        return [pts] if pts else []
    if tag == "path":
        return parse_path(el.get("d") or "")
    return []


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------

INITIAL_STYLE = {
    "fill": "#000000", "stroke": "none", "stroke-width": "1",
    "fill-opacity": "1", "stroke-opacity": "1", "opacity": "1",
    "color": "#000000", "display": "inline", "visibility": "visible",
}

TEXT_TAGS = ("text", "tspan")
SKIP_TAGS = {"defs", "clippath", "mask", "lineargradient", "radialgradient", "style", "title",
             "desc", "metadata", "filter", "pattern", "symbol", "marker", "script"}


def _local(tag):
    return str(tag).split("}")[-1].split(":")[-1].lower()


def _resolve_style(el, inherited):
    st = dict(inherited)
    for key in ("fill", "stroke", "stroke-width", "fill-opacity", "stroke-opacity",
                "opacity", "color", "display", "visibility", "font-size", "text-anchor",
                "font-family", "font-weight"):
        if el.get(key) is not None:
            st[key] = el.get(key)
    style_attr = el.get("style")
    if style_attr:
        for part in style_attr.split(";"):
            if ":" in part:
                k, v = part.split(":", 1)
                st[k.strip().lower()] = v.strip()
    st["_opacity"] = float(inherited.get("_opacity", 1.0)) * _clamp01(_num(st.get("opacity"), 1.0))
    return st


def _clamp01(v):
    return max(0.0, min(1.0, float(v)))


def _rgba(color_value, alpha, current):
    rgb = parse_color(color_value, current)
    if rgb is None:
        return None
    return (rgb[0], rgb[1], rgb[2], int(round(255 * _clamp01(alpha))))


class SvgRaster:
    def __init__(self, svg_text, width, height, supersample=2, fonts=None):
        try:
            from PIL import Image, ImageDraw, ImageChops, ImageFont  # noqa: F401
        except Exception as exc:  # noqa: BLE001
            raise RasterUnavailable(f"Pillow 不可用：{exc}")
        self.Image = Image
        self.ImageDraw = ImageDraw
        self.ImageChops = ImageChops
        self.ImageFont = ImageFont
        self.notes = []
        self.ss = max(1, int(supersample))
        self.out_w = max(1, int(round(width)))
        self.out_h = max(1, int(round(height)))
        W, H = self.out_w * self.ss, self.out_h * self.ss
        try:
            root = ET.fromstring(svg_text.encode("utf-8"))
        except ET.ParseError as exc:
            raise RasterUnavailable(f"SVG 解析失败：{exc}")
        if _local(root.tag) != "svg":
            raise RasterUnavailable("根元素不是 <svg>")
        vb = root.get("viewBox")
        if vb:
            vals = [float(v) for v in re.findall(r"[-+]?(?:\d*\.\d+|\d+\.?)", vb)]
            if len(vals) == 4 and vals[2] > 0 and vals[3] > 0:
                vbx, vby, vbw, vbh = vals
            else:
                vbx, vby, vbw, vbh = 0.0, 0.0, float(self.out_w), float(self.out_h)
        else:
            vbx, vby = 0.0, 0.0
            vbw = _num(root.get("width"), float(self.out_w)) or float(self.out_w)
            vbh = _num(root.get("height"), float(self.out_h)) or float(self.out_h)
        self.vbw, self.vbh = vbw, vbh
        scale = min(W / vbw, H / vbh)
        tx = (W - vbw * scale) / 2.0 - vbx * scale
        ty = (H - vbh * scale) / 2.0 - vby * scale
        self.root_matrix = (scale, 0.0, 0.0, scale, tx, ty)
        self.img = self.Image.new("RGBA", (W, H), (0, 0, 0, 0))
        self.ids = {}
        for el in root.iter():
            if el.get("id"):
                self.ids[el.get("id")] = el
        self.fonts = fonts or {}
        self._font_cache = {}
        self._tofu_cache = {}
        self._depth = 0
        self._render_children(root, self.root_matrix, INITIAL_STYLE)

    # -- 字体 --
    def _font(self, path, size):
        key = (path, max(4, int(round(size))))
        if key not in self._font_cache:
            self._font_cache[key] = self.ImageFont.truetype(path, key[1])
        return self._font_cache[key]

    def _font_for_char(self, ch, size, bold):
        fonts = self.fonts
        cjk = ord(ch) > 0x2E7F
        if cjk:
            order = [fonts.get("cjk_bold") if bold else None, fonts.get("cjk"),
                     fonts.get("latin_bold") if bold else None, fonts.get("latin"),
                     fonts.get("symbol")]
        else:
            order = [fonts.get("latin_bold") if bold else None, fonts.get("latin"),
                     fonts.get("symbol"), fonts.get("cjk_bold") if bold else None, fonts.get("cjk")]
        order = [p for p in order if p]
        if not order:
            return None
        chosen = self._font(order[0], size)
        if len(order) > 1:
            sig = self._glyph_sig(chosen, ch)
            if sig == self._tofu_sig(chosen):
                for path in order[1:]:
                    f = self._font(path, size)
                    if self._glyph_sig(f, ch) != self._tofu_sig(f):
                        return f
        return chosen

    def _glyph_sig(self, font, ch):
        try:
            return (round(font.getlength(ch), 2), bytes(font.getmask(ch)))
        except Exception:
            return None

    def _tofu_sig(self, font):
        key = id(font)
        if key not in self._tofu_cache:
            self._tofu_cache[key] = self._glyph_sig(font, "\uffff")
        return self._tofu_cache[key]

    # -- 绘制原语 --
    def _fill_subpaths(self, subpaths, rgba):
        if not rgba or not subpaths:
            return
        Image, ImageDraw, ImageChops = self.Image, self.ImageDraw, self.ImageChops
        mask = Image.new("1", self.img.size, 0)
        any_pts = False
        for pts in subpaths:
            if len(pts) < 3:
                continue
            m = Image.new("1", self.img.size, 0)
            ImageDraw.Draw(m).polygon([(float(x), float(y)) for x, y in pts], fill=1)
            mask = ImageChops.logical_xor(mask, m)
            any_pts = True
        if not any_pts:
            return
        solid = Image.new("RGBA", self.img.size, rgba)
        layer = Image.new("RGBA", self.img.size, (0, 0, 0, 0))
        layer.paste(solid, (0, 0), mask)
        self.img.alpha_composite(layer)

    def _stroke_polylines(self, polylines, rgba, width):
        if not rgba or not polylines:
            return
        layer = self.Image.new("RGBA", self.img.size, (0, 0, 0, 0))
        d = self.ImageDraw.Draw(layer)
        w = max(1, int(round(width)))
        for pts in polylines:
            if len(pts) < 2:
                continue
            d.line([(float(x), float(y)) for x, y in pts], fill=rgba, width=w, joint="curve")
        self.img.alpha_composite(layer)

    def _render_children(self, el, matrix, style):
        for child in list(el):
            try:
                self._render_el(child, matrix, style)
            except RasterUnavailable:
                raise
            except Exception as exc:  # noqa: BLE001
                if len(self.notes) < 12:
                    self.notes.append(f"跳过 <{_local(child.tag)}>：{exc}")

    def _render_el(self, el, parent_matrix, inherited):
        tag = _local(el.tag)
        if tag in SKIP_TAGS:
            return
        self._depth += 1
        if self._depth > 64:
            self._depth -= 1
            return
        try:
            style = _resolve_style(el, inherited)
            if str(style.get("display", "")).strip().lower() == "none":
                return
            matrix = mat_mul(parent_matrix, parse_transform(el.get("transform")))
            if tag in ("svg", "g", "a", "switch"):
                self._render_children(el, matrix, style)
                return
            if tag == "use":
                href = (el.get("href") or el.get("{http://www.w3.org/1999/xlink}href")
                        or el.get("{http://www.w3.org/1999/xlink}href") or "")
                target = self.ids.get(str(href).lstrip("#"))
                if target is None:
                    return
                um = mat_mul(matrix, (1, 0, 0, 1, _num(el.get("x")), _num(el.get("y"))))
                self._render_el(target, um, style)
                return
            if tag in TEXT_TAGS:
                self._render_text(el, matrix, style)
                return
            if tag == "image":
                self._render_image(el, matrix, style)
                return
            subpaths = shape_subpaths(tag, el)
            if not subpaths:
                return
            tps = [[apply_matrix(matrix, x, y) for x, y in sp] for sp in subpaths]
            mscale = matrix_scale(matrix)
            opacity = style.get("_opacity", 1.0)
            fill = style.get("fill", "#000000")
            stroke = style.get("stroke", "none")
            if fill.lower() not in ("none", "transparent") and not fill.strip().lower().startswith("url("):
                rgba = _rgba(fill, _num(style.get("fill-opacity"), 1.0) * opacity, style.get("color"))
                if tag not in ("line", "polyline"):
                    self._fill_subpaths(tps, rgba)
            if stroke.lower() not in ("none", "transparent") and not stroke.strip().lower().startswith("url("):
                rgba = _rgba(stroke, _num(style.get("stroke-opacity"), 1.0) * opacity, style.get("color"))
                sw = _num(style.get("stroke-width"), 1.0) * mscale
                self._stroke_polylines(tps, rgba, sw)
        finally:
            self._depth -= 1

    def _render_text(self, el, matrix, style):
        tspans = [c for c in list(el) if _local(c.tag) == "tspan"]
        if tspans:
            if el.text and el.text.strip():
                self._draw_text_run(el.text, el.get("x"), el.get("y"), matrix, style)
            for ts in tspans:
                st = _resolve_style(ts, style)
                self._draw_text_run("".join(ts.itertext()), ts.get("x", el.get("x")),
                                    ts.get("y", el.get("y")), matrix, st)
        else:
            self._draw_text_run("".join(el.itertext()), el.get("x"), el.get("y"), matrix, style)

    def _draw_text_run(self, text, x_attr, y_attr, matrix, style):
        text = (text or "").strip("\n")
        if not text or not text.strip():
            return
        x = _num(x_attr, 0.0)
        y = _num(y_attr, 0.0)
        size = _num(style.get("font-size"), 12.0) * matrix_scale(matrix)
        anchor = str(style.get("text-anchor", "start")).strip().lower()
        fill = style.get("fill", "#000000")
        rgba = _rgba(fill, _num(style.get("fill-opacity"), 1.0) * style.get("_opacity", 1.0), style.get("color"))
        if rgba is None:
            return
        px, py = apply_matrix(matrix, x, y)
        bold = str(style.get("font-weight", "400")).strip().lower() in ("bold", "600", "700", "800", "900")
        layer = self.Image.new("RGBA", self.img.size, (0, 0, 0, 0))
        d = self.ImageDraw.Draw(layer)
        fonts = [self._font_for_char(ch, size, bold) for ch in text]
        if any(f is None for f in fonts):
            return
        total = sum(f.getlength(ch) for f, ch in zip(fonts, text))
        if anchor == "middle":
            cx = px - total / 2.0
        elif anchor == "end":
            cx = px - total
        else:
            cx = px
        for f, ch in zip(fonts, text):
            if not ch.isspace():
                d.text((cx, py), ch, font=f, fill=rgba, anchor="ls")
            cx += f.getlength(ch)
        self.img.alpha_composite(layer)

    def _render_image(self, el, matrix, style):
        href = el.get("href") or el.get("{http://www.w3.org/1999/xlink}href") or ""
        x, y = _num(el.get("x")), _num(el.get("y"))
        w, h = _num(el.get("width")), _num(el.get("height"))
        if not w or not h or not href:
            return
        if not href.startswith("data:"):
            if len(self.notes) < 12:
                self.notes.append("<image> 使用了外部链接，SVG 子集光栅化器不加载外部文件")
            return
        try:
            header, b64 = href.split(",", 1)
            data = base64.b64decode(b64)
            mime = header[5:].split(";")[0]
            mscale = matrix_scale(matrix)
            wpx = max(1, int(round(w * mscale)))
            hpx = max(1, int(round(h * mscale)))
            if mime == "image/svg+xml":
                sub = SvgRaster(data.decode("utf-8", errors="replace"), wpx, hpx, supersample=1, fonts=self.fonts)
                subimg = sub.finish()
            else:
                subimg = self.Image.open(BytesIO(data)).convert("RGBA")
                subimg = subimg.resize((wpx, hpx), self.Image.LANCZOS)
            px, py = apply_matrix(matrix, x, y)
            layer = self.Image.new("RGBA", self.img.size, (0, 0, 0, 0))
            layer.paste(subimg, (int(round(px)), int(round(py))), subimg)
            self.img.alpha_composite(layer)
        except Exception as exc:  # noqa: BLE001
            if len(self.notes) < 12:
                self.notes.append(f"跳过 <image>：{exc}")

    def finish(self):
        img = self.img
        if self.ss != 1:
            img = img.resize((self.out_w, self.out_h), self.Image.LANCZOS)
        return img


def rasterize_svg_text(svg_text: str, width: int, height: int, supersample: int = 2, fonts: dict = None):
    """返回 RGBA PIL.Image（width × height）。失败时抛 RasterUnavailable。"""
    r = SvgRaster(svg_text, width, height, supersample=supersample, fonts=fonts)
    img = r.finish()
    img.info["raster_notes"] = list(r.notes)
    return img


def rasterize_svg_file(path, width: int, height: int, supersample: int = 2, fonts: dict = None):
    try:
        text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError as exc:
        raise RasterUnavailable(f"无法读取 SVG：{exc}")
    return rasterize_svg_text(text, width, height, supersample=supersample, fonts=fonts)


def _self_test() -> int:
    checks = []

    def ok(cond, label):
        checks.append(bool(cond))
        if not cond:
            print(f"  FAIL: {label}")

    ok(parse_transform("translate(10,5) scale(2)") == (2, 0, 0, 2, 10, 5), "transform compose")
    ok(apply_matrix((2, 0, 0, 2, 10, 5), 3, 4) == (16, 13), "transform apply")
    ok(parse_color("#abc") == (170, 187, 204), "color hex")
    ok(parse_color("rgb(1,2,3)") == (1, 2, 3), "color rgb")
    ok(parse_color("none") is None, "color none")
    p = parse_path("M0 0 L10 0 L10 10 Z")
    ok(len(p) == 1 and len(p[0]) == 4 and p[0][0] == p[0][-1], "path M/L/Z")
    p2 = parse_path("M0,0 h10 v10 h-10 z")
    ok(len(p2) == 1 and max(x for x, _ in p2[0]) == 10, "path relative h/v")
    p3 = parse_path("M10 10 C 20 0, 30 0, 40 10")
    ok(len(p3[0]) == 17 and abs(p3[0][-1][0] - 40) < 1e-6, "path cubic sampled")
    p4 = parse_path("M0 0 A 10 10 0 0 1 20 0")
    ok(len(p4[0]) > 4 and abs(p4[0][-1][0] - 20) < 1e-6, "path arc")
    ok(len(shape_subpaths("circle", ET.fromstring('<circle cx="5" cy="5" r="4"/>'))) == 1, "circle subpath")
    rounded = shape_subpaths("rect", ET.fromstring('<rect x="0" y="0" width="10" height="10" rx="2"/>'))
    ok(len(rounded[0]) > 4, "rounded rect")
    try:
        from PIL import Image  # noqa: F401
    except Exception:
        print("SELF-TEST OK svg_raster 1.0.0 (Pillow missing, raster checks skipped)")
        return 0
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
           '<defs><rect id="b" width="10" height="10"/></defs>'
           '<rect x="0" y="0" width="100" height="100" fill="#ffffff"/>'
           '<g transform="translate(10,10)">'
           '<circle cx="20" cy="20" r="15" fill="#2563eb" stroke="#0f172a" stroke-width="2"/>'
           '<rect x="40" y="5" width="30" height="30" rx="6" fill="#0d9488" fill-opacity="0.5"/>'
           '<path d="M5 50 L45 50 L25 85 Z" fill="#d97706" stroke="#0f172a" stroke-width="1.5"/>'
           '<use href="#b" x="70" y="60" fill="#e11d48"/>'
           '</g>'
           '<text x="50" y="95" font-size="10" fill="#0f172a" text-anchor="middle">中A</text>'
           '</svg>')
    img = rasterize_svg_text(svg, 200, 200, supersample=2)
    ok(img.size == (200, 200), "raster size")
    px = img.load()
    ok(px[50, 50][3] > 200, "raster has opaque pixels")
    ok(px[50, 50][:3] == (37, 99, 235), "raster blue circle color")
    img2 = rasterize_svg_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0 L10 0 L10 10 Z"/></svg>', 40, 40)
    ok(img2.getpixel((35, 5))[3] > 0, "raster fill triangle")
    try:
        rasterize_svg_text("<svg", 10, 10)
        ok(False, "bad svg raises")
    except RasterUnavailable:
        ok(True, "bad svg raises")
    passed = sum(1 for c in checks if c)
    if passed == len(checks):
        print(f"SELF-TEST OK svg_raster {VERSION} ({passed}/{len(checks)} checks passed)")
        return 0
    print(f"SELF-TEST FAILED svg_raster {VERSION} ({passed}/{len(checks)})")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(prog="svg_raster.py", description="SVG 子集光栅化器（自检 / 版本）")
    ap.add_argument("--self-test", action="store_true", help="运行内置自检，退出码 0 表示通过")
    ap.add_argument("--version", action="store_true", help="打印版本号")
    args = ap.parse_args()
    if args.version:
        print(f"{SKILL_NAME} svg_raster {VERSION}")
        return 0
    if args.self_test:
        return _self_test()
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
