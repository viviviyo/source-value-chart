---
name: source-value-chart
description: 把实验数据表变成能直接进论文/汇报的科研图稿，并且每根柱子都能回到源数据的哪一行哪一列。读 csv/tsv/md 表/json 记录/xlsx/pdf 表，按作图要求（或按表结构）定图型与系列，出分组柱/条形/折线/散点/箱线/热图，导出可编辑 SVG + 嵌入字体的 PDF + 定 dpi 的 PNG，然后做七项出厂自检：图元数值溯源、数据完整性、轴标签与单位、图例与系列对齐、SVG 文字未转曲、PDF 无 Type3、PNG 分辨率。当用户要画科研数据图、把数据表变成图、调图表样式、核对图上数字与源表是否一致、或要求"可编辑、可复核、能投稿"的图时使用。触发词：数据图表、科研绘图、柱状图、折线图、散点图、箱线图、热图、误差线、图表样式、图元溯源、可编辑矢量图、figure、chart、plot。
---

# source-value-chart · 科研数据图表生成与编辑

一张图敢不敢放进论文，不取决于好不好看，取决于**图上每个数能不能回到源表的某一格**。
本 Skill 把这句话做成流水线：读表 → 定图 → 出图 → **回源逐点校验** → 出证据。
第四步不是装饰，它正是"图面很漂亮却没人说得清柱高来自哪一列"的解药。

---

## 一、平台评测怎么调用本 Skill（先读这一节）

题面只承诺「Skill 装在 `/skills/weekly-skill`，每个 case 单独跑一遍」。**输入输出路径不要猜**——
脚本自己探测，并把实际用到的目录打印出来，照着它打印的那两行走：

```bash
python /skills/weekly-skill/scripts/run_case.py
#   [探测] 输入 /input（探测命中 /input）→ 输出 /app/output
```

- **输入探测顺序**：`/input` → `/app/input` → `/app/work` → `/app/data` → `/workspace/input` → `/workspace` → `/mnt/data` → `/data` → 当前目录。
- **输出根**：`/app/output` → `/app/outputs` → `/workspace/outputs`，选第一个可写的；其余存在的候选根会**自动镜像一份**
  （验收侧有时扫 `/app/outputs`、`/workspace/outputs`，只写 `/app/output` 可能扫不到）。
- 显式指定（调试用）：`python scripts/run_case.py --input <目录> --out <目录>`。

平台输入是 `/input/case.json` 与 `/input/task.md`，其余附件（csv/xlsx/pdf…）按题面给的放在同一目录。
**先读实际文件，不要按文件名猜内容。**

---

## 二、一条命令跑通（最小调用示例）

```bash
# 1) 直接跑（平台环境）
python /skills/weekly-skill/scripts/run_case.py

# 2) 本地演示（仓库自带示例）
cd /skills/weekly-skill
python scripts/run_case.py --input tests/fixtures/case_basic --out /tmp/out
#   → /tmp/out/figure.svg  figure.pdf  figure.png
#     /tmp/out/plot_map.json  chart_spec.json  CHARTS.md  result.json
#   ✓ status=ok  检查 7/7
```

> 上面这组 `tests/fixtures/case_basic` 是**示例输入**，输出只是接口示意，不是正式案例结果。

`result.json` 的关键字段：

```jsonc
{
  "case_id": "…",                 // 取自 case.json，没有就写 unknown
  "status": "ok",                 // ok / partial / failed
  "output_contract": { … },       // case.json 里点名的字段，原样回填
  "chart": { "type": "bar", "x": "Group", "y": ["Control (mM)"], "error": "SD", … },
  "spec_source": "config",        // config / text-hint / inferred —— 作图意图从哪来的
  "artifacts": ["figure.svg", …],
  "checks": [ { "id": "value_trace", "pass": true, "measured": "6/6 命中", … } ],
  "check_summary": { "total": 7, "passed": 7, "failed": [] },
  "sources": [ { "file": "data.csv", "rows": 3, "columns": [ … ] } ],
  "missing_values": [],           // 没有数值、因此没画进去的格（含定位与原文）
  "censored_values": [],          // 断限值/区间值，图上用的是边界值或下界
  "missing_error_values": [],     // 误差列无值，不按 0 误差绘制
  "embedded_uncertainty_values": [], // 单元格内嵌的 ± 误差，只画中心值并告警
  "structure_issues": [],         // 行宽与表头不一致等结构问题
  "uncertainty": [ … ],           // 所有"没做到"的地方，一条都不藏
  "change_log": [ { "at": "…", "what": "run_case.py 生成图稿" } ]
}
```

