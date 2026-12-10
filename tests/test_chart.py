#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""p2-datachart 回归测试。

    python tests/test_chart.py

覆盖四类断言：
1. 数值解析与行列定位（源单元格的写法千奇百怪，但溯源必须走同一套规则）；
2. 作图意图的三级优先级（显式配置 > 文本提示 > 结构推断）；
3. 导出件质量（SVG 文字未转曲、PDF 无 Type3、PNG dpi、中文字体降级要说实话）；
4. 退化输入不撒谎（只有散文 / 没有数值列 → status=failed，而不是硬画一张空图）。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
_FIXTURE = _HERE / "fixtures" / "case_basic"
sys.path.insert(0, str(_ROOT / "scripts"))

import check as CK  # noqa: E402
import datasource as DS  # noqa: E402
import readers as RDR  # noqa: E402
import render as RD  # noqa: E402
import run_case  # noqa: E402
import spec as SP  # noqa: E402

_TMP = Path(tempfile.mkdtemp(prefix="p2_datachart_test_"))


def _mkcase(name: str, files: dict[str, str]) -> Path:
    d = _TMP / name
    d.mkdir(parents=True, exist_ok=True)
    for fn, body in files.items():
        (d / fn).write_text(body, encoding="utf-8")
    return d


def _col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _make_xlsx(path: Path, header: list, rows: list[list]) -> None:
    """用标准库拼一个最小 xlsx（inlineStr + 内联数值），不依赖 openpyxl。"""
    body = []
    for r, row in enumerate([header] + rows, start=1):
        cells = []
        for c, val in enumerate(row, start=1):
            ref = f"{_col(c)}{r}"
            if isinstance(val, (int, float)):
                cells.append(f'<c r="{ref}"><v>{val}</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{val}</t></is></c>')
        body.append(f'<row r="{r}">' + "".join(cells) + "</row>")
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    sheet = (f'<?xml version="1.0" encoding="UTF-8"?><worksheet {ns}>'
             f'<sheetData>{"".join(body)}</sheetData></worksheet>')
    workbook = (f'<?xml version="1.0" encoding="UTF-8"?><workbook {ns} {rns}>'
                f'<sheets><sheet name="S1" sheetId="1" r:id="rId1"/></sheets></workbook>')
    rels = ('<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
            'relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet)


def _make_pdf(path: Path, rows: list[str]) -> None:
    """拼一个只有一页、内容流用 FlateDecode 压缩的最小 PDF。"""
    ops = ["BT /F1 9 Tf"]
    y = 700
    for line in rows:
        ops.append(f"1 0 0 1 50 {y} Tm ({line}) Tj")
        y -= 20
    ops.append("ET")
    stream = zlib.compress("\n".join(ops).encode("latin-1"))
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode() + b"0000000000 65535 f \n"
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n"
            f"{xref_at}\n%%EOF\n").encode()
    path.write_bytes(bytes(out))


# ---------------------------------------------------------------- 1. 数值解析

class TestParseNumber(unittest.TestCase):
    def test_plain(self) -> None:
        for text, want in (("12.4", 12.4), ("-3.2", -3.2), ("+7", 7.0), ("1e-3", 0.001)):
            self.assertEqual(DS.parse_number(text), want, text)

    def test_thousands_separator(self) -> None:
        self.assertEqual(DS.parse_number("1,234.5"), 1234.5)
        self.assertEqual(DS.parse_number("1，234.5"), 1234.5)

    def test_percent(self) -> None:
        self.assertEqual(DS.parse_number("45.2%"), 45.2)
        self.assertEqual(DS.parse_number("45.2％"), 45.2)

    def test_pm_and_paren(self) -> None:
        self.assertEqual(DS.parse_number("12.4±0.8"), 12.4)
        self.assertEqual(DS.parse_number("12.4 +/- 0.8"), 12.4)
        self.assertEqual(DS.parse_number("12.4 (0.8)"), 12.4)

    def test_censored_and_range(self) -> None:
        self.assertEqual(DS.parse_number("<0.01"), 0.01)
        self.assertEqual(DS.parse_number("12–15"), 12.0)

    def test_fullwidth_minus(self) -> None:
        self.assertEqual(DS.parse_number("\u22123.2"), -3.2)

    def test_missing_is_none_not_zero(self) -> None:
        for text in ("", "  ", "ND", "n.d.", "n.a.", "NaN", "-", "—", "未测"):
            self.assertIsNone(DS.parse_number(text), text)


# ---------------------------------------------------------------- 2. 行列定位

