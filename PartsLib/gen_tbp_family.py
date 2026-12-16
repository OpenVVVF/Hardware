#!/usr/bin/env python3
"""Generate the Same Sky TBP pluggable terminal block family.

Produces parametrically:
  * KiCad symbols   -> PartsLib/InverterCom.kicad_sym   (append/merge, never clobbers)
  * KiCad footprints -> PartsLib/InverterCom.pretty/<NAME>.kicad_mod
  * 3D models        -> PartsLib/3D/<part>.stp
  * BOM database seed rows -> stdout JSON (merged separately by the BOM tooling)

Geometry conventions were decoded from the vendor CAD packs in PartsLib/Lib/
(SamacSys/Ultra-Librarian style) plus the existing InverterCom footprints:
  * pads on the X axis at `pitch`, pad 1 at (0, 0), pad 1 rectangular
  * body outline x = [-margin, (N-1)*pitch + margin], y = body_y (see VARIANTS)
  * courtyard = body expanded 1.0 mm, drawn on Dwgs.User (project convention)
  * model path "./PartsLib/3D/<part>.stp"

Real STEP models (already in PartsLib/3D) are never overwritten. Parts that
have a real model get a per-part (offset, rotate) placement measured from the
model frame; everything else gets a synthetic body+pins solid built in the
KiCad model frame (identity placement).

Usage:  python3 PartsLib/gen_tbp_family.py [--dry-run] [--poles 2,4,...]
"""

import argparse
import json
import re
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PARTSLIB = ROOT / "PartsLib"
SYM_PATH = PARTSLIB / "InverterCom.kicad_sym"
FP_DIR = PARTSLIB / "InverterCom.pretty"
MODEL_DIR = PARTSLIB / "3D"
VENDOR_DIR = PARTSLIB / "Lib"

NS = uuid.UUID("6b1f0c1e-4a6d-5f3b-9c2e-0a1b2c3d4e5f")


def _uid(*parts) -> str:
    return str(uuid.uuid5(NS, "|".join(str(p) for p in parts)))


# ---------------------------------------------------------------------------
# Family definition
# ---------------------------------------------------------------------------

def body_x(n, pitch, margin):
    return -margin, (n - 1) * pitch + margin


VARIANTS = {
    # family: pitch, kind, orientation word in description, body end margin,
    # body y range in footprint coords (pads at y=0), body height, pad size, drill
    "TBP01R1-508": dict(pitch=5.08, kind="Receptacle", orient="Horizontal",
                       margin=3.34, body_y=(-10.0, 2.0), height=8.9,
                       pad=2.55, drill=1.7),
    "TBP01R2-508": dict(pitch=5.08, kind="Receptacle", orient="Vertical",
                       margin=3.34, body_y=(-4.6, 3.9), height=12.0,
                       pad=2.55, drill=1.7),
    "TBP01R2W-508": dict(pitch=5.08, kind="Receptacle", orient="Vertical",
                        margin=7.62, body_y=(-4.6, 3.9), height=12.4,
                        pad=2.55, drill=1.7),
    "TBP01P1W-508": dict(pitch=5.08, kind="Plug", orient="Vertical",
                        margin=7.62, body_y=(-9.0, 9.0), height=15.0,
                        pad=2.55, drill=1.7),
    "TBP02R1-381": dict(pitch=3.81, kind="Receptacle", orient="Horizontal",
                       margin=2.3, body_y=(-8.0, 1.2), height=7.2,
                       pad=2.1, drill=1.4),
    "TBP02R2W-381": dict(pitch=3.81, kind="Receptacle", orient="Vertical",
                        margin=7.1, body_y=(-4.2, 3.0), height=9.2,
                        pad=2.1, drill=1.4),
    "TBP02P1W-381": dict(pitch=3.81, kind="Plug", orient="Vertical",
                        margin=7.1, body_y=(-6.75, 6.75), height=11.5,
                        pad=2.1, drill=1.4),
}

