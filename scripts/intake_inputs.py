#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""intake_inputs.py — 清点 /input，生成可读摘要、spec 骨架与 output_contract 清单（不猜测、不编造内容）。

用法：
    python /skills/weekly-skill/scripts/intake_inputs.py --input /input --work /app/work

产物（写入 --work 目录）：
    input_inventory.json   每个文件的类型/大小/sha256/摘要（JSON 键、SVG 文本与颜色、图片尺寸…）
    input_digest.md        人/AI 可读的输入清单与线索，供撰写 spec.json 时对照
    spec.skeleton.json     spec 起点：自动识别到的 case_id、style_requirements、assets、figures、output_contract
    contract_checklist.md  output_contract 字段/文件清单与 result.json 填充说明

注意：骨架只是“起点”，它只做保守映射（可能是 build / restyle / image 三种模式之一），
必须以 /input/task.md 与 case.json 为准补全为 /app/work/spec.json；未识别的内容保持空，不自动编造。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from pathlib import Path

import series_core as C
import series_render as R

VERSION = C.VERSION
IMAGE_EXT = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico", ".pdf"}
FIG_DIR_HINTS = ("figure", "figures", "figs", "fig", "plot", "plots", "ref", "refs", "reference", "references",
                 "source", "original", "originals", "input_figures", "图稿")
ASSET_DIR_HINTS = ("asset", "assets", "icon", "icons", "material", "materials", "sucai", "symbol", "symbols",
                   "image", "images", "img", "素材")
STYLE_KEY_RE = re.compile(r"(style|palette|color|colou?r|font|stroke|line[_-]?width|corner|radius|"
                          r"配色|字体|线宽|样式|圆角)", re.I)
HINT_LINE_RE = re.compile(r"(配色|颜色|字体|字号|线宽|圆角|palette|font|stroke|color|colour|style)", re.I)


def _first(d, names):
    if not isinstance(d, dict):
        return None
    for n in names:
        if n in d and d[n] not in (None, ""):
            return d[n]
    low = {str(k).lower(): k for k in d}
    for n in names:
        if n.lower() in low and d[low[n.lower()]] not in (None, ""):
            return d[low[n.lower()]]
    return None


def _walk_strings(obj, max_items=400):
    out = []

    def rec(x, depth=0):
        if len(out) >= max_items or depth > 6:
            return
        if isinstance(x, str):
            out.append(x)
        elif isinstance(x, dict):
            for v in x.values():
                rec(v, depth + 1)
        elif isinstance(x, list):
            for v in x:
                rec(v, depth + 1)

    rec(obj)
    return out


def _find_key(obj, names, depth=0):
    if depth > 5:
        return None
    if isinstance(obj, dict):
        for n in names:
            if n in obj:
                return obj[n]
        for k, v in obj.items():
            if str(k).lower() in [x.lower() for x in names]:
                return v
        for v in obj.values():
            r = _find_key(v, names, depth + 1)
            if r is not None:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find_key(v, names, depth + 1)
            if r is not None:
                return r
    return None


def _path_hints(rel: str) -> set:
    parts = [p.lower() for p in Path(rel).parts[:-1]]
    hints = set()
    for p in parts:
        for h in FIG_DIR_HINTS:
            if h in p:
                hints.add("figure")
        for h in ASSET_DIR_HINTS:
            if h in p:
                hints.add("asset")
    return hints


def inspect_svg_text(text: str) -> dict:
    texts = C.svg_texts(text)
    root_m = re.search(r"<svg\b[^>]*>", text, re.S | re.I)
    root_tag = root_m.group(0) if root_m else ""
    vb = re.search(r"viewBox\s*=\s*[\"']([^\"']+)[\"']", root_tag)
    w = re.search(r"\bwidth\s*=\s*[\"']([0-9.]+)", root_tag)
    h = re.search(r"\bheight\s*=\s*[\"']([0-9.]+)", root_tag)
    return {
        "viewBox": vb.group(1).strip() if vb else None,
        "width": float(w.group(1)) if w else None,
        "height": float(h.group(1)) if h else None,
        "text_count": len(texts),
        "texts": texts[:40],
        "colors": C.svg_colors(text)[:24],
        "font_families": C.svg_font_families(text)[:8],
        "image_count": len(re.findall(r"<image\b", text, re.I)),
        "path_count": len(re.findall(r"<path\b", text, re.I)),
    }