class TestLocator(unittest.TestCase):
    def test_csv_line_numbers_are_physical(self) -> None:
        t = DS.load_csv(_FIXTURE / "data.csv")
        self.assertEqual(t.header, ["Group", "Control (mM)", "Treatment (mM)", "SD"])
        self.assertEqual(len(t.rows), 3)
        # 表头占第 1 行，首条数据在第 2 行
        self.assertEqual(t.rows[0][1].line, 2)
        self.assertEqual(t.rows[2][1].line, 4)
        self.assertEqual(t.locator(t.rows[0][1]), "data.csv:2#c2")

    def test_md_table_keeps_physical_line(self) -> None:
        p = _mkcase("md", {"t.md": "# 结果\n\n说明文字。\n\n"
                                   "| 组别 | 均值 (mg) | SD |\n| --- | --- | --- |\n| A | 3.1 | 0.2 |\n"})
        t = DS.load_md_table(p / "t.md")
        self.assertEqual(t.header, ["组别", "均值 (mg)", "SD"])
        self.assertEqual(t.rows[0][2].line, 7)
        self.assertEqual(t.numbers(1)[0][1], 3.1)

    def test_json_records(self) -> None:
        p = _mkcase("json", {"d.json": json.dumps({"data": [{"g": "A", "v": 2}, {"g": "B", "v": 5}]})})
        t = DS.load_json_records(p / "d.json")
        self.assertEqual(t.header, ["g", "v"])
        self.assertEqual(t.numbers(1)[-1][1], 5.0)

    def test_column_lookup_tolerates_unit_and_case(self) -> None:
        t = DS.load_csv(_FIXTURE / "data.csv")
        self.assertEqual(t.col_index("control"), 1)
        self.assertEqual(t.col_index("Control"), 1)
        self.assertEqual(t.col_index("Treatment (mM)"), 2)
        self.assertIsNone(t.col_index("不存在"))

    def test_unit_of(self) -> None:
        self.assertEqual(DS.unit_of("Control (mM)"), "mM")
        self.assertEqual(DS.unit_of("浓度（mmol/L）"), "mmol/L")
        self.assertEqual(DS.unit_of("Group"), "")


# ---------------------------------------------------------------- 3. 作图意图

class TestSpec(unittest.TestCase):
    def setUp(self) -> None:
        self.table = DS.load_csv(_FIXTURE / "data.csv")

    def test_explicit_config_wins(self) -> None:
        cfg = json.loads((_FIXTURE / "chart_spec.json").read_text(encoding="utf-8"))
        s = SP.build_spec(self.table, {}, cfg, "chart_spec.json")
        self.assertEqual(s.chart_type, "bar")
        self.assertEqual(s.x, "Group")
        self.assertEqual(s.y, ["Control (mM)", "Treatment (mM)"])
        self.assertEqual(s.error, "SD")
        self.assertEqual(s.style.dpi, 300)
        self.assertEqual(s.spec_source, "config")

    def test_inferred_from_structure(self) -> None:
        s = SP.build_spec(self.table, {}, {}, "")
        self.assertEqual(s.x, "Group")
        self.assertEqual(s.y, ["Control (mM)", "Treatment (mM)", "SD"])
        self.assertEqual(s.spec_source, "inferred")
        self.assertEqual(s.ylabel, "Control")
        self.assertEqual(s.unit, "mM")

    def test_text_hint_for_chart_type(self) -> None:
        s = SP.build_spec(self.table, {"note": "请画成折线图"}, {}, "")
        self.assertEqual(s.chart_type, "line")
        self.assertEqual(s.spec_source, "text-hint")

    def test_all_numeric_columns_fall_back_to_scatter(self) -> None:
        p = _mkcase("num2", {"n.csv": "x,y\n1,2\n2,4\n3,9\n"})
        s = SP.build_spec(DS.load_csv(p / "n.csv"), {}, {}, "")
        self.assertEqual(s.chart_type, "scatter")
        self.assertEqual(s.y, ["y"])

    def test_unknown_columns_get_aligned_by_prefix(self) -> None:
        s = SP.build_spec(self.table, {"chart": {"x": "group", "y": ["control"]}}, {}, "")
        self.assertEqual(s.x, "Group")
        self.assertEqual(s.y, ["Control (mM)"])


# ---------------------------------------------------------------- 4. 端到端

class TestEndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.out = _TMP / "e2e"
        cls.res = run_case.run(_FIXTURE, cls.out)

    def test_status_ok(self) -> None:
        self.assertEqual(self.res["status"], "ok", self.res["uncertainty"])
        self.assertEqual(self.res["check_summary"]["failed"], [])

    def test_case_id_and_output_contract(self) -> None:
        saved = json.loads((self.out / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["case_id"], "demo-chart-01")
        # case.json 里点名的字段一个都不能少（平台按这些键取值）
        declared = json.loads((_FIXTURE / "case.json").read_text(encoding="utf-8"))["output_contract"]
        for key in declared:
            self.assertIn(key, saved, key)
        self.assertEqual(saved["chart"]["type"], "bar")
        self.assertEqual(saved["checks"][0]["id"], "value_trace")
        self.assertTrue(saved["sources"])
        self.assertIsInstance(saved["uncertainty"], list)
        # 本包自己的交付约定单独一栏，不跟平台契约混在一起
        self.assertEqual(saved["delivery"]["primary"], "figure.svg")
        self.assertIn("plot_map.json", saved["delivery"]["evidence"])
        self.assertTrue(saved["change_log"])

    def test_all_artifacts_written(self) -> None:
        for name in ("figure.svg", "figure.pdf", "figure.png", "plot_map.json",
                     "chart_spec.json", "CHARTS.md", "result.json"):
            self.assertTrue((self.out / name).is_file(), name)

    def test_plot_map_traces_every_point(self) -> None:
        pm = json.loads((self.out / "plot_map.json").read_text(encoding="utf-8"))
        self.assertEqual(pm["n_points"], 6)
        for pt in pm["points"]:
            self.assertRegex(pt["source"], r"^data\.csv:\d+#c\d+$")

    def test_value_trace_hits_every_point(self) -> None:
        table = DS.load_csv(_FIXTURE / "data.csv")
        spec = SP.build_spec(table, {}, json.loads((_FIXTURE / "chart_spec.json").read_text(encoding="utf-8")))
        rendered = RD.render(table, spec, _TMP / "trace", stem="figure")
        r = CK.check_value_trace(table, rendered)
        self.assertTrue(r["pass"], r["evidence"])
        self.assertEqual(r["measured"], "6/6 命中")

    def test_svg_text_is_editable(self) -> None:
        r = CK.check_svg_editable([str(self.out / "figure.svg")])
        self.assertTrue(r["pass"])
        self.assertIn("<text>", r["measured"])

    def test_pdf_has_no_type3(self) -> None:
        r = CK.check_pdf_font([str(self.out / "figure.pdf")])
        self.assertTrue(r["pass"], r["measured"])

    def test_png_dpi(self) -> None:
        self.assertEqual(CK.png_dpi(self.out / "figure.png"), 300)
        self.assertTrue(CK.check_png_dpi([str(self.out / "figure.png")], 300)["pass"])
        # 声明的 dpi 与实物不符时要能报错
        self.assertFalse(CK.check_png_dpi([str(self.out / "figure.png")], 150)["pass"])

    def test_labels_and_legend(self) -> None:
        table = DS.load_csv(_FIXTURE / "data.csv")
        spec = SP.build_spec(table, {}, json.loads((_FIXTURE / "chart_spec.json").read_text(encoding="utf-8")))
        rendered = RD.render(table, spec, _TMP / "labels", stem="figure")
        self.assertTrue(CK.check_labels(spec, table)["pass"])
        self.assertTrue(CK.check_legend(spec, rendered)["pass"])

    def test_check_fails_on_tampered_value(self) -> None:
        """把图上的一个值改掉，溯源检查必须发现。"""
        table = DS.load_csv(_FIXTURE / "data.csv")
        spec = SP.build_spec(table, {}, json.loads((_FIXTURE / "chart_spec.json").read_text(encoding="utf-8")))
        rendered = RD.render(table, spec, _TMP / "tamper", stem="figure")
        rendered.plot_map[0].value = 999.0
        r = CK.check_value_trace(table, rendered)
        self.assertFalse(r["pass"])
        self.assertTrue(any("≠" in e for e in r["evidence"]))


class TestValueTraceWithMessyCells(unittest.TestCase):
    """源表里带 % / ± / < 的写法，画图和溯源必须走同一套解析。"""

    def test_percent_and_pm_sources(self) -> None:
        d = _mkcase("messy", {
            "case.json": '{"case_id":"messy-1"}',
            "m.csv": "组别,抑制率 (%),IC50 (μM),SD\n"
                     "A,45.2%,12.4±0.8,0.8\n"
                     "B,<0.01,9.1±0.3,0.3\n",
        })
        out = _TMP / "messy_out"
        res = run_case.run(d, out)
        trace = next(c for c in res["checks"] if c["id"] == "value_trace")
        self.assertTrue(trace["pass"], trace["evidence"])


class TestGracefulDegrade(unittest.TestCase):
    def test_prose_only_material_fails_honestly(self) -> None:
        d = _mkcase("prose", {
            "case.json": '{"case_id":"prose-1"}',
            "notes.txt": "这次实验整体趋势是上升的，但具体数字我还没整理。\n",
            "task.md": "画一张柱状图。\n",
        })
        res = run_case.run(d, _TMP / "prose_out")
        self.assertEqual(res["status"], "failed")
        self.assertTrue(res["uncertainty"])
        self.assertTrue((_TMP / "prose_out" / "result.json").is_file())

    def test_no_numeric_column_fails(self) -> None:
        d = _mkcase("nonum", {
            "case.json": '{"case_id":"nonum-1"}',
            "t.csv": "组别,备注\nA,待测\nB,待测\n",
        })
        res = run_case.run(d, _TMP / "nonum_out")
        self.assertEqual(res["status"], "failed")
        self.assertTrue(any("没有画出任何数值点" in u for u in res["uncertainty"]))

    def test_missing_font_warns_instead_of_pretending(self) -> None:
        warnings = RD.apply_style(SP.ChartSpec(), "")
        self.assertTrue(any("方框" in w for w in warnings))
        # 恢复正常设置，避免污染后续用例
        RD.apply_style(SP.ChartSpec(), RD.pick_cjk_font())

    def test_md_table_case_runs(self) -> None:
        d = _mkcase("mdcase", {
            "case.json": '{"case_id":"md-1","chart":{"chart_type":"line","x":"时间","y":["产量 (kg)"]}}',
            "result.md": "## 产量\n\n| 时间 | 产量 (kg) |\n| --- | --- |\n| Q1 | 12 |\n| Q2 | 18 |\n| Q3 | 15 |\n",
        })
        res = run_case.run(d, _TMP / "md_out")
        self.assertEqual(res["status"], "ok", res["uncertainty"])
        self.assertEqual(res["chart"]["type"], "line")


class TestOutputContract(unittest.TestCase):
    """case.json 点名的字段必须全部出现在 result.json 里；没有对应产物的要置 null 并说明。"""

    def test_alias_and_missing(self) -> None:
        d = _mkcase("contract", {
            "case.json": json.dumps({"case_id": "c-1", "output_contract": {
                "figure": None, "evidence": None, "checks": None,
                "narrative": None, "status": None}}, ensure_ascii=False),
            "d.csv": "组别,值\nA,1\nB,2\nC,3\n",
        })
        res = run_case.run(d, _TMP / "contract_out")
        saved = json.loads((_TMP / "contract_out" / "result.json").read_text(encoding="utf-8"))
        for key in ("figure", "evidence", "checks", "narrative", "status"):
            self.assertIn(key, saved, key)
        self.assertEqual(saved["figure"], saved["artifacts"])
        self.assertIsNone(saved["narrative"])
        self.assertTrue(any("narrative" in u for u in saved["uncertainty"]))


class TestBinarySources(unittest.TestCase):
    """镜像里没有 openpyxl / pdfplumber，源数据可能是 xlsx 或 pdf —— 照样要能读要能溯源。"""

    def test_xlsx_header_rows_and_line_numbers(self) -> None:
        p = _TMP / "x" / "d.xlsx"
        p.parent.mkdir(parents=True, exist_ok=True)
        _make_xlsx(p, ["Group", "Control (mM)", "Treatment (mM)"],
                   [["WT", 12.4, 18.9], ["KO", 9.8, 11.2]])
        t = DS.load_xlsx(p)
        self.assertEqual(t.header, ["Group", "Control (mM)", "Treatment (mM)"])
        self.assertEqual(len(t.rows), 2)
        # 表头在工作表第 1 行，第一条数据在第 2 行
        self.assertEqual(t.rows[0][1].line, 2)
        self.assertEqual(t.rows[0][1].num, 12.4)
        self.assertEqual(t.locator(t.rows[1][2]), "d.xlsx:3#c3")

    def test_xlsx_case_runs_end_to_end(self) -> None:
        d = _TMP / "xlsxcase"
        d.mkdir(parents=True, exist_ok=True)
        _make_xlsx(d / "data.xlsx", ["基因型", "表达量 (FPKM)", "SD"],
                   [["WT", 12.4, 0.8], ["KO", 9.8, 0.6], ["Rescue", 11.9, 0.7]])
        (d / "case.json").write_text(
            '{"case_id":"xlsx-1","output_contract":{"chart":null,"checks":null,'
            '"sources":null,"uncertainty":null}}', encoding="utf-8")
        res = run_case.run(d, _TMP / "xlsx_out")
        self.assertEqual(res["status"], "ok", res["uncertainty"])
        self.assertEqual(res["check_summary"]["failed"], [])
        self.assertEqual(res["sources"][0]["file"], "data.xlsx")

    def test_xlsx_without_data_is_skipped_not_crashed(self) -> None:
        p = _TMP / "x" / "empty.xlsx"
        p.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(p, "w") as zf:
            zf.writestr("xl/workbook.xml", "<workbook/>")
        self.assertIsNone(DS.reload(p))

    def test_pdf_text_lines_extracted(self) -> None:
        p = _TMP / "x" / "t.pdf"
        p.parent.mkdir(parents=True, exist_ok=True)
        _make_pdf(p, ["Group  Control  Treatment", "WT  12.4  18.9", "KO  9.8  11.2"])
        lines = RDR.pdf_lines(p)
        self.assertEqual(len(lines), 3)
        header, rows = RDR.pdf_table(lines)
        self.assertEqual(header, ["Group", "Control", "Treatment"])
        self.assertEqual(rows[1][1], ["KO", "9.8", "11.2"])

    def test_pdf_case_runs_end_to_end(self) -> None:
        d = _TMP / "pdfcase"
        d.mkdir(parents=True, exist_ok=True)
        _make_pdf(d / "appendix.pdf",
                  ["Group  Value  SD", "A  3.1  0.2", "B  5.4  0.3", "C  4.0  0.4"])
        (d / "case.json").write_text('{"case_id":"pdf-1","chart":{"chart_type":"bar","x":"Group","y":["Value"]}}',
                                    encoding="utf-8")
        res = run_case.run(d, _TMP / "pdf_out")
        self.assertEqual(res["status"], "ok", res["uncertainty"])
        trace = next(c for c in res["checks"] if c["id"] == "value_trace")
        self.assertTrue(trace["pass"], trace["evidence"])

    def test_pdf_without_text_fails_honestly(self) -> None:
        d = _TMP / "pdfempty"
        d.mkdir(parents=True, exist_ok=True)
        (d / "scan.pdf").write_bytes(b"%PDF-1.4\n% scanned image, no text layer\n%%EOF\n")
        (d / "case.json").write_text('{"case_id":"pdf-2"}', encoding="utf-8")
        res = run_case.run(d, _TMP / "pdfempty_out")
        self.assertEqual(res["status"], "failed")
        self.assertTrue(res["uncertainty"])


class TestHonestFailurePaths(unittest.TestCase):
    """验收会话揪出来的那一类问题：不是画不出来，是"画出来了但没说实话"。"""

    def test_missing_cell_is_reported_not_hidden(self) -> None:
        d = _mkcase("miss", {
            "case.json": '{"case_id":"miss-1"}',
            "m.csv": "组别,表达量 (FPKM)\nWT,12.4\nKO,ND\nRescue,11.9\n",
        })
        res = run_case.run(d, _TMP / "miss_out")
        self.assertEqual(res["status"], "partial")
        self.assertEqual(len(res["missing_values"]), 1)
        self.assertEqual(res["missing_values"][0]["category"], "KO")
        comp = next(c for c in res["checks"] if c["id"] == "values_complete")
        self.assertFalse(comp["pass"])
        self.assertIn("实绘 2 / 应绘 3", comp["measured"])
        self.assertTrue(any("没有数值" in u for u in res["uncertainty"]))

    def test_censored_value_is_flagged(self) -> None:
        d = _mkcase("cens", {
            "case.json": '{"case_id":"cens-1"}',
            "c.csv": "组别,抑制率 (%),检测限\nA,45.2,<0.01\nB,63.1,<0.01\n",
        })
        res = run_case.run(d, _TMP / "cens_out")
        self.assertEqual(res["status"], "partial")
        kinds = {c["kind"] for c in res["censored_values"]}
        self.assertEqual(kinds, {"censored"})
        self.assertTrue(any("断限值" in u for u in res["uncertainty"]))

    def test_missing_error_is_not_zero_error(self) -> None:
        d = _mkcase("err", {
            "case.json": '{"case_id":"err-1","chart":{"x":"组别","y":["值"],"error":"SD"}}',
            "e.csv": "组别,值,SD\nA,1,0.2\nB,2,ND\n",
        })
        res = run_case.run(d, _TMP / "err_out")
        self.assertTrue(any("误差列" in u for u in res["uncertainty"]))

    def test_explicit_config_mismatch_fails_loudly(self) -> None:
        d = _mkcase("badcol", {
            "case.json": '{"case_id":"bad-1","chart":{"x":"组别","y":["根本不存在的列"]}}',
            "b.csv": "组别,值\nA,1\nB,2\n",
        })
        res = run_case.run(d, _TMP / "bad_out")
        self.assertEqual(res["status"], "failed")
        self.assertTrue(any("根本不存在的列" in u for u in res["uncertainty"]))
        # 失败时不能偷偷退到"按表结构推断"画另一组系列
        self.assertFalse((_TMP / "bad_out" / "figure.svg").exists())

    def test_case_id_falls_back_to_unknown(self) -> None:
        d = _mkcase("noid", {"case.json": '{"task":"x"}', "n.csv": "组别,值\nA,1\nB,2\n"})
        res = run_case.run(d, _TMP / "noid_out")
        self.assertEqual(res["case_id"], "unknown")


class TestReadAndReplay(unittest.TestCase):
    def test_semicolon_csv_with_header_comment(self) -> None:
        p = _TMP / "semi" / "s.csv"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# 导出时间 2026-12-01\n# 仪器 ABI7500\n组别;值;SD\nA;1.5;0.1\nB;2.5;0.2\n",
                     encoding="utf-8")
        t = DS.load_csv(p)
        self.assertEqual(t.header, ["组别", "值", "SD"])
        self.assertEqual(t.delimiter, ";")
        self.assertEqual(len(t.rows), 2)
        self.assertEqual(t.rows[1][1].num, 2.5)

    def test_style_block_is_read_back(self) -> None:
        d = _mkcase("style", {
            "case.json": '{"case_id":"style-1"}',
            "s.csv": "组别,值\nA,1\nB,2\n",
            "chart_spec.json": json.dumps({
                "chart_type": "bar", "x": "组别", "y": ["值"], "dpi": 200,
                "style": {"colors": ["#FF0000", "#00FF00"], "legend_pos": "lower left",
                          "grid": True, "line_width": 2.5, "marker_size": 7},
            }, ensure_ascii=False),
        })
        res = run_case.run(d, _TMP / "style_out")
        saved = json.loads((_TMP / "style_out" / "chart_spec.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["style"]["colors"][0], "#FF0000")
        self.assertEqual(saved["style"]["legend_pos"], "lower left")
        self.assertTrue(saved["style"]["grid"])
        self.assertEqual(saved["style"]["line_width"], 2.5)
        self.assertEqual(res["chart"]["dpi"], 200)

    def test_legend_check_catches_missing_series_name(self) -> None:
        svg = _TMP / "leg.svg"
        svg.write_text('<svg><g id="legend_1"><text>甲</text></g>'
                       '<text>刻度</text></svg>', encoding="utf-8")
        res = RD.RenderResult(artifacts=[str(svg)], plot_map=[], font_used="",
                             axes_summary={"series": ["甲", "乙"]})
        r = CK.check_legend(SP.ChartSpec(chart_type="bar"), res)
        self.assertFalse(r["pass"])
        self.assertIn("乙", str(r["evidence"]))

    def test_caption_n_from_task_md_is_checked(self) -> None:
        d = _mkcase("capn", {
            "case.json": '{"case_id":"cap-1"}',
            "c.csv": "组别,值\nA,1\nB,2\n",
            "task.md": "画柱状图。图注：各组表达量（n=9）。\n",
        })
        res = run_case.run(d, _TMP / "capn_out")
        cap = [c for c in res["checks"] if c["id"] == "caption_n"]
        self.assertTrue(cap, "task.md 里的 n= 应该被扫到")
        self.assertFalse(cap[0]["pass"])


class TestCaptionAndMirror(unittest.TestCase):
    def test_caption_n_mismatch_is_reported(self) -> None:
        table = DS.load_csv(_FIXTURE / "data.csv")
        r = CK.check_caption_n(table, SP.ChartSpec(), "ComC 表达量（n=12）")
        self.assertIsNotNone(r)
        self.assertFalse(r["pass"])

    def test_caption_n_absent_is_skipped(self) -> None:
        table = DS.load_csv(_FIXTURE / "data.csv")
        self.assertIsNone(CK.check_caption_n(table, SP.ChartSpec(), "ComC 表达量"))

    def test_mirror_outputs_copies(self) -> None:
        main = _TMP / "mir" / "main"
        alt = _TMP / "mir" / "alt"
        main.mkdir(parents=True, exist_ok=True)
        alt.parent.mkdir(parents=True, exist_ok=True)
        (main / "result.json").write_text('{"status":"ok"}', encoding="utf-8")
        done = run_case.mirror_outputs(main, ("result.json",), (str(main), str(alt)))
        self.assertEqual(done, [str(alt)])
        self.assertEqual((alt / "result.json").read_text(encoding="utf-8"), '{"status":"ok"}')

    def test_mirror_skips_missing_parent(self) -> None:
        main = _TMP / "mir2" / "main"
        main.mkdir(parents=True, exist_ok=True)
        (main / "result.json").write_text("{}", encoding="utf-8")
        self.assertEqual(run_case.mirror_outputs(main, ("result.json",), (str(main.parent / "x" / "deep"),)), [])


class TestRound2Regressions(unittest.TestCase):
    def test_cell_embedded_uncertainty_is_preserved_and_warned(self) -> None:
        d = _mkcase("round2_embedded_error", {
            "case.json": json.dumps({
                "case_id": "embedded-error",
                "chart": {"chart_type": "bar", "x": "Group", "y": ["Value"]},
            }),
            "d.csv": "Group,Value\nA,12.4\u00b10.8\nB,10.0\n",
        })
        res = run_case.run(d, _TMP / "round2_embedded_error_out")
        self.assertEqual(res["status"], "partial")
        self.assertEqual(len(res["embedded_uncertainty_values"]), 1)
        self.assertEqual(res["embedded_uncertainty_values"][0]["uncertainty"], 0.8)
        self.assertTrue(any("内嵌误差" in warning for warning in res["uncertainty"]))

    def test_barh_config_is_not_reinterpreted_as_bar(self) -> None:
        d = _mkcase("round2_barh", {
            "case.json": json.dumps({
                "case_id": "barh-regression",
                "chart": {"chart_type": "barh", "x": "Group", "y": ["Value"]},
            }),
            "d.csv": "Group,Value\nA,1\nB,2\n",
        })
        res = run_case.run(d, _TMP / "round2_barh_out")
        self.assertEqual(res["status"], "ok", res["uncertainty"])
        self.assertEqual(res["chart"]["type"], "barh")

    def test_box_chart_renders_with_current_matplotlib(self) -> None:
        d = _mkcase("round2_box", {
            "case.json": json.dumps({
                "case_id": "box-regression",
                "chart": {"chart_type": "box", "x": "Group", "y": ["Value"]},
            }),
            "d.csv": "Group,Value\nA,1\nA,2\nB,3\nB,4\n",
        })
        res = run_case.run(d, _TMP / "round2_box_out")
        self.assertEqual(res["status"], "ok", res["uncertainty"])
        trace = next(c for c in res["checks"] if c["id"] == "value_trace")
        self.assertEqual(trace["measured"], "4/4 命中")

    def test_box_with_two_series_draws_and_traces_both(self) -> None:
        d = _mkcase("round2_box_multi", {
            "case.json": json.dumps({
                "case_id": "box-multi",
                "chart": {"chart_type": "box", "x": "Group", "y": ["Y1", "Y2"]},
            }),
            "d.csv": "Group,Y1,Y2\nA,1,2\nA,1.5,2.5\nB,3,4\nB,3.5,4.5\n",
        })
        res = run_case.run(d, _TMP / "round2_box_multi_out")
        self.assertEqual(res["status"], "ok", res["uncertainty"])
        trace = next(c for c in res["checks"] if c["id"] == "value_trace")
        complete = next(c for c in res["checks"] if c["id"] == "values_complete")
        legend = next(c for c in res["checks"] if c["id"] == "legend_series")
        self.assertEqual(trace["measured"], "8/8 命中")
        self.assertIn("实绘 8 / 应绘 8", complete["measured"])
        self.assertTrue(legend["pass"], legend)

    def test_heatmap_uses_axis_labels_without_empty_legend(self) -> None:
        d = _mkcase("round2_heatmap_legend", {
            "case.json": json.dumps({
                "case_id": "heatmap-legend",
                "chart": {"chart_type": "heatmap", "x": "Group", "y": ["A", "B"]},
            }),
            "d.csv": "Group,A,B\nG1,1,2\nG2,1.5,2.5\n",
        })
        res = run_case.run(d, _TMP / "round2_heatmap_legend_out")
        legend = next(c for c in res["checks"] if c["id"] == "legend_series")
        self.assertTrue(legend["pass"], legend)
        svg = (_TMP / "round2_heatmap_legend_out" / "figure.svg").read_text(
            encoding="utf-8", errors="replace"
        )
        self.assertNotIn('id="legend_1"', svg)

    def test_ragged_short_row_is_not_silently_dropped(self) -> None:
        d = _mkcase("round2_ragged_short", {
            "case.json": json.dumps({
                "case_id": "ragged-short",
                "chart": {"chart_type": "bar", "x": "Group", "y": ["Value"]},
            }),
            "d.csv": "Group,Value\nA,1\nB\nC,3\n",
        })
        res = run_case.run(d, _TMP / "round2_ragged_short_out")
        self.assertEqual(res["status"], "partial")
        self.assertEqual(len(res["missing_values"]), 1)
        self.assertTrue(res["structure_issues"])
        complete = next(c for c in res["checks"] if c["id"] == "values_complete")
        self.assertFalse(complete["pass"])
        self.assertIn("实绘 2 / 应绘 3", complete["measured"])

    def test_ragged_extra_column_is_reported(self) -> None:
        d = _mkcase("round2_ragged_extra", {
            "case.json": json.dumps({
                "case_id": "ragged-extra",
                "chart": {"chart_type": "bar", "x": "Group", "y": ["Value"]},
            }),
            "d.csv": "Group,Value\nA,1\nB,2,unexpected\nC,3\n",
        })
        res = run_case.run(d, _TMP / "round2_ragged_extra_out")
        self.assertEqual(res["status"], "partial")
        self.assertEqual(len(res["structure_issues"]), 1)
        self.assertTrue(any("列" in u for u in res["uncertainty"]))

    def test_long_category_labels_do_not_overlap(self) -> None:
        rows = ["Group,Value"]
        rows += [f"very_long_category_name_{i:02d}_abcd,{i}" for i in range(1, 13)]
        d = _mkcase("round2_long_labels", {
            "case.json": json.dumps({
                "case_id": "long-labels",
                "chart": {"chart_type": "bar", "x": "Group", "y": ["Value"]},
            }),
            "d.csv": "\n".join(rows) + "\n",
        })
        table = DS.load_csv(d / "d.csv")
        case = json.loads((d / "case.json").read_text(encoding="utf-8"))
        spec = SP.build_spec(table, case, {}, "")
        original_close = RD.plt.close
        fig = None
        RD.plt.close = lambda *args, **kwargs: None
        try:
            rendered = RD.render(table, spec, _TMP / "round2_long_labels_out", stem="figure")
            fig = RD.plt.gcf()
            fig.canvas.draw()
            renderer = fig.canvas.get_renderer()
            boxes = [label.get_window_extent(renderer) for label in RD.plt.gca().get_xticklabels()]
            overlaps = [(i, j) for i, a in enumerate(boxes) for j, b in enumerate(boxes)
                        if j > i and a.overlaps(b)]
        finally:
            RD.plt.close = original_close
            if fig is not None:
                original_close(fig)
        self.assertEqual(overlaps, [])
        self.assertTrue(any("标签" in warning for warning in rendered.warnings))

    def test_single_row_is_inferred_successfully(self) -> None:
        d = _mkcase("round2_one_row", {
            "case.json": '{"case_id":"one-row"}',
            "d.csv": "Group,Value (mM)\nA,12.4\n",
        })
        res = run_case.run(d, _TMP / "round2_one_row_out")
        self.assertEqual(res["status"], "ok", res["uncertainty"])
        complete = next(c for c in res["checks"] if c["id"] == "values_complete")
        self.assertIn("实绘 1 / 应绘 1", complete["measured"])

    def test_missing_error_marks_result_partial_and_is_persisted(self) -> None:
        d = _mkcase("round2_missing_error", {
            "case.json": json.dumps({
                "case_id": "missing-error",
                "chart": {"chart_type": "bar", "x": "Group", "y": ["Value"], "error": "SD"},
            }),
            "d.csv": "Group,Value,SD\nA,1,0.2\nB,2,ND\nC,3,0.3\n",
        })
        res = run_case.run(d, _TMP / "round2_missing_error_out")
        self.assertEqual(res["status"], "partial")
        self.assertEqual(len(res["missing_error_values"]), 1)
        self.assertEqual(res["missing_error_values"][0]["category"], "B")

    def test_values_complete_rejects_unreported_point_shortfall(self) -> None:
        result = RD.RenderResult(
            artifacts=[],
            plot_map=[RD.PlotPoint("Y", "A", 1.0, "d.csv:2#c2")],
            font_used="",
            axes_summary={"n_expected": 2},
        )
        check = CK.check_values_complete(result)
        self.assertFalse(check["pass"])
        self.assertIn("实绘 1 / 应绘 2", check["measured"])

    def test_large_magnitude_range_emits_visual_warning(self) -> None:
        d = _mkcase("round2_magnitude", {
            "case.json": json.dumps({
                "case_id": "magnitude",
                "chart": {"chart_type": "bar", "x": "Group", "y": ["Value"]},
            }),
            "d.csv": "Group,Value\nA,0.001\nB,1000000\nC,0.002\n",
        })
        res = run_case.run(d, _TMP / "round2_magnitude_out")
        self.assertTrue(any("数量级" in warning for warning in res["uncertainty"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
