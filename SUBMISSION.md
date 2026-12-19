# SUBMISSION

## 好任务

本 Skill 面向科研资料中只剩 PNG/JPG 位图和配套坐标说明的二维折线图、竖棒图：根据 meta.json 的刻度、轴类型、轴名称及系列名称/颜色/图表类型，恢复可辨认的数据，导出 `data.csv`，并重绘为文字与数据对象都可编辑的 `figure.svg`，同时生成满足案例 output_contract 的 `result.json`。典型用途是补全历史图件的数据表、调整配色字体、修改坐标与图例，或将位图图件重新纳入可编辑的论文绘图流程。

任务值得做，是因为位图只保留视觉结果，原始测量表和作图工程往往不可恢复；确定性的标定、分色、几何提取与矢量重绘可以把“能辨认的内容”转化为可复核、可继续编辑的数据和图稿。恢复值属于图像估读，不等同原始实验记录。

不处理自然照片、概念插画、复杂工程图、三维图、饼图/雷达图/横向棒图、无坐标说明的散点图，也不把原图位图嵌入 SVG 冒充矢量重绘。非数值分类横轴等超出当前能力的输入应明确报告，而不是输出无依据数据。

## 好作品

入口为 `SKILL.md`，按题面的 AI-harness 路径工作：AI 读取实际 case.json/task.md，定位图片与 meta，调用随包脚本，检查真实产物并交付。没有假设平台直接执行通用 ARM 占位入口。

包结构（11 个文本文件）：

- `GITHUB_URL.txt`：本提交包的公开 GitHub 仓库地址。
- `SKILL.md`：适用范围、运行契约、执行顺序、失败处理和能力边界。
- `SUBMISSION.md`：任务选择、设计与实际验证记录。
- `requirements.txt`：核心零第三方依赖的说明；离线安装不会因依赖声明失败。
- `scripts/digitize.py`：确定性恢复与重绘流水线，调用形式为 `digitize.py <图片> <meta.json> <输出目录>`，可追加 `--case <case.json>`；也支持两参自动发现 meta。核心仅 Python 3.9+ 标准库。
- `scripts/result_contract.py`：以实际 case.json 为准，保留普通 output_contract，适配显式必填结果字段，支持 JSON Schema 子集，校验必需文件与结果字段。未知必填字段进入 `pending_fields`/`artifact_errors` 并非零退出，不编造值。
- `scripts/check_outputs.py`：检查 CSV 表头和数值、SVG 可编辑性、系列颜色/图例/轴名/刻度、折线重投影阈值、case_id、合同必需文件、必填字段及支持的类型/const/enum/additionalProperties 约束；可选真值保真度评估。
- `references/meta-schema.md`：meta 变体、刻度/颜色/坐标框形式及 case/output_contract 示例。
- `references/method.md`：各阶段算法、阈值和已知失败模式。
- `examples/make_examples.py`、`examples/example-meta.json`：14 类合成样例生成器及规范 meta 示例；生成器开发期需要 matplotlib，不是运行时依赖。

恢复流水线为：PNG/JPEG 解码与暗/彩色掩膜 → 坐标框检测 → 刻度检测与标定（线性、log10、高度比例，最小二乘）→ 系列竞争最近色分离 → 图例色块清洗 → 折线列游程跟踪与陡跳行扫描，或竖棒连通域、基线校验与相邻棒启发式拆分 → CSV/SVG/result/诊断/可选预览。SVG 直接以文本构造，viewBox 与原图像素 1:1，文字为 `<text>`，折线为 `<polyline>`，竖棒为 `<rect>`，不包含 `<image>` 或 base64。

PNG 支持 8/16-bit、调色板/灰度/RGB/alpha、tRNS 和 Adam7 隔行；JPEG 支持 baseline Huffman、常见色度抽样、restart marker 与三角滤波上采样。progressive JPEG 在有 Pillow 时委托 Pillow，裸环境明确报错。Pillow 只用于可选预览和 progressive 解码，缺失不影响普通 PNG/baseline JPEG 的三件套。

合同处理不再停留于“复制 output_contract”：普通合同原样保留；显式必填字段由真实结果映射；Schema 的 required/properties/type/const/enum/default/additionalProperties 子集可投影与校验。严格 Schema 的允许集合是 properties 与平台必需字段的并集，不再删除 `case_id/output_contract/status/sources/uncertainty/changes`。无法确定的必填字段或缺文件会使 digitize 非零退出，AI 必须根据真实案例材料补齐并重新运行 checker。

坐标框只重绘原图实际存在的边线，无外框图不补全四边；无外框图的左/下轴连续暗线用于限定实际范围，避免框外图例污染。图例位置按原图色样及相邻文字检测，支持框外图例，失败时才回退到最少遮挡角。线宽取系列掩膜游程厚度中位数。黑/灰系列使用中性色掩膜清理轴线与重复全幅网格线。状态按每个声明系列的实际恢复点/棒数判定，颜色像素存在但提取失败会标记 partial。

## 好效果

### 本地恢复与重绘验证

