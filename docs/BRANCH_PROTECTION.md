# Making the gate actually block merges

A workflow can only *report* red or green. What stops the merge button is a
branch protection rule (or ruleset) on `main` that marks the checks as
required. Set it once, after the workflow has run at least once so GitHub
knows the check names.

## UI

**Settings → Branches → Add branch ruleset** (or *Add classic branch protection rule*):

- Target: `main`
- ✅ Require a pull request before merging
  - ✅ Require approvals: 1
  - ✅ Require review from Code Owners (so `contracts/` changes need the data-contract owners)
- ✅ Require status checks to pass
  - ✅ Require branches to be up to date before merging
  - Add checks: **`data-tests`** and **`contract-validation`**
- ✅ Block force pushes
- ✅ Do not allow bypassing the above settings (applies to admins too)

**Settings → Environments → New environment → `staging`** — optionally add
required reviewers if promotion should need a human click.

## CLI equivalent (GitHub CLI, classic protection)

```bash
gh api -X PUT repos/<owner>/<repo>/branches/main/protection \
  -H "Accept: application/vnd.github+json" \
  -F required_status_checks[strict]=true \
  -F "required_status_checks[contexts][]=data-tests" \
  -F "required_status_checks[contexts][]=contract-validation" \
  -F enforce_admins=true \
  -F required_pull_request_reviews[required_approving_review_count]=1 \
  -F required_pull_request_reviews[require_code_owner_reviews]=true \
  -F restrictions=
```

## What you should see

On a PR where either check is red, the merge box reads
**"Merging is blocked — Required statuses must pass before merging"** and the
merge button is disabled. That screen is the evidence for the recording.

> Solo-repo note: if you are the only collaborator, GitHub will not let you
> approve your own PR. For the demo, either set required approvals to 0 or add a
> second account as collaborator. The status-check requirement works either way.
