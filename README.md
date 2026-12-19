# series-figure-style-lock

**科研系列图的素材复用与风格统一 Skill**：把「一组图稿 + 对象说明 + 可用素材 + 样式要求」变成
「同一套对象画法、图标、配色、字体的可编辑 SVG 系列图 + 可复用的 `style.json` / `asset_map.json` + 生图提示词 + `result.json`」。

入口是 `SKILL.md`；本文件给出安装、字段、算法口径、限制与维护说明。运行约定（Harbor）：
`/input/case.json` + `/input/task.md` → `/app/work`（中间文件）→ `/app/output`（产物）；Skill 挂载在 `/skills/weekly-skill`。

## 1. 设计原则

1. **规则与配置优先，不手绘位图**：图稿由脚本按 `spec.json` 与锁定样式确定性生成；平台生图模型只拿 `prompts/*.md`（样式令牌 + 对象表 + 必保留文字 + 禁止项）作参考，不负责决定科学内容。
2. **样式是唯一事实源**：`style.json` 的 `style_lock_sha256` 覆盖 palette / categorical / typography / strokes / spacing / canvas / objects / relations / rules；每张 SVG 根元素写 `data-style-lock`。改锁就会在 `S00/S01` 失败，新增图必须复用同一把锁。
3. **素材对应关系可核对**：`asset_map.json` 记录每个素材的对象语义、文件、sha256、尺寸、要求数量与实际用量；SVG 里内嵌 `<image>` 同时带 `data-asset-id` / `data-asset-sha256` / `data-asset-file`，校验时逐项比对次数与哈希。
4. **内容保留可验证**：
   - `build`：只画 spec 里的对象/关系/标签；对象与关系数量、标签逐字（忽略空白）比对；标题单独检查。
   - `restyle`：对已有 SVG 只替换颜色/字体/字号/描边/嵌入图片，`<text>` 文本多重集与 `width/height/viewBox` 必须保持不变。
   - `image`：原图（位图或矢量）以 data URI 原样嵌入，校验解码后的 sha256 与源文件一致。
5. **先探测再降级**：缺 Pillow / cairosvg / 中文字体 / 生图工具时都不崩，能出什么出什么，限制写入 `result.json.limitations`，不写没做过的检查。

## 2. 目录

```text
submission/
├─ SKILL.md                     入口：默认路径（逐条命令）、规则、校验项、失败与降级、命令行参考
├─ README.md                    本文件
├─ SUBMISSION.md                好任务 / 好作品 / 好效果
├─ scripts/
│  ├─ series_core.py            共享库：颜色、文字度量、SVG 审计、样式锁定、素材映射、output_contract、环境探测
│  ├─ series_render.py          渲染核心：build/restyle/image 三模式、布局模型、SVG 输出、提示词、Pillow 预览
│  ├─ svg_raster.py             内置 SVG 子集光栅化器（Pillow 预览兜底；rect/circle/path/transform/image/text/use）
│  ├─ intake_inputs.py          输入清点 + 摘要 + spec 骨架 + contract 清单
│  ├─ render_series.py          主入口：锁定样式/素材 → 渲染全部图稿 + 提示词 + manifest + result.json
│  ├─ validate_series.py        交付校验 + 定稿 result.json + qa_report.json
│  ├─ update_series.py          新增/替换一张图（沿用 style.json 与 asset_map.json，锁不变）
│  └─ probe_env.py              只读环境探测
└─ examples/
   ├─ spec_reference.md         spec 字段全解（别名、默认值、常见案例写法）
   ├─ quickstart.md             最小示例案例的实验记录（示例，不是正式案例结果）
   ├─ edge_cases.md             边界与失败场景的实际行为
   └─ sample_case/              自造最小示例（input/ + spec.json）
```

提交包只含文本（`.md` / `.py` / `.svg` / `.json`），不含二进制、缓存或密钥；所有示例均标注“示例（自造）”。

## 3. 依赖与环境

- Python 3.8+（在 3.11 上实测）；核心路径只用标准库。
- 可选：`Pillow`（PNG 预览、位图素材合成）；`PyYAML`（读 YAML 输入，缺失时按文本处理）；`cairosvg` / `rsvg-convert` / `inkscape` / `magick`（更高保真的 SVG 栅格化，存在时优先使用）。
- 字体：PNG 预览按拉丁 / 中文 / 符号三类字体文件回退（Windows 的 Arial、微软雅黑、Segoe UI；Linux 的 DejaVu Sans、Noto CJK、WenQuanYi；macOS 的 PingFang、Arial）。**SVG 里的 `font-family` 始终写锁定字体栈**，由宿主渲染器做字体回退。
- 无网络、无外部 API、无绝对路径依赖；运行时路径从参数传入。

