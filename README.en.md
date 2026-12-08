# Umbriel overlay

[Русский](README.md)

This Gentoo overlay provides two packages from [Umbriel](https://github.com/noctalia-dev/umbriel): the Wayland compositor and its [XDG Desktop Portal backend](https://github.com/noctalia-dev/xdg-desktop-portal-umbriel). Syncing the overlay fetches ebuilds and Manifests.

## For users

### Connect and install

1. Create `/etc/portage/repos.conf/umbriel-overlay.conf`:

   ```ini
   [umbriel-overlay]
   location = /var/db/repos/umbriel-overlay
   sync-type = git
   sync-uri = https://github.com/vovanbl411/umbriel-overlay.git
   auto-sync = yes
   ```

2. Sync the overlay:

   ```sh
   emerge --sync umbriel-overlay
   ```

   This command fetches overlay files.

3. Both packages have `KEYWORDS="~amd64"`. Add the exact atoms from the accepted pair table to `/etc/portage/package.accept_keywords/umbriel-overlay`, replacing the version placeholders with the values from `current`:

   ```text
   =gui-wm/umbriel-<Umbriel-version> ~amd64
   =gui-libs/xdg-desktop-portal-umbriel-<portal-version> ~amd64
   ```

4. Preview dependency resolution, then install the pair as a separate command:

   ```sh
   emerge -pv '=gui-wm/umbriel-<Umbriel-version>' '=gui-libs/xdg-desktop-portal-umbriel-<portal-version>'
   emerge '=gui-wm/umbriel-<Umbriel-version>' '=gui-libs/xdg-desktop-portal-umbriel-<portal-version>'
   ```

   Use versions from the same table row. Do not mix versions from different pairs. Umbriel provides the `jemalloc` and `screencast` USE flags; the portal provides `picker` (enabled by default). Configure them separately in `/etc/portage/package.use/`.

### Accepted pair and rollback

[`automation/accepted-pairs.json`](automation/accepted-pairs.json) is the source of truth for the version-to-full-upstream-SHA mapping. `current` identifies the pair accepted on the default branch. In a Draft PR, the table shows a candidate; it becomes accepted only after the PR is merged.

Umbriel and the portal follow their own stable release versions, such as `1.0.0`. The overlay may retain a snapshot pair with timestamped `_pre` and `_p` versions for rollback. Each ebuild pins a full upstream commit SHA.

<!-- accepted-pairs:start -->
| Status | Umbriel / portal versions | Umbriel / portal SHAs |
| --- | --- | --- |
| Current accepted pair | `1.0.0` / `1.0.0` | `7bf60c5823f2bde80ea5878352dd399c1addbd62` / `605ae52badf5895c9c7d9fc577fb152f2aed5896` |
| Previous accepted pair | `0.1.0_pre20261206151007` / `0.1.0_p20261206144525` | `2ef6eb885bdfbce23e16f7294572ab3d02ecb6b9` / `62bb04560bd8a073049259c130533ac8d3126607` |
<!-- accepted-pairs:end -->

The overlay keeps the current combination (`current`) and the previous combination for rollback (`previous`). When a package's version and SHA stay the same, both combinations use the same ebuild.

To roll back, sync the overlay, select both versions from the `previous` row, allow the corresponding `~amd64` atoms, and install the pair using those exact Portage atoms.

## Maintaining the overlay

### How updates are prepared

[Prepare Umbriel releases](.github/workflows/prepare-umbriel-releases.yml) runs daily at `06:23 UTC` and can also be started manually on `main` in `vovanbl411/umbriel-overlay`. The entry points are `scripts/watch_umbriel.py` for discovery, `scripts/prepare_umbriel.py` for rotation, and `scripts/umbriel_handoff.py` for the candidate handoff.

1. Check for an open automation PR, including a legacy snapshot PR. If one exists, stop before contacting upstream.
2. Select the highest published stable version independently from [Umbriel Releases](https://github.com/noctalia-dev/umbriel/releases) and [portal Releases](https://github.com/noctalia-dev/xdg-desktop-portal-umbriel/releases). Skip drafts, prereleases, and release candidates.
3. Resolve each relevant tag to a full commit SHA and verify its version against the pinned source. Stop on metadata or SHA conflicts and skip versions older than the accepted versions.
4. Prepare an update when either package has a newer release. Move the old `current` to `previous`, reuse the unchanged package's ebuild, and remove versions outside the two combinations.
5. In pinned Gentoo images, generate Manifests from downloaded archives, verify version ordering with Portage, run `pkgcheck scan --exit`, and run `emerge -pv` for the exact versions.
6. The publish job downloads the artifact by ID, checks the run and attempt, and verifies its SHA-256 before extraction. It then verifies the tree, version state, and final diff. Before creating the branch, it checks the `main` SHA and confirms there are no open automation PRs. Before opening the Draft PR, it checks both refs and open PRs again.

The PR names the packages that changed and records both packages' old and new versions and full SHAs, release links, upstream comparisons, and the checks that ran. Packaging comparisons cover `PACKAGING.md`, `meson.build`, `meson_options.txt`, `VERSION`, and `flake.lock`.

The prepare job has no repository write permission, and the Gentoo container receives no GitHub credentials. The automation does not install Umbriel, build the packages, test a session, merge a PR, or enable auto-merge. `pkgcheck` checks ebuild metadata, and `emerge -pv` checks dependency resolution.

A manual run accepts the `dry_run` input. In this mode, the workflow runs discovery and shows the plan, but skips container validation and creates no artifact, branch, commit, or PR. A successful `dry_run` does not confirm a local container prepare.

### Recover from a publication failure

Open the publish job summary and log. The summary records the branch creation request, the confirmed branch SHA, the Draft PR request, and the PR number once confirmed. If GitHub's response is lost, check open PRs and the `automation/umbriel-release-…` ref on GitHub first.

- If the Draft PR is already open, verify its target branch, head SHA, and diff, then continue with the normal review.
- If only the branch remains, run the full workflow from the current `main`. If the base is still current, you can select **Re-run all jobs**. The workflow prepares the candidate again and reuses the branch only if its tree and sole parent commit match. If the base or tree differs, the owner checks the branch and related PRs and decides whether to delete the stale branch manually before starting a new run.
- If neither the branch nor the PR exists, run the full workflow from the current `main`. After a publish failure, **Re-run failed jobs** retains the previous attempt's artifact, so the attempt check stops publication.

Distfiles come from upstream. The workflow publishes only the branch and Draft PR.

### GitHub settings

These are repository setup instructions.

- Enable GitHub Actions. If the repository allows only selected Actions, allow `actions/checkout`, `actions/upload-artifact`, and `actions/download-artifact` at the SHAs used in the workflow's `uses:` entries. GitHub matches pinned SHAs against the allowlist; see [GitHub's allowed-actions settings](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository).
- Under **Settings → Actions → General → Workflow permissions**, keep the minimum default `GITHUB_TOKEN` permissions and enable **Allow GitHub Actions to create and approve pull requests**; otherwise, the publish job cannot create a Draft PR. The workflow gives prepare `contents: read` and `pull-requests: read`, and publish `contents: write` and `pull-requests: write`.
- For the default branch, require the **Python unit tests** check from the [Python unit tests](.github/workflows/ci.yml) workflow, with GitHub Actions as its source. Require the PR branch to be up to date before merging.
- Before merging, install the pair and check it in an Umbriel session: startup, input, display output, Noctalia if used, screen sharing, and the portal picker.

A PR created with `GITHUB_TOKEN` may leave its `pull_request` workflow run awaiting approval. After reviewing the changes, a user with write access must select **Approve workflows to run**. See [GitHub's documentation on triggering workflows from workflows](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow). PATs, GitHub Apps, and `pull_request_target` are not used to bypass this approval.

### Repeat the container checks

Prepare a separate clean overlay copy whose `accepted-pairs.json`, ebuilds, and Manifests already contain the candidate and fallback pairs. From the repository root, run:

```sh
set -eu
GENTOO_PORTAGE_IMAGE='gentoo/portage@sha256:ce69e5b771bfe9404731e846b835346c34f2c82817ac3626f13af198689a1961'
GENTOO_STAGE3_IMAGE='gentoo/stage3@sha256:d8536e52677e3efe4caf048ca588bc685bc2d24d7fdfc882de1cdc6d38c81d96'
OVERLAY_DIR="$(mktemp -d)"
CONTAINER_NAME='umbriel-portage-check'
trap 'docker rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true; rm -rf "$OVERLAY_DIR"' EXIT

mkdir -p "$OVERLAY_DIR/gui-wm" "$OVERLAY_DIR/gui-libs"
cp -a automation metadata profiles scripts "$OVERLAY_DIR/"
cp -a gui-wm/umbriel "$OVERLAY_DIR/gui-wm/"
cp -a gui-libs/xdg-desktop-portal-umbriel "$OVERLAY_DIR/gui-libs/"
docker create --name "$CONTAINER_NAME" "$GENTOO_PORTAGE_IMAGE" /bin/true
docker run --rm --volumes-from "$CONTAINER_NAME" \
  --mount "type=bind,src=$OVERLAY_DIR,dst=/overlay" \
  --env OVERLAY_UID="$(id -u)" --env OVERLAY_GID="$(id -g)" \
  "$GENTOO_STAGE3_IMAGE" /bin/bash -e -c '
    mkdir -p /etc/portage/repos.conf
    printf "[umbriel-overlay]\nlocation = /overlay\nmasters = gentoo\nauto-sync = no\n" > /etc/portage/repos.conf/umbriel-overlay.conf
    printf "[gentoo]\nlocation = /var/db/repos/gentoo\nauto-sync = no\n" > /etc/portage/repos.conf/gentoo.conf
    emerge --oneshot dev-util/pkgcheck
    PYTHONPATH=/overlay/scripts python3 /overlay/scripts/gentoo_validate.py
    chown -R "$OVERLAY_UID:$OVERLAY_GID" /overlay
  '
```

The image digests are set in `.github/workflows/prepare-umbriel-releases.yml`. Change them only as a compatible pair, then repeat the full check. Temporary resolver keyword and USE overrides are in `scripts/gentoo_validate.py`; change them only in response to new `emerge -pv` output, then repeat container validation. Do not run `--autounmask`.

### Manual checks and limits

Before merging, verify both candidate packages in the same Umbriel session, even if only one changed. Test startup, display output, input, screen sharing and the picker, InputCapture, and GlobalShortcuts. The portal uses private Wayland protocols and compositor IPC, so matching ebuild versions alone cannot establish compatibility.

The updater changes only the pinned SHA when creating a new ebuild. During review, check upstream packaging changes against the ebuild dependencies and build options.

CI runs the Python tests. The container checks the ebuilds, Manifests, and dependency resolution. Building the packages and testing the session require separate verification. Record the container and artifact results separately from a GitHub `dry_run`, which only checks discovery. Noctalia updates follow a separate process.
