---
name: series-figure-style-lock
description: "科研系列图的素材复用与风格统一：当任务给出 /input/case.json、/input/task.md，以及一组图稿、对象说明、可用素材（SVG/PNG 图标）与样式要求（调色板、字体、描边、圆角），要求把多张相关科研插图统一成同一套对象画法、图标、配色与字体，并交付可编辑 SVG + PNG 预览 + 可复用的 style.json/asset_map.json + 生图提示词 + result.json 时使用。也适用于：在既有系列图上新增或替换一张图并沿用已确认素材与样式、对已有 SVG 换肤（保留文字与几何）、把原图嵌入统一外框、为平台生图模型准备风格锁定提示词。触发词：系列图、风格统一、素材对应、图标统一、配色统一、字体统一、新增一张图、替换一张图、科研插图、schematic、series figures、style consistency、asset mapping。"
---

# 系列图素材与风格统一（series-figure-style-lock）

把「一组图稿/对象说明/可用素材/样式要求」变成「同一套画法、图标、配色、字体的系列图 + 可复用的规则与配置」：

| 产物（/app/output） | 说明 |
|---|---|
| `figures/<id>.svg` | 可编辑矢量图稿（真实 `<text>`；素材以 data URI 内嵌并带 `data-asset-id` / `data-asset-sha256`；根元素带 `data-style-lock`） |
| `figures/<id>.png` | 位图预览（有栅格化器时生成；与 SVG 同源，仅作预览） |
| `style.json` | 锁定样式：调色板、字体族、字号层级、描边/圆角、间距、规则、`style_lock_sha256`、`object_roles` |
| `asset_map.json` | 素材对应关系：对象 ↔ 素材文件、sha256、尺寸、`required_count`/`per_figure`、实际用量 |
| `prompts/<id>.prompt.md`、`prompts/prompt_pack.json`、`prompts/series_style_brief.md` | 给平台生图模型的风格锁定提示词（样式令牌 + 对象表 + 必须保留的文字 + 禁止项） |
| `figure_manifest.json` | 每张图的 sha256、对象/关系/标签/素材用量、预览方式与限制 |
| `qa_report.json`、`result.json` | 真实产物校验报告；`result.json` 含 `case_id`、`output_contract` 全部字段与限制声明 |

**不做**：不编造输入没有给出的科学内容、对象、数值或标签；不替用户决定科学结论；不在没有生图工具时假装调用过生图模型。

## 默认路径（逐条命令照跑）

平台运行约定：输入在 `/input`，工作目录 `/app/work`，产物写 `/app/output`，脚本在 `/skills/weekly-skill/scripts/`。

### 第 0 步：探测环境（可选，成本很低）

```bash
python /skills/weekly-skill/scripts/probe_env.py --json
```

看 `modules`（Pillow / cairosvg）、`rasterizers`（rsvg-convert / inkscape / magick）、`fonts`（latin / cjk / symbol）。缺什么后面会优雅降级并写入 `limitations`，不用手工处理。

### 第 1 步：清点输入，生成摘要与 spec 骨架

```bash
python /skills/weekly-skill/scripts/intake_inputs.py --input /input --work /app/work
```

写入 `/app/work`：`input_inventory.json`、`input_digest.md`、`spec.skeleton.json`、`contract_checklist.md`。
先读 `input_digest.md` 和 `/input/task.md`、`/input/case.json`：摘要里列出每个文件的类型、SVG 的文字/颜色/字体、位图尺寸、`case_id`、`output_contract` 字段与 case.json 结构线索。

### 第 2 步：写 `/app/work/spec.json`

以 `spec.skeleton.json` 为起点补全（骨架只是保守映射，**以 task.md 与 case.json 为准**）。完整字段见 `examples/spec_reference.md`。最小可运行示例（示例数据，不是正式案例）：

```json
{
  "case_id": "case-xxx",
  "series": {"id": "series-a", "title": "系列图标题", "language": "zh"},
  "style_requirements": {
    "palette": {"primary": "#0F766E", "secondary": "#2563EB", "accent": "#B45309"},
    "font": "Arial", "stroke_width": 2
  },
  "assets": [
    {"id": "icon-a", "file": "assets/icon-a.svg", "object": "催化剂颗粒", "required_count": 1}
  ],
  "figures": [
    {
      "id": "fig1", "title": "图 1 示例", "caption": "可选图注",
      "objects": [
        {"id": "o1", "label": "催化剂颗粒", "kind": "asset", "asset": "icon-a", "subtitle": "TiO₂"},
        {"id": "o2", "label": "电子", "kind": "node", "shape": "circle", "color": "secondary"}
      ],
      "relations": [{"from": "o1", "to": "o2", "label": "e⁻ 转移"}]
    },
    {
      "id": "fig2", "mode": "restyle", "title": "图 2 已有图换肤",
      "source_svg": "figures/ref.svg",
      "color_map": {"#cc0000": "primary"}
    }
  ],
  "output_contract": {"figure_paths": {"type": "array"}, "status": {"type": "string"}}
}
```