先看环境：

```bash
python /skills/weekly-skill/scripts/probe_env.py --json
```

## 4. 快速开始（示例案例，自造）

```bash
python /skills/weekly-skill/scripts/intake_inputs.py --input examples/sample_case/input --work /tmp/g1demo/work
python /skills/weekly-skill/scripts/render_series.py --spec examples/sample_case/spec.json --out /tmp/g1demo/out --input examples/sample_case/input
python /skills/weekly-skill/scripts/validate_series.py --spec examples/sample_case/spec.json --out /tmp/g1demo/out
```

产物见 `/tmp/g1demo/out`：`figures/fig1.svg|png`、`figures/fig2.svg|png`、`style.json`、`asset_map.json`、`figure_manifest.json`、`prompts/*`、`qa_report.json`、`result.json`。实际运行输出摘录见 `examples/quickstart.md`。

## 5. 输入：`spec.json`

由 AI 依据 `/input/task.md`、`/input/case.json` 和 `intake_inputs.py` 的摘要/骨架撰写。完整字段与别名见 `examples/spec_reference.md`，此处给语义摘要。

### 5.1 顶层

| 字段 | 必填 | 说明 |
|---|---|---|
| `case_id` | 建议 | 原样来自 case.json；也作为 `result.json.case_id` |
| `series` | 否 | `{id, title, language}`；用于结果摘要与提示词 |
| `style_requirements` | 否 | 原始样式要求的容器；识别 `palette` / `font` / `stroke_width` / `corner_radius` / `font_sizes` / `rules` 等（见 5.5） |
| `assets` | 视情况 | 素材声明列表（见 5.3） |
| `figures` | 是 | 图稿列表（见 5.4）；至少一张 |
| `output_contract` | 建议 | 原样抄 case.json 的 `output_contract`；`result.json` 会满足其中全部字段 |
| `outputs` | 否 | `{figure_dir: "figures", png_scale: 2, require_png: false}` |
| `limitations` | 否 | 人工确认的限制说明，原样并入 `result.json.limitations` |
| `notes` | 否 | 自由备注（不参与渲染） |

### 5.2 图稿模式

`figure.mode`：`build`（默认）/ `restyle` / `image`。缺省推断：有 `objects` → build；有 `source_svg` → restyle；有 `source_image` → image。

### 5.3 `assets[]`

| 字段 | 说明 |
|---|---|
| `id` | 素材 id（对象用 `asset` 引用）；缺省用文件名 stem |
| `file` | 路径（别名 `path`/`source`）；相对 spec 目录、`--input` 目录或 `/input` 解析 |
| `object` / `meaning` | 该素材代表的科学对象（进入 `asset_map.json` 与提示词） |
| `role` | 默认 `object-icon` |
| `required_count` | 该素材在整个系列中必须出现的总次数（校验 `A03`） |
| `per_figure` | `{figure_id: 次数}`，更细的每图数量要求 |
| `style_treatment` | 对素材的统一处理说明（进入 `asset_map.json`；渲染上统一放入白底圆角瓦片） |

对象引用未声明的素材时，若字符串能解析为文件，会自动补一条素材记录（id 为该字符串）；否则渲染报错。**推荐显式声明**。

### 5.4 `figures[]`

公共字段：`id`（必填，文件名 stem 默认取它）、`file_stem`、`mode`、`title`、`subtitle`、`caption`、`canvas`（`{width,height}`）或 `aspect`（如 `"16:9"`）、`panel_label`、`required_labels`、`preserve`。

**build**：

