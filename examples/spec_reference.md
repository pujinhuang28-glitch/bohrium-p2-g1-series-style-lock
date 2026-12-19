# `spec.json` 字段参考（示例说明，不是正式案例材料）

`spec.json` 是 Skill 的核心输入：它把 `/input/task.md` 与 `/input/case.json` 里**已经给定**的对象、素材、关系、样式要求与交付要求，整理成渲染器可执行的结构。它不创造科学内容；所有标签、数量、素材对应关系都应来自输入。

> 文中的 JSON 片段均为**示例**（自造），用于说明字段形状；数值与名称不是任何正式案例的答案。

## 1. 顶层

```json
{
  "case_id": "case-xxx",
  "series": {"id": "series-a", "title": "系列图标题", "language": "zh"},
  "style_requirements": {...},
  "assets": [...],
  "figures": [...],
  "output_contract": {...},
  "outputs": {"figure_dir": "figures", "png_scale": 2, "require_png": false},
  "limitations": ["...人工确认的限制..."],
  "notes": "任何备注"
}
```

- `case_id`：原样抄 case.json；`result.json.case_id` 用它。
- `series`：`id` 进入 SVG 的 `data-series-id` 与提示词；`title` 进入摘要与提示词。
- `style_requirements`：原样抄 case.json 的样式对象即可，也支持常见别名（见 §7）。
- `output_contract`：原样抄 case.json；`result.json` 会把其中每个字段提到顶层。
- `outputs.figure_dir`：图稿子目录（默认 `figures`）；`outputs.png_scale`：预览放大倍数（默认 2，或 style 的 `canvas.preview_scale`）；`outputs.require_png`：设为 `true` 时，缺 PNG 会在 `D05` 判 FAIL。

## 2. `assets[]`

```json
{
  "id": "icon-cathode",
  "file": "assets/icon-cathode.svg",
  "object": "正极颗粒",
  "meaning": "锂离子电池正极二次颗粒示意",
  "role": "object-icon",
  "required_count": 2,
  "per_figure": {"fig1": 1, "fig2": 1},
  "style_treatment": "统一放入白底圆角瓦片，保持原比例"
}
```

| 字段 | 说明 |
|---|---|
| `id` | 素材 id，对象 `asset` 引用它；缺省取文件名 stem（重复自动加后缀） |
| `file` | 路径；别名 `path` / `source`。相对路径依次按 spec 所在目录、`--input` 目录、`/input` 解析 |
| `object` | 该素材代表的科学对象；进入 `asset_map.json` 与提示词 |
| `required_count` | 整个系列必须出现的最少/精确总次数（`A03` 按等值检查；`spec` 未列出的后续新增图不参与计数） |
| `per_figure` | `{图id: 次数}`，更细的每图要求 |
| `role` / `meaning` / `style_treatment` | 语义与统一处理说明，进入映射表/提示词 |

> 对象引用了未声明的素材 id 时：若该字符串能解析成文件，会自动登记（id 即该字符串）；否则渲染该图报错并写入 manifest。

## 3. `figures[]` 公共字段

| 字段 | 说明 |
|---|---|
| `id` | 必填，图稿 id；默认作为文件名 stem（`figures/<id>.svg`） |
| `file_stem` | 可选，单独指定文件名 stem（避免 id 含非法字符） |
| `mode` | `build`（默认）/ `restyle` / `image`；缺省按 `objects` / `source_svg` / `source_image` 推断 |
| `title` / `subtitle` / `caption` | 标题（左上，带强调竖条）、副标题、底部图注；逐字渲染 |
| `canvas` | `{"width": 1280, "height": 720}`；缺省按 `aspect` 或 style 的 `canvas` |
| `aspect` | 如 `"16:9"`、`"4:3"`，仅用于缺省宽度推导高度 |
| `panel_label` | 面板编号（如 `"a"`），画成左上圆角徽标并让标题右移 |
| `required_labels` | 强制逐字出现在图稿里的文字；build 缺省 = 对象 label + 关系 label；restyle 缺省 = 源 SVG 的全部 `<text>`；image 缺省 = 标题（若有） |
| `preserve` | 追加到提示词“必须保留的约束”里的说明；另有自动生成的条数/内容约束 |
| `layout` | `{"cols": 3}` 控制自动网格列数 |
| `annotations` | `[{"text": "...", "x": 64, "y": 120, "color": "muted", "font_size": 15, "weight": 500, "anchor": "start"}]`；也接受纯字符串 |
| `legend` | `[{"color": "primary", "label": "负极"}]` |
| `groups` | `[{"id": "g1", "label": "阳极侧", "members": ["o1", "o2"], "color": "surface", "border": "border"}]` |

