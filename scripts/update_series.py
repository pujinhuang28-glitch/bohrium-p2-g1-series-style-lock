#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""update_series.py — 在已锁定的系列图上“新增或替换一张图”，沿用已确认的素材与样式规则。

用法（平台运行时，新增图）：
    python /skills/weekly-skill/scripts/update_series.py --out /app/output --figure /app/work/new_figure.json
    python /skills/weekly-skill/scripts/update_series.py --out /app/output --figure /app/work/new_figure.json --replace fig2
    （可选 --spec /app/work/spec.json 让校验一起跑；--contract-values 传结果字段补充值）

约定：
  * 只读取 /app/output/style.json 与 asset_map.json，style_lock_sha256 必须自洽且保持不变；
  * 新图对象若复用已有对象标签，自动沿用其 color_role；新标签按 categorical 顺序补一个角色（追加进
    style.json.object_roles，不改样式锁）；
  * 新素材需在 --figure 文件中用 "assets": [...] 声明（同 spec.assets 结构）；同 id 不同内容会被拒绝；
  * 图稿 id 已存在时必须加 --replace <id>（且 id 必须一致），否则拒绝，避免静默覆盖；
  * 渲染完成后更新 figure_manifest.json、asset_map.json（用量）、prompts/prompt_pack.json 与 result.json；
    未传 --spec 时校验状态为“待校验”，建议随后运行 validate_series.py。
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
import tempfile
from pathlib import Path

import series_core as C
import series_render as R
import render_series as RS
import validate_series as VS

VERSION = C.VERSION


