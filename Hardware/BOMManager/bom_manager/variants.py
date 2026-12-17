"""Build-configuration variants: per-chassis `variants.yaml` rules applied to
parsed line items.

Distinct from the `--variants` spares tiers (quantity-only adjustments written
under BOMs/Variants/). A build variant transforms the LineItem list before
aggregation — exclude rules drop parts, add rules inject parts — so a chassis
can describe e.g. a 450 V build that swaps the DC-link capacitor bank without
touching the KiCad design (the schematic stays the 200 V design truth).

Schema (Hardware/<Chassis>/variants.yaml):

    default: 200v            # variant whose outputs land at FabricationData/ root
    options:                 # selector labels and choices for the docs site
      io:
        label: IO board
        choices: {automotive: Automotive, industrial: Industrial}
    variants:
      200v:
        description: "..."
        rules: []            # committed tree as-is
      450v:
        description: "..."
        rules:
          - exclude: {designation: UCS2D331MHD}           # case-insensitive exact
          - exclude: {source: HW-C2-DCLMH-35MM-PRINTED-B}  # board / fab folder name
          - add: {designation: UCS2W680MHD, footprint: CAPPRD750W80D1800H3700,
                  category: board, source: DCBusCapacitorBoard, quantity: 60,
                  description: "Nichicon 68uF 450V electrolytic"}
          - add: {fab: HW-C2-DCLMH-250-450-PRINTED-A, quantity: 1}
          - setqty: {designation: 98044A224, quantity: 30}  # qty-only change
          - only: {sources: [ControlBoard, GateDriver, IOBoard-Automotive]}

A fab folder named by an `add: {fab: ...}` rule is variant-only: it is left
out of the base BOM and injected only into the variants that add it. Part
descriptions for added parts come from the part database, same as any other
line; the rule's `description` is recorded in the change log only.
"""

import dataclasses
from dataclasses import dataclass, field
from pathlib import Path
from itertools import product
from typing import Dict, List, Optional, Tuple

import yaml

from .parsers import LineItem, parse_sendcutsend_folder

VARIANTS_FILE = "variants.yaml"


@dataclass
class Change:
    """One applied rule (feeds the comparison report and variants.json)."""

    action: str       # 'exclude' or 'add'
    designation: str
    quantity: int     # pieces removed (negative) or added (positive)
    source: str = ""
    detail: str = ""


@dataclass
class Variant:
    name: str
    description: str = ""
    rules: List[dict] = field(default_factory=list)
    options: Dict[str, str] = field(default_factory=dict)


@dataclass
class VariantSet:
    default: Optional[str]
    variants: Dict[str, Variant]
    path: Path
    options: Dict[str, dict] = field(default_factory=dict)
    optional_sources: set = field(default_factory=set)

    def get(self, name: str) -> Variant:
        try:
            return self.variants[name]
        except KeyError:
            known = ", ".join(sorted(self.variants))
            raise ValueError(f"unknown variant {name!r} in {self.path} (declared: {known})")

    def names(self) -> List[str]:
        """Declared variant names, default first."""
        names = list(self.variants)
        if self.default in self.variants:
            names.remove(self.default)
            names.insert(0, self.default)
        return names

    def variant_fab_sources(self) -> set:
        """Folder names referenced by `add: {fab: ...}` rules (variant-only parts)."""
        out = set(self.optional_sources)
        for variant in self.variants.values():
            for rule in variant.rules:
                spec = rule.get("add")
                if isinstance(spec, dict) and spec.get("fab"):
                    out.add(str(spec["fab"]).strip().lower())
        return out


def _validate_rules(path: Path, name: str, rules: List[dict]) -> None:
    for rule in rules:
        kinds = set(rule) if isinstance(rule, dict) else set()
        if kinds not in ({"exclude"}, {"add"}, {"setqty"}, {"only"}) or not isinstance(next(iter(rule.values()), None), dict):
            raise ValueError(
                f"{path}: variant {name!r}: malformed rule {rule!r} "
                "(want '- exclude: {{...}}', '- add: {{...}}', '- setqty: {{...}}', or '- only: {{...}}')")


