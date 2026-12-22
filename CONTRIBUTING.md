# Contributing

## Branches

| Branch | Holds | Starts from | Merges into |
|---|---|---|---|
| `main` | Released code. Every commit on it is tagged or a release merge. | | |
| `develop` | Finished work waiting for the next release. | `main` | `main` |
| `feature/<name>` | One new capability. | `develop` | `develop` |
| `fix/<name>` | A bug fix that can wait for the next release. | `develop` | `develop` |
| `docs/<name>` | Documentation only. | `develop` | `develop` |
| `release/<version>` | Last fixes and version notes before a release. | `develop` | `main` and `develop` |
| `hotfix/<name>` | An urgent fix to released code. | `main` | `main` and `develop` |

Small releases may merge `develop` into `main` without a release branch.

## Rules

- Never commit straight to `main` or `develop`. Open a pull request.
- Keep branches short-lived, and delete them once merged.
- Merge with a merge commit (`--no-ff`), so each branch stays visible.
- Before a pull request is merged, both test suites must pass (see the README)
  and another person should have reviewed it.
- Never commit `backend/.env` or a database file.

## A feature, start to finish

```powershell
git switch develop
git pull
git switch -c feature/housekeeping-app
git push -u origin feature/housekeeping-app
```

Then open a pull request into `develop` on GitHub.

## Versions

Releases are tagged on `main` as `vMAJOR.MINOR.PATCH`.
