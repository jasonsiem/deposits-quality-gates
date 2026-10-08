# Speaking Notes: Deposits Quality Gates at Larkspur Community Bank

**Audience:** Director of Data Engineering (and anyone she forwards it to).
**What she asked for:** not a post-mortem, but automated controls in the repo
that stop last quarter's failure class, and proof that the gate actually
**blocks** a bad change.
**Run time:** about 18 minutes. Sections 5 and 7 are the core of the
assessment (failing checks, symptom vs. root cause), so protect their time.

The numbers quoted below come from the seeded dataset (`--seed 42`). Row
counts, dollar amounts and account IDs reproduce exactly. **Dates do not**:
the generator anchors to the run date, so read dates off the screen rather
than from these notes.

---

## Runsheet (what to have open, in order)

| # | Show | Time |
|---|---|---|
| 0 | `README.md`, the incident box | 1:00 |
| 1 | `data_gen/generate_core_banking.py` → `data/raw/_injected_violations.json` | 2:00 |
| 2 | `pipeline/staging.py` quarantine, then `pytest -v` in the terminal | 3:00 |
| 3 | `contracts/accounts.contract.yaml` → `validate_contract.py` | 2:00 |
| 4 | `.github/workflows/quality-gate.yml` + branch protection settings | 2:00 |
| 5 | **PR 1 red**: both job logs, Summary tab, "Merging is blocked" | 3:30 |
| 6 | PR 1 fix → green → merge → `promote-staging` → tags | 1:30 |
| 7 | **PR 2 red** (the incident itself) → fix → merge | 3:00 |
| 8 | PR "move the goalposts", red (fast) | 0:45 |
| 9 | `rollback-staging` run + `docs/ROLLBACK.md` | 1:00 |
| 10 | Limits and close | 0:45 |

Backup if GitHub is slow: every red/green run is also captured locally in
`evidence/00_…` through `evidence/05_…`, produced by `scripts/run_gate.py`,
which runs the same steps as CI.

---

## 0. Framing (1 min)

> "Last quarter a deposits model joined daily balances to the branch reference
> on branch ID alone. One branch had two rows marked 'current', so every
> balance at that branch was counted twice. The CFO's weekly packet overstated
> average balances for eleven days, and we didn't catch it. A branch manager
> did, because her numbers wouldn't reconcile.
>
> I'm not going to walk through a post-mortem. I'll show three things: the
> controls that now live in the repo, a pull request that breaks them and gets
> blocked, and the same pull request fixed and promoted. Most of the time goes
> on the failures, because the useful skill is reading a red check correctly,
> and a red check usually points at the symptom rather than the cause."

Say once, early: *"I built this with Claude Code. I directed it and reviewed
every check, and I'll call out where my review changed what it produced."*
(Honest example: evolving the contract to 1.1.0 broke three tests that had
v1.0.0 hard-coded. Those were brittle tests, not real failures, and I fixed
them on `main`. See commit `Normalize line endings; decouple contract tests…`.)

---

## 1. The synthetic data and why it's dirty on purpose (2 min)

Open `data_gen/generate_core_banking.py`, then `data/raw/_injected_violations.json`.

> "Four tables, shaped like the nightly core-banking extract: 42 branches in a
> slowly-changing branch reference, about 1,200 customers, 1,800 deposit
> accounts, and 45 days of end-of-day balances, which comes to about 78,000 rows.
>
> Every problem the gate has to catch is planted deliberately, and the
> generator writes down what it planted. That manifest is the answer key the
> tests are scored against."

Walk the manifest quickly:

| Table | Planted | Real-world cause it imitates |
|---|---|---|
| branch_reference | **B017 has two `is_current = true` rows** | the incident: a re-org opened a new row without closing the old one |
| branch_reference | 3 legitimate history rows (B005, B023, B031) | normal SCD2 history that must not be joined blindly |
| accounts | 2 duplicate account IDs (stale re-send) | core re-sends a row with an older timestamp |
| accounts | 5 → unknown customer, 3 → unknown branch (B043/B044/B000) | late customer master, retired branch codes |
| accounts | 3 null `product_type`, 2 rates keyed as percent (4.38) | manual data entry |
| customers | 4 → branch B099, 3 null KYC | prospects created before onboarding finished |
| balances | 270 rows for 6 accounts that don't exist | test accounts leaking from core |
| balances | 40 re-delivered rows (one day re-sent) | feed retry |
| balances | 5 null ledger balances | row posted before the GL batch closed |
| balances | **8 spikes > 300%** (×10, ×100 fat-fingers, reversed next day) | the BR-01 business rule |
| balances | 2 accounts at +250%, 1 at exactly +300% | traps: these must **not** be flagged |