def inspect_file(path: Path, root: Path) -> dict:
    rel = C.rel_to(path, root)
    ext = path.suffix.lower()
    entry = {"path": rel, "size": path.stat().st_size, "ext": ext, "sha256": None, "kind": "other"}
    try:
        entry["sha256"] = C.sha256_file(path)
    except OSError as exc:
        entry["read_error"] = str(exc)
        return entry
    if ext == ".json":
        entry["kind"] = "json"
        try:
            with open(path, "r", encoding="utf-8-sig") as fh:
                doc = json.load(fh)
            entry["summary"] = {
                "top_keys": list(doc.keys())[:40] if isinstance(doc, dict) else f"list[{len(doc)}]",
                "case_id": _find_key(doc, ["case_id"]),
                "has_output_contract": _find_key(doc, ["output_contract"]) is not None,
                "strings_with_image_ext": [s for s in _walk_strings(doc)
                                           if Path(s).suffix.lower() in IMAGE_EXT and len(s) < 240][:30],
            }
        except Exception as exc:  # noqa: BLE001
            entry["summary"] = {"error": f"JSON 解析失败：{exc}"}
    elif ext in (".yaml", ".yml"):
        entry["kind"] = "yaml"
        try:
            import yaml  # type: ignore
            with open(path, "r", encoding="utf-8-sig") as fh:
                doc = yaml.safe_load(fh)
            entry["summary"] = {"top_keys": list(doc.keys())[:40] if isinstance(doc, dict) else f"list[{len(doc) if isinstance(doc, list) else 0}]"}
        except Exception:  # noqa: BLE001
            entry["summary"] = {"note": "PyYAML 不可用或解析失败，按文本对待"}
    elif ext in (".md", ".txt"):
        entry["kind"] = "markdown" if ext == ".md" else "text"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        entry["summary"] = {
            "chars": len(text),
            "first_lines": lines[:4],
            "headings": [ln for ln in lines if ln.startswith("#")][:12],
            "hex_colors": sorted(set(re.findall(r"#[0-9a-fA-F]{6}\b", text)))[:16],
            "style_hint_lines": [ln[:200] for ln in lines if HINT_LINE_RE.search(ln)][:12],
        }
    elif ext == ".svg":
        entry["kind"] = "svg"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            entry["summary"] = inspect_svg_text(text)
        except OSError as exc:
            entry["summary"] = {"error": str(exc)}
    elif ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico"):
        entry["kind"] = ext.lstrip(".")
        w, h = C.image_dimensions(path)
        entry["summary"] = {"width": w, "height": h, "aspect": round(w / h, 4) if w and h else None}
    elif ext == ".pdf":
        entry["kind"] = "pdf"
        entry["summary"] = {"note": "PDF 只登记大小与哈希，未解析内容"}
    elif ext == ".csv":
        entry["kind"] = "csv"
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            entry["summary"] = {"header": lines[0][:300] if lines else "", "rows": max(0, len(lines) - 1)}
        except OSError:
            entry["summary"] = {}
    elif ext in (".py", ".js", ".sh"):
        entry["kind"] = ext.lstrip(".")
        entry["summary"] = {"lines": sum(1 for _ in path.open("r", encoding="utf-8", errors="replace"))}
    return entry


def scan_inputs(input_dir: Path) -> dict:
    files = []
    warnings = []
    for p in sorted(input_dir.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        if any(part in ("__pycache__", ".git", "node_modules") for part in p.parts):
            continue
        if len(files) >= 600:
            warnings.append("文件数超过 600，只清点了前 600 个")
            break
        try:
            files.append(inspect_file(p, input_dir))
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"{C.rel_to(p, input_dir)}: 检查失败 {exc}")
    return {"files": files, "warnings": warnings}


def _pick_case(files: list, parsed: dict) -> tuple:
    cands = []
    for rel, doc in parsed.items():
        if not isinstance(doc, dict):
            continue
        score = 0
        name = Path(rel).name.lower()
        if name == "case.json":
            score += 20
        elif name.endswith(".json"):
            score += 1
        if "output_contract" in doc:
            score += 10
        if "case_id" in doc:
            score += 10
        if any(k in doc for k in ("figures", "assets", "style_requirements", "objects")):
            score += 3
        if score:
            cands.append((score, 0 if len(Path(rel).parts) == 1 else 1, rel, doc))
    if not cands:
        return None, None
    cands.sort(key=lambda x: (-x[0], x[1], x[2]))
    return cands[0][2], cands[0][3]


