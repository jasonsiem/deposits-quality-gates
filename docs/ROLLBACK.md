# Rollback path — staging

Every merge to `main` that passes both gates is promoted to staging by the
`promote-staging` job and recorded two ways:

| Record | What it is | Mutable? |
|---|---|---|
| `staging-<run_number>` git tag | the exact commit that was promoted | no — one per promotion |
| `staging` git tag | pointer to whatever is in staging *now* | yes — moved on promote / rollback |
| `staging-release-<run>-<sha>` artifact | the built bundle: contract, staging tables, marts, quarantine, `RELEASE.json` | no — kept 90 days |

So "what was in staging at 9:00 on Tuesday?" is answerable from the tag
history, and every previous state can be rebuilt from an immutable tag.

## Decide: roll back or roll forward?

| Situation | Do this |
|---|---|
| Bad numbers reached staging and the cause is **not yet understood** | **Roll back** (below). Restore the last known-good release first, investigate second. |
| Cause is understood and the fix is small | **Roll forward**: `git revert <merge-sha>` on a branch → PR → the same gates run → merge → auto-promotes. |
| A producer shipped a contract break upstream (our code is fine) | Roll back if staging is already affected, then open an issue with the producing team quoting the `contract-validation` output. Do **not** loosen the contract to make the check pass — the policy diff will block that anyway without a major bump and consumer sign-off. |

## Roll back (≈ 3 minutes)

1. Find the last good release: **Code → Tags**, or
   ```bash
   git fetch --tags && git tag -l "staging-*" --sort=-creatordate | head
   ```
2. **Actions → rollback-staging → Run workflow**
   - `release_tag`: e.g. `staging-14`
   - `reason`: incident or ticket link
3. The workflow checks out that tag, **re-runs the full test suite and contract
   validation against it** (a rollback target must still pass today's gates —
   e.g. it would fail a freshness SLA if the data were stale), rebuilds the
   bundle, publishes it as an artifact, and moves the `staging` tag back. The
   reason is stored in the tag message.
4. Confirm: `git fetch --tags -f && git show staging --no-patch` shows the
   rollback message and the restored commit.
5. Then fix forward through a normal PR. The next green merge to `main`
   promotes again and moves `staging` forward.

## Why the rollback re-runs the gates

A rollback is a deployment. Skipping the checks "because it worked last time"
means trusting yesterday's data with today's dependencies. If the old release
no longer passes, the run fails and staging is left where it is. A failed
rollback is safer than restoring something nobody has checked.