- `objects[]`：`id`（必填，关系引用用）、`kind`（`node` 默认 / `asset` / `text`）、`label`、`subtitle`、`asset`、`shape`（`rounded` / `pill` / `circle` / `ellipse` / `hexagon` / `diamond`）、`color`（角色名或调色板内 hex；不写则按 `categorical` 自动分配并写入 `object_roles`）、`fill`（`tint` 默认 / `solid` / `outline` / `none`）、`x`/`y`（对象中心；不写自动排版）、`w`/`h`、`label_position`（`inside` / `below` / `above` / `none`）、`font_size`（必须是令牌字号）、`subtitle_size`、`label_gap`、`label_width`。
- `relations[]`：`from`、`to`（对象 id）、`label`、`style`（`arrow` 默认 / `line` / `dashed` / `dotted` / `bidirectional` / `plain`）、`curve`（相对弧高，可为负）、`color`（默认 `slate`）、`dashed`、`width`。
- `groups[]`：`id`、`label`、`members[]`、`color`（默认 `surface`）、`border`（默认 `border`）。
- `legend[]`：`{color, label}`；`annotations[]`：`{text, x, y, color, font_size, weight, anchor}`（也接受纯字符串）；`layout`：`{cols}`。
- 自动排版：未给 `x`/`y` 的对象按 `cols`（缺省：≤4 个 1 行，≤6 个 3 列，≤8 个 4 列，否则 5 列）排成网格并居中；给出 `x`/`y` 的对象保留坐标，自动对象占用剩余网格单元。
- 对象标签会按形状可用宽度自动换行（六边形/菱形 0.62w，圆形/椭圆 0.72w，矩形 w−2×padding）；换行保留原字符，校验按“忽略空白”比对。

**restyle**：

- `source_svg`：已有 SVG 路径；`color_map`：`{"#旧色": "角色名或调色板内 hex"}`。
- `map_neutrals`（默认 `true`）：纯灰/黑自动映射到 `ink` / `muted` / `border` / `surface`（白不变）；`snap_colors`（默认 `false`）：剩余调色板外颜色吸附到最近的角色色；`strict_palette`（默认 `false`）：为 `true` 时残留调色板外颜色判 FAIL，否则 WARN。
- `restyle_fonts`（默认 `true`）：所有 `font-family` / CSS `font-family` / 旧 `font=` 属性替换为锁定字体栈；根部补 `font-family`。
- `font_scale` / `size_map`（旧字号 → 新字号）、`stroke_scale` / `stroke_map`：可选，需谨慎（几何/排版可能受影响）。
- `remap_assets`：`{"旧文件名或相对路径": "素材id"}` 把源图 `<image>` 换成 `asset_map` 中的素材（写入 `data-asset-id` / `data-asset-sha256`）；`embed_images`（默认 `true`）：把源图引用的本地图片内嵌为 data URI。
- 只重写受影响的属性；不改几何、`<text>` 文本、`width/height/viewBox`；改动计数与前后对比写入 `figure_manifest.json`。

**image**：

- `source_image`：位图或 SVG；画布默认宽度取 `style.canvas.width`、高度按原图比例（可用 `canvas`/`aspect` 覆盖）；原图字节以 data URI 嵌入，只统一外框、标题、副标题、图注、面板编号排版。

### 5.5 `style_requirements` 的识别规则

| 语义 | 识别的键名（首个别名优先） | 处理 |
|---|---|---|
| 调色板 | `palette`（dict 或 list）、`colors`、`colours`、`color_palette`、`color_scheme`、`配色`、`主色`、`palette_hex`；或直接给 `primary`/`secondary`/`accent`/`violet`/`rose`/`green`/`sky`/`slate`；或（无上述键时）从任意字符串值里收集 ≥2 个 hex | dict：保留角色名（非中性色角色成为 `categorical`）；list：依次映射为 `primary, secondary, accent, violet, rose, green, sky, slate`（多余为 `colorN`）；hex 收集：按同顺序。中性角色 `background/surface/border/ink/muted` 缺省保留默认值 |
| 字体 | `font_family`、`font`、`fonts`、`typeface`、`字体`、`字体族` | 取首个字体，自动追加中文与 `sans-serif` 回退栈 |
| 字号 | `font_sizes`（dict 或数字）、`sizes`、`font_size`、`字号` | dict 合并进 `typography.sizes`；数字作为 `label` 并派生 subtitle/sublabel/annotation/caption |
| 描边 | `stroke_width`、`line_width`、`stroke`、`线宽` | 设置 `strokes.default`，并联动 `relation`（×1.1）、`emphasis`（×1.5）、`hairline`（×0.5）、节点描边、素材框描边 |
| 圆角 | `corner_radius`、`radius`、`圆角` | 设置 `strokes.corner_radius`（素材瓦片半径 ×0.8） |
| 背景 | `background`、`background_color`、`bg`、`背景`、`底色` | 覆盖 `palette.background` |
| 规则文本 | `rules`、`style_rules`、`style_notes`、`requirements`、`notes`、`text`、`规则` | 去重追加进 `style.rules`（也进入提示词） |