# Plug counterpart of each receptacle family (same pitch + pole count).
MATE_OF = {
    "TBP01R1-508": "TBP01P1W-508",
    "TBP01R2-508": "TBP01P1W-508",
    "TBP01R2W-508": "TBP01P1W-508",
    "TBP02R1-381": "TBP02P1W-381",
    "TBP02R2W-381": "TBP02P1W-381",
}

# Placement for footprints that reference a real vendor STEP model but have no
# hand-tuned entry in InverterCom.pretty yet. Values derived by measuring the
# model frames with FreeCAD (pin positions / body extents) — see commit notes.
# Format: part -> (offset_xyz, rotate_xyz)
REAL_MODEL_XFORM = {
    # SHDR-style models are already in the KiCad model frame (pins at z=0 plane).
    "TBP01R1-508-08BE": ((0, 0, 0), (0, 0, 0)),
    "TBP02R1-381-06BE": ((0, 0, 0), (0, 0, 0)),
    # SamacSys-style models: length along Z, up along X, pins 3.9 below body top.
    "TBP01R2-508-04BE": ((0, -3.9, 20.9), (0, -90, 0)),
    "TBP01R2W-508-02BE": ((0, -3.9, 21.0), (0, -90, 0)),
    "TBP01R2W-508-06BE": ((0, -3.9, 21.0), (0, -90, 0)),
    "TBP02R2W-381-08BE": ((19.05, 6.5, -12.5), (0, 0, 180)),
    # Plug body model (no protruding pins in the vendor solid): length along Z.
    "TBP01P1W-508-06BE": ((0, -8.5, 0), (90, 180, 90)),
}

# 3D model frame used by synthetic solids: x = pad row, y = -footprint y,
# z up with z=0 at the board top surface. Identity placement.
SYNTH_XFORM = ((0, 0, 0), (0, 0, 0))


def part_name(family, poles):
    return f"{family}-{poles:02d}BE"


def fp_name(part):
    return part.replace("-", "")


def mouser_pn(part):
    """490-<part with the dash before the pole count stripped>."""
    return "490-" + re.sub(r"-(\d{2}BE)$", r"\1", part)


def description(family, poles):
    v = VARIANTS[family]
    pitch = f"{v['pitch']:.2f}".rstrip("0").rstrip(".") if v["pitch"] != 5.08 else "5.08"
    if v["pitch"] == 5.08:
        pitch = "5.08"
    else:
        pitch = "3.81"
    return (f"{family} Series - 2~24 Poles, Pluggable, {v['kind']}, "
            f"{v['orient']}, {pitch} Pitch, Terminal Block Connector")


def datasheet_url(family):
    return f"https://www.sameskydevices.com/product/resource/{family.lower()}.pdf"


# ---------------------------------------------------------------------------
# Symbol generation
# ---------------------------------------------------------------------------

