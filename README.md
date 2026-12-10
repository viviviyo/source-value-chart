# source-value-chart · 科研数据图表生成与编辑

> 玻尔产品周赛 · 郑大分站赛（第二期）赛题 02（科研数据图表生成与编辑 · `challenge-1bd90d8a`）参赛作品

图表任务最严重的失败不是"画不出来"，是**画得像但不准**：柱高与源表对不上、图例跟系列错配、
轴单位写成另一个量级、导出的 PDF 文字被转曲再也改不了。更麻烦的是这种错往往不可见——
图很漂亮，但没人说得清每根柱子的数字来自源数据的哪一行。

所以这个 Skill 把顺序钉死：**读表 → 定图 → 出图 → 回源逐点校验 → 出证据**。
先画图再找依据，一定会对不上。

## 用法

```bash
python /skills/weekly-skill/scripts/run_case.py     # 自动探测 /input → /app/output
```

产出七件：

| 文件 | 角色 |
| --- | --- |
| `figure.svg` | 可编辑源件（文字保持 `<text>`，未转曲） |
| `figure.pdf` | 导出件（嵌入 TrueType，无 `/Type3`） |
| `figure.png` | 预览 / 投稿位图（默认 300 dpi，写真实 `pHYs`） |
| `plot_map.json` | 图元 → 源单元格映射（`data.csv:2#c2`） |
| `chart_spec.json` | 作图意图快照，改它可复现同图 |
| `CHARTS.md` | 人读的图元-源数据对照表 + 自检结果 |
| `result.json` | 结构化结果，含 `case_id` / `status` / `checks` / `sources` / `uncertainty` / `change_log` |

## 它查七件事

| 检查 | 判据 | 对应考点 |
| --- | --- | --- |
| `value_trace` | 每个图元回源重解析后必须等于图上值 | 数值与源数据对不上 |
| `values_complete` | 实绘点数 = 应绘点数（分母是源数据本该画出的格数） | 数据缺失被当成完整 |
| `axis_labels` | 轴标签非空，源列单位必须出现在标签或单位里 | 单位/量级写错 |
| `legend_series` | 必须有图例，且每个系列名都真的出现在图内文字里 | 图例与系列错配 |
| `svg_editable` | SVG 里 `<text>` ≥ 1 | 文字被转曲，不可再改 |
| `pdf_font_embedded` | `/FontFile` > 0 且 `/Type3` = 0 | 导出件是位图字形 |
| `png_dpi` | `pHYs` 反算 dpi 与声明一致 | 分辨率不满足投稿 |

图注写了 `n=12` 时会额外比对表格实际行数（`caption_n`）。

## 怎么读表（只依赖标准库）

镜像里不保证有 pandas / openpyxl / pdfplumber，所以三个读取器都是手写的：

| 格式 | 怎么读 | 行号含义 |
| --- | --- | --- |
| csv / tsv / txt / dat | 自动判分隔符，跳过 `#` 注释 | 物理行号 |
| md | 取第一张 Markdown 表 | 物理行号 |
| json | 数组，或 `data`/`rows`/`records`/`values`/`table`/`items` | 记录序号 |
| xlsx / xlsm | `zipfile` 解包，`workbook.xml` 定位首表，解析 `sharedStrings` 与 `inlineStr` | 工作表行号 |
| pdf | `zlib` 解 `stream`，抓 `Tj`/`TJ`，按 `Tm`/`Td` 断行，2+ 空格切列 | 抽取文本行序号（需复核） |

数值解析 `parse_number` 一套规则管两头（画图 + 溯源）：

```
12.4   1,234.5   45.2%   12.4±0.8   12.4 (0.8)   <0.01   12–15   −3.2(全角负号)
ND  n.a.  NaN  n.d.  —  空  →  None（缺失就是缺失，绝不当 0）
```

这一条是踩出来的：如果画图用 `parse_number`、校验用裸 `float()`，`45.2%` 会一边是 45.2、
一边"不是数值"→ 假失败；反过来规则不一致，真错也发现不了。

## 定图的优先级

