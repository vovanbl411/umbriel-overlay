# Release automation

[Русская версия](AUTOMATION.md) · [CI and security](CI_AND_SECURITY.en.md)

## Workflows

| Workflow | Trigger | Purpose |
| --- | --- | --- |
| [CI](../.github/workflows/ci.yml) | Push to `main`, PR targeting `main` | Test automation and check the accepted pairs against the checked-out ebuilds and both README tables. |
| [Release watcher](../.github/workflows/release-watcher.yml) | Daily at 06:23 UTC or manual | Discover a candidate pair and call Release update. |
| [Release update](../.github/workflows/release-update.yml) | Called by Release watcher | Prepare, validate and publish a Draft PR. |

To run manually, select **Actions → Release watcher → Run workflow**, choose `main` and optionally enable `dry_run`. The watcher stops before upstream discovery if an automation PR is open. If neither package has an update, Prepare does not run. Closed PRs do not block discovery. A dry run performs discovery and describes the rotation without generating Manifests, uploading an artifact or making remote writes; it does not validate a candidate.

## Sources and rotation

[`automation/accepted-pairs.json`](../automation/accepted-pairs.json) maps versions to full upstream commit SHAs. `current` is the pair accepted in `main`; `previous` is the rollback pair. The watcher independently selects the highest published stable releases from [Umbriel](https://github.com/noctalia-dev/umbriel/releases) and [the portal](https://github.com/noctalia-dev/xdg-desktop-portal-umbriel/releases), skips drafts, prereleases and RCs, resolves lightweight and annotated tags and checks `VERSION` at the commit. Discovery errors and accepted-version SHA conflicts stop the run; an older release is not a downgrade candidate.

Prepare rechecks changed releases and compares `VERSION`, `flake.lock`, `PACKAGING.md`, `meson.build` and `meson_options.txt` by blob SHA at the old and new commits. `flake.lock` is used for change analysis only. A candidate may update Umbriel, the portal or both. Prepare moves the old `current` to `previous`, reuses an unchanged ebuild, removes ebuilds outside those pairs and updates both marked README tables. The pair becomes accepted only after merge. Noctalia is updated separately.

## Preparation and handoff

[`watch_release.py`](../scripts/watch_release.py) discovers releases through `gh`; [`overlay_policy.py`](../scripts/overlay_policy.py) defines pair policy. [`prepare_release.py`](../scripts/prepare_release.py) clones the exact base into a temporary checkout without a remote, rechecks upstream identity and rotates the pair. SHA-pinned archives are downloaded over HTTPS and checked for gzip/tar integrity and embedded commit ID. Prepare calculates size, BLAKE2B and SHA512, generates Manifests using `pkgdev`, compares them with the archives and retained entries, and runs `pkgcheck`. It uses pkgcore 0.12.51, pkgdev 0.2.19 and pkgcheck 0.10.49 in a venv on Ubuntu 26.04.

The pinned Portage and stage3 images run `vercmp` and `emerge -pv` for both exact candidate atoms, without network access or GitHub credentials. Prepare checks the allowed changes and builds `candidate.patch` and `release.json` from the checked tree; generated `metadata/md5-cache/` is excluded. The evidence records the base, tree, run, attempt, pair, source changes, archive hashes and resolver result. [`release_handoff.py`](../scripts/release_handoff.py) and [`publish_release.py`](../scripts/publish_release.py) validate that handoff and publish it as a Draft PR. The owner merges manually.

## Recovery

Inspect the job log and remote state before retrying. If Prepare failed, fix the reported cause and start the watcher again; there is no checked artifact to publish. After Publish fails, **Re-run failed jobs** can reuse the successful Prepare artifact from its original attempt while it remains available and `main` and upstream identities remain unchanged. Publish checks the artifact ID, digest, run and original attempt again.

If a branch exists without a PR, a retry can reuse it only when its tree and sole parent match the checked candidate. If the matching Draft PR already exists, it is reported rather than duplicated. If the base changed, start a new watcher run from current `main`. For an expired artifact, conflicting PR or branch, or unknown result, stop and inspect the branch, PR and log; the owner decides how to recover. Do not overwrite or delete an unknown branch.

For checks, GitHub settings and owner acceptance, see [CI and security](CI_AND_SECURITY.en.md).
