"""Regen pipeline: change the design, run one command, everything re-exports.

Per board: schematic BOM CSV, JLCPCB assembly BOM + CPL (matched designators),
gerbers + drill into Fab/, DRC report, board STEP model. Per harness:
schematic BOM CSV. Then the normal generate runs. All exports go through
KiCad CLI (flatpak).

The JLC files (<Board>_BOM.csv / <Board>_CPL.csv in Fab/) are what you upload
to JLCPCB's assembly order. They always carry the exact same designator set:
DNP and exclude-from-BOM parts are stripped from both, so JLCPCB never reports
a BOM/CPL mismatch. LCSC part numbers come from the part database
(`lcsc_part` field) keyed by footprint|value.
"""

import csv
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

from . import generate
from .context import Context

_BOM_FIELDS = "Reference,Value,Footprint,QUANTITY,DNP,EXCLUDE_FROM_BOM"
_BOM_LABELS = "Designator,Designation,Footprint,Quantity,DNP,Exclude from BOM"


def _kicad(args, timeout=600) -> subprocess.CompletedProcess:
    cmd = ["flatpak", "run", "--command=kicad-cli", "org.kicad.KiCad"] + args
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        cmd[0:4] = ["kicad-cli"]
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def _export_bom(sch: Path, out_csv: Path) -> bool:
    r = _kicad([
        "sch", "export", "bom", str(sch), "-o", str(out_csv),
        "--fields", _BOM_FIELDS, "--labels", _BOM_LABELS,
        # Group by DNP too: KiCad marks an entire --group-by "Value" row as
        # DNP if ANY symbol in the group is DNP, and the BOM parser drops such
        # rows wholesale. (No output change while --exclude-dnp is set, but it
        # guards the export if that flag is ever removed.)
        "--group-by", "Value,DNP", "--exclude-dnp",
    ])
    return r.returncode == 0 and out_csv.is_file()


def _export_sch_pdf(sch: Path, out_pdf: Path) -> bool:
    r = _kicad(["sch", "export", "pdf", str(sch), "-o", str(out_pdf)])
    return r.returncode == 0 and out_pdf.is_file()


_FAB_EXTS = {
    ".gbr", ".gbl", ".gtl", ".gbs", ".gts", ".gbo", ".gto", ".gbp", ".gtp",
    ".gba", ".gta", ".gm1", ".gko", ".gml", ".drl",
}


def _export_fab(pcb: Path, fab_dir: Path) -> bool:
    fab_dir.mkdir(parents=True, exist_ok=True)
    # Clean previous fab outputs first: mixed old/new gerber naming in one zip
    # would double-define layers at the fab house.
    for f in fab_dir.iterdir():
        if f.is_file() and (f.suffix.lower() in _FAB_EXTS or f.suffix.lower() in {f".g{i}" for i in range(1, 10)}):
            f.unlink()
    ok = True
    r = _kicad(["pcb", "export", "gerbers", str(pcb), "-o", str(fab_dir)])
    if r.returncode != 0:
        ok = False
    r = _kicad(["pcb", "export", "drill", str(pcb), "-o", str(fab_dir)])
    if r.returncode != 0:
        ok = False
    return ok


def _export_pos(pcb: Path, out_csv: Path) -> bool:
    """Export pick-and-place (both sides) as CSV in mm."""
    r = _kicad([
        "pcb", "export", "pos", str(pcb), "-o", str(out_csv),
        "--format", "csv", "--units", "mm",
    ])
    return r.returncode == 0 and out_csv.is_file()


def _expand_refs(spec: str) -> list:
    """Expand 'C2-C5,C21-C25,C29' into individual designators."""
    out = []
    for tok in spec.split(","):
        tok = tok.strip().strip('"')
        if not tok:
            continue
        m = re.match(r"^([A-Za-z]+)(\d+)-([A-Za-z]*)(\d+)$", tok)
        if m:
            pfx, a, b = m.group(1), int(m.group(2)), int(m.group(4))
            out.extend(f"{pfx}{i}" for i in range(a, b + 1))
        else:
            out.append(tok)
    return out


def _ref_sort(ref: str):
    return (re.match(r"[A-Za-z]+", ref).group(), int(re.search(r"\d+", ref).group()))