def _collect_refs(parsed: dict, input_dir: Path) -> dict:
    fig_refs, asset_refs = [], []
    for rel, doc in parsed.items():
        base = (input_dir / rel).parent
        def walk(x, key_hint=""):
            if isinstance(x, str):
                if Path(x).suffix.lower() in IMAGE_EXT and len(x) < 240:
                    cand = None
                    for b in (input_dir, base):
                        q = b / x
                        if q.is_file():
                            cand = C.rel_to(q, input_dir)
                            break
                    if cand:
                        (asset_refs if "asset" in key_hint or "material" in key_hint or "icon" in key_hint else fig_refs).append(cand)
            elif isinstance(x, dict):
                for k, v in x.items():
                    walk(v, (key_hint + " " + str(k)).lower())
            elif isinstance(x, list):
                for v in x:
                    walk(v, key_hint)
        walk(doc)
    return {"figures": sorted(set(fig_refs)), "assets": sorted(set(asset_refs))}


def _map_objects(raw_objects) -> list:
    out = []
    if not isinstance(raw_objects, list):
        return out
    for j, o in enumerate(raw_objects):
        if isinstance(o, str):
            out.append({"id": f"o{j + 1}", "label": o, "kind": "node"})
            continue
        if not isinstance(o, dict):
            continue
        oid = _first(o, ["id", "node_id", "key", "name"]) or f"o{j + 1}"
        asset = _first(o, ["asset", "asset_id", "icon", "icon_id", "material", "image", "img"])
        label = _first(o, ["label", "text", "title", "name", "object", "scientific_name"])
        if label is None and isinstance(asset, str):
            label = Path(asset).stem
        item = {"id": R.safe_stem(str(oid)), "label": "" if label is None else str(label),
                "kind": "asset" if asset else "node"}
        if asset:
            item["asset"] = str(asset)
        color = _first(o, ["color", "role", "color_role", "palette"])
        if isinstance(color, str) and color:
            item["color"] = color
        for k in ("x", "y", "w", "h"):
            v = o.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                item[k] = v
        sub = _first(o, ["subtitle", "sub", "description", "desc", "note", "formula"])
        if isinstance(sub, str) and sub:
            item["subtitle"] = sub
        kind = _first(o, ["kind", "type", "shape"])
        if isinstance(kind, str) and kind.lower() in ("circle", "rounded", "hexagon", "diamond", "pill", "ellipse", "node", "text"):
            item["shape"] = kind.lower() if kind.lower() not in ("node", "text") else None
            item["kind"] = "node" if item["kind"] == "node" else "asset"
            if item.get("shape") is None:
                item.pop("shape", None)
        out.append({k: v for k, v in item.items() if v is not None})
    return out


def _map_relations(raw_relations) -> list:
    out = []
    if not isinstance(raw_relations, list):
        return out
    for r in raw_relations:
        if not isinstance(r, dict):
            continue
        a = _first(r, ["from", "source", "src", "start", "u"])
        b = _first(r, ["to", "target", "dst", "end", "v"])
        if not a or not b:
            continue
        item = {"from": R.safe_stem(str(a)), "to": R.safe_stem(str(b))}
        label = _first(r, ["label", "name", "text", "relation", "meaning"])
        if isinstance(label, str) and label:
            item["label"] = label
        style = _first(r, ["style", "line_style", "kind"])
        if isinstance(style, str) and style.lower() in ("arrow", "line", "dashed", "dotted", "bidirectional", "plain"):
            item["style"] = style.lower()
        curve = r.get("curve")
        if isinstance(curve, (int, float)) and not isinstance(curve, bool):
            item["curve"] = curve
        out.append(item)
    return out