def symbol_block(part, family, poles):
    v = VARIANTS[family]
    fp = fp_name(part)
    rect_bottom = -(poles - 1) * 2.54 - 2.54
    pins = []
    for i in range(1, poles + 1):
        y = -(i - 1) * 2.54
        pins.append(f"""\t\t\t(pin passive line
\t\t\t\t(at 0 {y:g} 0)
\t\t\t\t(length 5.08)
\t\t\t\t(name "{i}"
\t\t\t\t\t(effects
\t\t\t\t\t\t(font
\t\t\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t\t\t)
\t\t\t\t\t)
\t\t\t\t)
\t\t\t\t(number "{i}"
\t\t\t\t\t(effects
\t\t\t\t\t\t(font
\t\t\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t\t\t)
\t\t\t\t\t)
\t\t\t\t)
\t\t\t)""")
    pin_txt = "\n".join(pins)

    def prop(name, value, at, hide=True, justify=None):
        j = f"\n\t\t\t\t(justify {justify})" if justify else ""
        h = "\n\t\t\t\t(hide yes)" if hide else ""
        return f"""\t\t(property "{name}" "{value}"
\t\t\t(at {at[0]:g} {at[1]:g} 0)
\t\t\t(show_name no)
\t\t\t(do_not_autoplace no){h}
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t){j}
\t\t\t)
\t\t)"""

    props = "\n".join([
        prop("Reference", "J", (16.51, 7.62), hide=False, justify="left top"),
        prop("Value", part, (16.51, 5.08), hide=False, justify="left top"),
        prop("Footprint", fp, (16.51, -94.92)),
        prop("Datasheet", datasheet_url(family), (16.51, -194.92)),
        prop("Description", description(family, poles), (0, 0)),
        prop("Height", f"{v['height']:g}", (16.51, -394.92)),
        prop("Mouser Part Number", mouser_pn(part), (16.51, -494.92)),
        prop("Mouser Price/Stock", f"https://www.mouser.co.uk/ProductDetail/Same-Sky/{part}",
             (16.51, -594.92)),
        prop("Manufacturer_Name", "Same Sky", (16.51, -694.92)),
        prop("Manufacturer_Part_Number", part, (16.51, -794.92)),
    ])

    return f"""\t(symbol "{part}"
\t\t(exclude_from_sim no)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(in_pos_files yes)
\t\t(duplicate_pin_numbers_are_jumpers no)
{props}
\t\t(symbol "{part}_1_1"
\t\t\t(rectangle
\t\t\t\t(start 5.08 2.54)
\t\t\t\t(end 15.24 {rect_bottom:g})
\t\t\t\t(stroke
\t\t\t\t\t(width 0.254)
\t\t\t\t\t(type default)
\t\t\t\t)
\t\t\t\t(fill
\t\t\t\t\t(type background)
\t\t\t\t)
\t\t\t)
{pin_txt}
\t\t)
\t\t(embedded_fonts no)
\t)"""


def existing_symbols(text):
    return set(re.findall(r'\n\t\(symbol "([^"]+)"', text))


def insert_symbols(text, blocks):
    """Insert symbol blocks in alphabetical position among top-level symbols."""
    for name, block in sorted(blocks.items()):
        # find all top-level symbol positions
        positions = [(m.start(), m.group(1)) for m in re.finditer(r'\n\t\(symbol "([^"]+)"', text)]
        insert_at = None
        for pos, existing in positions:
            if existing > name:
                insert_at = pos + 1  # after the newline
                break
        if insert_at is None:
            # after the last symbol block, before the final closing paren
            insert_at = text.rstrip().rfind("\n)") + 1
        text = text[:insert_at] + block + "\n" + text[insert_at:]
    return text


# ---------------------------------------------------------------------------
# Footprint generation
# ---------------------------------------------------------------------------

def fp_line(x1, y1, x2, y2, width, layer, uid):
    return f"""\t(fp_line
\t\t(start {x1:g} {y1:g})
\t\t(end {x2:g} {y2:g})
\t\t(stroke
\t\t\t(width {width:g})
\t\t\t(type solid)
\t\t)
\t\t(layer "{layer}")
\t\t(uuid "{uid}")
\t)"""


