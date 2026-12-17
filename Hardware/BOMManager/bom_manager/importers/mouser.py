"""Import Mouser cart/order prices into the price cache and part database.

Paste Mouser cart, order confirmation, or BOM tool output and this will
extract Mouser part numbers with prices and update price_cache.json, then
persist matched prices into the committed part database.

If you paste a BOM tool output without prices, the detected part numbers are
listed so you can confirm the upload matched your BOM.
"""

import argparse
import re
import sys
from pathlib import Path

from ..context import Context
from ..pricing import PriceInfo
from . import persist_prices_to_db


MOUSER_PN_RE = re.compile(r"\b(\d{2,3}-[A-Z0-9]+(?:-[A-Z0-9]+)*)\b")

# Known bad part-number mappings from our BOM that Mouser resolved incorrectly.
# Maps input Mouser PN -> corrected PN to use as the cache key.
INPUT_PN_OVERRIDES = {
    "80-C1210C221K1GACTU": "80-C1210C221J2G",
}
PRICE_RE = re.compile(r"\$?([0-9,]+\.\d{2,4})", re.IGNORECASE)
PRICE_HINT_RE = re.compile(
    r"(?:Each|Unit|Price|Total|Ext Price|Order Total)[\s:]*\$?([0-9,]+\.\d{2,4})",
    re.IGNORECASE,
)


def _looks_like_header(line: str) -> bool:
    lowered = line.lower()
    return any(
        word in lowered
        for word in [
            "mouser part number",
            "manufacturer part",
            "customer part",
            "description",
            "quantity",
            "vendor",
            "internal p/n",
            "bill of materials",
        ]
    )


def _tabular_columns(line: str) -> list:
    """Split a tabular pasted line into columns."""
    return [c.strip() for c in re.split(r"\s{2,}|\t", line.strip()) if c.strip()]


def _find_qty_from_columns(cols: list, pn: str) -> int | None:
    """Guess the quantity column from a tabular row that contains a Mouser PN."""
    try:
        pn_index = next(i for i, c in enumerate(cols) if pn in c)
    except StopIteration:
        pn_index = -1

    # Common layouts:
    #   row#  qty  internal_pn  description  customer_pn  mpn  vendor  mouser_pn
    #   qty   mouser_pn
    # If pn is far to the right, the quantity is usually the second column.
    if pn_index >= 0 and len(cols) > pn_index:
        for idx in (1, 0, pn_index - 1):
            if 0 <= idx < len(cols):
                val = cols[idx].replace(",", "").split()[0]
                if val.isdigit():
                    qty = int(val)
                    if 1 <= qty <= 100000:
                        return qty
    return None


def parse_mouser_text(text: str) -> dict:
    """Extract Mouser part numbers and any nearby prices from pasted text.

    Returns a dict mapping mouser_part -> {"unit_price": float|None, "qty": int|None}
    """
    lines = [line.strip() for line in text.splitlines()]
    results = {}

    for i, line in enumerate(lines):
        for m in MOUSER_PN_RE.finditer(line):
            pn = m.group(1)
            if _looks_like_header(line):
                continue
            if pn in results:
                continue

            unit_price = None
            qty = None

            # Try tabular quantity extraction first.
            cols = _tabular_columns(line)
            qty = _find_qty_from_columns(cols, pn)

            # Look in this line and a few following lines for price hints.
            window = lines[i : min(i + 8, len(lines))]
            for wline in window:
                price_hint = PRICE_HINT_RE.search(wline)
                if price_hint:
                    try:
                        unit_price = float(price_hint.group(1).replace(",", ""))
                    except ValueError:
                        pass
                    break

            # If no explicit price hint, look for any dollar amount nearby.
            if unit_price is None:
                for wline in window:
                    price_match = PRICE_RE.search(wline)
                    if price_match:
                        try:
                            unit_price = float(price_match.group(1).replace(",", ""))
                        except ValueError:
                            pass
                        break

            # Fallback quantity search on nearby lines (skip the PN line to avoid
            # matching the leading digits of the Mouser part number itself).
            if qty is None:
                for wline in lines[max(0, i - 2) : min(i + 5, len(lines))]:
                    if pn in wline:
                        continue
                    qty_match = re.search(
                        r"(?:qty|quantity|pack of|order qty)[\s:]*(\d{1,4})\b",
                        wline,
                        re.IGNORECASE,
                    )
                    if qty_match:
                        qty = int(qty_match.group(1))
                        break

            results[pn] = {"unit_price": unit_price, "qty": qty}

    return results


