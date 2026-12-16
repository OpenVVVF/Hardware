#!/usr/bin/env python3
"""Generate OpenVVVF brand wordmark silkscreen footprints (.kicad_mod).

Reuses the official brand geometry from
``openvvvf_brand/openvvvf_wordmark_gen.py`` (Saira 900 Italic + extra lean +
the signature underline bars) so the silkscreen matches the docs-site logo
exactly, then traces the raster mask into filled polygons.

Letter counters (the holes in O / p / e / n) are handled with the standard
"slit" trick — the hole is spliced into its outer contour through a zero-width
cut, which is what KiCad's own bitmap-to-component converter does.

    python3 PartsLib/gen_openvvvf_logo.py

Output: PartsLib/InverterCom.pretty/Logo_OpenVVVF_<H>mm.kicad_mod
(mirrored to PartsLib/Lib/), where <H> is the total logo height in mm
(letters + underline bars).
"""

import sys
import uuid
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "openvvvf_brand"))

from PIL import Image, ImageDraw  # noqa: E402
from openvvvf_wordmark_gen import (  # noqa: E402
    BAR_HEIGHT_FRAC, GAP_PAD_FRAC, TOTAL_SLANT, build_mask,
)

# Total logo heights (letters + bars) in mm.
HEIGHTS_MM = [5, 7.5, 10, 12.5, 15, 20, 25, 30]
PX = 400                 # font size in the raster mask; higher = finer trace
RDP_EPS_PX = 0.35        # Douglas-Peucker tolerance in mask pixels, applied
                         # per-ring BEFORE hole splicing (so the slit survives)
OUT_DIRS = [HERE / "InverterCom.pretty", HERE / "Lib"]


# ---------------------------------------------------------------- mask