def _expand_matrix(path: Path, matrix: dict, variants: Dict[str, Variant],
                   option_schema: Dict[str, dict]) -> None:
    groups = matrix.get("options") or []
    if not isinstance(groups, list) or not groups:
        raise ValueError(f"{path}: matrix.options must be a non-empty list")
    base_options = matrix.get("base_options") or {}
    default_options = matrix.get("default_options") or {}
    name_fields = matrix.get("name_fields") or []
    option_names = matrix.get("option_names") or {}
    name_overrides = matrix.get("name_overrides") or {}
    base_rules = matrix.get("rules") or []
    option_rules = matrix.get("option_rules") or {}
    values = []
    for group in groups:
        choices = (option_schema.get(group) or {}).get("choices") or {}
        enabled = list(choices)
        if not enabled:
            raise ValueError(f"{path}: matrix option {group!r} has no enabled choices")
        values.append(enabled)
    for selected in product(*values):
        options = dict(base_options)
        options.update(dict(zip(groups, selected)))
        name_parts = [option_names.get(group, {}).get(options[group], options[group])
                      for group in name_fields]
        name_parts.extend(
            options[group] for group in groups
            if group not in name_fields and options[group] != default_options.get(group))
        name = "-".join(name_parts)
        name = name_overrides.get("|".join(selected), name)
        if name in variants:
            raise ValueError(f"{path}: matrix generated duplicate variant {name!r}")
        rules = list(base_rules)
        description = []
        for group, value in options.items():
            choices = (option_schema.get(group) or {}).get("choices") or {}
            if value in choices:
                description.append(str(choices[value]))
        for group, value in zip(groups, selected):
            rules.extend(option_rules.get(group, {}).get(value, []))
        _validate_rules(path, name, rules)
        variants[name] = Variant(name, " / ".join(description), rules, options)
        for addon, spec in (matrix.get("add_ons") or {}).items():
            addon_name = f"{name}-{str(addon).lower()}"
            addon_rules = rules + (spec.get("rules") or [])
            _validate_rules(path, addon_name, addon_rules)
            variants[addon_name] = Variant(
                addon_name, str(spec.get("description") or description), addon_rules, options)


def load_chassis_variants(chassis_dir: Path) -> Optional[VariantSet]:
    """Parse Hardware/<Chassis>/variants.yaml; None when the chassis has none."""
    path = Path(chassis_dir) / VARIANTS_FILE
    if not path.is_file():
        return None
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    if not isinstance(raw, dict) or not isinstance(raw.get("variants"), dict):
        raise ValueError(f"{path}: expected a 'variants' mapping")
    variants: Dict[str, Variant] = {}
    for name, spec in raw["variants"].items():
        spec = spec or {}
        rules = spec.get("rules") or []
        if not isinstance(rules, list):
            raise ValueError(f"{path}: variant {name!r}: 'rules' must be a list")
        _validate_rules(path, str(name), rules)
        options = spec.get("options") or {}
        if not isinstance(options, dict):
            raise ValueError(f"{path}: variant {name!r}: 'options' must be a mapping")
        variants[str(name)] = Variant(
            str(name), str(spec.get("description", "")), rules,
            {str(key): str(value) for key, value in options.items()})
    option_schema = raw.get("options") or {}
    if not isinstance(option_schema, dict):
        raise ValueError(f"{path}: 'options' must be a mapping")
    if raw.get("matrix"):
        _expand_matrix(path, raw["matrix"], variants, option_schema)
    default = raw.get("default")
    default = str(default) if default is not None else None
    if default is not None and default not in variants:
        raise ValueError(f"{path}: default variant {default!r} is not declared")
    optional_sources = {str(source).strip().lower() for source in raw.get("optional_sources") or []}
    return VariantSet(default, variants, path, option_schema, optional_sources)


def _rule_qty(spec: dict, default: int) -> int:
    try:
        qty = int(spec.get("quantity", default))
    except (TypeError, ValueError):
        qty = default
    return max(1, qty)


def _fab_item(folder: str, chassis_dir: Optional[Path], items: List[LineItem], variant: Variant) -> LineItem:
    """LineItem for a Mechanical/Fab folder (from its info.txt), for `add: {fab: ...}`."""
    if chassis_dir is not None:
        fab_dir = Path(chassis_dir) / "Mechanical" / "Fab" / folder
        if fab_dir.is_dir():
            return next(parse_sendcutsend_folder(fab_dir, Path(chassis_dir).name, folder))
    for item in items:
        if item.source.lower() == folder.lower():
            return dataclasses.replace(item)
    raise ValueError(
        f"variant {variant.name!r}: add fab {folder!r} — "
        f"no Mechanical/Fab/{folder}/ folder found")


