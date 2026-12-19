#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""render_series.py — 系列图主入口：锁定样式/素材 → 渲染 SVG + PNG 预览 + 生图提示词 + manifest + result.json。

默认路径（平台运行时）：
    python /skills/weekly-skill/scripts/render_series.py --spec /app/work/spec.json --out /app/output

行为约定：
  * 首次运行：从 spec.style_requirements 生成 style.json（含 style_lock_sha256），建立 asset_map.json，
    校验并登记对象→颜色角色映射，然后渲染 spec.figures 中的每张图。
  * 再次运行：复用已锁定的 style.json（spec 里的 style_requirements 不再生效，除非加 --new-style），
    新增的素材/对象角色被追加进 asset_map.json / style.json.object_roles（不改锁）。
  * build 模式：按 objects/relations/groups 确定性生成可编辑 SVG；restyle 模式：保留已有 SVG 的几何与文字，
    只把颜色/字体/描边对齐到锁定样式；image 模式：原图原样嵌入统一外框与标题。
  * PNG 预览优先级：cairosvg → rsvg-convert/inkscape/magick → Pillow 直绘（含内置 SVG 子集光栅化）；
    全都不可用时只交付 SVG，并在 result.json.limitations 如实说明。--no-png 可跳过。
"""
from __future__ import annotations

import argparse
import copy
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import series_core as C
import series_render as R

VERSION = C.VERSION


# ---------------------------------------------------------------------------
# 环境与栅格化
# ---------------------------------------------------------------------------

def rasterize_png(svg_text, svg_path, png_path, W, H, scale, model, style):
    """尝试把 SVG 栅格化为 PNG；返回 {method,width,height,scale,approximations} 或 {error}。"""
    png_path = Path(png_path)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    errors = []
    Wp, Hp = int(round(W * scale)), int(round(H * scale))
    rast = C.find_rasterizers()
    if rast.get("cairosvg"):
        try:
            import cairosvg
            cairosvg.svg2png(bytestring=svg_text.encode("utf-8"), write_to=str(png_path), output_width=Wp, output_height=Hp)
            if png_path.is_file() and png_path.stat().st_size > 0:
                return {"method": "cairosvg", "width": Wp, "height": Hp, "scale": scale, "approximations": []}
        except Exception as exc:  # noqa: BLE001
            errors.append(f"cairosvg: {exc}")
    for cli in rast.get("cli", []):
        name = cli["name"]
        try:
            if name == "rsvg-convert":
                cmd = [cli["path"], "-w", str(Wp), "-h", str(Hp), "-o", str(png_path), str(svg_path)]
            elif name == "inkscape":
                cmd = [cli["path"], str(svg_path), "--export-type=png", f"--export-filename={png_path}",
                       f"--export-width={Wp}", f"--export-height={Hp}"]
            elif name == "magick":
                cmd = [cli["path"], "-background", "none", "-density", "192", str(svg_path),
                       "-resize", f"{Wp}x{Hp}", str(png_path)]
            else:
                continue
            subprocess.run(cmd, capture_output=True, timeout=180, check=False)
            if png_path.is_file() and png_path.stat().st_size > 0:
                return {"method": name, "width": Wp, "height": Hp, "scale": scale, "approximations": []}
            errors.append(f"{name}: 未产出文件")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")
    if model is not None:
        try:
            return R.render_png_pillow(model, style, png_path, scale)
        except R.PreviewUnavailable as exc:
            errors.append(f"pillow: {exc}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"pillow: {type(exc).__name__}: {exc}")
    # 最后的兜底：内置 SVG 子集光栅化器（restyle 模式没有结构化模型时也能给出预览）
    try:
        import svg_raster as SR
        img2 = SR.rasterize_svg_text(svg_text, Wp, Hp, supersample=1, fonts=C.find_fonts())
        img2.save(png_path, format="PNG", optimize=True)
        notes = list(img2.info.get("raster_notes") or [])
        return {"method": "svg_raster", "width": img2.width, "height": img2.height, "scale": scale,
                "approximations": ["PNG 预览由内置 SVG 子集光栅化器生成（不支持渐变/滤镜/虚线/marker 箭头/旋转位图），仅作结构预览"] + notes}
    except Exception as exc:  # noqa: BLE001
        errors.append(f"svg_raster: {exc}")
    if png_path.exists():
        try:
            png_path.unlink()
        except OSError:
            pass
    return {"error": "；".join(errors) or "环境里没有可用的 SVG 栅格化工具（cairosvg / rsvg-convert / inkscape / magick / Pillow）"}


# ---------------------------------------------------------------------------
# 样式与素材准备
# ---------------------------------------------------------------------------

def new_manifest(spec: dict, png_scale: float) -> dict:
    return {
        "schema": C.SCHEMA_MANIFEST, "skill": C.SKILL_NAME, "skill_version": VERSION,
        "case_id": spec.get("case_id") or "",
        "series": spec.get("series") or {},
        "outputs": {"figure_dir": (spec.get("outputs") or {}).get("figure_dir", "figures"),
                    "prompts_dir": "prompts", "png_scale": png_scale},
        "output_contract": spec.get("output_contract"),
        "style_lock_sha256": None, "figures": [], "issues": [],
        "created_at": C.now_utc(), "updated_at": C.now_utc(),
    }


def prepare_series(spec: dict, spec_path: Path, out_dir: Path, input_roots: list, new_style: bool = False) -> dict:
    """锁定/复用 style.json 与 asset_map.json；返回上下文。"""
    out_dir = C.ensure_dir(out_dir)
    spec_path = Path(spec_path)
    style_path = out_dir / "style.json"
    am_path = out_dir / "asset_map.json"
    existing_style = None
    if style_path.is_file():
        existing_style = C.load_json(style_path, "style.json")
        ok, expected, stored = C.verify_style_lock(existing_style)
        if not ok:
            raise C.SpecError(
                "style.json 的 style_lock_sha256 与文件内容不一致（文件被改动或损坏）。"
                "请恢复锁定文件；确需重新定样式时加 --new-style 重新生成版本。")
    spec_eff = copy.deepcopy(spec)
    declared = [a for a in (spec.get("assets") or []) if isinstance(a, dict)]
    declared_ids = set()
    for a in declared:
        aid = a.get("id")
        if not aid and (a.get("file") or a.get("path")):
            aid = Path(str(a.get("file") or a.get("path"))).stem
        if aid:
            declared_ids.add(str(aid))
    auto = [a for a in R.collect_referenced_assets(spec) if a["id"] not in declared_ids]
    spec_eff["assets"] = declared + auto

    style, style_notes = C.build_style(spec_eff, spec_path, existing_style, new_style)
    role_notes = R.assign_object_roles(spec, style)
    C.set_style_lock(style)

    existing_map = C.load_json(am_path, "asset_map.json") if am_path.is_file() else None
    asset_map, asset_errors, asset_notes = C.build_asset_map(spec_eff, spec_path.parent, input_roots, existing_map)
    asset_map = C.copy_asset_files(asset_map, out_dir)
    asset_map.pop("assets_by_id", None)
    C.write_json(style_path, style)
    C.write_json(am_path, asset_map)
    asset_map["assets_by_id"] = {a["id"]: a for a in asset_map.get("assets", [])}
    return {
        "spec_eff": spec_eff, "style": style, "style_notes": style_notes, "role_notes": role_notes,
        "asset_map": asset_map, "asset_errors": asset_errors, "asset_notes": asset_notes,
        "existing_style": bool(existing_style),
    }


# ---------------------------------------------------------------------------
# 单图渲染与落盘
# ---------------------------------------------------------------------------

def render_and_write(figure: dict, ctx: dict, out_dir: Path, no_png: bool = False, png_scale: float = 2.0) -> tuple:
    """渲染一张图并写出 SVG / prompt / PNG；返回 (manifest_entry, prompt_struct)。"""
    out_dir = Path(out_dir)
    style = ctx["style"]
    fid = str(figure.get("id"))
    stem = R.figure_stem(figure)
    figure_dir = ctx.get("figure_dir", "figures")
    svg_rel = f"{figure_dir}/{stem}.svg"
    png_rel = f"{figure_dir}/{stem}.png"
    prompt_rel = f"prompts/{stem}.prompt.md"
    png_path = out_dir / png_rel
    res = R.render_figure(figure, ctx)
    C.write_text(out_dir / svg_rel, res["svg"])
    C.write_text(out_dir / prompt_rel, res["prompt"])
    png_info = None
    png_written = False
    if not no_png:
        W, H = R.svg_canvas_size(res["svg"])
        if not W or not H:
            mc = (res["model"] or {}).get("canvas") or {}
            W, H = mc.get("width"), mc.get("height")
        if W and H:
            png_info = rasterize_png(res["svg"], out_dir / svg_rel, png_path, W, H, png_scale, res["model"], style)
        else:
            png_info = {"error": "无法从 SVG 根元素确定画布尺寸"}
        png_written = bool(png_info and not png_info.get("error") and png_path.is_file())
    if not png_written and png_path.exists():
        # 避免留下与当前 SVG 不一致的旧预览
        try:
            png_path.unlink()
        except OSError:
            pass
    info = res["info"]
    approx = []
    if png_info:
        for x in png_info.get("approximations") or []:
            if x not in approx:
                approx.append(x)
    for x in info.get("preview_approximations") or []:
        if x not in approx:
            approx.append(x)
    entry = {
        "id": fid, "mode": info["mode"], "stem": stem,
        "title": figure.get("title"), "subtitle": figure.get("subtitle"), "caption": figure.get("caption"),
        "canvas": info.get("canvas"),
        "svg": svg_rel, "png": png_rel if png_written else None, "prompt": prompt_rel,
        "svg_sha256": C.sha256_text(res["svg"]),
        "png_sha256": C.sha256_file(png_path) if png_written else None,
        "objects": info.get("objects", []), "relations": info.get("relations", []),
        "assets_used": info.get("assets_used", []),
        "required_labels": info.get("required_labels", []),
        "texts": info.get("texts", []),
        "preserve": info.get("preserve", []),
        "content": {"objects": len(info.get("objects", [])), "relations": len(info.get("relations", [])),
                    "texts": len(info.get("texts", []))},
        "restyle": info.get("restyle"), "image": info.get("image"),
        "preview": png_info, "preview_approximations": approx,
        "issues": info.get("issues", []),
        "rendered_at": C.now_utc(),
    }
    return entry, res["prompt_struct"]


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def render_series_pipeline(spec_path, out_dir, input_root: str = "/input", no_png: bool = False,
                           new_style: bool = False) -> dict:
    spec_path = Path(spec_path)
    out_dir = Path(out_dir)
    spec = C.load_json(spec_path, "spec 文件")
    errors = R.validate_spec(spec)
    if errors:
        raise C.SpecError("spec 校验失败：\n  - " + "\n  - ".join(errors))
    input_roots = []
    for cand in (Path(input_root) if input_root else None, Path("/input"), spec_path.parent):
        if cand and cand.exists() and cand.resolve() not in [p.resolve() for p in input_roots]:
            input_roots.append(cand)
    prep = prepare_series(spec, spec_path, out_dir, input_roots, new_style)
    spec_eff = prep["spec_eff"]
    style = prep["style"]
    asset_map = prep["asset_map"]
    figure_dir = (spec_eff.get("outputs") or {}).get("figure_dir", "figures")
    png_scale = float((spec_eff.get("outputs") or {}).get("png_scale") or style.get("canvas", {}).get("preview_scale", 2))
    ctx = {
        "style": style, "asset_map": asset_map,
        "series_id": (spec_eff.get("series") or {}).get("id", ""),
        "object_roles": style.get("object_roles", {}),
        "bases": [spec_path.parent] + input_roots,
        "figure_dir": figure_dir,
    }
    manifest_path = out_dir / "figure_manifest.json"
    if manifest_path.is_file():
        try:
            manifest = C.load_json(manifest_path, "figure_manifest.json")
        except C.SpecError:
            manifest = new_manifest(spec_eff, png_scale)
    else:
        manifest = new_manifest(spec_eff, png_scale)
    manifest["case_id"] = spec_eff.get("case_id") or manifest.get("case_id") or ""
    manifest["series"] = spec_eff.get("series") or manifest.get("series") or {}
    manifest["output_contract"] = spec_eff.get("output_contract")
    manifest["outputs"] = {"figure_dir": figure_dir, "prompts_dir": "prompts", "png_scale": png_scale}
    manifest["style_lock_sha256"] = style["style_lock_sha256"]
    by_id = {f["id"]: f for f in manifest.get("figures", []) if f.get("id")}

    pack_path = out_dir / "prompts" / "prompt_pack.json"
    pack = {}
    if pack_path.is_file():
        try:
            pack = C.load_json(pack_path, "prompt_pack.json")
        except C.SpecError:
            pack = {}
    pack_entries = {p.get("figure_id"): p for p in pack.get("prompts", []) if p.get("figure_id")}

    rendered, errors_list = [], []

    def _drop_stale(fig):
        try:
            stem = R.figure_stem(fig) if isinstance(fig, dict) else str(fig.get("id") if isinstance(fig, dict) else "figure")
            for rel in (f"{figure_dir}/{stem}.svg", f"{figure_dir}/{stem}.png", f"prompts/{stem}.prompt.md"):
                p = out_dir / rel
                if p.is_file():
                    p.unlink()
        except Exception:  # noqa: BLE001
            pass

    for fig in spec_eff.get("figures", []):
        fid = str(fig.get("id"))
        try:
            entry, pstruct = render_and_write(fig, ctx, out_dir, no_png=no_png, png_scale=png_scale)
            by_id[fid] = entry
            pack_entries[fid] = pstruct
            rendered.append(fid)
        except C.SpecError as exc:
            msg = str(exc)
            errors_list.append(f"图 {fid}：{msg}")
            _drop_stale(fig)
            by_id[fid] = {"id": fid, "mode": (fig.get("mode") if isinstance(fig, dict) else None) or "unknown",
                          "error": msg, "svg": None, "png": None, "prompt": None,
                          "required_labels": [], "texts": [], "assets_used": [], "issues": [msg]}
        except Exception as exc:  # noqa: BLE001
            msg = f"{type(exc).__name__}: {exc}"
            errors_list.append(f"图 {fid}：内部错误 {msg}")
            _drop_stale(fig)
            by_id[fid] = {"id": fid, "mode": (fig.get("mode") if isinstance(fig, dict) else None) or "unknown",
                          "error": f"内部错误 {msg}", "svg": None, "png": None, "prompt": None,
                          "required_labels": [], "texts": [], "assets_used": [], "issues": [f"内部错误 {msg}"]}

    ordered_ids = [str(f.get("id")) for f in spec_eff.get("figures", [])]
    ordered = [by_id[i] for i in ordered_ids if i in by_id]
    ordered += [f for fid, f in by_id.items() if fid not in ordered_ids]
    manifest["figures"] = ordered
    manifest["issues"] = errors_list
    manifest["style_lock_sha256"] = style["style_lock_sha256"]
    manifest["updated_at"] = C.now_utc()
    manifest["counts"] = {
        "figures": sum(1 for f in ordered if f.get("svg")),
        "svg": sum(1 for f in ordered if f.get("svg")),
        "png": sum(1 for f in ordered if f.get("png")),
        "errors": sum(1 for f in ordered if f.get("error")),
    }
    asset_map = C.update_asset_usage(asset_map, manifest)
    asset_map.pop("assets_by_id", None)
    C.write_json(out_dir / "asset_map.json", asset_map)
    asset_map["assets_by_id"] = {a["id"]: a for a in asset_map.get("assets", [])}
    C.write_json(manifest_path, manifest)

    pack = {
        "schema": C.SCHEMA_PROMPTS, "skill": C.SKILL_NAME, "skill_version": VERSION,
        "series_id": (spec_eff.get("series") or {}).get("id", ""),
        "style_lock_sha256": style["style_lock_sha256"],
        "style_brief": "prompts/series_style_brief.md",
        "prompts": [pack_entries[fid] for fid in ordered_ids if fid in pack_entries]
                    + [p for fid, p in pack_entries.items() if fid not in ordered_ids],
        "updated_at": C.now_utc(),
    }
    C.write_text(out_dir / "prompts" / "prompt_pack.json", json.dumps(pack, ensure_ascii=False, indent=2) + "\n")
    C.write_text(out_dir / "prompts" / "series_style_brief.md", R.build_series_style_brief(style, spec_eff, ctx))

    env = C.probe_environment()
    result = C.assemble_result(spec_eff, out_dir, manifest, style, asset_map, qa=None, environment=env)
    result["render"] = {
        "style_notes": prep["style_notes"], "role_notes": prep["role_notes"],
        "asset_notes": prep["asset_notes"], "asset_errors": prep["asset_errors"],
        "rendered": rendered, "errors": errors_list, "no_png": bool(no_png),
        "new_style": bool(new_style),
    }
    C.write_json(out_dir / "result.json", result)
    return {"result": result, "manifest": manifest, "style": style, "asset_map": asset_map,
            "prep": prep, "errors": errors_list, "rendered": rendered, "out_dir": out_dir}


def _self_test() -> int:
    checks = []

    def ok(cond, label):
        checks.append(bool(cond))
        if not cond:
            print(f"  FAIL: {label}")

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        case = td / "case"
        (case / "assets").mkdir(parents=True)
        (case / "assets" / "ic.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><circle cx="16" cy="16" r="14" fill="#2563eb"/></svg>',
            encoding="utf-8")
        (case / "src.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="320" height="200" viewBox="0 0 320 200">'
            '<rect x="10" y="10" width="80" height="40" fill="#aa0000"/>'
            '<text x="20" y="90" font-size="14" fill="#222222">Old A</text>'
            '<text x="20" y="120" font-size="14" fill="#222222">Old B</text></svg>', encoding="utf-8")
        spec = {
            "case_id": "selftest-render",
            "series": {"id": "st", "title": "自检系列"},
            "assets": [{"id": "ic", "file": "assets/ic.svg", "object": "颗粒", "required_count": 1}],
            "figures": [
                {"id": "f1", "title": "图 1", "objects": [
                    {"id": "a", "label": "颗粒", "kind": "asset", "asset": "ic"},
                    {"id": "b", "label": "基底", "kind": "node"}],
                 "relations": [{"from": "a", "to": "b", "label": "连接"}]},
                {"id": "f2", "mode": "restyle", "source_svg": "src.svg",
                 "color_map": {"#aa0000": "primary"}},
                {"id": "f3", "mode": "image", "source_image": "src.svg", "title": "原图"},
            ],
            "style_requirements": {"palette": ["#2563EB", "#0D9488"], "font": "Arial"},
            "output_contract": {"figure_paths": {"type": "array"}, "style_config_path": {"type": "string"},
                                "status": {"type": "string"}, "uncertainty": {"type": "array"}},
        }
        spec_path = case / "spec.json"
        C.write_json(spec_path, spec)
        out = td / "out"
        r = render_series_pipeline(spec_path, out, input_root=str(case), no_png=False, new_style=False)
        ok((out / "figures" / "f1.svg").is_file() and (out / "figures" / "f2.svg").is_file()
           and (out / "figures" / "f3.svg").is_file(), "3 svg files written")
        ok((out / "style.json").is_file() and (out / "asset_map.json").is_file(), "style and asset map written")
        ok((out / "prompts" / "f1.prompt.md").is_file() and (out / "prompts" / "prompt_pack.json").is_file(), "prompts written")
        ok((out / "figure_manifest.json").is_file() and (out / "result.json").is_file(), "manifest/result written")
        res = C.load_json(out / "result.json")
        ok(res.get("case_id") == "selftest-render", "result case_id")
        ok(isinstance(res.get("figure_paths"), list) and any(x.endswith(".svg") for x in res["figure_paths"]), "contract figure_paths")
        ok(res.get("style_config_path") == "style.json" and res.get("status") == "partial", "contract style path + pending status")
        style1 = C.load_json(out / "style.json")
        lock1 = style1["style_lock_sha256"]
        ok(C.verify_style_lock(style1)[0], "style lock valid")

        # 二次运行：样式复用（锁不变）
        spec2 = copy.deepcopy(spec)
        spec2["style_requirements"] = {"palette": ["#000000"], "font": "Times New Roman"}
        C.write_json(spec_path, spec2)
        render_series_pipeline(spec_path, out, input_root=str(case), no_png=True, new_style=False)
        style2 = C.load_json(out / "style.json")
        ok(style2["style_lock_sha256"] == lock1, "style reused on second run")
        ok(style2["palette"]["primary"] == "#2563eb", "style requirements ignored after lock")

        # --new-style：生成新版本
        render_series_pipeline(spec_path, out, input_root=str(case), no_png=True, new_style=True)
        style3 = C.load_json(out / "style.json")
        ok(style3["version"] == 2 and style3["style_lock_sha256"] != lock1, "new style version")
        ok(style3["palette"]["primary"] == "#000000", "new style applied requirements")

        # 缺失素材：仍然出图并写限制
        out2 = td / "out2"
        spec3 = copy.deepcopy(spec)
        spec3["assets"] = [{"id": "ic", "file": "assets/missing.svg", "object": "颗粒", "required_count": 1}]
        C.write_json(spec_path, spec3)
        r3 = render_series_pipeline(spec_path, out2, input_root=str(case), no_png=True, new_style=False)
        m3 = C.load_json(out2 / "figure_manifest.json")
        ok(any("missing.svg" in x for x in r3["prep"]["asset_errors"]), "missing asset reported")
        ok(any("素材" in x for x in C.load_json(out2 / "result.json").get("limitations", [])), "missing asset in limitations")
        ok(m3["figures"][0]["svg"] is not None, "figure still rendered with placeholder")

        # spec 校验失败 → 抛出
        C.write_json(spec_path, {"figures": [{"id": "x", "objects": []}]})
        try:
            render_series_pipeline(spec_path, td / "out3", input_root=str(case), no_png=True)
            ok(False, "invalid spec rejected")
        except C.SpecError:
            ok(True, "invalid spec rejected")

    passed = sum(1 for c in checks if c)
    if passed == len(checks):
        print(f"SELF-TEST OK render_series {VERSION} ({passed}/{len(checks)} checks passed)")
        return 0
    print(f"SELF-TEST FAILED render_series {VERSION} ({passed}/{len(checks)})")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="render_series.py",
        description="系列图渲染主入口：锁定样式与素材，生成 SVG / PNG 预览 / 生图提示词 / manifest / result.json")
    ap.add_argument("--spec", help="系列图 spec JSON 路径（必填，如 /app/work/spec.json）")
    ap.add_argument("--out", help="输出目录（必填，如 /app/output）")
    ap.add_argument("--input", default="/input", help="输入根目录，用于解析素材与路径（默认 /input）")
    ap.add_argument("--no-png", action="store_true", help="跳过 PNG 预览，只产出 SVG")
    ap.add_argument("--new-style", action="store_true", help="忽略已锁定的 style.json，按 spec 重新生成样式版本（锁会变化，需重渲染全部图稿）")
    ap.add_argument("--self-test", action="store_true", help="运行内置自检，退出码 0 表示通过")
    ap.add_argument("--version", action="store_true", help="打印版本号")
    args = ap.parse_args()
    if args.version:
        print(f"{C.SKILL_NAME} render_series {VERSION}")
        return 0
    if args.self_test:
        return _self_test()
    if not args.spec or not args.out:
        ap.print_help()
        print("\n错误：需要同时提供 --spec 与 --out", file=sys.stderr)
        return 2
    try:
        out = render_series_pipeline(args.spec, args.out, input_root=args.input,
                                     no_png=args.no_png, new_style=args.new_style)
    except C.SpecError as exc:
        print(f"[render_series] 失败：{exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"[render_series] 内部错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    res = out["result"]
    style = out["style"]
    print(f"[render_series] spec: {args.spec}")
    print(f"[render_series] 样式: style.json version={style.get('version')} lock={style.get('style_lock_sha256')}")
    print(f"[render_series] 素材: {len(out['asset_map'].get('assets', []))} 个（缺失 {len(out['prep']['asset_errors'])}）")
    for e in out["manifest"]["figures"]:
        if e.get("error"):
            print(f"  ✗ {e.get('id')}: {e['error']}")
        else:
            print(f"  ✓ {e.get('id')}: {e.get('svg')}" + (f" + {e.get('png')}" if e.get("png") else "（无 PNG）"))
    if out["errors"]:
        print("[render_series] 存在渲染问题：")
        for e in out["errors"]:
            print(f"  - {e}")
    print(f"[render_series] 已写: {Path(args.out) / 'style.json'}, asset_map.json, figure_manifest.json, "
          f"prompts/*, result.json（status={res.get('status')}，下一步运行 validate_series.py）")
    return 0 if out["rendered"] else 1


if __name__ == "__main__":
    sys.exit(main())
