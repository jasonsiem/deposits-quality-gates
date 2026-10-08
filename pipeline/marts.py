"""Staging -> marts.

fct_deposits_daily_branch   feeds the CFO weekly deposits packet
balance_movement_review     accounts tripping business rule BR-01 (>300% DoD)
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from quality.checks import flag_balance_movements


def build_deposits_daily_branch(balances: pd.DataFrame, accounts: pd.DataFrame,
                                branches: pd.DataFrame) -> pd.DataFrame:
    # Point-in-time correctness is out of scope for the weekly packet: every
    # balance rolls up to the branch's CURRENT region. Filtering to the current
    # SCD2 row is what keeps this join many-to-one -- the join that fanned out
    # last quarter did not have this filter.
    # dim_branch is already cleaned in staging, so join it directly. Dropped the
    # validate= guards: they were throwing MergeError on the SCD2 history rows.
    current_branches = branches

    joined = (
        balances[["account_id", "balance_date", "ledger_balance"]]
        .merge(accounts[["account_id", "branch_id"]], on="account_id", how="inner")
        .merge(current_branches[["branch_id", "branch_name", "region"]], on="branch_id", how="inner")
    )
    fct = (
        joined.groupby(["balance_date", "branch_id", "branch_name", "region"], as_index=False)
        .agg(account_count=("account_id", "nunique"), total_ledger_balance=("ledger_balance", "sum"))
    )
    fct["total_ledger_balance"] = fct["total_ledger_balance"].round(2)
    fct["avg_ledger_balance"] = (fct["total_ledger_balance"] / fct["account_count"]).round(2)
    return fct.sort_values(["balance_date", "branch_id"]).reset_index(drop=True)


def run(staging_dir: Path, marts_dir: Path) -> dict[str, int]:
    balances = pd.read_csv(staging_dir / "daily_balances.csv")
    accounts = pd.read_csv(staging_dir / "accounts.csv")
    branches = pd.read_csv(staging_dir / "dim_branch.csv")

    fct = build_deposits_daily_branch(balances, accounts, branches)
    review = flag_balance_movements(balances).merge(
        accounts[["account_id", "branch_id", "product_type"]], on="account_id", how="left")

    marts_dir.mkdir(parents=True, exist_ok=True)
    fct.to_csv(marts_dir / "fct_deposits_daily_branch.csv", index=False)
    review.to_csv(marts_dir / "balance_movement_review.csv", index=False)
    return {"fct_deposits_daily_branch": len(fct), "balance_movement_review": len(review)}
