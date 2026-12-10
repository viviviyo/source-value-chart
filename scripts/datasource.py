#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""datasource.py — 把输入材料解析成「带行列定位的表格」。

设计要点：每个单元格都记住自己在源文件里的行号（1 起）与列序号，
这样图上的每根柱子都能答出「你来自哪个文件第几行第几列」。
只依赖标准库；xlsx 不解析（评测镜像不保证有 openpyxl），遇到就如实报不支持。
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

TABLE_SUFFIX = {".csv", ".tsv", ".txt", ".dat", ".md", ".json", ".xlsx", ".xlsm", ".pdf"}
UNIT_RE = re.compile(r"[（(\[]\s*([^\s()\[\]（）]{1,12})\s*[)）\]]\s*$")
NUM_RE = re.compile(r"^[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?$")


@dataclass
class Cell:
    text: str
    row: int          # 数据行序号（1 起，不含表头）
    col: int          # 列序号（1 起）
    line: int         # 源文件里的物理行号（1 起）

    @property
    def num(self) -> float | None:
        return parse_number(self.text)


_NUM_TOKEN = re.compile(r"[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")


def parse_number(text: str) -> float | None:
    """把实验表里常见的数值写法统一成一个 float。

    覆盖：`12.4`、`1,234.5`、`45.2%`、`12.4±0.8`、`12.4 (0.8)`、`<0.01`、`12–15`、
    全角负号 `−3.2`。`ND` / `n.a.` / 空 一律返回 None（缺失不当 0 处理）。
    """
    t = str(text or "").strip()
    if not t:
        return None
    t = t.replace("\u2212", "-").replace("−", "-").replace("，", "").replace(",", "")
    for sep in ("±", "+/-", "+-"):
        if sep in t:
            t = t.split(sep)[0]
            break
    if "(" in t:
        t = t.split("(")[0]
    t = t.replace("%", "").replace("％", "").strip()
    if t.startswith("<") or t.startswith(">"):
        t = t[1:].strip()
    if re.search(r"[–—~]", t):
        t = re.split(r"[–—~]", t)[0]
    if not t or t.casefold() in {"nd", "n.a.", "na", "nan", "-", "—"}:
        return None
    if not NUM_RE.match(t):
        m = _NUM_TOKEN.search(t)
        if not m:
            return None
        t = m.group(0)
    try:
        return float(t)
    except ValueError:
        return None


def embedded_uncertainty(text: str) -> float | None:
    """Return an uncertainty written inside a value cell, if one is present."""
    t = str(text or "").strip().replace("\u2212", "-").replace("−", "-")
    t = t.replace("，", "").replace(",", "")
    for sep in ("±", "+/-", "+-"):
        if sep in t:
            right = t.split(sep, 1)[1]
            match = _NUM_TOKEN.search(right)
            return abs(float(match.group(0))) if match else None
    match = re.fullmatch(
        r"\s*[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\s*\(\s*"
        r"([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*\)\s*",
        t,
    )
    return abs(float(match.group(1))) if match else None


def is_censored(text: str) -> bool:
    """`<0.01` / `>100` 这类是「断限值」，不是精确数。画在图上只能当边界用。"""
    t = str(text or "").strip()
    return bool(t) and t[0] in "<>≤≥"


def is_range(text: str) -> bool:
    """`12–15` 这类是区间，取的是下界，同样不是精确数。"""
    t = str(text or "").strip()
    return bool(t) and bool(re.search(r"\d\s*[–—~]\s*\d", t))


def value_kind(text: str) -> str:
    """exact / censored / range / missing —— 用来告诉用户"这个数是什么性质"。"""
    if parse_number(text) is None:
        return "missing"
    if is_censored(text):
        return "censored"
    if is_range(text):
        return "range"
    return "exact"


