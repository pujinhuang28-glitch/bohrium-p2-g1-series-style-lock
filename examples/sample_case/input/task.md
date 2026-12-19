# 示例案例（自造，不是正式评测材料）：光催化水分解系列图

本目录是 Skill 自带的最小示例，用来演示默认路径与全部产物的形状；**不是**正式案例，也**不是**预制的正式结果。

## 任务
1. 图 1：按给定对象与素材绘制光催化水分解示意（素材见 `assets/`，每个素材用 1 次）。
2. 图 2：对已有 SVG（`figures/ref_products.svg`）换肤：保留全部文字与几何，只把颜色、字体对齐到锁定样式。

## 样式要求
- 调色板：primary #0F766E、secondary #2563EB、accent #B45309
- 字体：Arial；线宽 2
- 同一对象在系列图中的颜色角色必须一致；节点画法、图标瓦片、箭头样式统一

## 交付
- 可编辑 SVG（`figures/<id>.svg`）+ PNG 预览（`figures/<id>.png`）
- 可复用的样式配置 `style.json`、素材对应关系 `asset_map.json`
- 生图提示词 `prompts/<id>.prompt.md`、清单 `figure_manifest.json`、校验 `qa_report.json`
- `result.json`（含 case_id 与 `output_contract` 的全部字段）