## 4. `objects[]`（build 模式）

```json
{
  "id": "o1",
  "kind": "asset",
  "label": "正极颗粒",
  "subtitle": "LiFePO₄",
  "asset": "icon-cathode",
  "shape": "hexagon",
  "color": "primary",
  "fill": "tint",
  "x": 320,
  "y": 320,
  "w": 200,
  "h": 140,
  "label_position": "below",
  "font_size": 18,
  "subtitle_size": 14,
  "label_gap": 10,
  "label_width": 220
}
```

| 字段 | 取值/说明 |
|---|---|
| `id` | 必填且唯一（relations / groups 引用） |
| `kind` | `node`（默认，画卡片）、`asset`（画白底瓦片 + 内嵌素材 + 标签）、`text`（纯文字块） |
| `label` | 科学文本，逐字渲染；别名：`name` / `text` / `object` |
| `subtitle` | 第二行小字（如化学式、单位）；别名 `sub` / `description` 等不被识别，请用 `subtitle` |
| `asset` | 素材 id（`kind: "asset"` 必填）；别名 `file` / `asset_id` / `icon` |
| `shape` | `rounded`（默认）/ `pill` / `circle` / `ellipse` / `hexagon` / `diamond` |
| `color` | 调色板角色名（如 `primary`）或调色板内 hex；不写则由 `object_roles` / 自动分配决定（同 `label` 全系列同色） |
| `fill` | `tint`（默认，角色色 10% 填充）、`solid`、`outline`、`none` |
| `x` / `y` | 对象中心坐标（像素）。省略则自动网格布局；显式对象保留坐标，自动对象占用剩余网格 |
| `w` / `h` | 对象宽高（像素）；省略按网格单元估算（节点约 124-216 × 76-132，素材约 104-176 × 96-150） |
| `label_position` | `inside`（node 默认）/ `below`（asset 默认）/ `above` / `none` |
| `font_size` / `subtitle_size` | 必须等于 `style.typography.sizes` 里的 token（或 ±0.5）；否则 `S05` FAIL |
| `label_gap` / `label_width` | 标签与卡片的间距 / 标签换行宽度 |

自动布局：`cols` 缺省为「≤4 个 1 行 / ≤6 个 3 列 / ≤8 个 4 列 / 否则 5 列」，行数 = ceil(n/cols)，格内居中；内容区自动避开标题、图例、图注。对象特别多时建议显式 `x/y` 或增大画布。

## 5. `relations[]`

```json
{"from": "o1", "to": "o2", "label": "电子传输", "style": "arrow", "curve": 0.15, "color": "slate", "dashed": false, "width": 2.2}
```

- `from` / `to`：对象 id（必填，且不能是自环，指向不存在的对象会在 spec 校验阶段报错）。
- `style`：`arrow`（默认，末端箭头）/ `line` / `dashed` / `dotted` / `bidirectional` / `plain`。
- `curve`：相对弧高（0 = 直线；正负控制弯曲方向），决定二次贝塞尔控制点。
- `color`：调色板角色（默认 `slate`）。
- 端点按对象外框自动内缩 4px；箭头 marker 为 `userSpaceOnUse`，大小取 `style.relations.arrow_head`。
- 标签画在路径中点（曲线取 t=0.5），带白底圆角遮罩；标签字号取 `style.relations.label_size`（默认 15，属于字号 token）。

