"""Layer 4 -- not-null constraints.

Required columns for accounts are read from the contract (nullable: false),
so tightening or loosening the contract changes this test automatically.
"""
import pytest

from quality.checks import check_not_null
from tests.conftest import fmt


@pytest.mark.detection
def test_detects_null_product_type(raw, manifest):
    nulls = check_not_null(raw["accounts"], ["product_type"])
    assert sorted(nulls.account_id) == manifest["accounts"]["null_product_type_account_ids"]


@pytest.mark.detection
def test_detects_null_ledger_balance(raw, manifest):
    nulls = check_not_null(raw["daily_balances"], ["ledger_balance"])
    assert len(nulls) == manifest["daily_balances"]["null_ledger_rows"]


@pytest.mark.detection
def test_detects_null_kyc_status(raw, manifest):
    nulls = check_not_null(raw["customers"], ["kyc_status"])
    assert sorted(nulls.customer_id) == manifest["customers"]["null_kyc_status_customer_ids"]


@pytest.mark.gate
def test_contract_required_columns_not_null(staging, contract):
    required = [c["name"] for c in contract["schema"]["columns"] if not c.get("nullable", True)]
    nulls = check_not_null(staging["accounts"], required)
    assert nulls.empty, f"staging.accounts nulls in required {required} -- " + fmt(nulls)


REQUIRED = [
    ("daily_balances", ["account_id", "balance_date", "ledger_balance"]),
    ("customers", ["customer_id", "home_branch_id", "kyc_status"]),
    ("dim_branch", ["branch_id", "branch_name", "region", "effective_from", "is_current"]),
]


@pytest.mark.gate
@pytest.mark.parametrize("table,cols", REQUIRED, ids=[t for t, _ in REQUIRED])
def test_required_columns_not_null(staging, table, cols):
    nulls = check_not_null(staging[table], cols)
    assert nulls.empty, f"staging.{table} nulls in {cols} -- " + fmt(nulls)


@pytest.mark.gate
def test_mart_has_no_null_measures(marts):
    nulls = check_not_null(marts["fct_deposits_daily_branch"],
                           ["region", "total_ledger_balance", "avg_ledger_balance", "account_count"])
    assert nulls.empty, fmt(nulls)
