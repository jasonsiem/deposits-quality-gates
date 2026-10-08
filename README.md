# Larkspur Community Bank — Deposits Quality Gates

Automated controls so that a silent join fan-out (or any of its cousins) can't
reach the CFO deposits packet again, and a CI/CD path that **blocks the merge**
when they fire.

> **Incident this exists for.** A deposits model joined daily balances to the
> branch reference on `branch_id` alone. One branch had two rows marked
> current, so every balance at that branch was counted twice. Average customer
> balances in the CFO's weekly packet were overstated for 11 days, until a
> branch manager's numbers wouldn't reconcile.

## What's in the repo

| Path | What it does |
|---|---|
| [`data_gen/generate_core_banking.py`](data_gen/generate_core_banking.py) | Seeded synthetic extract: 42 branches (SCD2), 1,207 customers, 1,802 accounts, ~78k daily balances. **Plants** referential, key, null, range and BR-01 violations, plus the incident itself (B017 has two current rows), and records them in `_injected_violations.json`. |
| [`pipeline/staging.py`](pipeline/staging.py) | raw → staging. Dedupes, repairs the double-current branch row, and **quarantines** every row it can't trust (with a reason). Nothing is dropped silently. |
| [`pipeline/marts.py`](pipeline/marts.py) | staging → `fct_deposits_daily_branch` (CFO packet) and `balance_movement_review` (BR-01 flags). Joins use `validate="many_to_one"`. |
| [`quality/checks.py`](quality/checks.py) | Check library: schema/type, uniqueness, not-null, relationships, ranges, BR-01, fan-out. Returns the offending rows, not just pass/fail. |
| [`tests/`](tests/) | 60 tests in 7 layers (below). |
| [`contracts/accounts.contract.yaml`](contracts/accounts.contract.yaml) | Producer–consumer contract for `staging.accounts`: schema, nullability, keys, patterns, allowed values and ranges, row rules, freshness SLA (26h), volume, **breaking-change policy**. |
| [`contracts/validate_contract.py`](contracts/validate_contract.py) | `validate` (data vs contract) and `diff` (contract change vs policy). Exits 1 on violation. |
| [`.github/workflows/quality-gate.yml`](.github/workflows/quality-gate.yml) | PR: `data-tests` + `contract-validation`. Push to main: same, then `promote-staging`. |
| [`.github/workflows/rollback-staging.yml`](.github/workflows/rollback-staging.yml) | Manual rollback to any earlier `staging-N` release, gates re-run first. |
| [`docs/ROLLBACK.md`](docs/ROLLBACK.md) · [`docs/BRANCH_PROTECTION.md`](docs/BRANCH_PROTECTION.md) | Rollback runbook; how the checks become *required*. |
| [`docs/DEMO_PR_RUNBOOK.md`](docs/DEMO_PR_RUNBOOK.md) | Exact steps to push this to GitHub and run the break → fix → merge demo. |
| [`evidence/`](evidence/) | Local gate transcripts for `main` and every demo branch. |
| [`SPEAKING_NOTES.md`](SPEAKING_NOTES.md) | Recording script, with symptom vs. root-cause notes for each failing check. |

## Test layers

| # | Layer | `detection` tests (raw — prove the check has teeth) | `gate` tests (staging/marts — must be zero) |
|---|---|---|---|
| 1 | Schema & types | rename/stray column caught | every table matches its schema; accounts matches the **contract** |
| 2 | Primary keys | 2 dup account IDs, 40 re-delivered balance rows, B017 double-current | PKs unique on all staging tables + mart; exactly 1 current row × 42 branches |
| 3 | Relationships | 5 accounts→unknown customer, 3→unknown branch, 6 orphan balance accounts, 4 customers→B099 | zero orphans on 4 FK paths |
| 4 | Not-null | 3 null product_type, 5 null ledger, 3 null KYC | contract `nullable:false` columns, balances, branches, mart measures |
| 5 | Business rule BR-01 | flags exactly the 8 planted spikes on the right day; does **not** flag +250% or exactly +300% | edge-case unit tests; anomaly budget ≤ 1% of accounts; review mart matches |
| 6 | Fan-out & reconciliation | replays the incident: model refuses (`MergeError`), and the reconciliation sees +1 row per B017 balance | mart $ and account counts reconcile to staging per day; joins add no rows |
| 7 | Contract | raw accounts fail exactly the 5 planted checks; stale extract breaches SLA | staging passes the contract; policy classifies & blocks unversioned breaking changes |

## Run it locally

```bash
pip install -r requirements.txt
```

```bash
python scripts/run_gate.py --base-ref main
```

`run_gate.py` runs the same steps as CI (two independent jobs, fresh `data/`
each) and ends with `MERGE ALLOWED` or `MERGE BLOCKED`. Pieces individually:

```bash
python data_gen/generate_core_banking.py --out data/raw
```

```bash
python -m pipeline.run --data data
```

```bash
python -m pytest -v
```

```bash
python contracts/validate_contract.py validate --contract contracts/accounts.contract.yaml --data data/staging/accounts.csv --ref staging.customers=data/staging/customers.csv --ref staging.dim_branch=data/staging/dim_branch.csv
```

## CI/CD promotion path

```
feature branch ──PR──▶ [data-tests] + [contract-validation]   (required checks; red = merge blocked)
                              │ both green + review
                              ▼
                         merge to main ──▶ gates re-run on merged commit ──▶ promote-staging
                                                                               ├ release bundle artifact (90d)
                                                                               ├ tag staging-N (immutable)
                                                                               └ tag staging   (moving pointer)
rollback-staging (manual) ──▶ checkout staging-N ──▶ re-run gates ──▶ move `staging` back
```

## Demo branches (already created in this repo)

| Branch | What it does | Expected |
|---|---|---|
| `demo/break-accounts-contract` | Producer renames `branch_id`→`servicing_branch_id` and ships `interest_rate` in percent | ❌ both checks |
| `demo/break-accounts-contract-fixed` | + fix: keep `branch_id` and decimals, add `servicing_branch_id` additively, contract 1.0.0→1.1.0 | ✅ both |
| `demo/reintroduce-fanout` | "Simplifies" the mart join: drops the `is_current` filter and the `many_to_one` guard | ❌ data-tests only — contract stays green |
| `demo/reintroduce-fanout-fixed` | + fix: restore the filter and guard | ✅ both |
| `demo/move-the-goalposts` | Edits the contract to match the broken producer, without a major bump or sign-off | ❌ contract-validation (policy diff) |