def build_skeleton(case: dict, files: list, refs: dict, task_text: str) -> dict:
    case = case if isinstance(case, dict) else {}
    case_id = case.get("case_id") or _find_key(case, ["case_id"]) or ""
    contract = _first(case, ["output_contract"]) or {}
    series = case.get("series") if isinstance(case.get("series"), dict) else {}
    style_req = {}
    for key in ("style_requirements", "style", "visual_style", "style_guide", "style_spec", "styles"):
        if isinstance(case.get(key), dict) and case.get(key):
            style_req = json.loads(json.dumps(case[key], ensure_ascii=False))
            break
    if not style_req:
        for k, v in case.items():
            if k in ("output_contract", "figures", "assets") or not STYLE_KEY_RE.search(str(k)):
                continue
            if isinstance(v, (dict, list, str, int, float)):
                style_req[k] = v
    if not style_req and task_text:
        hexes = sorted(set(re.findall(r"#[0-9a-fA-F]{6}\b", task_text)))
        hints = [ln.strip()[:200] for ln in task_text.splitlines() if HINT_LINE_RE.search(ln)]
        if hexes or hints:
            style_req = {}
            if hexes:
                style_req["notes"] = "task.md 中出现的颜色：" + "、".join(hexes[:12])
            if hints:
                style_req["task_style_hints"] = hints[:10]

    # 素材
    assets = []
    raw_assets = _first(case, ["assets", "materials", "icons", "available_assets"])
    seen_ids = set()
    if isinstance(raw_assets, list):
        for a in raw_assets:
            if not isinstance(a, dict):
                continue
            ref = _first(a, ["file", "path", "source", "src", "image"])
            aid = _first(a, ["id", "asset_id", "name"]) or (Path(str(ref)).stem if ref else None)
            if not aid:
                continue
            aid = R.safe_stem(str(aid))
            base = aid
            n = 1
            while aid in seen_ids:
                n += 1
                aid = f"{base}-{n}"
            seen_ids.add(aid)
            item = {"id": aid, "file": str(ref) if ref else ""}
            obj = _first(a, ["object", "target", "for", "meaning", "description", "label"])
            if isinstance(obj, str) and obj:
                item["object"] = obj
            rc = _first(a, ["required_count", "count", "quantity", "num"])
            if isinstance(rc, int) and not isinstance(rc, bool):
                item["required_count"] = rc
            role = _first(a, ["role", "type"])
            if isinstance(role, str) and role:
                item["role"] = role
            assets.append(item)
    if not assets:
        for e in files:
            if e["kind"] not in ("svg", "png", "jpeg", "webp", "gif", "bmp", "ico"):
                continue
            hints = _path_hints(e["path"])
            if "asset" in hints or "figure" not in hints:
                stem = R.safe_stem(Path(e["path"]).stem)
                aid = stem
                n = 1
                while aid in seen_ids:
                    n += 1
                    aid = f"{stem}-{n}"
                seen_ids.add(aid)
                assets.append({"id": aid, "file": e["path"], "object": "", "role": "object-icon"})

    # 图稿
    figures = []
    raw_figures = _first(case, ["figures", "figure_list", "figures_list"])
    if isinstance(raw_figures, list) and raw_figures:
        for i, rf in enumerate(raw_figures):
            if not isinstance(rf, dict):
                continue
            fid = _first(rf, ["id", "figure_id", "name"])
            fid = R.safe_stem(str(fid)) if fid else f"fig{i + 1}"
            fig = {"id": fid, "mode": "build"}
            title = _first(rf, ["title", "caption", "name"])
            if isinstance(title, str) and title and title != fid:
                fig["title"] = title
            svg_ref = _first(rf, ["source_svg", "svg", "svg_path"])
            img_ref = _first(rf, ["source_image", "image", "image_path", "file", "path", "source"])
            if isinstance(svg_ref, str) and svg_ref.lower().endswith(".svg"):
                fig["mode"] = "restyle"
                fig["source_svg"] = svg_ref
            elif isinstance(img_ref, str):
                ext = Path(img_ref).suffix.lower()
                if ext == ".svg":
                    fig["mode"] = "restyle"
                    fig["source_svg"] = img_ref
                elif ext in IMAGE_EXT:
                    fig["mode"] = "image"
                    fig["source_image"] = img_ref
            objs = _map_objects(_first(rf, ["objects", "nodes", "elements", "entities"]))
            if objs:
                fig["mode"] = "build"
                fig["objects"] = objs
                fig.pop("source_svg", None)
                fig.pop("source_image", None)
            rels = _map_relations(_first(rf, ["relations", "edges", "links", "arrows"]))
            if rels:
                fig["relations"] = rels
            req = _first(rf, ["required_labels", "labels", "texts"])
            if isinstance(req, list) and all(isinstance(x, str) for x in req):
                fig["required_labels"] = req
            preserve = _first(rf, ["preserve", "must_keep", "keep"])
            if isinstance(preserve, list) and all(isinstance(x, str) for x in preserve):
                fig["preserve"] = preserve
            figures.append(fig)
    if not figures:
        for e in files:
            if e["kind"] not in ("svg", "png", "jpeg", "webp", "gif", "bmp", "ico", "pdf"):
                continue
            if "asset" in _path_hints(e["path"]):
                continue
            stem = R.safe_stem(Path(e["path"]).stem)
            fig = {"id": stem, "mode": "restyle" if e["kind"] == "svg" else "image"}
            if e["kind"] == "svg":
                fig["source_svg"] = e["path"]
            else:
                fig["source_image"] = e["path"]
            figures.append(fig)

    skeleton = {
        "case_id": case_id,
        "series": {"id": (series.get("id") or case_id or ""), "title": series.get("title") or case.get("title") or "", "language": "zh"},
        "style_requirements": style_req or {},
        "assets": assets,
        "figures": figures,
        "output_contract": contract if contract else {},
        "outputs": {"figure_dir": "figures", "png_scale": 2},
        "notes": ("本文件由 intake_inputs.py 自动生成，只是起点；请对照 /input/task.md 与 case.json 补全对象、"
                  "关系、样式要求与 output_contract 后另存为 /app/work/spec.json（字段说明见 examples/spec_reference.md）"),
    }
    return skeleton


