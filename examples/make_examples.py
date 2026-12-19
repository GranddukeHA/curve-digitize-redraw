#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_examples.py — generate synthetic chart fixtures WITH ground truth for validating digitize.py.

Usage:
    python make_examples.py <out_dir> [--only line_linear,bar_grouped]

Each case directory contains:
    image.png / image.jpg   the raster chart (matplotlib-rendered, 800x600 unless noted)
    meta.json               coordinate/series metadata (schema shape varies by case on purpose)
    truth.csv               exact plotted values, header series,x,y

These are synthetic validation fixtures, NOT official test cases.
Fixture generation requires matplotlib/NumPy and, for some formats, Pillow.
The digitize.py core itself needs only the Python standard library.
"""
from __future__ import annotations

import argparse
import csv
import json
import os

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

FIGSIZE = (8, 6)
DPI = 100


def _setup(ax, xlim, ylim, xticks, yticks, frame=True, ticklen=3.5):
    ax.set_xlim(*xlim)
    ax.set_ylim(*ylim)
    ax.set_xticks(xticks)
    ax.set_yticks(yticks)
    ax.tick_params(direction="out", length=ticklen)
    if not frame:
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)


def _save(fig, path):
    fig.savefig(path, dpi=DPI)
    plt.close(fig)


def _truth(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["series", "x", "y"])
        for name, xs, ys in rows:
            for x, y in zip(xs, ys):
                w.writerow([name, f"{x:.10g}", f"{y:.10g}"])


def _tick_pixels(fig, ax, xticks, yticks, xlim, ylim):
    fig.canvas.draw()
    Hpx = fig.get_size_inches()[1] * DPI
    xp = [float(ax.transData.transform((v, ylim[0]))[0]) for v in xticks]
    yp = [float(Hpx - ax.transData.transform((xlim[0], v))[1]) for v in yticks]
    return xp, yp


def case_line_linear(d):
    x = np.linspace(0, 10, 300)
    series = [
        ("alpha", 20 + 30 * np.sin(x) + 2 * x, "#1f77b4"),
        ("beta", 80 - 3 * x + 8 * np.cos(2 * x), "#ff7f0e"),
        ("gamma", 10 + 0.8 * x ** 1.6, "#2ca02c"),
    ]
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for name, y, c in series:
        ax.plot(x, y, color=c, label=name, lw=2)
    _setup(ax, (0, 10), (0, 100), list(range(0, 11, 2)), list(range(0, 101, 20)))
    ax.set_xlabel("time (s)")
    ax.set_ylabel("response (mV)")
    ax.legend(loc="upper right")
    _save(fig, os.path.join(d, "image.png"))
    meta = {
        "chart_type": "line",
        "x_axis": {"label": "time (s)", "scale": "linear", "ticks": list(range(0, 11, 2))},
        "y_axis": {"label": "response (mV)", "scale": "linear", "ticks": list(range(0, 101, 20))},
        "series": [{"name": n, "color": c, "type": "line"} for n, _, c in series],
    }
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), [(n, x, y) for n, y, _ in series])


def case_line_logy(d):
    x = np.linspace(0, 10, 300)
    series = [
        ("decay", 50 * np.exp(-0.7 * x) + 0.002, "#d62728"),
        ("growth", 0.002 * np.exp(0.9 * x), "#9467bd"),
    ]
    yticks = [1e-3, 1e-2, 1e-1, 1, 10, 100]
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for name, y, c in series:
        ax.plot(x, y, color=c, label=name, lw=2)
    ax.set_yscale("log")
    _setup(ax, (0, 10), (1e-3, 100), list(range(0, 11, 2)), yticks)
    ax.set_xlabel("dose (mg)")
    ax.set_ylabel("intensity (a.u.)")
    ax.legend(loc="center right")
    _save(fig, os.path.join(d, "image.png"))
    meta = {
        "chart": "line",
        "axes": {
            "x": {"label": "dose (mg)", "scale": "linear", "ticks": {"values": list(range(0, 11, 2))}},
            "y": {"label": "intensity (a.u.)", "scale": "log", "ticks": {"values": yticks}},
        },
        "series": [{"name": n, "color": c} for n, _, c in series],
    }
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), [(n, x, y) for n, y, _ in series])


def case_line_fraction(d):
    x = np.linspace(0, 1, 300)
    series = [
        ("norm_A", 0.5 + 0.4 * np.sin(2 * np.pi * x), [31, 119, 180]),
        ("norm_B", 0.15 + 0.7 * x * (1 - x) * 4 * 0.5, [255, 127, 14]),
    ]
    yticks = [0, 0.25, 0.5, 0.75, 1.0]
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for name, y, c in series:
        ax.plot(x, y, color=np.array(c) / 255, label=name, lw=2)
    _setup(ax, (0, 1), (0, 1), [0, 0.2, 0.4, 0.6, 0.8, 1.0], yticks)
    ax.set_xlabel("position (normalized)")
    ax.set_ylabel("fraction of frame height")
    ax.legend(loc="lower right")
    _save(fig, os.path.join(d, "image.png"))
    meta = {
        "type": "line",
        "x": {"label": "position (normalized)", "ticks": [0, 0.2, 0.4, 0.6, 0.8, 1.0]},
        "y": {"label": "fraction of frame height", "scale": "normalized", "ticks": yticks},
        "y_normalized": True,
        "series": [{"name": n, "color": c, "kind": "line"} for n, _, c in series],
    }
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), [(n, x, y) for n, y, _ in series])


def case_bar_grouped(d):
    cats = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    cat_list = [1, 2, 3, 4, 5]
    series = [
        ("ctrl", np.array([12.0, 18.0, 9.0, 22.0, 15.0]), "#1f77b4"),
        ("treat1", np.array([15.0, 21.0, 14.0, 25.0, 19.0]), "#ff7f0e"),
        ("treat2", np.array([8.0, 16.0, 11.0, 19.0, 21.0]), "#2ca02c"),
    ]
    width = 0.25
    fig, ax = plt.subplots(figsize=FIGSIZE)
    truth = []
    for i, (name, vals, c) in enumerate(series):
        centers = cats + (i - 1) * width
        ax.bar(centers, vals, width=width * 0.9, color=c, label=name)
        truth.append((name, centers, vals))
    _setup(ax, (0.4, 5.6), (0, 30), cat_list, list(range(0, 31, 5)))
    ax.set_xlabel("batch id")
    ax.set_ylabel("yield (mg)")
    ax.legend(loc="upper left")
    _save(fig, os.path.join(d, "image.png"))
    meta = {
        "chart_type": "bar",
        "x_axis": {"label": "batch id", "scale": "linear", "ticks": cat_list},
        "y_axis": {"label": "yield (mg)", "scale": "linear", "ticks": list(range(0, 31, 5))},
        "series": [{"name": n, "color": c, "type": "bar"} for n, _, c in series],
    }
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), truth)


def case_line_jpeg(d):
    x = np.linspace(0, 10, 300)
    series = [
        ("s1", 30 + 25 * np.sin(1.5 * x), "#1f77b4"),
        ("s2", 60 - 2.5 * x + 10 * np.cos(x), "#d62728"),
    ]
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for name, y, c in series:
        ax.plot(x, y, color=c, label=name, lw=2)
    _setup(ax, (0, 10), (0, 100), list(range(0, 11, 2)), list(range(0, 101, 20)))
    ax.set_xlabel("time (s)")
    ax.set_ylabel("signal (a.u.)")
    ax.legend(loc="upper right")
    fig.savefig(os.path.join(d, "image.jpg"), dpi=DPI, pil_kwargs={"quality": 85})
    plt.close(fig)
    meta = {
        "chart_type": "line",
        "x_axis": {"label": "time (s)", "scale": "linear", "ticks": list(range(0, 11, 2))},
        "y_axis": {"label": "signal (a.u.)", "scale": "linear", "ticks": list(range(0, 101, 20))},
        "series": [{"name": n, "color": c, "type": "line"} for n, _, c in series],
    }
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), [(n, x, y) for n, y, _ in series])


def case_line_dashed_noframe(d):
    x = np.linspace(0, 10, 300)
    series = [
        ("dash_A", 10 + 3 * x + 5 * np.sin(x), "#1f77b4", "--", "o"),
        ("dash_B", 45 - 2 * x + 4 * np.cos(1.2 * x), "#ff7f0e", "--", "s"),
    ]
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for name, y, c, ls, mk in series:
        ax.plot(x, y, color=c, label=name, lw=2, linestyle=ls, marker=mk, markersize=4, markevery=20)
    _setup(ax, (0, 10), (0, 50), list(range(0, 11, 2)), list(range(0, 51, 10)), frame=False)
    ax.set_xlabel("time (s)")
    ax.set_ylabel("value")
    ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1.0))
    fig.savefig(os.path.join(d, "image.png"), dpi=DPI, bbox_inches="tight")
    plt.close(fig)
    meta = {
        "chart_type": "line",
        "x_axis": {"label": "time (s)", "scale": "linear", "ticks": list(range(0, 11, 2))},
        "y_axis": {"label": "value", "scale": "linear", "ticks": list(range(0, 51, 10))},
        "series": [{"name": n, "color": c, "type": "line", "style": "dashed", "marker": mk}
                   for n, _, c, _, mk in series],
    }
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), [(n, x, y) for n, y, _, _, _ in series])


def case_line_noticks(d):
    x = np.linspace(0, 10, 300)
    series = [
        ("p", 20 + 20 * np.sin(x), "#2ca02c"),
        ("q", 70 - 4 * x, "#d62728"),
    ]
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for name, y, c in series:
        ax.plot(x, y, color=c, label=name, lw=2)
    _setup(ax, (0, 10), (0, 100), list(range(0, 11, 2)), list(range(0, 101, 20)), ticklen=0)
    ax.set_xlabel("x")
    ax.set_ylabel("y")
    ax.legend(loc="upper right")
    _save(fig, os.path.join(d, "image.png"))
    meta = {
        "chart_type": "line",
        "x_axis": {"label": "x", "scale": "linear", "ticks": list(range(0, 11, 2)), "range": [0, 10]},
        "y_axis": {"label": "y", "scale": "linear", "ticks": list(range(0, 101, 20)), "range": [0, 100]},
        "series": [{"name": n, "color": c, "type": "line"} for n, _, c in series],
    }
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), [(n, x, y) for n, y, _ in series])


def case_line_meta_pixels(d):
    x = np.linspace(0, 10, 300)
    series = [
        ("m1", 50 + 30 * np.sin(0.8 * x), "#9467bd"),
        ("m2", 20 + 5 * x, "#8c564b"),
    ]
    xticks = list(range(0, 11, 2))
    yticks = list(range(0, 101, 20))
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for name, y, c in series:
        ax.plot(x, y, color=c, label=name, lw=2)
    _setup(ax, (0, 10), (0, 100), xticks, yticks)
    ax.set_xlabel("t")
    ax.set_ylabel("v")
    ax.legend(loc="upper right")
    xp, yp = _tick_pixels(fig, ax, xticks, yticks, (0, 10), (0, 100))
    _save(fig, os.path.join(d, "image.png"))
    meta = {
        "chart_type": "line",
        "x_axis": {"label": "t", "scale": "linear",
                   "ticks": [{"value": v, "pixel": round(p, 2)} for v, p in zip(xticks, xp)]},
        "y_axis": {"label": "v", "scale": "linear",
                   "ticks": [{"value": v, "pixel": round(p, 2)} for v, p in zip(yticks, yp)]},
        "series": [{"name": n, "color": c, "type": "line"} for n, _, c in series],
    }
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), [(n, x, y) for n, y, _ in series])


def case_line_logy_minorequal(d):
    x = np.linspace(0, 10, 300)
    series = [
        ("decay", 8.0 * np.exp(-0.35 * x) + 0.002, "#d62728"),
        ("growth", 0.002 * np.exp(0.55 * x), "#1f77b4"),
    ]
    yticks = [1e-3, 1e-2, 1e-1, 1, 10]
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for name, y, c in series:
        ax.plot(x, y, color=c, label=name, lw=2)
    ax.set_yscale("log")
    _setup(ax, (0, 10), (1e-3, 10), list(range(0, 11, 2)), yticks)
    ax.minorticks_on()
    ax.tick_params(which="minor", length=3.5, width=0.8)
    ax.tick_params(which="major", length=3.5, width=0.8)
    ax.set_xlabel("time (s)")
    ax.set_ylabel("concentration (mol/L)")
    ax.legend(loc="upper right")
    _save(fig, os.path.join(d, "image.png"))
    meta = {
        "chart_type": "line",
        "x_axis": {"label": "time (s)", "scale": "linear", "ticks": list(range(0, 11, 2))},
        "y_axis": {"label": "concentration (mol/L)", "scale": "log", "ticks": yticks},
        "series": [{"name": n, "color": c, "type": "line"} for n, _, c in series],
    }
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), [(n, x, y) for n, y, _ in series])


def case_bar_touch(d):
    cats = [1, 2, 3, 4, 5]
    vals = [2.0, 5.0, 3.5, 6.5, 4.0]
    fig, ax = plt.subplots(figsize=FIGSIZE)
    ax.bar(cats, vals, width=1.0, color="#2ca02c", label="touching")
    _setup(ax, (0.5, 5.5), (0, 8), cats, list(range(0, 9, 2)))
    ax.set_xlabel("category")
    ax.set_ylabel("count")
    ax.legend(loc="upper left")
    _save(fig, os.path.join(d, "image.png"))
    meta = {
        "chart_type": "bar",
        "x_axis": {"label": "category", "scale": "linear", "ticks": cats},
        "y_axis": {"label": "count", "scale": "linear", "ticks": list(range(0, 9, 2))},
        "categories": cats,
        "series": [{"name": "touching", "color": "#2ca02c", "type": "bar"}],
    }
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), [("touching", np.array(cats, float), np.array(vals))])


def _variant_base(d):
    x = np.linspace(0, 10, 300)
    series = [("a", 2 + np.sin(x), "#1f77b4"), ("b", 4 - 0.2 * x, "#d62728")]
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for name, y, c in series:
        ax.plot(x, y, color=c, label=name, lw=2)
    _setup(ax, (0, 10), (0, 6), list(range(0, 11, 2)), list(range(0, 7)))
    ax.set_xlabel("x")
    ax.set_ylabel("y")
    ax.legend(loc="upper right")
    meta = {
        "chart_type": "line",
        "x_axis": {"label": "x", "scale": "linear", "ticks": list(range(0, 11, 2))},
        "y_axis": {"label": "y", "scale": "linear", "ticks": list(range(0, 7))},
        "series": [{"name": n, "color": c, "type": "line"} for n, _, c in series],
    }
    rows = [(n, x, y) for n, y, _ in series]
    return fig, meta, rows


def case_png_interlaced(d):
    import PIL.Image as I
    fig, meta, rows = _variant_base(d)
    tmp = os.path.join(d, "_base.png")
    fig.savefig(tmp, dpi=DPI)
    plt.close(fig)
    I.open(tmp).save(os.path.join(d, "image.png"), interlace=1)
    os.remove(tmp)
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), rows)


def case_jpeg_progressive(d):
    fig, meta, rows = _variant_base(d)
    fig.savefig(os.path.join(d, "image.jpg"), dpi=DPI,
                pil_kwargs={"quality": 90, "progressive": True})
    plt.close(fig)
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), rows)


def case_png_trns(d):
    import PIL.Image as I
    fig, meta, rows = _variant_base(d)
    tmp = os.path.join(d, "_base.png")
    fig.savefig(tmp, dpi=DPI)
    plt.close(fig)
    im = I.open(tmp).convert("RGB")
    q = im.quantize(colors=64)
    pal = q.getpalette()
    widx = min(range(64), key=lambda i: sum((pal[i * 3 + k] - 255) ** 2 for k in range(3)))
    q.save(os.path.join(d, "image.png"), transparency=widx)
    os.remove(tmp)
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), rows)


def case_line_black_gray(d):
    x = np.linspace(0, 10, 300)
    series = [("black_curve", 20 + 20 * np.sin(x), "#000000"),
              ("gray_curve", 65 - 3 * x + 8 * np.cos(1.3 * x), "#666666")]
    fig, ax = plt.subplots(figsize=FIGSIZE)
    for name, y, c in series:
        ax.plot(x, y, color=c, label=name, lw=2)
    _setup(ax, (0, 10), (0, 100), list(range(0, 11, 2)), list(range(0, 101, 20)))
    ax.set_xlabel("x")
    ax.set_ylabel("y")
    ax.legend(loc="upper right")
    _save(fig, os.path.join(d, "image.png"))
    meta = {
        "chart_type": "line",
        "x_axis": {"label": "x", "scale": "linear", "ticks": list(range(0, 11, 2))},
        "y_axis": {"label": "y", "scale": "linear", "ticks": list(range(0, 101, 20))},
        "series": [{"name": n, "color": c, "type": "line"} for n, _, c in series],
    }
    json.dump(meta, open(os.path.join(d, "meta.json"), "w"), indent=2)
    _truth(os.path.join(d, "truth.csv"), [(n, x, y) for n, y, _ in series])


CASES = {
    "line_linear": case_line_linear,
    "line_logy": case_line_logy,
    "line_fraction": case_line_fraction,
    "bar_grouped": case_bar_grouped,
    "line_jpeg": case_line_jpeg,
    "line_dashed_noframe": case_line_dashed_noframe,
    "line_noticks": case_line_noticks,
    "line_meta_pixels": case_line_meta_pixels,
    "line_logy_minorequal": case_line_logy_minorequal,
    "bar_touch": case_bar_touch,
    "png_interlaced": case_png_interlaced,
    "jpeg_progressive": case_jpeg_progressive,
    "png_trns": case_png_trns,
    "line_black_gray": case_line_black_gray,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--only", default=None, help="comma-separated case names")
    args = ap.parse_args()
    names = args.only.split(",") if args.only else list(CASES)
    for name in names:
        if name not in CASES:
            raise SystemExit(f"unknown case: {name}; available: {', '.join(CASES)}")
        d = os.path.join(args.out_dir, name)
        os.makedirs(d, exist_ok=True)
        CASES[name](d)
        print(f"generated {name} -> {d}")


if __name__ == "__main__":
    main()