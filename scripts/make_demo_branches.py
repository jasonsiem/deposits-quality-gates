"""(Re)create the demo branches used in the recording, from the current main.

    python scripts/make_demo_branches.py

Creates, locally:
  demo/break-accounts-contract         producer renames branch_id + ships rates in percent
  demo/break-accounts-contract-fixed   + additive servicing_branch_id, contract 1.1.0
  demo/reintroduce-fanout              mart join loses its is_current filter and many_to_one guard
  demo/reintroduce-fanout-fixed        + filter and guard restored
  demo/move-the-goalposts              break branch + contract edited to match, without major bump/sign-off

Existing local branches with these names are replaced. Nothing is pushed.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRAILER = "\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def edit(path: str, old: str, new: str) -> None:
    p = ROOT / path
    s = p.read_text(encoding="utf-8").replace("\r\n", "\n")
    if old not in s:
        sys.exit(f"{path}: expected text not found -- has main changed?\n{old[:200]}")
    p.write_text(s.replace(old, new, 1), encoding="utf-8", newline="\n")


def commit(msg: str) -> None:
    git("commit", "-qam", msg + TRAILER)


def branch(name: str, start: str) -> None:
    git("checkout", "-q", "-B", name, start)


# --------------------------------------------------------------------------- #
STAGING_TAIL = '''    df = _quarantine(q, df, (rate < 0) | (rate > MAX_INTEREST_RATE), "interest_rate_out_of_range")

    return df.sort_values("account_id")'''

BREAK = '''    df = _quarantine(q, df, (rate < 0) | (rate > MAX_INTEREST_RATE), "interest_rate_out_of_range")

    # Align with core-banking v12 API naming: the branch on the account is the
    # *servicing* branch, and rates are published in percent (4.25 not 0.0425).
    df = df.rename(columns={"branch_id": "servicing_branch_id"})
    df["interest_rate"] = (pd.to_numeric(df["interest_rate"]) * 100).round(2)

    return df.sort_values("account_id")'''

FIX = '''    df = _quarantine(q, df, (rate < 0) | (rate > MAX_INTEREST_RATE), "interest_rate_out_of_range")

    # Core v12 exposes the servicing branch. Ship it ADDITIVELY (contract 1.1.0)
    # instead of renaming branch_id, which every consumer joins on. Rates stay
    # decimal per the contract; percent formatting belongs in presentation.
    df = df.assign(servicing_branch_id=df["branch_id"])

    return df.sort_values("account_id")'''

CONTRACT_LAST_COL = '''    - name: last_updated_at
      type: timestamp
      nullable: false
      description: UTC time the core system last changed this row
'''
CONTRACT_ADDITIVE = CONTRACT_LAST_COL + r'''    - name: servicing_branch_id
      type: string
      nullable: true          # additive + nullable => non-breaking, minor bump (1.1.0)
      pattern: '^B\d{3}$'
      description: >
        Branch servicing the account per core v12. Currently equals branch_id;
        consumers should keep joining on branch_id until a future major version.
      added_in: 1.1.0
'''

MART_GOOD = '''    current_branches = branches[branches.is_current.astype(str).str.lower() == "true"]

    # validate= makes pandas raise MergeError instead of silently duplicating
    # rows if either right-hand side ever stops being unique on the join key.
    joined = (
        balances[["account_id", "balance_date", "ledger_balance"]]
        .merge(accounts[["account_id", "branch_id"]], on="account_id", how="inner", validate="many_to_one")
        .merge(current_branches[["branch_id", "branch_name", "region"]], on="branch_id", how="inner",
               validate="many_to_one")
    )'''
MART_FANOUT = '''    # dim_branch is already cleaned in staging, so join it directly. Dropped the
    # validate= guards: they were throwing MergeError on the SCD2 history rows.
    current_branches = branches

    joined = (
        balances[["account_id", "balance_date", "ledger_balance"]]
        .merge(accounts[["account_id", "branch_id"]], on="account_id", how="inner")
        .merge(current_branches[["branch_id", "branch_name", "region"]], on="branch_id", how="inner")
    )'''


def main() -> None:
    if git("status", "--porcelain", "--untracked-files=no"):
        sys.exit("Working tree has uncommitted changes; commit or stash first.")
    start = git("rev-parse", "--abbrev-ref", "HEAD")
    base = git("rev-parse", "main")

    # 1. Contract break by the producer
    branch("demo/break-accounts-contract", base)
    edit("pipeline/staging.py", STAGING_TAIL, BREAK)
    commit("Align accounts with core v12 API: servicing_branch_id, interest_rate in percent")

    # 2. ...and its fix
    branch("demo/break-accounts-contract-fixed", "demo/break-accounts-contract")
    edit("pipeline/staging.py", BREAK, FIX)
    edit("contracts/accounts.contract.yaml", "version: 1.0.0", "version: 1.1.0")
    edit("contracts/accounts.contract.yaml", CONTRACT_LAST_COL, CONTRACT_ADDITIVE)
    commit("Fix: ship servicing_branch_id additively, keep branch_id and decimal rates; contract 1.1.0\n\n"
           "The previous commit renamed a contracted join key and changed the unit of\n"
           "interest_rate, both breaking under the contract policy. An additive nullable\n"
           "column plus a minor bump is the non-breaking way to expose the v12 field.")

    # 3. "Fix" the break by editing the contract instead of the code
    branch("demo/move-the-goalposts", "demo/break-accounts-contract")
    edit("contracts/accounts.contract.yaml", "version: 1.0.0", "version: 1.0.1")
    edit("contracts/accounts.contract.yaml", "    - name: branch_id\n", "    - name: servicing_branch_id\n")
    edit("contracts/accounts.contract.yaml",
         "      unit: annual rate as a decimal fraction (0.0425 = 4.25%)\n      range: {min: 0.0, max: 0.10}",
         "      unit: annual rate in percent (4.25 = 4.25%)\n      range: {min: 0.0, max: 10.0}")
    commit("Update accounts contract to match core v12 output")

    # 4. Reintroduce the incident: un-filtered SCD2 join, guard removed
    branch("demo/reintroduce-fanout", base)
    edit("pipeline/marts.py", MART_GOOD, MART_FANOUT)
    commit("Simplify deposits mart branch join")

    # 5. ...and its fix
    branch("demo/reintroduce-fanout-fixed", "demo/reintroduce-fanout")
    edit("pipeline/marts.py", MART_FANOUT, MART_GOOD)
    commit("Fix: restore is_current filter and many_to_one guards on branch join\n\n"
           "dim_branch is SCD2; joining on branch_id alone matches every history row\n"
           "and multiplies balances for re-regioned branches (the Q3 incident).")

    git("checkout", "-q", start)
    print(git("branch", "--list", "demo/*", "-v"))


if __name__ == "__main__":
    main()
