# 最小示例运行记录（示例，自造数据，不是正式案例结果）

`examples/sample_case/` 是 Skill 自带的最小示例（自造）：光催化水分解系列图，2 张图稿（1 张 build + 1 张 restyle），2 个 SVG 素材，1 个 `output_contract`（5 个字段）。下面的输出是 2026-12-19 在本地（Windows 11、Python 3.11.16、Pillow 12.3.0；未安装 cairosvg、rsvg-convert、inkscape、ImageMagick）实际运行得到的，路径已归一化为相对路径；**不包含任何正式案例的结果**。

## 1. 命令（在 `submission/` 目录下执行）

```bash
python scripts/intake_inputs.py --input examples/sample_case/input --work /tmp/g1demo/work
python scripts/render_series.py --spec examples/sample_case/spec.json --out /tmp/g1demo/out --input examples/sample_case/input
python scripts/validate_series.py --spec examples/sample_case/spec.json --out /tmp/g1demo/out
```

## 2. 实际输出摘录

`intake_inputs.py`：

```text
[intake_inputs] 已写：/tmp/g1demo/work/input_inventory.json、input_digest.md、spec.skeleton.json、contract_checklist.md
[intake_inputs] 文件 5 个；case_id=example-photocatalysis；骨架里的图稿 2 张、素材 2 个；contract 字段 5 个
[intake_inputs] 下一步：读 input_digest.md 与 /input/task.md，按 examples/spec_reference.md 写 /app/work/spec.json
```

`render_series.py`：

```text
[render_series] spec: examples/sample_case/spec.json
[render_series] 样式: style.json version=1 lock=sha256:4791dcb6e1b5013cb3aa6adcb0c1632ad1af3303546de9483022bbe01a3143d8
[render_series] 素材: 2 个（缺失 0）
  ✓ fig1: figures/fig1.svg + figures/fig1.png
  ✓ fig2: figures/fig2.svg + figures/fig2.png
[render_series] 已写: /tmp/g1demo/out/style.json, asset_map.json, figure_manifest.json, prompts/*, result.json（status=partial，下一步运行 validate_series.py）
```

`validate_series.py`（25 条检查，0 FAIL / 1 WARN，退出码 0）：

```text
[PASS] S00 style.json 锁定哈希自洽：sha256:4791dcb6e1b5013cb3aa6adcb0c1632ad1af3303546de9483022bbe01a3143d8
[PASS] D01 图稿 SVG 齐全可读：2 张 SVG 可读
[PASS] D05 PNG 预览齐全：2 张图均有 PNG 预览
[PASS] A01 素材文件存在且哈希一致：2 个素材均可用
[PASS] A03 素材数量与 required_count / per_figure 一致：声明的素材数量全部落实
[PASS] A05 SVG 内嵌素材与 asset_map 一一对应：每张图的素材嵌入次数与哈希均与清单一致
[PASS] S01 全部图稿带同一 style_lock：data-style-lock = sha256:4791dcb6...3143d8
[PASS] S02 全系列字体族统一
[PASS] S03 颜色只取锁定调色板：全系列颜色：#0f172a, #0f766e, #2563eb, #475569, #64748b, #b45309, #e2e8f0, #f8fafc, #ffffff
[WARN] S05 字号使用锁定层级：fig2: 换肤后仍有非令牌字号 [13.0, 16.0]
[PASS] C01 规定标签逐字出现在图稿中：required_labels 全部命中（忽略空白差异）
[PASS] C04 换肤/原图模式的科学内容原样保留：restyle 文本多重集与 viewBox 不变
[PASS] P01 每张图都有可用的生图提示词：2 份提示词均含标签、颜色与禁止项
[PASS] D02 output_contract 字段齐全：5 个字段均已给出非空值
[validate_series] 结果：0 fail / 1 warn，status=complete
```

> `S05` 的 WARN 是预期行为：示例的 `restyle` 源图字号是 13 / 16，`fig2` 只做了颜色映射、没有做字号映射（`size_map`）。`restyle` 的非令牌字号只记 WARN，不影响 `status=complete`；若案例要求字号严格统一，在 `fig2` 里加 `"size_map": {"13": 14, "16": 18}` 后重跑即可消除。

## 3. 产物目录（实际生成）

```text
/tmp/g1demo/out/
├─ style.json                 4.7 KB   palette/categorical/typography/strokes/spacing/canvas/objects/relations/rules/object_roles/style_lock_sha256
├─ asset_map.json             2.2 KB   2 个素材：sha256、尺寸、required_count、usage、copied_to
├─ figure_manifest.json       7.9 KB   2 张图：svg/png/prompt sha256、objects、relations、required_labels、texts、preview 方法
├─ qa_report.json             9.8 KB   25 条检查 + series_consistency + asset_usage + content + deliverables + contract
├─ result.json                6.7 KB   case_id + output_contract 5 个字段 + figures + limitations + environment
├─ assets/
│  ├─ icon-catalyst.svg       349 B
│  └─ icon-water.svg          291 B
├─ figures/
│  ├─ fig1.svg                9.1 KB   3 对象 + 2 关系 + 图例；内嵌 2 个素材（data URI + data-asset-id/sha256）
│  ├─ fig1.png                105 KB   Pillow 直绘预览（2560×1440）
│  ├─ fig2.svg                1.1 KB   源 SVG 换肤：字体→锁定栈、#cc0000→primary、黑/灰→ink/muted/border/surface
│  └─ fig2.png                12.7 KB  内置 SVG 子集光栅化器预览（840×480）
└─ prompts/
   ├─ fig1.prompt.md          4.6 KB
   ├─ fig2.prompt.md          4.2 KB
   ├─ prompt_pack.json        12.0 KB
   └─ series_style_brief.md   2.4 KB
```

`result.json` 的关键字段（示例值）：

```json
{
  "case_id": "example-photocatalysis",
  "status": "complete",
  "figures": ["figures/fig1.svg", "figures/fig1.png", "figures/fig2.svg", "figures/fig2.png"],
  "style_config": "style.json",
  "asset_map": "asset_map.json",
  "figure_paths": ["figures/fig1.svg", "figures/fig1.png", "figures/fig2.svg", "figures/fig2.png"],
  "style_config_path": "style.json",
  "asset_map_path": "asset_map.json",
  "uncertainty": ["图 fig2：PNG 预览由内置 SVG 子集光栅化器生成（不支持渐变/滤镜/虚线/marker 箭头/旋转位图），仅作结构预览"],
  "style_lock_sha256": "sha256:4791dcb6...3143d8",
  "limitations": ["..."],
  "checks": {"checks": 25, "errors": 0, "warnings": 1, "all_pass": true}
}
```

## 4. 复跑方式

把 `/tmp/g1demo` 换成任意可写目录即可复跑；两次运行之间如需重新生成样式锁，先删除输出目录（或加 `--new-style`，但那会生成新的样式版本）。本示例只验证规则、配置、提示词与产物清单，**没有调用过平台生图模型**。
