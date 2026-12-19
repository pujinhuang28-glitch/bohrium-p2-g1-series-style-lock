# 好任务

## 面向哪类任务

`series-figure-style-lock` 面向「**系列图的素材与风格统一**」：同一篇论文/研究汇报里的多张科研插图，需要共用同一套对象画法、图标、配色与字体，并且在**新增或替换一张图**时继续沿用已经确认的素材与样式规则。

适用对象与场景：

- 平台/任务给出 `/input/case.json`、`/input/task.md`，以及一组图稿或待补图稿、对象说明、可用素材（SVG/PNG 图标或位图）和样式要求（调色板、字体、描边、圆角、字号、规则）。
- 已有若干张风格不一致的图（尤其是 SVG 原图），需要统一配色/字体/描边但不改科学内容。
- 需要按给定对象与素材**新画/补画**示意图，并保证对象数量、素材对应关系与标签逐字正确。
- 需要在系列里**追加一张新图**或**替换某一张图**，同时保持整套图不"跑版"、不换色、不换字体。
- 需要给平台的生图模型准备"风格锁定"的提示词与可复用的样式/素材配置。

典型输入 → 期望产出：

| 输入 | 产出（`/app/output`） |
|---|---|
| `case.json`（`case_id`、`output_contract`、`style_requirements`、`assets`、`figures` 等）+ `task.md` + 图稿/素材文件 | 风格统一的 `figures/<id>.svg`（可编辑）+ `<id>.png` 预览；`style.json`（样式锁）、`asset_map.json`（素材对应与用量）；`prompts/*.prompt.md`（生图提示词）；`figure_manifest.json`；`qa_report.json`；`result.json`（`case_id` + `output_contract` 全部字段） |

明确不处理：

- 不创造科学内容：输入没给的对象、标签、数值、单位、结论不补；不做科学翻译或术语改写。
- 不重绘位图内容；`image` 模式只统一外框与标题排版，图内文字不做 OCR 改写。
- 不依赖网络、外部 API、绝对路径或本机文件；不替代平台生图模型（没有生图工具时不伪装调用）。
- 不做作图软件的兼容性验证，也不声称做过未做的检查。

## 为什么这个任务值得做

系列图最容易丢分的不是"画得不好看"，而是：**同一对象在不同图里换了颜色/图标**、**素材用错或数量不对**、**改动风格时把标签/几何/科学含义改坏了**、**新增一张图就另起一套配色**。这些错误靠人工肉眼很难稳定发现，靠"让模型重新生成一遍"又会引入内容漂移。

这个 Skill 把"风格"变成可锁定的配置（`style.json` + `style_lock_sha256`），把"素材对应"变成可核对的映射表（`asset_map.json` + SVG 内嵌标记与 sha256），把"内容没被改坏"变成可验证的检查（标签多重集、对象/关系数量、restyle 文本与 viewBox 不变、image 原图 sha256），并且用同一条命令路径同时支持「画新图 / 换肤 / 嵌入原图 / 追加替换」。对评审与作者来说，它减少的是"逐张对齐样式 + 逐项核对素材 + 返工"的成本；对自动化评测来说，它留下的是可复查、可复跑的证据。

# 好作品

## 分工

