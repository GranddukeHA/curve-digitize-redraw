---
name: curve-digitize-redraw
description: Recover numeric data from a 2-D line or vertical-bar chart image (PNG/JPG) with a companion meta.json coordinate description, and redraw it as an editable SVG. Use when asked to digitize a curve/bar chart picture, extract series values to data.csv, or convert a raster scientific plot into an editable vector figure with axes, ticks, axis names, colors and legend. Not for natural photos, concept illustrations, engineering drawings, or plots without coordinate metadata.
---

# 曲线图片的数据恢复与可编辑重绘

从二维折线图或竖棒图的 PNG/JPG 位图中估读数据，导出 `data.csv`，并重绘为文字与数据对象均可编辑的 `figure.svg`。恢复结果是图片的视觉估读，不等于找回丢失的原始测量记录；所有输出都不得把原位图嵌入 SVG。版本 3.2.1：核心零第三方依赖，按每个案例的 output_contract 生成并校验结果。

## 适用与不适用

适用：单幅二维折线图或竖棒图；横轴线性；纵轴线性、对数（log10）或按坐标框高度比例表示（比例单位随 meta，0–1 或 0–100）；系列数量、颜色、虚实线随案例变化；配套 `meta.json` 给出刻度、轴类型、轴名称、系列名称/颜色/图表类型。

不适用：自然照片、概念插画、工程图纸；饼图/雷达图/横向棒图/纯散点无坐标说明；三维图；要求恢复原始实验记录而非估读的任务。遇到这些输入，停止并说明原因，不要硬做。

## 运行时契约

```
python <skill-dir>/scripts/digitize.py <图片> <meta.json> <输出目录>
```

`<skill-dir>` 是本 SKILL.md 所在目录；脚本与当前工作目录无关，可从任意 cwd 调用。也接受两参形式 `digitize.py <图片> <输出目录>`（自动在图片目录、cwd、输出目录查找 `meta.json` / `<图名>.meta.json` / `<图名>_meta.json`）。

输出目录中生成：

| 文件 | 内容 |
|-|-|
| `data.csv` | 表头固定 `series,x,y`；每系列逐点数值（估读） |
| `figure.svg` | 可编辑矢量重绘：`<text>` 文本、`<polyline>` 曲线、`<rect>` 竖棒；无 `<image>`、无 base64 |
| `result.json` | 由实际 case.json 的 output_contract 驱动：保留普通合同原字段，满足必填结果字段及支持的 Schema 约束；`case_id`、`output_contract`、`status`、`sources`、`uncertainty`、`changes` 平台字段始终保留，严格 Schema 不删除这些字段 |
| `diagnostics.json` | 坐标框、标定方法与残差、系列像素数、重投影覆盖率 |
| `overlay.png` | 原图叠加红框（坐标框）、蓝刻度（拟合刻度）、绿线/绿框（恢复几何），供目视核对 |
| `figure_preview.png` | 由重绘矢量几何真渲染的 PNG 预览（非原图嵌入），供检查 |

依赖：**核心流水线仅 Python 3.9+ 标准库**（内置 PNG 与 baseline-JPEG 解码器、纯 Python 标定/分离/提取），无 numpy、无 Pillow、无网络即可运行。Pillow 仅用于可选的 `overlay.png` / `figure_preview.png` 及 progressive JPEG 解码；普通 PNG/baseline JPEG 缺失 Pillow 时仅跳过两张预览并告警，不影响 data.csv / figure.svg / result.json 三件套；progressive JPEG 无 Pillow 会明确失败。需要预览或 progressive 解码且网络可用时 `python -m pip install pillow`。SVG 由脚本直接以文本构造，不依赖 matplotlib。

## 平台运行环境契约（Harbor harness）

在平台评测环境中（workdir `/app`）：

