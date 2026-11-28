# GitHub development and protection workflow

StudyForge changes should reach `main` only through a reviewed feature branch. Start each
task from the current remote baseline:

```powershell
git switch main
git pull --ff-only origin main
git switch -c feature/descriptive-name
```

Implement and test locally, commit meaningful milestones, push only the feature branch,
and open a pull request back to `main`. Merge only after the owner has reviewed the diff,
all required checks have passed, and explicit merge approval has been given. Delete or
retain merged branches according to the owner's preference, then synchronize local
`main` before beginning the next task.

## Required CI checks

The Python compatibility workflow retains all four supported combinations:

- `Compatibility (windows-latest, Python 3.11)`
- `Compatibility (windows-latest, Python 3.13)`
- `Compatibility (ubuntu-latest, Python 3.11)`
- `Compatibility (ubuntu-latest, Python 3.13)`

The security workflow adds these independent gates:

- `Secret scan (Gitleaks)` scans complete Git history with a pinned scanner action.
- `Dependency audit (Python and npm)` audits both Python manifests and the browser lockfile.
- `Compile and migration safety` compiles source and runs authentication plus recovery and
  embedding-migration tests against isolated temporary databases.

Workflow tokens have read-only repository permissions. Reusable actions are pinned to
immutable commit SHAs, checkout credentials are not persisted, and no workflow uses
`pull_request_target` or production secrets.

## Repository-owner protection settings

GitHub currently reports `main` as unprotected and the repository has no rulesets. When
private-repository branch protection is available for the account, configure a rule for
`main` with:

1. Require a pull request before merging.
2. Require all seven checks listed above and require the branch to be up to date.
3. Require conversation resolution and dismiss stale approvals.
4. Block force pushes and branch deletion; apply the rule to administrators.
5. Require one approving review only after adding a second trusted reviewer. A sole
   repository owner cannot approve their own pull request, so enabling this prematurely
   would make legitimate changes unmergeable.

GitHub documents private-repository protected branches for GitHub Pro, Team, and
Enterprise plans. If the Settings page does not offer branch protection for this private
personal repository, the owner must upgrade to GitHub Pro or continue enforcing the same
pull-request and CI discipline manually. Keep the repository private; do not weaken
privacy to obtain free public-repository protection.

GitHub's built-in secret scanning for private repositories requires eligible Secret
Protection licensing. The repository-local Gitleaks gate is therefore required even when
the platform feature is unavailable.