| 文件 | 职责 |
|---|---|
| `SKILL.md` | 入口：触发条件、默认路径（逐条命令）、spec 写法要点、三种图稿模式、统一规则、校验项、失败与降级、命令行参考 |
| `scripts/intake_inputs.py` | 清点 `/input`：生成 `input_inventory.json`（类型/大小/sha256/SVG 文本与颜色/位图尺寸/JSON 结构）、`input_digest.md`、`spec.skeleton.json`、`contract_checklist.md`；不编造内容，只做保守映射 |
| `scripts/series_core.py` | 共享库：颜色/文字度量、SVG 审计（颜色/字体/字号/描边/文本）、默认设计令牌与 `style_requirements` 提取、样式锁哈希、素材映射与 sha256/尺寸、`output_contract` 规范化与字段启发式、`result.json` 组装、环境探测 |
| `scripts/series_render.py` | 渲染核心：`build`（对象/关系/分组/图例/注释 → 布局模型 → SVG）、`restyle`（保留已有 SVG 几何与文字，只改颜色/字体/描边/嵌入图片）、`image`（原图原样嵌入统一外框/标题）；生图提示词生成；Pillow 直绘预览；对象→颜色角色分配 |
| `scripts/svg_raster.py` | 内置 SVG 子集光栅化器（Pillow 预览兜底）：rect/circle/ellipse/line/polyline/polygon/path（M/L/H/V/C/S/Q/T/A/Z）、transform、use、image、text、基础样式继承 |
| `scripts/render_series.py` | 主入口：锁定/复用样式与素材 → 渲染全部图稿 + 提示词 + `figure_manifest.json` + `result.json`；先样式的建立、后样式的复用与新增角色/素材的追加 |
| `scripts/validate_series.py` | 交付校验：只读真实产物逐项检查（`S00/D01/D05/A01-A05/S01-S06/C01-C05/P01-P02/D02-D04/R01`），写 `qa_report.json`、定稿 `result.json.status`，支持 `--contract-values` |
| `scripts/update_series.py` | 新增/替换一张图：强制样式锁不变、拒绝静默覆盖、已有对象沿用颜色角色、新素材登记；同步 manifest/提示词/结果 |
| `scripts/probe_env.py` | 只读环境探测（Python、Pillow/cairosvg、CLI 栅格化器、字体） |

没有独立"配置资源"文件：样式配置本身是运行时的产物（`style.json`），由 `style_requirements` 与默认令牌生成后被锁定；规则文本随 `SKILL.md` 与 `style.json.rules` 走，提示词由脚本按锁定配置生成。这样"配置"永远与"实际图稿"一致，不会出现手抄的样式表和实际图对不上。

## 主要步骤与判断规则

1. **清点**：`intake_inputs.py` 给出输入摘要与 spec 骨架；AI 以 `task.md`/`case.json` 为准补全 `spec.json`。
2. **定模式**（每个 figure 独立）：
   - 给出对象/素材/关系 → `build`（一个对象一条，素材用 `asset` 引用，数量用对象条目 + `required_count`/`per_figure` 表达）；
   - 给出已有 SVG 只需统一风格 → `restyle`（`color_map`/`map_neutrals`/`snap_colors`，不改文字与几何）；
   - 给出位图或只需统一外框/标题 → `image`（原图字节原样嵌入，sha256 校验）。
3. **锁样式**：首次渲染生成 `style.json`，`style_lock_sha256` 覆盖 palette/categorical/typography/strokes/spacing/canvas/objects/relations/rules；每张 SVG 根元素写 `data-style-lock`。同一 `label` 的对象写入 `object_roles`，跨图同色。
4. **渲染色**：所有图由同一套令牌生成/改造：只取 palette 角色、只用同一字体栈与字号层级、同一描边与圆角、素材统一白底圆角瓦片、关系统一箭头与标签遮罩。`build` 的调色板外颜色直接报错；`restyle` 的未映射颜色默认 WARN（`strict_palette: true` 时 FAIL）。
5. **生成提示词**：每张图一份 `prompts/<id>.prompt.md`（样式令牌 + 对象表 + 关系 + 素材 + 必保留文字 + 禁止项 + 参考文件），另有 `prompt_pack.json` 与 `series_style_brief.md`，供平台生图模型在同一规则下工作。
6. **校验定稿**：`validate_series.py` 把产物、素材、样式一致性、内容保留、提示词、`output_contract` 逐项核对；无 FAIL → `complete`，有 FAIL 且有图 → `partial`，没有可用图 → `failed`。`result.json` 把 `output_contract` 的每个字段提升到顶层，附 `contract_fill` 来源。
7. **新增/替换**：`update_series.py` 复用锁定的 `style.json`/`asset_map.json`，锁不变、角色追加、素材登记、manifest/提示词/结果同步。

## 怎么调用并复用到新案例