@dataclass
class Table:
    path: Path
    header: list[str]
    rows: list[list[Cell]]
    delimiter: str = ","
    note: str = ""

    @property
    def name(self) -> str:
        return self.path.name

    def columns(self) -> list[str]:
        return list(self.header)

    def col_index(self, name: str) -> int | None:
        """按列名找列号；支持忽略大小写、忽略括号单位、忽略空白。"""
        want = _norm(name)
        for i, h in enumerate(self.header):
            if _norm(h) == want:
                return i
        for i, h in enumerate(self.header):
            if _norm(_strip_unit(h)) == want or _norm(h).startswith(want):
                return i
        return None

    def cells(self, col: int) -> list[Cell]:
        return [r[col] for r in self.rows if col < len(r)]

    def numbers(self, col: int) -> list[tuple[Cell, float]]:
        out = []
        for c in self.cells(col):
            v = c.num
            if v is not None:
                out.append((c, v))
        return out

    def locator(self, cell: Cell) -> str:
        return f"{self.name}:{cell.line}#c{cell.col}"

    def cell_at(self, line: int, col: int) -> Cell | None:
        """按「文件行号 + 列号」反查单元格——溯源检查用这条路，而不是重新切字符串。"""
        for r in self.rows:
            for c in r:
                if c.line == line and c.col == col:
                    return c
        return None

    def row_width_issues(self) -> list[dict]:
        expected = len(self.header)
        issues: list[dict] = []
        for index, row in enumerate(self.rows, start=1):
            if len(row) == expected:
                continue
            first = row[0] if row else None
            issues.append({
                "row": index,
                "line": first.line if first is not None else None,
                "source": self.locator(first) if first is not None else "",
                "expected_columns": expected,
                "actual_columns": len(row),
            })
        return issues


def _norm(s: str) -> str:
    return re.sub(r"[\s_\-]+", "", str(s or "")).casefold()


def _strip_unit(name: str) -> str:
    return UNIT_RE.sub("", str(name or "")).strip()


def unit_of(name: str) -> str:
    """从列名里抽单位：Concentration (mM) → mM；浓度（mmol/L）→ mmol/L。"""
    m = UNIT_RE.search(str(name or ""))
    return m.group(1).strip() if m else ""


def _split_line(line: str, delimiter: str) -> list[str]:
    if delimiter == "\t":
        return line.rstrip("\n").split("\t")
    return next(csv.reader([line], delimiter=delimiter))


def guess_delimiter(lines: list[str], prefer_tab: bool = False) -> str:
    """在 `,` / `\\t` / `;` 里挑一个"每行出现次数最一致"的。

    只看第一行会踩坑：表头带注释、或字段里有千分位逗号时都会判错。
    一致性打分 = 众数出现行数 × 10 + 平均出现次数，让"每行都切出同样多列"的那个赢。
    """
    sample = [ln for ln in lines if ln.strip() and not ln.lstrip().startswith("#")][:8]
    if not sample:
        return "\t" if prefer_tab else ","
    cands = ["\t", ",", ";"] if prefer_tab else [",", "\t", ";"]
    best, best_score = cands[0], -1.0
    for d in cands:
        counts = [ln.count(d) for ln in sample]
        if max(counts) == 0:
            continue
        mode_freq = max(counts.count(c) for c in set(counts) if c > 0)
        score = mode_freq * 10 + sum(counts) / len(counts)
        if score > best_score:
            best, best_score = d, score
    return best


def load_csv(path: Path) -> Table:
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    lines = raw.splitlines()
    suffix = path.suffix.lower()
    delim = guess_delimiter(lines, prefer_tab=suffix in {".tsv", ".dat"})
    header: list[str] = []
    rows: list[list[Cell]] = []
    start = 0
    for i, line in enumerate(lines):
        # 表头之前的 `#` 注释行要跳过，否则会被当成表头
        if line.strip() and not line.lstrip().startswith("#"):
            header = [h.strip() for h in _split_line(line, delim)]
            start = i + 1
            break
    for i, line in enumerate(lines[start:], start=start):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = [p.strip() for p in _split_line(line, delim)]
        cells = [Cell(text=p, row=len(rows) + 1, col=j + 1, line=i + 1) for j, p in enumerate(parts)]
        rows.append(cells)
    return Table(path=path, header=header, rows=rows, delimiter=delim)