写 spec 时守这几条：

1. **对象与数量**：任务要求 N 个对象就写 N 条对象条目；素材总数必须等于 `required_count`，分图数量写进 `per_figure`。`kind: "asset"` 的对象必须写 `asset: <素材id>`，素材在 `assets` 里声明（`id` + `file` + `object`）。
2. **同一对象全系列同色**：同 `label` 的对象在所有图里自动用同一 `color_role`；`color` 只写调色板角色名（或调色板里的 hex），不要写调色板外的颜色。
3. **文字逐字**：标签、标题、单位、上下标（如 `Li⁺`、`Li₂S₄`、`H₂O`）逐字照抄输入，不改写、不翻译、不简化；输入没给的文字不要补。
4. **三种图稿模式**（按输入判断）：
   - `build`（默认）：有新对象/素材/关系要画；用 `objects` + `relations` + 可选 `groups`/`legend`/`annotations`/`panel_label`。
   - `restyle`：输入已有 SVG，只需统一风格；写 `source_svg` + `color_map`（旧色 → 角色名/调色板 hex），保留全部文字与几何。
   - `image`：输入是位图或只需统一外框/标题；写 `source_image`，原图字节原样嵌入，只统一外框、标题、图注排版。
5. **`style_requirements`**：原样抄 case.json 的样式要求（palette / font / stroke_width / corner_radius / font_sizes / rules）；没给就留 `{}`（用默认调色板）。`output_contract` 原样抄 case.json。
6. 无法从输入判断的，按最保守解释处理，并把决定写进 spec 的 `notes`。

### 第 3 步：锁定样式并渲染

```bash
python /skills/weekly-skill/scripts/render_series.py --spec /app/work/spec.json --out /app/output
```

- 首次运行：按 `style_requirements` 生成 `style.json`（含 `style_lock_sha256`）、登记素材与对象颜色角色（`style.json.object_roles`），渲染全部图稿、提示词、`figure_manifest.json`、`asset_map.json`、`result.json`（此时 `status=partial`，待校验）。
- 再次运行：**复用已锁定的 `style.json`**（spec 里的 `style_requirements` 不再生效）；新增的素材/新对象颜色角色会追加进 `asset_map.json` / `style.json.object_roles`，样式锁不变。
- spec 校验失败会打印原因并非 0 退出（缺对象 id、关系引用不存在的对象、颜色不在调色板等），按提示修 spec。
- 可选开关：`--no-png` 不出预览；`--new-style` 忽略既有锁按 spec 重新生成样式版本（**只有确实要换整套样式时用**；锁会变，必须重渲染全部图稿并重新校验）。

### 第 4 步：校验并定稿 `result.json`

```bash
python /skills/weekly-skill/scripts/validate_series.py --spec /app/work/spec.json --out /app/output
```

- 退出码：`0` = 无 FAIL（允许 WARN）；`2` = 报告已写但有 FAIL；`1` = 输入/读写错误。
- 读 `qa_report.json` 与 `result.json.status`：`complete`（无 FAIL）/ `partial`（已出图但有 FAIL）/ `failed`（没有可用图稿）。
- 逐条看 FAIL，按下面的表修：
  - `C01` 缺标签：spec 标签与 task.md 必须逐字一致；确认该对象确实被渲染（不是写进了 `required_labels` 却不在对象里）。
  - `S03` 调色板外颜色：改用 palette 角色名；`restyle` 把源图颜色写进 `color_map`，或设 `"snap_colors": true`。
  - `A03` 素材数量：对象条目数、`required_count`、`per_figure` 三者对齐。
  - `S05` 非令牌字号：去掉对象上的 `font_size`（用默认层级）；`restyle` 用 `size_map` 把源字号映射到令牌。
  - `D02` 缺字段 / `WARN` 字段为 null：写 `/app/work/contract_values.json`（字段名 → 值），再用 `--contract-values` 重跑。
  - `A01` 素材缺失 / `D01` 图稿缺失：如实保留 FAIL，`result.json.status=partial`，在最终答复里说明缺什么，不要伪造素材或图稿。
