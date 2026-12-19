#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_env.py — 只读环境探测：Python、可选库、字体文件、可用的 SVG 栅格化工具。

用法：
    python /skills/weekly-skill/scripts/probe_env.py --json
    python /skills/weekly-skill/scripts/probe_env.py --out /app/work/environment.json

为什么先探测：PNG 预览依赖 cairosvg / rsvg-convert / inkscape / magick / Pillow 之一；
中文字体与上下标字体也因机器而异。探测结果用于如实判断能力与降级，不编造“可用”。
"""
from __future__ import annotations

import argparse
import json
import sys

import series_core as C

VERSION = C.VERSION


def _print_summary(env: dict) -> None:
    print(f"Python {env['python']['version']} ({env['python']['executable']})")
    for name, info in env.get("modules", {}).items():
        print(f"  {name}: " + (f"OK {info['version']}" if info.get("available") else "缺失"))
    rast = env.get("rasterizers", {})
    print("栅格化: cairosvg=" + ("可用" if rast.get("cairosvg") else "缺失")
          + "；CLI=" + (", ".join(c["name"] for c in rast.get("cli", [])) or "无"))
    fonts = env.get("fonts", {})
    for key in ("latin", "latin_bold", "cjk", "cjk_bold", "symbol"):
        print(f"字体 {key}: {fonts.get(key) or '未找到'}")


def main() -> int:
    ap = argparse.ArgumentParser(prog="probe_env.py", description="探测 Python/可选库/字体/SVG 栅格化工具（只读，不修改任何文件）")
    ap.add_argument("--json", action="store_true", help="只输出 JSON")
    ap.add_argument("--out", help="把探测结果 JSON 写到指定路径（如 /app/work/environment.json）")
    ap.add_argument("--self-test", action="store_true", help="运行内置自检，退出码 0 表示通过")
    ap.add_argument("--version", action="store_true", help="打印版本号")
    args = ap.parse_args()
    if args.version:
        print(f"{C.SKILL_NAME} probe_env {VERSION}")
        return 0
    if args.self_test:
        env = C.probe_environment()
        ok = (isinstance(env, dict) and "python" in env and "modules" in env
              and "rasterizers" in env and "fonts" in env
              and isinstance(env["modules"].get("PIL"), dict)
              and "cairosvg" in env["rasterizers"])
        if not ok:
            print("SELF-TEST FAILED probe_env")
            return 1
        print(f"SELF-TEST OK probe_env {VERSION} (environment JSON keys and shapes valid)")
        return 0
    env = C.probe_environment()
    if args.out:
        C.write_json(args.out, env)
    if args.json:
        print(json.dumps(env, ensure_ascii=False, indent=2))
    else:
        _print_summary(env)
        if args.out:
            print(f"已写入 {args.out}")
        else:
            print("（加 --json 输出完整 JSON，加 --out 写文件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
