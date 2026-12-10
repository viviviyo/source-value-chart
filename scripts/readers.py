#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""readers.py — 在只有标准库的镜像里读 xlsx 与 pdf 里的表。

为什么要自己写：评测镜像不保证有 openpyxl / pdfplumber / pandas，而"数据图表"这道题
拿到的源数据很可能是 xlsx 或论文附录里的 pdf 表。读不到表就只能凭图注猜数字，
那正是题面点名的失败形态（"图面很漂亮，却没人能说清每根柱子的数字来自哪一列"）。

两个读取器都只做一件事：把文件变成 `(header, rows)` 的纯文本矩阵，
行号一律用文件里的"物理行/工作表行号"，这样图元还能回溯。
"""
from __future__ import annotations

import re
import zipfile
import zlib
from pathlib import Path
from xml.etree import ElementTree as ET

_NS = {
    "m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
}
_COL_RE = re.compile(r"^([A-Za-z]{1,3})(\d+)$")


def col_letters_to_index(letters: str) -> int:
    """A→1, Z→26, AA→27（1 起，跟 Cell.col 一致）。"""
    n = 0
    for ch in letters.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def _shared_strings(zf: zipfile.ZipFile) -> list[str]:
    try:
        raw = zf.read("xl/sharedStrings.xml")
    except KeyError:
        return []
    out: list[str] = []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    for si in root.findall("m:si", _NS):
        out.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
    return out


def _first_sheet_path(zf: zipfile.ZipFile) -> str:
    """按 workbook.xml 的 sheet 顺序取第一张表；取不到就退化成 worksheets/sheet1.xml。"""
    try:
        wb = ET.fromstring(zf.read("xl/workbook.xml"))
        rels = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
        target_of = {rel.get("Id"): rel.get("Target") for rel in rels}
        sheet = wb.find("m:sheets/m:sheet", _NS)
        if sheet is not None:
            rid = sheet.get(f"{{{_NS['r']}}}id")
            target = target_of.get(rid) or ""
            target = target.lstrip("/")
            if target and not target.startswith("xl/"):
                target = "xl/" + target
            if target in zf.namelist():
                return target
    except (KeyError, ET.ParseError):
        pass
    for name in ("xl/worksheets/sheet1.xml",):
        if name in zf.namelist():
            return name
    cands = [n for n in zf.namelist() if n.startswith("xl/worksheets/sheet")]
    return sorted(cands)[0] if cands else ""


def load_xlsx(path: Path):
    """读到第一张工作表，返回 (header, rows)，每个单元格带工作表行号。"""
    with zipfile.ZipFile(path) as zf:
        target = _first_sheet_path(zf)
        if not target:
            return [], []
        shared = _shared_strings(zf)
        try:
            root = ET.fromstring(zf.read(target))
        except ET.ParseError:
            return [], []

    grid: list[tuple[int, dict[int, str]]] = []
    for row in root.iter(f"{{{_NS['m']}}}row"):
        try:
            rno = int(row.get("r") or 0)
        except ValueError:
            rno = len(grid) + 1
        cells: dict[int, str] = {}
        for c in row.findall("m:c", _NS):
            ref = c.get("r") or ""
            m = _COL_RE.match(ref)
            col = col_letters_to_index(m.group(1)) if m else len(cells) + 1
            t = c.get("t") or ""
            if t == "s":                                  # 共享字符串
                v = c.find("m:v", _NS)
                try:
                    val = shared[int(v.text or 0)] if v is not None else ""
                except (ValueError, IndexError):
                    val = ""
            elif t == "inlineStr":                        # 内联字符串
                val = "".join(x.text or "" for x in c.iter(f"{{{_NS['m']}}}t"))
            elif t == "b":
                v = c.find("m:v", _NS)
                val = "TRUE" if (v is not None and (v.text or "").strip() == "1") else "FALSE"
            else:
                v = c.find("m:v", _NS)
                val = (v.text or "").strip() if v is not None else ""
            if val != "":
                cells[col] = val
        if cells:
            grid.append((rno, cells))

    if len(grid) < 2:
        return [], []
    width = max(max(c) for _, c in grid)
    header_row, header_cells = grid[0]
    header = [header_cells.get(i, "") for i in range(1, width + 1)]
    rows: list[tuple[int, list[str]]] = []
    for rno, cells in grid[1:]:
        rows.append((rno, [cells.get(i, "") for i in range(1, width + 1)]))
    return header, rows


# ------------------------------------------------------------------ PDF

_ESCAPES = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
            b"(": b"(", b")": b")", b"\\": b"\\"}


def _pdf_strings(blob: bytes) -> list[str]:
    """从一段内容流里把文本操作符的字符串抠出来（(..) Tj 与 [..] TJ 两种）。"""
    out: list[str] = []
    i, n = 0, len(blob)
    while i < n:
        if blob[i:i + 1] != b"(":
            i += 1
            continue
        i += 1
        buf = bytearray()
        depth = 1
        while i < n and depth:
            ch = blob[i:i + 1]
            if ch == b"\\":
                nxt = blob[i + 1:i + 2]
                if nxt in _ESCAPES:
                    buf += _ESCAPES[nxt]
                    i += 2
                elif nxt.isdigit():
                    oct_digits = blob[i + 1:i + 4]
                    k = 0
                    while k < len(oct_digits) and oct_digits[k:k + 1].isdigit() and k < 3:
                        k += 1
                    try:
                        buf.append(int(oct_digits[:k], 8) & 0xFF)
                    except ValueError:
                        pass
                    i += 1 + k
                else:
                    i += 1
            elif ch == b"(":
                depth += 1
                buf += ch
                i += 1
            elif ch == b")":
                depth -= 1
                if depth:
                    buf += ch
                i += 1
            else:
                buf += ch
                i += 1
        out.append(buf.decode("latin-1"))
    return out


def _decode_pdf_text(raw: str) -> str:
    """PDF 里的中文常是 UTF-16BE；先按特征试一次。"""
    if len(raw) >= 2 and raw.count("\x00") > len(raw) // 3:
        try:
            return raw.encode("latin-1").decode("utf-16-be", errors="replace").strip("\x00")
        except (UnicodeDecodeError, UnicodeEncodeError):
            return raw
    return raw


def pdf_lines(path: Path) -> list[str]:
    """尽力而为地取出 PDF 的文字行。取不到（纯图、子集字体无 ToUnicode）就返回空。"""
    data = path.read_bytes()
    chunks: list[bytes] = []
    for m in re.finditer(rb"(?<!end)stream\r?\n", data):
        start = m.end()
        end = data.find(b"endstream", start)
        if end < 0:
            continue
        body = data[start:end]
        try:
            chunks.append(zlib.decompress(body))
        except zlib.error:
            continue
    if not chunks:
        return []
    lines: list[str] = []
    for blob in chunks:
        # 一行的结束标志是 Td/TD/T*/Tm 这些定位操作符
        for seg in re.split(rb"(?:T[dD*]|Tm)\b", blob):
            parts = _pdf_strings(seg)
            if not parts:
                continue
            text = "".join(_decode_pdf_text(p) for p in parts)
            text = text.replace("\x00", "").strip()
            if text:
                lines.append(text)
    return lines


_NUM_CELL = re.compile(r"^[-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?$")


def pdf_table(lines: list[str]) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """把抽出来的文字行拼成表：优先按 2 个以上空格/制表符切列，
    否则按"行内数字个数 ≥ 2"的空白对齐切。切不出稳定的重复列数就放弃。"""
    if len(lines) < 2:
        return [], []
    split_lines: list[tuple[int, list[str]]] = []
    for idx, line in enumerate(lines, start=1):
        parts = [p.strip() for p in re.split(r"\s{2,}|\t", line) if p.strip()]
        if len(parts) < 2:
            parts = [p.strip() for p in re.split(r"\s+", line) if p.strip()]
        if len(parts) >= 2:
            split_lines.append((idx, parts))
    if len(split_lines) < 2:
        return [], []
    widths: dict[int, int] = {}
    for _, parts in split_lines:
        widths[len(parts)] = widths.get(len(parts), 0) + 1
    width, freq = max(widths.items(), key=lambda kv: kv[1])
    if width < 2 or freq < 2:
        return [], []
    keep = [(ln, parts) for ln, parts in split_lines if len(parts) == width]
    # 至少要有一列是数字，否则这不是数据表
    def numeric_count(parts: list[str]) -> int:
        return sum(1 for p in parts if _NUM_CELL.match(p.replace(",", "")))
    if not any(numeric_count(parts) >= 1 for _, parts in keep[1:]):
        return [], []
    header = keep[0][1]
    return header, keep[1:]


def load_pdf(path: Path):
    header, rows = pdf_table(pdf_lines(path))
    return header, rows