def _build_jlc_files(bom_csv: Path, pos_csv: Path,
                     out_bom: Path, out_cpl: Path, db) -> bool:
    """Write JLCPCB assembly BOM + CPL with a matched designator set.

    JLCPCB rejects the upload when BOM and CPL designators differ, so both
    files are cut down to the same set: only parts that are in the BOM (DNP
    already excluded upstream) AND placed on the board. LCSC numbers come from
    the part database (``lcsc_part`` field, keyed footprint|value).
    """
    if not bom_csv.is_file() or not pos_csv.is_file():
        return False

    # --- BOM side: individual designator -> (value, footprint) ---
    bom_parts = {}  # ref -> (value, footprint_name)
    with open(bom_csv, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            value = (row.get("Designation") or row.get("Value") or "").strip()
            fp_raw = (row.get("Footprint") or "").strip()
            fp_name = fp_raw.split(":")[-1]
            for ref in _expand_refs(row.get("Designator", "")):
                bom_parts[ref] = (value, fp_name)

    # --- CPL side: individual designator -> placement row ---
    cpl_rows = {}  # ref -> (x, y, layer, rot)
    with open(pos_csv, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            ref = (row.get("Ref") or row.get("Designator") or "").strip().strip('"')
            if not ref:
                continue
            layer = (row.get("Side") or row.get("Layer") or "").strip().strip('"')
            layer = {"top": "Top", "bottom": "Bottom",
                     "front": "Top", "back": "Bottom"}.get(layer.lower(), layer)
            cpl_rows[ref] = (
                (row.get("PosX") or row.get("Mid X") or "").strip().strip('"'),
                (row.get("PosY") or row.get("Mid Y") or "").strip().strip('"'),
                layer,
                (row.get("Rot") or row.get("Rotation") or "").strip().strip('"'),
            )

    # --- Match: only refs present in BOTH files ---
    matched = sorted(set(bom_parts) & set(cpl_rows),
                     key=lambda r: (re.match(r"[A-Za-z]+", r).group(), int(re.search(r"\d+", r).group())))
    only_bom = sorted(set(bom_parts) - set(cpl_rows))
    only_cpl = sorted(set(cpl_rows) - set(bom_parts))
    if only_bom:
        print(f"    jlc: {len(only_bom)} in BOM but unplaced (skipped): "
              f"{', '.join(only_bom[:8])}{'…' if len(only_bom) > 8 else ''}")
    if only_cpl:
        print(f"    jlc: {len(only_cpl)} placed but not in BOM (skipped): "
              f"{', '.join(only_cpl[:8])}{'…' if len(only_cpl) > 8 else ''}")
    if not matched:
        print("    jlc: no matched designators, not writing files")
        return False

    out_bom.parent.mkdir(parents=True, exist_ok=True)

    # --- JLC BOM: Comment, Designator, Footprint, LCSC Part # ---
    # Group by (comment, footprint, lcsc) so JLCPCB sees one line per part.
    # Comment prefers the part-DB MPN (what JLCPCB matches on) over the
    # schematic value, which is often just "TestPoint" or "10nF".
    groups = {}  # (comment, fp, lcsc) -> [refs]
    for ref in matched:
        value, fp_name = bom_parts[ref]
        entry = db.lookup(fp_name, value) if hasattr(db, "lookup") else None
        lcsc = (entry or {}).get("lcsc_part", "") or ""
        comment = (entry or {}).get("mpn", "") or value
        groups.setdefault((comment, fp_name, lcsc), []).append(ref)

    with open(out_bom, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
        for (comment, fp_name, lcsc), refs in sorted(
                groups.items(), key=lambda kv: kv[0][0].lower()):
            w.writerow([comment, ",".join(refs), fp_name, lcsc])

        # Mating parts (data/mating_parts.json): the counterpart of a BOM part
        # (e.g. the TBP plug for a TBP receptacle) is a loose piece that ships
        # with the board kit — listed as its own row so it is never forgotten.
        # These rows are NOT placed on the board: delete them from a JLCPCB
        # assembly upload if the assembler rejects designator-less matches.
        from .mating import find_mates
        parent_groups = {}
        for ref, (value, fp_name) in bom_parts.items():
            parent_groups.setdefault((value, fp_name), []).append(ref)
        mate_rows = []
        for (value, fp_name), refs in parent_groups.items():
            for mate in find_mates(value, fp_name):
                entry = db.lookup(mate["footprint"], mate["designation"]) if hasattr(db, "lookup") else None
                lcsc = (entry or {}).get("lcsc_part", "") or ""
                comment = (entry or {}).get("mpn", "") or mate["designation"]
                mate_rows.append((comment, mate["footprint"], lcsc, refs))
        for comment, fp_name, lcsc, refs in sorted(mate_rows, key=lambda r: r[0].lower()):
            w.writerow([comment, ",".join(sorted(refs, key=_ref_sort)), fp_name, lcsc])

    # --- JLC CPL: Designator, Mid X, Mid Y, Layer, Rotation ---
    with open(out_cpl, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for ref in matched:
            x, y, layer, rot = cpl_rows[ref]
            w.writerow([ref, x, y, layer, rot])

    missing_lcsc = sum(1 for (_, _, lcsc), refs in groups.items() if not lcsc)
    print(f"    jlc: {len(matched)} parts, {len(groups)} BOM lines"
          + (f", {missing_lcsc} without LCSC" if missing_lcsc else ""))
    return True


def _export_step(pcb: Path, out_step: Path) -> bool:
    r = _kicad(["pcb", "export", "step", str(pcb), "-o", str(out_step),
                "--subst-models", "--force"])
    return r.returncode == 0 and out_step.is_file()


def _run_drc(pcb: Path, out_txt: Path) -> Optional[int]:
    """Run DRC (errors only — warnings are suppressed for now), write the
    report, return the error count (None on failure)."""
    out_txt.parent.mkdir(parents=True, exist_ok=True)
    r = _kicad(["pcb", "drc", str(pcb), "--refill-zones", "--severity-error", "-o", str(out_txt)])
    if not out_txt.is_file():
        return None
    violations = 0
    import re as _re
    m = _re.search(r"Found (\d+) DRC violations", out_txt.read_text(encoding="utf-8", errors="replace"))
    if m:
        violations = int(m.group(1))
    return violations


def run(ctx: Context, chassis: Optional[str], board_filter=None, do_generate: bool = True) -> int:
    chassis_names = [chassis] if chassis else sorted(
        d.name for d in ctx.hardware_root.iterdir()
        if d.is_dir() and d.name.lower().startswith("chassis")
    )
    for ch in chassis_names:
        boards_dir = ctx.hardware_root / ch / "Boards"
        drc_dir = ctx.hardware_root / ch / "FabricationData" / "DRC"
        print(f"\n=== {ch} regen ===")
        if boards_dir.is_dir():
            for board_dir in sorted(boards_dir.iterdir()):
                if not board_dir.is_dir():
                    continue
                name = board_dir.name
                if board_filter and name not in board_filter:
                    continue
                sch = board_dir / f"{name}.kicad_sch"
                pcb = board_dir / f"{name}.kicad_pcb"
                if not sch.is_file() and not pcb.is_file():
                    continue
                marks = []
                if sch.is_file():
                    marks.append("bom ✓" if _export_bom(sch, board_dir / f"{name}.csv") else "bom ✗")
                    marks.append("pdf ✓" if _export_sch_pdf(sch, board_dir / f"{name}.pdf") else "pdf ✗")
                if pcb.is_file():
                    marks.append("fab ✓" if _export_fab(pcb, board_dir / "Fab") else "fab ✗")
                    # JLCPCB assembly files: matched BOM + CPL into Fab/
                    if sch.is_file():
                        pos_tmp = board_dir / "Fab" / f"{name}-pos.csv"
                        jlc_bom = board_dir / "Fab" / f"{name}_BOM.csv"
                        jlc_cpl = board_dir / "Fab" / f"{name}_CPL.csv"
                        if _export_pos(pcb, pos_tmp):
                            ok_jlc = _build_jlc_files(
                                board_dir / f"{name}.csv", pos_tmp,
                                jlc_bom, jlc_cpl, ctx.db)
                            marks.append("jlc ✓" if ok_jlc else "jlc ✗")
                            # pos export is an intermediate; JLC CPL replaces it
                            if pos_tmp.is_file() and ok_jlc:
                                pos_tmp.unlink()
                        else:
                            marks.append("jlc ✗")
                    marks.append("step ✓" if _export_step(pcb, board_dir / f"{name}.step") else "step ✗")
                    violations = _run_drc(pcb, drc_dir / f"{name}.txt")
                    marks.append("drc clean" if violations == 0 else
                                 (f"drc {violations} error(s)" if violations is not None else "drc ✗"))
                print(f"  {name:<22} {'  '.join(marks)}")

        for harness_root in ("Wiring", "Harnesses"):
            harness_dir = ctx.hardware_root / ch / harness_root
            if not harness_dir.is_dir():
                continue
            for part_dir in sorted(harness_dir.iterdir()):
                sch = part_dir / f"{part_dir.name}.kicad_sch"
                if part_dir.is_dir() and not part_dir.name.startswith(".") and sch.is_file():
                    ok = _export_bom(sch, part_dir / f"{part_dir.name}.csv")
                    ok2 = _export_sch_pdf(sch, part_dir / f"{part_dir.name}.pdf")
                    print(f"  {part_dir.name:<22} bom {'✓' if ok else '✗'}  pdf {'✓' if ok2 else '✗'}")

    if do_generate:
        print()
        return generate.run(["--no-prompt"] if not ctx.descriptor_registry.allow_prompt else [], ctx)
    return 0