> "The traps matter as much as the spikes. A rule that flags everything big
> trains people to ignore it."

---

## 2. The layered test suite (3 min)

Open `pipeline/staging.py` briefly:

> "Staging cleans what it safely can and quarantines the rest with a reason.
> Nothing is dropped silently. On this extract that means 15 accounts, 900
> balance rows, and 7 customers in quarantine, plus the B017 row repaired:
> the older 'current' row is closed and the newer one kept. On the last day
> about $1.02M of balances sits in quarantine. Finance gets that as a
> reconciling item, so a missing million is accounted for rather than
> unexplained."

Run in the terminal:

```bash
python -m pytest -v
```

> "60 tests in seven layers, and every layer has two kinds of test."

- **Detection tests** run against **raw** and assert each check finds
  *exactly* what was planted. "A check that passes on dirty data has no
  teeth. These prove ours do."
- **Gate tests** run against **staging and marts** and must find zero. These
  are what block a merge.

Point at each file as you name it:

1. **Schema and types.** The accounts schema is read from the contract, so
   there's one source of truth.
2. **Primary keys.** Includes "exactly one current row per branch, 42 branches".
   "That single test would have prevented last quarter."
3. **Referential relationships.** Four FK paths, no orphans.
4. **Not-null.** Required columns come from the contract's `nullable: false`.
5. **Business rule BR-01, more than 300% day over day.** It flags exactly
   the 8 planted accounts on the planted day. The +250% and exactly-300%
   accounts are not flagged. Edge cases are unit-tested: a sign flip counts,
   and a $1 floor stops a $0.10 → $1.50 account from reading as a 1,400% move.
   Review mart today: 8 accounts out of 1,726, or 0.46%, inside the 1% anomaly budget.
6. **Fan-out and reconciliation.** Every dollar in staging balances must
   appear exactly once in the mart, per day. "This is the test aimed squarely
   at the incident, and I'll break it in section 7."
7. **The contract,** run in-process with the same validator CI uses.

> "Why does a BR-01 flag pass the gate at all? Because a flag isn't an error.
> A real $1M wire into a CD can trip it. One or two flags is customer
> behaviour, so they go to a review queue. Dozens in one load means the feed
> is broken, so the gate fails above 1% of accounts."

---

## 3. The data contract (2 min)

Open `contracts/accounts.contract.yaml`.

> "This is the agreement between the producer, Core Banking Data Platform,
> and the two consumers, Finance Reporting for the CFO packet and Regulatory
> Reporting. It's YAML so a machine enforces it rather than a wiki page."

Scroll through: schema with types, `nullable`, `unique`, `pattern`, and
`references` (branch_id must exist among *current* branches). After that come
the **allowed values and ranges**, where `interest_rate` is a decimal from
0 to 0.10 and its unit is written down. Then two **row rules** (close_date
if and only if CLOSED, closing after opening), the **freshness SLA** (newest
`last_updated_at` within 26 hours: the nightly run plus 2 hours of grace), and
**volume**. Last is the **breaking-change policy**:

> "Removing or renaming a column, changing a type, making a required column
> nullable, adding an enum value, widening a range, or loosening the SLA are
> all *breaking*. A breaking change needs a major version bump **and** a
> signed-off entry from every consumer. Additive changes need a minor bump.
> CODEOWNERS means nobody can edit this file without the contract owners
> reviewing it."

The validator, `contracts/validate_contract.py`, has two modes, and both exit
non-zero on a violation:
- `validate`: the produced table vs. the contract (10 kinds of check)
- `diff`: this file on the PR branch vs. this file on `main`, against the policy

---

## 4. The CI/CD promotion path (2 min)

Open `.github/workflows/quality-gate.yml`.

> "On every pull request, two independent jobs run, and both are required
> checks in branch protection."