def load_md_table(path: Path) -> Table:
    """从 Markdown 里找第一张表；保留物理行号。"""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    block: list[tuple[int, str]] = []
    try:
        for i, line in enumerate(lines, start=1):
            s = line.strip()
            if s.startswith("|") and s.count("|") >= 2:
                block.append((i, s))
            elif block:
                break
    except Exception:
        block = []
    if len(block) < 2:
        return Table(path=path, header=[], rows=[])
    header = [c.strip() for c in block[0][1].strip("|").split("|")]
    body = block[1:]
    if body and re.match(r"^[\s|:-]+$", body[0][1]):
        body = body[1:]
    rows = []
    for ln, s in body:
        parts = [p.strip() for p in s.strip("|").split("|")]
        if not any(parts):
            continue
        rows.append([Cell(text=p, row=len(rows) + 1, col=j + 1, line=ln) for j, p in enumerate(parts)])
    return Table(path=path, header=header, rows=rows)


def load_json_records(path: Path) -> Table:
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError:
        return Table(path=path, header=[], rows=[], note="JSON 解析失败")
    records = None
    if isinstance(data, list):
        records = data
    elif isinstance(data, dict):
        for key in ("data", "rows", "records", "values", "table", "items"):
            if isinstance(data.get(key), list):
                records = data[key]
                break
        if records is None:
            records = [data]
    if not isinstance(records, list) or not records or not isinstance(records[0], dict):
        return Table(path=path, header=[], rows=[], note="JSON 里没有表格形态的记录")
    header = list(records[0].keys())
    rows = []
    for i, rec in enumerate(records, start=1):
        rows.append([Cell(text="" if rec.get(h) is None else str(rec.get(h)), row=i, col=j + 1, line=i)
                     for j, h in enumerate(header)])
    return Table(path=path, header=header, rows=rows, note="JSON 行号为记录序号")


LOADERS = {
    ".csv": load_csv, ".tsv": load_csv, ".txt": load_csv, ".dat": load_csv,
    ".md": load_md_table, ".json": load_json_records,
}


def load_xlsx(path: Path) -> Table:
    import readers
    header, rows = readers.load_xlsx(path)
    if not header:
        return Table(path=path, header=[], rows=[], note="xlsx 里没读到数据（可能只有图或空表）")
    return Table(path=path, header=header,
                 rows=[[Cell(text=t, row=i + 1, col=j + 1, line=ln) for j, t in enumerate(parts)]
                       for i, (ln, parts) in enumerate(rows)],
                 note="行号为工作表行号")


def load_pdf(path: Path) -> Table:
    import readers
    header, rows = readers.pdf_table(readers.pdf_lines(path))
    if not header:
        return Table(path=path, header=[], rows=[], note="PDF 里没抽出可用的数据表")
    return Table(path=path, header=header,
                 rows=[[Cell(text=t, row=i + 1, col=j + 1, line=ln) for j, t in enumerate(parts)]
                       for i, (ln, parts) in enumerate(rows)],
                 note="行号为 PDF 文本行序号（抽取结果，需人工复核）")


LOADERS[".xlsx"] = load_xlsx
LOADERS[".xlsm"] = load_xlsx
LOADERS[".pdf"] = load_pdf


def reload(path: Path) -> Table | None:
    """用同一个 loader 重新读一遍源文件——溯源检查必须走这条路，
    否则 xlsx/pdf 这类不是"按行切字符串"的格式永远对不上。"""
    loader = LOADERS.get(Path(path).suffix.lower())
    if not loader:
        return None
    try:
        t = loader(Path(path))
    except Exception:
        return None
    return t if t.header and t.rows else None


def load_tables(root: Path, skip_names: set[str] | None = None) -> list[Table]:
    """递归找可解析成表格的文件；skip_names 用来排除 case.json/task.md 这类控制文件。"""
    skip = {s.casefold() for s in (skip_names or set())}
    out: list[Table] = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.name.casefold() in skip:
            continue
        loader = LOADERS.get(p.suffix.lower())
        if not loader:
            continue
        try:
            t = loader(p)
        except Exception:
            continue
        if t.header and t.rows:
            out.append(t)
    return out


def pick_table(tables: list[Table], hints: list[str]) -> Table | None:
    """按提示词（列名/文件名）选最像目标的那张表。"""
    if not tables:
        return None
    if len(tables) == 1:
        return tables[0]
    scored = []
    for t in tables:
        s = 0.0
        text = _norm(t.path.stem) + _norm(" ".join(t.header))
        for h in hints:
            if _norm(h) and _norm(h) in text:
                s += 1.0
        s += min(len(t.rows), 50) / 1000.0  # 行多的略优先
        scored.append((s, t))
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][1]
