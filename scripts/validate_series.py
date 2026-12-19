#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""validate_series.py — 系列图交付校验：产物齐全 / 素材对应 / 风格统一 / 内容保留 / 提示词 / output_contract。

用法（平台运行时）：
    python /skills/weekly-skill/scripts/validate_series.py --spec /app/work/spec.json --out /app/output

行为：
  * 只读真实产物（SVG 字节、style.json、asset_map.json、figure_manifest.json）逐项核对；
  * 写 qa_report.json，并把校验结论回填 result.json（status=complete/partial/failed）；
  * 退出码：0 = 无 fail（允许 warn）；2 = 报告已写但存在 fail；1 = 输入/读写错误。
  * 所有检查都基于实际数据，未做过的检查不会出现在报告里；无法测量的内容写入 limitations。

可选：
    --contract-values FILE   用 JSON 对象补充/覆盖 output_contract 字段值（字段名 → 值）。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

import series_core as C
import series_render as R

VERSION = C.VERSION
_DATA_URI_RE = re.compile(r"data:[A-Za-z0-9.+/-]+;base64,([A-Za-z0-9+/=\s]+)")


def _load_contract_values(path):
    if not path:
        return {}
    data = C.load_json(path, "contract_values 文件")
    if not isinstance(data, dict):
        raise C.SpecError("contract_values 必须是 JSON 对象（字段名 → 值）")
    return data


def _embedded_data_uri_shas(svg: str) -> set:
    out = set()
    for raw in _DATA_URI_RE.findall(svg):
        b64 = re.sub(r"\s+", "", raw)
        try:
            data = base64.b64decode(b64 + "=" * (-len(b64) % 4))
            out.add(hashlib.sha256(data).hexdigest())
        except Exception:  # noqa: BLE001
            continue
    return out


def _match_required_files(out_dir: Path, pattern: str) -> list:
    pat = str(pattern).strip()
    for prefix in ("/app/output/", "app/output/", "./"):
        if pat.startswith(prefix):
            pat = pat[len(prefix):]
    pat = pat.lstrip("/")
    if "*" in pat or "?" in pat:
        return [p for p in out_dir.glob(pat) if p.is_file()]
    p = out_dir / pat
    return [p] if p.is_file() else []


