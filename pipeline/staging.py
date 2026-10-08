"""Raw -> staging. Cleans what can be cleaned, quarantines what cannot.

Nothing is silently dropped: every row that does not make it to staging is
written to data/quarantine/<table>.csv with a ``quarantine_reason``. The
quarantine files are the reconciling items between the raw extract and the
numbers that reach the CFO packet.
"""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pandas as pd

ACCOUNT_REQUIRED = ["account_id", "customer_id", "branch_id", "product_type",
                    "account_status", "open_date", "interest_rate", "currency", "last_updated_at"]
MAX_INTEREST_RATE = 0.10


def _quarantine(frames: list[pd.DataFrame], df: pd.DataFrame, mask: pd.Series, reason: str) -> pd.DataFrame:
    if mask.any():
        frames.append(df[mask].assign(quarantine_reason=reason))
    return df[~mask]


def stage_branches(raw: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """SCD2 branch reference. Repairs branches with more than one current row
    by keeping the latest ``effective_from`` as current and closing the rest."""
    df = raw.copy()
    df["is_current"] = df["is_current"].astype(str).str.lower() == "true"
    df["effective_from"] = pd.to_datetime(df["effective_from"]).dt.date
    df["effective_to"] = pd.to_datetime(df["effective_to"]).dt.date

    repaired = []
    current = df[df.is_current]
    for bid, grp in current.groupby("branch_id"):
        if len(grp) < 2:
            continue
        keep = grp["effective_from"].idxmax()
        for idx in grp.index.drop(keep):
            df.loc[idx, "is_current"] = False
            df.loc[idx, "effective_to"] = df.loc[keep, "effective_from"] - timedelta(days=1)
            repaired.append(df.loc[[idx]].assign(quarantine_reason="repaired_double_current_row"))
    df["effective_to"] = df["effective_to"].astype(object).where(df["effective_to"].notna(), None)
    return df, pd.concat(repaired) if repaired else pd.DataFrame()


def stage_customers(raw: pd.DataFrame, branches: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    q: list[pd.DataFrame] = []
    df = _quarantine(q, raw, raw.duplicated("customer_id", keep="first"), "duplicate_customer_id")
    df = _quarantine(q, df, df[["customer_id", "home_branch_id", "kyc_status"]].isna().any(axis=1),
                     "null_required_field")
    current_branches = branches.loc[branches.is_current, "branch_id"]
    df = _quarantine(q, df, ~df.home_branch_id.isin(current_branches), "orphan_home_branch_id")
    return df.reset_index(drop=True), pd.concat(q) if q else pd.DataFrame()


def stage_accounts(raw: pd.DataFrame, customers: pd.DataFrame, branches: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    q: list[pd.DataFrame] = []
    df = raw.sort_values("last_updated_at", ascending=False)

    # Duplicate key: keep the most recently updated version of each account.
    stale = df.duplicated("account_id", keep="first")
    df = _quarantine(q, df, stale, "superseded_duplicate_account_id")

    df = _quarantine(q, df, df[ACCOUNT_REQUIRED].isna().any(axis=1), "null_required_field")
    df = _quarantine(q, df, ~df.customer_id.isin(customers.customer_id), "orphan_customer_id")
    current_branches = branches.loc[branches.is_current, "branch_id"]
    df = _quarantine(q, df, ~df.branch_id.isin(current_branches), "orphan_branch_id")
    rate = pd.to_numeric(df.interest_rate, errors="coerce")
    df = _quarantine(q, df, (rate < 0) | (rate > MAX_INTEREST_RATE), "interest_rate_out_of_range")

    # Align with core-banking v12 API naming: the branch on the account is the
    # *servicing* branch, and rates are published in percent (4.25 not 0.0425).
    df = df.rename(columns={"branch_id": "servicing_branch_id"})
    df["interest_rate"] = (pd.to_numeric(df["interest_rate"]) * 100).round(2)

    return df.sort_values("account_id").reset_index(drop=True), pd.concat(q) if q else pd.DataFrame()


def stage_balances(raw: pd.DataFrame, raw_accounts: pd.DataFrame,
                   staged_accounts: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    q: list[pd.DataFrame] = []
    df = raw

    # Exact re-delivery of the same row is safe to collapse.
    df = _quarantine(q, df, df.duplicated(keep="first"), "redelivered_duplicate_row")
    # Same key, different values: we cannot know which is right -> quarantine all copies.
    df = _quarantine(q, df, df.duplicated(["account_id", "balance_date"], keep=False), "conflicting_duplicate_key")
    df = _quarantine(q, df, df.ledger_balance.isna(), "null_ledger_balance")
    df = _quarantine(q, df, ~df.account_id.isin(raw_accounts.account_id), "orphan_account_id")
    df = _quarantine(q, df, ~df.account_id.isin(staged_accounts.account_id), "parent_account_quarantined")

    return (df.sort_values(["account_id", "balance_date"]).reset_index(drop=True),
            pd.concat(q) if q else pd.DataFrame())


def run(raw_dir: Path, staging_dir: Path, quarantine_dir: Path) -> dict[str, int]:
    raw_branches = pd.read_csv(raw_dir / "branch_reference.csv")
    raw_customers = pd.read_csv(raw_dir / "customers.csv")
    raw_accounts = pd.read_csv(raw_dir / "accounts.csv")
    raw_balances = pd.read_csv(raw_dir / "daily_balances.csv")

    branches, q_branches = stage_branches(raw_branches)
    customers, q_customers = stage_customers(raw_customers, branches)
    accounts, q_accounts = stage_accounts(raw_accounts, customers, branches)
    balances, q_balances = stage_balances(raw_balances, raw_accounts, accounts)

    staging_dir.mkdir(parents=True, exist_ok=True)
    quarantine_dir.mkdir(parents=True, exist_ok=True)
    branches.to_csv(staging_dir / "dim_branch.csv", index=False)
    customers.to_csv(staging_dir / "customers.csv", index=False)
    accounts.to_csv(staging_dir / "accounts.csv", index=False)
    balances.to_csv(staging_dir / "daily_balances.csv", index=False)
    for name, qdf in [("branch_reference", q_branches), ("customers", q_customers), ("accounts", q_accounts), ("daily_balances", q_balances)]:
        qdf.to_csv(quarantine_dir / f"{name}.csv", index=False)

    return {"dim_branch": len(branches), "accounts": len(accounts), "daily_balances": len(balances),
            "customers": len(customers), "quarantined_customers": len(q_customers),
            "quarantined_accounts": len(q_accounts), "quarantined_balances": len(q_balances),
            "repaired_branch_rows": len(q_branches)}