未识别的键保持原样记录在 `style.provenance.requirements_keys`；调色板未识别时用默认调色板并在 `style.provenance.notes` 说明。

### 5.6 默认样式令牌

- 调色板：`background #FFFFFF`、`surface #F8FAFC`、`border #E2E8F0`、`ink #0F172A`、`muted #64748B`、`primary #2563EB`、`secondary #0D9488`、`accent #D97706`、`violet #7C3AED`、`rose #E11D48`、`green #16A34A`、`sky #0284C7`、`slate #475569`。
- 字体栈：`Arial, 'Noto Sans SC', 'Source Han Sans SC', 'Microsoft YaHei', 'PingFang SC', 'Helvetica Neue', sans-serif`。
- 字号：hero 40 / title 30 / subtitle 18 / label 18 / sublabel 14 / annotation 15 / caption 14 / legend 14 / panel 22；关系标签 15。
- 描边：对象 2.0、关系 2.2、强调 3.0、细线 1.0、素材框 1.5；箭头高 11；圆角 18（组 24、素材瓦片 14）。
- 留白：画布边距 64、标题区间距 28、组内边距 24、标签间距 10；画布默认 1280×720，预览倍数 2。
- 规则（默认 6 条 + 案例追加）：见 `style.json.rules` / `prompts/series_style_brief.md`。

## 6. 输出：`/app/output`

| 文件 | schema/结构 |
|---|---|
| `style.json` | `series-style/1.0`：palette、categorical、typography、strokes、spacing、canvas、objects、relations、rules、`allowed_colors`、`object_roles`、`style_lock_sha256`、`version`、`provenance`、`lock_policy` |
| `asset_map.json` | `series-asset-map/1.0`：`assets[]`（id/file/resolved_path/sha256/kind/width/height/bytes/status/object/meaning/role/required_count/per_figure/style_treatment/copied_to/usage）、`rules`、`summary` |
| `figures/<id>.svg` | 可编辑 SVG：真实 `<text>`（`data-role` 标注标题/标签/关系标签/图注/图例/注释）、`<image>` 内嵌素材（data URI + `data-asset-id` + `data-asset-sha256`）、根元素 `data-style-lock` / `data-series-id` / `data-figure-id` / `data-skill` |
| `figures/<id>.png` | 预览 PNG（默认放大 2 倍）；方法记录在 `figure_manifest.json.figure.preview.method`（`cairosvg` / `rsvg-convert` / `inkscape` / `magick` / `pillow-direct` / `svg_raster`） |
| `prompts/<id>.prompt.md` | 给生图模型的提示词：角色、画布、锁定样式（调色板/字体/字号/描边/规则）、对象表、关系、素材、必保留文字、必保留约束、禁止项、参考文件、交付要求 |
| `prompts/prompt_pack.json` | `series-prompts/1.0`：每张图的 `positive`、`negative`、`required_labels`、`palette_hex`、`reference_files`、`style_lock_sha256` |
| `prompts/series_style_brief.md` | 系列共享样式基准（供生图模型/审阅人） |
| `figure_manifest.json` | `series-figure-manifest/1.0`：每图 svg/png/prompt 路径与 sha256、canvas、objects、relations、assets_used、required_labels、texts、preserve、restyle/image 详情、preview 方法与近似说明、issues |
| `qa_report.json` | `series-qa/1.0`：`ok`、`result_status`、`counts`、`checks[]`（id/level/name/detail/evidence）、`series_consistency`、`asset_usage`、`content`、`deliverables`、`contract` |
| `result.json` | `series-result/1.0`：`case_id`、`status`、`summary`、`figures`（svg+png 相对路径列表）、`figure_details`、`style_config`、`asset_map`、`figure_manifest`、`qa_report`、`prompts`、`checks`、`limitations`/`uncertainty`、`style_lock_sha256`、`output_contract`（原文+字段+文件模式）、`contract_fields`、`contract_fill`、`output_contract_fill`、`environment`，以及 **`output_contract` 的每个字段直接提升到顶层** |
| `assets/*` | 被引用的素材文件副本（便于后续复用） |

`result.json.status`：`complete`（全部校验无 FAIL）/ `partial`（已出图但有 FAIL，或渲染后尚未校验）/ `failed`（没有可用图稿）。

