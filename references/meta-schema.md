# meta.json 规范形态与变体映射

`digitize.py` 的规范化层把常见 meta.json 形态映射到下面的内部规范形态。运行时先完整读取实际 meta.json，确认字段含义；只有当形态超出下表覆盖范围时才写适配 JSON。**刻度值、轴范围、颜色一律以 meta.json 原文为准，不得从图片标签猜测后写入 meta。**

## 内部规范形态

```json
{
  "title": "可选图题",
  "chart_type": "line | bar",
  "x_axis": {
    "label": "横轴名称",
    "scale": "linear",
    "ticks": [0, 2, 4, 6, 8, 10],
    "tick_pixels": [100.0, 224.0, 348.0, 472.0, 596.0, 720.0],
    "range": [0, 10]
  },
  "y_axis": {
    "label": "纵轴名称",
    "scale": "linear | log | fraction",
    "ticks": [0, 20, 40, 60, 80, 100],
    "tick_pixels": null,
    "range": [0, 100]
  },
  "plot_box": [100, 72, 720, 534],
  "series": [
    {"name": "alpha", "color": "#1f77b4", "type": "line", "style": "solid", "marker": null}
  ]
}
```

字段语义：

- `ticks`：刻度数值列表（纵轴按数值升序书写即可，脚本自动配对像素顺序）。`tick_pixels` 可选：与 `ticks` 等长的像素位置（x 为图像列坐标，y 为图像行坐标，原点左上）。给了像素就用 `meta-pixels` 标定；没给则自动检测刻度线（`detected-ticks`）；检测不到时依次退到 `range-to-box`（range 映射到框边）或 `ticks-span-box`（首末刻度落在框边），两者都是假设，会告警。
- `y_axis.scale`：`linear` 线性；`log` 以 10 为底对数（刻度值必须 >0）；`fraction` 纵轴数值为坐标框高度比例，单位随 meta 刻度（0–1 或 0–100 百分比均可），标定在刻度值空间线性拟合。
- `plot_box`：`[left, top, right, bottom]` 像素，可选；给了就跳过坐标框检测。
- `series[].type`：`line` 或 `bar`，缺省继承 `chart_type`；`style` 含 `dash` 时 SVG 用虚线笔画；`marker` 非空时 SVG 补少量标记点。
- `color`：`#rgb`/`#rrggbb`、`rgb(r,g,b)`、`[r,g,b]`（0–255 或 0–1）、CSS 颜色名、matplotlib `tab:*`/`C0`–`C9`。

## 已覆盖的变体

| 位置 | 接受的键 |
|-|-|
| 轴对象 | `x_axis` / `xaxis` / `x`；`axes.x`；扁平 `x_ticks`、`x_label`/`x_name`/`x_title`、`x_scale`/`x_axis_type`、`x_range`/`x_lim`/`x_limits`（y 同理）；顶层 `ticks: {x:[...], y:[...]}` |
| 轴内字段 | `label`/`name`/`title`；`scale`/`type`/`axis_type`/`mode`；`ticks`/`tick_values`/`tickvalues`/`values`；`range`/`limits`/`lim`/`bounds`（`[lo,hi]` 或 `{min,max}`/`{lower,upper}`/`{start,end}`） |
| 刻度形状 | 数值列表；字符串数值列表；`{values:[...], pixels:[...]}`（pixels 亦作 `pixel`/`positions`/`position`/`px`）；`[{value, pixel}]`（value 亦作 `val`/`label`/`tick`，pixel 亦作 `px`/`position`/`pos`/`x`/`y`）；`[[value, pixel], ...]` |
| 图表类型 | `chart_type`/`chart`/`kind`/`type`/`plot_type`；`bar`/`bars`/`column`/`columns`/`vertical_bar`/`barplot`/`histogram` → bar，其余 → line |
| 系列集合 | `series`/`data`/`curves`/`lines`；元素可为字符串（仅名称）或对象 |
| 系列字段 | `name`/`label`/`id`；`color`/`colour`/`rgb`/`hex`；`type`/`kind`/`chart_type`；`style`/`linestyle`/`line_style`；`marker`/`markers`/`point_style` |
| 对数别名 | `log`/`log10`/`logarithmic`/`logarithm`/`symlog` → log |
| 分数别名 | `fraction`/`normalized`/`normalised`/`relative`/`ratio`/`proportion`/`height_fraction`/`fractional`/`percent_height` → fraction；顶层 `y_normalized`/`y_fraction`/`normalized_y` 为真且 y scale 为 linear 时也按 fraction |
| 坐标框 | `plot_box`/`plotbox`/`axes_box`/`bbox`/`plot_area`；`{left,top,right,bottom}`（亦作 x_min/x_max/y_min/y_max、xmin/xmax/ymin/ymax、x0/x1/y0/y1）；`{x:[l,r], y:[t,b]}`；四元列表 `[l,t,r,b]` |