14/14 合成案例通过 `check_outputs.py`：线性折线、log 纵轴、高度比例纵轴、分组竖棒、相邻同色竖棒、JPEG、progressive JPEG、虚线无完整框、无刻度线、meta 像素刻度、等长次要刻度、Adam7 PNG、tRNS PNG、黑/灰双系列。折线归一化 RMSE 为 0.001–0.007，Pearson r ≥0.9998；分组竖棒 15/15 匹配，最大高度误差 0.026；相邻竖棒 5/5 匹配，最大高度误差 0.00779。以上为合成样例实测，不是平台分数。

JPEG 解码器按 libjpeg fancy-upsampling 思路对水平/垂直二次采样色度做三角滤波，缓解近黑曲线与文字边缘的色块污染。JPEG 系列容差由 76 调整为 105，实测恢复缺失列且未引入 120 容差下的明显误提取。

模拟无 NumPy、无 Pillow 环境下，line_linear、line_jpeg、bar_grouped、line_logy 四例通过，指标与有依赖环境一致。解码器与 Pillow 对照中，普通 PNG、Adam7、tRNS、16-bit 和 progressive JPEG 的测试输入逐像素差为 0；baseline JPEG 平均绝对灰阶差约 2，色彩边缘可有较大极值，属于浮点 IDCT/上采样实现差异。v3.2.1 单案例本机运行约数秒，随图像尺寸与系列数变化。

### 合同验证

新增四类合同测试并全部符合预期：

- 普通合同：自定义字段原样保留，显式必填结果字段齐全，digitize/checker 均 exit 0。
- 严格 Schema：`additionalProperties=false` 时输出 properties 与平台必需字段的并集，case_id、output_contract、类型和 const 检查通过，均 exit 0。
- 未知必填字段：CSV/SVG 与部分 result.json 保留，未决字段显式列出，digitize/checker 均 exit 1。
- 合同要求的额外文件缺失：明确报告缺文件，两个程序均 exit 1。

这些测试验证合同适配逻辑，不代表已经覆盖平台未公开的全部合同形式。

另有定向回归断言：无外框图的 SVG 仅含左/下两条框线且图例位于右侧；模拟单系列有颜色像素但无提取点时 result.json 为 `partial`；合成的低列覆盖诊断会被 checker 拒绝；严格 Schema 保留平台必需字段。

### 全新智能体端到端试验

另做了两次相互独立的“只提供 Skill 与模拟输入”试验，执行智能体不获得历史对话或直接脚本命令，必须自行阅读 SKILL.md 完成案例：

- 普通合同的线性三系列案例：自行传入实际 image/meta/case，生成 1840 行数据及完整产物；独立复核 checker exit 0，`case_id=fresh-linear`，自定义合同字段保留，必填字段齐全。
- `additionalProperties=false` 严格 Schema 的 log 纵轴双系列案例：自行生成 1235 行数据及完整产物；独立复核 checker exit 0，`case_id=fresh-log_strict`，result.json 包含合同声明的六个字段以及 `output_contract/sources/uncertainty/changes` 四个平台字段，类型与 const 均满足。

两次试验都验证了“读 Skill→定位输入→执行脚本→生成三件套→合同检查”的完整路径，而非只直接运行算法。这是本地独立智能体模拟，不是官方 DeepSeek harness，也不构成平台得分保证。

### 三次平台提交记录与诊断边界

attempt 166285、166345、166389 的最终成绩均为 0/100；`harbor_replay_executed=1`、`harbor_errors=0`、`trace_factor=1`，摘要均为“未发现完整、真实推导的解”。平台未返回逐案例分数、脚本异常栈或验证器日志；评分日志接口仅向题主、协作者和管理员开放。因此无法从现有证据唯一确定失败断点，也没有证据表明评分器实际评估到了我们的 CSV/SVG。

此前曾把缺少 NumPy/Pillow 或通用 ARM 占位 `src/reproduce.py` 认定为根因。v3 零依赖仍得 0，已否定“缺依赖是唯一根因”；题面明确由 AI 读取 Skill 执行脚本，同题高分作品也使用同一版 CLI，故不能把 ARM 占位入口当作本题已确认根因。v3.1 未提交，其入口修补不作为 v3.2.1 的方案。v3.2.1 改为强化题面实际的 AI 执行路径和案例合同验收，并删除该误导性辅助入口及错误根因表述。

### 仍存在的限制

仅有合成材料与本地模拟，官方隐藏案例表现仍未知；output_contract 支持的是已声明的常见形式和 JSON Schema 子集，不是任意合同语言。标记点、极细线、低质量 JPEG、同色相连图例、相邻竖棒和误差棒仍有启发式误差；图例位置检测不是逐像素复原，marker 形状/位置可能近似；复杂黑/灰注释或网格粘连、分类横轴、内朝向刻度叠黑曲线不支持；progressive JPEG 在无 Pillow 时明确失败；虚线间隙不造数据点。估读精度约为 1 像素量级，不能当作原始测量记录。

v3.2.1 尚未提交，没有平台成绩；是否解决三次 0 分只能由后续经用户同意的平台实测确认。
