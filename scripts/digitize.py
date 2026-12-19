#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""digitize.py — recover data from a 2-D line/bar chart image and redraw an editable SVG.

Version 3.2.1. Pure-standard-library core: PNG (8/16-bit, palette/gray/RGB/alpha,
tRNS, Adam7 interlace) and baseline JPEG decoding, calibration, series separation,
extraction and SVG construction need ONLY Python 3.9+ (no numpy, no Pillow, no network).
Progressive JPEG and auxiliary overlay.png / figure_preview.png use Pillow when available.

Usage (both forms accepted):
    python digitize.py <image> <meta.json> <output_dir>
    python digitize.py <image> <output_dir>          # meta.json auto-discovered

Outputs in <output_dir>:
    data.csv          header exactly: series,x,y
    figure.svg        editable vector redraw (<text>, <polyline>/<rect>; never embeds the bitmap)
    result.json       case output_contract-driven structured result; unknown mandatory fields
                      produce pending_fields/artifact_errors and exit 1 rather than being invented
    diagnostics.json  calibration / series / coverage diagnostics
    overlay.png       original + detected box/ticks/recovered geometry (needs Pillow; skipped otherwise)
    figure_preview.png  raster render of the redrawn geometry (needs Pillow; skipped otherwise)

Exit codes: 0 = requested contract satisfied (warnings may remain), 1 = fatal or contract failure.
Recovered numbers are visual estimates from the image, not the lost original measurements.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import platform
import re
import struct
import sys
import zlib
from collections import deque

import result_contract

VERSION = "3.2.1"

# ----------------------------------------------------------------------------- constants

DARK_THRESH = 110
SAT_THRESH = 28
COLOR_TOL_PNG = 48
COLOR_TOL_JPEG = 105
MAX_POINTS_PER_SERIES = 1500
TRACK_MAX_GAP = 20

CSS_COLORS = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
    "green": (0, 128, 0), "blue": (0, 0, 255), "orange": (255, 165, 0),
    "purple": (128, 0, 128), "brown": (165, 42, 42), "pink": (255, 192, 203),
    "gray": (128, 128, 128), "grey": (128, 128, 128), "cyan": (0, 255, 255),
    "magenta": (255, 0, 255), "yellow": (255, 255, 0), "lime": (0, 255, 0),
    "navy": (0, 0, 128), "teal": (0, 128, 128), "olive": (128, 128, 0),
    "maroon": (128, 0, 0), "crimson": (220, 20, 60), "gold": (255, 215, 0),
    "darkred": (139, 0, 0), "darkblue": (0, 0, 139), "darkgreen": (0, 100, 0),
    "darkorange": (255, 140, 0), "darkviolet": (148, 0, 211),
    "tab:blue": (31, 119, 180), "tab:orange": (255, 127, 14),
    "tab:green": (44, 160, 44), "tab:red": (214, 39, 40),
    "tab:purple": (148, 103, 189), "tab:brown": (140, 86, 75),
    "tab:pink": (227, 119, 194), "tab:gray": (127, 127, 127),
    "tab:olive": (188, 189, 34), "tab:cyan": (23, 190, 207),
    "C0": (31, 119, 180), "C1": (255, 127, 14), "C2": (44, 160, 44),
    "C3": (214, 39, 40), "C4": (148, 103, 189), "C5": (140, 86, 75),
    "C6": (227, 119, 194), "C7": (127, 127, 127), "C8": (188, 189, 34),
    "C9": (23, 190, 207),
}

warnings: list[str] = []


def warn(msg: str) -> None:
    warnings.append(msg)


# ----------------------------------------------------------------------------- PNG decoder

def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def _unfilter(raw, pos, pw, ph, bpp):
    stride = pw * bpp
    out = bytearray(stride * ph)
    prev = bytearray(stride)
    p = pos
    for y in range(ph):
        f = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if f == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 255
        elif f == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif f == 3:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 255
        elif f == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                c = prev[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + _paeth(a, prev[i], c)) & 255
        elif f != 0:
            raise ValueError(f"bad PNG filter {f}")
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return out, p