## 适配方法（超出覆盖范围时）

写一个适配 JSON（例如 `meta_adapted.json`），把原字段映射到规范形态后调用：

```
python scripts/digitize.py image.png meta_adapted.json out/
```

适配只改字段名/结构，不改数值。若原 meta 缺刻度像素而图上有刻度线，无需适配——脚本自动检测；若刻度线不可见且无 range，向用户/平台要刻度像素或轴范围，不要自造。

## 四类示例

线性折线（刻度仅数值，自动检测刻度线）：

```json
{"chart_type": "line",
 "x_axis": {"label": "time (s)", "scale": "linear", "ticks": [0,2,4,6,8,10]},
 "y_axis": {"label": "response (mV)", "scale": "linear", "ticks": [0,20,40,60,80,100]},
 "series": [{"name": "alpha", "color": "#1f77b4", "type": "line"}]}
```

对数纵轴：

```json
{"chart_type": "line",
 "x_axis": {"label": "dose (mg)", "ticks": [0,2,4,6,8,10]},
 "y_axis": {"label": "intensity (a.u.)", "scale": "log", "ticks": [0.001,0.01,0.1,1,10,100]},
 "series": [{"name": "decay", "color": "tab:red"}, {"name": "growth", "color": "tab:purple"}]}
```

高度比例纵轴：

```json
{"chart_type": "line",
 "x_axis": {"label": "position", "ticks": [0,0.2,0.4,0.6,0.8,1.0]},
 "y_axis": {"label": "fraction of frame height", "scale": "fraction", "ticks": [0,0.25,0.5,0.75,1.0]},
 "series": [{"name": "norm_A", "color": [31,119,180]}]}
```

分组竖棒：

```json
{"chart_type": "bar",
 "x_axis": {"label": "batch id", "ticks": [1,2,3,4,5]},
 "y_axis": {"label": "yield (mg)", "ticks": [0,5,10,15,20,25,30]},
 "series": [{"name": "ctrl", "color": "#1f77b4", "type": "bar"},
            {"name": "treat1", "color": "#ff7f0e", "type": "bar"}]}
```

`examples/example-meta.json` 是一份带像素刻度的完整规范示例（标注为示例）。

## case.json 与 output_contract

meta.json 描述坐标和系列；case.json 描述本次案例及交付合同，两者不能互相替代。运行时有 case.json 必须传 `--case <路径>`， checker 也必须使用同一个 `--case`。

普通文件合同原样保留，不擅自增加 `data/figure/result` 等键：

```json
{"case_id": "demo-01",
 "image": "image.png", "meta": "meta.json",
 "output_contract": {
   "required_files": ["data.csv", "figure.svg", "result.json"],
   "required_result_fields": ["case_id", "status", "summary", "row_count"],
   "custom_case_field": "preserved-verbatim"}}
```

也支持以 `type: object`、`properties`、`required` 表示的 result.json Schema 子集。字段检查包括 `type`、`const`、`enum`，`default`/`const` 只采用合同显式给出的值；`additionalProperties: false` 时按 properties 与平台必需字段的并集投影，`case_id/output_contract/status/sources/uncertainty/changes` 不会被删除。`result_schema`、`result_json_schema` 或 `result`/`result_json` 内的同类 Schema 也可识别。

无法从真实计算结果、case.json 或合同默认值确定的必填字段不会被编造：digitize 保存已生成的 CSV/SVG 与部分 result.json，列出 `pending_fields`/`artifact_errors` 并 exit 1。执行智能体应根据实际合同补充有依据的字段或生成缺文件，再运行 checker；不得虚构审批、测量或验证信息。