def footprint_block(part, family, poles):
    v = VARIANTS[family]
    pitch = v["pitch"]
    name = fp_name(part)
    x0, x1 = body_x(poles, pitch, v["margin"])
    y0, y1 = v["body_y"]
    cx = (x0 + x1) / 2
    cy = (y0 + y1) / 2
    cx_pads = (poles - 1) * pitch / 2

    lines = []
    # F.SilkS body rectangle (project convention, width 0.1)
    silk = [(x0, y0, x1, y0), (x0, y1, x0, y0), (x1, y0, x1, y1), (x1, y1, x0, y1)]
    for i, (a, b, c, d) in enumerate(silk):
        lines.append(fp_line(a, b, c, d, 0.1, "F.SilkS", _uid(part, "silk", i)))
    # Dwgs.User: body (width 0.2) + courtyard body+1.0 (width 0.1)
    body = [(x0, y0, x1, y0), (x0, y1, x0, y0), (x1, y0, x1, y1), (x1, y1, x0, y1)]
    for i, (a, b, c, d) in enumerate(body):
        lines.append(fp_line(a, b, c, d, 0.2, "Dwgs.User", _uid(part, "body", i)))
    cx0, cy0, cx1, cy1 = x0 - 1.0, y0 - 1.0, x1 + 1.0, y1 + 1.0
    crt = [(cx0, cy0, cx1, cy0), (cx0, cy1, cx0, cy0), (cx1, cy0, cx1, cy1), (cx1, cy1, cx0, cy1)]
    for i, (a, b, c, d) in enumerate(crt):
        lines.append(fp_line(a, b, c, d, 0.1, "Dwgs.User", _uid(part, "crt", i)))
    lines_txt = "\n".join(lines)

    pads = []
    for i in range(1, poles + 1):
        shape = "rect" if i == 1 else "circle"
        pads.append(f"""\t(pad "{i}" thru_hole {shape}
\t\t(at {(i - 1) * pitch:g} 0 90)
\t\t(size {v['pad']:g} {v['pad']:g})
\t\t(drill {v['drill']:g})
\t\t(layers "*.Cu" "*.Mask" "F.SilkS")
\t\t(remove_unused_layers no)
\t\t(uuid "{_uid(part, 'pad', i)}")
\t)""")
    pads_txt = "\n".join(pads)

    if part in REAL_MODEL_XFORM:
        (ox, oy, oz), rot = REAL_MODEL_XFORM[part]
    else:
        (ox, oy, oz), rot = SYNTH_XFORM

    return f"""(footprint "{name}"
\t(version 20241229)
\t(generator "pcbnew")
\t(generator_version "9.0")
\t(layer "F.Cu")
\t(descr "{part}")
\t(tags "Connector")
\t(property "Reference" "J**"
\t\t(at {cx_pads:g} {y0 - 1.3:g} 0)
\t\t(layer "F.SilkS")
\t\t(uuid "{_uid(part, 'ref')}")
\t\t(effects
\t\t\t(font
\t\t\t\t(size 1.27 1.27)
\t\t\t\t(thickness 0.254)
\t\t\t)
\t\t)
\t)
\t(property "Value" "{name}"
\t\t(at {cx_pads:g} {cy:g} 0)
\t\t(layer "F.SilkS")
\t\t(hide yes)
\t\t(uuid "{_uid(part, 'val')}")
\t\t(effects
\t\t\t(font
\t\t\t\t(size 1.27 1.27)
\t\t\t\t(thickness 0.254)
\t\t\t)
\t\t)
\t)
\t(property "Datasheet" ""
\t\t(at 0 0 0)
\t\t(layer "F.Fab")
\t\t(hide yes)
\t\t(uuid "{_uid(part, 'ds')}")
\t\t(effects
\t\t\t(font
\t\t\t\t(size 1.27 1.27)
\t\t\t\t(thickness 0.15)
\t\t\t)
\t\t)
\t)
\t(property "Description" ""
\t\t(at 0 0 0)
\t\t(layer "F.Fab")
\t\t(hide yes)
\t\t(uuid "{_uid(part, 'dsc')}")
\t\t(effects
\t\t\t(font
\t\t\t\t(size 1.27 1.27)
\t\t\t\t(thickness 0.15)
\t\t\t)
\t\t)
\t)
\t(attr through_hole exclude_from_pos_files)
\t(duplicate_pad_numbers_are_jumpers no)
{lines_txt}
{pads_txt}
\t(embedded_fonts no)
\t(model "./PartsLib/3D/{part}.stp"
\t\t(offset
\t\t\t(xyz {ox:g} {oy:g} {oz:g})
\t\t)
\t\t(scale
\t\t\t(xyz 1 1 1)
\t\t)
\t\t(rotate
\t\t\t(xyz {rot[0]:g} {rot[1]:g} {rot[2]:g})
\t\t)
\t)
)
"""


# ---------------------------------------------------------------------------
# Synthetic 3D models (FreeCAD batch)
# ---------------------------------------------------------------------------

