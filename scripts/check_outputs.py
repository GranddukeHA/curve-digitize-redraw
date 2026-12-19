#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_outputs.py — deterministic contract / editability / fidelity checks for digitize.py outputs.

Usage:
    python check_outputs.py <output_dir> <meta.json> [--truth truth.csv]

Hard checks (exit 1 on any failure):
  * data.csv header is exactly series,x,y; all rows numeric and finite
  * figure.svg is well-formed XML, contains NO <image> element and no base64/data: URI
  * every declared series has real vector data objects (polyline/path for lines, rect for bars)
    in its declared color; every series name appears as editable <text> (legend)
  * axis labels and tick labels are present as <text>; tick values match meta
  * result.json carries case_id / output_contract / status / sources / uncertainty / changes;
    --case additionally checks required files, mandatory fields and supported JSON-Schema constraints
  * line reprojection on-mask fraction and column coverage are each >= 0.9 when diagnostics exist

Optional fidelity report with --truth (synthetic ground truth):
  per-series RMSE / max error normalized by the truth y-range, Pearson r, x coverage.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import xml.etree.ElementTree as ET

import result_contract
from digitize import normalize_meta

SVG_NS = "{http://www.w3.org/2000/svg}"


def load_meta(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def meta_series_names(meta):
    out = []
    for s in meta.get("series", []):
        if isinstance(s, dict):
            out.append(str(s.get("name") or s.get("label") or ""))
        elif isinstance(s, str):
            out.append(s)
    return [n for n in out if n]


def meta_colors(meta):
    cols = {}
    for s in meta.get("series", []):
        if not isinstance(s, dict):
            continue
        name = str(s.get("name") or s.get("label") or "")
        c = s.get("color") or s.get("colour")
        if isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c.strip()):
            cols[name] = c.strip().lower()
        elif isinstance(c, (list, tuple)) and len(c) >= 3:
            v = [float(x) for x in c[:3]]
            if max(v) <= 1.0:
                v = [x * 255 for x in v]
            cols[name] = "#%02x%02x%02x" % tuple(int(round(x)) for x in v)
    return cols


def axis_cfg(meta, letter):
    for key in (f"{letter}_axis", f"{letter}axis", letter):
        if isinstance(meta.get(key), dict):
            return meta[key]
    axes = meta.get("axes") or {}
    return axes.get(letter, {}) if isinstance(axes, dict) else {}


def tick_values(cfg):
    t = cfg.get("ticks")
    if isinstance(t, dict):
        t = t.get("values") or t.get("value") or []
    vals = []
    if isinstance(t, list):
        for item in t:
            if isinstance(item, dict):
                v = item.get("value", item.get("val"))
            else:
                v = item
            try:
                vals.append(float(v))
            except (TypeError, ValueError):
                pass
    return vals


def num_close(a, b, tol=1e-6):
    if a == b:
        return True
    scale = max(1.0, abs(a), abs(b))
    return abs(a - b) <= tol * scale


def check_data_csv(out_dir, names):
    path = os.path.join(out_dir, "data.csv")
    errors, info = [], {}
    if not os.path.isfile(path):
        return ["data.csv missing"], info
    with open(path, newline="", encoding="utf-8") as f:
        rdr = csv.reader(f)
        header = next(rdr, None)
        if header != ["series", "x", "y"]:
            errors.append(f"data.csv header must be exactly series,x,y (got {header})")
        rows = list(rdr)
    per = {}
    for r in rows:
        if len(r) != 3:
            errors.append(f"malformed row: {r}")
            continue
        try:
            x, y = float(r[1]), float(r[2])
            if not (math.isfinite(x) and math.isfinite(y)):
                errors.append(f"non-finite value in row {r}")
        except ValueError:
            errors.append(f"non-numeric row: {r}")
            continue
        per.setdefault(r[0], []).append((x, y))
    info["rows"] = len(rows)
    info["series"] = {k: len(v) for k, v in per.items()}
    for n in names:
        if n not in per:
            errors.append(f"series '{n}' declared in meta but absent from data.csv")
    info["data"] = per
    return errors, info


