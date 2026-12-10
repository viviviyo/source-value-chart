#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""render.py — 按 ChartSpec 出图，并记录「每个图元来自哪个单元格」。

导出三件套：
- `.svg`  fonttype=none，文字保持可编辑（不是路径描边）
- `.pdf`  fonttype=42，TrueType 字体嵌入
- `.png`  按 spec 的 dpi

中文字体：镜像里可能没有 SimHei，所以先按候选表探测，探测不到就用 DejaVu Sans
并在 uncertainty 里如实说明「中文标签可能显示为方框」，不假装成功。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

from datasource import Table
from spec import ChartSpec

CJK_CANDIDATES = ("SimHei", "Microsoft YaHei", "Noto Sans CJK SC", "Source Han Sans SC",
                  "WenQuanYi Zen Hei", "PingFang SC", "Heiti SC", "SimSun", "Arial Unicode MS")


@dataclass
class PlotPoint:
    series: str
    category: str
    value: float
    locator: str
    extra: dict = field(default_factory=dict)


@dataclass
class RenderResult:
    artifacts: list[str]
    plot_map: list[PlotPoint]
    font_used: str
    axes_summary: dict
    warnings: list[str] = field(default_factory=list)


def pick_cjk_font() -> str:
    names = {f.name for f in font_manager.fontManager.ttflist}
    for cand in CJK_CANDIDATES:
        if cand in names:
            return cand
    for f in font_manager.fontManager.ttflist:
        if any(k in f.name for k in ("CJK", "Hei", "Song", "Kai", "Ming", "YaHei")):
            return f.name
    return ""


def apply_style(spec: ChartSpec, cjk: str) -> list[str]:
    warnings: list[str] = []
    plt.rcParams.update({
        "figure.figsize": spec.style.figsize,
        "font.size": spec.style.font_size,
        "axes.labelsize": spec.style.label_size,
        "axes.titlesize": spec.style.title_size,
        "axes.linewidth": 0.8,
        "lines.linewidth": spec.style.line_width,
        "lines.markersize": spec.style.marker_size,
        "axes.unicode_minus": False,
        "svg.fonttype": "none",        # SVG 里文字保持 <text>，可继续编辑
        "pdf.fonttype": 42,            # PDF 嵌入 TrueType，避免转曲
        "ps.fonttype": 42,
        "savefig.bbox": "tight",
        "savefig.pad_inches": 0.04,
    })
    if cjk:
        plt.rcParams["font.sans-serif"] = [cjk, "DejaVu Sans"]
    else:
        plt.rcParams["font.sans-serif"] = ["DejaVu Sans"]
        warnings.append("镜像里没有可用中文字体：中文标签可能显示为方框，导出件仍是可编辑的。")
    return warnings


def _series_values(table: Table, spec: ChartSpec) -> tuple[list[str], dict[str, list[tuple[float, str]]]]:
    xi = table.col_index(spec.x)
    if xi is None:
        raise ValueError(f"表格里找不到 x 列：{spec.x}")
    cats = [c.text for c in table.cells(xi)]
    data: dict[str, list[tuple[float, str]]] = {}
    for name in spec.y:
        yi = table.col_index(name)
        if yi is None:
            raise ValueError(f"表格里找不到 y 列：{name}")
        vals: list[tuple[float, str]] = []
        for cell in table.cells(yi):
            v = cell.num
            vals.append((v if v is not None else float("nan"), table.locator(cell)))
        data[table.header[yi]] = vals
    return cats, data