## 6. `restyle` 与 `image` 模式

### restyle

```json
{
  "id": "fig3",
  "mode": "restyle",
  "title": "图 3 文献原图（换肤）",
  "source_svg": "figures/ref.svg",
  "color_map": {"#cc0000": "primary", "#0088cc": "secondary"},
  "map_neutrals": true,
  "snap_colors": false,
  "strict_palette": false,
  "restyle_fonts": true,
  "font_scale": 1.0,
  "size_map": {"12": 14, "14": 14, "16": 18},
  "stroke_scale": 1.0,
  "stroke_map": {"1.5": 2.0},
  "remap_assets": {"old-icon.png": "icon-cathode"},
  "embed_images": true,
  "required_labels": ["Discharge curve of Li–S cell"]
}
```

- 颜色替换发生在 `fill` / `stroke` / `stop-color` / `flood-color` / `color` / `solid-color` 属性与 CSS 声明上（含 `rgb()` 归一化）。
- `map_neutrals`（默认 `true`）：纯灰度色按亮度映射到 `ink`（<0.30）/`muted`（<0.62）/`border`（<0.88）/`surface`（其余），`#ffffff` 不变。
- `snap_colors`（默认 `false`）：其余不在调色板的颜色按加权 RGB 距离吸附到最近调色板色（不含白）。
- `strict_palette`（默认 `false`）：`true` 时残留调色板外颜色判 `S03` FAIL；否则 WARN。
- `restyle_fonts`（默认 `true`）：替换 `font-family` 属性、CSS `font-family:`、旧式 `font=` 属性为锁定字体栈，并给根 `<svg>` 补 `font-family`。
- `font_scale` / `size_map`：`font-size` 的缩放/映射（源字号 → 新字号）；未映射的源字号会在 `S05` 以 WARN 提示（restyle）。
- `stroke_scale` / `stroke_map`：`stroke-width` 的缩放/映射。
- `remap_assets`：把源图 `<image>` 的 href（完整值、文件名或 stem 命中）换成 `asset_map` 里的素材 data URI，并写入 `data-asset-id` / `data-asset-sha256`。
- `embed_images`（默认 `true`）：源图引用的本地图片以 data URI 内嵌（自包含）；已是 data URI 的保持不变。
- 结果校验：`<text>` 多重集与源一致、`width/height/viewBox` 不变、字体统一、颜色进调色板（或 WARN）。

### image

```json
{
  "id": "fig4",
  "mode": "image",
  "title": "图 4 文献柱状图（原图嵌入）",
  "source_image": "figures/ref_plot.png",
  "caption": "原图内容保持不变，只统一外框与标题排版。",
  "required_labels": []
}
```

- 原图（PNG/JPEG/WebP/GIF/SVG）以 data URI 原样嵌入，外框为白底 + 统一描边 + 圆角；标题区/图注/图例/面板编号沿用统一版式。
- `C04` 校验：解码 SVG 里的 data URI，任一 sha256 等于源文件 sha256 即通过。
- 没有 `canvas` 时，宽度取 `style.canvas.width`，高度按原图比例推导（限制 360-2400），并自动加高以容纳标题/图注。

## 7. `style_requirements` 别名与行为

详见 README §5.5。这里补充几条容易踩的坑：

- 只给 `{"font": ["Arial", "SimSun"]}`：取 `Arial` 并追加中文/无衬线回退栈。
- 只给 `{"font_sizes": 16}`：`label=16`，并派生 `subtitle=20`、`sublabel=12`、`annotation=14`、`caption=12`；关系标签仍为 15（token）。
- `{"palette": ["#1D4ED8", "#0F766E", "#B45309"]}`：角色依次为 `primary/secondary/accent`，`categorical` 也只含这三个（自动分配不会用到默认其它颜色）。
- `{"palette": {"primary": "#...", "brand": "#..."}}`：`brand` 作为新角色加入 palette 与 `categorical`。
- 完全不给 `style_requirements`：使用默认调色板（13 个角色）与默认字体栈，并在 `style.provenance.notes` 记录。
- 给了 `rules`：追加到默认 6 条规则之后，进入 `style.json.rules` 与所有提示词。

