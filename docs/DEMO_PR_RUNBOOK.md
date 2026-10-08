# Demo runbook — break it on GitHub, watch it get blocked, fix it, merge it

Everything up to the push is already done locally: `main` is committed, and
the five `demo/*` branches exist (`git branch --list "demo/*"`). If you ever
need them fresh, run `python scripts/make_demo_branches.py` from `main`.

Order matters. The goalposts PR is opened **before** PR 1 is merged, because
once 1.1.0 lands on `main` that branch conflicts, and GitHub does not run
`pull_request` checks on a conflicting PR.

---

## 0. One-time setup (≈5 min)

1. On github.com create a **new empty repository**, e.g. `deposits-quality-gates`
   (private is fine; no README/licence/gitignore so the first push is clean).
2. Push `main`:
   ```bash
   git remote add origin https://github.com/<you>/deposits-quality-gates.git
   ```
   ```bash
   git push -u origin main
   ```
3. **Actions** tab → watch the first `quality-gate` run: `data-tests` ✅,
   `contract-validation` ✅ (policy diff says *first introduction, skipping*),
   `promote-staging` ✅. **Code → Tags** now shows `staging` and `staging-1`.
   That's your baseline release.
4. Replace the placeholder handles in `.github/CODEOWNERS` with your own
   `@username` (commit + push to main), or delete the file for the demo.
5. Turn on branch protection exactly as in [`BRANCH_PROTECTION.md`](BRANCH_PROTECTION.md):
   required checks **`data-tests`** and **`contract-validation`**. If you're
   the only collaborator, set required approvals to **0**.

---

## 1. "Move the goalposts" PR (red, then close) ≈2 min

```bash
git push origin demo/move-the-goalposts
```
Open a PR `demo/move-the-goalposts → main`, titled
*"Update accounts contract to match core v12 output"*.

Expected: ❌ `contract-validation` (step **Check contract change against
breaking-change policy**: `column_removed` + `range_widened` are BREAKING →
needs major bump + sign-off from `finance-reporting` and
`regulatory-reporting`). ❌ `data-tests` (mart build `KeyError: 'branch_id'`).
Capture the blocked merge box, then **Close** the PR without merging.

## 2. PR 1: contract break → fix → merge ≈5 min

```bash
git push origin demo/break-accounts-contract
```
Open a PR titled *"Align accounts with core v12 API"*.

Expected ❌ on both checks:

| Check | Failing step | Key line |
|---|---|---|
| `data-tests` | Build staging and marts | `KeyError: "['branch_id'] not in index"` in `pipeline/marts.py` |
| `contract-validation` | Validate produced accounts table | `schema.missing_column branch_id`, `schema.undeclared_column servicing_branch_id`, `allowed.range interest_rate [996 rows]` |

Capture: PR checks list, both job logs, the job **Summary** page (the
validator writes a markdown table there), and the "Merging is blocked" box.

Now push the fix **onto the same PR branch** (fast-forward, adds one commit):
```bash
git push origin demo/break-accounts-contract-fixed:demo/break-accounts-contract
```
Checks re-run → ✅ both. `contract-validation` log shows
`non-breaking column_added servicing_branch_id` and `1.0.0 -> 1.1.0: PASS`.
**Merge** the PR (merge commit).

Then **Actions** → the `push` run on `main`: gates re-run on the merged commit
→ `promote-staging` ✅ → tags `staging-2` and the moved `staging` pointer; the
artifact `staging-release-…` contains `RELEASE.json` with
`"contract": {"version": "1.1.0"}`.

## 3. PR 2: the incident itself (fan-out) → fix → merge ≈4 min

```bash
git push origin demo/reintroduce-fanout
```
PR title *"Simplify deposits mart branch join"*.

Expected: ❌ `data-tests` only, with 4 failing tests:
`test_primary_key_unique[marts.fct_deposits_daily_branch]` (360 rows),
`test_mart_total_reconciles_to_staging_balances` (≈$2.5–6.0M/day over),
`test_mart_account_count_reconciles`, `test_reconciliation_catches_the_original_incident`
(`DID NOT RAISE MergeError`). ✅ `contract-validation`, which is correct
because the producer did nothing wrong.

Fix:
```bash
git push origin demo/reintroduce-fanout-fixed:demo/reintroduce-fanout
```
✅ both → merge. (The net diff is zero; the history shows the break and the
fix.) The push run promotes `staging-3`.

## 4. Rollback ≈2 min

**Actions → rollback-staging → Run workflow**, `release_tag = staging-2`,
`reason = "demo: rollback drill"`. It checks out `staging-2`, re-runs the
whole suite plus the contract, republishes the bundle, and moves `staging`
back. **Code → Tags → staging** shows the message `ROLLBACK to staging-2 by
<you>: demo: rollback drill`.

---

## If something differs

* **Checks don't appear as required:** they must have run once before
  GitHub lists them in the protection rule; push `main` first.
* **`promote-staging` fails at "Record promotion" with 403:** Settings →
  Actions → General → Workflow permissions → *Read and write*. (The job
  requests `contents: write`, but an org policy can cap it.)
* **Freshness failure in CI:** the generator stamps data relative to the
  runner's clock, so this should not happen. If it does, the runner clock is
  off by more than a day; re-run the job.
