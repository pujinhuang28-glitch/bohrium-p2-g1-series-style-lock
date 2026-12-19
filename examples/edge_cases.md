# 边界与失败场景的实际行为（自造自测数据，不是正式案例结果）

以下结果来自三份自造数据（常规 / 边界 / 含缺失异常）与脚本内置自检的**实际运行**：
Windows 11、Python 3.11.16、Pillow 12.3.0；cairosvg、rsvg-convert、inkscape、ImageMagick 均未安装，
PNG 预览走 Pillow 直绘（build/image）与内置 SVG 子集光栅化器（restyle）。三份数据与运行日志保存在开发工作区
（`work/G1/selftest_data/`、`work/G1/selftest_runs/`、`work/G1/selftest_summary.json`），不在提交包内。

## 1. 常规（4 张图：build ×2 + restyle + image）

- 结果：`validate_series.py` 退出码 0，`status=complete`，0 FAIL / 1 WARN（`S05`：restyle 图保留了源字号 13/15）。
- 产物：4 张 SVG + 4 张 PNG；`figure_paths` 8 个文件；`style.json` 的 palette/stroke/font 来自 `style_requirements`
  （primary `#1d4ed8`、stroke 1.8、font 以 Arial 开头）；`required_count` 1/2/1 的 3 个素材实际用量 1/2/1，`A03` 通过。
- 新增一张图（`update_series.py --figure update_figure.json --spec spec.json`）：
  - 退出码 0；manifest 变为 5 张；新图 `figures/fig5.svg` + `fig5.png` 生成；`prompt_pack.json` 含 `fig5`；
  - `style_lock_sha256` 不变；新对象 `电解液液滴` 自动得 `accent`、`溶剂分子` 得 `violet`（追加进 `object_roles`，不改锁）；
  - 新素材 `icon-electrolyte` 登记并复制到输出 `assets/`；再次校验 0 FAIL（新素材的 `required_count=1` 按全量用量核对）。
- 替换 `fig5`（`--replace fig5`）：退出码 0；仍为 5 张图；样式锁不变；校验 0 FAIL。
- 重复 id 不加 `--replace`：拒绝（退出码 1，不覆盖文件）。

## 2. 边界（英文长标签 + 无调色板 + 强制吸附 + 不同 contract 形态）

- 图 A：7 个对象自动排成 4 列 × 2 行（画布 1600×900，`cols: 4`），输入含长英文标签、分组（2 组）、
  图例（3 项）、注释、面板编号 `a`；无调色板 → 使用默认调色板；`font` 为列表 → 取首个 `Arial`；
  `stroke_width: 1.5`、`corner_radius: 8`、`font_sizes: 16` 生效（`label=16`，派生 12/14/20/12）。
- 图 B：`restyle` + `color_map` + `snap_colors: true` + `strict_palette: true` + `font_scale: 1.1`；
  源颜色 `#ff00ff`/`#00ff00` 映射/吸附到调色板，`#777777` 灰度映射到 `muted`；
  校验 `per_figure` 里 `colors_outside_palette=[]`；`font_scale` 导致 `17.6px` 字号，`S05` 只给 WARN（restyle）。
- 图 C：含 `kind: "text"` 的纯文字对象与圆形节点；关系为空。
- `output_contract` 用了包装形态：`{"required_fields": [...], "required_files": ["figures/*.svg", "style.json", "asset_map.json"]}`；
  `required_files` 全部命中（`D03` PASS）；`notes` 字段用摘要填充。
- 结果：`validate_series.py` 退出码 0，`status=complete`，0 FAIL / 1 WARN（`S05`，同上）；3 张 SVG + 3 张 PNG。

## 3. 含缺失与异常的输入（不崩、如实记录）

输入故意包含：声明的素材 `icon-missing` 文件不存在；图 2 的 `required_labels` 含一个并不存在的标签；
图 3 是 `restyle` 但 `source_svg` 指向不存在的文件；`output_contract` 含无类型字段 `mystery`。

实际结果：