---

## 三、产出什么

| 文件 | 角色 | 完成标准 |
| --- | --- | --- |
| `figure.svg` | **可编辑源件** | `svg.fonttype="none"`，文字保持 `<text>` 而不是路径描边；能直接进 Illustrator / Inkscape 改字 |
| `figure.pdf` | 导出件（排版用） | `pdf.fonttype=42` 嵌入 TrueType，**无 `/Type3`** 字形（Type3 = 转曲，不可再改） |
| `figure.png` | 预览 / 投稿位图 | 按 `dpi`（默认 300）出图，PNG `pHYs` 里写真实 dpi |
| `plot_map.json` | **证据：图元 → 源数据** | 每个图元一条 `{series, category, value, source: "data.csv:2#c2"}` |
| `chart_spec.json` | 作图意图的配置快照 | 改它再跑一遍就能复现同一张图（甚至换成别的样式） |
| `CHARTS.md` | 人读的对照表 | 图元 → 源数据表格 + 自检逐条结果 |
| `result.json` | 结构化结果 | 见上；含 case_id、status、sources、uncertainty、change_log |

题面要求"可编辑源文件 + 导出件 + 来源与修改记录"，`figure.svg` + `figure.pdf/png` + `plot_map.json`/`chart_spec.json`/`change_log` 正对应这三项。

---

## 四、它到底怎么做的（四步）

### 1. 读表：`scripts/datasource.py` + `scripts/readers.py`

只依赖**标准库**（镜像里不保证有 pandas/openpyxl/pdfplumber）：

| 格式 | 读法 | 行号含义 |
| --- | --- | --- |
| `.csv` `.tsv` `.txt` `.dat` | 自动判分隔符（`,` / `\t` / `;`），跳过 `#` 注释与空行 | 源文件**物理行号** |
| `.md` | 取第一张 Markdown 表 | 物理行号 |
| `.json` | 数组，或 `data`/`rows`/`records`/`values`/`table`/`items` 键 | 记录序号 |
| `.xlsx` `.xlsm` | `zipfile` 解包 → `workbook.xml` 定位首表 → 解析 `sharedStrings` 与 `inlineStr` | **工作表行号** |
| `.pdf` | `zlib` 解 `stream`，抓 `Tj`/`TJ` 字符串，按 `Tm`/`Td` 断行，再按 2+ 空格切列 | 抽取出的文本行序号（需复核） |

数值解析 `parse_number()` 覆盖实验表的常见写法，**同一套规则同时用于画图和溯源**：

```
12.4   1,234.5   45.2%   12.4±0.8   12.4 (0.8)   <0.01   12–15   −3.2(全角负号)
ND  n.a.  NaN  n.d.  —  空   →  None（缺失就是缺失，绝不当 0）

另外两类会被单独标记，不会被伪装成精确值：
`<0.01` / `>100` → 断限值（censored）；`12–15` → 区间值（range，取下界）
```

> 这就是最容易出事的地方：画图时 `45.2%` 被解析成 45.2，校验时若用裸 `float()`
> 会判"不是数值"→ 假失败；反过来若各处规则不一致 → 真错也发现不了。

### 2. 定图：`scripts/spec.py`

作图意图三级优先，来源写进 `spec_source`，让评审看清这是"按材料定的"还是"模型想的"：

1. **`config`**：输入里的 `chart_spec.json` / `figure_spec.json` / `requirements.json` / `workorder.json`；
2. **`text-hint`**：`case.json` / 配置文件里出现的中英文图型词（柱状→bar、条形→barh、折线→line、散点→scatter、箱线→box、热图→heatmap）；
3. **`inferred`**：第一个非数列当类目、数值列当系列；全数值且 ≥2 列 → 散点。

列名对不上会做一次模糊对齐（忽略大小写、忽略括号单位、允许前缀匹配）；`ylabel`/`unit` 缺省时从源列名里抽（`Control (mM)` → `Control` + `mM`）。

### 3. 出图：`scripts/render.py`

分组柱 / 条形 / 折线 / 散点 / 箱线 / 热图；误差线走 `ax.errorbar(..., yerr=...)`。
样式集中在 `Style`（figsize、dpi、字号、线宽、8 色色板、图例位置、网格）——**可复用配置，不是一次性手调**。

