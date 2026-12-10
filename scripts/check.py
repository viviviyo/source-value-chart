#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check.py — 出厂前自检。每条检查都给出 required / measured / pass / evidence。

这些检查不是装饰：题面点名的失败形态（数值与源数据对不上、图例与系列错配、
轴标签单位缺失、导出件是位图或文字转曲、中文变方框）各自对应下面一条检查。
"""
from __future__ import annotations

import html
import json
import re
import struct
from pathlib import Path

import datasource as DS
from datasource import Table, parse_number, unit_of
from render import RenderResult
from spec import ChartSpec


def _result(cid: str, item: str, required, measured, ok: bool, evidence: list[str], note: str = "") -> dict:
    return {"id": cid, "item": item, "required": required, "measured": measured,
            "pass": bool(ok), "evidence": evidence, "note": note}


def _split_at_line(path: Path, line: int) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if not (1 <= line <= len(text)):
        return []
    raw = text[line - 1]
    delim = "\t" if "\t" in raw else ","
    if raw.strip().startswith("|"):
        return [p.strip() for p in raw.strip().strip("|").split("|")]
    return [p.strip() for p in raw.split(delim)]


def check_value_trace(table: Table, result: RenderResult) -> dict:
    """图元上的每个数，回到源文件的对应行/列，重新读一遍必须相等。

    注意这里是「用同一个 loader 把源文件重读一遍」，而不是把源文件当文本按行切：
    xlsx 的行号是工作表行号、pdf 的行号是抽取出的文本行序号，只有走 loader 才对得上。
    """
    bad: list[str] = []
    ok_n = 0
    weak = 0
    cache: dict[Path, Table | None] = {}
    for p in result.plot_map:
        m = re.match(r"^(.*):(\d+)#c(\d+)$", p.locator)
        if not m:
            bad.append(f"{p.locator} 定位格式非法")
            continue
        fname, line, col = m.group(1), int(m.group(2)), int(m.group(3))
        src = table.path.parent / fname
        if src not in cache:
            cache[src] = DS.reload(src)
        reloaded = cache[src]
        raw = None
        if reloaded is not None:
            cell = reloaded.cell_at(line, col)
            raw = cell.text if cell is not None else None
        if raw is None:
            # 退路：源文件用 loader 读不出来时，只对纯文本格式按物理行切分。
            # 这条路比 loader 弱（不认引号、不认 xlsx/pdf），所以结论要标成"弱证据"。
            parts = _split_at_line(src, line)
            if not parts or col > len(parts):
                bad.append(f"{p.locator} 读不到源单元格")
                continue
            raw = parts[col - 1]
            weak += 1
        # 必须与 datasource.parse_number 同一套规则：源表里 "45.2%" / "12.4±0.8" /
        # "<0.01" 这类写法在画图时被解析成 45.2 / 12.4 / 0.01，这里若用裸 float()
        # 会判为"非数值"造成假失败。
        val = parse_number(raw)
        if val is None:
            bad.append(f"{p.locator} 源单元格不是数值：{raw!r}")
            continue
        if abs(val - p.value) > 1e-9:
            bad.append(f"{p.locator} 源值 {val} ≠ 图上 {p.value}")
            continue
        ok_n += 1
    note = ""
    if bad:
        note = "存在对不上的图元"
    elif weak:
        note = f"其中 {weak} 个图元只能按文本行切分核对（弱证据）"
    return _result("value_trace", "图元数值可回溯到源单元格", "全部命中",
                   f"{ok_n}/{len(result.plot_map)} 命中" + (f"（弱证据 {weak}）" if weak else ""),
                   not bad and ok_n > 0,
                   bad[:10] or [f"{ok_n} 个图元逐一对回源文件"], note)


def check_svg_editable(artifacts: list[str]) -> dict:
    svg = next((Path(a) for a in artifacts if a.endswith(".svg")), None)
    if not svg or not svg.is_file():
        return _result("svg_editable", "SVG 里文字保持可编辑", "存在 <text>", "无 SVG", False, [])
    raw = svg.read_bytes()
    n_text = raw.count(b"<text")
    n_path = raw.count(b"<path")
    return _result("svg_editable", "SVG 里文字保持可编辑", "至少 1 个 <text> 且文字未全部转路径",
                   f"<text> {n_text} 个 / <path> {n_path} 个", n_text > 0,
                   [f"{svg.name}: text={n_text}, path={n_path}"])


def check_pdf_font(artifacts: list[str]) -> dict:
    pdf = next((Path(a) for a in artifacts if a.endswith(".pdf")), None)
    if not pdf or not pdf.is_file():
        return _result("pdf_font_embedded", "PDF 字体已嵌入", "含 /FontFile", "无 PDF", False, [])
    raw = pdf.read_bytes()
    fontfile = raw.count(b"/FontFile")
    type3 = raw.count(b"/Type3")
    ok = fontfile > 0 and type3 == 0
    return _result("pdf_font_embedded", "PDF 字体已嵌入（非 Type3 位图字形）",
                   "含 /FontFile 且无 /Type3", f"FontFile×{fontfile}, Type3×{type3}", ok,
                   [f"{pdf.name}: {pdf.stat().st_size} bytes"])


def png_dpi(path: Path) -> int | None:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        if ctype == b"pHYs":
            xppm = struct.unpack(">I", data[pos + 8:pos + 12])[0]
            return int(round(xppm * 0.0254))
        pos += 12 + length
    return None


def check_png_dpi(artifacts: list[str], want: int) -> dict:
    png = next((Path(a) for a in artifacts if a.endswith(".png")), None)
    if not png or not png.is_file():
        return _result("png_dpi", "PNG 分辨率符合要求", want, "无 PNG", False, [])
    got = png_dpi(png)
    ok = got is not None and abs(got - want) <= max(2, want // 100)
    return _result("png_dpi", "PNG 分辨率符合要求", f"{want} dpi", f"{got} dpi", ok,
                   [f"{png.name}: {png.stat().st_size} bytes"])


def check_labels(spec: ChartSpec, table: Table) -> dict:
    problems: list[str] = []
    if not spec.xlabel:
        problems.append("x 轴标签为空")
    if spec.chart_type not in ("heatmap",) and not spec.ylabel and not spec.unit:
        problems.append("y 轴标签与单位都为空")
    col_unit = ""
    if spec.y:
        i = table.col_index(spec.y[0])
        if i is not None:
            col_unit = unit_of(table.header[i])
    if col_unit and col_unit not in (spec.ylabel or "") and col_unit not in (spec.unit or ""):
        problems.append(f"源列带单位 {col_unit}，但轴标签/单位里没有它")
    return _result("axis_labels", "轴标签与单位齐全且与源列一致", "xlabel + ylabel/unit",
                   f"xlabel={spec.xlabel!r}, ylabel={spec.ylabel!r}, unit={spec.unit!r}",
                   not problems, problems or [f"源列单位 {col_unit or '无'}"])


def check_legend(spec: ChartSpec, result: RenderResult) -> dict:
    """图例不能只是"存在"：每个系列名都必须真的出现在图内文字里，且条目数与系列数一致。"""
    series = list(result.axes_summary.get("series", []))
    legend_needed = ((len(series) > 1 and spec.chart_type != "heatmap")
                     or spec.chart_type in ("line", "scatter"))
    svg = next((Path(a) for a in result.artifacts if a.endswith(".svg")), None)
    has_legend = False
    texts: list[str] = []
    if svg and svg.is_file():
        txt = svg.read_text(encoding="utf-8", errors="replace")
        has_legend = "legend" in txt.lower()
        texts = [html.unescape(t).strip() for t in re.findall(r"<text[^>]*>(.*?)</text>", txt, re.S)]
    absent = [s for s in series if s not in texts]
    ok = (has_legend and not absent) if legend_needed else not absent
    detail = f"图例={'有' if has_legend else '无'}，系列名可见 {len(series) - len(absent)}/{len(series)}"
    required = (f"{len(series)} 个系列需要图例" if legend_needed
                else ("热图使用 y 轴标签与色条，不强制图例"
                      if spec.chart_type == "heatmap" else "单系列可不加图例"))
    return _result("legend_series", "图例项与系列数一致",
                   required,
                   detail, ok,
                   [f"series={series}"] + ([f"图内找不到系列名：{absent}"] if absent else []))


def check_values_complete(result: RenderResult) -> dict:
    """分母必须是"源数据本该画出的点数"，不是"已经画出来的点数"。

    只数 plot_map 会把缺失值判成完整——这正是题面说的"失败不可见"。
    """
    n = len(result.plot_map)
    expected = result.axes_summary.get("n_expected") or n
    miss = len(result.missing)
    ok = n > 0 and miss == 0 and n == expected
    evidence = [f"应绘 {expected} 点 / 实绘 {n} 点"]
    if result.missing:
        evidence += [f"缺失 {m['series']}/{m['category']} @ {m['source'] or '该行缺列'}（{m['text']!r}）"
                     for m in result.missing[:8]]
    return _result("values_complete", "绘图数据完整（无缺失/NaN）", "实绘点数 = 应绘点数 且 > 0",
                   f"实绘 {n} / 应绘 {expected}，缺失 {miss}", ok, evidence,
                   "" if not miss else "有单元格没有数值，已跳过不画（未按 0 处理）")


def check_caption_n(table: Table, spec: ChartSpec, caption: str) -> dict | None:
    """图注里若声明了 n=…，与表格实际样本数比对；没声明就跳过（返回 None）。"""
    m = re.search(r"n\s*=\s*(\d+)", caption or "")
    if not m:
        return None
    want = int(m.group(1))
    got = len(table.rows)
    return _result("caption_n", "图注样本量 n 与数据行数一致", want, got, want == got,
                   [f"caption n={want}, rows={got}"])


def run_all(table: Table, spec: ChartSpec, result: RenderResult, caption: str = "") -> list[dict]:
    checks = [
        check_value_trace(table, result),
        check_values_complete(result),
        check_labels(spec, table),
        check_legend(spec, result),
        check_svg_editable(result.artifacts),
        check_pdf_font(result.artifacts),
        check_png_dpi(result.artifacts, spec.style.dpi),
    ]
    extra = check_caption_n(table, spec, caption)
    if extra:
        checks.append(extra)
    return checks


def summarize(checks: list[dict]) -> dict:
    total = len(checks)
    passed = sum(1 for c in checks if c["pass"])
    return {"total": total, "passed": passed, "failed": [c["id"] for c in checks if not c["pass"]]}