### `output_contract` 处理

- `normalize_contract` 支持：`{field: {"type": ...}}`（本赛题常见格式）、`{field: "说明"}`、`[field, ...]`、JSON Schema（`properties`/`required`）、包装键 `required_fields` / `fields` / `output_fields` / `result_fields` / `keys` 与 `required_files` / `files` / `artifacts` / `deliverables` / `outputs`；并从字符串值中提取形如 `figures/*.svg`、`style.json` 的文件模式。
- 字段值按字段名启发式填充（见 `SKILL.md` 与 `examples/spec_reference.md`）：figure → 图稿路径（svg/png；该字段类型为 string 时取首个）；style → `style.json`；asset/mapping → `asset_map.json`；prompt → 提示词列表；qa/check → `qa_report.json`；manifest → `figure_manifest.json`；status → 当前状态；uncertainty/limitation → 限制列表；caption/summary → 系列摘要；case_id → case_id；title/series → 系列标题；generated/time/date → 时间戳；tool/generator/model/skill → 生成器；environment → Python 版本摘要；code/script → `[]`；output/artifact/file → 输出文件清单。
- 未识别字段：按类型给真实兜底（array → `[]`，string → 摘要，boolean → `false`，number → `0`，object → `{note, artifact_index}`，无类型 → `null`）。null 字段在 `D02` 记 WARN；可用 `contract_values.json`（`--contract-values`）按字段名覆盖。
- 文件模式：`D03` 在输出目录里用 glob/字面路径核对，命中即通过。

## 7. 校验口径（`validate_series.py`）

- 只读真实产物：SVG 字节（正则提取 `<text>`、颜色/字体/字号/描边、`data-style-lock`、`<image data-asset-id>`、data URI 解码 sha256）、`style.json`（重算锁定哈希）、`asset_map.json`、`figure_manifest.json`、源 SVG（restyle 对比文字多重集与 viewBox）、源图（image 对比 sha256）。
- 检查项：`S00, D01, D05, A01-A05, S01-S06, C01-C05, P01-P02, D02-D04, R01`（含义见 `SKILL.md` 表）。
- 状态：无 FAIL → `complete`；有 FAIL 且有图稿 → `partial`；没有可用图稿 → `failed`。退出码 `0 / 2 / 1` 分别对应无 FAIL / 有 FAIL / 输入读写错误。
- 所有检查基于实际数据；没有做的检查（例如未调用生图模型、未在其它软件里验证）不会出现在 `qa_report.json`，只会在需要时写入 `limitations`。
- `validate_series.py` 不修改任何图稿或配置，只写 `qa_report.json` 与 `result.json`。

## 8. 新增/替换一张图（复用）

`update_series.py` 读取现有 `style.json` / `asset_map.json` / `figure_manifest.json`：

1. 校验 `style_lock_sha256` 自洽；不自洽直接拒绝（不覆盖任何文件）。
2. 新图 JSON 校验（同 build/restyle/image 规则）；`id` 已存在必须 `--replace <id>`。
3. 素材：已登记 id 直接复用；新素材在 figure JSON 顶层 `"assets"` 声明并解析/复制；同 id 内容冲突拒绝。
4. 对象→颜色角色：已有 `label` 沿用 `object_roles`；新 `label` 按 `categorical` 顺序补角色并追加（样式锁不变）。
5. 用同一 `style.json` 渲染新图 SVG/PNG/prompt，更新 `figure_manifest.json`、`asset_map.json` 用量、`prompt_pack.json`、`result.json`。
6. 传 `--spec` 时自动跑完整校验；不传则 `result.json.status=partial`（待校验）。

## 9. 环境探测与降级矩阵

| 能力 | 有 | 没有时 |
|---|---|---|
| Pillow | `pillow-direct` 预览（build/image）+ 位图素材合成 + 内置 SVG 子集光栅化 | `restyle` 走 cairosvg/CLI；都没有则只交付 SVG，`D05` WARN，`limitations` 记录 |
| cairosvg / rsvg-convert / inkscape / magick | 优先用它们栅格化最终 SVG（保真度最高） | 退回 Pillow / 内置光栅化器 |
| cairosvg | `--out` 之外无副作用 | 不影响 |
| 中文字体 | PNG 预览按字符回退（中文/拉丁/符号三类字体文件） | 缺中文字形时 PNG 可能缺字，`limitations` 记录；SVG 字体栈不变 |
| 生图工具 | 按 `prompts/*.md` 调用，把结果另存 `figures/generated/<id>.png` 并写 `/app/work/image_generation_log.json` | 跳过，不写“已生图”；确定性 SVG/PNG 仍交付 |
| PyYAML | 解析 YAML 输入 | 按文本摘要 |