- `render_series.py` 退出码 0（图 1、图 2 正常渲染；图 3 的渲染错误记入 `figure_manifest.json` 条目，不中断整批）。
- 图 1：缺失素材画成虚线占位框 + 标签，**没有伪造素材**；`limitations` 写明“素材 icon-missing 不可用（assets/missing.svg）”。
- `validate_series.py` 退出码 **2**，`status=partial`，4 FAIL / 1 WARN：
  - `D01` FAIL：图 3 渲染失败（`source_svg` 不存在）；
  - `A01` FAIL：`icon-missing` 不可用；
  - `A05` FAIL：图 1 的 `icon-missing` 在 SVG 中嵌入次数 0 ≠ 清单 1；
  - `C01` FAIL：图 2 缺少标签“必须保留但不存在的标签”；
  - `D02` WARN：`mystery` 字段值为 `null`（未映射，未编造值）。
- 已产出文件：`figures/fig1.svg|png`、`figures/fig2.svg|png`；`result.json.figures` 只列真实存在的文件；
  `figure_manifest.json` 保留 `fig3` 的错误条目；`result.json.limitations` 非空。
- 用 `contract_values.json`（`review_note`、`mystery` 两个值）再跑 `validate_series.py --contract-values`：
  退出码仍为 2（物理缺失未变），`D02` 变为 PASS，`result.json.review_note` / `result.json.mystery` 为提交的值。

## 4. 其它已验证的拒绝/降级行为（脚本自检与手工运行）

| 场景 | 实际行为 |
|---|---|
| spec 里 build 图 `objects` 为空 / 关系引用不存在对象 / groups 成员不存在 / 缺 id | `render_series.py` 打印“spec 校验失败”清单并以退出码 1 结束，不写半成品 |
| 对象颜色写成调色板外 hex | `assign_object_roles` 抛 `SpecError`（`render_series.py` 退出码 1）；`update_series.py` 拒绝 |
| 同一对象标签在不同图被指定不同颜色 | 抛 `SpecError`（系列图同对象同色规则），提示冲突的图 id |
| `style.json` 被手工改动 | `render_series.py` / `update_series.py` 拒绝执行（“style_lock_sha256 与内容不一致”）；`validate_series.py` 的 `S00`/`S01` FAIL |
| 已锁定的 `style.json` 存在时又改 spec 的 `style_requirements` | 忽略新的样式要求，沿用锁定值（`--new-style` 才会生成新版本，`version` 递增、锁变化） |
| 同一素材 id 换了不同文件内容 | `build_asset_map` 报“内容与已锁定 asset_map 不一致”，`update_series.py` 拒绝；`render_series.py` 在结果 `render.asset_errors` 记录但继续用旧素材映射 |
| 输出路径里已有旧 PNG、本次 `--no-png` 或栅格化失败 | 删除旧 PNG，避免与当前 SVG 不一致；`D05` 给出 WARN（合同要求 PNG 时 FAIL），`limitations` 记录 |
| `--no-png` 且 `outputs.require_png: true` | `D05` FAIL，`status=partial`，退出码 2（已实测） |
| `validate_series.py --contract-values` 传入非对象 JSON | 退出码 1，提示“contract_values 必须是 JSON 对象” |
| 输入目录有非法 JSON | `intake_inputs.py` 仍生成摘要/骨架（该文件摘要里记录解析失败），不崩 |
| 源图 `restyle` 文本多重集变化（只会在源文件本身被改或手改输出时发生） | `C04` FAIL；`render_series.py` 不会产生这种输出（它只改属性，不改 `<text>`） |
| 无 `cairosvg`/CLI 时的 PNG 预览 | build/image → Pillow 直绘；restyle → 内置 SVG 子集光栅化器；方法写入 manifest；`svg_raster` 的不支持项写入 `limitations` |
| 环境完全没有 Pillow 与栅格化工具 | 代码路径会只交付 SVG 并在 `limitations` 说明（`D05` WARN 或 FAIL），**但本机有 Pillow，该分支未在本机实测** |
| 没有生图工具 | 不调用、不记录“已生图”；`prompts/` 仍生成，供有工具的运行时使用 |

## 5. 本机未覆盖的情况（如实声明）

- 未运行平台 Harbor 评测容器，未调用过平台的生图模型；未在 Linux/macOS 上实测字体与 CLI 栅格化器（代码按探测结果分支）。
- 未实测 Pillow 缺失时 build/image 的完整降级链路（仅有代码路径）。
- `svg_raster` 对渐变、滤镜、蒙版、裁剪路径、marker、虚线、旋转位图的近似不在本机验证范围内（遇到时写入 `approximations` / `raster_notes`）。