- 字段名启发式覆盖不到 `output_contract` 语义时（例如字段叫 `hero_caption`），把值写进 `contract_values.json`：

```bash
python /skills/weekly-skill/scripts/validate_series.py --spec /app/work/spec.json --out /app/output --contract-values /app/work/contract_values.json
```

### 第 5 步（可选）：用平台的生图模型出位图

只有当你的工具列表里确实有生图/改图工具时才做：

1. 读 `/app/output/prompts/<id>.prompt.md`（系统提示 + 对象表 + 必须保留的文字 + 禁止项），把 `prompts/series_style_brief.md`、`style.json`、`asset_map.json` 一并给它；能传参考图时传 `figures/<id>.svg`。
2. 结果存到 `/app/output/figures/generated/<id>.png`，调用记录写进 `/app/work/image_generation_log.json`（工具名、图 id、次数）。
3. **不要覆盖** `figures/<id>.svg` 与 `figures/<id>.png`：它们是科学内容与风格锁的确定性基准，也是校验对象。
4. 没有生图工具就跳过，**不要声称调用过**；`result.json` 不写“已生图”。如需在结果里说明，写入限制列表即可。

### 汇报

用清单汇报：图稿列表（svg/png 路径）、`style.json` 锁、素材用量、`result.json.status`、`qa_report.json` 的 FAIL/WARN 与 `limitations`。不要转述没做过的检查。

## 新增或替换一张图（沿用已确认的素材与样式规则）

```bash
python /skills/weekly-skill/scripts/update_series.py --out /app/output --figure /app/work/new_figure.json
python /skills/weekly-skill/scripts/update_series.py --out /app/output --figure /app/work/new_figure.json --replace fig2
python /skills/weekly-skill/scripts/update_series.py --out /app/output --figure /app/work/new_figure.json --replace fig2 --spec /app/work/spec.json
```

`new_figure.json` 是**单张 figure 对象**（同 spec.figures 的字段）；若用了新素材，在顶层加 `"assets": [...]`（结构同 spec.assets）：

```json
{
  "assets": [{"id": "icon-b", "file": "assets/icon-b.svg", "object": "新对象", "required_count": 1}],
  "id": "fig5",
  "title": "图 5 新增图",
  "objects": [
    {"id": "n1", "label": "已有对象标签", "kind": "asset", "asset": "icon-a"},
    {"id": "n2", "label": "新对象", "kind": "node", "shape": "hexagon"}
  ],
  "relations": [{"from": "n1", "to": "n2", "label": "关系标签"}]
}
```

规则（脚本强制执行）：

- 只读现有 `style.json` / `asset_map.json` / `figure_manifest.json`；`style_lock_sha256` 必须自洽且**保持不变**。
- 已有 `label` 的对象自动沿用已有 `color_role`；新 `label` 按 `categorical` 顺序补一个角色并追加进 `style.json.object_roles`（不改样式锁）。
- 新素材必须能解析到真实文件并追加进 `asset_map.json`；同一 id 不同内容会被拒绝。
- 新图沿用同一调色板、字体栈、字号层级、描边、圆角、白底素材瓦片；提示词同步生成，`prompt_pack.json` / `figure_manifest.json` / `result.json` 同步更新。
- 图 `id` 已存在时必须加 `--replace <id>`（且与新 figure 的 `id` 一致），否则拒绝，避免静默覆盖。
- 传 `--spec` 时自动跑完整校验；不传时 `result.json.status=partial`，随后手动跑 `validate_series.py`。

若需要“把新图并入主 spec”，把该 figure 追加进 `spec.json` 的 `figures` 后直接重跑 `render_series.py` + `validate_series.py` 即可，效果等价。

## 三种图稿模式怎么选

| 输入形态 | 用哪种 mode | 必填字段 | 校验重点 |
|---|---|---|---|
| 给出对象/素材/关系/数量，要求绘制或补图 | `build` | `objects`（每对象一条）、`relations`、`assets` | 标签逐字命中、对象/关系数量、素材用量、颜色角色一致、调色板/字体/字号 token |
| 给出已有 SVG 图稿，要求统一风格 | `restyle` | `source_svg`、`color_map`（可选 `snap_colors`/`map_neutrals`/`size_map`/`stroke_map`/`remap_assets`） | 文字多重集与 `viewBox` 不变、字体统一、颜色进调色板、素材字节不变 |
| 只给位图（或只需统一外框/标题） | `image` | `source_image` | 原图 sha256 未变（字节原样嵌入）、标题/图注排版一致 |
| 只是片段、需要新增到系列 | `update_series.py` | 单张 figure JSON | 样式锁不变、manifest/prompt/result 同步 |