## 10. 已知限制（如实）

- PNG 预览是**位图近似**：`pillow-direct` 与 `svg_raster` 都不支持 SVG 的渐变、滤镜、蒙版、裁剪路径、marker 箭头（build 模式箭头由绘制代码直接画，不受影响）、虚线（`svg_raster` 画成实线）、带旋转的位图放置；`restyle` 时若源 SVG 依赖这些特性，PNG 预览与宿主渲染器的最终效果可能有差异（SVG 本身不受影响）。这些会写进 `figure_manifest.json.preview.approximations` 与 `result.json.limitations`。
- `svg_raster` 是 SVG 子集光栅化器（rect / circle / ellipse / line / polyline / polygon / path 的 M/L/H/V/C/S/Q/T/A/Z、transform、use、image、text、基础样式继承）；不保证覆盖任意复杂 SVG。
- `image` 模式不重绘图内元素（图内文字无法逐字校验），这是“原图原样保留”的代价；如需改图内文字/配色，应改用 `restyle`（源为 SVG）或把图拆成 `build` 对象。
- `restyle` 只做显式映射（`color_map` / `map_neutrals` / `snap_colors`）与字体/描边替换；不做版式重排、不重绘图形。源图若有未映射的非灰度颜色，默认只给 WARN（`strict_palette: true` 时 FAIL）。
- 自动布局是网格估算法：对象特别多或显式坐标与网格混用时可能重叠（会给出 `issues`）；需要精确版式时请显式给 `x/y/w/h`。
- 字号校验按“令牌集合 ±0.5”判断；`restyle` 源字号未映射时只是 WARN。
- 生图模型是否被调用取决于平台/Agent 的工具；本 Skill 不假设一定有生图工具，也不伪造调用记录。本地验证只覆盖规则、配置、提示词、产物清单与确定性渲染，**没有跑过平台生图模型**。
- 尚未在 Harbor 评测容器内实测（本机为 Windows 11 + Python 3.11 + Pillow 12.3；cairosvg / rsvg-convert / inkscape / magick 均未安装，故本地仅走 Pillow 与内置光栅化路径）。

## 11. 自测

每个脚本内置 `--self-test`（退出码 0 表示通过）：

```bash
python /skills/weekly-skill/scripts/series_core.py --self-test
python /skills/weekly-skill/scripts/series_render.py --self-test
python /skills/weekly-skill/scripts/svg_raster.py --self-test
python /skills/weekly-skill/scripts/intake_inputs.py --self-test
python /skills/weekly-skill/scripts/render_series.py --self-test
python /skills/weekly-skill/scripts/validate_series.py --self-test
python /skills/weekly-skill/scripts/update_series.py --self-test
python /skills/weekly-skill/scripts/probe_env.py --self-test
```

自检覆盖：颜色/文字度量、样式提取与锁定/篡改检测、素材映射与冲突检测、契约解析/填充、build/restyle/image 三种渲染、样式一致性审计、预览生成、校验器对“干净/缺标签/缺图/篡改样式”的判定、新增与替换流程、坏输入拒绝等。三份自造数据（常规/边界/异常）的完整流程结果见 `examples/quickstart.md` 与 `examples/edge_cases.md`。

## 12. 维护

- 版本在 `series_core.py` 的 `VERSION`；所有脚本 `--version` 输出 `series-figure-style-lock <script> <version>`。
- 改样式令牌时只动 `default_style()` 的默认值（不改键名），并使用 `--new-style` 重新生成锁；`style_lock_sha256` 的覆盖范围定义在 `STYLE_LOCK_KEYS`。
- 新增检查项时：在 `validate_series.py` 里用 `add(id, level, name, detail)` 追加，`level` 只取 `pass/warn/fail`；同时更新 `SKILL.md` 的校验项表。
- 新增图稿字段时：`series_render.layout_build`/`layout_image` 读取，`examples/spec_reference.md` 与 `SKILL.md` 同步；保持“旧 spec 不写新字段也能跑”的向后兼容。
