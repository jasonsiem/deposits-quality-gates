"""Layer 3 -- referential relationships.

An orphan is a child row whose parent does not exist. With an inner join it
silently disappears (understated totals); with a left join it lands in an
'Unknown' bucket. Either way the number in the packet is wrong.
"""
import pytest

from quality.checks import check_relationship
from tests.conftest import current_branches, fmt


@pytest.mark.detection
def test_detects_accounts_with_unknown_customer(raw, manifest):
    orphans = check_relationship(raw["accounts"], "customer_id", raw["customers"], "customer_id")
    assert sorted(orphans.account_id) == manifest["accounts"]["orphan_customer_account_ids"]


@pytest.mark.detection
def test_detects_accounts_with_unknown_branch(raw, manifest):
    orphans = check_relationship(raw["accounts"], "branch_id",
                                 current_branches(raw["branch_reference"]), "branch_id")
    assert sorted(orphans.account_id) == manifest["accounts"]["orphan_branch_account_ids"]


@pytest.mark.detection
def test_detects_balances_for_unknown_accounts(raw, manifest):
    orphans = check_relationship(raw["daily_balances"], "account_id", raw["accounts"], "account_id")
    assert sorted(orphans.account_id.unique()) == manifest["daily_balances"]["orphan_account_ids"]
    assert len(orphans) == manifest["daily_balances"]["orphan_rows"]


@pytest.mark.detection
def test_detects_customers_with_unknown_home_branch(raw, manifest):
    orphans = check_relationship(raw["customers"], "home_branch_id",
                                 current_branches(raw["branch_reference"]), "branch_id")
    assert sorted(orphans.customer_id) == manifest["customers"]["orphan_home_branch_customer_ids"]


RELATIONSHIPS = [
    ("accounts", "customer_id", "customers", "customer_id"),
    ("accounts", "branch_id", "dim_branch[current]", "branch_id"),
    ("daily_balances", "account_id", "accounts", "account_id"),
    ("customers", "home_branch_id", "dim_branch[current]", "branch_id"),
]


@pytest.mark.gate
@pytest.mark.parametrize("child,fk,parent,pk", RELATIONSHIPS,
                         ids=[f"{c}.{f}->{p}" for c, f, p, _ in RELATIONSHIPS])
def test_no_orphans_in_staging(staging, child, fk, parent, pk):
    parent_df = (current_branches(staging["dim_branch"]) if parent == "dim_branch[current]"
                 else staging[parent])
    orphans = check_relationship(staging[child], fk, parent_df, pk)
    assert orphans.empty, f"staging.{child}.{fk} has orphans vs {parent}.{pk} -- " + fmt(orphans)