## 8. `output_contract` 形态与填写

常见形态（来自本赛题其它案例的通用约定）：

```json
{
  "figure_paths": {"type": "array"},
  "style_config_path": {"type": "string"},
  "asset_map_path": {"type": "string"},
  "status": {"type": "string"},
  "uncertainty": {"type": "array"}
}
```

脚本会把它规范化为字段列表（`name`/`type`/`description`）与文件模式列表。字段名语义映射（节选）：

| 字段名包含 | 值 |
|---|---|
| `case` + `id` | `case_id` |
| `figure` / `fig` / `image` / `artwork` / `plate` / `panel` | 图稿文件列表（`figures/<id>.svg` 与 `figures/<id>.png`；若字段类型是 string 则取第一个）；名字含 `svg` 只给 SVG，含 `png`/`preview`/`raster` 只给 PNG；含 `count`/`num` 给图稿数量 |
| `style` | `style.json`（含 `version`/`lock` 时给样式锁哈希） |
| `asset` / `material` / `mapping` / `correspond` | `asset_map.json` |
| `prompt` | `prompts/*.prompt.md` 列表 |
| `qa` / `check` / `preflight` / `valid` | `qa_report.json` |
| `manifest` | `figure_manifest.json` |
| `status` | `complete` / `partial` / `failed` |
| `uncertainty` / `limitation` / `caveat` / `risk` | 限制列表（与 `result.json.limitations` 相同） |
| `caption` / `summary` / `description` / `abstract` | 系列摘要字符串 |
| `title` / `series` | 系列标题 |
| `generated` / `created` / `timestamp` / `time` / `date` | UTC 时间戳 |
| `tool` / `generator` / `model` / `skill` | `series-figure-style-lock 1.0.0` |
| `output` / `artifact` / `deliverable` / `file` | 输出目录下全部文件相对路径 |
| `notes` / `note` / `remark` / `comment` | 系列摘要 |
| `code` / `script` | `[]`（运行时没有额外生成代码文件） |
| `environment` / `env` / `python` | Python 版本摘要对象 |

- 未识别字段：按类型兜底（array → `[]`；string → 摘要；boolean → `false`；number → `0`；object → `{note, artifact_index}`；未声明类型 → `null` 并给 `D02` WARN）。
- 语义特殊时写 `/app/work/contract_values.json`：`{"字段名": 值}`，然后 `validate_series.py --contract-values /app/work/contract_values.json`。
- 文件模式（如 `figures/*.svg`、`style.json`）在输出目录里按 glob/字面路径核对（`D03`）。

## 9. 写 spec 的检查清单

- [ ] 每个 `kind: "asset"` 对象都能在 `assets` 里找到 id；素材文件路径存在。
- [ ] 对象条目数 = 输入要求的数量；`required_count` / `per_figure` 与之一致。
- [ ] 同一 `label` 在所有图里颜色一致（不写 `color` 让脚本按 `object_roles` 分配即可）。
- [ ] 所有 `color` 都是 palette 里的角色名（或调色板内 hex）。
- [ ] 标签、标题、单位、上下标逐字来自输入；没给的内容没补。
- [ ] `restyle`：`color_map` 覆盖源图所有非灰度颜色（或开 `snap_colors`）；`required_labels` 可省略（自动取源文本）。
- [ ] `image`：原图路径正确；`required_labels` 只写确实要渲染在版式里的文字（图内文字无法校验）。
- [ ] `output_contract` 原样抄 case.json；有特殊语义字段时准备 `contract_values.json`。
- [ ] `style_requirements` 原样抄 case.json 的样式对象（不要自行增删颜色）。
