"""Reusable data-quality checks.

Every check returns the *offending rows* (an empty frame means pass) rather
than a bare boolean, so a failing test can print exactly which records broke
the rule. That is what lets an on-call engineer go from "the check is red"
to "these 270 rows, all from 6 account IDs" in one step.
"""
from __future__ import annotations

import pandas as pd

# Logical type -> predicate on a pandas Series of non-null values.
_TYPE_CHECKS = {
    "string": lambda s: s.map(lambda v: isinstance(v, str)).all(),
    "integer": lambda s: pd.to_numeric(s, errors="coerce").notna().all()
    and (pd.to_numeric(s) % 1 == 0).all(),
    "decimal": lambda s: pd.to_numeric(s, errors="coerce").notna().all(),
    "boolean": lambda s: s.astype(str).str.lower().isin(["true", "false"]).all(),
    "date": lambda s: pd.to_datetime(s, format="%Y-%m-%d", errors="coerce").notna().all(),
    "timestamp": lambda s: pd.to_datetime(s, format="%Y-%m-%dT%H:%M:%SZ", errors="coerce").notna().all(),
}


def check_schema(df: pd.DataFrame, expected: dict[str, str], strict: bool = True) -> list[str]:
    """Compare columns and logical types against ``expected`` {column: type}.

    Returns human-readable problems; empty list means the schema matches.
    """
    problems = []
    missing = [c for c in expected if c not in df.columns]
    problems += [f"missing column '{c}'" for c in missing]
    if strict:
        problems += [f"undeclared column '{c}'" for c in df.columns if c not in expected]
    for col, typ in expected.items():
        if col in missing:
            continue
        values = df[col].dropna()
        if len(values) and not _TYPE_CHECKS[typ](values):
            problems.append(f"column '{col}' is not all {typ}")
    return problems


def check_unique(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Rows whose key appears more than once (all copies are returned)."""
    return df[df.duplicated(keys, keep=False)].sort_values(keys)


def check_not_null(df: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Rows with a null in any of ``columns``."""
    return df[df[columns].isna().any(axis=1)]


def check_relationship(child: pd.DataFrame, child_key: str,
                       parent: pd.DataFrame, parent_key: str) -> pd.DataFrame:
    """Child rows whose foreign key has no matching parent (orphans).

    Null foreign keys are a not-null problem, not a relationship problem,
    so they are excluded here and reported by ``check_not_null`` instead.
    """
    fk = child[child_key]
    return child[fk.notna() & ~fk.isin(parent[parent_key])]


def check_accepted_values(df: pd.DataFrame, column: str, allowed: list) -> pd.DataFrame:
    s = df[column]
    return df[s.notna() & ~s.isin(allowed)]


def check_range(df: pd.DataFrame, column: str, minimum=None, maximum=None) -> pd.DataFrame:
    s = pd.to_numeric(df[column], errors="coerce")
    bad = pd.Series(False, index=df.index)
    if minimum is not None:
        bad |= s < minimum
    if maximum is not None:
        bad |= s > maximum
    return df[bad]


def flag_balance_movements(balances: pd.DataFrame, threshold: float = 3.0,
                           floor: float = 1.00) -> pd.DataFrame:
    """Business rule BR-01: flag any account whose ledger balance moves more
    than 300% (threshold=3.0) day over day.

    pct_move = |today - prior| / max(|prior|, floor)

    * "More than" is strict: exactly +300% is not flagged.
    * ``floor`` stops a $0.02 -> $50 move on a near-empty account from reading
      as a 250,000% swing; below $1 the ratio is meaningless.
    * The prior value is the previous *available* day for that account, so a
      quarantined null row does not hide a jump.
    """
    b = balances.dropna(subset=["ledger_balance"]).sort_values(["account_id", "balance_date"]).copy()
    b["prior_balance"] = b.groupby("account_id")["ledger_balance"].shift(1)
    b = b.dropna(subset=["prior_balance"])
    denom = b["prior_balance"].abs().clip(lower=floor)
    b["pct_move"] = ((b["ledger_balance"] - b["prior_balance"]).abs() / denom).round(6)
    flagged = b[b["pct_move"] > threshold]
    return flagged[["account_id", "balance_date", "prior_balance", "ledger_balance", "pct_move"]]


def check_join_fanout(left: pd.DataFrame, joined: pd.DataFrame) -> int:
    """Rows added by a join that should have been many-to-one. 0 means no fan-out."""
    return len(joined) - len(left)