## 统一规则（写进 style.json，所有图强制遵守）

- **配色**：颜色只取 `palette` 角色；同一角色在整个系列同一 hex；`build` 图出现调色板外 hex 直接 FAIL。
- **字体**：全系列只用 `typography.font_family`；字号只用 `typography.sizes` 的 token（`relations.label_size` 也是 token）；标题/副标题/标签/副标签/注释/图注/图例/面板编号各有固定字号。
- **画法**：节点 = 同形状 + 角色色描边 + 低透明度同色填充；素材 = 白底圆角瓦片 + 原比例居中 + 下方标签；关系 = 统一圆角描边 + 统一箭头；组 = 统一圆角容器；图例/图注/标题位置固定在同样版式。
- **同一对象**：`style.json.object_roles` 记录对象标签 → 颜色角色，跨图不得改色（`S04` 检查）。
- **科学内容**：`build` 只画 spec 明列的对象/关系；`restyle` 不动几何与文字；`image` 原图字节不动；不新增/删除/改写标签、数值、单位。
- **样式锁**：每张 SVG 的 `data-style-lock` 必须等于 `style.json.style_lock_sha256`；`style.json` 被改动会立刻被 `S00/S01` 抓出并拒绝更新。

## 校验项速查（`qa_report.json.checks`）

| id | 检查 | FAIL 含义 |
|---|---|---|
| `S00` | `style.json` 锁定哈希自洽 | 样式文件被改动或损坏 |
| `D01` | 图稿 SVG 齐全可读 | 图没渲染出来 / manifest 缺条目 / 渲染报错 |
| `D05` | PNG 预览齐全 | 合同要求 PNG 但缺文件时 FAIL；未要求时为 WARN（见 `limitations`） |
| `A01` | 素材文件存在且哈希一致 | 声明了缺失素材或素材被改动 |
| `A02` | 对象引用的素材均已登记 | 对象引用了未声明/未解析的素材 id |
| `A03` | 素材数量与 `required_count`/`per_figure` 一致 | 画的素材数量与要求不符 |
| `A04` | 已声明素材均被使用（WARN） | 有声明但没用到的素材 |
| `A05` | SVG 内嵌素材与 `asset_map` 对应 | 嵌入次数/哈希与清单不一致 |
| `S01` | 全部图稿带同一 `style_lock` | 有图用了别的样式锁 |
| `S02` | 全系列字体族统一 | 出现非锁定字体 |
| `S03` | 颜色只取锁定调色板 | 出现调色板外颜色（`restyle` 默认 WARN，`strict_palette: true` 时 FAIL） |
| `S04` | 同一对象颜色角色一致 | 同对象跨图改色或与 `object_roles` 冲突 |
| `S05` | 字号使用锁定层级 | build/image 出现非令牌字号（restyle 为 WARN） |
| `S06` | 描边宽度收敛（信息/预警） | 宽度种类过多时 WARN |
| `C01` | 规定标签逐字出现在图稿中 | 缺标签（忽略空白差异比对） |
| `C02` | 图标题保留 | build/image 标题没进图 |
| `C03` | 对象/关系数量与 spec 一致 | 数量对不上 |
| `C04` | 换肤/原图模式内容原样保留 | restyle 文本或 viewBox 变了 / image 原图 sha 不匹配 |
| `C05` | 没有预期外文字（WARN） | 出现清单外文字 |
| `P01`/`P02` | 生图提示词完整、与样式锁一致 | prompt 缺标签/颜色/禁止项，或 pack 缺图 |
| `D02` | `output_contract` 字段齐全 | 缺字段（null 为 WARN） |
| `D03` | `output_contract` 要求的文件存在 | 文件模式没命中 |
| `D04` | `result.json` 图稿清单与产物一致 | 清单漏文件 |
| `R01` | 限制已如实记录 | 有降级但 `limitations` 为空 |

## 失败与降级（不崩、如实记录）

