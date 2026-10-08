"""Layer 1 -- schema and types.

A schema failure is the earliest and cheapest signal: the producer changed
the *shape* of what it ships. Nothing downstream can be trusted until this
is green, so it runs first.
"""
import pytest

from quality import schemas
from quality.checks import check_schema

NON_CONTRACT_TABLES = [
    ("raw", "branch_reference", schemas.BRANCH_REFERENCE),
    ("raw", "customers", schemas.CUSTOMERS),
    ("raw", "daily_balances", schemas.DAILY_BALANCES),
    ("staging", "dim_branch", schemas.BRANCH_REFERENCE),
    ("staging", "customers", schemas.CUSTOMERS),
    ("staging", "daily_balances", schemas.DAILY_BALANCES),
    ("marts", "fct_deposits_daily_branch", schemas.FCT_DEPOSITS_DAILY_BRANCH),
]


@pytest.mark.gate
@pytest.mark.parametrize("layer,table,expected", NON_CONTRACT_TABLES,
                         ids=[f"{l}.{t}" for l, t, _ in NON_CONTRACT_TABLES])
def test_table_schema(request, layer, table, expected):
    df = request.getfixturevalue(layer)[table]
    problems = check_schema(df, expected)
    assert not problems, f"{layer}.{table} schema drift: {problems}"


@pytest.mark.gate
def test_staging_accounts_matches_contract_schema(staging, contract_types):
    """Accounts schema comes from the contract, not a second hand-kept copy."""
    problems = check_schema(staging["accounts"], contract_types)
    assert not problems, f"staging.accounts drifted from contract: {problems}"


@pytest.mark.detection
def test_schema_check_detects_drift(staging, contract_types):
    """Sanity: a renamed column and a stray column are both caught."""
    drifted = staging["accounts"].rename(columns={"branch_id": "servicing_branch_id"})
    problems = check_schema(drifted, contract_types)
    assert "missing column 'branch_id'" in problems
    assert "undeclared column 'servicing_branch_id'" in problems