def compose_mask(px: int = PX):
    """Return (boolean mask, width_px, height_px) covering letters + bars."""
    a, g = build_mask(px=px)
    H, W = a.shape

    drop = g["p_bottom"] - g["baseline"]
    bar_h = int(drop * BAR_HEIGHT_FRAC)
    pad = int(GAP_PAD_FRAC * W)
    x_l0 = g["sO"] * g["p_bottom"] + g["iO"]
    x_l1 = g["st_l"] - pad
    x_r0 = g["st_r"] + pad
    x_r1 = g["x_max"] - TOTAL_SLANT * (g["p_bottom"] - g["y_at"])
    slant = TOTAL_SLANT * bar_h

    y_bot = g["p_bottom"] + 1
    y_top = y_bot - bar_h
    w = int(max(W, x_r1 + slant) + 2)
    canvas = Image.new("L", (w, y_bot + 2), 0)
    d = ImageDraw.Draw(canvas)
    for xa, xb in ((x_l0, x_l1), (x_r0, x_r1)):
        d.polygon([(xa + slant, y_top), (xb + slant, y_top),
                   (xb, y_bot), (xa, y_bot)], fill=255)
    # stamp the letters on top (they share pixels with the left bar)
    letter_img = Image.fromarray((a * 255).astype("uint8"))
    canvas.paste(letter_img, (0, 0), letter_img)

    m = np.array(canvas) > 127
    ys, xs = np.where(m)
    m = m[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    return m, m.shape[1], m.shape[0]


# ------------------------------------------------------------- tracing

def _contours(mask: np.ndarray):
    """Closed contours of the mask as float (N,2) arrays in (x, y) = (col, row)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots()
    cs = ax.contour(mask.astype(float), levels=[0.5])
    segs = list(cs.allsegs[0])
    plt.close(fig)
    out = []
    for s in segs:
        if len(s) >= 4:
            out.append(np.asarray(s, dtype=float))
    return out


def _signed_area(r: np.ndarray) -> float:
    x, y = r[:, 0], r[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _point_in_ring(p, r: np.ndarray) -> bool:
    x, y = float(p[0]), float(p[1])
    inside = False
    n = len(r)
    j = n - 1
    for i in range(n):
        xi, yi = r[i]
        xj, yj = r[j]
        if (yi > y) != (yj > y):
            xint = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < xint:
                inside = not inside
        j = i
    return inside


def _nest(contours):
    """Split contours into (outer, [holes]) groups by containment."""
    areas = [abs(_signed_area(c)) for c in contours]
    order = np.argsort(areas)[::-1]  # largest first
    groups = []
    for idx in order:
        c = contours[idx]
        pt = c[0]
        parent = None
        for gi, (outer, holes) in enumerate(groups):
            if _point_in_ring(pt, outer):
                parent = gi
                break
        if parent is None:
            groups.append((c, []))
        else:
            groups[parent][1].append(c)
    return groups


def trace_pieces(mask: np.ndarray):
    """Return hole-free closed contours for the mask.

    Tracing the whole logo gives rings with holes, and any hole bridge (keyhole
    slit) fills as a visible cut in KiCad.  Instead the mask is sliced with a
    vertical line through every hole, so each band traces to plain hole-free
    rings that any renderer fills correctly.
    """
    groups = _nest(_contours(mask))
    holes = [hs[0] for _, hs in groups for _ in hs]
    if not holes:
        return [c for c in (_simplify_ring(o, RDP_EPS_PX) for o, _ in groups)]

    cuts = sorted({int(round(h[:, 0].mean())) for h in holes})
    edges = [0] + [c for c in cuts if 0 < c < mask.shape[1]] + [mask.shape[1]]
    pieces = []
    for lo, hi in zip(edges, edges[1:]):
        band = np.zeros_like(mask)
        band[:, lo:hi] = mask[:, lo:hi]
        if not band.any():
            continue
        for ring in _contours(band):
            if len(ring) >= 4:
                pieces.append(_simplify_ring(ring, RDP_EPS_PX))
    return pieces


# ------------------------------------------------------------ simplify

def _rdp(pts: np.ndarray, eps: float) -> np.ndarray:
    if len(pts) < 3:
        return pts
    keep = np.zeros(len(pts), dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        p0, p1 = pts[a], pts[b]
        seg = p1 - p0
        L = float(np.hypot(*seg))
        if L < 1e-12:
            dist = np.hypot(*(pts[a + 1:b] - p0).T)
        else:
            n = np.array([-seg[1], seg[0]]) / L
            dist = np.abs((pts[a + 1:b] - p0) @ n)
        k = int(np.argmax(dist)) + a + 1
        if dist[k - a - 1] > eps:
            keep[k] = True
            stack.append((a, k))
            stack.append((k, b))
    return pts[keep]


def _simplify_ring(r: np.ndarray, eps: float) -> np.ndarray:
    closed = np.allclose(r[0], r[-1])
    ring = r[:-1] if closed else r
    out = _rdp(np.vstack([ring, ring[:1]]), eps)
    return out


# --------------------------------------------------------------- emit

def _fmt(v: float) -> str:
    s = f"{v:.5f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def write_kicad_mod(name: str, polys, descr: str, out_dir: Path) -> Path:
    L = []
    L.append(f'(footprint "{name}"')
    L.append("\t(version 20241229)")
    L.append('\t(generator "gen_openvvvf_logo")')
    L.append('\t(generator_version "9.0")')
    L.append('\t(layer "F.Cu")')
    L.append(f'\t(descr "{descr}")')
    L.append('\t(tags "logo silkscreen openvvvf")')
    for prop, val in (("Reference", "G***"), ("Value", "LOGO")):
        L += [f'\t(property "{prop}" "{val}"', "\t\t(at 0 0 0)",
              '\t\t(layer "F.SilkS")', "\t\t(hide yes)",
              f'\t\t(uuid "{uuid.uuid4()}")', "\t\t(effects", "\t\t\t(font",
              "\t\t\t\t(size 1.5 1.5)", "\t\t\t\t(thickness 0.3)",
              "\t\t\t)", "\t\t)", "\t)"]
    L.append('\t(attr board_only exclude_from_pos_files exclude_from_bom)')
    for poly in polys:
        L += ["\t(fp_poly", "\t\t(pts"]
        for i in range(0, len(poly), 5):
            seg = " ".join(f"(xy {_fmt(x)} {_fmt(y)})" for x, y in poly[i:i + 5])
            L.append(f"\t\t\t{seg}")
        L += ["\t\t)", "\t\t(stroke", "\t\t\t(width 0)", "\t\t\t(type solid)",
              "\t\t)", "\t\t(fill yes)", '\t\t(layer "F.SilkS")',
              f'\t\t(uuid "{uuid.uuid4()}")', "\t)"]
    L.append(")")
    out_dir.mkdir(parents=True, exist_ok=True)
    p = out_dir / f"{name}.kicad_mod"
    p.write_text("\n".join(L) + "\n", encoding="utf-8")
    return p


def main():
    mask, w_px, h_px = compose_mask()
    merged = trace_pieces(mask)
    print(f"mask {w_px}x{h_px}px -> {len(merged)} hole-free pieces")

    for h_mm in HEIGHTS_MM:
        s = h_mm / h_px
        cx, cy = w_px / 2.0, h_px / 2.0
        polys = []
        for ring in merged:
            pts = [((x - cx) * s, (y - cy) * s) for x, y in ring]
            if len(pts) >= 3:
                polys.append(pts)
        w_mm = w_px * s
        name = f"Logo_OpenVVVF_{h_mm:g}mm"
        descr = (f"OpenVVVF brand wordmark (Saira 900 Italic + bars), "
                 f"{h_mm:g} mm tall x {w_mm:.1f} mm wide, silkscreen fill")
        for d in OUT_DIRS:
            write_kicad_mod(name, polys, descr, d)
        npts = sum(len(p) for p in polys)
        print(f"  {name}: {len(polys)} polys, {npts} pts, {w_mm:.1f} mm wide")


if __name__ == "__main__":
    main()