def run_validation(spec_path, out_dir, contract_values_path=None) -> dict:
    spec_path = Path(spec_path)
    out_dir = Path(out_dir)
    spec = C.load_json(spec_path, "spec 文件")
    style = C.load_json(out_dir / "style.json", "style.json")
    manifest = C.load_json(out_dir / "figure_manifest.json", "figure_manifest.json")
    asset_map = C.load_json(out_dir / "asset_map.json", "asset_map.json")
    existing_result = {}
    if (out_dir / "result.json").is_file():
        try:
            existing_result = C.load_json(out_dir / "result.json", "result.json")
        except C.SpecError:
            existing_result = {}
    overrides = _load_contract_values(contract_values_path)
    raw_contract_early = (spec.get("output_contract") if spec.get("output_contract") is not None
                          else manifest.get("output_contract"))
    contract_early = C.normalize_contract(raw_contract_early)

    checks = []

    def add(cid, level, name, detail="", evidence=None):
        checks.append({"id": cid, "level": level, "name": name, "detail": detail, "evidence": evidence or {}})

    # ---------------- 样式锁定完整性与各图审计 ----------------
    ok_lock, expected_lock, stored_lock = C.verify_style_lock(style)
    if ok_lock:
        add("S00", "pass", "style.json 锁定哈希自洽", stored_lock or "")
    else:
        add("S00", "fail", "style.json 锁定哈希自洽",
            f"文件记录的 style_lock_sha256 与内容重算不一致：stored={stored_lock} expected={expected_lock}")

    spec_figs = {str(f.get("id")): f for f in spec.get("figures", []) if isinstance(f, dict)}
    man_by_id = {str(f.get("id")): f for f in manifest.get("figures", []) if isinstance(f, dict) and f.get("id")}
    all_ids = list(spec_figs.keys()) + [fid for fid in man_by_id if fid not in spec_figs]
    audits = {}
    missing = []
    for fid in all_ids:
        e = man_by_id.get(fid)
        fig = spec_figs.get(fid)
        if e is None:
            missing.append(f"{fid}: figure_manifest.json 中缺失")
            continue
        if e.get("error"):
            missing.append(f"{fid}: 渲染失败（{e.get('error')}）")
            continue
        svg_rel = e.get("svg")
        svg_path = out_dir / svg_rel if svg_rel else None
        if not svg_path or not svg_path.is_file():
            missing.append(f"{fid}: SVG 文件缺失")
            continue
        try:
            svg = svg_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            missing.append(f"{fid}: SVG 无法读取（{exc}）")
            continue
        audits[fid] = {
            "entry": e, "fig": fig, "svg": svg, "path": svg_rel,
            "audit": C.audit_svg_style(svg, style),
            "texts": C.svg_texts(svg),
        }
    add("D01", "fail" if missing else "pass", "图稿 SVG 齐全可读",
        "；".join(missing) or f"{len(audits)} 张 SVG 可读")

    png_missing = [fid for fid, a in audits.items()
                   if not a["entry"].get("png") or not (out_dir / a["entry"]["png"]).is_file()]
    png_required = (bool((spec.get("outputs") or {}).get("require_png"))
                    or any("png" in str(x).lower() for x in contract_early.get("files", []))
                    or any("png" in str(f.get("name", "")).lower() for f in contract_early.get("fields", [])))
    if png_missing:
        add("D05", "fail" if png_required else "warn", "PNG 预览齐全",
            "缺少 PNG 预览：" + ", ".join(png_missing)
            + ("（合同要求 PNG，必须补齐栅格化环境）" if png_required else "（未要求 PNG，属预览降级，见 limitations）"))
    else:
        add("D05", "pass", "PNG 预览齐全", f"{len(audits)} 张图均有 PNG 预览")

    # ---------------- 素材 ----------------
    asset_errors = []
    for a in asset_map.get("assets", []):
        aid = a.get("id")
        if a.get("status") != "ok" or not a.get("resolved_path"):
            asset_errors.append(f"{aid}: 素材不可用（{a.get('file')}）")
            continue
        p = Path(a["resolved_path"])
        if not p.is_file():
            asset_errors.append(f"{aid}: 解析路径已不存在（{p}）")
            continue
        try:
            sha = C.sha256_file(p)
        except OSError as exc:
            asset_errors.append(f"{aid}: 读取失败（{exc}）")
            continue
        if a.get("sha256") != sha:
            asset_errors.append(f"{aid}: sha256 与 asset_map 记录不一致")
    add("A01", "fail" if asset_errors else "pass", "素材文件存在且哈希一致",
        "；".join(asset_errors) or f"{len(asset_map.get('assets', []))} 个素材均可用")

    used_by_fig = {}
    for fid, a in audits.items():
        for used in a["entry"].get("assets_used") or []:
            used_by_fig.setdefault(used.get("asset_id"), {})[fid] = int(used.get("count", 0))
    unknown_assets = [f"{fid}: 引用了 asset_map 中不存在的素材 {aid}"
                      for fid, a in audits.items()
                      for aid in [u.get("asset_id") for u in (a["entry"].get("assets_used") or [])]
                      if aid not in {x.get("id") for x in asset_map.get("assets", [])}]
    add("A02", "fail" if unknown_assets else "pass", "对象引用的素材均已登记",
        "；".join(unknown_assets) or "全部素材引用都可解析到 asset_map 条目")

    count_errors = []
    spec_ids = set(spec_figs.keys())
    declared_ids = set()
    for a0 in spec.get("assets") or []:
        if isinstance(a0, dict):
            aid0 = a0.get("id") or (Path(str(a0.get("file") or a0.get("path") or "")).stem if (a0.get("file") or a0.get("path")) else None)
            if aid0:
                declared_ids.add(str(aid0))
    for a in asset_map.get("assets", []):
        aid = a.get("id")
        full_usage = used_by_fig.get(aid, {})
        # required_count / per_figure 针对本 spec 声明的素材与图稿计数；
        # update_series 追加的图/素材不改变原案例的数量要求
        if str(aid) in declared_ids and spec_ids:
            usage = {k: v for k, v in full_usage.items() if k in spec_ids}
        else:
            usage = full_usage
        total = sum(usage.values())
        req_total = a.get("required_count")
        if req_total is not None and int(req_total) != total:
            count_errors.append(f"{aid}: 要求 {req_total} 处，实际 {total} 处")
        for fid, n in (a.get("per_figure") or {}).items():
            if spec_ids and str(fid) not in spec_ids:
                continue
            try:
                n = int(n)
            except (TypeError, ValueError):
                continue
            if int(usage.get(str(fid), 0)) != n:
                count_errors.append(f"{aid} 在图 {fid}: 要求 {n} 处，实际 {int(usage.get(str(fid), 0))} 处")
    add("A03", "fail" if count_errors else "pass", "素材数量与 required_count / per_figure 一致",
        "；".join(count_errors) or "声明的素材数量全部落实")

    unused = []
    for a in asset_map.get("assets", []):
        aid = a.get("id")
        req_total = a.get("required_count")
        total = sum(used_by_fig.get(aid, {}).values())
        if total == 0 and (req_total is None or int(req_total or 0) > 0) and a.get("status") == "ok":
            unused.append(aid)
    add("A04", "warn" if unused else "pass", "已声明素材均被使用",
        ("未被任何图稿使用的素材：" + ", ".join(unused)) if unused
        else "所有已声明素材都有使用记录（或未要求数量）")

    svg_asset_errors = []
    for fid, a in audits.items():
        e = a["entry"]
        for used in e.get("assets_used") or []:
            aid = used.get("asset_id")
            if not aid:
                continue
            cnt = len(re.findall(r'<image\b[^>]*data-asset-id="' + re.escape(str(aid)) + r'"', a["svg"], re.I))
            if cnt != int(used.get("count", 0)):
                svg_asset_errors.append(f"{fid}: 素材 {aid} 在 SVG 中出现 {cnt} 次，清单记录 {used.get('count')} 次")
            entry = next((x for x in asset_map.get("assets", []) if x.get("id") == aid), None)
            if entry and entry.get("status") == "ok" and entry.get("sha256"):
                if f'data-asset-sha256="{entry["sha256"]}"' not in a["svg"]:
                    svg_asset_errors.append(f"{fid}: 素材 {aid} 的 sha256 未写入 SVG 嵌入标记")
    add("A05", "fail" if svg_asset_errors else "pass", "SVG 内嵌素材与 asset_map 一一对应",
        "；".join(svg_asset_errors) or "每张图的素材嵌入次数与哈希均与清单一致")

    # ---------------- 风格统一 ----------------
    lock_problems = []
    for fid, a in audits.items():
        m = re.search(r"<svg\b[^>]*>", a["svg"], re.S | re.I)
        tag = m.group(0) if m else ""
        mm = re.search(r'data-style-lock="([^"]+)"', tag)
        if not mm:
            lock_problems.append(f"{fid}: 缺少 data-style-lock")
        elif mm.group(1) != style.get("style_lock_sha256"):
            lock_problems.append(f"{fid}: data-style-lock 与 style.json 不一致")
        if not ok_lock:
            lock_problems.append(f"{fid}: style.json 自身锁定哈希不自洽")
    add("S01", "fail" if lock_problems else "pass", "全部图稿带同一 style_lock",
        "；".join(lock_problems) or f"data-style-lock = {style.get('style_lock_sha256')}")

    fonts_all, colors_all, widths_all, sizes_all = set(), set(), set(), set()
    per_fig = []
    font_problems = []
    for fid, a in audits.items():
        au = a["audit"]
        fonts_all |= set(au["font_families"])
        colors_all |= set(au["colors"])
        widths_all |= set(au["stroke_widths"])
        sizes_all |= set(au["font_sizes"])
        if not au["font_family_uniform"]:
            font_problems.append(f"{fid}: {au['font_families'] or ['(未声明字体)']}")
        per_fig.append({
            "id": fid, "mode": a["entry"].get("mode"),
            "colors": au["colors"], "colors_outside_palette": au["colors_outside_palette"],
            "font_families": au["font_families"], "font_family_uniform": au["font_family_uniform"],
            "font_sizes": au["font_sizes"], "font_sizes_in_tokens": au["font_sizes_in_tokens"],
            "stroke_widths": au["stroke_widths"],
        })
    add("S02", "fail" if font_problems else "pass", "全系列字体族统一",
        "；".join(font_problems) or f"字体族：{style.get('typography', {}).get('font_family')}")

    palette_fail, palette_warn = [], []
    for fid, a in audits.items():
        au = a["audit"]
        if au["palette_ok"]:
            continue
        mode = a["entry"].get("mode")
        strict = bool((a["fig"] or {}).get("strict_palette")) if a["fig"] else (mode != "restyle")
        if mode == "restyle" and not strict:
            palette_warn.append(f"{fid}: 仍有调色板外颜色 {au['colors_outside_palette'][:8]}")
        else:
            palette_fail.append(f"{fid}: 调色板外颜色 {au['colors_outside_palette'][:8]}")
    if palette_fail or palette_warn:
        add("S03", "fail" if palette_fail else "warn", "颜色只取锁定调色板",
            "；".join(palette_fail + palette_warn))
    else:
        add("S03", "pass", "颜色只取锁定调色板", f"全系列颜色：{', '.join(sorted(colors_all))}")

    role_conflicts = []
    seen_roles = {}
    for fid, a in audits.items():
        for o in a["entry"].get("objects") or []:
            key = str(o.get("label") or "").strip()
            role = o.get("color_role")
            if not key or not role:
                continue
            if key in seen_roles and seen_roles[key] != f"{role}@{fid}" and seen_roles[key].split("@")[0] != role:
                role_conflicts.append(f"对象「{key}」颜色角色不一致：{seen_roles[key]} vs {role}@{fid}")
            else:
                seen_roles[key] = f"{role}@{fid}"
    for key, value in seen_roles.items():
        role = value.split("@")[0] if isinstance(value, str) else value
        mapped = (style.get("object_roles") or {}).get(key)
        if mapped and mapped != role:
            role_conflicts.append(f"对象「{key}」图稿颜色 {role} 与 style.object_roles 的 {mapped} 不一致")
    add("S04", "fail" if role_conflicts else "pass", "同一对象在系列图中颜色角色一致",
        "；".join(role_conflicts) or f"{len(seen_roles)} 个对象颜色角色与 style.object_roles 对齐")

    size_fail, size_warn = [], []
    for fid, a in audits.items():
        au = a["audit"]
        if au["font_sizes_in_tokens"]:
            continue
        if a["entry"].get("mode") == "restyle":
            size_warn.append(f"{fid}: 换肤后仍有非令牌字号 {au['font_sizes'][:8]}")
        else:
            size_fail.append(f"{fid}: 非令牌字号 {au['font_sizes'][:8]}")
    if size_fail or size_warn:
        add("S05", "fail" if size_fail else "warn", "字号使用锁定层级",
            "；".join(size_fail + size_warn))
    else:
        add("S05", "pass", "字号使用锁定层级", f"全系列字号：{sorted(sizes_all)}")

    if len(widths_all) > 8:
        add("S06", "warn", "描边宽度收敛", f"全系列出现 {len(widths_all)} 种描边宽度：{sorted(widths_all)[:10]}")
    else:
        add("S06", "pass", "描边宽度收敛", f"全系列描边宽度：{sorted(widths_all)}")

    # ---------------- 内容保留 ----------------
    label_missing = []
    extras = []
    title_missing = []
    count_problems = []
    preserve_problems = []
    for fid, a in audits.items():
        e = a["entry"]
        fig = a["fig"]
        actual = Counter(C.normalize_label(t) for t in a["texts"] if C.normalize_label(t))
        required = [str(x) for x in (e.get("required_labels") or []) if C.normalize_label(x)]
        expected = Counter(C.normalize_label(x) for x in required)
        miss = [lab for lab in dict.fromkeys(required) if actual.get(C.normalize_label(lab), 0) < expected[C.normalize_label(lab)]]
        if miss:
            label_missing.append(f"{fid}: 缺少 {len(miss)} 个标签（{'、'.join(miss[:6])}{' 等' if len(miss) > 6 else ''}）")
        known = Counter(C.normalize_label(t) for t in (e.get("texts") or []) if C.normalize_label(t))
        extra = actual - known
        if extra:
            extras.append(f"{fid}: {list(extra)[:5]}")
        title = str((fig or {}).get("title") or e.get("title") or "").strip()
        if title and e.get("mode") in ("build", "image"):
            if not any(C.normalize_label(t) == C.normalize_label(title) for t in a["texts"]):
                title_missing.append(f"{fid}: 标题「{title}」未出现在图稿中")
        if fig is not None and e.get("mode") == "build":
            if len(fig.get("objects") or []) != len(e.get("objects") or []):
                count_problems.append(f"{fid}: 对象数量 {len(fig.get('objects') or [])} != 渲染 {len(e.get('objects') or [])}")
            if len(fig.get("relations") or []) != len(e.get("relations") or []):
                count_problems.append(f"{fid}: 关系数量 {len(fig.get('relations') or [])} != 渲染 {len(e.get('relations') or [])}")
        mode = e.get("mode")
        if mode == "restyle":
            ri = e.get("restyle") or {}
            if ri.get("texts_equal") is not True:
                preserve_problems.append(f"{fid}: 换肤后文本不一致（{ri.get('texts_before')} → {ri.get('texts_after')}）")
            if ri.get("viewbox_before") != ri.get("viewbox_after"):
                preserve_problems.append(f"{fid}: 换肤改变了 width/height/viewBox")
        elif mode == "image":
            img = e.get("image") or {}
            shas = _embedded_data_uri_shas(a["svg"])
            if img.get("source_sha256") and img["source_sha256"] not in shas:
                preserve_problems.append(f"{fid}: 原图未被原样嵌入（sha256 不匹配）")
    add("C01", "fail" if label_missing else "pass", "规定标签逐字出现在图稿中",
        "；".join(label_missing) or "required_labels 全部命中（忽略空白差异）")
    if title_missing:
        add("C02", "fail", "图标题保留", "；".join(title_missing))
    else:
        add("C02", "pass", "图标题保留", f"{sum(1 for a in audits.values() if a['entry'].get('mode') in ('build', 'image'))} 张 build/image 图标题齐全")
    add("C03", "fail" if count_problems else "pass", "对象/关系数量与 spec 一致",
        "；".join(count_problems) or "渲染对象与关系数量与输入一致")
    add("C04", "fail" if preserve_problems else "pass", "换肤/原图模式的科学内容原样保留",
        "；".join(preserve_problems) or "restyle 文本多重集与 viewBox 不变；image 原图哈希一致")
    if extras:
        add("C05", "warn", "没有预期外文字", "；".join(extras))
    else:
        add("C05", "pass", "没有预期外文字", "图稿文字与清单记录一致")

    # ---------------- 提示词 ----------------
    prompt_problems = []
    for fid, a in audits.items():
        e = a["entry"]
        pr = e.get("prompt")
        p = out_dir / pr if pr else None
        if not p or not p.is_file():
            prompt_problems.append(f"{fid}: 缺少 prompt 文件")
            continue
        ptxt = p.read_text(encoding="utf-8", errors="replace")
        norm_prompt = C.normalize_label(ptxt)
        for lab in e.get("required_labels") or []:
            nl = C.normalize_label(lab)
            if nl and nl not in norm_prompt:
                prompt_problems.append(f"{fid}: prompt 未包含标签「{lab}」")
        used_hex = sorted(set(c.lower() for c in C.svg_colors(a["svg"])))
        hit = sum(1 for h in used_hex if h in ptxt.lower())
        if used_hex and hit < min(2, len(used_hex)):
            prompt_problems.append(f"{fid}: prompt 未写入图稿实际使用的颜色值")
        if "禁止" not in ptxt:
            prompt_problems.append(f"{fid}: prompt 缺少禁止项")
    add("P01", "fail" if prompt_problems else "pass", "每张图都有可用的生图提示词",
        "；".join(prompt_problems) or f"{len(audits)} 份提示词均含标签、颜色与禁止项")

    pack_path = out_dir / "prompts" / "prompt_pack.json"
    pack_problems = []
    if not pack_path.is_file():
        pack_problems.append("缺少 prompts/prompt_pack.json")
    else:
        try:
            pack = C.load_json(pack_path, "prompt_pack.json")
            ids = {p.get("figure_id") for p in pack.get("prompts", [])}
            for fid in audits:
                if fid not in ids:
                    pack_problems.append(f"prompt_pack 缺少 {fid}")
            if pack.get("style_lock_sha256") != style.get("style_lock_sha256"):
                pack_problems.append("prompt_pack 的 style_lock_sha256 与 style.json 不一致")
        except C.SpecError as exc:
            pack_problems.append(str(exc))
    add("P02", "fail" if pack_problems else "pass", "prompt_pack 完整且与样式锁一致",
        "；".join(pack_problems) or "prompt_pack 覆盖全部图稿")

    # ---------------- 先定 status，再组装 result，再做 result 级检查 ----------------
    def _counts():
        fails = sum(1 for c in checks if c["level"] == "fail")
        warns = sum(1 for c in checks if c["level"] == "warn")
        return fails, warns

    fails, warns = _counts()
    status = "complete" if fails == 0 else ("partial" if audits else "failed")
    env = existing_result.get("environment") or C.probe_environment()
    qa_prov = {"result_status": status, "ok": fails == 0,
               "counts": {"checks": len(checks), "errors": fails, "warnings": warns}}
    result = C.assemble_result(spec, out_dir, manifest, style, asset_map, qa=qa_prov,
                               contract_overrides=overrides, environment=env)
    contract = C.normalize_contract(spec.get("output_contract") if spec.get("output_contract") is not None
                                    else manifest.get("output_contract"))

    # D02 output_contract 字段
    if not contract.get("fields"):
        add("D02", "pass", "output_contract 字段齐全", "output_contract 未定义字段（只要求文件类产物）")
    else:
        missing_fields = [f["name"] for f in contract["fields"] if f["name"] not in result]
        null_fields = [f["name"] for f in contract["fields"] if f["name"] in result and result[f["name"]] is None]
        if missing_fields:
            add("D02", "fail", "output_contract 字段齐全", "result.json 缺少字段：" + ", ".join(missing_fields))
        elif null_fields:
            add("D02", "warn", "output_contract 字段齐全",
                "字段存在但值为 null（未映射，可在 contract_values 中给出）：" + ", ".join(null_fields))
        else:
            add("D02", "pass", "output_contract 字段齐全", f"{len(contract['fields'])} 个字段均已给出非空值")

    # D03 output_contract 要求的文件
    file_problems = []
    for pat in contract.get("files", []):
        hits = _match_required_files(out_dir, pat)
        if not hits:
            file_problems.append(f"{pat}: 未找到匹配文件")
    add("D03", "fail" if file_problems else "pass", "output_contract 要求的文件存在",
        "；".join(file_problems) or (f"{len(contract.get('files', []))} 个文件模式全部命中" if contract.get("files") else "未声明文件模式"))

    # D04 result.figures 与 manifest 对齐
    res_figs = set(result.get("figures") or [])
    expect_figs = set()
    for a in audits.values():
        expect_figs.add(a["entry"].get("svg"))
        if a["entry"].get("png") and (out_dir / a["entry"]["png"]).is_file():
            expect_figs.add(a["entry"].get("png"))
    expect_figs.discard(None)
    if expect_figs - res_figs:
        add("D04", "fail", "result.json 图稿清单与产物一致", "result.figures 缺少：" + ", ".join(sorted(expect_figs - res_figs)))
    else:
        add("D04", "pass", "result.json 图稿清单与产物一致", f"{len(res_figs)} 个图稿文件已登记")

    # R01 限制如实记录
    degrade = C.collect_limitations(manifest, asset_map, spec)
    if degrade and not result.get("limitations"):
        add("R01", "fail", "限制已如实记录", "存在降级/限制但 result.limitations 为空")
    else:
        add("R01", "pass", "限制已如实记录", f"limitations {len(result.get('limitations') or [])} 条")

    fails, warns = _counts()
    status = "complete" if fails == 0 else ("partial" if audits else "failed")

    consistency = {
        "figures": len(audits),
        "style_lock_sha256": style.get("style_lock_sha256"),
        "style_locks_match": not lock_problems,
        "font_families": sorted(fonts_all),
        "font_family_uniform": not font_problems,
        "colors_used": sorted(colors_all),
        "colors_outside_palette": sorted(colors_all - C.allowed_colors(style)),
        "stroke_widths": sorted(widths_all),
        "font_sizes": sorted(sizes_all),
        "font_sizes_in_tokens": not size_fail,
        "object_roles": style.get("object_roles", {}),
        "object_color_consistent": not role_conflicts,
        "per_figure": per_fig,
    }
    asset_usage = []
    for a in asset_map.get("assets", []):
        asset_usage.append({
            "id": a.get("id"), "file": a.get("file"), "sha256": a.get("sha256"), "kind": a.get("kind"),
            "status": a.get("status"), "required_count": a.get("required_count"),
            "per_figure": a.get("per_figure") or {}, "usage": used_by_fig.get(a.get("id"), {}),
            "copied_to": a.get("copied_to"),
        })
    content_summary = {
        "figures_checked": len(audits),
        "required_labels_total": sum(len(a["entry"].get("required_labels") or []) for a in audits.values()),
        "missing_labels": label_missing,
        "titles_missing": title_missing,
        "preserve_issues": preserve_problems,
        "extra_texts": extras,
    }
    deliverables = {
        "files": C.list_output_files(out_dir) + ["qa_report.json", "result.json"],
        "figures": [{"id": fid, "svg": a["entry"].get("svg"), "png": a["entry"].get("png"),
                     "prompt": a["entry"].get("prompt")} for fid, a in audits.items()],
        "style_config": "style.json", "asset_map": "asset_map.json",
        "figure_manifest": "figure_manifest.json", "prompt_pack": "prompts/prompt_pack.json",
    }
    qa = {
        "schema": C.SCHEMA_QA, "skill": C.SKILL_NAME, "skill_version": VERSION,
        "generated_at": C.now_utc(), "case_id": result.get("case_id"),
        "ok": fails == 0, "result_status": status,
        "counts": {"checks": len(checks), "errors": fails, "warnings": warns},
        "checks": checks,
        "series_consistency": consistency,
        "asset_usage": asset_usage,
        "content": content_summary,
        "deliverables": deliverables,
        "contract": {"fields": [f["name"] for f in contract.get("fields", [])],
                     "required_files": contract.get("files", []),
                     "contract_values_used": sorted(overrides.keys())},
    }
    qa_prov["result_status"] = status
    qa_prov["ok"] = fails == 0
    qa_prov["counts"] = {"checks": len(checks), "errors": fails, "warnings": warns}
    result = C.assemble_result(spec, out_dir, manifest, style, asset_map, qa=qa_prov,
                               contract_overrides=overrides, environment=env)
    C.write_json(out_dir / "qa_report.json", qa)
    C.write_json(out_dir / "result.json", result)
    return {"qa": qa, "result": result, "checks": checks, "status": status,
            "errors": fails, "warnings": warns, "audits": audits}


