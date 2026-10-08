"""Data-contract validator. Exits non-zero on any violation.

Two modes:

  validate  Check a produced dataset against a contract.
            python contracts/validate_contract.py validate \
                --contract contracts/accounts.contract.yaml \
                --data data/staging/accounts.csv \
                --ref staging.customers=data/staging/customers.csv \
                --ref staging.dim_branch=data/staging/dim_branch.csv \
                [--as-of 2026-10-08T06:00:00Z] [--report evidence/contract_report.json]

  diff      Check a change to the contract itself against its breaking-change
            policy (base = contract on main, head = contract on the PR branch).
            python contracts/validate_contract.py diff --base base.yaml --head contracts/accounts.contract.yaml

Exit codes: 0 = pass, 1 = contract violated, 2 = usage/config error.

Deliberately self-contained (pandas + PyYAML only) so the producing team can
run the identical check in their own repository before they ship.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import yaml

TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


@dataclass
class Violation:
    check: str
    message: str
    column: str | None = None
    failing_rows: int = 0
    sample: list = field(default_factory=list)


# --------------------------------------------------------------------------- #
# validate
# --------------------------------------------------------------------------- #
def _parse(series: pd.Series, typ: str) -> pd.Series:
    """Return parsed values; unparseable non-null values become NaN/NaT."""
    if typ == "string":
        return series.where(series.map(lambda v: isinstance(v, str) or pd.isna(v)))
    if typ in ("decimal", "integer"):
        out = pd.to_numeric(series, errors="coerce")
        return out.where(out % 1 == 0) if typ == "integer" else out
    if typ == "date":
        return pd.to_datetime(series, format="%Y-%m-%d", errors="coerce")
    if typ == "timestamp":
        return pd.to_datetime(series, format=TS_FORMAT, errors="coerce", utc=True)
    if typ == "boolean":
        return series.astype(str).str.lower().map({"true": True, "false": False})
    raise ValueError(f"unknown type {typ!r}")


def _sample(df: pd.DataFrame, mask: pd.Series, cols: list[str], n: int = 5) -> list:
    keep = [c for c in cols if c in df.columns]
    return df.loc[mask, keep].head(n).astype(str).to_dict("records")


def validate(contract: dict, df: pd.DataFrame, as_of: datetime,
             refs: dict[str, pd.DataFrame]) -> list[Violation]:
    v: list[Violation] = []
    schema = contract["schema"]
    cols = {c["name"]: c for c in schema["columns"]}
    pk = schema.get("primary_key", [])

    # 1. Schema shape --------------------------------------------------------
    for name in cols:
        if name not in df.columns:
            v.append(Violation("schema.missing_column", f"required column '{name}' is missing", name))
    if schema.get("strict", True):
        for name in df.columns:
            if name not in cols:
                v.append(Violation("schema.undeclared_column",
                                   f"column '{name}' is not declared in the contract", name))

    parsed: dict[str, pd.Series] = {}
    for name, spec in cols.items():
        if name not in df.columns:
            continue
        raw = df[name]
        p = _parse(raw, spec["type"])
        parsed[name] = p
        id_cols = list(dict.fromkeys(pk + [name]))

        # 2. Types -----------------------------------------------------------
        bad_type = raw.notna() & p.isna()
        if bad_type.any():
            v.append(Violation("schema.type", f"'{name}' has values that are not {spec['type']}",
                               name, int(bad_type.sum()), _sample(df, bad_type, id_cols)))
        # 3. Nullability -----------------------------------------------------
        if not spec.get("nullable", True):
            nulls = raw.isna()
            if nulls.any():
                v.append(Violation("nullability", f"'{name}' is declared NOT NULL",
                                   name, int(nulls.sum()), _sample(df, nulls, id_cols)))
        # 4. Uniqueness ------------------------------------------------------
        if spec.get("unique"):
            dup = raw.notna() & raw.duplicated(keep=False)
            if dup.any():
                v.append(Violation("uniqueness", f"'{name}' must be unique",
                                   name, int(dup.sum()), _sample(df, dup, id_cols)))
        # 5. Pattern ---------------------------------------------------------
        if "pattern" in spec:
            rx = re.compile(spec["pattern"])
            bad = raw.notna() & ~raw.astype(str).map(lambda s: bool(rx.fullmatch(s)))
            if bad.any():
                v.append(Violation("allowed.pattern", f"'{name}' must match {spec['pattern']}",
                                   name, int(bad.sum()), _sample(df, bad, id_cols)))
        # 6. Allowed values --------------------------------------------------
        if "allowed_values" in spec:
            bad = raw.notna() & ~raw.isin(spec["allowed_values"])
            if bad.any():
                v.append(Violation("allowed.values", f"'{name}' must be one of {spec['allowed_values']}",
                                   name, int(bad.sum()), _sample(df, bad, id_cols)))
        # 7. Ranges ----------------------------------------------------------
        if "range" in spec:
            lo, hi = spec["range"].get("min"), spec["range"].get("max")
            if spec["type"] == "date":
                conv = lambda x: pd.Timestamp(as_of.date()) if x == "$as_of" else pd.Timestamp(x)
            else:
                conv = float
            bad = pd.Series(False, index=df.index)
            if lo is not None:
                bad |= p < conv(lo)
            if hi is not None:
                bad |= p > conv(hi)
            if bad.any():
                v.append(Violation("allowed.range", f"'{name}' must be within [{lo}, {hi}]",
                                   name, int(bad.sum()), _sample(df, bad, id_cols)))
        # 8. Referential integrity ------------------------------------------
        ref = spec.get("references")
        if ref and ref["dataset"] in refs:
            parent = refs[ref["dataset"]]
            if ref.get("filter"):
                parent = parent[parent[ref["filter"]].astype(str).str.lower() == "true"]
            orphan = raw.notna() & ~raw.isin(parent[ref["column"]])
            if orphan.any():
                v.append(Violation("referential", f"'{name}' has no match in {ref['dataset']}.{ref['column']}",
                                   name, int(orphan.sum()), _sample(df, orphan, id_cols)))

    # 9. Row-level rules ----------------------------------------------------
    for rule in contract.get("row_rules", []):
        try:
            ok = eval(rule["expression"], {"__builtins__": {}}, dict(parsed))  # noqa: S307 - repo-owned, CODEOWNERS-protected
            bad = ~ok.fillna(False).astype(bool)
        except (KeyError, NameError, TypeError) as exc:
            v.append(Violation("row_rule", f"{rule['id']}: could not evaluate ({exc})"))
            continue
        if bad.any():
            v.append(Violation("row_rule", f"{rule['id']}: {rule['description']}", None,
                               int(bad.sum()), _sample(df, bad, list(df.columns)[:6])))

    # 10. Freshness & volume ------------------------------------------------
    q = contract.get("quality", {})
    fresh = q.get("freshness")
    if fresh and fresh["column"] in parsed:
        latest = parsed[fresh["column"]].max()
        if pd.isna(latest):
            v.append(Violation("freshness", "no parseable timestamps to assess freshness", fresh["column"]))
        else:
            age_h = (pd.Timestamp(as_of) - latest).total_seconds() / 3600
            if age_h > fresh["max_age_hours"]:
                v.append(Violation("freshness",
                                   f"newest {fresh['column']} is {age_h:.1f}h old (SLA {fresh['max_age_hours']}h)",
                                   fresh["column"]))
            skew = fresh.get("max_future_skew_minutes", 0)
            if -age_h * 60 > skew:
                v.append(Violation("freshness",
                                   f"newest {fresh['column']} is {-age_h * 60:.0f} min in the future",
                                   fresh["column"]))
    vol = q.get("volume")
    if vol and not (vol.get("min_rows", 0) <= len(df) <= vol.get("max_rows", float("inf"))):
        v.append(Violation("volume", f"{len(df)} rows outside [{vol.get('min_rows')}, {vol.get('max_rows')}]"))
    return v


# --------------------------------------------------------------------------- #
# diff (breaking-change policy)
# --------------------------------------------------------------------------- #
def _semver(s: str) -> tuple[int, int, int]:
    return tuple(int(x) for x in str(s).split("."))  # type: ignore[return-value]


def classify_changes(base: dict, head: dict) -> list[tuple[str, str]]:
    """Return [(change_kind, detail)] between two contract versions."""
    changes = []
    bcols = {c["name"]: c for c in base["schema"]["columns"]}
    hcols = {c["name"]: c for c in head["schema"]["columns"]}
    for n in bcols.keys() - hcols.keys():
        changes.append(("column_removed", n))
    for n in hcols.keys() - bcols.keys():
        changes.append(("column_added", n))
    for n in bcols.keys() & hcols.keys():
        b, h = bcols[n], hcols[n]
        if b["type"] != h["type"]:
            changes.append(("column_type_changed", f"{n}: {b['type']} -> {h['type']}"))
        if b.get("pattern") != h.get("pattern"):
            changes.append(("column_pattern_changed", n))
        bn, hn = b.get("nullable", True), h.get("nullable", True)
        if not bn and hn:
            changes.append(("column_made_nullable", n))
        if bn and not hn:
            changes.append(("column_made_required", n))
        bv, hv = set(b.get("allowed_values") or []), set(h.get("allowed_values") or [])
        if b.get("allowed_values") and not h.get("allowed_values"):
            changes.append(("allowed_value_added", f"{n}: constraint removed"))
        elif hv - bv and b.get("allowed_values"):
            changes.append(("allowed_value_added", f"{n}: {sorted(hv - bv)}"))
        if bv - hv and h.get("allowed_values"):
            changes.append(("allowed_value_removed", f"{n}: {sorted(bv - hv)}"))
        br, hr = b.get("range") or {}, h.get("range") or {}
        for bound, wider in (("min", lambda x, y: y < x), ("max", lambda x, y: y > x)):
            x, y = br.get(bound), hr.get(bound)
            if x == y:
                continue
            if y is None or (x is not None and "$" not in str(x) + str(y) and wider(float(x), float(y))):
                changes.append(("range_widened", f"{n}.{bound}: {x} -> {y}"))
            else:
                changes.append(("range_narrowed", f"{n}.{bound}: {x} -> {y}"))
    if base["schema"].get("primary_key") != head["schema"].get("primary_key"):
        changes.append(("primary_key_changed", f"{base['schema'].get('primary_key')} -> {head['schema'].get('primary_key')}"))
    bf = (base.get("quality", {}).get("freshness") or {}).get("max_age_hours")
    hf = (head.get("quality", {}).get("freshness") or {}).get("max_age_hours")
    if bf != hf:
        loosened = hf is None or (bf is not None and hf > bf)
        changes.append(("freshness_sla_loosened" if loosened else "freshness_sla_tightened", f"{bf}h -> {hf}h"))
    if not changes:
        strip = lambda c: {k: v for k, v in c.items() if k not in ("version", "change_approvals")}
        if strip(base) != strip(head):
            changes.append(("documentation", "non-structural edit"))
    return changes


def check_diff(base: dict, head: dict) -> tuple[list[Violation], list[tuple[str, str, str]]]:
    policy = head["breaking_change_policy"]
    breaking, non_breaking = set(policy["breaking"]), set(policy["non_breaking"])
    changes = classify_changes(base, head)
    rows = [(kind, detail, "BREAKING" if kind in breaking else
             "non-breaking" if kind in non_breaking else "patch") for kind, detail in changes]
    v: list[Violation] = []
    if not changes:
        return v, rows

    bv, hv = _semver(base["version"]), _semver(head["version"])
    if hv <= bv:
        v.append(Violation("policy.version_bump",
                           f"contract changed but version did not increase ({base['version']} -> {head['version']})"))
    if any(r[2] == "BREAKING" for r in rows):
        if hv[0] <= bv[0]:
            v.append(Violation("policy.major_bump_required",
                               f"breaking change requires a MAJOR version bump ({base['version']} -> {head['version']})"))
        approved = {a.get("consumer") for a in head.get("change_approvals") or []
                    if str(a.get("version")) == str(head["version"])}
        missing = [c["id"] for c in head["consumers"] if c["id"] not in approved]
        if missing:
            v.append(Violation("policy.consumer_signoff",
                               f"breaking change lacks sign-off from consumers: {missing} "
                               f"(add change_approvals entries for version {head['version']})"))
    elif any(r[2] == "non-breaking" for r in rows) and hv[:2] <= bv[:2]:
        v.append(Violation("policy.minor_bump_required",
                           f"non-breaking schema change requires at least a MINOR bump "
                           f"({base['version']} -> {head['version']})"))
    return v, rows


# --------------------------------------------------------------------------- #
# reporting
# --------------------------------------------------------------------------- #
def _report(title: str, violations: list[Violation], extra_md: str = "") -> None:
    status = "FAIL" if violations else "PASS"
    print(f"\n{title}: {status} ({len(violations)} violation{'s' * (len(violations) != 1)})")
    for x in violations:
        rows = f" [{x.failing_rows} rows]" if x.failing_rows else ""
        print(f"  x {x.check:<28} {x.message}{rows}")
        for s in x.sample[:3]:
            print(f"      e.g. {s}")
        if os.environ.get("GITHUB_ACTIONS"):
            print(f"::error title=Contract {x.check}::{x.message}{rows}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(f"### {title}: {'❌' if violations else '✅'} {status}\n\n{extra_md}")
            if violations:
                fh.write("| check | column | rows | message |\n|---|---|---|---|\n")
                for x in violations:
                    fh.write(f"| `{x.check}` | {x.column or ''} | {x.failing_rows or ''} | {x.message} |\n")
            fh.write("\n")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="mode", required=True)
    pv = sub.add_parser("validate")
    pv.add_argument("--contract", required=True, type=Path)
    pv.add_argument("--data", required=True, type=Path)
    pv.add_argument("--ref", action="append", default=[], help="dataset=path for references checks")
    pv.add_argument("--as-of", help="UTC time to judge freshness against (default: now)")
    pv.add_argument("--report", type=Path, help="write a JSON report here")
    pd_ = sub.add_parser("diff")
    pd_.add_argument("--base", required=True, type=Path)
    pd_.add_argument("--head", required=True, type=Path)
    args = p.parse_args(argv)

    if args.mode == "validate":
        contract = yaml.safe_load(args.contract.read_text(encoding="utf-8"))
        if not args.data.exists():
            print(f"data file not found: {args.data}", file=sys.stderr)
            return 2
        as_of = (datetime.fromisoformat(args.as_of.replace("Z", "+00:00")) if args.as_of
                 else datetime.now(timezone.utc))
        if as_of.tzinfo is None:
            as_of = as_of.replace(tzinfo=timezone.utc)
        refs = {}
        for r in args.ref:
            name, path = r.split("=", 1)
            refs[name] = pd.read_csv(path)
        df = pd.read_csv(args.data, dtype=str)
        violations = validate(contract, df, as_of, refs)
        _report(f"Contract {contract['contract_id']} v{contract['version']} vs {args.data}", violations,
                f"{len(df):,} rows checked as of {as_of:%Y-%m-%d %H:%M} UTC\n\n")
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps({
                "contract_id": contract["contract_id"], "version": contract["version"],
                "data": str(args.data), "rows": len(df), "as_of": as_of.isoformat(),
                "passed": not violations, "violations": [asdict(x) for x in violations]}, indent=2))
        return 1 if violations else 0

    base = yaml.safe_load(args.base.read_text(encoding="utf-8"))
    head = yaml.safe_load(args.head.read_text(encoding="utf-8"))
    violations, rows = check_diff(base, head)
    print(f"Contract change {base['version']} -> {head['version']}:")
    for kind, detail, sev in rows or [("none", "no changes", "-")]:
        print(f"  {sev:<13}{kind:<26}{detail}")
    md = "".join(f"- **{sev}** `{kind}` {detail}\n" for kind, detail, sev in rows) + "\n"
    _report(f"Contract compatibility {base['version']} -> {head['version']}", violations, md)
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
