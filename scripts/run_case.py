#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""run_case.py — 平台入口：材料目录 → 图稿 + 证据映射 + 自检报告。

零参数运行：自动探测输入目录，产出写 /app/output，并镜像到其余候选根。
显式运行：python scripts/run_case.py --input <目录> --out <目录>
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import check as CK
import datasource as DS
import render as RD
import spec as SP

INPUT_ROOTS = ("/input", "/app/input", "/app/work", "/app/data", "/workspace/input",
               "/workspace", "/mnt/data", "/data", ".")
OUTPUT_ROOTS = ("/app/output", "/app/outputs", "/workspace/outputs")
CONTROL = {"case.json", "input.json", "task.json", "task.md", "challenge.json", "config.json",
           "resources.yaml", "chart_spec.json", "figure_spec.json", "requirements.json", "workorder.json"}
ARTIFACTS = ("figure.svg", "figure.pdf", "figure.png")


def _writable(p: Path) -> bool:
    try:
        p.mkdir(parents=True, exist_ok=True)
        probe = p / ".w"
        probe.write_text("1", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def discover_input(preferred: str | None) -> tuple[Path, str]:
    if preferred:
        p = Path(preferred)
        return p, "命令行 --input"
    for cand in INPUT_ROOTS:
        d = Path(cand)
        if d.is_dir() and any(d.rglob("*.json")):
            return d, f"探测命中 {cand}"
    for cand in INPUT_ROOTS:
        d = Path(cand)
        if d.is_dir() and any(d.rglob("*.*")):
            return d, f"退而求其次 {cand}"
    return Path("."), "都没找到，用当前目录"


def pick_output(preferred: str | None) -> tuple[Path, bool]:
    if preferred:
        return Path(preferred), True
    # 只有 POSIX 上 /app/output 才是那个 /app/output；Windows 下 Path("/app/output")
    # 会被解释成 C:\app\output，白建一堆目录。所以在 Windows 上直接落到相对目录。
    roots = OUTPUT_ROOTS if os.name != "nt" else ("outputs", "output")
    for cand in roots:
        if _writable(Path(cand)):
            return Path(cand), False
    return Path("outputs"), False


def mirror_outputs(outdir: Path, names: tuple[str, ...], roots: tuple[str, ...] | None = None) -> list[str]:
    """平台验收侧扫的是 /app/outputs 与 /workspace/outputs；写完主目录再镜像一份。"""
    done: list[str] = []
    for cand in (roots if roots is not None else OUTPUT_ROOTS):
        d = Path(cand)
        if d == outdir or not d.parent.exists():
            continue
        try:
            d.mkdir(parents=True, exist_ok=True)
            for n in names:
                src = outdir / n
                if src.is_file():
                    (d / n).write_bytes(src.read_bytes())
            done.append(str(d))
        except OSError:
            continue
    return done


def load_case(indir: Path) -> tuple[dict, str]:
    for name in ("case.json", "input.json", "task.json"):
        p = indir / name
        if p.is_file():
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            # 有 case.json 但没有 case_id 时要写 unknown，不能拿文件名充数
            return d, str(d.get("case_id") or "unknown")
    return {}, "unknown"


SUPPORTED_HINT = "csv/tsv/txt/dat/md/json/xlsx/xlsm/pdf"


def read_task_text(indir: Path) -> str:
    for name in ("task.md", "README.md"):
        p = indir / name
        if p.is_file():
            return p.read_text(encoding="utf-8", errors="replace")
    return ""


def run(indir: Path, outdir: Path) -> dict:
    case, case_id = load_case(indir)
    task_text = read_task_text(indir)
    contract = case.get("output_contract") if isinstance(case.get("output_contract"), dict) else {}

    outdir.mkdir(parents=True, exist_ok=True)
    tables = DS.load_tables(indir, skip_names=CONTROL)
    spec_raw, spec_name = SP.load_spec_file(indir)

    res: dict = {
        "case_id": case_id,
        "status": "failed",
        # delivery：本包自己声明的交付约定（哪些件是源件、哪些是导出、哪些是证据）。
        "delivery": {
            "primary": "figure.svg",
            "editable_source": ["figure.svg", "chart_spec.json", "plot_map.json"],
            "derived": ["figure.pdf", "figure.png"],
            "preview": "figure.png",
            "evidence": ["plot_map.json", "CHARTS.md"],
            "report": "result.json",
            "notes": "SVG 为可编辑矢量源件（文字保持 <text>，未转曲）；chart_spec.json 记录作图意图，"
                     "改它即可重出图；PDF 供排版插入（嵌入 TrueType）；PNG 供预览。",
        },
        # output_contract：平台 case.json 里点名的字段，原样回填一遍，保证不缺键。
        "output_contract": contract or {},
        "chart": {},
        "spec_source": "",
        "artifacts": [],
        "checks": [],
        "check_summary": {},
        "plot_map": "plot_map.json",
        "sources": [],
        "uncertainty": [],
        "missing_values": [],
        "censored_values": [],
        "missing_error_values": [],
        "embedded_uncertainty_values": [],
        "structure_issues": [],
        "change_log": [{"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "what": "run_case.py 生成图稿"}],
        "task_excerpt": task_text[:400],
    }

    if not tables:
        res["uncertainty"].append(f"输入目录里没有可解析成表格的材料（支持 {SUPPORTED_HINT}）。")
        _write(outdir, res)
        return res

    hints = [w for w in ("data", "table", "values", "数据", "表") if w in task_text]
    if case.get("chart") or spec_raw:
        hints += list((spec_raw.get("y") or []) if isinstance(spec_raw, dict) else [])
    table = DS.pick_table(tables, hints) or tables[0]
    res["sources"].append({"kind": "table", "file": table.name,
                           "rows": len(table.rows), "columns": table.header})
    if len(tables) > 1:
        res["uncertainty"].append(
            f"输入里有 {len(tables)} 张表，选用 {table.name}；其余：{[t.name for t in tables if t is not table]}")

    spec = SP.build_spec(table, case, spec_raw, spec_name)
    res["spec_source"] = spec.spec_source
    res["chart"] = {"type": spec.chart_type, "x": spec.x, "y": spec.y, "error": spec.error,
                    "title": spec.title, "xlabel": spec.xlabel, "ylabel": spec.ylabel,
                    "unit": spec.unit, "dpi": spec.style.dpi, "figsize": list(spec.style.figsize),
                    "colors": list(spec.style.colors), "legend_pos": spec.style.legend_pos,
                    "grid": spec.style.grid}

    if spec.errors:
        # 配置点名了列、表里却没有：这时候画任何东西都是错的，宁可失败
        res["status"] = "failed"
        res["uncertainty"].extend(spec.errors)
        res["uncertainty"].append("配置与数据表对不上，未出图（避免画错系列）。")
        _write(outdir, res)
        return res

    try:
        rendered = RD.render(table, spec, outdir, stem="figure")
    except Exception as exc:
        res["status"] = "failed"
        res["uncertainty"].append(f"绘图失败：{type(exc).__name__}: {exc}")
        _write(outdir, res)
        return res

    RD.write_plot_map(outdir / "plot_map.json", rendered)
    SP.write_spec(outdir / "chart_spec.json", spec)
    res["artifacts"] = [f"figure.{e}" for e in ("svg", "pdf", "png")] + ["plot_map.json", "chart_spec.json"]
    res["missing_values"] = rendered.missing
    res["censored_values"] = rendered.censored
    res["missing_error_values"] = rendered.missing_error
    res["embedded_uncertainty_values"] = rendered.embedded_uncertainty
    res["structure_issues"] = rendered.structure_issues
    res["uncertainty"].extend(rendered.warnings)
    res["uncertainty"].extend(spec.notes)

    # 图注 n= 可能写在标题、配置或 task.md 里，三处都扫一遍
    caption = "\n".join(x for x in (spec.title, task_text) if x)
    checks = CK.run_all(table, spec, rendered, caption=caption)
    res["checks"] = checks
    res["check_summary"] = CK.summarize(checks)

    all_ok = res["check_summary"]["passed"] == res["check_summary"]["total"]
    if not rendered.plot_map:
        res["status"] = "failed"
        res["uncertainty"].append("没有画出任何数值点：检查 y 列是否为数值列。")
    elif (all_ok and not rendered.missing and not rendered.censored
          and not rendered.missing_error and not rendered.embedded_uncertainty
          and not rendered.structure_issues):
        res["status"] = "ok"
    else:
        res["status"] = "partial"
        if all_ok:
            reason = []
            if rendered.missing:
                reason.append(f"{len(rendered.missing)} 个单元格无值未画")
            if rendered.censored:
                reason.append(f"{len(rendered.censored)} 个单元格是断限值/区间值")
            if rendered.missing_error:
                reason.append(f"{len(rendered.missing_error)} 个误差单元格无值")
            if rendered.embedded_uncertainty:
                reason.append(f"{len(rendered.embedded_uncertainty)} 个单元格含未绘制的内嵌误差")
            if rendered.structure_issues:
                reason.append(f"{len(rendered.structure_issues)} 行列数与表头不一致")
            res["uncertainty"].append("图已出但数据不完整：" + "；".join(reason) + "。")
        else:
            res["uncertainty"].append("自检未全部通过：" + "、".join(res["check_summary"]["failed"]))

    _write_charts_md(outdir, table, spec, rendered, res)
    res["artifacts"].append("CHARTS.md")
    _write(outdir, res)
    return res


def _write_charts_md(outdir: Path, table: DS.Table, spec: SP.ChartSpec,
                     rendered: RD.RenderResult, res: dict) -> None:
    lines = [f"# 图稿与数据映射（{spec.title}）", "",
             f"- 图型：`{spec.chart_type}`　数据表：`{table.name}`（{len(table.rows)} 行）",
             f"- 系列：{', '.join(spec.y)}　类目列：{spec.x}",
             f"- 基准轴标签：x={spec.xlabel or spec.x} / y={spec.ylabel or '-'}"
             f"{'（' + spec.unit + '）' if spec.unit else ''}",
             f"- 导出：{spec.style.dpi} dpi；SVG 文字可编辑、PDF 嵌入 TrueType、PNG 供预览", "",
             "## 图元 → 源数据", "",
             "| 系列 | 类目 | 数值 | 源定位（文件:行#列） |", "| --- | --- | --- | --- |"]
    for p in rendered.plot_map[:200]:
        lines.append(f"| {p.series} | {p.category} | {p.value:g} | `{p.locator}` |")
    if len(rendered.plot_map) > 200:
        lines.append(f"| … | 共 {len(rendered.plot_map)} 个图元，余见 plot_map.json | | |")
    lines += ["", "## 自检", ""]
    for c in res["checks"]:
        lines.append(f"- {'✅' if c['pass'] else '❌'} `{c['id']}` {c['item']}：{c['measured']}")
    (outdir / "CHARTS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


_CONTRACT_ALIAS = {
    "figure": "artifacts", "figures": "artifacts", "outputs": "artifacts",
    "deliverables": "artifacts", "chart_figure": "artifacts",
    "mapping": "plot_map", "plot_map": "plot_map", "evidence": "plot_map",
    "source": "sources", "data_sources": "sources", "source_map": "sources",
    "unknown": "uncertainty", "risks": "uncertainty", "limitations": "uncertainty",
    "change": "change_log", "changes": "change_log", "revisions": "change_log",
    "summary": "check_summary", "check": "checks", "verification": "checks",
}


def apply_contract(res: dict) -> list[str]:
    """把 case.json 的 output_contract 里点名的字段逐个补齐。

    平台验收侧按这些键取值；少一个键就算交付不完整。所以这里不是"声明我要产出什么"，
    而是真的回填：能对上就用实际结果，对不上就写 null，并记进 uncertainty 说明原因。
    """
    contract = res.get("output_contract")
    if not isinstance(contract, dict):
        return []
    missing: list[str] = []
    for key in contract:
        if key in res:
            continue
        alias = _CONTRACT_ALIAS.get(str(key).casefold())
        if alias and alias in res:
            res[key] = res[alias]
            continue
        missing.append(str(key))
        res[key] = None
    if missing:
        res["uncertainty"] = list(res.get("uncertainty") or []) + [
            "case.json 要求的结果字段中，以下项本包没有对应产物，已置 null："
            + "、".join(missing)]
    return missing


def _write(outdir: Path, res: dict) -> None:
    apply_contract(res)
    (outdir / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="平台入口：材料 → 数据图表 + 证据映射 + 自检")
    ap.add_argument("--input", default=None)
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)

    indir, why = discover_input(a.input)
    outdir, explicit = pick_output(a.out)
    print(f"[探测] 输入 {indir}（{why}）→ 输出 {outdir}")

    case, _ = load_case(indir)
    res = run(indir, outdir)
    if not explicit:
        mirrored = mirror_outputs(outdir, tuple(ARTIFACTS) + ("result.json", "plot_map.json",
                                                             "chart_spec.json", "CHARTS.md"))
        if mirrored:
            print(f"[镜像] 另存一份到 {', '.join(mirrored)}")

    s = res.get("check_summary") or {}
    print(f"✓ status={res['status']}  检查 {s.get('passed', 0)}/{s.get('total', 0)}  "
          f"图元 {len(res.get('artifacts', []))} 件产出")
    for u in res.get("uncertainty", [])[:6]:
        print("  ! " + u)
    return 0 if res["status"] != "failed" else 1


if __name__ == "__main__":
    sys.exit(main())