def update_figure(out_dir, figure_path, replace: str = None, spec_path: str = None,
                  input_root: str = "/input", no_png: bool = False, contract_values: str = None) -> dict:
    out_dir = Path(out_dir)
    figure_path = Path(figure_path)
    style_path = out_dir / "style.json"
    am_path = out_dir / "asset_map.json"
    man_path = out_dir / "figure_manifest.json"
    for p in (style_path, am_path, man_path):
        if not p.is_file():
            raise C.SpecError(f"找不到 {p}：请先运行 render_series.py 产出已锁定的系列（style.json / asset_map.json / figure_manifest.json）")
    style = C.load_json(style_path, "style.json")
    ok, expected, stored = C.verify_style_lock(style)
    if not ok:
        raise C.SpecError(f"style.json 锁定哈希不自洽（stored={stored} expected={expected}）：拒绝在被动过的样式上新增图稿")
    asset_map = C.load_json(am_path, "asset_map.json")
    manifest = C.load_json(man_path, "figure_manifest.json")

    payload = C.load_json(figure_path, "figure 文件")
    if not isinstance(payload, dict):
        raise C.SpecError("--figure 文件必须是 JSON 对象")
    if isinstance(payload.get("figures"), list):
        if len(payload["figures"]) != 1:
            raise C.SpecError("update_series 一次只新增/替换一张图：figures 数组里必须恰好有 1 个 figure")
        figure = copy.deepcopy(payload["figures"][0])
        new_assets = copy.deepcopy(payload.get("assets") or [])
    else:
        figure = copy.deepcopy(payload)
        new_assets = copy.deepcopy(payload.get("assets") or [])
    figure.pop("assets", None)
    if not isinstance(figure, dict) or not figure.get("id"):
        raise C.SpecError("figure 缺少 id")
    fid = str(figure["id"])

    existing_ids = [str(f.get("id")) for f in manifest.get("figures", []) if f.get("id")]
    if replace:
        if str(replace) != fid:
            raise C.SpecError(f"--replace {replace} 与 figure.id {fid} 不一致；替换时两者必须相同")
        if fid not in existing_ids:
            raise C.SpecError(f"--replace {fid}：现有系列中没有这个图 id（可用：{', '.join(existing_ids)}）")
    elif fid in existing_ids:
        raise C.SpecError(f"图 id {fid} 已存在；替换请加 --replace {fid}，新增请换一个 id")

    errors = R.validate_spec({"figures": [figure]})
    if errors:
        raise C.SpecError("figure 校验失败：\n  - " + "\n  - ".join(errors))

    input_roots = []
    for cand in (Path(input_root) if input_root else None, Path("/input"), figure_path.parent, out_dir):
        if cand and cand.exists() and cand.resolve() not in [p.resolve() for p in input_roots]:
            input_roots.append(cand)

    # 素材：已有的直接复用；新声明的必须成功解析并追加，冲突则拒绝
    declared = [a for a in new_assets if isinstance(a, dict)]
    declared_ids = set()
    for a in declared:
        aid = a.get("id") or (Path(str(a.get("file") or a.get("path") or "")).stem if (a.get("file") or a.get("path")) else None)
        if aid:
            declared_ids.add(str(aid))
    auto = [a for a in R.collect_referenced_assets({"figures": [figure]})
            if a["id"] not in declared_ids and a["id"] not in {str(x.get("id")) for x in asset_map.get("assets", [])}]
    spec_assets = {"series": manifest.get("series") or {}, "assets": declared + auto}
    asset_map, asset_errors, _ = C.build_asset_map(spec_assets, figure_path.parent, input_roots, asset_map)
    if asset_errors:
        raise C.SpecError("素材问题导致无法新增/替换：\n  - " + "\n  - ".join(asset_errors))
    asset_map = C.copy_asset_files(asset_map, out_dir)
    asset_map.pop("assets_by_id", None)
    C.write_json(am_path, asset_map)
    asset_map["assets_by_id"] = {a["id"]: a for a in asset_map.get("assets", [])}

    # 对象→颜色角色：已有对象保持，新对象补角色（锁不变）
    role_notes = R.assign_object_roles({"figures": [figure]}, style)
    C.set_style_lock(style)
    C.write_json(style_path, style)

    series = manifest.get("series") or {}
    figure_dir = (manifest.get("outputs") or {}).get("figure_dir", "figures")
    png_scale = float((manifest.get("outputs") or {}).get("png_scale") or style.get("canvas", {}).get("preview_scale", 2))
    ctx = {
        "style": style, "asset_map": asset_map, "series_id": series.get("id", ""),
        "object_roles": style.get("object_roles", {}),
        "bases": [figure_path.parent] + input_roots,
        "figure_dir": figure_dir,
    }
    entry, pstruct = RS.render_and_write(figure, ctx, out_dir, no_png=no_png, png_scale=png_scale)

    by_id = {str(f.get("id")): f for f in manifest.get("figures", []) if f.get("id")}
    by_id[fid] = entry
    order = [str(f.get("id")) for f in manifest.get("figures", []) if f.get("id")]
    if fid not in order:
        order.append(fid)
    manifest["figures"] = [by_id[i] for i in order if i in by_id]
    manifest["style_lock_sha256"] = style.get("style_lock_sha256")
    manifest["updated_at"] = C.now_utc()
    manifest["counts"] = {
        "figures": sum(1 for f in manifest["figures"] if f.get("svg")),
        "svg": sum(1 for f in manifest["figures"] if f.get("svg")),
        "png": sum(1 for f in manifest["figures"] if f.get("png")),
        "errors": sum(1 for f in manifest["figures"] if f.get("error")),
    }
    asset_map = C.update_asset_usage(asset_map, manifest)
    asset_map.pop("assets_by_id", None)
    C.write_json(am_path, asset_map)
    asset_map["assets_by_id"] = {a["id"]: a for a in asset_map.get("assets", [])}
    C.write_json(man_path, manifest)

    pack_path = out_dir / "prompts" / "prompt_pack.json"
    pack = {}
    if pack_path.is_file():
        try:
            pack = C.load_json(pack_path, "prompt_pack.json")
        except C.SpecError:
            pack = {}
    entries = {p.get("figure_id"): p for p in pack.get("prompts", []) if p.get("figure_id")}
    entries[fid] = pstruct
    pack = {
        "schema": C.SCHEMA_PROMPTS, "skill": C.SKILL_NAME, "skill_version": VERSION,
        "series_id": series.get("id", ""), "style_lock_sha256": style.get("style_lock_sha256"),
        "style_brief": "prompts/series_style_brief.md",
        "prompts": [entries[i] for i in order if i in entries],
        "updated_at": C.now_utc(),
    }
    C.write_text(pack_path, json.dumps(pack, ensure_ascii=False, indent=2) + "\n")

    env = {}
    res_path = out_dir / "result.json"
    if res_path.is_file():
        try:
            env = C.load_json(res_path, "result.json").get("environment") or {}
        except C.SpecError:
            env = {}
    if not env:
        env = C.probe_environment()
    minimal_spec = {
        "case_id": manifest.get("case_id") or "",
        "series": series,
        "output_contract": manifest.get("output_contract"),
    }
    result = C.assemble_result(minimal_spec, out_dir, manifest, style, asset_map, qa=None, environment=env)
    result["update"] = {"figure_id": fid, "mode": "replace" if replace else "add",
                        "figure_file": str(figure_path), "role_notes": role_notes,
                        "lock_unchanged": style.get("style_lock_sha256")}
    C.write_json(res_path, result)

    validation = None
    if spec_path:
        validation = VS.run_validation(spec_path, out_dir, contract_values_path=contract_values)
    return {"entry": entry, "manifest": manifest, "style": style, "asset_map": asset_map,
            "result": result, "validation": validation, "role_notes": role_notes,
            "replaced": bool(replace), "figure_id": fid}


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
        (case / "assets" / "ic2.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect x="4" y="4" width="24" height="24" fill="#0d9488"/></svg>',
            encoding="utf-8")
        spec = {
            "case_id": "selftest-update",
            "series": {"id": "su", "title": "更新自检"},
            "assets": [{"id": "ic", "file": "assets/ic.svg", "object": "颗粒", "required_count": 1}],
            "figures": [{"id": "f1", "title": "图 1", "objects": [
                {"id": "a", "label": "颗粒", "kind": "asset", "asset": "ic"},
                {"id": "b", "label": "基底", "kind": "node"}],
                "relations": [{"from": "a", "to": "b", "label": "连接"}]}],
            "style_requirements": {"palette": ["#2563EB", "#0D9488"], "font": "Arial"},
        }
        spec_path = case / "spec.json"
        C.write_json(spec_path, spec)
        out = td / "out"
        RS.render_series_pipeline(spec_path, out, input_root=str(case), no_png=True)
        style_before = C.load_json(out / "style.json")
        lock_before = style_before["style_lock_sha256"]

        # 新增一张图：复用已有对象标签（颜色沿用）+ 新素材 ic2 + 新标签
        new_fig = {
            "assets": [{"id": "ic2", "file": "assets/ic2.svg", "object": "基底2", "required_count": 1}],
            "id": "f2", "title": "图 2 新增", "objects": [
                {"id": "a", "label": "颗粒", "kind": "asset", "asset": "ic"},
                {"id": "c", "label": "新对象", "kind": "node", "color": "secondary"}],
            "relations": [{"from": "a", "to": "c", "label": "新增关系"}],
        }
        fig_path = case / "new_fig.json"
        C.write_json(fig_path, new_fig)
        r = update_figure(out, fig_path, input_root=str(case), no_png=True, spec_path=str(spec_path))
        style_after = C.load_json(out / "style.json")
        ok(style_after["style_lock_sha256"] == lock_before, "style lock unchanged after add")
        ok((out / "figures" / "f2.svg").is_file(), "new figure svg written")
        man = C.load_json(out / "figure_manifest.json")
        ok([f["id"] for f in man["figures"]] == ["f1", "f2"], "manifest merged")
        ok(style_after["object_roles"].get("颗粒") == style_before["object_roles"].get("颗粒"), "existing object role reused")
        ok(style_after["object_roles"].get("新对象") == "secondary", "explicit new role kept")
        ok(any(a["id"] == "ic2" for a in C.load_json(out / "asset_map.json")["assets"]), "new asset registered")
        f2 = (out / "figures" / "f2.svg").read_text(encoding="utf-8")
        ok("data-style-lock=\"" + lock_before + '"' in f2 and "新对象" in f2, "new figure uses same lock and labels")
        ok(r["validation"] is not None, "validation ran with --spec")

        # 重复 id 未加 --replace → 拒绝
        try:
            update_figure(out, fig_path, input_root=str(case), no_png=True)
            ok(False, "duplicate id rejected")
        except C.SpecError:
            ok(True, "duplicate id rejected")

        # 替换 f2：标签改名 + 保持锁
        repl = {"id": "f2", "title": "图 2 替换", "objects": [
            {"id": "a", "label": "颗粒", "kind": "asset", "asset": "ic"},
            {"id": "c", "label": "替换对象", "kind": "node", "color": "secondary"}],
            "relations": [{"from": "a", "to": "c", "label": "替换关系"}]}
        repl_path = case / "repl_fig.json"
        C.write_json(repl_path, repl)
        r2 = update_figure(out, repl_path, replace="f2", input_root=str(case), no_png=True)
        f2b = (out / "figures" / "f2.svg").read_text(encoding="utf-8")
        ok("替换对象" in f2b and "替换关系" in f2b and "新对象" not in f2b, "replace rewrote figure")
        ok(C.load_json(out / "style.json")["style_lock_sha256"] == lock_before, "style lock still unchanged")

        # --replace 指向不存在 → 拒绝
        try:
            update_figure(out, repl_path, replace="f2", input_root=str(case), no_png=True)
            ok(True, "replace existing ok")
        except C.SpecError:
            ok(False, "replace existing ok")
        try:
            update_figure(out, repl_path, replace="nope", input_root=str(case), no_png=True)
            ok(False, "bad replace rejected")
        except C.SpecError:
            ok(True, "bad replace rejected")

        # 非法颜色 → 拒绝
        bad = {"id": "f3", "title": "图 3", "objects": [{"id": "z", "label": "X", "color": "#ff00ff"}]}
        bad_path = case / "bad_fig.json"
        C.write_json(bad_path, bad)
        try:
            update_figure(out, bad_path, input_root=str(case), no_png=True)
            ok(False, "invalid color rejected")
        except C.SpecError:
            ok(True, "invalid color rejected")

        # 风格锁被篡改 → 拒绝
        sty = C.load_json(out / "style.json")
        sty["palette"]["primary"] = "#000000"
        C.write_json(out / "style.json", sty)
        try:
            update_figure(out, fig_path, replace="f2", input_root=str(case), no_png=True)
            ok(False, "tampered style rejected")
        except C.SpecError:
            ok(True, "tampered style rejected")

    passed = sum(1 for c in checks if c)
    if passed == len(checks):
        print(f"SELF-TEST OK update_series {VERSION} ({passed}/{len(checks)} checks passed)")
        return 0
    print(f"SELF-TEST FAILED update_series {VERSION} ({passed}/{len(checks)})")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="update_series.py",
        description="在已锁定的系列图上新增或替换一张图，沿用 style.json 与 asset_map.json（样式锁不变）")
    ap.add_argument("--out", help="已有输出目录（必填，如 /app/output）")
    ap.add_argument("--figure", help="新图 JSON 文件（必填）：单张 figure；可在顶层附 assets: [...] 声明新素材")
    ap.add_argument("--replace", help="替换已有图时填写该图 id（必须与 figure.id 相同）")
    ap.add_argument("--spec", help="可选：系列 spec JSON；提供后自动运行完整校验（validate_series）")
    ap.add_argument("--input", default="/input", help="输入根目录，用于解析素材/源图（默认 /input）")
    ap.add_argument("--no-png", action="store_true", help="跳过 PNG 预览")
    ap.add_argument("--contract-values", help="可选：JSON 文件，补充/覆盖 output_contract 字段值（仅配合 --spec 校验时使用）")
    ap.add_argument("--self-test", action="store_true", help="运行内置自检，退出码 0 表示通过")
    ap.add_argument("--version", action="store_true", help="打印版本号")
    args = ap.parse_args()
    if args.version:
        print(f"{C.SKILL_NAME} update_series {VERSION}")
        return 0
    if args.self_test:
        return _self_test()
    if not args.out or not args.figure:
        ap.print_help()
        print("\n错误：需要同时提供 --out 与 --figure", file=sys.stderr)
        return 2
    try:
        r = update_figure(args.out, args.figure, replace=args.replace, spec_path=args.spec,
                          input_root=args.input, no_png=args.no_png, contract_values=args.contract_values)
    except C.SpecError as exc:
        print(f"[update_series] 拒绝：{exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"[update_series] 内部错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    e = r["entry"]
    print(f"[update_series] {'替换' if r['replaced'] else '新增'} {e.get('id')}：{e.get('svg')}"
          + (f" + {e.get('png')}" if e.get("png") else ""))
    print(f"[update_series] 样式锁未变：{r['style'].get('style_lock_sha256')}")
    for n in r["role_notes"]:
        print(f"[update_series] {n}")
    if r["validation"] is not None:
        v = r["validation"]
        print(f"[update_series] 校验：{v['errors']} fail / {v['warnings']} warn，status={v['status']}（qa_report.json / result.json 已更新）")
        return 0 if v["errors"] == 0 else 2
    print("[update_series] 已更新 figure_manifest.json / result.json（status=partial，待 validate_series.py 校验）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