ADAM7 = [(0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
         (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)]


def read_png(path):
    data = open(path, "rb").read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG file")
    pos = 8
    idat = bytearray()
    plte = None
    trns = None
    W = H = depth = ctype = interlace = None
    while pos < len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            W, H, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", chunk)
        elif tag == b"PLTE":
            plte = chunk
        elif tag == b"tRNS":
            trns = chunk
        elif tag == b"IDAT":
            idat += chunk
        elif tag == b"IEND":
            break
    if depth not in (8, 16):
        raise ValueError(f"PNG bit depth {depth} not supported (need 8 or 16)")
    if interlace not in (0, 1):
        raise ValueError(f"bad PNG interlace {interlace}")
    nch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    bytes_per_sample = depth // 8
    bpp = nch * bytes_per_sample
    raw = zlib.decompress(bytes(idat))
    samples = bytearray(W * H * nch)   # 8-bit per channel after depth scaling
    p = 0
    passes = [(0, 0, 1, 1)] if interlace == 0 else ADAM7
    for xs, ys, xstep, ystep in passes:
        pw = (W - xs + xstep - 1) // xstep if W > xs else 0
        ph = (H - ys + ystep - 1) // ystep if H > ys else 0
        if pw == 0 or ph == 0:
            continue
        buf, p = _unfilter(raw, p, pw, ph, bpp)
        for py in range(ph):
            y = ys + py * ystep
            for px in range(pw):
                x = xs + px * xstep
                src = (py * pw + px) * bpp
                dst = (y * W + x) * nch
                for k in range(nch):
                    if bytes_per_sample == 2:
                        v = (buf[src + 2 * k] << 8) | buf[src + 2 * k + 1]
                        v >>= 8
                    else:
                        v = buf[src + k]
                    samples[dst + k] = v
    if depth == 16:
        warn("16-bit PNG down-converted to 8-bit per channel (high byte) for digitization")
    rgb = bytearray(W * H * 3)
    key = None
    if trns is not None and ctype == 0 and len(trns) >= 2:
        key = struct.unpack(">H", trns[:2])[0] >> (8 if depth == 16 else 0)
    if trns is not None and ctype == 2 and len(trns) >= 6:
        key = tuple(struct.unpack(">HHH", trns[:6])[k] >> (8 if depth == 16 else 0) for k in range(3))
    for i in range(W * H):
        if ctype == 2:
            r, g, b = samples[i * 3], samples[i * 3 + 1], samples[i * 3 + 2]
            a = 0 if (key is not None and (r, g, b) == key) else 255
        elif ctype == 6:
            r, g, b, a = samples[i * 4:i * 4 + 4]
        elif ctype == 0:
            r = g = b = samples[i]
            a = 0 if (key is not None and r == key) else 255
        elif ctype == 4:
            r = g = b = samples[i * 2]
            a = samples[i * 2 + 1]
        else:  # palette
            idx = samples[i]
            r, g, b = plte[idx * 3:idx * 3 + 3]
            a = trns[idx] if (trns is not None and idx < len(trns)) else 255
        o = i * 3
        if a == 255:
            rgb[o], rgb[o + 1], rgb[o + 2] = r, g, b
        else:
            rgb[o] = (r * a + 255 * (255 - a)) // 255
            rgb[o + 1] = (g * a + 255 * (255 - a)) // 255
            rgb[o + 2] = (b * a + 255 * (255 - a)) // 255
    return W, H, rgb, "PNG"


# ----------------------------------------------------------------------------- JPEG decoder

class _Bits:
    def __init__(self, data):
        self.d = data
        self.i = 0
        self.buf = 0
        self.n = 0

    def bit(self):
        if self.n == 0:
            b = self.d[self.i]
            self.i += 1
            if b == 0xFF:
                nxt = self.d[self.i]
                if nxt == 0x00:
                    self.i += 1
                elif 0xD0 <= nxt <= 0xD7:
                    self.i += 1
                    b = self.d[self.i]
                    self.i += 1
                else:
                    raise ValueError("unexpected marker in entropy data")
            self.buf = b
            self.n = 8
        self.n -= 1
        return (self.buf >> self.n) & 1

    def receive(self, n):
        v = 0
        for _ in range(n):
            v = (v << 1) | self.bit()
        return v

    def align(self):
        self.n = 0

    def skip_restart(self):
        d = self.d
        while self.i < len(d) - 1 and not (d[self.i] == 0xFF and 0xD0 <= d[self.i + 1] <= 0xD7):
            self.i += 1
        self.i += 2


def _extend(v, n):
    if n == 0:
        return 0
    if v < (1 << (n - 1)):
        return v - (1 << n) + 1
    return v


def _huffman_table(counts, symbols):
    table = {}
    code = 0
    k = 0
    for length in range(1, 17):
        for _ in range(counts[length - 1]):
            table[(length, code)] = symbols[k]
            k += 1
            code += 1
        code <<= 1
    return table


def _huff_decode(bits, table):
    code = 0
    for length in range(1, 17):
        code = (code << 1) | bits.bit()
        if (length, code) in table:
            return table[(length, code)]
    raise ValueError("bad huffman code")


_IDCT_C = [[math.cos((2 * x + 1) * u * math.pi / 16) for x in range(8)] for u in range(8)]
_IDCT_A = [1 / math.sqrt(2)] + [1.0] * 7


def _idct(block):
    tmp = [[0.0] * 8 for _ in range(8)]
    for y in range(8):
        for x in range(8):
            s = 0.0
            for u in range(8):
                cu = block[y][u]
                if cu:
                    s += _IDCT_A[u] * cu * _IDCT_C[u][x]
            tmp[y][x] = s
    out = [[0] * 8 for _ in range(8)]
    for x in range(8):
        for y in range(8):
            s = 0.0
            for v in range(8):
                cv = tmp[v][x]
                if cv:
                    s += _IDCT_A[v] * cv * _IDCT_C[v][y]
            out[y][x] = int(max(0, min(255, round(s / 4 + 128))))
    return out


ZIGZAG = [
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5,
    12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63]


def _upsample(plane, pw, ph, fx, fy, W, H):
    """libjpeg-style separable triangle-filter chroma upsampling (fancy upsampling)."""
    if fx == 2:
        hw = pw * 2
        hor = bytearray(hw * ph)
        for y in range(ph):
            base = y * pw
            ob = y * hw
            for x in range(pw):
                c = plane[base + x]
                l = plane[base + max(0, x - 1)]
                r = plane[base + min(pw - 1, x + 1)]
                hor[ob + 2 * x] = (3 * c + l + 2) >> 2
                hor[ob + 2 * x + 1] = (3 * c + r + 2) >> 2
        plane, pw = hor, hw
    if fy == 2:
        hh = ph * 2
        ver = bytearray(pw * hh)
        for y in range(ph):
            base = y * pw
            up = max(0, y - 1) * pw
            dn = min(ph - 1, y + 1) * pw
            ob = (2 * y) * pw
            ob2 = (2 * y + 1) * pw
            for x in range(pw):
                c = plane[base + x]
                ver[ob + x] = (3 * c + plane[up + x] + 2) >> 2
                ver[ob2 + x] = (3 * c + plane[dn + x] + 2) >> 2
        plane, ph = ver, hh
    out = bytearray(W * H)
    for y in range(H):
        out[y * W:(y + 1) * W] = plane[y * pw:y * pw + W]
    return out


def read_jpeg(path):
    data = open(path, "rb").read()
    if data[:2] != b"\xff\xd8":
        raise ValueError("not a JPEG file")
    pos = 2
    qt, htdc, htac = {}, {}, {}
    comps = []
    W = H = 0
    restart = 0
    progressive = False
    scans = []
    while pos < len(data) - 1:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        pos += 2
        if marker == 0xD8 or marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xD9:
            break
        length = struct.unpack(">H", data[pos:pos + 2])[0]
        seg = data[pos + 2:pos + length]
        pos += length
        if marker == 0xDB:
            i = 0
            while i < len(seg):
                pq, tq = seg[i] >> 4, seg[i] & 15
                i += 1
                if pq:
                    qt[tq] = [struct.unpack(">H", seg[i + 2 * k:i + 2 * k + 2])[0] for k in range(64)]
                    i += 128
                else:
                    qt[tq] = list(seg[i:i + 64])
                    i += 64
        elif marker in (0xC0, 0xC1, 0xC2):
            H, W = struct.unpack(">HH", seg[1:5])
            n = seg[5]
            if n not in (1, 3):
                raise ValueError(f"JPEG with {n} components not supported (need grayscale or YCbCr; CMYK unsupported)")
            comps = []
            for c in range(n):
                cid, hv, tq = seg[6 + 3 * c], seg[7 + 3 * c], seg[8 + 3 * c]
                comps.append({"id": cid, "h": hv >> 4, "v": hv & 15, "tq": tq,
                              "progressive": marker == 0xC2})
            if marker == 0xC2:
                progressive = True
        elif marker == 0xC4:
            i = 0
            while i < len(seg):
                tc, th = seg[i] >> 4, seg[i] & 15
                i += 1
                counts = list(seg[i:i + 16])
                i += 16
                nsym = sum(counts)
                symbols = list(seg[i:i + nsym])
                i += nsym
                (htdc if tc == 0 else htac)[th] = _huffman_table(counts, symbols)
        elif marker == 0xDD:
            restart = struct.unpack(">H", seg[:2])[0]
        elif marker == 0xDA:
            ns = seg[0]
            sel = []
            for c in range(ns):
                cid, ta = seg[1 + 2 * c], seg[2 + 2 * c]
                for comp in comps:
                    if comp["id"] == cid:
                        comp["td"], comp["ta"] = ta >> 4, ta & 15
                        sel.append(comp)
            ss, se, ah_al = seg[1 + 2 * ns], seg[2 + 2 * ns], seg[3 + 2 * ns]
            # entropy segment ends at next non-stuff/non-RST marker
            j = pos
            while j < len(data) - 1:
                if data[j] == 0xFF and data[j + 1] not in (0x00,) and not (0xD0 <= data[j + 1] <= 0xD7):
                    break
                j += 1
            scans.append({"sel": sel, "ss": ss, "se": se,
                          "ah": ah_al >> 4, "al": ah_al & 15,
                          "entropy": data[pos:j]})
            pos = j
        # other markers (APPn, COM, DNL...) skipped
    if not comps or not scans:
        raise ValueError("JPEG missing frame or scan")
    if progressive:
        try:
            from PIL import Image
        except ImportError:
            raise ValueError("progressive JPEG requires Pillow; the pure-stdlib decoder covers baseline JPEG only. "
                             "Install pillow or re-save the image as baseline JPEG / PNG.")
        im = Image.open(path).convert("RGB")
        w, h = im.size
        return w, h, bytearray(im.tobytes()), "JPEG"
    maxh = max(c["h"] for c in comps)
    maxv = max(c["v"] for c in comps)
    mcux = (W + 8 * maxh - 1) // (8 * maxh)
    mcuy = (H + 8 * maxv - 1) // (8 * maxv)
    for c in comps:
        c["nbx"] = mcux * c["h"]
        c["nby"] = mcuy * c["v"]
        c["blocks"] = [[0] * 64 for _ in range(c["nbx"] * c["nby"])]
    pred = {c["id"]: 0 for c in comps}

    def block_iter(scan):
        sel = scan["sel"]
        if len(sel) > 1:
            idx = 0
            for my in range(mcuy):
                for mx in range(mcux):
                    for c in sel:
                        for by in range(c["v"]):
                            for bx in range(c["h"]):
                                yield c, (my * c["v"] + by) * c["nbx"] + (mx * c["h"] + bx), idx
                    idx += 1
        else:
            c = sel[0]
            for bi in range(c["nbx"] * c["nby"]):
                yield c, bi, bi

    for scan in scans:
        bits = _Bits(scan["entropy"])
        ss, se, ah, al = scan["ss"], scan["se"], scan["ah"], scan["al"]
        sel = scan["sel"]
        for k in pred:
            pred[k] = 0
        for c, bi, idx in block_iter(scan):
            if restart and idx > 0 and idx % restart == 0:
                bits.align()
                bits.skip_restart()
                for k in pred:
                    pred[k] = 0
            coef = c["blocks"][bi]
            t = _huff_decode(bits, htdc[c["td"]])
            diff = _extend(bits.receive(t), t) if t else 0
            pred[c["id"]] += diff
            coef[0] = pred[c["id"]]
            k = 1
            while k < 64:
                rs = _huff_decode(bits, htac[c["ta"]])
                r, s = rs >> 4, rs & 15
                if s == 0:
                    if r == 15:
                        k += 16
                        continue
                    break
                k += r
                if k > 63:
                    break
                coef[ZIGZAG[k]] = _extend(bits.receive(s), s)
                k += 1
    # reconstruct planes
    planes = {}
    for c in comps:
        pw, ph = c["nbx"] * 8, c["nby"] * 8
        plane = bytearray(pw * ph)
        table = qt[c["tq"]]
        for by in range(c["nby"]):
            for bx in range(c["nbx"]):
                coef = c["blocks"][by * c["nbx"] + bx]
                zz = [[0] * 8 for _ in range(8)]
                for i in range(64):
                    zz[i // 8][i % 8] = coef[i] * table[i]
                pix = _idct(zz)
                for yy in range(8):
                    base = (by * 8 + yy) * pw + bx * 8
                    plane[base:base + 8] = bytes(pix[yy])
        planes[c["id"]] = plane
        c["pw"] = pw
    out = bytearray(W * H * 3)
    if len(comps) == 1:
        plane = planes[comps[0]["id"]]
        pw = comps[0]["pw"]
        for y in range(H):
            for x in range(W):
                v = plane[y * pw + x]
                i = (y * W + x) * 3
                out[i] = out[i + 1] = out[i + 2] = v
    else:
        yid, cbid, crid = comps[0]["id"], comps[1]["id"], comps[2]["id"]
        py = _upsample(planes[yid], comps[0]["pw"], comps[0]["nby"] * 8,
                       maxh // comps[0]["h"], maxv // comps[0]["v"], W, H)
        pcb = _upsample(planes[cbid], comps[1]["pw"], comps[1]["nby"] * 8,
                        maxh // comps[1]["h"], maxv // comps[1]["v"], W, H)
        pcr = _upsample(planes[crid], comps[2]["pw"], comps[2]["nby"] * 8,
                        maxh // comps[2]["h"], maxv // comps[2]["v"], W, H)
        for i in range(W * H):
            Y, Cb, Cr = py[i], pcb[i], pcr[i]
            cb, cr = Cb - 128, Cr - 128
            o = i * 3
            out[o] = int(max(0, min(255, round(Y + 1.402 * cr))))
            out[o + 1] = int(max(0, min(255, round(Y - 0.344136 * cb - 0.714136 * cr))))
            out[o + 2] = int(max(0, min(255, round(Y + 1.772 * cb))))
    return W, H, out, "JPEG"


def load_image(path):
    head = open(path, "rb").read(8)
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return read_png(path)
    if head[:2] == b"\xff\xd8":
        return read_jpeg(path)
    raise ValueError("unsupported image format (need PNG or JPEG)")


# ----------------------------------------------------------------------------- meta normalization

def _first(d, *keys, default=None):
    for k in keys:
        if isinstance(d, dict) and k in d and d[k] is not None:
            return d[k]
    return default


def parse_color(c):
    if c is None:
        return None
    if isinstance(c, (list, tuple)) and len(c) >= 3:
        vals = [float(v) for v in c[:3]]
        if max(vals) <= 1.0:
            vals = [v * 255 for v in vals]
        return tuple(int(round(v)) for v in vals)
    if isinstance(c, str):
        s = c.strip()
        if s in CSS_COLORS:
            return CSS_COLORS[s]
        m = re.fullmatch(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})", s)
        if m:
            h = m.group(1)
            if len(h) == 3:
                h = "".join(ch * 2 for ch in h)
            return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
        m = re.fullmatch(r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+).*\)", s)
        if m:
            return tuple(int(round(float(m.group(i)))) for i in (1, 2, 3))
    return None


def color_hex(rgb):
    return "#%02x%02x%02x" % tuple(int(v) for v in rgb)


def _norm_scale(s):
    s = str(s or "linear").strip().lower()
    if s in ("log", "log10", "logarithmic", "logarithm", "symlog"):
        return "log"
    if s in ("fraction", "normalized", "normalised", "relative", "ratio",
             "proportion", "height_fraction", "fractional", "percent_height"):
        return "fraction"
    return "linear"


def _norm_ticks(t, axis_letter):
    if t is None:
        return [], None
    if isinstance(t, dict):
        vals = _first(t, "values", "value", "labels", "ticks")
        pix = _first(t, "pixels", "pixel", "positions", "position", "px")
        if vals is not None:
            v, p = _norm_ticks(vals, axis_letter)
            if pix is not None and p is None:
                _, p = _norm_ticks(pix, axis_letter)
                if p is not None and len(p) == len(v):
                    return v, p
            return v, p
        return [], None
    if isinstance(t, (list, tuple)):
        if not t:
            return [], None
        if all(isinstance(x, (int, float)) for x in t):
            return [float(x) for x in t], None
        if all(isinstance(x, str) for x in t):
            try:
                return [float(x) for x in t], None
            except ValueError:
                return [], None
        vals, pix = [], []
        for item in t:
            if isinstance(item, dict):
                v = _first(item, "value", "val", "label", "tick")
                p = _first(item, "pixel", "px", "position", "pos",
                           axis_letter, "x" if axis_letter == "x" else "y")
                try:
                    vals.append(float(v))
                except (TypeError, ValueError):
                    continue
                pix.append(float(p) if p is not None else None)
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                try:
                    vals.append(float(item[0]))
                    pix.append(float(item[1]))
                except (TypeError, ValueError):
                    continue
        if vals and all(p is not None for p in pix):
            return vals, pix
        if vals:
            return vals, None
    return [], None


def normalize_meta(raw):
    axes = _first(raw, "axes", default={}) or {}
    xa = _first(raw, "x_axis", "xaxis", "x", default=None)
    ya = _first(raw, "y_axis", "yaxis", "y", default=None)
    if not isinstance(xa, dict):
        xa = axes.get("x", {}) if isinstance(axes, dict) else {}
    if not isinstance(ya, dict):
        ya = axes.get("y", {}) if isinstance(axes, dict) else {}
    xa, ya = dict(xa or {}), dict(ya or {})
    for letter, cfg in (("x", xa), ("y", ya)):
        for dst, keys in (("ticks", (f"{letter}_ticks",)),
                          ("label", (f"{letter}_label", f"{letter}_name", f"{letter}_title")),
                          ("scale", (f"{letter}_scale", f"{letter}_axis_type")),
                          ("range", (f"{letter}_range", f"{letter}_lim", f"{letter}_limits"))):
            if dst not in cfg or cfg[dst] is None:
                v = _first(raw, *keys)
                if v is not None:
                    cfg[dst] = v
    ticks_xy = _first(raw, "ticks")
    if isinstance(ticks_xy, dict):
        if "x" in ticks_xy and "ticks" not in xa:
            xa["ticks"] = ticks_xy["x"]
        if "y" in ticks_xy and "ticks" not in ya:
            ya["ticks"] = ticks_xy["y"]
    xv, xp = _norm_ticks(_first(xa, "ticks", "tick_values", "tickvalues", "values"), "x")
    yv, yp = _norm_ticks(_first(ya, "ticks", "tick_values", "tickvalues", "values"), "y")
    xr = _first(xa, "range", "limits", "lim", "bounds")
    yr = _first(ya, "range", "limits", "lim", "bounds")

    def _range2(r):
        if isinstance(r, (list, tuple)) and len(r) >= 2:
            try:
                return [float(r[0]), float(r[1])]
            except (TypeError, ValueError):
                return None
        if isinstance(r, dict):
            lo, hi = _first(r, "min", "lower", "start"), _first(r, "max", "upper", "end")
            if lo is not None and hi is not None:
                return [float(lo), float(hi)]
        return None

    chart = str(_first(raw, "chart_type", "chart", "kind", "type", "plot_type",
                       default="line")).lower()
    chart = "bar" if chart in ("bar", "bars", "column", "columns", "vertical_bar",
                               "barplot", "histogram") else "line"
    series_raw = _first(raw, "series", "data", "curves", "lines", default=[]) or []
    series = []
    for i, s in enumerate(series_raw):
        if isinstance(s, str):
            s = {"name": s}
        if not isinstance(s, dict):
            continue
        name = str(_first(s, "name", "label", "id", default=f"series_{i + 1}"))
        col = parse_color(_first(s, "color", "colour", "rgb", "hex"))
        stype = str(_first(s, "type", "kind", "chart_type", default=chart)).lower()
        stype = "bar" if stype in ("bar", "bars", "column", "columns") else "line"
        style = str(_first(s, "style", "linestyle", "line_style", default="solid")).lower()
        marker = _first(s, "marker", "markers", "point_style")
        series.append({"name": name, "color": col, "type": stype,
                       "style": style, "marker": marker})
    pb = _first(raw, "plot_box", "plotbox", "axes_box", "bbox", "plot_area")
    plot_box = None
    if isinstance(pb, dict):
        l, r = _first(pb, "left", "x_min", "xmin", "x0"), _first(pb, "right", "x_max", "xmax", "x1")
        t, b = _first(pb, "top", "y_min", "ymin", "y0"), _first(pb, "bottom", "y_max", "ymax", "y1")
        if None in (l, r, t, b) and isinstance(pb.get("x"), (list, tuple)) and isinstance(pb.get("y"), (list, tuple)):
            l, r = pb["x"][0], pb["x"][1]
            t, b = pb["y"][0], pb["y"][1]
        if None not in (l, r, t, b):
            plot_box = [float(l), float(t), float(r), float(b)]
    elif isinstance(pb, (list, tuple)) and len(pb) == 4:
        plot_box = [float(v) for v in pb]
    y_frac_flag = _first(raw, "y_normalized", "y_fraction", "normalized_y", default=False)
    y_scale = _norm_scale(_first(ya, "scale", "type", "axis_type", "mode"))
    if y_frac_flag and y_scale == "linear":
        y_scale = "fraction"
    return {
        "title": _first(raw, "title", "figure_title"),
        "chart_type": chart,
        "x": {"label": _first(xa, "label", "name", "title", default=""),
              "scale": "linear", "ticks": xv, "tick_pixels": xp, "range": _range2(xr)},
        "y": {"label": _first(ya, "label", "name", "title", default=""),
              "scale": y_scale, "ticks": yv, "tick_pixels": yp, "range": _range2(yr)},
        "series": series,
        "plot_box": plot_box,
        "categories": _first(raw, "categories", "x_categories", "labels"),
    }


def discover_meta(image_path, out_dir):
    stem = os.path.splitext(os.path.basename(image_path))[0]
    candidates = []
    for d in (os.path.dirname(os.path.abspath(image_path)), os.getcwd(), out_dir):
        candidates += [os.path.join(d, "meta.json"),
                       os.path.join(d, stem + ".meta.json"),
                       os.path.join(d, stem + "_meta.json")]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


# ----------------------------------------------------------------------------- masks (pure)

def build_masks(rgb, W, H):
    dark = bytearray(W * H)
    colored = bytearray(W * H)
    for i in range(W * H):
        r, g, b = rgb[i * 3], rgb[i * 3 + 1], rgb[i * 3 + 2]
        if 0.299 * r + 0.587 * g + 0.114 * b < DARK_THRESH:
            dark[i] = 1
        mx = max(r, g, b)
        if mx - min(r, g, b) > SAT_THRESH and mx > 60:
            colored[i] = 1
    return dark, colored


def integral(mask, W, H):
    it = [[0] * (W + 1) for _ in range(H + 1)]
    for y in range(H):
        row = mask[y * W:(y + 1) * W]
        acc = 0
        prev, cur = it[y], it[y + 1]
        for x in range(W):
            acc += row[x]
            cur[x + 1] = prev[x + 1] + acc
    return it


def rect_sum(it, x0, y0, x1, y1):
    return it[y1 + 1][x1 + 1] - it[y0][x1 + 1] - it[y1 + 1][x0] + it[y0][x0]


def _line_positions(counts, thresh):
    idx = [i for i, c in enumerate(counts) if c >= thresh]
    if not idx:
        return []
    groups, cur = [], [idx[0]]
    for v in idx[1:]:
        if v - cur[-1] <= 2:
            cur.append(v)
        else:
            groups.append(cur)
            cur = [v]
    groups.append(cur)
    return [sum(g) / len(g) for g in groups]


def detect_plot_box(dark, colored, W, H, meta_box, neutral=False):
    if meta_box is not None:
        l, t, r, b = meta_box
        return [int(round(l)), int(round(t)), int(round(r)), int(round(b))], "meta"
    xs = [i % W for i in range(W * H) if colored[i]]
    ys = [i // W for i in range(W * H) if colored[i]]
    if not xs:
        raise ValueError("no colored data pixels found; is this a line/bar chart image?")
    dx0, dx1, dy0, dy1 = min(xs), max(xs), min(ys), max(ys)
    total = sum(colored)
    it = integral(colored, W, H)
    rowcounts = [sum(dark[y * W:(y + 1) * W]) for y in range(H)]
    colcounts = [0] * W
    for y in range(H):
        base = y * W
        for x in range(W):
            colcounts[x] += dark[base + x]
    hlines = _line_positions(rowcounts, 0.35 * W)
    vlines = _line_positions(colcounts, 0.30 * H)
    best = None
    if len(hlines) >= 2 and len(vlines) >= 2:
        for top in hlines:
            for bottom in hlines:
                if bottom - top < 0.2 * H:
                    continue
                for left in vlines:
                    for right in vlines:
                        if right - left < 0.2 * W:
                            continue
                        frac = rect_sum(it, int(left), int(top), int(right), int(bottom)) / max(1, total)
                        area = (bottom - top) * (right - left)
                        if neutral:
                            score = (1, area)
                        else:
                            score = (1, -area) if frac >= 0.97 else (0, frac)
                        if best is None or score > best[0]:
                            best = (score, [left, top, right, bottom])
    if best is not None and best[0][0] == 1:
        return [int(round(v)) for v in best[1]], "frame"
    left_c = [v for v in vlines if v <= dx0 + 2]
    bottom_c = [h for h in hlines if h >= dy1 - 2]
    left = max(left_c) if left_c else float(dx0)
    bottom = min(bottom_c) if bottom_c else float(dy1)
    right_c = [v for v in vlines if v >= dx1 - 2]
    top_c = [h for h in hlines if h <= dy0 + 2]
    right = min(right_c) if right_c else min(W - 1, dx1 + 0.03 * W)
    top = max(top_c) if top_c else max(0, dy0 - 0.03 * H)

    def band_runs(horizontal, center, anchor):
        hits = []
        if horizontal:
            for x in range(W):
                if any(dark[yy * W + x] for yy in range(max(0, int(center) - 1), min(H, int(center) + 2))):
                    hits.append(x)
        else:
            for y in range(H):
                if any(dark[y * W + xx] for xx in range(max(0, int(center) - 1), min(W, int(center) + 2))):
                    hits.append(y)
        runs = []
        for a, b0 in _runs(hits, gap=2):
            if a - 2 <= anchor <= b0 + 2:
                runs.append((a, b0))
        return runs

    if not right_c and bottom_c:
        runs = [(a, b0) for a, b0 in band_runs(True, bottom, left) if b0 - a >= 0.2 * W]
        if runs:
            right = max(runs, key=lambda ab: ab[1] - ab[0])[1]
    if not top_c and left_c:
        runs = [(a, b0) for a, b0 in band_runs(False, left, bottom) if b0 - a >= 0.2 * H]
        if runs:
            top = max(runs, key=lambda ab: ab[1] - ab[0])[0]
    if best is not None and best[0][1] > 0.9:
        return [int(round(v)) for v in best[1]], "frame-partial"
    return [int(round(left)), int(round(top)), int(round(right)), int(round(bottom))], "axes+data"


def detect_frame_sides(dark, W, H, box):
    """Detect which axis spines are actually present in the source image."""
    l, t, r, b = box

    def vertical_coverage(x):
        return sum(dark[y * W + x] for y in range(t, b + 1)) / max(1, b - t + 1)

    def horizontal_coverage(y):
        return sum(dark[y * W + x] for x in range(l, r + 1)) / max(1, r - l + 1)

    return {
        "left": max(vertical_coverage(x) for x in range(max(0, l - 1), min(W, l + 2))) >= 0.55,
        "right": max(vertical_coverage(x) for x in range(max(0, r - 1), min(W, r + 2))) >= 0.55,
        "top": max(horizontal_coverage(y) for y in range(max(0, t - 1), min(H, t + 2))) >= 0.55,
        "bottom": max(horizontal_coverage(y) for y in range(max(0, b - 1), min(H, b + 2))) >= 0.55,
    }


# ----------------------------------------------------------------------------- ticks / calibration

def _cluster_positions(pos, gap=3):
    if not pos:
        return []
    pos = sorted(pos)
    groups, cur = [], [pos[0]]
    for v in pos[1:]:
        if v - cur[-1] <= gap:
            cur.append(v)
        else:
            groups.append(cur)
            cur = [v]
    groups.append(cur)
    return [(sum(g) / len(g), len(g)) for g in groups]


def detect_ticks(dark, W, H, box, axis):
    l, t, r, b = box
    out = []
    for side in ("out", "in"):
        ticks = []
        if axis == "x":
            if side == "out":
                y0, y1 = b + 1, min(H, b + 7)
            else:
                y0, y1 = max(0, b - 8), b
            if y1 <= y0:
                continue
            colhit = [0] * (r - l + 1)
            for y in range(y0, y1):
                base = y * W
                for x in range(l, r + 1):
                    colhit[x - l] += dark[base + x]
            cand = [x + l for x in range(r - l + 1) if colhit[x] >= 2]
            for c, _w in _cluster_positions(cand):
                ci = int(round(c))
                if side == "out":
                    length = sum(dark[y * W + ci] for y in range(b, min(H, b + 10)))
                else:
                    length = sum(dark[y * W + ci] for y in range(max(0, b - 10), b))
                if 2 <= length <= 9:
                    ticks.append((c, length))
        else:
            if side == "out":
                x0, x1 = max(0, l - 6), l
            else:
                x0, x1 = l + 1, min(W, l + 9)
            if x1 <= x0:
                continue
            rowhit = [0] * (b - t + 1)
            for y in range(t, b + 1):
                base = y * W
                rowhit[y - t] = sum(dark[base + x] for x in range(x0, x1))
            cand = [y + t for y in range(b - t + 1) if rowhit[y] >= 2]
            for c, _w in _cluster_positions(cand):
                ci = int(round(c))
                if side == "out":
                    length = sum(dark[ci * W + x] for x in range(max(0, l - 10), l + 1))
                else:
                    length = sum(dark[ci * W + x] for x in range(l + 1, min(W, l + 11)))
                if 2 <= length <= 9:
                    ticks.append((c, length))
        if len(ticks) >= 2:
            out = ticks
            break
    if not out:
        return []
    lengths = [ln for _, ln in out]
    if max(lengths) > min(lengths) and min(lengths) < 0.7 * max(lengths):
        out = [(p, ln) for p, ln in out if ln >= 0.7 * max(lengths)]
    return [p for p, _ in out]


def _fit_linear(px, val):
    n = len(px)
    sx, sy = sum(px), sum(val)
    sxx = sum(p * p for p in px)
    sxy = sum(p * v for p, v in zip(px, val))
    den = n * sxx - sx * sx
    if den == 0:
        raise ValueError("degenerate calibration points")
    a = (n * sxy - sx * sy) / den
    b = (sy - a * sx) / n
    resid = max(abs(v - (a * p + b)) for p, v in zip(px, val))
    return a, b, resid


def _match_tick_subset(detected, vals, scale):
    """Pick the contiguous detected-mark subset whose pixel spacings match the
    meta value spacings in transform space (linear / log10 / fraction)."""
    n = len(vals)
    f = (lambda v: math.log10(v)) if scale == "log" else (lambda v: v)
    try:
        fv = [f(v) for v in vals]
    except ValueError:
        return None
    d = [abs(fv[i + 1] - fv[i]) for i in range(n - 1)]
    if any(x <= 0 for x in d):
        return None
    cands = []
    m = len(detected)
    max_stride = max(1, (m - 1) // (n - 1))
    for stride in range(1, max_stride + 1):
        for start in range(0, m - (n - 1) * stride):
            sub = [detected[start + j * stride] for j in range(n)]
            pd = [abs(sub[j + 1] - sub[j]) for j in range(n - 1)]
            if min(pd) <= 0:
                continue
            ratios = [pd[j] / d[j] for j in range(n - 1)]
            mean = sum(ratios) / len(ratios)
            if mean <= 0:
                continue
            var = sum((r - mean) ** 2 for r in ratios) / len(ratios)
            cv = (var ** 0.5) / mean
            if cv < 0.06:
                spans = abs(sub[0] - detected[0]) <= 2 and abs(sub[-1] - detected[-1]) <= 2
                cands.append((0 if spans else 1, cv, start, stride, sub))
    if not cands:
        return None
    cands.sort(key=lambda t: (t[0], t[1], t[2]))
    return cands[0][4]


def build_calibration(axis_cfg, box, axis_letter, dark, W, H):
    l, t, r, b = box
    scale = axis_cfg["scale"] if axis_letter == "y" else "linear"
    vals = list(axis_cfg["ticks"])
    pix = list(axis_cfg["tick_pixels"]) if axis_cfg["tick_pixels"] else None
    method = "meta-pixels"
    if pix is None or len(pix) != len(vals) or len(vals) < 2:
        detected = detect_ticks(dark, W, H, box, axis_letter)
        if detected and len(detected) == len(vals) and len(vals) >= 2:
            pix = detected
            vals = sorted(vals) if axis_letter == "x" else sorted(vals, reverse=True)
            method = "detected-ticks"
        elif detected and len(vals) >= 2 and len(detected) > len(vals):
            ordered = sorted(vals) if axis_letter == "x" else sorted(vals, reverse=True)
            sub = _match_tick_subset(detected, ordered, scale)
            if sub is not None:
                pix = sub
                vals = ordered
                method = "detected-ticks-subset"
                warn(f"{axis_letter}: detected {len(detected)} marks, used value-spacing-matched subset of {len(vals)}")
            else:
                pix = None
        if pix is None:
            rng = axis_cfg["range"]
            if rng is not None:
                lo, hi = rng
                pix = [float(l), float(r)] if axis_letter == "x" else [float(b), float(t)]
                vals = [lo, hi]
                method = "range-to-box"
                warn(f"{axis_letter}: no usable tick marks; mapped axis range to plot-box edges (assumption)")
            elif len(vals) >= 2:
                pix = [float(l), float(r)] if axis_letter == "x" else [float(b), float(t)]
                method = "ticks-span-box"
                warn(f"{axis_letter}: no tick marks found; assumed first/last ticks sit on plot-box edges")
            else:
                raise ValueError(f"cannot calibrate {axis_letter} axis: need >=2 ticks with pixels, "
                                 f"detectable tick marks, or an axis range in meta.json")
    order = sorted(range(len(pix)), key=lambda i: pix[i], reverse=(axis_letter == "y"))
    pix_s = [pix[i] for i in order]
    val_s = [vals[i] for i in order]
    if scale == "log":
        if any(v <= 0 for v in val_s):
            raise ValueError("log axis tick values must be positive")
        a, b, resid = _fit_linear(pix_s, [math.log10(v) for v in val_s])
        to_value = lambda p: float(10 ** (a * p + b))
        to_pixel = lambda v: (math.log10(v) - b) / a
        fit = {"space": "log10", "a": a, "b": b, "max_resid_log10": resid}
    else:
        a, b, resid = _fit_linear(pix_s, val_s)
        to_value = lambda p: float(a * p + b)
        to_pixel = lambda v: (v - b) / a
        fit = {"space": scale, "a": a, "b": b, "max_resid_value": resid}
        if scale == "fraction":
            fit["definition"] = "value = height ratio in meta tick units"
    return {"to_value": to_value, "to_pixel": to_pixel, "method": method,
            "scale": scale, "ticks": vals, "tick_pixels": pix, "fit": fit}


# ----------------------------------------------------------------------------- series masks

def auto_colors(rgb, W, H, box, n_hint):
    l, t, r, b = box
    buckets = {}
    for y in range(t, b + 1):
        base = y * W
        for x in range(l, r + 1):
            i = (base + x) * 3
            rr, gg, bb = rgb[i], rgb[i + 1], rgb[i + 2]
            if max(rr, gg, bb) - min(rr, gg, bb) > SAT_THRESH and max(rr, gg, bb) > 60:
                acc = buckets.setdefault((rr // 32, gg // 32, bb // 32), [0, 0, 0, 0])
                acc[0] += rr
                acc[1] += gg
                acc[2] += bb
                acc[3] += 1
    centers = []
    for acc in sorted(buckets.values(), key=lambda a: -a[3]):
        c = (acc[0] / acc[3], acc[1] / acc[3], acc[2] / acc[3])
        if all(math.dist(c, e) > 60 for e in centers):
            centers.append(c)
        if len(centers) >= max(1, n_hint):
            break
    return [tuple(int(round(v)) for v in c) for c in centers]


def series_masks(rgb, W, H, box, series, tol):
    l, t, r, b = box
    cols = [s["color"] for s in series if s["color"] is not None]
    names = [s["name"] for s in series if s["color"] is not None]
    if not cols:
        return {}
    rw = r - l + 1
    out = {n: bytearray(rw * (b - t + 1)) for n in names}
    tol2 = tol * tol
    for y in range(t, b + 1):
        base = y * W
        obase = (y - t) * rw
        for x in range(l, r + 1):
            i = (base + x) * 3
            rr, gg, bb = rgb[i], rgb[i + 1], rgb[i + 2]
            bestd, bestk = None, -1
            for k, c in enumerate(cols):
                d = (rr - c[0]) ** 2 + (gg - c[1]) ** 2 + (bb - c[2]) ** 2
                if bestd is None or d < bestd:
                    bestd, bestk = d, k
            if bestd <= tol2:
                out[names[bestk]][obase + (x - l)] = 1
    return out


def clean_neutral_series_mask(mask, rw, rh):
    """Remove spines and repeated full-span gridlines from black/gray series masks."""
    out = bytearray(mask)
    for y in range(rh):
        for x in range(rw):
            if x <= 3 or x >= rw - 4 or y <= 3 or y >= rh - 4:
                out[y * rw + x] = 0
    rowhits = [sum(out[y * rw:(y + 1) * rw]) for y in range(rh)]
    colhits = [sum(out[y * rw + x] for y in range(rh)) for x in range(rw)]
    long_rows = [y for y, n in enumerate(rowhits) if n >= 0.8 * rw]
    long_cols = [x for x, n in enumerate(colhits) if n >= 0.8 * rh]
    if len(long_rows) >= 3:
        for y in long_rows:
            out[y * rw:(y + 1) * rw] = bytes(rw)
    if len(long_cols) >= 3:
        for y in range(rh):
            for x in long_cols:
                out[y * rw + x] = 0
    return out


def connected_components(mask, rw, rh):
    seen = bytearray(rw * rh)
    comps = []
    for seed in range(rw * rh):
        if not mask[seed] or seen[seed]:
            continue
        q = deque([seed])
        seen[seed] = 1
        pix = []
        while q:
            s = q.popleft()
            pix.append(s)
            y, x = divmod(s, rw)
            for dy in (-1, 0, 1):
                ny = y + dy
                if ny < 0 or ny >= rh:
                    continue
                for dx in (-1, 0, 1):
                    nx = x + dx
                    if nx < 0 or nx >= rw:
                        continue
                    ns = ny * rw + nx
                    if mask[ns] and not seen[ns]:
                        seen[ns] = 1
                        q.append(ns)
        comps.append(pix)
    return comps


def clean_series_mask(mask, rw, rh, box, style):
    l, t, r, b = box
    pw, ph = r - l, b - t
    total = sum(mask)
    if total == 0:
        return mask, 0
    comps = connected_components(mask, rw, rh)
    sizes = [len(c) for c in comps]
    big = max(sizes)
    keep = bytearray(rw * rh)
    removed = 0
    for comp, sz in zip(comps, sizes):
        xs = [s % rw for s in comp]
        ys = [s // rw for s in comp]
        w = max(xs) - min(xs) + 1
        h = max(ys) - min(ys) + 1
        legend_like = (h <= max(4, 0.02 * ph) and 0.025 * pw <= w <= 0.09 * pw
                       and w >= 3.5 * h and sz <= max(180, 0.05 * total))
        tiny = (sz < 0.01 * total and w < 0.03 * pw and h < 0.03 * ph and big >= 8 * sz)
        if legend_like or tiny:
            removed += sz
            continue
        for s in comp:
            keep[s] = 1
    return keep, removed


# ----------------------------------------------------------------------------- extraction

def _runs(vals, gap=2):
    if not vals:
        return []
    vals = sorted(vals)
    out, start, prev = [], vals[0], vals[0]
    for v in vals[1:]:
        if v - prev > gap:
            out.append((start, prev))
            start = v
        prev = v
    out.append((start, prev))
    return out


def estimate_line_width(mask, rw, rh):
    heights = []
    for x in range(rw):
        for a, b in _runs([y for y in range(rh) if mask[y * rw + x]]):
            heights.append(b - a + 1)
    if not heights:
        return 2.0
    heights.sort()
    return float(heights[len(heights) // 2])


def extract_line(mask, rw, rh, max_gap=TRACK_MAX_GAP, refine_markers=False):
    col_runs = {}
    for x in range(rw):
        rr = _runs([y for y in range(rh) if mask[y * rw + x]])
        if rr:
            col_runs[x] = [(0.5 * (a + b), b - a + 1) for a, b in rr]
    cols = sorted(col_runs)
    if not cols:
        return []
    points = []
    prev_y, gap, last_x, slope = None, 0, None, 0.0
    for c in range(cols[0], cols[-1] + 1):
        runs = col_runs.get(c)
        if runs:
            if prev_y is None:
                y, h = max(runs, key=lambda ch: ch[1])
            else:
                pred = prev_y + slope
                y, h = min(runs, key=lambda ch: abs(ch[0] - pred))
                if abs(y - pred) > 0.5 * rh and gap > 0:
                    y, h = min(runs, key=lambda ch: abs(ch[0] - prev_y))
            if prev_y is not None and last_x is not None and c - last_x <= 3:
                slope = 0.6 * slope + 0.4 * (y - prev_y) / max(1, c - last_x)
            points.append([float(c), float(y), float(h)])
            prev_y, last_x, gap = y, c, 0
        else:
            gap += 1
            if gap > max_gap:
                prev_y, slope, last_x = None, 0.0, None
    # marker-blob columns: interpolate from clean neighbours to avoid marker bias
    heights = sorted(p[2] for p in points)
    typ = heights[len(heights) // 2] if heights else 2.0
    clean_idx = [i for i, p in enumerate(points) if p[2] <= 2.5 * typ]
    refined_count = 0
    if clean_idx and refine_markers:
        for i, p in enumerate(points):
            if p[2] > 2.5 * typ:
                before = [j for j in clean_idx if j < i]
                after = [j for j in clean_idx if j > i]
                if before and after:
                    j0, j1 = before[-1], after[0]
                    x0, y0 = points[j0][0], points[j0][1]
                    x1, y1 = points[j1][0], points[j1][1]
                    p[1] = y0 + (y1 - y0) * (p[0] - x0) / max(1e-9, (x1 - x0))
                    refined_count += 1
    if refined_count:
        warn(f"line extraction: {refined_count} marker-occluded columns interpolated from neighbouring line centres")
    points = [(p[0], p[1]) for p in points]
    refined = []
    for i, (x, y) in enumerate(points):
        refined.append((x, y))
        if i + 1 < len(points):
            x2, y2 = points[i + 1]
            if abs(y2 - y) > 4 and abs(y2 - y) > 2.5 * max(1.0, abs(x2 - x)):
                for row in range(int(min(y, y2)) + 1, int(max(y, y2))):
                    vals = [xx for xx in range(rw) if mask[row * rw + xx]]
                    near = [0.5 * (a + b) for a, b in _runs(vals) if a <= x2 + 2 and b >= x - 2]
                    if near:
                        refined.append((float(min(near, key=lambda v: abs(v - x))), float(row)))
    refined.sort(key=lambda p: p[0])
    return refined


def decimate(points, cap=MAX_POINTS_PER_SERIES):
    if len(points) <= cap:
        return points
    step = (len(points) - 1) / (cap - 1)
    idx = sorted({int(round(i * step)) for i in range(cap)})
    return [points[i] for i in idx]


def extract_bars(mask, rw, rh, box, cal_y, expected_width=None):
    l, t, r, b = box
    try:
        base = cal_y["to_pixel"](0.0)
    except (ValueError, ZeroDivisionError):
        base = float(b)
    if cal_y["scale"] == "log" or not (t - 2 <= base <= b + 2):
        base = float(b)
    cands = []
    for comp in connected_components(mask, rw, rh):
        xs = [s % rw for s in comp]
        ys = [s // rw for s in comp]
        h = max(ys) - min(ys) + 1
        w = max(xs) - min(xs) + 1
        if h < max(4, 0.03 * (b - t)) or w < 2:
            continue
        fill = len(comp) / (h * w)
        x0, x1 = min(xs), max(xs)
        coltop, colheight = {}, {}
        for cx in range(x0, x1 + 1):
            rows = [ys[k] for k in range(len(comp)) if xs[k] == cx]
            if rows:
                coltop[cx] = min(rows)
                colheight[cx] = max(rows) - min(rows) + 1
        if fill < 0.55:
            if not colheight:
                continue
            hmax = max(colheight.values())
            body = sorted(cx for cx, hh in colheight.items() if hh >= 0.5 * hmax)
            if len(body) < 2:
                continue
            x0, x1 = body[0], body[-1]
            top = sorted(coltop[cx] for cx in body)[len(body) // 2]
            bottom = sorted(coltop[cx] + colheight[cx] - 1 for cx in body)[len(body) // 2]
        else:
            top = sorted(coltop.values())[len(coltop) // 2]
            bottom = max(ys)
        cands.append({"xc": 0.5 * (x0 + x1) + l, "top": float(top) + t,
                      "w": float(x1 - x0 + 1), "bot": float(bottom) + t,
                      "coltop": coltop, "x0": x0 + l, "x1": x1 + l})
    strict = [c for c in cands if abs(c["bot"] - base) <= 4]
    use = strict if strict else cands
    if cands and not strict:
        warn("bar baseline check found no bars touching value 0 / plot bottom; relaxed baseline rule")
    # split merged touching same-color bars via column-top steps
    widths = sorted(c["w"] for c in use)
    med = expected_width or (widths[len(widths) // 2] if widths else 0)
    bars = []
    for c in use:
        if med and c["w"] > 1.8 * med:
            k = int(round(c["w"] / med))
            if k >= 2 and abs(c["w"] - k * med) <= 0.15 * k * med:
                cols = sorted(c["coltop"])
                segs, start = [], cols[0]
                for a, bb in zip(cols, cols[1:]):
                    if bb - a > 1 or abs(c["coltop"][bb] - c["coltop"][a]) > 3:
                        segs.append((start, a))
                        start = bb
                segs.append((start, cols[-1]))
                segs = [s for s in segs if s[1] - s[0] + 1 >= max(2, 0.3 * med)]
                if len(segs) >= 2:
                    for s0, s1 in segs:
                        tops = [c["coltop"][cx] for cx in range(s0, s1 + 1) if cx in c["coltop"]]
                        bars.append((0.5 * (s0 + s1) + l, float(sorted(tops)[len(tops) // 2]) + t,
                                     float(s1 - s0 + 1)))
                    warn(f"bar component of width {c['w']:.0f}px split into {len(segs)} touching bars by column-top steps")
                    continue
                for j in range(k):
                    s0 = c["x0"] + j * c["w"] / k
                    s1 = c["x0"] + (j + 1) * c["w"] / k - 1
                    bars.append((0.5 * (s0 + s1), c["top"], c["w"] / k))
                warn(f"bar component of width {c['w']:.0f}px split evenly into {k} touching bars (flat top)")
                continue
        bars.append((c["xc"], c["top"], c["w"]))
    bars.sort(key=lambda bar: bar[0])
    return bars


# ----------------------------------------------------------------------------- formatting / SVG

def fmt_num(v):
    if not math.isfinite(v):
        return str(v)
    if abs(v) >= 1e5 or (0 < abs(v) < 1e-3):
        s = f"{v:.3e}"
        mant, exp = s.split("e")
        mant = mant.rstrip("0").rstrip(".")
        return f"{mant}e{int(exp):+d}"
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    return f"{v:.6g}"


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace('"', "&quot;"))


def legend_corner(masks, box, lw, lh):
    """Fallback: least-occluding in-frame corner."""
    l, t, r, b = box
    rw = r - l + 1
    corners = {"upper-right": (r - lw - 10, t + 10),
               "upper-left": (l + 10, t + 10),
               "lower-right": (r - lw - 10, b - lh - 10),
               "lower-left": (l + 10, b - lh - 10)}
    best, bestn = "upper-right", None
    for name, (cx, cy) in corners.items():
        x0, y0 = max(l, int(cx)) - l, max(t, int(cy)) - t
        x1, y1 = min(r, int(cx) + lw) - l, min(b, int(cy) + lh) - t
        if x1 <= x0 or y1 <= y0:
            continue
        n = 0
        for m in masks.values():
            for yy in range(y0, y1):
                n += sum(m[yy * rw + x0:yy * rw + x1])
        if bestn is None or n < bestn:
            best, bestn = name, n
    return best


def detect_original_legend_corner(rgb, dark, W, H, box, series, tol):
    """Infer legend placement from coloured swatches, including outside-frame legends."""
    l, t, r, b = box
    pw, ph = r - l + 1, b - t + 1
    tol2 = tol * tol
    candidates = []
    for s in series:
        col = s.get("color")
        if col is None:
            continue
        mask = bytearray(W * H)
        for i in range(W * H):
            d = ((rgb[i * 3] - col[0]) ** 2 + (rgb[i * 3 + 1] - col[1]) ** 2
                 + (rgb[i * 3 + 2] - col[2]) ** 2)
            if d <= tol2:
                mask[i] = 1
        for comp in connected_components(mask, W, H):
            if not (6 <= len(comp) <= 600):
                continue
            xs = [p % W for p in comp]
            ys = [p // W for p in comp]
            w = max(xs) - min(xs) + 1
            h = max(ys) - min(ys) + 1
            if w < 6 or w > 0.16 * pw or h > max(6, 0.06 * ph):
                continue
            is_bar = s.get("type") == "bar"
            if (is_bar and w < 1.2 * h) or (not is_bar and w < 3.0 * h):
                continue
            cx, cy = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys))
            tx0, tx1 = min(W, max(xs) + 3), min(W, max(xs) + max(12, int(0.16 * pw)))
            ty0, ty1 = max(0, min(ys) - 4), min(H, max(ys) + 5)
            text_score = 0
            for yy in range(ty0, ty1):
                text_score += sum(dark[yy * W + xx] for xx in range(tx0, tx1))
            region = None
            if cx > r + 3:
                region = "right"
            elif cx < l - 3:
                region = "left"
            elif cy > b + 3:
                region = "bottom"
            elif cy < t - 3:
                region = "top"
            candidates.append({"name": s["name"], "cx": cx, "cy": cy,
                               "w": w, "h": h, "region": region, "text_score": text_score})
    outside = [c for c in candidates if c["region"] and c["text_score"] >= 3]
    if outside:
        votes = {}
        for c in outside:
            votes.setdefault(c["region"], set()).add(c["name"])
        region = max(votes, key=lambda k: (len(votes[k]), -len(k)))
        chosen = [c for c in outside if c["region"] == region]
        cy = sorted(c["cy"] for c in chosen)[len(chosen) // 2]
        if region in ("left", "right"):
            return f"outside-{region}", "detected-outside"
        return f"outside-{region}", "detected-outside"
    inside = [c for c in candidates if not c["region"] and c["text_score"] >= 3]
    best = None
    for c in inside:
        names = {c["name"]}
        for other in inside:
            if other["name"] != c["name"] and abs(other["cx"] - c["cx"]) <= max(4, 0.3 * c["w"]):
                if abs(other["cy"] - c["cy"]) >= 5:
                    names.add(other["name"])
        score = (len(names), c["text_score"], -c["cy"])
        if best is None or score > best[0]:
            best = (score, c)
    if best and (best[0][0] >= 2 or len(series) == 1):
        c = best[1]
        vertical = "upper" if c["cy"] <= (t + b) / 2 else "lower"
        horizontal = "left" if c["cx"] <= (l + r) / 2 else "right"
        return f"{vertical}-{horizontal}", "detected-inside"
    return None, None


def legend_xy(corner, box, lw, lh, W, H):
    l, t, r, b = box
    positions = {
        "upper-right": (r - lw - 10, t + 10),
        "upper-left": (l + 10, t + 10),
        "lower-right": (r - lw - 10, b - lh - 10),
        "lower-left": (l + 10, b - lh - 10),
        "outside-right": (r + 10, t + 10),
        "outside-left": (l - lw - 10, t + 10),
        "outside-top": (l + 10, t - lh - 10),
        "outside-bottom": (l + 10, b + 10),
    }
    cx, cy = positions.get(corner, positions["upper-right"])
    return max(4, min(cx, W - lw - 4)), max(4, min(cy, H - lh - 4))


def build_svg(meta, box, cal_x, cal_y, series_data, W, H, corner="upper-right", frame_sides=None):
    l, t, r, b = box
    parts = []
    parts.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
                 f'viewBox="0 0 {W} {H}" '
                 f'font-family="DejaVu Sans, Arial, Noto Sans CJK SC, WenQuanYi Micro Hei, sans-serif">')
    parts.append('<desc>Editable vector redraw digitized from a raster chart image. '
                 'Values are estimates read from the image.</desc>')
    parts.append(f'<rect x="0" y="0" width="{W}" height="{H}" fill="#ffffff"/>')
    fs_tick = max(11, int(round(H * 0.024)))
    fs_label = max(13, int(round(H * 0.030)))
    fs_title = max(15, int(round(H * 0.036)))
    sides = frame_sides or {"left": True, "right": True, "top": True, "bottom": True}
    parts.append('<g id="axes" stroke="#000000" stroke-width="1.2" fill="none">')
    if sides.get("bottom"):
        parts.append(f'<line x1="{l}" y1="{b}" x2="{r}" y2="{b}"/>')
    if sides.get("left"):
        parts.append(f'<line x1="{l}" y1="{t}" x2="{l}" y2="{b}"/>')
    if sides.get("top"):
        parts.append(f'<line x1="{l}" y1="{t}" x2="{r}" y2="{t}"/>')
    if sides.get("right"):
        parts.append(f'<line x1="{r}" y1="{t}" x2="{r}" y2="{b}"/>')
    parts.append('</g>')
    parts.append(f'<g id="ticks" font-size="{fs_tick}" fill="#000000">')
    for v in (meta["x"]["ticks"] or meta["x"]["range"] or []):
        try:
            px = cal_x["to_pixel"](v)
        except (ValueError, ZeroDivisionError):
            continue
        if l - 1 <= px <= r + 1:
            parts.append(f'<line x1="{px:.2f}" y1="{b}" x2="{px:.2f}" y2="{b + 5}" stroke="#000000" stroke-width="1.2"/>')
            parts.append(f'<text x="{px:.2f}" y="{b + 5 + fs_tick}" text-anchor="middle">{esc(fmt_num(v))}</text>')
    for v in (meta["y"]["ticks"] or meta["y"]["range"] or []):
        try:
            py = cal_y["to_pixel"](v)
        except (ValueError, ZeroDivisionError):
            continue
        if t - 1 <= py <= b + 1:
            parts.append(f'<line x1="{l - 5}" y1="{py:.2f}" x2="{l}" y2="{py:.2f}" stroke="#000000" stroke-width="1.2"/>')
            parts.append(f'<text x="{l - 8}" y="{py:.2f}" text-anchor="end" dominant-baseline="middle">{esc(fmt_num(v))}</text>')
    parts.append('</g>')
    parts.append(f'<g id="axis-labels" font-size="{fs_label}" fill="#000000">')
    if meta["x"]["label"]:
        parts.append(f'<text x="{(l + r) / 2:.1f}" y="{min(H - 6, b + 5 + fs_tick + fs_label + 6)}" '
                     f'text-anchor="middle">{esc(meta["x"]["label"])}</text>')
    if meta["y"]["label"]:
        parts.append(f'<text x="{max(fs_label, l - 8 - fs_tick - 14)}" y="{(t + b) / 2:.1f}" '
                     f'text-anchor="middle" transform="rotate(-90 '
                     f'{max(fs_label, l - 8 - fs_tick - 14):.1f} {(t + b) / 2:.1f})">{esc(meta["y"]["label"])}</text>')
    parts.append('</g>')
    if meta.get("title"):
        parts.append(f'<text id="title" x="{W / 2:.1f}" y="{max(fs_title + 4, t - 10)}" '
                     f'text-anchor="middle" font-size="{fs_title}" fill="#000000">{esc(meta["title"])}</text>')
    for sd in series_data:
        s = sd["series"]
        col = color_hex(s["color"]) if s["color"] else "#1f77b4"
        sid = re.sub(r"[^A-Za-z0-9_-]", "_", s["name"])
        if s["type"] == "bar":
            parts.append(f'<g id="series-{sid}" data-series="{esc(s["name"])}" fill="{col}">')
            for bar in sd["bars"]:
                xc, top, wpx = bar["px"]
                x0 = xc - wpx / 2
                try:
                    y0px = cal_y["to_pixel"](0.0)
                except (ValueError, ZeroDivisionError):
                    y0px = float(b)
                if cal_y["scale"] == "log" or not (t <= y0px <= b):
                    y0px = float(b)
                y0px = min(max(y0px, t), b)
                topc = min(max(top, t), b)
                parts.append(f'<rect x="{x0:.2f}" y="{topc:.2f}" width="{wpx:.2f}" '
                             f'height="{max(0.0, y0px - topc):.2f}" fill="{col}" '
                             f'data-x="{fmt_num(bar["x"])}" data-y="{fmt_num(bar["y"])}"/>')
            parts.append('</g>')
        else:
            pts = sd["points_px"]
            if not pts:
                continue
            pstr = " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)
            dash = ' stroke-dasharray="7,5"' if "dash" in s["style"] else ""
            parts.append(f'<g id="series-{sid}" data-series="{esc(s["name"])}">')
            parts.append(f'<polyline points="{pstr}" fill="none" stroke="{col}" stroke-width="{sd.get("line_width", 2.0):.2f}" '
                         f'stroke-linejoin="round" stroke-linecap="round"{dash}/>')
            if s.get("marker"):
                step = max(1, len(pts) // 30)
                for x, y in pts[::step]:
                    parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="3" fill="{col}"/>')
            parts.append('</g>')
    named = [sd for sd in series_data if sd["series"]["name"]]
    if named:
        def disp_w(s):
            return sum(1.0 if ord(ch) > 0x2E80 else 0.62 for ch in s)
        lw = max(120, int(max(disp_w(sd["series"]["name"]) for sd in named) * fs_tick + 52))
        lh = len(named) * (fs_tick + 8) + 12
        cx, cy = legend_xy(corner, box, lw, lh, W, H)
        parts.append('<g id="legend" font-size="%d">' % fs_tick)
        parts.append(f'<rect x="{cx}" y="{cy}" width="{lw}" height="{lh}" fill="#ffffff" '
                     f'fill-opacity="0.85" stroke="#999999" stroke-width="0.8"/>')
        for i, sd in enumerate(named):
            s = sd["series"]
            col = color_hex(s["color"]) if s["color"] else "#1f77b4"
            yy = cy + 12 + i * (fs_tick + 8) + fs_tick * 0.35
            if s["type"] == "bar":
                parts.append(f'<rect x="{cx + 10}" y="{yy - fs_tick * 0.55:.1f}" width="18" height="{fs_tick * 0.8:.1f}" fill="{col}"/>')
            else:
                dash = ' stroke-dasharray="5,3"' if "dash" in s["style"] else ""
                parts.append(f'<line x1="{cx + 10}" y1="{yy - fs_tick * 0.2:.1f}" x2="{cx + 28}" y2="{yy - fs_tick * 0.2:.1f}" stroke="{col}" stroke-width="2"{dash}/>')
            parts.append(f'<text x="{cx + 36}" y="{yy:.1f}" fill="#000000">{esc(s["name"])}</text>')
        parts.append('</g>')
    parts.append('</svg>')
    return "\n".join(parts) + "\n"


# ----------------------------------------------------------------------------- previews (Pillow optional)

def save_overlay(rgb, W, H, box, cal_x, cal_y, series_data, path):
    from PIL import Image, ImageDraw
    im = Image.frombytes("RGB", (W, H), bytes(rgb))
    dr = ImageDraw.Draw(im)
    l, t, r, b = box
    dr.rectangle([l, t, r, b], outline=(255, 0, 0), width=2)
    for v in cal_x.get("ticks") or []:
        try:
            px = cal_x["to_pixel"](v)
            dr.line([(px, b), (px, b + 8)], fill=(0, 0, 255), width=2)
        except (ValueError, ZeroDivisionError):
            pass
    for v in cal_y.get("ticks") or []:
        try:
            py = cal_y["to_pixel"](v)
            dr.line([(l - 8, py), (l, py)], fill=(0, 0, 255), width=2)
        except (ValueError, ZeroDivisionError):
            pass
    for sd in series_data:
        if sd["series"]["type"] == "bar":
            for bar in sd["bars"]:
                xc, top, wpx = bar["px"]
                dr.rectangle([xc - wpx / 2, top, xc + wpx / 2, b], outline=(0, 200, 0), width=2)
        elif len(sd["points_px"]) >= 2:
            dr.line(sd["points_px"], fill=(0, 220, 0), width=1)
    im.save(path)


def _preview_font(size):
    from PIL import ImageFont
    candidates = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/wenquanyi/wqy-microhei/wqy-microhei.ttc",
        "C:\\Windows\\Fonts\\msyh.ttc",
        "C:\\Windows\\Fonts\\simhei.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for p in candidates:
        if os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size)
    except TypeError:
        return ImageFont.load_default()


def save_preview(meta, box, cal_x, cal_y, series_data, W, H, path, corner="upper-right", frame_sides=None):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (W, H), (255, 255, 255))
    dr = ImageDraw.Draw(im)
    l, t, r, b = box
    fs_tick = max(11, int(round(H * 0.024)))
    fs_label = max(13, int(round(H * 0.030)))
    f_tick, f_label = _preview_font(fs_tick), _preview_font(fs_label)
    sides = frame_sides or {"left": True, "right": True, "top": True, "bottom": True}
    if sides.get("bottom"):
        dr.line([(l, b), (r, b)], fill=(0, 0, 0), width=1)
    if sides.get("left"):
        dr.line([(l, t), (l, b)], fill=(0, 0, 0), width=1)
    if sides.get("top"):
        dr.line([(l, t), (r, t)], fill=(0, 0, 0), width=1)
    if sides.get("right"):
        dr.line([(r, t), (r, b)], fill=(0, 0, 0), width=1)
    for v in (meta["x"]["ticks"] or meta["x"]["range"] or []):
        try:
            px = cal_x["to_pixel"](v)
        except (ValueError, ZeroDivisionError):
            continue
        if l - 1 <= px <= r + 1:
            dr.line([(px, b), (px, b + 5)], fill=(0, 0, 0), width=1)
            txt = fmt_num(v)
            dr.text((px - dr.textlength(txt, font=f_tick) / 2, b + 7), txt, fill=(0, 0, 0), font=f_tick)
    for v in (meta["y"]["ticks"] or meta["y"]["range"] or []):
        try:
            py = cal_y["to_pixel"](v)
        except (ValueError, ZeroDivisionError):
            continue
        if t - 1 <= py <= b + 1:
            dr.line([(l - 5, py), (l, py)], fill=(0, 0, 0), width=1)
            txt = fmt_num(v)
            dr.text((l - 8 - dr.textlength(txt, font=f_tick), py - fs_tick / 2), txt, fill=(0, 0, 0), font=f_tick)
    if meta["x"]["label"]:
        txt = str(meta["x"]["label"])
        dr.text(((l + r) / 2 - dr.textlength(txt, font=f_label) / 2,
                 min(H - fs_label - 4, b + 7 + fs_tick + 4)), txt, fill=(0, 0, 0), font=f_label)
    if meta["y"]["label"]:
        txt = str(meta["y"]["label"])
        tmp = Image.new("RGB", (int(dr.textlength(txt, font=f_label)) + 4, fs_label + 6), (255, 255, 255))
        ImageDraw.Draw(tmp).text((2, 2), txt, fill=(0, 0, 0), font=f_label)
        tmp = tmp.rotate(90, expand=True)
        im.paste(tmp, (max(2, l - 8 - fs_tick - 14 - tmp.width // 2), int((t + b) / 2 - tmp.height / 2)))
    for sd in series_data:
        s = sd["series"]
        col = tuple(s["color"]) if s["color"] else (31, 119, 180)
        if s["type"] == "bar":
            for bar in sd["bars"]:
                xc, top, wpx = bar["px"]
                try:
                    y0 = cal_y["to_pixel"](0.0)
                except (ValueError, ZeroDivisionError):
                    y0 = float(b)
                if cal_y["scale"] == "log" or not (t <= y0 <= b):
                    y0 = float(b)
                dr.rectangle([xc - wpx / 2, top, xc + wpx / 2, min(max(y0, t), b)], fill=col)
        elif len(sd["points_px"]) >= 2:
            dr.line(sd["points_px"], fill=col, width=max(1, int(round(sd.get("line_width", 2.0)))))
    named = [sd for sd in series_data if sd["series"]["name"]]
    if named:
        def disp_w(s):
            return sum(1.0 if ord(ch) > 0x2E80 else 0.62 for ch in s)
        lw = max(120, int(max(disp_w(sd["series"]["name"]) for sd in named) * fs_tick + 52))
        lh = len(named) * (fs_tick + 8) + 12
        cx, cy = legend_xy(corner, box, lw, lh, W, H)
        dr.rectangle([cx, cy, cx + lw, cy + lh], fill=(255, 255, 255), outline=(153, 153, 153))
        for i, sd in enumerate(named):
            s = sd["series"]
            col = tuple(s["color"]) if s["color"] else (31, 119, 180)
            yy = cy + 12 + i * (fs_tick + 8)
            if s["type"] == "bar":
                dr.rectangle([cx + 10, yy, cx + 28, yy + fs_tick * 0.8], fill=col)
            else:
                dr.line([(cx + 10, yy + fs_tick * 0.4), (cx + 28, yy + fs_tick * 0.4)], fill=col, width=2)
            dr.text((cx + 36, yy), s["name"], fill=(0, 0, 0), font=f_tick)
    im.save(path)


def reprojection_stats(mask, rw, rh, points_region):
    if not points_region:
        return {"points": 0, "on_mask_fraction": None, "column_coverage": None}
    on = 0
    cols_hit = set()
    for x, y in points_region:
        xi, yi = int(round(x)), int(round(y))
        cols_hit.add(xi)
        ok = False
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                yy, xx = yi + dy, xi + dx
                if 0 <= yy < rh and 0 <= xx < rw and mask[yy * rw + xx]:
                    ok = True
                    break
            if ok:
                break
        on += ok
    data_cols = {x for x in range(rw) if any(mask[y * rw + x] for y in range(rh))}
    cov = len(cols_hit & data_cols) / max(1, len(data_cols))
    return {"points": len(points_region), "on_mask_fraction": round(on / len(points_region), 4),
            "column_coverage": round(cov, 4)}


# ----------------------------------------------------------------------------- result.json

def find_case_json(image_path, explicit_path=None):
    candidates = []
    if explicit_path:
        candidates.append(explicit_path)
    env_dir = os.environ.get("CASE_INPUT_DIR")
    for d in (env_dir, "/input", "/app/input", os.path.dirname(os.path.abspath(image_path)), os.getcwd()):
        if d:
            candidates.append(os.path.join(d, "case.json"))
    for p in candidates:
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError):
                pass
    return None


def find_case_id(image_path, case_json=None):
    cj = case_json if case_json is not None else find_case_json(image_path)
    if cj:
        cid = cj.get("case_id") or cj.get("id")
        if cid:
            return str(cid)
    return os.path.splitext(os.path.basename(image_path))[0]


# ----------------------------------------------------------------------------- pipeline

def run(image_path, meta_path, out_dir, opts):
    os.makedirs(out_dir, exist_ok=True)
    with open(meta_path, encoding="utf-8") as f:
        raw_meta = json.load(f)
    meta = normalize_meta(raw_meta)
    W, H, rgb, fmt = load_image(image_path)
    dark, colored = build_masks(rgb, W, H)
    neutral_only = (not any(colored)) and any(
        s.get("color") is not None and max(s["color"]) - min(s["color"]) <= 15 for s in meta["series"])
    box, box_method = detect_plot_box(dark, dark if neutral_only else colored,
                                      W, H, meta["plot_box"], neutral=neutral_only)
    l, t, r, b = box
    if not (0 <= l < r < W and 0 <= t < b < H):
        raise ValueError(f"invalid plot box {box} for image {W}x{H}")
    cal_x = build_calibration(meta["x"], box, "x", dark, W, H)
    cal_y = build_calibration(meta["y"], box, "y", dark, W, H)

    series = meta["series"]
    missing = [s for s in series if s["color"] is None]
    if missing:
        auto = auto_colors(rgb, W, H, box, len(series) or 3)
        for s in missing:
            if auto:
                s["color"] = auto.pop(0)
                warn(f"series '{s['name']}': color absent in meta; auto-detected {color_hex(s['color'])}")
    if not series:
        auto = auto_colors(rgb, W, H, box, 3)
        for i, c in enumerate(auto):
            series.append({"name": f"series_{i + 1}", "color": c,
                           "type": meta["chart_type"], "style": "solid", "marker": None})
        warn("no series declared in meta; auto-detected dominant colors")

    tol = opts.color_tol if opts.color_tol is not None else (
        COLOR_TOL_JPEG if fmt == "JPEG" else COLOR_TOL_PNG)
    masks = series_masks(rgb, W, H, box, series, tol)
    rw, rh = r - l + 1, b - t + 1

    if box_method == "axes+data":
        changed = False
        nl, nt, nr, nb = box
        if meta["x"]["range"]:
            try:
                nl = int(round(cal_x["to_pixel"](meta["x"]["range"][0])))
                nr = int(round(cal_x["to_pixel"](meta["x"]["range"][1])))
                changed = True
            except (ValueError, ZeroDivisionError):
                pass
        if meta["y"]["range"]:
            try:
                nb = int(round(cal_y["to_pixel"](meta["y"]["range"][0])))
                nt = int(round(cal_y["to_pixel"](meta["y"]["range"][1])))
                changed = True
            except (ValueError, ZeroDivisionError):
                pass
        if changed:
            nl, nt = max(0, nl), max(0, nt)
            nr, nb = min(W - 1, nr), min(H - 1, nb)
            if nl < nr and nt < nb:
                box = [nl, nt, nr, nb]
                l, t, r, b = box
                cal_x = build_calibration(meta["x"], box, "x", dark, W, H)
                cal_y = build_calibration(meta["y"], box, "y", dark, W, H)
                masks = series_masks(rgb, W, H, box, series, tol)
                rw, rh = r - l + 1, b - t + 1
                box_method = "axes+range"

    series_data = []
    rows = []
    for s in series:
        m = masks.get(s["name"])
        if m is not None and s["color"] is not None and max(s["color"]) - min(s["color"]) <= 15:
            m = clean_neutral_series_mask(m, rw, rh)
            masks[s["name"]] = m
        if m is None or not any(m):
            warn(f"series '{s['name']}': no pixels matched color {color_hex(s['color']) if s['color'] else '?'} "
                 f"(tolerance {tol}); series missing from recovery")
            series_data.append({"series": s, "points_px": [], "bars": [], "n_pixels": 0})
            continue
        stype = s["type"] if s["type"] in ("line", "bar") else meta["chart_type"]
        if stype == "bar":
            expected_w = (r - l) / len(meta["categories"]) if meta.get("categories") else None
            bars_px = extract_bars(m, rw, rh, box, cal_y, expected_w)
            bars = []
            for xc, top, wpx in bars_px:
                xv = cal_x["to_value"](xc)
                yv = cal_y["to_value"](top)
                bars.append({"x": xv, "y": yv, "px": (xc, top, wpx)})
                rows.append((s["name"], xv, yv))
            series_data.append({"series": s, "points_px": [], "bars": bars, "n_pixels": sum(m)})
            if not bars:
                warn(f"series '{s['name']}': colored pixels present but no bar-shaped components found")
        else:
            m_clean, removed = clean_series_mask(m, rw, rh, box, s["style"])
            if removed:
                warn(f"series '{s['name']}': removed {removed} px of legend-like/isolated blobs before extraction")
            pts = decimate(extract_line(m_clean, rw, rh, refine_markers=bool(s.get("marker"))))
            line_width = estimate_line_width(m_clean, rw, rh)
            pts_full = [(x + l, y + t) for x, y in pts]
            data = [(cal_x["to_value"](x), cal_y["to_value"](y)) for x, y in pts_full]
            for xv, yv in data:
                rows.append((s["name"], xv, yv))
            series_data.append({"series": s, "points_px": pts_full, "bars": [],
                                "n_pixels": sum(m), "data": data, "line_width": line_width})
    if not rows:
        raise ValueError("no data recovered for any series; check meta colors, plot box and chart type")

    csv_path = os.path.join(out_dir, "data.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        wcsv = csv.writer(f)
        wcsv.writerow(["series", "x", "y"])
        for name, xv, yv in rows:
            wcsv.writerow([name, fmt_num(xv), fmt_num(yv)])

    named = [sd for sd in series_data if sd["series"]["name"] and sd["n_pixels"]]
    fs_tick = max(11, int(round(H * 0.024)))
    lw = max(120, int(max(sum(1.0 if ord(ch) > 0x2E80 else 0.62 for ch in sd["series"]["name"])
                        for sd in named) * fs_tick + 52)) if named else 140
    lh = len(named) * (fs_tick + 8) + 12
    detected_corner, legend_source = detect_original_legend_corner(rgb, dark, W, H, box, series, tol)
    corner = detected_corner or (legend_corner(masks, box, lw, lh) if named else "upper-right")
    if not detected_corner:
        legend_source = "least-occupied-fallback" if named else "no-series"
    frame_sides = detect_frame_sides(dark, W, H, box)
    svg_path = os.path.join(out_dir, "figure.svg")
    with open(svg_path, "w", encoding="utf-8") as f:
        f.write(build_svg(meta, box, cal_x, cal_y, series_data, W, H, corner, frame_sides))

    diag = {
        "version": VERSION,
        "image": {"path": os.path.abspath(image_path), "width": W, "height": H, "format": fmt},
        "plot_box": {"left": l, "top": t, "right": r, "bottom": b, "method": box_method},
        "calibration": {
            "x": {k: cal_x[k] for k in ("method", "scale", "ticks", "tick_pixels", "fit")},
            "y": {k: cal_y[k] for k in ("method", "scale", "ticks", "tick_pixels", "fit")},
        },
        "color_tolerance": tol,
        "legend_corner": corner,
        "legend_position_source": legend_source,
        "frame_sides": frame_sides,
        "series": [],
    }
    for sd in series_data:
        s = sd["series"]
        entry = {"name": s["name"], "color": color_hex(s["color"]) if s["color"] else None,
                 "type": s["type"], "matched_pixels": sd["n_pixels"]}
        m = masks.get(s["name"])
        if s["type"] == "bar":
            entry["bars_found"] = len(sd["bars"])
            if m is not None and sd["bars"]:
                entry["reprojection"] = reprojection_stats(
                    m, rw, rh, [(bar["px"][0] - l, bar["px"][1] - t) for bar in sd["bars"]])
        else:
            entry["points"] = len(sd["points_px"])
            entry["line_width_px"] = sd.get("line_width")
            if m is not None:
                entry["reprojection"] = reprojection_stats(
                    m, rw, rh, [(x - l, y - t) for x, y in sd["points_px"]])
        diag["series"].append(entry)
    diag_path = os.path.join(out_dir, "diagnostics.json")
    with open(diag_path, "w", encoding="utf-8") as f:
        json.dump(diag, f, ensure_ascii=False, indent=2)

    overlay_path = os.path.join(out_dir, "overlay.png")
    preview_path = os.path.join(out_dir, "figure_preview.png")
    try:
        import PIL  # noqa: F401
        have_pil = True
    except ImportError:
        have_pil = False
        warn("Pillow unavailable: overlay.png / figure_preview.png skipped (core outputs unaffected)")
    if have_pil:
        try:
            save_overlay(rgb, W, H, box, cal_x, cal_y, series_data, overlay_path)
        except Exception as e:  # noqa: BLE001
            warn(f"overlay rendering failed: {e}")
            overlay_path = None
        try:
            save_preview(meta, box, cal_x, cal_y, series_data, W, H, preview_path, corner, frame_sides)
        except Exception as e:  # noqa: BLE001
            warn(f"figure preview rendering failed: {e}")
            preview_path = None
    else:
        overlay_path = None
        preview_path = None

    status = "success"
    missing_data = []
    for sd in series_data:
        has_data = bool(sd["bars"]) if sd["series"]["type"] == "bar" else bool(sd["points_px"])
        if not has_data:
            missing_data.append(sd["series"]["name"])
    if missing_data:
        status = "partial"
    case_json = find_case_json(image_path, getattr(opts, "case", None)) or {}
    case_id = find_case_id(image_path, case_json)
    result_path = os.path.join(out_dir, "result.json")
    status_reason = ("all declared series recovered" if status == "success"
                     else f"series with no recovered data: {', '.join(missing_data)}")
    result = {
        "case_id": case_id,
        "deliverables": {
            "data": os.path.abspath(csv_path),
            "figure": os.path.abspath(svg_path),
            "result": os.path.abspath(result_path),
            "diagnostics": os.path.abspath(diag_path),
        },
        "artifacts": [
            {"path": "data.csv", "role": "data"},
            {"path": "figure.svg", "role": "figure"},
            {"path": "result.json", "role": "result"},
            {"path": "diagnostics.json", "role": "diagnostics"},
        ],
        "data_csv": "data.csv",
        "figure_svg": "figure.svg",
        "result_json": "result.json",
        "status": status,
        "status_reason": status_reason,
        "summary": status_reason,
        "row_count": len(rows),
        "series": [sd["series"]["name"] for sd in series_data],
        "sources": [
            {"path": os.path.abspath(image_path), "role": "chart-image"},
            {"path": os.path.abspath(meta_path), "role": "axis-and-series-metadata"},
        ],
        "main_result": {
            "chart_type": meta["chart_type"],
            "series_count": len(series_data),
            "row_count": len(rows),
            "x_calibration": cal_x["method"],
            "y_calibration": cal_y["method"],
            "y_scale": cal_y["scale"],
        },
        "runtime": {"skill_version": VERSION, "python": platform.python_version(),
                    "decoder": "pure-stdlib", "pillow_previews": have_pil},
        "uncertainty": [
            {"kind": "estimation", "description":
             "Recovered values are visual estimates digitized from the raster image; "
             "they are not the original measurement records."},
        ] + [{"kind": "warning", "description": w} for w in warnings],
        "changes": [{"kind": "digitize_run", "script": "digitize.py", "version": VERSION,
                     "image": os.path.basename(image_path), "rows": len(rows)}],
        "artifact_errors": [],
        "pending_fields": [],
    }
    if overlay_path:
        result["deliverables"]["overlay"] = os.path.abspath(overlay_path)
    if preview_path:
        result["deliverables"]["figure_preview"] = os.path.abspath(preview_path)
        result["artifacts"].append({"path": "figure_preview.png", "role": "preview"})
    result, contract_issues = result_contract.apply_result_contract(result, case_json, out_dir)
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    for issue in result_contract.validate_result_contract(result, case_json, out_dir):
        if issue not in contract_issues:
            contract_issues.append(issue)
    if contract_issues:
        if "status" in result:
            result["status"] = "partial"
        if "status_reason" in result:
            result["status_reason"] = "; ".join(contract_issues)
        if "artifact_errors" in result:
            result["artifact_errors"] = contract_issues
        with open(result_path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps({"status": result.get("status", status), "rows": len(rows),
                      "series": [sd["series"]["name"] for sd in series_data],
                      "warnings": warnings, "contract_errors": contract_issues,
                      "out_dir": os.path.abspath(out_dir)},
                     ensure_ascii=False))
    return 1 if contract_issues else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Digitize a line/bar chart image into data.csv + editable figure.svg (pure stdlib core).")
    ap.add_argument("pos", nargs="+", help="<image> <meta.json> <output_dir>  OR  <image> <output_dir>")
    ap.add_argument("--color-tol", type=float, default=None)
    ap.add_argument("--plot-box", type=str, default=None, help="left,top,right,bottom (pixels)")
    ap.add_argument("--case", default=None, help="explicit case.json; otherwise CASE_INPUT_DIR, /input, /app/input, image dir and cwd are searched")
    opts, _ = ap.parse_known_args(argv)
    pos = opts.pos
    if len(pos) == 3:
        image_path, meta_path, out_dir = pos
    elif len(pos) == 2:
        image_path, out_dir = pos
        meta_path = discover_meta(image_path, out_dir)
        if meta_path is None:
            print("error: meta.json not found next to image, in cwd, or in output dir; "
                  "pass it explicitly: digitize.py <image> <meta.json> <output_dir>", file=sys.stderr)
            return 1
    else:
        print("error: expected <image> <meta.json> <output_dir> or <image> <output_dir>", file=sys.stderr)
        return 1
    if not os.path.isfile(image_path):
        print(f"error: image not found: {image_path}", file=sys.stderr)
        return 1
    if not os.path.isfile(meta_path):
        print(f"error: meta.json not found: {meta_path}", file=sys.stderr)
        return 1
    if opts.plot_box:
        try:
            vals = [float(v) for v in opts.plot_box.split(",")]
            assert len(vals) == 4
        except (ValueError, AssertionError):
            print("error: --plot-box must be four numbers: left,top,right,bottom", file=sys.stderr)
            return 1
    try:
        with open(meta_path, encoding="utf-8") as f:
            raw = json.load(f)
        if opts.plot_box:
            raw["plot_box"] = [float(v) for v in opts.plot_box.split(",")]
            meta_path_use = os.path.join(out_dir, "_meta_overridden.json")
            os.makedirs(out_dir, exist_ok=True)
            with open(meta_path_use, "w", encoding="utf-8") as f:
                json.dump(raw, f, ensure_ascii=False, indent=2)
        else:
            meta_path_use = meta_path
        return run(image_path, meta_path_use, out_dir, opts)
    except Exception as e:  # noqa: BLE001
        print(f"error: {type(e).__name__}: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())