def parse_mouser_excel(path: Path) -> dict:
    """Extract Mouser part numbers and unit prices from a Mouser BOM Excel export.

    Uses the 'Mouser Part Number (Input)' and 'Order Unit Price (USD)' columns.
    Rows uploaded with only a manufacturer PN (Input cell blank) fall back to
    Mouser's resolved part number, and the manufacturer PN is kept in
    'mfr_input' so the database can be back-filled. If the input PN is known
    to resolve incorrectly, INPUT_PN_OVERRIDES maps it to the corrected key.
    """
    import pandas as pd

    df = pd.read_excel(path)
    results = {}
    for _, row in df.iterrows():
        input_pn = str(row.get("Mouser Part Number (Input)", "")).strip()
        matched_pn = str(row.get("Mouser Part Number", "")).strip()
        mfr_input = str(row.get("Mfr Part Number (Input)", "")).strip()
        price_raw = row.get("Order Unit Price (USD)", "")
        qty_raw = row.get("Quantity 1", "")

        if input_pn.lower() == "nan":
            input_pn = ""
        if matched_pn.lower() == "nan":
            matched_pn = ""
        if mfr_input.lower() == "nan":
            mfr_input = ""

        # Decide which PN to use as the cache key.
        pn = input_pn or matched_pn
        if pn in INPUT_PN_OVERRIDES:
            corrected = INPUT_PN_OVERRIDES[pn]
            # Only trust the price if Mouser actually matched the corrected PN.
            if matched_pn and matched_pn != corrected:
                print(f"Skipping {pn}: Mouser matched {matched_pn} instead of corrected {corrected}", file=sys.stderr)
                continue
            pn = corrected

        if not pn:
            continue

        unit_price = None
        try:
            if isinstance(price_raw, str):
                price_raw = price_raw.replace("$", "").replace(",", "").strip()
            unit_price = float(price_raw)
            if unit_price != unit_price or unit_price <= 0:  # NaN / blank / zero
                unit_price = None
        except (ValueError, TypeError):
            continue
        if unit_price is None:
            continue

        qty = None
        try:
            qty = int(float(qty_raw))
        except (ValueError, TypeError):
            pass

        results[pn] = {"unit_price": unit_price, "qty": qty, "mfr_input": mfr_input}

    return results


def backfill_mouser_pns(ctx: Context, parts: dict) -> int:
    """Write Mouser-resolved part numbers into the part database.

    Matches each resolved part against live BOM lines by its uploaded
    manufacturer PN (designation). Creates a minimal entry for lines that
    don't have one yet, or fills mouser_part on entries missing it.
    Returns entries created/updated.
    """
    from ..addpart import PartMatch, collect_lines, ensure_entry
    from ..variants import load_chassis_variants

    lines = collect_lines(ctx)
    for chassis in sorted({ch for ch, _ in lines}):
        variant_set = load_chassis_variants(ctx.hardware_root / chassis)
        if variant_set:
            for name in variant_set.names():
                lines.extend(collect_lines(ctx, chassis, variant=name))

    lines_by_des = {}
    for ch, line in lines:
        lines_by_des.setdefault(line.designation.replace(" ", "").lower(), (ch, line))

    count = 0
    for pn, info in parts.items():
        mfr = (info.get("mfr_input") or "").replace(" ", "").lower()
        if not mfr or mfr not in lines_by_des:
            continue
        ch, line = lines_by_des[mfr]
        entry = ctx.db.lookup(line.footprint, line.designation)
        if entry is None:
            match = PartMatch(
                key=ctx.db.normalize_key(line.footprint, line.designation),
                footprint=line.footprint, designation=line.designation,
                entry=None, line=line, chassis=ch,
            )
            entry = ensure_entry(ctx, match)
            entry["mouser_part"] = pn
            count += 1
        elif not entry.get("mouser_part"):
            entry["mouser_part"] = pn
            count += 1
    return count


def run(argv, ctx: Context) -> int:
    parser = argparse.ArgumentParser(prog="import mouser", description="Import Mouser cart/order prices.")
    parser.add_argument("input", nargs="?", help="Cart/order text or .xlsx file (default: stdin)")
    parser.add_argument(
        "--allow-zero",
        action="store_true",
        help="Accept $0.00 prices instead of treating them as missing",
    )
    args = parser.parse_args(argv)

    if args.input:
        input_path = Path(args.input)
        if input_path.suffix.lower() in (".xlsx", ".xls"):
            parts = parse_mouser_excel(input_path)
        else:
            text = input_path.read_text(encoding="utf-8")
            if not text.strip():
                print("No input text provided.", file=sys.stderr)
                return 1
            parts = parse_mouser_text(text)
    else:
        print("Paste Mouser cart/order/BOM text, then press Ctrl+D:", file=sys.stderr)
        text = sys.stdin.read()
        if not text.strip():
            print("No input text provided.", file=sys.stderr)
            return 1
        parts = parse_mouser_text(text)
    if not parts:
        print("No Mouser part numbers found.", file=sys.stderr)
        print("Hint: Mouser part numbers look like 80-C1210C104K1RAC or 667-ERJ-P14F2002U.", file=sys.stderr)
        return 1

    cache = ctx.cache
    imported = {}

    cached_count = 0
    skipped_count = 0
    for pn, info in sorted(parts.items()):
        price = info["unit_price"]
        if price is None:
            print(f"Detected (no price): {pn}")
            skipped_count += 1
            continue
        if price == 0.0 and not args.allow_zero:
            print(f"Detected (zero price skipped): {pn}")
            skipped_count += 1
            continue

        cache.set(
            PriceInfo(
                vendor="mouser",
                part_number=pn,
                unit_price=price,
                source="mouser_cart_import",
            )
        )
        imported[pn] = price
        print(f"Updated {pn}: ${price:.4f}")
        cached_count += 1

    cache.save()
    print(f"\nSaved {cached_count} price(s), detected {skipped_count} part number(s) without price.")

    if imported:
        backfilled = backfill_mouser_pns(ctx, parts)
        if backfilled:
            print(f"Back-filled {backfilled} Mouser part number(s) into the part database.")
        updated = persist_prices_to_db(ctx.db, "mouser", imported)
        if updated or backfilled:
            ctx.db.save()
            print(f"Persisted {updated} price(s) into the part database.")
    return 0