def check_svg(out_dir, meta):
    path = os.path.join(out_dir, "figure.svg")
    errors, info = [], {}
    if not os.path.isfile(path):
        return ["figure.svg missing"], info
    raw = open(path, encoding="utf-8").read()
    if re.search(r"data:image|base64", raw, re.I):
        errors.append("figure.svg embeds base64/data: URI (forbidden)")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        return [f"figure.svg is not well-formed XML: {e}"], info
    if root.tag != SVG_NS + "svg":
        errors.append("root element is not svg")
    texts = ["".join(t.itertext()).strip() for t in root.iter(SVG_NS + "text")]
    texts = [t for t in texts if t]
    info["text_elements"] = len(texts)
    if any(root.iter(SVG_NS + "image")):
        errors.append("figure.svg contains <image> (bitmap embedding forbidden)")
    polys = list(root.iter(SVG_NS + "polyline")) + list(root.iter(SVG_NS + "path"))
    rects = list(root.iter(SVG_NS + "rect"))
    info["polyline_or_path"] = len(polys)
    info["rect"] = len(rects)

    names = meta_series_names(meta)
    cols = meta_colors(meta)
    # series vector objects with matching color
    for n in names:
        grp = None
        for g in root.iter(SVG_NS + "g"):
            if g.get("data-series") == n:
                grp = g
                break
        if grp is None:
            errors.append(f"no SVG group with data-series='{n}'")
            continue
        gp = list(grp.iter(SVG_NS + "polyline")) + list(grp.iter(SVG_NS + "path"))
        gr = list(grp.iter(SVG_NS + "rect"))
        stype = None
        for s in meta.get("series", []):
            if isinstance(s, dict) and (s.get("name") or s.get("label")) == n:
                stype = str(s.get("type") or s.get("kind") or meta.get("chart_type") or "line").lower()
        if stype in ("bar", "bars", "column", "columns"):
            if not gr:
                errors.append(f"series '{n}': bar series has no <rect> objects")
            want = cols.get(n)
            if want and gr and (gr[0].get("fill") or "").lower() != want:
                errors.append(f"series '{n}': bar fill {gr[0].get('fill')} != meta color {want}")
        else:
            if not gp:
                errors.append(f"series '{n}': line series has no <polyline>/<path>")
            want = cols.get(n)
            if want and gp and (gp[0].get("stroke") or "").lower() != want:
                errors.append(f"series '{n}': stroke {gp[0].get('stroke')} != meta color {want}")
        if n not in texts:
            errors.append(f"series name '{n}' not present as editable <text> (legend)")

    # axis labels
    for letter in ("x", "y"):
        lab = axis_cfg(meta, letter).get("label") or axis_cfg(meta, letter).get("name")
        if lab and str(lab) not in texts:
            errors.append(f"{letter} axis label '{lab}' not present as <text>")
    # tick labels
    for letter in ("x", "y"):
        vals = tick_values(axis_cfg(meta, letter))
        if not vals:
            continue
        matched = 0
        for v in vals:
            for t in texts:
                try:
                    if num_close(float(t.replace("−", "-")), v, 1e-3):
                        matched += 1
                        break
                except ValueError:
                    continue
        info[f"{letter}_ticks_matched"] = f"{matched}/{len(vals)}"
        if matched < len(vals):
            errors.append(f"{letter} tick labels: only {matched}/{len(vals)} meta tick values found as text")
    return errors, info


def check_result(out_dir, case_path=None):
    path = os.path.join(out_dir, "result.json")
    errors = []
    if not os.path.isfile(path):
        return ["result.json missing"], {}
    try:
        res = json.load(open(path, encoding="utf-8"))
    except ValueError as e:
        return [f"result.json invalid JSON: {e}"], {}
    case_json = {}
    if case_path and os.path.isfile(case_path):
        try:
            case_json = json.load(open(case_path, encoding="utf-8"))
        except ValueError as e:
            return [f"case.json invalid JSON: {e}"], res
    contract = case_json.get("output_contract", {}) if isinstance(case_json, dict) else {}
    for field in ("case_id", "output_contract", "status", "sources", "uncertainty", "changes"):
        if field not in res:
            errors.append(f"result.json missing field '{field}'")
    errors += result_contract.validate_result_contract(res, case_json, out_dir)
    return errors, res


def check_diagnostics(out_dir):
    """Enforce the line reprojection thresholds stated in SKILL.md when diagnostics exist."""
    path = os.path.join(out_dir, "diagnostics.json")
    if not os.path.isfile(path):
        return [], {}
    try:
        diag = json.load(open(path, encoding="utf-8"))
    except ValueError as e:
        return [f"diagnostics.json invalid JSON: {e}"], {}
    errors = []
    for entry in diag.get("series", []):
        if entry.get("type") == "bar":
            continue
        repro = entry.get("reprojection") or {}
        name = entry.get("name", "?")
        on_mask = repro.get("on_mask_fraction")
        coverage = repro.get("column_coverage")
        if on_mask is not None and on_mask < 0.9:
            errors.append(f"series '{name}': on_mask_fraction {on_mask} < 0.9")
        if coverage is not None and coverage < 0.9:
            errors.append(f"series '{name}': column_coverage {coverage} < 0.9")
    return errors, {"frame_sides": diag.get("frame_sides"),
                    "legend_position_source": diag.get("legend_position_source")}