- **`data-tests`** generates the extract, builds staging and marts, then runs pytest.
- **`contract-validation`** builds **staging only**, validates it, then runs
  the policy diff against the base branch.

> "The contract job builds only the producer side on purpose. If a consumer
> mart crashes, I still want a verdict on what the producer shipped,
> otherwise the crash hides the cause. You'll see exactly that in a minute."

> "On merge to `main` the same gates re-run on the merged commit, and only
> then does `promote-staging` run. It packages a versioned release bundle
> (contract, staging tables, marts, quarantine, and a RELEASE.json), runs a
> post-deploy contract smoke check on the packaged table, publishes it, and
> tags the commit twice: an immutable `staging-N` and a moving `staging`
> pointer. Rollback is a separate workflow that points `staging` back at an
> earlier tag after re-running the gates on it."

Show **Settings → Branches**: required checks `data-tests` and `contract-validation`.

> "The workflow only reports red or green. The branch protection rule is what
> disables the merge button."

---

## 5. PR 1: breaking the contract (3½ min) ★

Open the PR *"Align accounts with core v12 API"*. Show the diff: 4 lines in
`pipeline/staging.py`.

> "This is a realistic change. The core vendor's new API calls it the
> *servicing* branch and publishes rates in percent, and a producer engineer
> aligns to it: renames `branch_id` and multiplies `interest_rate` by 100.
> It's well-intentioned and looks harmless in review."

Show both checks ❌ and the **"Merging is blocked"** box.

### Failing check A: `data-tests` → step *Build staging and marts*

```
File "pipeline/marts.py", line 27, in build_deposits_daily_branch
KeyError: "['branch_id'] not in index"
```
Pytest is skipped because the build failed first.

**What it says about pipeline health:** the consumer model can't be built,
so the CFO packet would not refresh. That's an outage, but a loud one, which
is the good kind of failure.

**Symptom vs. root cause:**
> "The traceback points at `marts.py`, the consumer code, and the tempting fix
> is to change line 27 to `servicing_branch_id`. That turns the check green and
> ships the real problem. Three things told me the crash was only a symptom:
> 1. **The PR didn't touch `marts.py`.** The error is in code nobody changed,
>    so the cause is upstream of it.
> 2. **The other job ran independently** on the producer's output and named
>    the cause in contract terms.
> 3. **A missing column is an interface problem, not a logic bug.** The
>    question is who stopped providing it, not why the consumer asked for it.
>
> In short, the place where it broke isn't the place where it was broken."

### Failing check B: `contract-validation` → step *Validate produced accounts table*

```
x schema.missing_column        required column 'branch_id' is missing
x schema.undeclared_column     column 'servicing_branch_id' is not declared in the contract
x allowed.range                'interest_rate' must be within [0.0, 0.1] [996 rows]
```
Open the job **Summary** tab: the same table, rendered.

**What it says about pipeline health:** the producer changed a contracted
interface without going through the policy. Two consumers, including
regulatory reporting, would be affected, and one of them has no test in this repo.

**`schema.missing_column` + `undeclared_column`:** together these mean a
**rename**, not a dropped column. The policy treats a rename as remove plus
add, which is breaking.

**`allowed.range`, 996 rows. This is the interesting one:**
> "Read naively, it says 996 of 1,787 accounts, about 56%, have bad rates, which
> sounds like a data-quality problem in some of the rows. It isn't. **Every**
> row was rescaled by 100. The 791 rows that *passed* are exactly the 791
> checking accounts, whose rates top out at 0.1%, so ×100 still lands under
> the 0.10 ceiling. The share of rows that fail a range check is not the share
> of rows affected. Two clues gave it away: the failing values are exactly 100×
> what `main` produces for the same account IDs, and the change is in the
> diff as `* 100`. Root cause: a **unit change**, which is a semantic break
> that a range check only partly sees. That's why the contract also documents
> the unit in words."

**Root cause, stated once:** a producer-side breaking change (rename of a join
key, unit change) shipped without a major version or consumer sign-off.

---

## 6. PR 1 fixed → green → merged → promoted (1½ min)

Push the fix onto the same PR:
```bash
git push origin demo/break-accounts-contract-fixed:demo/break-accounts-contract
```

