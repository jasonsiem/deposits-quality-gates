"""Layer 5 -- business rules.

BR-01: flag any account whose daily ledger balance moves more than 300%
day over day. A flag is a *review* signal, not a data error -- a real $2M
wire into a $400k money-market account can trip it. So the gate has two parts:
  * the rule must flag exactly the right accounts (no misses, no false alarms)
  * the share of flagged accounts must stay inside an anomaly budget. One or
    two flags is customer behaviour; dozens at once is a broken feed.
"""
import pandas as pd
import pytest

from quality.checks import check_range, flag_balance_movements
from tests.conftest import fmt

ANOMALY_BUDGET = 0.01  # max share of active accounts flagged in one load


# ---- unit tests on the rule's edges ---------------------------------------
def _series(values, account="ACC0000001"):
    days = pd.date_range("2026-09-01", periods=len(values)).strftime("%Y-%m-%d")
    return pd.DataFrame({"account_id": account, "balance_date": days, "ledger_balance": values})


@pytest.mark.gate
@pytest.mark.parametrize("values,flagged", [
    ([1000, 4000.00], False),    # exactly +300%  -> not MORE than 300%
    ([1000, 4000.01], True),     # just over
    ([1000, 10000], True),       # decimal-shift fat finger
    ([10000, 1000], False),      # -90% is large but can never exceed 300%
    ([1000, -3500], True),       # sign flip: |-3500-1000|/1000 = 450%
    ([0.10, 1.50], False),       # near-empty account: 1,400% raw, 140% against the $1 floor
], ids=["exactly_300", "just_over", "x10", "drop_90", "sign_flip", "near_zero_floor"])
def test_br01_edges(values, flagged):
    assert (not flag_balance_movements(_series(values)).empty) == flagged


@pytest.mark.gate
def test_br01_uses_prior_available_day_across_gaps():
    df = _series([1000, None, 5000])  # null row quarantined; jump must still be seen
    out = flag_balance_movements(df)
    assert len(out) == 1 and out.iloc[0].prior_balance == 1000


# ---- the rule against the generated data -----------------------------------
@pytest.mark.detection
def test_br01_flags_exactly_the_planted_spikes(staging, manifest):
    flagged = flag_balance_movements(staging["daily_balances"])
    m = manifest["daily_balances"]
    assert sorted(flagged.account_id.unique()) == m["spike_account_ids"], fmt(flagged)
    assert dict(zip(flagged.account_id, flagged.balance_date)) == m["spike_days"]


@pytest.mark.detection
def test_br01_does_not_flag_large_but_legitimate_moves(staging, manifest):
    flagged = set(flag_balance_movements(staging["daily_balances"]).account_id)
    m = manifest["daily_balances"]
    assert not flagged & set(m["near_miss_account_ids"]), "+250% move was flagged"
    assert not flagged & set(m["exact_300pct_account_ids"]), "exactly +300% was flagged"


@pytest.mark.gate
def test_br01_within_anomaly_budget(staging):
    bal = staging["daily_balances"]
    flagged = flag_balance_movements(bal)
    share = flagged.account_id.nunique() / bal.account_id.nunique()
    assert share <= ANOMALY_BUDGET, (
        f"{share:.2%} of accounts moved >300% DoD (budget {ANOMALY_BUDGET:.0%}). "
        "This many at once points at the feed, not at customers. " + fmt(flagged))


@pytest.mark.gate
def test_br01_review_mart_matches_rule(staging, marts):
    expected = flag_balance_movements(staging["daily_balances"])
    review = marts["balance_movement_review"]
    assert sorted(review.account_id) == sorted(expected.account_id)


@pytest.mark.gate
def test_interest_rate_in_contract_range(staging, contract):
    spec = next(c for c in contract["schema"]["columns"] if c["name"] == "interest_rate")
    bad = check_range(staging["accounts"], "interest_rate", spec["range"]["min"], spec["range"]["max"])
    assert bad.empty, "interest_rate outside contract range (percent vs decimal?) -- " + fmt(bad)