def _self_test() -> int:
    checks = []

    def ok(cond, label):
        checks.append(bool(cond))
        if not cond:
            print(f"  FAIL: {label}")

    import render_series as RS
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        case = td / "case"
        (case / "assets").mkdir(parents=True)
        (case / "assets" / "ic.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect x="2" y="2" width="28" height="28" fill="#2563eb"/></svg>',
            encoding="utf-8")
        (case / "src.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200" viewBox="0 0 300 200">'
            '<rect x="10" y="10" width="80" height="40" fill="#123456"/>'
            '<text x="20" y="90" font-size="14">Alpha</text><text x="20" y="120" font-size="14">Beta</text></svg>',
            encoding="utf-8")
        spec = {
            "case_id": "selftest-validate",
            "series": {"id": "sv", "title": "校验自检"},
            "assets": [{"id": "ic", "file": "assets/ic.svg", "object": "颗粒", "required_count": 1}],
            "figures": [
                {"id": "f1", "title": "图 1", "objects": [
                    {"id": "a", "label": "颗粒", "kind": "asset", "asset": "ic"},
                    {"id": "b", "label": "基底", "kind": "node"}],
                 "relations": [{"from": "a", "to": "b", "label": "连接"}]},
                {"id": "f2", "mode": "restyle", "source_svg": "src.svg", "color_map": {"#123456": "primary"}},
            ],
            "style_requirements": {"palette": ["#2563EB", "#0D9488"], "font": "Arial"},
            "output_contract": {"figure_paths": {"type": "array"}, "style_config_path": {"type": "string"},
                                "asset_map_path": {"type": "string"}, "status": {"type": "string"},
                                "uncertainty": {"type": "array"}, "custom_note": {"type": "string"}},
            "outputs": {"require_png": False},
        }
        spec_path = case / "spec.json"
        C.write_json(spec_path, spec)
        out = td / "out"
        RS.render_series_pipeline(spec_path, out, input_root=str(case), no_png=True)
        res = run_validation(spec_path, out)
        ok(res["status"] == "complete" and res["errors"] == 0, "clean series validates complete")
        ok(all(c["level"] != "fail" for c in res["checks"]), "no failing checks on clean series")
        ids = {c["id"] for c in res["checks"]}
        ok({"S01", "S02", "S03", "S04", "C01", "C04", "A03", "P01", "D02"} <= ids, "expected checks ran")
        result = C.load_json(out / "result.json")
        ok(result.get("status") == "complete" and result.get("custom_note"), "result status + fallback contract field")
        ok(result.get("figure_paths") == ["figures/f1.svg", "figures/f2.svg"], "contract figure paths")
        qa = C.load_json(out / "qa_report.json")
        ok(qa["ok"] is True and qa["series_consistency"]["figures"] == 2, "qa report written")

        # 破坏标签 → C01 fail
        f1 = out / "figures" / "f1.svg"
        orig = f1.read_text(encoding="utf-8")
        f1.write_text(orig.replace(">连接<", ">连接X<"), encoding="utf-8")
        res2 = run_validation(spec_path, out)
        ok(res2["status"] == "partial" and any(c["id"] == "C01" and c["level"] == "fail" for c in res2["checks"]),
           "missing label detected")
        f1.write_text(orig, encoding="utf-8")

        # 删除 SVG → D01 fail
        f2 = out / "figures" / "f2.svg"
        backup = f2.read_text(encoding="utf-8")
        f2.unlink()
        res3 = run_validation(spec_path, out)
        ok(any(c["id"] == "D01" and c["level"] == "fail" for c in res3["checks"]), "missing svg detected")
        f2.write_text(backup, encoding="utf-8")

        # 篡改 style.json → S00 fail
        style_path = out / "style.json"
        sty = C.load_json(style_path)
        sty["palette"]["primary"] = "#ff0000"
        C.write_json(style_path, sty)
        res4 = run_validation(spec_path, out)
        ok(res4["status"] != "complete" and any(c["id"] == "S00" and c["level"] == "fail" for c in res4["checks"]),
           "tampered style detected")

        # contract_values 覆盖
        out2 = td / "out2"
        RS.render_series_pipeline(spec_path, out2, input_root=str(case), no_png=True)
        cv = td / "cv.json"
        C.write_json(cv, {"custom_note": "人工补充说明", "status": "complete"})
        res5 = run_validation(spec_path, out2, contract_values_path=cv)
        r5 = C.load_json(out2 / "result.json")
        ok(res5["status"] in ("complete", "partial") and r5.get("custom_note") == "人工补充说明", "contract values override")

    passed = sum(1 for c in checks if c)
    if passed == len(checks):
        print(f"SELF-TEST OK validate_series {VERSION} ({passed}/{len(checks)} checks passed)")
        return 0
    print(f"SELF-TEST FAILED validate_series {VERSION} ({passed}/{len(checks)})")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="validate_series.py",
        description="系列图交付校验：产物齐全、素材对应、风格统一、内容保留、提示词与 output_contract；写 qa_report.json 并定稿 result.json")
    ap.add_argument("--spec", help="系列图 spec JSON 路径（必填，如 /app/work/spec.json）")
    ap.add_argument("--out", help="输出目录（必填，如 /app/output）")
    ap.add_argument("--contract-values", help="可选：JSON 文件，按字段名补充/覆盖 output_contract 字段值")
    ap.add_argument("--self-test", action="store_true", help="运行内置自检，退出码 0 表示通过")
    ap.add_argument("--version", action="store_true", help="打印版本号")
    args = ap.parse_args()
    if args.version:
        print(f"{C.SKILL_NAME} validate_series {VERSION}")
        return 0
    if args.self_test:
        return _self_test()
    if not args.spec or not args.out:
        ap.print_help()
        print("\n错误：需要同时提供 --spec 与 --out", file=sys.stderr)
        return 2
    try:
        res = run_validation(args.spec, args.out, contract_values_path=args.contract_values)
    except C.SpecError as exc:
        print(f"[validate_series] 失败：{exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"[validate_series] 内部错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    for c in res["checks"]:
        mark = {"pass": "PASS", "warn": "WARN", "fail": "FAIL"}[c["level"]]
        print(f"[{mark}] {c['id']} {c['name']}：{c['detail']}")
    print(f"[validate_series] 结果：{res['errors']} fail / {res['warnings']} warn，status={res['status']}")
    print(f"[validate_series] 已写：{Path(args.out) / 'qa_report.json'}, {Path(args.out) / 'result.json'}")
    if res["status"] != "complete":
        lim = res["result"].get("limitations") or []
        if lim:
            print("[validate_series] limitations:")
            for x in lim:
                print(f"  - {x}")
    return 0 if res["errors"] == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