def render(table: Table, spec: ChartSpec, outdir: Path, stem: str = "figure") -> RenderResult:
    cjk = pick_cjk_font()
    warnings = apply_style(spec, cjk)
    outdir.mkdir(parents=True, exist_ok=True)

    cats, data = _series_values(table, spec)
    plot_map: list[PlotPoint] = []
    fig, ax = plt.subplots()

    if spec.chart_type in ("bar", "barh"):
        n = len(data)
        width = 0.8 / max(n, 1)
        for k, (name, vals) in enumerate(data.items()):
            offsets = [i - 0.4 + width / 2 + k * width for i in range(len(cats))]
            heights = [v for v, _ in vals]
            if spec.chart_type == "barh":
                ax.barh(offsets, heights, height=width, label=name, color=spec.style.colors[k % len(spec.style.colors)])
            else:
                ax.bar(offsets, heights, width=width, label=name, color=spec.style.colors[k % len(spec.style.colors)])
            for cat, (v, loc) in zip(cats, vals):
                if v == v:
                    plot_map.append(PlotPoint(series=name, category=cat, value=v, locator=loc))
            if spec.error:
                ei = table.col_index(spec.error)
                if ei is not None:
                    errs = [c.num or 0.0 for c in table.cells(ei)]
                    if spec.chart_type == "barh":
                        ax.errorbar([x for x in heights], offsets, xerr=errs, fmt="none",
                                    ecolor="#333333", elinewidth=0.8, capsize=2)
                    else:
                        ax.errorbar(offsets, heights, yerr=errs, fmt="none",
                                    ecolor="#333333", elinewidth=0.8, capsize=2)
        if spec.chart_type == "bar":
            ax.set_xticks(range(len(cats)))
            ax.set_xticklabels(cats, rotation=0 if max((len(c) for c in cats), default=0) <= 8 else 30,
                               ha="right" if max((len(c) for c in cats), default=0) > 8 else "center")
        else:
            ax.set_yticks(range(len(cats)))
            ax.set_yticklabels(cats)
        ax.axhline(0, color="#999999", linewidth=0.6, zorder=0) if spec.chart_type == "bar" else None

    elif spec.chart_type == "line":
        for k, (name, vals) in enumerate(data.items()):
            ys = [v for v, _ in vals]
            ax.plot(range(len(cats)), ys, marker="o", label=name,
                    color=spec.style.colors[k % len(spec.style.colors)])
            for cat, (v, loc) in zip(cats, vals):
                if v == v:
                    plot_map.append(PlotPoint(series=name, category=cat, value=v, locator=loc))
        ax.set_xticks(range(len(cats)))
        ax.set_xticklabels(cats, rotation=0 if max((len(c) for c in cats), default=0) <= 8 else 30,
                           ha="right" if max((len(c) for c in cats), default=0) > 8 else "center")

    elif spec.chart_type == "scatter":
        name = next(iter(data))
        xs = [c.num for c in table.cells(table.col_index(spec.x))]
        ys = [v for v, _ in data[name]]
        ax.scatter(xs, ys, s=spec.style.marker_size ** 2, color=spec.style.colors[0], label=name)
        for cat, xv, (v, loc) in zip(cats, xs, data[name]):
            if v == v and xv is not None:
                plot_map.append(PlotPoint(series=name, category=str(xv), value=v, locator=loc,
                                          extra={"x": xv}))
        ax.set_xlabel(spec.xlabel or spec.x)

    elif spec.chart_type == "box":
        for k, (name, vals) in enumerate(data.items()):
            groups = {}
            for cat, (v, loc) in zip(cats, vals):
                if v == v:
                    groups.setdefault(cat, []).append(v)
                    plot_map.append(PlotPoint(series=name, category=cat, value=v, locator=loc))
            ax.boxplot(list(groups.values()), labels=list(groups.keys()), showfliers=True)
            break

    elif spec.chart_type == "heatmap":
        import numpy as np
        names = list(data)
        grid = [[v for v, _ in data[n]] for n in names]
        im = ax.imshow(np.array(grid, dtype=float), aspect="auto", cmap="viridis")
        ax.set_xticks(range(len(cats)))
        ax.set_xticklabels(cats, rotation=30, ha="right")
        ax.set_yticks(range(len(names)))
        ax.set_yticklabels(names)
        for r, n in enumerate(names):
            for c, (v, loc) in enumerate(data[n]):
                if v == v:
                    plot_map.append(PlotPoint(series=n, category=cats[c], value=v, locator=loc))
        cb = fig.colorbar(im, ax=ax)
        cb.set_label(spec.unit or spec.ylabel or "")

    else:
        raise ValueError(f"不支持的图型：{spec.chart_type}")

    if spec.title:
        ax.set_title(spec.title)
    ylabel = spec.ylabel or ""
    if spec.unit and spec.unit not in ylabel:
        ylabel = f"{ylabel} ({spec.unit})" if ylabel else spec.unit
    if spec.chart_type != "scatter":
        ax.set_xlabel(spec.xlabel or spec.x)
    if spec.chart_type not in ("heatmap", "barh"):
        ax.set_ylabel(ylabel)
    elif spec.chart_type == "barh":
        ax.set_xlabel(ylabel)

    if spec.style.grid:
        ax.grid(True, axis="y", color="#DDDDDD", linewidth=0.6, zorder=0)
        ax.set_axisbelow(True)
    if len(data) > 1 or spec.chart_type in ("line", "scatter"):
        ax.legend(loc=spec.style.legend_pos, frameon=False, fontsize=spec.style.font_size)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)

    fig.tight_layout()

    arts: list[str] = []
    for ext in ("svg", "pdf", "png"):
        p = outdir / f"{stem}.{ext}"
        fig.savefig(p, dpi=spec.style.dpi if ext == "png" else None, facecolor="white")
        arts.append(str(p))
    plt.close(fig)

    summary = {
        "chart_type": spec.chart_type,
        "n_categories": len(cats),
        "series": list(data),
        "n_points": len(plot_map),
        "dpi": spec.style.dpi,
        "figsize": list(spec.style.figsize),
        "font": cjk or "DejaVu Sans",
    }
    return RenderResult(artifacts=arts, plot_map=plot_map, font_used=cjk, axes_summary=summary, warnings=warnings)


def write_plot_map(path: Path, result: RenderResult) -> None:
    payload = {
        "n_points": len(result.plot_map),
        "font": result.font_used,
        "axes": result.axes_summary,
        "points": [
            {"series": p.series, "category": p.category, "value": p.value,
             "source": p.locator, **({"x": p.extra["x"]} if "x" in p.extra else {})}
            for p in result.plot_map
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