FREECAD_SCRIPT = r'''
import json, os
import FreeCAD, Part

spec_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_gen_models.json")
with open(spec_path) as f:
    specs = json.load(f)

for s in specs:
    shapes = []
    x0, x1 = s["x0"], s["x1"]
    y0, y1 = s["y0"], s["y1"]   # already in model coords (y = -footprint y)
    h = s["height"]
    shapes.append(Part.makeBox(x1 - x0, y1 - y0, h, FreeCAD.Vector(x0, y0, 0)))
    pin = s["pin"]
    zlo, zhi = s["pin_z0"], s["pin_z1"]
    for px in s["pins"]:
        shapes.append(Part.makeBox(pin, pin, zhi - zlo,
                                   FreeCAD.Vector(px - pin / 2.0, -pin / 2.0, zlo)))
    comp = Part.Compound(shapes)
    comp.exportStep(s["out"])
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "_gen_models.done"), "w").write("ok\n")
'''


def synth_model_spec(part, family, poles):
    v = VARIANTS[family]
    pitch = v["pitch"]
    x0, x1 = body_x(poles, pitch, v["margin"])
    # model frame: y = -footprint y
    fy0, fy1 = v["body_y"]
    y0, y1 = -fy1, -fy0
    pin = 0.6 if abs(pitch - 5.08) < 1e-6 else 0.4
    if v["kind"] == "Plug":
        pin_z0 = -8.0   # long mating pins
    else:
        pin_z0 = -3.5   # through-hole pins below board
    return {
        "out": str(MODEL_DIR / f"{part}.stp"),
        "x0": x0, "x1": x1, "y0": y0, "y1": y1,
        "height": v["height"],
        "pin": pin, "pin_z0": pin_z0, "pin_z1": v["height"],
        "pins": [(i - 1) * pitch for i in range(1, poles + 1)],
    }


