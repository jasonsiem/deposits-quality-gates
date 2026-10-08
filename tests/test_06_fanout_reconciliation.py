"""Layer 6 -- join fan-out and reconciliation. The incident class.

Last quarter's failure: the deposits model joined balances to the branch
reference on branch_id alone. One branch had two 'current' rows, so every
balance at that branch was counted twice and average balances in the CFO
packet were overstated for eleven days.

No single-table test catches that -- each table looked fine on its own. What
catches it is checking the *output* against the *input*: every dollar in
staging balances must appear exactly once in the mart.
"""
import pandas as pd
import pytest

from pipeline.marts import build_deposits_daily_branch
from quality.checks import check_join_fanout


@pytest.mark.gate
def test_mart_total_reconciles_to_staging_balances(staging, marts):
    src = staging["daily_balances"].groupby("balance_date").ledger_balance.sum().round(2)
    mart = marts["fct_deposits_daily_branch"].groupby("balance_date").total_ledger_balance.sum().round(2)
    diff = (mart - src).abs()
    broken = diff[diff > 0.01 * len(staging["accounts"])]  # cent-rounding tolerance per account
    assert broken.empty, (
        "Mart total does not reconcile to staging balances -- rows were duplicated (fan-out) "
        f"or dropped by a join:\n{pd.DataFrame({'staging': src, 'mart': mart, 'diff': mart - src}).loc[broken.index].head(10)}")


@pytest.mark.gate
def test_mart_account_count_reconciles(staging, marts):
    src = staging["daily_balances"].groupby("balance_date").account_id.nunique()
    mart = marts["fct_deposits_daily_branch"].groupby("balance_date").account_count.sum()
    assert (src == mart).all(), "account_count per day does not match distinct accounts in staging"


@pytest.mark.gate
def test_balance_to_branch_join_is_many_to_one(staging):
    bal = staging["daily_balances"]
    acc = staging["accounts"][["account_id", "branch_id"]]
    cur = staging["dim_branch"][staging["dim_branch"].is_current.astype(str).str.lower() == "true"]
    joined = bal.merge(acc, on="account_id").merge(cur[["branch_id", "region"]], on="branch_id")
    assert check_join_fanout(bal, joined) == 0, "joining balances to branches added rows"


@pytest.mark.detection
def test_reconciliation_catches_the_original_incident(raw, staging):
    """Replay last quarter: build the mart against the UN-repaired branch
    reference (B017 has two current rows). The model's many_to_one guard must
    refuse; with the guard removed, the reconciliation must show the overstatement."""
    bad_branches = raw["branch_reference"]
    with pytest.raises(pd.errors.MergeError):
        build_deposits_daily_branch(staging["daily_balances"], staging["accounts"], bad_branches)

    cur = bad_branches[bad_branches.is_current.astype(str).str.lower() == "true"]
    fanned = staging["daily_balances"].merge(staging["accounts"][["account_id", "branch_id"]], on="account_id") \
        .merge(cur[["branch_id", "region"]], on="branch_id")
    extra = check_join_fanout(staging["daily_balances"], fanned)
    b017_rows = staging["daily_balances"].merge(staging["accounts"], on="account_id").query("branch_id == 'B017'")
    assert extra == len(b017_rows) > 0, "every B017 balance row should be duplicated exactly once"