中文字体按候选表探测：`SimHei → Microsoft YaHei → Noto Sans CJK SC → Source Han Sans SC → WenQuanYi Zen Hei → PingFang SC → Heiti SC → SimSun → Arial Unicode MS`。
一个都没有时**不假装成功**：退回 DejaVu Sans，并在 `uncertainty` 里明写"中文标签可能显示为方框，导出件仍是可编辑的"。

### 4. 回源校验：`scripts/check.py` —— 本 Skill 的核心

`plot_map.json` 里每个 `data.csv:2#c2` 都**用同一个 loader 把源文件重读一遍**，按 (行号, 列号) 取回原单元格，
用 `parse_number` 重新解析，与图上值比（容差 `1e-9`）。xlsx 的工作表行号、pdf 的文本行序号都能对上，
因为走的是 loader 而不是"把文件当文本切"。

七项自检，每条都给 `required / measured / pass / evidence`：

| id | 检查什么 | 判据 |
| --- | --- | --- |
| `value_trace` | 图元数值可回溯到源单元格 | 全部命中（任一 ≠ 即失败） |
| `values_complete` | 数据完整 | **实绘点数 = 应绘点数** 且 > 0（分母是源数据本该画出的格数，不是已画出的点数——只数已画的会把缺失判成完整） |
| `axis_labels` | 轴标签与单位齐全且与源列一致 | xlabel 非空；y 轴有标签或单位（heatmap 不要求 y 轴标签）；源列括号里的单位必须出现在标签/单位里 |
| `legend_series` | 图例与系列对齐 | 多系列/折线/散点必须有图例，且**每个系列名都要真的出现在图内文字里** |
| `svg_editable` | SVG 文字未转曲 | `<text>` ≥ 1 |
| `pdf_font_embedded` | PDF 字体嵌入且非位图字形 | `/FontFile` > 0 且 `/Type3` = 0 |
| `png_dpi` | 分辨率符合声明 | `pHYs` 反算 dpi 与 `spec.dpi` 差 ≤ max(2, 1%) |

图注里若写了 `n=12`，额外比对 `caption_n`：与表格实际行数必须一致（`task.md` 与标题两处都扫）。

`status` 的三种取值不是形容词，是判据：

- `ok` —— 七项全过，且没有 `missing_values` / `censored_values` / `missing_error_values` / `embedded_uncertainty_values` / `structure_issues`；
- `partial` —— 图出了，但上面任一类"没做到"非空，`uncertainty` 逐条说明；
- `failed` —— 出不了图（无表、无数值列、配置列对不上、绘图异常），仍写 `result.json`。

只把检查项算 `pass` 而不看这几张"没做到"清单，就会得到"图很漂亮、但少了一根柱子还没人说"的结果——那正是这道题要防的失败。

---

## 五、异常与降级（不编、不猜、不假装）

| 情形 | 处置 | 是否写进 uncertainty |
| --- | --- | --- |
| 输入里没有任何可解析成表的文件 | `status=failed`，说明缺什么 | 是 |
| 有表但没有数值列 | `status=failed`，提示"检查 y 列是否为数值列" | 是 |
| 只有散文、没有表 | `status=failed`，不硬造图 | 是 |
| 单元格是 `ND`/空 | 该点跳过不画（不补 0，也不画假点），逐个列进 `missing_values` 与 `uncertainty`，`status=partial` | 是 |
| 单元格是 `<0.01` / `>100` / `12–15` | 图上用边界值或下界，但逐个列进 `censored_values`，说明"这不是精确值"，`status=partial` | 是 |
| 误差列有空格 | 该点不画误差线（不写成 0 误差，那等于"声称无误差"），列进 `missing_error_values`，`status=partial` | 是 |
| 单元格内嵌误差（`12.4±0.8`，且没给误差列） | 只画中心值，把 `±` 记进 `embedded_uncertainty_values` 并告警"未绘制" | 是 |
| 某行列数与表头不一致（短行/多余分隔符） | 按列序号逐行对齐，不把后续行整体平移；行宽异常列进 `structure_issues`，`status=partial` | 是 |
| 类目名过长或过密（>16 字符 / >8 个） | 自动换行 + 旋转 45°/90°，并告警 | 是 |
| 同一列量级跨度 > 10⁴ | 保留线性轴（不擅自改对数），告警"小值会被压扁" | 是 |
| 显式配置点名的列在表里找不到 | `status=failed`，**不退到结构推断去画另一组系列**（画错系列比画不出来更糟） | 是 |
| 多张表同时存在 | 按 `task.md` 关键词与列名打分选一张，**把其余表名列进 uncertainty** | 是 |
| 无中文字体 | 退回 DejaVu Sans，明写"可能显示为方框" | 是 |
| PDF 是扫描件 / 子集字体无 ToUnicode | 抽不到表 → 按"无表"处理，不猜数字 | 是 |
| 列名与配置对不上 | 模糊对齐一次；仍对不上就报 `找不到 x/y 列` | 是 |
| 绘图抛异常 | `status=failed`，记 `异常类型: 消息` | 是 |
| `case.json` 要求的字段没有产物 | 该键置 `null` 并说明缺哪几项 | 是 |