def fidelity(data, truth_path):
    truth = {}
    with open(truth_path, newline="", encoding="utf-8") as f:
        rdr = csv.reader(f)
        next(rdr, None)
        for r in rdr:
            if len(r) == 3:
                truth.setdefault(r[0], []).append((float(r[1]), float(r[2])))
    report = {}
    for name, tpts in truth.items():
        tpts.sort()
        tx = [p[0] for p in tpts]
        ty = [p[1] for p in tpts]
        yspan = max(ty) - min(ty) or 1.0
        rpts = sorted(data.get(name, []))
        entry = {"truth_points": len(tpts), "recovered_points": len(rpts)}
        if not rpts:
            entry["error"] = "series not recovered"
            report[name] = entry
            continue
        rx = [p[0] for p in rpts]
        entry["x_coverage"] = round((min(max(rx), max(tx)) - max(min(rx), min(tx)))
                                    / (max(tx) - min(tx) or 1.0), 4)
        is_bar = len(tpts) <= 60 and len(rpts) <= 60
        if is_bar:
            errs, pairs = [], 0
            used = set()
            for x, y in tpts:
                best, bi = None, None
                for i, (xr, yr) in enumerate(rpts):
                    if i in used:
                        continue
                    d = abs(xr - x)
                    if best is None or d < best:
                        best, bi = d, i
                if bi is not None and best <= 0.35:
                    used.add(bi)
                    errs.append(abs(rpts[bi][1] - y))
                    pairs += 1
            entry["bars_matched"] = f"{pairs}/{len(tpts)}"
            if errs:
                entry["max_abs_err"] = round(max(errs), 5)
                entry["rmse_norm"] = round(math.sqrt(sum(e * e for e in errs) / len(errs)) / yspan, 5)
        else:
            lo, hi = max(min(rx), min(tx)), min(max(rx), max(tx))
            grid = [lo + (hi - lo) * i / 199 for i in range(200)] if hi > lo else []
            def interp(pts, g):
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                out = []
                j = 0
                for gv in g:
                    while j < len(xs) - 2 and xs[j + 1] < gv:
                        j += 1
                    x0, x1 = xs[j], xs[j + 1]
                    y0, y1 = ys[j], ys[j + 1]
                    f = (gv - x0) / (x1 - x0) if x1 > x0 else 0.0
                    out.append(y0 + f * (y1 - y0))
                return out
            if grid:
                rt = interp(rpts, grid)
                tt = interp(tpts, grid)
                errs = [a - b for a, b in zip(rt, tt)]
                entry["rmse_norm"] = round(math.sqrt(sum(e * e for e in errs) / len(errs)) / yspan, 5)
                entry["max_abs_err_norm"] = round(max(abs(e) for e in errs) / yspan, 5)
                mt, mr = sum(tt) / len(tt), sum(rt) / len(rt)
                cov = sum((a - mt) * (b - mr) for a, b in zip(tt, rt))
                st = math.sqrt(sum((a - mt) ** 2 for a in tt))
                sr = math.sqrt(sum((b - mr) ** 2 for b in rt))
                entry["pearson_r"] = round(cov / (st * sr), 5) if st * sr > 0 else None
        report[name] = entry
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("meta")
    ap.add_argument("--truth", default=None)
    ap.add_argument("--case", default=None, help="case.json; validate mandatory result fields, supported schema constraints and required files")
    args = ap.parse_args()

    meta = normalize_meta(load_meta(args.meta))
    names = meta_series_names(meta)
    errs1, dinfo = check_data_csv(args.out_dir, names)
    errs2, sinfo = check_svg(args.out_dir, meta)
    errs3, rinfo = check_result(args.out_dir, args.case)
    errs4, qinfo = check_diagnostics(args.out_dir)
    errors = errs1 + errs2 + errs3 + errs4
    report = {
        "ok": not errors,
        "errors": errors,
        "data": {k: dinfo.get(k) for k in ("rows", "series")},
        "svg": sinfo,
        "quality": qinfo,
        "result_status": rinfo.get("status"),
    }
    if args.truth and dinfo.get("data"):
        report["fidelity"] = fidelity(dinfo["data"], args.truth)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())