def build_digest(inventory: dict, case_rel: str, case: dict, skeleton: dict, contract: dict, task_text: str) -> str:
    files = inventory.get("files", [])
    lines = ["# 输入清单与摘要（intake_inputs.py 自动生成）", ""]
    lines.append(f"- 文件总数：{len(files)}")
    kinds = {}
    for e in files:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    lines.append("- 类型分布：" + "，".join(f"{k}×{v}" for k, v in sorted(kinds.items())))
    lines.append(f"- 识别到的 case 文件：{case_rel or '（未找到含 case_id/output_contract 的 JSON）'}")
    lines.append(f"- case_id：{skeleton.get('case_id') or '（未识别，请从 task.md 读取）'}")
    lines.append(f"- output_contract 字段：{', '.join(f['name'] for f in contract.get('fields', [])) or '（无）'}")
    lines.append(f"- output_contract 文件模式：{', '.join(contract.get('files', [])) or '（无）'}")
    if inventory.get("warnings"):
        lines.append("- 警告：" + "；".join(inventory["warnings"]))
    lines += ["", "## 文件清单", "", "| 路径 | 类型 | 大小(字节) | 摘要 |", "|---|---|---|---|"]
    for e in files:
        s = e.get("summary") or {}
        bits = []
        if e["kind"] == "svg":
            bits.append(f"viewBox {s.get('viewBox')}；文本 {s.get('text_count', 0)} 条；颜色 {', '.join(s.get('colors', [])[:6])}")
        elif e["kind"] in ("png", "jpeg", "webp", "gif", "bmp"):
            bits.append(f"{s.get('width')}×{s.get('height')}")
        elif e["kind"] == "json":
            keys = s.get("top_keys")
            bits.append(("顶层键 " + ", ".join(keys[:8])) if isinstance(keys, list) else str(keys))
            if s.get("case_id"):
                bits.append(f"case_id={s['case_id']}")
        elif e["kind"] in ("md", "text"):
            bits.append("；".join(s.get("first_lines", [])[:2])[:120])
        elif e["kind"] == "csv":
            bits.append(f"行 {s.get('rows')}；表头 {s.get('header', '')[:60]}")
        elif e["kind"] == "pdf":
            bits.append(s.get("note", ""))
        summary = "；".join(b for b in bits if b).replace("|", "/")[:160]
        lines.append(f"| `{e['path']}` | {e['kind']} | {e['size']} | {summary} |")

    lines += ["", "## case.json 摘要", ""]
    if isinstance(case, dict) and case:
        lines.append("- 顶层键：" + ", ".join(list(case.keys())[:40]))
        if contract.get("raw") is not None:
            lines.append("- output_contract 原文：" + json.dumps(contract.get("raw"), ensure_ascii=False)[:600])
        figs = case.get("figures") if isinstance(case.get("figures"), list) else None
        if figs:
            lines.append(f"- case.figures：{len(figs)} 项；首项键：{', '.join(list(figs[0].keys())[:16]) if isinstance(figs[0], dict) else type(figs[0]).__name__}")
        assets = case.get("assets") if isinstance(case.get("assets"), list) else None
        if assets:
            lines.append(f"- case.assets：{len(assets)} 项；首项键：{', '.join(list(assets[0].keys())[:16]) if isinstance(assets[0], dict) else type(assets[0]).__name__}")
        style_keys = [str(k) for k in case.keys() if STYLE_KEY_RE.search(str(k))]
        if style_keys:
            lines.append("- 样式相关顶层键：" + ", ".join(style_keys))
    else:
        lines.append("- 未找到结构化的 case.json；请以 task.md 为准。")

    lines += ["", "## 图稿与素材摘要（写 spec 时逐项核对）", ""]
    for e in files:
        if e["kind"] == "svg":
            s = e.get("summary") or {}
            lines.append(f"### `{e['path']}`")
            lines.append(f"- viewBox：{s.get('viewBox')}；width/height：{s.get('width')}/{s.get('height')}；<text> {s.get('text_count', 0)} 条；<image> {s.get('image_count', 0)} 个")
            if s.get("texts"):
                lines.append("- 文本：" + "；".join(t[:60] for t in s["texts"][:20]))
            if s.get("colors"):
                lines.append("- 颜色：" + ", ".join(s["colors"]))
            if s.get("font_families"):
                lines.append("- 字体：" + "；".join(s["font_families"][:5]))
            lines.append("")
        elif e["kind"] in ("png", "jpeg", "webp"):
            s = e.get("summary") or {}
            lines.append(f"- 位图 `{e['path']}`：{s.get('width')}×{s.get('height')}（位图无法直接读出对象，请以 task.md/对象说明为准）")
    if task_text:
        hexes = sorted(set(re.findall(r"#[0-9a-fA-F]{6}\b", task_text)))
        hints = [ln.strip()[:200] for ln in task_text.splitlines() if HINT_LINE_RE.search(ln)]
        if hexes:
            lines += ["", "## task.md 中的颜色线索", "", "- " + "、".join(hexes[:16])]
        if hints:
            lines += ["", "## task.md 中与样式相关的行", ""] + [f"- {h}" for h in hints[:12]]

    lines += ["", "## 下一步（默认路径）", "",
              "1. 读 `/input/task.md` 与 case.json，核对 case_id、图稿清单、对象/素材与样式要求。",
              "2. 以 `spec.skeleton.json` 为起点写 `/app/work/spec.json`（完整字段见 Skill 的 `examples/spec_reference.md`）。",
              "3. `python /skills/weekly-skill/scripts/render_series.py --spec /app/work/spec.json --out /app/output`",
              "4. `python /skills/weekly-skill/scripts/validate_series.py --spec /app/work/spec.json --out /app/output`",
              "5. 按 `qa_report.json` 的 FAIL/WARN 修正 spec 或补充 `contract_values.json`，再看 `result.json.status`。", ""]
    return "\n".join(lines)


