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
import math
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

import datasource as DS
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
    # 以下三项是"没做到"的证据：静默丢掉就等于撒谎
    missing: list[dict] = field(default_factory=list)      # 没有数值、没画进去的格
    censored: list[dict] = field(default_factory=list)     # <0.01 / 12–15 这类非精确值
    missing_error: list[dict] = field(default_factory=list)  # 误差列里没有数的格
    embedded_uncertainty: list[dict] = field(default_factory=list)
    structure_issues: list[dict] = field(default_factory=list)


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


def _display_x_labels(cats: list[str]) -> tuple[list[str], int, str, str]:
    max_len = max((len(c) for c in cats), default=0)
    if max_len <= 16 and len(cats) <= 8:
        return cats, 0, "center", ""
    wrapped = ["\n".join(textwrap.wrap(c, width=14)) or c for c in cats]
    rotation = 90 if max_len > 24 or len(cats) > 10 else 45
    ha = "center" if rotation == 90 else "right"
    warning = f"{len(cats)} 个类目标签过长或过密，已自动换行/旋转以避免重叠。"
    return wrapped, rotation, ha, warning


def _display_y_labels(cats: list[str]) -> tuple[list[str], str]:
    if max((len(c) for c in cats), default=0) <= 28:
        return cats, ""
    wrapped = ["\n".join(textwrap.wrap(c, width=28)) or c for c in cats]
    return wrapped, f"{len(cats)} 个类目标签过长，已自动换行以避免挤压绘图区。"


def _magnitude_warning(data: dict[str, list[tuple[float, str]]]) -> str:
    values = [abs(v) for vals in data.values() for v, _ in vals if v == v and v != 0]
    if len(values) < 2:
        return ""
    low, high = min(values), max(values)
    if low <= 0 or high / low < 1e4:
        return ""
    orders = int(math.floor(math.log10(high)) - math.floor(math.log10(low)))
    return (f"数值跨约 {orders} 个数量级（{low:g} 到 {high:g}），"
            "线性轴会压缩较小值，比较量级时请谨慎解读或另用对数图。")


def _series_values(table: Table, spec: ChartSpec):
    """按行取数：类目与数值必须来自同一行，否则行里有空列就会整体错位。

    返回 (类目, 每系列[(值, 定位)], 缺失格, 非精确值格, 缺失误差格)
    """
    xi = table.col_index(spec.x)
    if xi is None:
        raise ValueError(f"表格里找不到 x 列：{spec.x}")
    rows = table.rows
    cats: list[str] = []
    x_missing: list[bool] = []
    for index, row in enumerate(rows, start=1):
        cell = row[xi] if xi < len(row) else None
        if cell is not None and cell.text.strip():
            cats.append(cell.text.strip())
            x_missing.append(False)
        else:
            row_number = row[0].row if row else index
            cats.append(f"(row {row_number})")
            x_missing.append(True)

    data: dict[str, list[tuple[float, str]]] = {}
    missing: list[dict] = []
    censored: list[dict] = []
    embedded: list[dict] = []
    for name in spec.y:
        yi = table.col_index(name)
        if yi is None:
            raise ValueError(f"表格里找不到 y 列：{name}")
        head = table.header[yi]
        vals: list[tuple[float, str]] = []
        for i, r in enumerate(rows):
            cat = cats[i]
            ycell = r[yi] if yi < len(r) else None
            yloc = table.locator(ycell) if ycell is not None else ""
            if x_missing[i]:
                vals.append((float("nan"), ""))
                missing.append({"series": head, "category": cat, "source": yloc,
                                "text": ycell.text if ycell is not None else "",
                                "why": "类目单元格没有值，该点无法定位"})
                continue
            if yi >= len(r):
                vals.append((float("nan"), ""))
                missing.append({"series": head, "category": cat, "source": "",
                                "text": "", "why": "该行缺这一列"})
                continue
            cell = ycell
            loc = table.locator(cell)
            v = cell.num
            if v is None:
                vals.append((float("nan"), loc))
                missing.append({"series": head, "category": cat, "source": loc,
                                "text": cell.text, "why": "单元格没有数值"})
                continue
            kind = DS.value_kind(cell.text)
            if kind != "exact":
                censored.append({"series": head, "category": cat, "source": loc,
                                 "text": cell.text, "kind": kind, "used": v})
            uncertainty = DS.embedded_uncertainty(cell.text)
            if uncertainty is not None:
                embedded.append({"series": head, "category": cat, "source": loc,
                                 "text": cell.text, "value": v, "uncertainty": uncertainty})
            vals.append((v, loc))
        data[head] = vals

    missing_error: list[dict] = []
    if spec.error:
        ei = table.col_index(spec.error)
        if ei is not None:
            for i, r in enumerate(rows):
                if ei < len(r) and r[ei].num is None:
                    missing_error.append({"series": table.header[ei], "category": cats[i],
                                          "source": table.locator(r[ei]), "text": r[ei].text})
                elif ei >= len(r):
                    source_cell = r[xi] if xi < len(r) else (r[0] if r else None)
                    missing_error.append({
                        "series": table.header[ei],
                        "category": cats[i],
                        "source": table.locator(source_cell) if source_cell is not None else "",
                        "text": "",
                    })
    return cats, data, missing, censored, missing_error, embedded