- 平台题面规定由 AI 读取本 Skill 并执行随包脚本；不要等待或调用另一个 ARM entrypoint。输入以实际挂载的 `case.json`、`task.md`、图片和 meta.json 为准，通常位于 `/input`；本地模拟可用 `CASE_INPUT_DIR` 或 `--case` 指定 case.json。环境可能为裸 Python（无第三方库、无网络）：核心脚本零依赖可直接运行，不要因缺库放弃或用手写估读替代脚本。
- 过程文件放 `/app/work`；**最终产物必须落在案例合同要求的输出目录**，题面默认 `/app/output`：`data.csv`、`figure.svg`、`result.json`；若合同另列必需文件也必须真实生成。直接把脚本输出目录设为该目录（不存在则创建）；若 `/app` 不可写（非平台环境），改用 `./output` 并在汇报中说明。
- `result.json` 必须**满足** `/input/case.json` 的 output_contract，而非只复制合同。脚本支持普通合同字段原样保留、显式必填结果字段，以及 `required/properties/type/const/enum/default/additionalProperties` 这一 JSON Schema 子集；`case_id` 与案例一致。遇到无法确定的必填字段，脚本仍保存 CSV/SVG 和部分 result.json，但列出 `pending_fields`/`artifact_errors` 并非零退出；只能根据真实案例数据补齐，不得编造。
- 状态如实：`success`/`partial`/`failed`；部分完成要写明缺什么、为什么、可人工接管位置；先保存诚实的部分产物再增量改进。
- 预算有限（模型请求、时间、每响应 token 受限）：先跑通单案例产出三件套，再逐案例推进；不要为追求完美耗尽预算而无产物。

## 执行步骤

1. **读输入与合同。** 列出输入目录，完整读取实际 `case.json`、`task.md`、`meta.json` 与图片基本信息。先从 case.json 确定图片/meta 路径、case_id、输出目录和 output_contract；不要凭标签假设内容。按 `references/meta-schema.md` 识别 meta 字段形态；脚本内置规范化层覆盖常见变体。若遇到未覆盖的 meta 形态，写一个小的适配 JSON 再调用，**不要猜数值**。
2. **立即运行脚本。** 按运行时契约执行，输出目录取合同要求的位置（题面默认 `/app/output`）；有 case.json 时追加 `--case <实际路径>`。退出码 0 表示三件套及已识别合同检查通过；1 表示致命失败或合同未满足。先产出一个真实案例，再核对质量，不要把预算耗在阅读全部源码上。
3. **读诊断并核对。** 打开 stdout JSON、`diagnostics.json`，有 Pillow 时目视 `overlay.png`：
   - 红框应与原图坐标框重合；蓝色拟合刻度应与原图刻度线/刻度标签对齐；绿色恢复几何应贴合原曲线/竖棒。
   - `calibration.x/y.method`：`meta-pixels`、`detected-ticks` 为实测标定；`range-to-box`、`ticks-span-box` 是**假设性标定**（meta 给了 range 或假定首末刻度落在框边），必须用 overlay 与 meta 复核，不符则补充刻度像素或 `--plot-box left,top,right,bottom` 重跑。
   - 拟合残差 `fit.max_resid_*` 应远小于刻度间距（验证样例中 ≤0.1% 轴量程）；偏大说明刻度配对错误，检查 overlay 蓝刻度。
   - 每个声明系列必须有实际恢复点或竖棒，不能只匹配到颜色像素；折线 `reprojection.on_mask_fraction ≥ 0.9` 且 `column_coverage ≥ 0.9`，checker 会执行这两个阈值。缺失系列通常是颜色不匹配：JPEG 默认容差 105，仍缺则 `--color-tol` 调整或修正 meta 颜色；颜色缺失时脚本自动取主色并告警，需人工确认归属。
