# CI and security

[Русская версия](CI_AND_SECURITY.md) · [Automation](AUTOMATION.en.md)

## Checks and their limits

CI runs Python unit tests for PRs targeting `main` and pushes to `main`. Run locally:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
git diff --check
```

Prepare checks the release identities, archives, rotation and Manifests, runs `pkgcheck` and resolves both exact candidates with Portage. The artifact records the checked candidate and its base. CI tests, pkgcheck and `emerge -pv` do not establish that the packages build or work in a session. A dry run is a preview, not a validated candidate. Tests using mocks do not establish hosted GitHub permissions, artifact transfer or retry behavior.

## Permissions and artifact checks

Discover and Prepare have `contents: read` and `pull-requests: read`. Package tools run on the runner without the GitHub token in their environment; the Gentoo resolver container receives no GitHub credentials. Publish has `actions: read`, `contents: write` and `pull-requests: write`. Checkout does not persist credentials. Actions use full commit SHAs and container images use digests. The built-in `GITHUB_TOKEN` is used for GitHub operations; no PAT or auto-merge is configured.

Publish runs only for the specified repository, `main`, the watcher workflow ref and schedule or manual events, after successful Prepare and outside dry-run. It checks the origin URL and remote base, the artifact ID, digest, run and original successful Prepare attempt. The download action checks the digest. Publish accepts only the expected regular files, checks source identity again, applies the patch to the base and validates pair rotation, paths, operations, file modes, README tables, Manifests and tree SHA.

Before remote writes, Publish checks the remote base, conflicting open PRs and candidate branch. It creates a branch with a create-only lease; an existing branch is reused only when its tree and sole parent match. A matching open Draft PR is reused. It rechecks the base and branch before creating a PR. See [recovery](AUTOMATION.en.md#recovery) after a partial publication.

## Expected GitHub settings

The owner must verify the effective repository and organization settings:

- Enable Actions. If external Actions are restricted, allow `actions/checkout`, `actions/upload-artifact` and `actions/download-artifact`; workflows pin them to full SHAs. Dependabot checks GitHub Actions weekly.
- Allow GitHub Actions to create pull requests. Give the built-in token only the permissions needed by each job.
- Protect `main` against deletion, uncontrolled pushes and force pushes; require a PR, an up-to-date branch and the **Python unit tests** check. Configure bypass rights so the owner retains control of acceptance.
- Confirm the required check appears on the exact automation PR head and blocks merge when absent or failing. PRs created with `GITHUB_TOKEN` may require approval for their workflow to run; approve the CI run when required rather than bypassing the check.

These are intended settings, not a claim about the current GitHub configuration. Verify inherited rules and permissions as well.

## Owner acceptance

1. Review the exact PR head, base and diff, release notes, source SHAs and packaging changes. Compare upstream Meson dependencies and options with the ebuilds.
2. Check the original successful Prepare attempt, candidate evidence and required CI on the exact head. Resolve failures or missing checks before merge.
3. On Gentoo, preview the exact two candidate atoms with `emerge -pv`, then build and install them. Record the versions, overlay, architecture, USE flags, installation method and results.
4. Test both components in one Umbriel session: startup, display and input, screencast, picker, InputCapture and GlobalShortcuts, including their private Wayland protocols and IPC. Merge manually only after the applicable checks pass.