Show the fix diff:
> "The fix doesn't revert the business need, it delivers it safely. Keep
> `branch_id` and decimal rates, and add `servicing_branch_id` as a new
> nullable column. In the contract that's an *additive* change, so 1.0.0
> becomes 1.1.0, a minor bump."

`contract-validation` log:
```
non-breaking column_added              servicing_branch_id
Contract compatibility 1.0.0 -> 1.1.0: PASS
```
Both ✅. The merge box is green. **Merge.**

Actions → the `push` run on main → `promote-staging` ✅ → **Code → Tags**:
`staging-2`, `staging`. Open the artifact's `RELEASE.json`: contract version 1.1.0.

---

## 7. PR 2: replaying the actual incident (3 min) ★

Open *"Simplify deposits mart branch join"*. Diff in `pipeline/marts.py`:
the `is_current` filter is gone ("dim_branch is already cleaned in staging"),
and both `validate="many_to_one"` guards are deleted ("they were throwing
MergeError").

> "This is exactly how last quarter happened. Each line of the change sounds
> reasonable on its own."

Show: `data-tests` ❌, **`contract-validation` ✅**.

> "Contract green is the correct result. The producer did nothing wrong. This
> bug lives entirely in consumer code, which is why a contract alone isn't
> enough and why the suite tests the *output* as well as the inputs."

Four failing tests. Take them in this order, because the order is the diagnosis:

### `test_primary_key_unique[marts.fct_deposits_daily_branch]`, 360 rows
**What it says about pipeline health:** the mart no longer has the grain it
claims, one row per branch per day.
**Symptom:** "duplicates in the mart".
**Root cause reasoning:**
> "First question: are the duplicates in the *source*? No. Every staging PK
> test is green: balances, accounts, and dim_branch on (branch_id,
> effective_from). Clean inputs with a duplicated output means the duplication
> was **created by a join**. Second question: which join? The duplicated rows
> are identical except for **region**, which only comes from the branch
> dimension. And 360 = 4 branches × 45 days × 2: the four branches (B005,
> B017, B023, B031) are exactly the four with SCD2 history rows. So the cause is
> joining an SCD2 table on its business key without filtering to the current row."

### `test_mart_total_reconciles_to_staging_balances`
```
staging 34,429,748.44   mart 36,976,694.45   diff 2,546,946.01   (first day)
                                             diff 5,962,221.41   (last day, ~7.6%)
```
**What it says about pipeline health:** this is the number that reaches the
CFO, and it's wrong by $2.5M–$6.0M a day.
> "Look at the duplicated rows: `avg_ledger_balance` on each row looks
> completely plausible. That's why the original error survived eleven days.
> Row-level sanity checks pass, and only a conservation check, every dollar
> in exactly once, catches it. The diff also matches exactly the balances
> held at those four branches, which confirms the join diagnosis."

### `test_mart_account_count_reconciles`
The same fan-out seen in account counts. Accounts at those four branches are
counted twice, which is how a bank-wide average comes out overstated:
$45,255 → $48,710 on the last day.

### `test_reconciliation_catches_the_original_incident` → `DID NOT RAISE MergeError`
> "This test replays last quarter against the un-repaired branch reference and
> expects the model to *refuse*. It failed because the guard was deleted. It's
> a test that guards the guard, so removing a safety check is itself a red
> check rather than a silent change."

**Root cause, stated once:** a many-to-one assumption on an SCD2 dimension,
broken by removing the current-row filter, with the code-level guard removed
in the same change.

Fix → push → green → merge:
```bash
git push origin demo/reintroduce-fanout-fixed:demo/reintroduce-fanout
```

---

## 8. "Move the goalposts" (45 s)

Show the closed PR *"Update accounts contract to match core v12 output"*.

> "The other way people turn a contract check green is to edit the contract to
> match the broken data. Here someone renamed the column in the YAML and
> widened the rate range to 10, as a patch bump. The data validation passes,
> because the data now matches the contract, but the policy diff fails:"

```
BREAKING     column_removed            branch_id
BREAKING     range_widened             interest_rate.max: 0.1 -> 10.0
x policy.major_bump_required   (1.0.0 -> 1.0.1)
x policy.consumer_signoff      ['finance-reporting', 'regulatory-reporting']
```
> "And `data-tests` still fails, because the consumers still join on
> `branch_id`. The policy exists for that reason: changing the promise doesn't
> change the people relying on it. Root cause here is process, not data."

---

## 9. Rollback (1 min)

Open `docs/ROLLBACK.md`, then show the completed `rollback-staging` run
(`release_tag = staging-2`).

> "Every promotion leaves an immutable tag and a 90-day bundle. If staging is
> wrong and we don't yet know why, we roll back first and investigate second:
> pick the last good `staging-N` and run the workflow. It **re-runs the gates
> on the old release** before restoring it, because a rollback is a deployment
> too. Then it moves the `staging` pointer and records who did it and why in
> the tag. If we understand the cause and it's small, we roll forward with a
> revert PR through the same gates."

---

## 10. Limits, stated plainly, and close (45 s)

- The data is synthetic, and "staging" is a GitHub environment plus a release
  bundle rather than a warehouse. The gate logic carries over; the deploy
  target would change.
- Freshness is judged at build time. In production you'd also schedule the
  validator against the live table, because data goes stale between merges.
- BR-01 uses a $1 floor and a 1% anomaly budget. Both are judgment calls that
  should be agreed with Finance, not decided by an engineer.
- Only the regulatory consumer's *contract* is represented here. Their own
  tests would live in their repo and run the same validator.

> "So: the failure class from last quarter is now three separate red checks
> (a key test, a reconciliation, and a guard test), and you've just watched
> them block the merge. I'm happy to go into any of the checks."

---

## Appendix A: reading any red check, symptom vs. root cause

| Failing check | What it says about pipeline health | Typical symptom | How to get to the root cause |
|---|---|---|---|
| Schema / missing or undeclared column | Interface drift between teams | KeyError further down | Was the column renamed (missing + undeclared together)? Who changed it? Check the PR diff for the producer file. |
| Type check | Upstream serialization or format change | Parse errors, NaN in numbers | Sample the raw values; compare with `main` output for the same keys. |
| PK uniqueness (source table) | Duplicate delivery or a broken dedupe | Inflated counts | Are the duplicates exact (re-delivery) or conflicting (two truths)? Timestamps tell you which. |
| PK uniqueness (mart) with green source PKs | **A join created rows** | Inflated totals | Find which column differs between duplicates; that names the dimension that fanned out. |
| Relationship / orphans | Reference data is late or incomplete | Totals understated (inner join) or an "Unknown" bucket (left join) | Do the orphan keys exist in tomorrow's reference? Late data vs. bad keys. |
| Not-null | Producer posted before finishing a batch | Gaps, NaN aggregates | Clustered on one day or batch → timing. Spread out → a mapping bug. |
| Range | Out-of-domain values **or a unit change** | "Some rows bad" | Compare against the same keys on `main`. A constant ratio means units changed, and *all* rows are affected. |
| BR-01 over budget | Feed defect, not customer behaviour | Dozens of spikes at once | Same day and same multiplier across accounts → a feed or decimal-shift issue. |
| Reconciliation | Numbers to the CFO are wrong | Totals off by a steady % | Diff ÷ affected keys. If it equals the balances of a specific subset, that subset is fanning out or dropping. |
| Freshness | Upstream job late or failed | Everything else green, data stale | Check the producer's run status. The gate is right and the data is old. |
| Policy diff | Someone is changing the promise | Contract "fixed" to match the data | Was this negotiated (major bump + sign-off)? If not, fix the producer instead. |

## Appendix B: likely questions

- **"Why not dbt tests?"** These map one-to-one onto dbt (`unique`,
  `not_null`, `relationships`, `accepted_values`, a singular test for BR-01,
  and the reconciliation as a singular test), and dbt contracts cover the
  schema part. I used pandas plus pytest to keep the demo self-contained. The
  CI design is the same either way.
- **"Why does CI regenerate data instead of using a fixture file?"** So that
  freshness is tested against the runner's real clock, and the repo doesn't
  carry 78k rows. The seed fixes every value; only dates move.
- **"What stops someone disabling the check?"** Branch protection with
  "do not allow bypass", plus CODEOWNERS on `.github/workflows/` and `contracts/`.
- **"What if a real customer trips BR-01?"** It goes to `balance_movement_review`
  for a human. The gate only fails above the 1% budget.
- **"How long does the gate take?"** About 2 seconds of tests and roughly a
  minute of runner setup per job. The two jobs run in parallel.