失败也一定会写出 `result.json`（题面要求"材料缺失、无法判断和运行失败要分别说明"）。

---

## 六、可配置项（`chart_spec.json`，放在输入目录即可生效）

```jsonc
{
  "chart_type": "bar",                       // bar / barh / line / scatter / box / heatmap
  "x": "Group",                              // 类目列（列名，可忽略大小写与单位）
  "y": ["Control (mM)", "Treatment (mM)"],   // 一个或多个系列列
  "error": "SD",                             // 误差线列（可省）
  "title": "ComC 表达量随基因型变化",
  "xlabel": "Group", "ylabel": "ComC 浓度", "unit": "mM",
  "dpi": 300, "figsize": [6.4, 4.2],
  "style": {                                 // 样式块：写出去、也读得回来（可重放）
    "colors": ["#4C72B0", "#DD8452"],
    "legend_pos": "upper right",
    "grid": false, "line_width": 1.2, "marker_size": 4
  }
}
```

不写这个文件也能跑——按表结构推断，并把 `spec_source` 记成 `inferred`。
**但一旦写了 `x`/`y` 而表里对不上，就直接 `failed`**，不会"推断一下"换个系列画给你看。

---

## 七、局限（诚实说明边界）

1. **不做统计推断**：不选检验方法、不算 p 值、不判显著性星号该打在哪（题面明确划给数据分析方向）。若材料给了 `p` 值列，只当作普通数值列处理。
2. **不做多面板组合图的自动排版**：一次一张单图；需要 (a)(b)(c) 拼版请在 `figure.svg` 基础上手工合并。
3. **PDF 表抽取是尽力而为**：仅对"文字层可解压 + 行内列间距可切"的表格有效；扫描件、双栏混排、跨页表会失败——此时会明说而不是猜。
4. **xlsx 只读第一张工作表**（按 `workbook.xml` 顺序），不做公式求值（读缓存值 `v`）、不解析合并单元格。
5. **色彩空间**：输出 RGB，不做 CMYK 转换。
6. **不重画已有图**：本包处理"数据 → 图"，不解析别人画好的图片像素。

---

## 八、自查方法（跑完怎么确认它没骗你）

```bash
python tests/test_chart.py        # 64 项回归，全绿才算能交
```

回归覆盖：数值解析 9 类写法、行列定位（csv/md/json/xlsx/pdf）、作图意图三级优先、
端到端 7 项自检、**篡改一个图元值后溯源必须报错**、`%`/`±` 脏单元格也能溯源、
散文输入与无数值列必须 `failed`、无中文字体必须 warning、镜像输出。

人工复核三步：

1. 打开 `figure.png` 看一眼——中文有没有变方框、图例有没有压住柱子；
2. 打开 `plot_map.json` 随机挑一条 `source`，去源文件那一行那一列核对；
3. 打开 `figure.svg` 用文本编辑器搜 `<text`，确认刻度数字是文字不是路径。

---

## 九、文件清单

```
SKILL.md                 本文件
scripts/datasource.py    表解析 + parse_number + 行列定位
scripts/readers.py       xlsx / pdf 读取（纯标准库）
scripts/spec.py          作图意图 → ChartSpec
scripts/render.py        出图 + 图元溯源 + 三件套导出
scripts/check.py         七项自检（含回源逐点校验）
scripts/run_case.py      平台入口：探测 → 跑 → 镜像
tests/test_chart.py      64 项回归
tests/fixtures/case_basic/  演示用示例输入（非正式案例）
```

依赖：Python ≥ 3.9，`matplotlib`（唯一直接第三方依赖，含 NumPy 传递依赖；其余全用标准库）。
字体：不随包分发，运行时探测系统字体；探测不到会明确降级并在 `uncertainty` 里说明。