1. `config` —— 输入里的 `chart_spec.json` / `figure_spec.json` / `requirements.json` / `workorder.json`
2. `text-hint` —— `case.json` 或配置文件里的中英文图型词
3. `inferred` —— 第一个非数列当类目、数值列当系列；全数值 ≥2 列 → 散点

用了哪一级会写进 `result.json` 的 `spec_source`，评审能看出这是"按材料定的"还是"模型想的"。

## 缺失与断限值：说出来，不藏

真实实验表一定有 `ND`、`<0.01`、`12–15` 这种格。处理原则是**既不补 0，也不装作没看见**：

| 情况 | 图怎么画 | 记录在哪 |
| --- | --- | --- |
| `ND` / 空 / `n.a.` | 该点不画（不补 0，不画假点） | `missing_values` + `uncertainty`，`status=partial` |
| `<0.01` / `>100`（断限值） | 用边界值 | `censored_values`，注明"不是精确值" |
| `12–15`（区间） | 用下界 | `censored_values`，注明"取下界" |
| 误差列有个空格 | 该点不画误差线（**不写成 0 误差**） | `uncertainty` |
| 配置点名的列在表里找不到 | 不出图 | `status=failed`（画错系列比画不出来更糟） |

这一条是验收会话逼出来的：改之前，5 个数据格里缺 1 个，`values_complete` 仍以"已画出的 4 个点"
为分母判通过，`status=ok`、`uncertainty=[]` —— 图很漂亮，但没人知道少了一根柱子。

## 实测一例

示例输入 `tests/fixtures/case_basic`（3 组 × 2 系列 + SD 误差列）：

```
✓ status=ok  检查 7/7
value_trace  6/6 命中        svg_editable  <text> 17 / <path> 22
pdf_font     FontFile×1 Type3×0    png_dpi  300 dpi
```

`CHARTS.md` 里逐行给出 `WT / Control / 12.4 / data.csv:2#c2` 这样的对照，
拿任意一条去源文件第 2 行第 2 列核对，值必须相同。

## 它不做什么

- **不做统计推断**：不选检验、不算 p、不判显著性星号位置（题面明确划给数据分析方向）。
- **不做多面板拼版**：一次一张单图，需要 (a)(b)(c) 请在 `figure.svg` 上手工合并。
- **PDF 表抽取是尽力而为**：扫描件 / 双栏混排 / 跨页表会失败，此时明说，不猜数字。
- **xlsx 只读首表**，不求值公式（读缓存值），不处理合并单元格。
- **不做 CMYK**，输出 RGB。

## 自测

```bash
python tests/test_chart.py     # 64 项，全绿
```

覆盖：9 类数值写法、五种格式的行列定位、作图意图三级优先、端到端 7 项自检、
**篡改一个图元值后溯源必须报错**、`%`/`±` 脏单元格仍可溯源、xlsx/pdf 端到端、
散文输入与无数值列必须 `failed`、无中文字体必须 warning、镜像输出；
以及验收会话逼出来的那一批：缺失值必须 `partial` 并进 `missing_values`、
断限值必须标记、误差缺失不许画成 0 误差、配置列对不上必须 `failed`、
分号 CSV + 表头注释能读、样式块写得出去也读得回来、图例缺系列名要抓得住、
`task.md` 里的 `n=` 也要比对、`case_id` 缺失写 `unknown`。

## 目录

```
p2-datachart/
├── SKILL.md
├── README.md
├── GITHUB_URL.txt
├── scripts/
│   ├── datasource.py   表解析 + parse_number + 行列定位
│   ├── readers.py      xlsx / pdf 读取（纯标准库）
│   ├── spec.py         作图意图 → ChartSpec
│   ├── render.py       出图 + 图元溯源 + 三件套导出
│   ├── check.py        七项自检（含回源逐点校验）
│   └── run_case.py     平台入口：探测 → 跑 → 镜像
└── tests/
    ├── test_chart.py
    └── fixtures/case_basic/   示例输入（非正式案例）
```

## 依赖

Python ≥ 3.9 + `matplotlib`（唯一直接第三方依赖，含 NumPy 传递依赖，其余全标准库）。
字体不随包分发，运行时探测系统 CJK 字体；探测不到会退回 DejaVu Sans 并在 `uncertainty` 里说明"中文可能显示为方框"。
