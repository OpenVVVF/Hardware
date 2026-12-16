"""Mating-part rules: when a part lands in the BOM, its mate does too.

The rule table lives in data/mating_parts.json so new families can be added
without code changes. Each rule matches a BOM line's designation (Value),
footprint, or MPN with a regex; capture groups fill `{N}` placeholders in the
mate fields. `quantity_ratio` is [mate, parent] — the mate line quantity is
parent_qty * num / den (default 1:1).
"""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

DATA_PATH = Path(__file__).resolve().parent / "data" / "mating_parts.json"


def load_rules(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    p = path or DATA_PATH
    if not p.exists():
        return []
    with open(p, "r", encoding="utf-8") as f:
        data = json.load(f)
    return list(data.get("rules", []))


def _fill(template: str, groups) -> str:
    out = template
    for i, g in enumerate(groups, start=1):
        out = out.replace("{%d}" % i, g)
    return out


def find_mates(designation: str, footprint: str = "", mpn: str = "",
               rules: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Return mate specs for one BOM line, with placeholders substituted.

    Each returned dict has: designation, footprint, description, type,
    customer_part, mouser_part, quantity_num, quantity_den, rule_id.
    """
    rules = load_rules() if rules is None else rules
    out: List[Dict[str, Any]] = []
    for rule in rules:
        match = rule.get("match", {})
        groups = None
        for field, value in (("designation", designation), ("mpn", mpn),
                             ("footprint", footprint)):
            pat = match.get(field)
            if not pat or not value:
                continue
            m = re.match(pat, value)
            if m:
                groups = m.groups()
                break
        if groups is None:
            continue
        mate = rule.get("mate", {})
        ratio = rule.get("quantity_ratio", [1, 1])
        out.append({
            "designation": _fill(mate.get("designation", ""), groups),
            "footprint": _fill(mate.get("footprint", ""), groups),
            "description": _fill(mate.get("description", ""), groups),
            "type": mate.get("type", "other"),
            "customer_part": _fill(mate.get("customer_part", ""), groups),
            "mouser_part": _fill(mate.get("mouser_part", ""), groups),
            "quantity_num": int(ratio[0]),
            "quantity_den": int(ratio[1]) if len(ratio) > 1 else 1,
            "rule_id": rule.get("id", ""),
        })
    return out