def build_checklist(contract: dict) -> str:
    lines = ["# output_contract 清单（intake_inputs.py 自动解析）", ""]
    if not contract.get("fields") and not contract.get("files"):
        lines.append("- 未识别到 output_contract；请检查 case.json/task.md 是否另有要求。")
        return "\n".join(lines) + "\n"
    lines.append("## result.json 必须出现的字段（顶层）")
    lines.append("")
    lines.append("| 字段 | 类型 | 说明 |")
    lines.append("|---|---|---|")
    for f in contract.get("fields", []):
        lines.append(f"| `{f['name']}` | {f.get('type') or '（未声明）'} | {(f.get('description') or '').replace('|', '/')[:160]} |")
    lines += ["", "## output_contract 要求的文件（相对输出目录）", ""]
    if contract.get("files"):
        for pat in contract["files"]:
            lines.append(f"- `{pat}`（渲染与校验会自动检查是否真实存在）")
    else:
        lines.append("- （未声明文件模式）")
    lines += ["", "## 填充规则", "",
              "- `validate_series.py` 会按字段名自动填充常见字段：figure/figures→图稿路径列表；style→style.json；",
              "  asset→asset_map.json；prompt→提示词列表；qa/check→qa_report.json；manifest→figure_manifest.json；",
              "  status→complete/partial/failed；uncertainty/limitations→限制列表；caption/summary→系列摘要；case_id→case_id。",
              "- 字段名为约定之外的语义时，请把值写进 `/app/work/contract_values.json`（JSON 对象：字段名 → 值），然后运行：",
              "  `python /skills/weekly-skill/scripts/validate_series.py --spec /app/work/spec.json --out /app/output "
              "--contract-values /app/work/contract_values.json`",
              "- 字段值为 null 时校验会给出 WARN；缺字段则是 FAIL。不要为了消 WARN 编造内容。", ""]
    return "\n".join(lines)