| 情况 | 行为 |
|---|---|
| 素材文件缺失 | 图稿保留虚线占位框 + 标签，不伪造素材；`A01` FAIL，`status=partial`，`limitations` 记录 |
| 某张图渲染报错（如 `source_svg` 缺失、素材 id 未声明） | 该图记入 manifest 的 `error`，其余图继续渲染；`D01` FAIL，`status=partial` |
| 环境没有 cairosvg / rsvg-convert / inkscape / magick | 用 Pillow 直绘预览；`restyle` 用内置 SVG 子集光栅化器出近似预览；仍不行则只交付 SVG，并在 `limitations` 说明 |
| 没有中文字体 / 上下标字形 | PNG 预览改用可用字体回退（拉丁/中文/符号三类字体文件），仍缺字则记录限制；SVG 里的 `font-family` 字体栈不变 |
| 颜色不在调色板 / 关系引用不存在的对象 / spec 结构错误 | `render_series.py` 直接报错并非 0 退出；按提示改 spec |
| `style.json` 被改动 | `render_series.py` / `update_series.py` 拒绝执行；`S00`/`S01` FAIL |
| 没有生图工具 | 跳过第 5 步，不写“已生图”；确定性 SVG/PNG 照常交付 |

## 命令行参考（与各脚本 `--help` 逐字一致）

```text
python /skills/weekly-skill/scripts/probe_env.py [-h] [--json] [--out OUT] [--self-test] [--version]
python /skills/weekly-skill/scripts/intake_inputs.py [-h] [--input INPUT] [--work WORK] [--self-test] [--version]
python /skills/weekly-skill/scripts/render_series.py [-h] [--spec SPEC] [--out OUT] [--input INPUT] [--no-png] [--new-style] [--self-test] [--version]
python /skills/weekly-skill/scripts/validate_series.py [-h] [--spec SPEC] [--out OUT] [--contract-values CONTRACT_VALUES] [--self-test] [--version]
python /skills/weekly-skill/scripts/update_series.py [-h] [--out OUT] [--figure FIGURE] [--replace REPLACE] [--spec SPEC] [--input INPUT] [--no-png] [--contract-values CONTRACT_VALUES] [--self-test] [--version]
python /skills/weekly-skill/scripts/series_core.py [--self-test] [--version]
python /skills/weekly-skill/scripts/series_render.py [--self-test] [--version]
python /skills/weekly-skill/scripts/svg_raster.py [--self-test] [--version]
```

脚本默认值：`--input /input`、`--work /app/work`、`--out /app/output`（`--out`/`--spec` 在 `render_series`、`validate_series` 里必须显式给出；`update_series` 的 `--out`、`--figure` 必须显式给出）。

## 文件导航

| 文件 | 内容 |
|---|---|
| `SKILL.md` / `README.md` / `SUBMISSION.md` | 入口流程 / 详细说明与字段语义 / 任务与作品说明 |
| `scripts/series_core.py` | 共享库：颜色、文字度量、样式锁定、素材映射、SVG 审计、`output_contract`、环境探测 |
| `scripts/series_render.py` | 渲染核心：三种模式 + 布局/样式令牌 → SVG + 提示词 + Pillow 预览；对象角色分配 |
| `scripts/svg_raster.py` | 内置 SVG 子集光栅化器（Pillow 预览兜底，支持 rect/circle/path/transform/image/text） |
| `scripts/intake_inputs.py` | 输入清点、摘要、spec 骨架、contract 清单 |
| `scripts/render_series.py` | 主入口：锁定样式/素材 → 渲染全部图稿 + 提示词 + manifest + result.json |
| `scripts/validate_series.py` | 交付校验与定稿（写 `qa_report.json`，回填 `result.json`） |
| `scripts/update_series.py` | 新增/替换一张图（沿用已确认素材与样式，锁不变） |
| `scripts/probe_env.py` | 只读环境探测 |
| `examples/spec_reference.md` | spec 全字段说明、别名与常见案例写法 |
| `examples/quickstart.md` | 最小示例案例的实际运行记录（示例，不是正式案例结果） |
| `examples/edge_cases.md` | 边界/失败场景的实际行为 |
| `examples/sample_case/` | 自造最小示例（input + spec.json），用于本地冒烟 |

## 预算友好提示

- 常规路径 = `intake_inputs.py` + 写 spec + `render_series.py` + `validate_series.py`，4 次命令、通常 10 到 20 次模型请求内完成；不要逐图手写 SVG。
- 读 `input_digest.md` 与 `contract_checklist.md` 即可掌握输入，不必逐字节读大文件；`spec.skeleton.json` 已是可用起点。
- 多图同构时写一条 figure 再复制改 id/标签；用 `layout.cols` 控制网格，用 `legend`/`annotations`/`panel_label` 统一版式。
- 校验有 FAIL 时先修 spec 再重跑；不要手改 `qa_report.json` 或把 FAIL 说成通过。
