"""Layer 2 -- primary-key uniqueness.

Duplicate keys are the raw material of fan-out: a join is only many-to-one
if the right-hand key is unique. So uniqueness is tested on every table
that is ever joined *to*.
"""
import pytest

from quality.checks import check_unique
from tests.conftest import current_branches, fmt


# ---- detection: the checks find exactly what was planted ------------------
@pytest.mark.detection
def test_detects_duplicate_account_ids(raw, manifest):
    dups = check_unique(raw["accounts"], ["account_id"])
    assert sorted(dups.account_id.unique()) == manifest["accounts"]["duplicate_account_ids"]


@pytest.mark.detection
def test_detects_redelivered_balance_rows(raw, manifest):
    dups = check_unique(raw["daily_balances"], ["account_id", "balance_date"])
    # keep=False returns both copies of each duplicated key
    assert len(dups) == 2 * manifest["daily_balances"]["duplicate_key_rows"]
    assert set(dups.balance_date) == {manifest["daily_balances"]["redelivered_day"]}


@pytest.mark.detection
def test_detects_double_current_branch_row(raw, manifest):
    """The incident's root cause: two 'current' rows for one branch."""
    dups = check_unique(current_branches(raw["branch_reference"]), ["branch_id"])
    assert sorted(dups.branch_id.unique()) == manifest["branch_reference"]["double_current_branch_ids"]


# ---- gate: staging and marts are clean -------------------------------------
GATE_KEYS = [
    ("staging", "accounts", ["account_id"]),
    ("staging", "customers", ["customer_id"]),
    ("staging", "daily_balances", ["account_id", "balance_date"]),
    ("staging", "dim_branch", ["branch_id", "effective_from"]),
    ("marts", "fct_deposits_daily_branch", ["balance_date", "branch_id"]),
]


@pytest.mark.gate
@pytest.mark.parametrize("layer,table,keys", GATE_KEYS, ids=[f"{l}.{t}" for l, t, _ in GATE_KEYS])
def test_primary_key_unique(request, layer, table, keys):
    df = request.getfixturevalue(layer)[table]
    dups = check_unique(df, keys)
    assert dups.empty, f"{layer}.{table} PK {keys} not unique -- " + fmt(dups)


@pytest.mark.gate
def test_exactly_one_current_row_per_branch(staging):
    cur = current_branches(staging["dim_branch"])
    dups = check_unique(cur, ["branch_id"])
    assert dups.empty, "dim_branch has >1 current row per branch (join WILL fan out) -- " + fmt(dups)
    assert cur.branch_id.nunique() == 42, f"expected 42 current branches, found {cur.branch_id.nunique()}"