- 平台运行时：`python /skills/weekly-skill/scripts/render_series.py --spec /app/work/spec.json --out /app/output` 后接 `validate_series.py`（见 `SKILL.md` 的默认路径）。
- 换一个案例：复制 spec 结构，改 `case_id`、`series`、`assets`、`figures`、`style_requirements`（或原样抄新 case 的 `output_contract`）；也可以先跑 `intake_inputs.py` 拿新骨架。样式要求/素材变化通过 spec 表达，不需要改脚本。
- 新增/替换一张图：`update_series.py --out /app/output --figure /app/work/new_figure.json [--replace <id>] [--spec /app/work/spec.json]`。
- 确实要换整套样式：`render_series.py --spec ... --out ... --new-style` 生成新版本（锁变化）并重渲染全部图稿，再校验。
- 若 `output_contract` 字段名超出启发式：写 `/app/work/contract_values.json`，`validate_series.py --contract-values ...`。

# 好效果

> 以下均为**实际做过的验证**。没有运行平台 Harbor 评测容器，没有调用平台生图模型，没有基准分数；文中数值是本地自造样例的实测结果。

## 1. 每个脚本内置自检（全部退出码 0）

| 脚本 | `--self-test` 结果 |
|---|---|
| `series_core.py` | 41 项检查通过（颜色归一化/混合/最近色、文字度量与换行保留字符、SVG 文本与颜色/字体/字号/描边审计、默认样式锁与篡改检测、`style_requirements` 提取、素材映射/缺失/冲突/复制/用量、`output_contract` 四种形态与字段填充、环境探测） |
| `series_render.py` | 36 项检查通过（build/restyle/image 三模式渲染、样式锁属性、素材内嵌与 sha256 标记、label 与标题、颜色角色分配与冲突拒绝、restyle 文本与 viewBox 不变、自动布局与曲线/直线关系路径、Pillow 预览、坏 spec 拒绝） |
| `svg_raster.py` | 16 项检查通过（transform 组合、颜色解析、path 的 M/L/Z、相对 h/v、三次/弧线采样、圆/圆角矩形子路径、Pillow 光栅化的尺寸/像素/颜色/三角形填充、坏 SVG 抛错） |
| `intake_inputs.py` | 16 项检查通过（case/contract 识别、结构化 figures/assets/objects 映射、style 抽取、摘要文本、无 case 目录的回退、坏 JSON 容错） |
| `render_series.py` | 16 项检查通过（3 种模式出图与落盘、契约字段、二次运行样式复用且忽略新 style_requirements、`--new-style` 版本递增与锁变化、缺失素材占位 + limitations、坏 spec 拒绝） |
| `validate_series.py` | 10 项检查通过（干净系列 `complete`、缺标签 `C01` FAIL、缺 SVG `D01` FAIL、篡改样式 `S00` FAIL、`contract_values` 覆盖） |
| `update_series.py` | 15 项检查通过（新增保持锁、manifest 合并、已有对象角色沿用、新素材登记、重复 id 拒绝、`--replace` 重写、非法颜色拒绝、篡改样式拒绝） |
| `probe_env.py` | 1 项检查通过（环境 JSON 结构） |

## 2. 三份自造数据的完整流程（intake → render → validate）

