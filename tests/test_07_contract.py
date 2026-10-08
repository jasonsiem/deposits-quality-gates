"""Layer 7 -- the accounts data contract, via the same validator CI runs.

Runs the validator in-process on the produced table, and unit-tests the
breaking-change policy so a weakened policy cannot slip through either.
"""
import copy
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from contracts.validate_contract import check_diff, validate


@pytest.fixture(scope="session")
def refs(staging):
    return {"staging.customers": staging["customers"], "staging.dim_branch": staging["dim_branch"]}


@pytest.mark.gate
def test_staging_accounts_satisfies_contract(data_dir, contract, refs):
    df = pd.read_csv(data_dir / "staging" / "accounts.csv", dtype=str)
    violations = validate(contract, df, datetime.now(timezone.utc), refs)
    assert not violations, "\n".join(f"{v.check}: {v.message} [{v.failing_rows}]" for v in violations)


@pytest.mark.detection
def test_raw_accounts_violate_contract_as_planted(data_dir, contract, refs):
    df = pd.read_csv(data_dir / "raw" / "accounts.csv", dtype=str)
    checks = {(v.check, v.column) for v in validate(contract, df, datetime.now(timezone.utc), refs)}
    assert checks == {("uniqueness", "account_id"), ("referential", "customer_id"),
                      ("referential", "branch_id"), ("nullability", "product_type"),
                      ("allowed.range", "interest_rate")}


@pytest.mark.detection
def test_stale_extract_breaches_freshness_sla(data_dir, contract, refs):
    df = pd.read_csv(data_dir / "staging" / "accounts.csv", dtype=str)
    three_days_later = datetime.now(timezone.utc) + timedelta(days=3)
    checks = {v.check for v in validate(contract, df, three_days_later, refs)}
    assert "freshness" in checks


# ---- breaking-change policy ------------------------------------------------
def _cols(c):
    return {col["name"]: col for col in c["schema"]["columns"]}


@pytest.mark.gate
def test_policy_blocks_unversioned_breaking_change(contract):
    head = copy.deepcopy(contract)
    _cols(head)["branch_id"]["nullable"] = True
    violations, rows = check_diff(contract, head)
    assert ("column_made_nullable", "branch_id", "BREAKING") in rows
    assert {v.check for v in violations} >= {"policy.version_bump", "policy.major_bump_required",
                                              "policy.consumer_signoff"}


@pytest.mark.gate
def test_policy_accepts_breaking_change_with_major_bump_and_signoff(contract):
    head = copy.deepcopy(contract)
    head["schema"]["columns"] = [c for c in head["schema"]["columns"] if c["name"] != "currency"]
    head["version"] = "2.0.0"
    head["change_approvals"] = [{"version": "2.0.0", "consumer": c["id"]} for c in head["consumers"]]
    violations, rows = check_diff(contract, head)
    assert rows[0][2] == "BREAKING" and not violations


@pytest.mark.gate
def test_policy_additive_column_needs_minor_bump(contract):
    head = copy.deepcopy(contract)
    head["schema"]["columns"].append({"name": "servicing_branch_id", "type": "string", "nullable": True})
    assert check_diff(contract, head)[0], "patch-level version on a schema change should fail"
    head["version"] = "1.1.0"
    assert not check_diff(contract, head)[0]


@pytest.mark.gate
@pytest.mark.parametrize("mutate,kind", [
    (lambda c: _cols(c)["interest_rate"]["range"].update(max=10.0), "range_widened"),
    (lambda c: _cols(c)["account_status"]["allowed_values"].append("FROZEN"), "allowed_value_added"),
    (lambda c: _cols(c)["interest_rate"].update(type="string"), "column_type_changed"),
    (lambda c: c["quality"]["freshness"].update(max_age_hours=48), "freshness_sla_loosened"),
], ids=["range_widened", "enum_added", "type_changed", "sla_loosened"])
def test_policy_classifies_breaking_changes(contract, mutate, kind):
    head = copy.deepcopy(contract)
    mutate(head)
    _, rows = check_diff(contract, head)
    assert (kind, "BREAKING") in {(k, s) for k, _, s in rows}