4. **契约自检。** 有 case.json 时运行 `python <skill-dir>/scripts/check_outputs.py <输出目录> <meta.json> --case <case.json>`，没有时省略 `--case`；有真值时加 `--truth truth.csv`。退出码必须为 0。它检查表头、数值有限性、SVG 可编辑性、轴名/刻度/图例、必需文件、case_id、必填结果字段、支持的 Schema 约束及折线重投影阈值。任一报错先修复再交付。
5. **处理未满足合同。** 若 digitize 或 checker 报 `pending_fields`、`artifact_errors`、缺文件或类型/const/enum 错误，读取实际合同逐项修正。脚本可重跑；若只是结果字段映射缺失，可用一个小脚本从 case.json、meta 和真实产物补充 result.json，再运行 checker。不得填造审批信息、测量值或验证结论。
6. **核对落位并汇报。** 确认全部必需文件已在合同输出目录，状态与警告如实。说明恢复系列、标定方法与残差/覆盖率、输出路径和限制；部分失败时写明缺项、原因和人工接管位置。

## 判断规则与失败处理

- `no colored data pixels`（exit 1）：输入不是支持的图表 → 停止并报告。
- `cannot calibrate …`（exit 1）：meta 无 ≥2 刻度、无 range，且图上无可见刻度线 → 需要刻度像素位置或轴范围；可用适配 meta 补 `ticks:[{value,pixel}]` 或 `range` 后重跑。
- 刻度数不匹配（含次要刻度）：脚本先按长度过滤短刻度，再按 (start, stride) 子序列和值空间间距比匹配主刻度；仍不符时在适配 meta 中显式给出主刻度像素。
- 图例在坐标框内：脚本按几何规则剔除图例色块（短水平柄/孤立小斑）；若 overlay 显示曲线被图例污染（异常跳变），用 `--plot-box` 收紧区域或修正 meta 后重跑，并在汇报中说明。
- 竖棒必须接触 value-0 基线（对数轴为框底）；不满足时脚本放宽一次并告警，需目视确认。
- 系列颜色接近导致互串：竞争最近色分配已处理一般情形；仍互串时提高颜色区分（修正 meta）或汇报限制。
- 黑色/灰色系列使用中性色掩膜清理坐标轴与重复全幅网格线；复杂注释、网格与曲线粘连时仍可能混淆。内朝向刻度且曲线为黑色、非数值分类横轴超出当前能力，明确报告而不是输出错误数据。

## 能力边界（汇报时如实说明）

- 精度约 1 像素量级；14 类合成验证中折线归一化 RMSE 0.001–0.007、Pearson r ≥0.9998，竖棒高度误差 ≤0.03 单位（详见 SUBMISSION.md 实测）。
- 坐标框按原图暗线覆盖率只重绘实际存在的边线；无外框图不会自动补全四边。线宽按系列游程厚度估计。
- 图例根据原图色样及相邻文字检测位置，支持框外图例；无法可靠检测时回退到框内系列像素最少的角，诊断中记录来源。位置检测是启发式。
- 数据点只输出有系列像素的位置；虚线间隙不造点，SVG 笔画跨间隙连接以保持视觉连续。
- markers 会使局部中心略偏，marker 的形状与位置仍按近似规则重绘。
- 同色相邻无间隙竖棒按列顶台阶或整数倍期望宽度启发式拆分，仍可能误分/合并；误差棒按实心主体列启发式处理。

## 资源

- `scripts/digitize.py`：标定→分系列→提取→CSV/SVG/result/诊断/叠加图。
- `scripts/result_contract.py`：普通 output_contract 保留、必填字段适配、JSON Schema 子集投影与必需文件/字段校验；未决字段显式报错。
- `scripts/check_outputs.py`：确定性契约与可编辑性检查（可选真值保真度）。
- `references/meta-schema.md`：规范 meta 形态、变体映射、适配方法、四类示例。
- `references/method.md`：各阶段算法、阈值、已知失败模式。
- `examples/make_examples.py`：合成验证样例生成器（含真值；开发期需 matplotlib）。
- `examples/example-meta.json`：规范形态示例（标注为示例，非正式案例）。