def run_intake(input_dir, work_dir) -> dict:
    input_dir = Path(input_dir)
    work_dir = Path(work_dir)
    if not input_dir.is_dir():
        raise C.SpecError(f"输入目录不存在：{input_dir}")
    C.ensure_dir(work_dir)
    inv = scan_inputs(input_dir)
    parsed = {}
    for e in inv["files"]:
        if e["kind"] == "json":
            try:
                parsed[e["path"]] = C.load_json(input_dir / e["path"], "输入 JSON")
            except C.SpecError:
                continue
    case_rel, case = _pick_case(inv["files"], parsed)
    task_rel = next((e["path"] for e in inv["files"] if Path(e["path"]).name.lower() in ("task.md", "task.txt")), None)
    task_text = ""
    if task_rel:
        try:
            task_text = (input_dir / task_rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            task_text = ""
    elif case is None:
        for e in inv["files"]:
            if e["kind"] in ("markdown", "text"):
                try:
                    task_text += (input_dir / e["path"]).read_text(encoding="utf-8", errors="replace") + "\n"
                except OSError:
                    pass
    refs = _collect_refs(parsed, input_dir)
    skeleton = build_skeleton(case or {}, inv["files"], refs, task_text)
    contract = C.normalize_contract(skeleton.get("output_contract"))
    inventory = {
        "schema": "series-input-inventory/1.0", "skill": C.SKILL_NAME, "skill_version": VERSION,
        "generated_at": C.now_utc(), "input_dir": str(input_dir), "work_dir": str(work_dir),
        "files": inv["files"], "warnings": inv["warnings"],
        "case_file": case_rel, "task_file": task_rel,
        "case_top_keys": list(case.keys())[:60] if isinstance(case, dict) else None,
        "contract_fields": contract.get("fields", []), "contract_files": contract.get("files", []),
        "references": refs, "task_hex_colors": sorted(set(re.findall(r"#[0-9a-fA-F]{6}\b", task_text)))[:20],
    }
    C.write_json(work_dir / "input_inventory.json", inventory)
    C.write_text(work_dir / "input_digest.md", build_digest(inventory, case_rel, case or {}, skeleton, contract, task_text))
    C.write_json(work_dir / "spec.skeleton.json", skeleton)
    C.write_text(work_dir / "contract_checklist.md", build_checklist(contract))
    return {"inventory": inventory, "skeleton": skeleton, "contract": contract,
            "files_written": ["input_inventory.json", "input_digest.md", "spec.skeleton.json", "contract_checklist.md"]}


def _self_test() -> int:
    checks = []

    def ok(cond, label):
        checks.append(bool(cond))
        if not cond:
            print(f"  FAIL: {label}")

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        inp = td / "input"
        (inp / "assets").mkdir(parents=True)
        (inp / "figures").mkdir(parents=True)
        (inp / "assets" / "icon-a.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><circle cx="20" cy="20" r="16" fill="#2563eb"/></svg>',
            encoding="utf-8")
        (inp / "figures" / "fig1.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200" viewBox="0 0 300 200">'
            '<rect x="10" y="10" width="80" height="40" fill="#aa0000"/>'
            '<text x="20" y="90" font-size="14">Node A</text><text x="20" y="120" font-size="14">Node B</text></svg>',
            encoding="utf-8")
        (inp / "task.md").write_text("# 系列图任务\n配色：主色 #2563EB，辅助 #0D9488；字体 Arial。\n", encoding="utf-8")
        case = {
            "case_id": "intake-selftest",
            "title": "自检案例",
            "output_contract": {"figure_paths": {"type": "array"}, "style_config_path": {"type": "string"},
                                "status": {"type": "string"}},
            "style_requirements": {"palette": ["#2563EB", "#0D9488"], "font": "Arial"},
            "assets": [{"id": "icon-a", "file": "assets/icon-a.svg", "object": "颗粒", "required_count": 2}],
            "figures": [{"id": "fig1", "title": "图 1", "objects": [
                {"id": "o1", "label": "颗粒", "asset": "icon-a", "color": "primary"},
                {"id": "o2", "label": "基底"}]}],
        }
        C.write_json(inp / "case.json", case)
        work = td / "work"
        r = run_intake(inp, work)
        for name in ("input_inventory.json", "input_digest.md", "spec.skeleton.json", "contract_checklist.md"):
            ok((work / name).is_file(), f"{name} written")
        inv = C.load_json(work / "input_inventory.json")
        ok(inv.get("case_file") == "case.json", "case file detected")
        ok([f["name"] for f in inv["contract_fields"]] == ["figure_paths", "style_config_path", "status"], "contract fields parsed")
        sk = C.load_json(work / "spec.skeleton.json")
        ok(sk["case_id"] == "intake-selftest", "skeleton case_id")
        ok(sk["assets"] and sk["assets"][0]["id"] == "icon-a" and sk["assets"][0]["required_count"] == 2, "skeleton assets mapped")
        fig = sk["figures"][0]
        ok(fig["id"] == "fig1" and len(fig["objects"]) == 2 and fig["objects"][0]["kind"] == "asset", "skeleton figures mapped")
        ok(fig["objects"][0]["asset"] == "icon-a" and fig["objects"][1]["kind"] == "node", "skeleton objects mapped")
        ok(sk["style_requirements"].get("palette") == ["#2563EB", "#0D9488"], "skeleton style mapped")
        digest = (work / "input_digest.md").read_text(encoding="utf-8")
        ok("Node A" in digest and "icon-a.svg" in digest, "digest lists svg text and files")
        checklist = (work / "contract_checklist.md").read_text(encoding="utf-8")
        ok("figure_paths" in checklist and "contract_values" in checklist, "checklist written")

        # 无 case.json 的纯图稿目录
        inp2 = td / "input2"
        (inp2 / "figures").mkdir(parents=True)
        (inp2 / "figures" / "a.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><text x="1" y="5">Hi</text></svg>', encoding="utf-8")
        (inp2 / "notes.txt").write_text("按 Arial 字体、主色 #123456 统一。\n", encoding="utf-8")
        work2 = td / "work2"
        r2 = run_intake(inp2, work2)
        sk2 = C.load_json(work2 / "spec.skeleton.json")
        ok(sk2["figures"] and sk2["figures"][0]["mode"] == "restyle" and sk2["figures"][0]["source_svg"] == "figures/a.svg",
           "fallback figure mode restyle")
        ok("Hi" in (work2 / "input_digest.md").read_text(encoding="utf-8"), "fallback digest")

        # 缺 JSON 字段的异常输入不崩
        inp3 = td / "input3"
        inp3.mkdir()
        (inp3 / "case.json").write_text("{bad json", encoding="utf-8")
        work3 = td / "work3"
        r3 = run_intake(inp3, work3)
        ok((work3 / "spec.skeleton.json").is_file(), "bad json tolerated")

    passed = sum(1 for c in checks if c)
    if passed == len(checks):
        print(f"SELF-TEST OK intake_inputs {VERSION} ({passed}/{len(checks)} checks passed)")
        return 0
    print(f"SELF-TEST FAILED intake_inputs {VERSION} ({passed}/{len(checks)})")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="intake_inputs.py",
        description="清点输入目录，生成输入摘要、spec 骨架与 output_contract 清单（写入 --work）")
    ap.add_argument("--input", default="/input", help="输入目录（默认 /input）")
    ap.add_argument("--work", default="/app/work", help="工作目录，写摘要与骨架（默认 /app/work）")
    ap.add_argument("--self-test", action="store_true", help="运行内置自检，退出码 0 表示通过")
    ap.add_argument("--version", action="store_true", help="打印版本号")
    args = ap.parse_args()
    if args.version:
        print(f"{C.SKILL_NAME} intake_inputs {VERSION}")
        return 0
    if args.self_test:
        return _self_test()
    try:
        r = run_intake(args.input, args.work)
    except C.SpecError as exc:
        print(f"[intake_inputs] 失败：{exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"[intake_inputs] 内部错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    sk = r["skeleton"]
    print(f"[intake_inputs] 已写：{Path(args.work) / 'input_inventory.json'}、input_digest.md、spec.skeleton.json、contract_checklist.md")
    print(f"[intake_inputs] 文件 {len(r['inventory']['files'])} 个；case_id={sk.get('case_id') or '（未识别）'}；"
          f"骨架里的图稿 {len(sk.get('figures', []))} 张、素材 {len(sk.get('assets', []))} 个；"
          f"contract 字段 {len(r['contract'].get('fields', []))} 个")
    print("[intake_inputs] 下一步：读 input_digest.md 与 /input/task.md，按 examples/spec_reference.md 写 /app/work/spec.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