def generate_models(specs):
    tmp_dir = PARTSLIB / ".gen_tmp"
    tmp_dir.mkdir(exist_ok=True)
    script = tmp_dir / "_gen_models.py"
    script.write_text(FREECAD_SCRIPT)
    (tmp_dir / "_gen_models.json").write_text(json.dumps(specs))
    done = tmp_dir / "_gen_models.done"
    if done.exists():
        done.unlink()
    cmd = ["flatpak", "run", "--command=freecadcmd", "org.freecad.FreeCAD", str(script)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    ok = done.exists()
    for p in (script, tmp_dir / "_gen_models.json", done):
        if p.exists():
            p.unlink()
    try:
        tmp_dir.rmdir()
    except OSError:
        pass
    if not ok:
        sys.stderr.write(r.stdout[-2000:] + r.stderr[-2000:])
        raise SystemExit("FreeCAD model generation failed")
    return r


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

# Known vendor STEP models (never overwritten). TBP01R1-508-06BE has no
# LIB_ pack in PartsLib/Lib but its model was already in PartsLib/3D.
REAL_STEP_PARTS = {
    "TBP01P1W-508-06BE", "TBP01R1-508-04BE", "TBP01R1-508-06BE",
    "TBP01R1-508-08BE", "TBP01R2-508-04BE", "TBP01R2-508-06BE",
    "TBP01R2W-508-02BE", "TBP01R2W-508-06BE", "TBP02R1-381-02BE",
    "TBP02R1-381-06BE", "TBP02R2W-381-06BE", "TBP02R2W-381-08BE",
}


def copy_real_model(part):
    """Ensure PartsLib/3D/<part>.stp exists from a vendor pack; never overwrite."""
    dst = MODEL_DIR / f"{part}.stp"
    if dst.exists():
        return "existing"
    candidates = list(VENDOR_DIR.glob(f"LIB_{part}/{part}/3D/{part}.stp"))
    candidates += list(VENDOR_DIR.glob(f"{part}/3D/{part}.stp"))
    for src in candidates:
        if src.is_file():
            dst.write_bytes(src.read_bytes())
            return "copied"
    return "missing"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--poles", default="", help="comma-separated pole counts (default 2..24)")
    args = ap.parse_args()
    poles_list = [int(x) for x in args.poles.split(",") if x.strip()] if args.poles else list(range(2, 25))

    parts = []
    for family in VARIANTS:
        for n in poles_list:
            parts.append((family, n, part_name(family, n)))

    # existing content
    sym_text = SYM_PATH.read_text(encoding="utf-8")
    have_syms = existing_symbols(sym_text)
    have_fps = {p.stem for p in FP_DIR.glob("TBP*.kicad_mod")}

    new_syms = {}
    new_fps = {}
    model_specs = []
    model_status = {}
    db_rows = []

    for family, n, part in parts:
        v = VARIANTS[family]
        fp = fp_name(part)
        if part not in have_syms:
            new_syms[part] = symbol_block(part, family, n)
        if fp not in have_fps:
            new_fps[fp] = footprint_block(part, family, n)

        step = MODEL_DIR / f"{part}.stp"
        has_real = part in REAL_STEP_PARTS
        if has_real:
            model_status[part] = "real"
        else:
            model_status[part] = "synthetic"
            if not step.exists():
                model_specs.append(synth_model_spec(part, family, n))

        db_rows.append({
            "footprint": fp,
            "value": part,
            "mpn": part,
            "description": description(family, n),
            "type": "connector",
            "mouser_part": mouser_pn(part),
        })

    print(f"parts: {len(parts)}  new symbols: {len(new_syms)}  new footprints: {len(new_fps)}")
    print(f"3D: {sum(1 for s in model_status.values() if s == 'real')} real, "
          f"{len(model_specs)} synthetic to build")

    if args.dry_run:
        return 0

    # footprints
    for name, block in sorted(new_fps.items()):
        (FP_DIR / f"{name}.kicad_mod").write_text(block, encoding="utf-8")
    print(f"wrote {len(new_fps)} footprints to {FP_DIR}")

    # symbols (merge, sorted insert)
    if new_syms:
        sym_text = insert_symbols(sym_text, new_syms)
        SYM_PATH.write_text(sym_text, encoding="utf-8")
        print(f"merged {len(new_syms)} symbols into {SYM_PATH}")

    # models
    for family, n, part in parts:
        status = copy_real_model(part)
        if status == "copied":
            model_status[part] = "real"
    if model_specs:
        print(f"building {len(model_specs)} synthetic STEP models via FreeCAD...")
        generate_models(model_specs)
        print("synthetic models done")

    # report
    real = sorted(p for p, s in model_status.items() if s == "real")
    syn = sorted(p for p, s in model_status.items() if s == "synthetic")
    out = {
        "generated_parts": [p for _, _, p in parts],
        "real_step": real,
        "synthetic_step": syn,
        "mating_map": {f"{k}-{n:02d}BE": f"{v}-{n:02d}BE"
                       for k, v in MATE_OF.items() for n in poles_list},
    }
    (PARTSLIB / "tbp_family_report.json").write_text(json.dumps(out, indent=2))
    (PARTSLIB / "tbp_db_rows.json").write_text(json.dumps(db_rows, indent=2))
    print(f"report: {PARTSLIB / 'tbp_family_report.json'}")
    print(f"db rows: {PARTSLIB / 'tbp_db_rows.json'}")
    merge_part_database(db_rows)
    return 0


def merge_part_database(db_rows):
    """Add missing TBP rows to the BOM part database (never overwrites)."""
    db_path = ROOT / "Hardware" / "BOMManager" / "bom_manager" / "data" / "part_database.json"
    if not db_path.exists():
        print(f"part database not found at {db_path}, skipping")
        return
    data = json.loads(db_path.read_text(encoding="utf-8"))
    added = 0
    for row in db_rows:
        key = re.sub(r"\s+", "", f"{row['footprint']}|{row['value']}".strip().lower())
        if key in data:
            continue
        data[key] = {
            "customer_part": "",
            "description": row["description"],
            "digikey_part": "",
            "lcsc_part": "",
            "manual_price": None,
            "mcmaster_part": "",
            "mouser_part": row["mouser_part"],
            "mpn": row["value"],
            "notes": "",
            "octopart_uid": "",
            "price_currency": "USD",
            "price_updated": None,
            "sendcutsend_id": "",
            "type": row["type"],
        }
        added += 1
    db_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"part_database.json: +{added} entries ({len(data)} total)")


if __name__ == "__main__":
    sys.exit(main())