| 数据 | 内容 | 结果 |
|---|---|---|
| 常规 | 4 张图：build×2（3 个 SVG 素材，数量 1/2/1）+ restyle + image；`output_contract` 6 字段（`figure_paths`/`style_config_path`/`asset_map_path`/`status`/`uncertainty`/`caption`） | `complete`，0 FAIL / 1 WARN（`S05`：restyle 保留源字号 13/15）；4 SVG + 4 PNG；`figure_paths` 8 个文件；素材实际用量 1/2/1；`caption` 由摘要填充。`update_series.py` 新增 `fig5`：锁不变、5 张图、新素材登记、校验仍 0 FAIL；`--replace fig5` 同样通过 |
| 边界 | 英文长标签 + 7 对象 4 列网格 + 2 个分组 + 图例 + 注释 + 面板编号；无调色板（默认）；`restyle` 开启 `snap_colors`/`strict_palette` 与 `font_scale: 1.1`；`output_contract` 用 `required_fields`+`required_files` 包装（`figures/*.svg`、`style.json`、`asset_map.json`） | `complete`，0 FAIL / 1 WARN（`S05` 17.6px，restyle）；3 SVG + 3 PNG；`colors_outside_palette=[]`；`required_files` 全部命中；`font` 列表取首个 Arial；`stroke 1.5 / radius 8 / base font 16` 生效 |
| 含缺失/异常 | 缺失素材文件；`required_labels` 含不存在标签；`restyle` 的 `source_svg` 不存在；`output_contract` 含无类型字段 `mystery` | `validate_series.py` 退出码 **2**，`status=partial`，4 FAIL（`D01`/`A01`/`A05`/`C01`）/ 1 WARN（`D02`）；图 1/图 2 仍产出 SVG+PNG，图 3 的错误记入 manifest；`limitations` 写明缺失素材；`--contract-values` 后 `D02` 变 PASS，`review_note`/`mystery` 为提交值，状态仍 `partial` |

## 3. 其它实测

- `--no-png`：`D05` WARN，`status=complete`，`limitations` 说明预览降级；把 `outputs.require_png` 设为 `true` 后同一命令 `D05` FAIL、`status=partial`、退出码 2。
- 骨架直跑：对常规自造数据**不做任何手改**，直接把 `intake_inputs.py` 生成的 `spec.skeleton.json` 当 spec 跑 render + validate：`complete`，0 FAIL / 2 WARN（`S03` restyle 源图还有未映射颜色、`S05` restyle 源字号），说明“骨架 → 产物”的默认路径本身可用。
- 示例案例（`examples/sample_case/`，自造）按 `examples/quickstart.md` 的三条命令跑通：`complete`，25 条检查 0 FAIL / 1 WARN（restyle 源字号 13/16）。
- 篡改测试：改 SVG 标签、删 SVG、改 `style.json` 的 palette，都会被对应检查抓出；改 `style.json` 后 `render_series.py`/`update_series.py` 会拒绝执行。
- 坏输入：空 `objects`、关系引用不存在对象、调色板外颜色、重复 id 未加 `--replace`、同 id 素材内容变化、非法 JSON 输入，均按预期报错/拒绝/容错，没有崩溃或伪造产物。

## 4. 仍会失败或有限制的地方

- **没有调用过平台生图模型**：本机没有生图工具；`prompts/*.md` 只验证了内容完整性（标签、颜色、禁止项、与样式锁一致），实际生图质量未验证。
- **PNG 预览是近似**：本机没有 cairosvg/rsvg-convert/inkscape/ImageMagick，build/image 用 Pillow 直绘，restyle 用内置 SVG 子集光栅化器；后者不支持渐变、滤镜、蒙版、裁剪路径、marker 箭头、虚线、旋转位图（build 的箭头由绘制代码画，不受影响）。这些限制写入 `limitations` / `preview.approximations`。
- **`image` 模式不重绘图内元素**，图内文字无法逐字校验（只验证原图 sha256 未变）；需要改图内内容时应改用 `restyle` 或 `build`。
- **自动布局是网格估算**：对象很多或显式坐标与网格混用时可能重叠（会在 manifest `issues` 里提示）；精确版式需显式 `x/y/w/h`。
- **字体覆盖**：SVG 用字体栈由宿主渲染器回退；PNG 预览按字符在拉丁/中文/符号字体文件间回退，仍缺字时 `limitations` 记录。没有中文字体的运行环境里 PNG 预览会缺中文字形（SVG 不受影响）。
- **`restyle` 只做显式映射**：未映射的源颜色默认只 WARN（`strict_palette: true` 才 FAIL）；源字号不自动改（除非 `size_map`/`font_scale`）。
- **平台容器未实测**：未在 Harbor 评测容器里跑过；本机是 Windows 11 + Python 3.11.16 + Pillow 12.3.0。