def apply_variant(
    items: List[LineItem],
    variant: Variant,
    chassis_dir: Optional[Path] = None,
) -> Tuple[List[LineItem], List[Change]]:
    """Apply a variant's rules to parsed line items.

    Exclude rules match on designation (case-insensitive exact) or on source
    (board name / fab folder name). Add rules inject a synthetic LineItem —
    either a plain part or, via `fab: FOLDER-NAME`, a Mechanical/Fab folder.
    Only rules keep items whose sources are in the supplied list. A rule that
    matches nothing raises, guarding against silent typo no-ops.
    """
    out = list(items)
    changes: List[Change] = []
    for rule in variant.rules:
        kind, spec = next(iter(rule.items()))
        spec = spec or {}
        if kind == "only":
            sources = spec.get("sources")
            if not isinstance(sources, list) or not sources:
                raise ValueError(f"variant {variant.name!r}: only rule needs a non-empty 'sources' list")
            allowed = {str(source).strip().lower() for source in sources}
            matched = [i for i in out if i.source.lower() in allowed]
            if not matched:
                raise ValueError(f"variant {variant.name!r}: only rule {spec!r} matched nothing")
            for item in out:
                if item not in matched:
                    changes.append(Change("exclude", item.designation, -item.quantity, item.source))
            out = matched
        elif kind == "exclude":
            designation = str(spec.get("designation", "")).strip()
            source = str(spec.get("source", "")).strip()
            if not designation and not source:
                raise ValueError(f"variant {variant.name!r}: exclude rule needs 'designation' or 'source'")
            matched = [i for i in out
                       if (designation and i.designation.lower() == designation.lower())
                       or (source and i.source.lower() == source.lower())]
            if not matched:
                raise ValueError(
                    f"variant {variant.name!r}: exclude rule {spec!r} matched nothing "
                    "(check the designation/source for typos)")
            for item in matched:
                changes.append(Change("exclude", item.designation, -item.quantity, item.source))
            out = [i for i in out if i not in matched]
        elif kind == "setqty":
            designation = str(spec.get("designation", "")).strip()
            source = str(spec.get("source", "")).strip()
            if not designation and not source:
                raise ValueError(f"variant {variant.name!r}: setqty rule needs 'designation' or 'source'")
            if "quantity" not in spec:
                raise ValueError(f"variant {variant.name!r}: setqty rule {spec!r} needs 'quantity'")
            new_qty = _rule_qty(spec, default=1)
            matched = [i for i in out
                       if (designation and i.designation.lower() == designation.lower())
                       or (source and i.source.lower() == source.lower())]
            if not matched:
                raise ValueError(
                    f"variant {variant.name!r}: setqty rule {spec!r} matched nothing "
                    "(check the designation/source for typos)")
            for item in matched:
                if item.quantity != new_qty:
                    changes.append(Change("setqty", item.designation, new_qty - item.quantity,
                                          item.source, detail=f"qty {item.quantity} -> {new_qty}"))
                    out[out.index(item)] = dataclasses.replace(item, quantity=new_qty)
        elif kind == "add":
            fab = str(spec.get("fab", "")).strip()
            if fab:
                # Replace semantics: drop any base items from that folder first.
                out = [i for i in out if i.source.lower() != fab.lower()]
                item = _fab_item(fab, chassis_dir, items, variant)
                item.quantity = _rule_qty(spec, default=item.quantity)
                out.append(item)
                changes.append(Change("add", item.designation, item.quantity, item.source,
                                      detail=f"fab:{fab}"))
            else:
                designation = str(spec.get("designation", "")).strip()
                if not designation:
                    raise ValueError(f"variant {variant.name!r}: add rule needs 'designation' or 'fab'")
                category = str(spec.get("category", "board")).strip()
                chassis = chassis_dir.name if chassis_dir is not None else (out[0].chassis if out else "")
                item = LineItem(
                    chassis=chassis,
                    source=str(spec.get("source", variant.name)).strip(),
                    category=category,
                    footprint=str(spec.get("footprint", "")).strip(),
                    designation=designation,
                    quantity=_rule_qty(spec, default=1),
                    designators="",
                    vendor_hint=str(spec.get("vendor", "")).strip().lower()
                    or ("mouser" if category == "board" else None),
                )
                out.append(item)
                changes.append(Change("add", designation, item.quantity, item.source,
                                      detail=str(spec.get("description", "")).strip()))
        else:
            raise ValueError(f"variant {variant.name!r}: unknown rule kind {kind!r}")
    return out, changes