def render(table: Table, spec: ChartSpec, outdir: Path, stem: str = "figure") -> RenderResult:
    cjk = pick_cjk_font()
    warnings = apply_style(spec, cjk)
    outdir.mkdir(parents=True, exist_ok=True)

    cats, data, missing, censored, missing_error, embedded = _series_values(table, spec)
    structure_issues = table.row_width_issues()
    plot_map: list[PlotPoint] = []
    fig, ax = plt.subplots()

    if missing:
        warnings.append(f"{len(missing)} 个单元格没有数值，这些点不画（绝不按 0 处理）："
                        + "、".join(f"{m['series']}/{m['category']}" for m in missing[:5])
                        + ("…" if len(missing) > 5 else ""))
    if censored:
        warnings.append(f"{len(censored)} 个单元格是断限值/区间值，图上用的是边界值或下界，"
                        "与精确值含义不同："
                        + "、".join(f"{c['text']}→{c['used']:g}" for c in censored[:5])
                        + ("…" if len(censored) > 5 else ""))
    if missing_error:
        warnings.append(f"误差列的 {len(missing_error)} 个单元格没有数值，这些点不画误差线"
                        "（不当作 0 误差）")
    if embedded:
        warnings.append(f"{len(embedded)} 个单元格含内嵌误差（如 ±），图上只画中心值；"
                        "若需要误差线，请提供独立误差列。")
    if structure_issues:
        preview = "、".join(
            f"第 {item['row']} 行 {item['actual_columns']}/{item['expected_columns']} 列"
            for item in structure_issues[:5]
        )
        warnings.append(f"有 {len(structure_issues)} 行的列数与表头不一致：{preview}；"
                        "已按列序号逐行对齐，请复核是否缺列、错列或有多余分隔符。")
    magnitude_warning = _magnitude_warning(data)
    if magnitude_warning:
        warnings.append(magnitude_warning)
    x_tick_labels, x_rotation, x_ha, x_label_warning = _display_x_labels(cats)
    y_tick_labels, y_label_warning = _display_y_labels(cats)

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
                if v == v and loc:
                    plot_map.append(PlotPoint(series=name, category=cat, value=v, locator=loc))
            if spec.error:
                ei = table.col_index(spec.error)
                if ei is not None:
                    # 缺失的误差写成 NaN，matplotlib 会跳过它；写成 0 就是"声称无误差"
                    errs = [
                        r[ei].num if ei < len(r) and r[ei].num is not None else float("nan")
                        for r in table.rows
                    ]
                    if spec.chart_type == "barh":
                        ax.errorbar([x for x in heights], offsets, xerr=errs[:len(offsets)], fmt="none",
                                    ecolor="#333333", elinewidth=0.8, capsize=2)
                    else:
                        ax.errorbar(offsets, heights, yerr=errs[:len(offsets)], fmt="none",
                                    ecolor="#333333", elinewidth=0.8, capsize=2)
        if spec.chart_type == "bar":
            ax.set_xticks(range(len(cats)))
            ax.set_xticklabels(x_tick_labels, rotation=x_rotation, ha=x_ha)
            if x_label_warning:
                warnings.append(x_label_warning)
        else:
            ax.set_yticks(range(len(cats)))
            ax.set_yticklabels(y_tick_labels)
            if y_label_warning:
                warnings.append(y_label_warning)
        ax.axhline(0, color="#999999", linewidth=0.6, zorder=0) if spec.chart_type == "bar" else None

    elif spec.chart_type == "line":
        for k, (name, vals) in enumerate(data.items()):
            ys = [v for v, _ in vals]
            ax.plot(range(len(cats)), ys, marker="o", label=name,
                    color=spec.style.colors[k % len(spec.style.colors)])
            for cat, (v, loc) in zip(cats, vals):
                if v == v and loc:
                    plot_map.append(PlotPoint(series=name, category=cat, value=v, locator=loc))
        ax.set_xticks(range(len(cats)))
        ax.set_xticklabels(x_tick_labels, rotation=x_rotation, ha=x_ha)
        if x_label_warning:
            warnings.append(x_label_warning)

    elif spec.chart_type == "scatter":
        name = next(iter(data))
        xi = table.col_index(spec.x)
        rows = [r for r in table.rows if xi is not None and xi < len(r)]
        xs = [(r[xi].num if xi is not None and xi < len(r) else None) for r in rows]
        xs += [None] * (len(cats) - len(xs))
        ys = [v for v, _ in data[name]]
        paired = [(xv, v) for xv, v in zip(xs, ys) if xv is not None and v == v]
        ax.scatter([p[0] for p in paired], [p[1] for p in paired],
                   s=spec.style.marker_size ** 2, color=spec.style.colors[0], label=name)
        for cat, xv, (v, loc) in zip(cats, xs, data[name]):
            if v == v and xv is not None and loc:
                plot_map.append(PlotPoint(series=name, category=str(xv), value=v, locator=loc,
                                          extra={"x": xv}))
        ax.set_xlabel(spec.xlabel or spec.x)

    elif spec.chart_type == "box":
        categories = list(dict.fromkeys(cats))
        series_names = list(data)
        width = 0.8 / max(len(series_names), 1)
        for k, (name, vals) in enumerate(data.items()):
            groups = {category: [] for category in categories}
            for cat, (v, loc) in zip(cats, vals):
                if v == v and loc:
                    groups.setdefault(cat, []).append(v)
                    plot_map.append(PlotPoint(series=name, category=cat, value=v, locator=loc))
            box_data = [groups[category] for category in categories if groups[category]]
            box_categories = [category for category in categories if groups[category]]
            if not box_data:
                continue
            base_positions = [categories.index(category) + 1 for category in box_categories]
            offset = (k - (len(series_names) - 1) / 2) * width
            positions = [position + offset for position in base_positions]
            artists = ax.boxplot(box_data, positions=positions, widths=width * 0.8,
                                 showfliers=True, patch_artist=True)
            for patch in artists["boxes"]:
                patch.set_facecolor(spec.style.colors[k % len(spec.style.colors)])
                patch.set_alpha(0.75)
            artists["boxes"][0].set_label(name)
        box_labels, box_rotation, box_ha, box_label_warning = _display_x_labels(categories)
        ax.set_xticks(range(1, len(categories) + 1))
        ax.set_xticklabels(box_labels, rotation=box_rotation, ha=box_ha)
        if box_label_warning:
            warnings.append(box_label_warning)

    elif spec.chart_type == "heatmap":
        import numpy as np
        names = list(data)
        grid = [[v for v, _ in data[n]] for n in names]
        im = ax.imshow(np.array(grid, dtype=float), aspect="auto", cmap="viridis")
        ax.set_xticks(range(len(cats)))
        ax.set_xticklabels(x_tick_labels, rotation=x_rotation, ha=x_ha)
        if x_label_warning:
            warnings.append(x_label_warning)
        ax.set_yticks(range(len(names)))
        ax.set_yticklabels(names)
        for r, n in enumerate(names):
            for c, (v, loc) in enumerate(data[n]):
                if v == v and loc:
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
    if (spec.chart_type != "heatmap"
            and (len(data) > 1 or spec.chart_type in ("line", "scatter"))):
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
        "n_expected": len(cats) * max(len(data), 1),
        "n_missing": len(missing),
        "n_censored": len(censored),
        "n_embedded_uncertainty": len(embedded),
        "n_structure_issues": len(structure_issues),
        "dpi": spec.style.dpi,
        "figsize": list(spec.style.figsize),
        "font": cjk or "DejaVu Sans",
    }
    return RenderResult(artifacts=arts, plot_map=plot_map, font_used=cjk, axes_summary=summary,
                        warnings=warnings, missing=missing, censored=censored,
                        missing_error=missing_error, embedded_uncertainty=embedded,
                        structure_issues=structure_issues)


def write_plot_map(path: Path, result: RenderResult) -> None:
    payload = {
        "n_points": len(result.plot_map),
        "n_expected": result.axes_summary.get("n_expected"),
        "n_missing": len(result.missing),
        "font": result.font_used,
        "axes": result.axes_summary,
        "points": [
            {"series": p.series, "category": p.category, "value": p.value,
             "source": p.locator, **({"x": p.extra["x"]} if "x" in p.extra else {})}
            for p in result.plot_map
        ],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
