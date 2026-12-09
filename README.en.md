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

   Use versions from the same table row. Do not mix versions from different pairs. Umbriel’s `jemalloc` flag enables that allocator and requires glibc; `screencast` adds a runtime dependency on the portal. The portal’s `picker` flag builds the source picker based on noctalia-ui and is on by default. Configure the flags in `/etc/portage/package.use/`.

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

## Maintainer documentation

- [Release automation](docs/AUTOMATION.en.md): sources, rotation, execution and recovery.
- [CI and security](docs/CI_AND_SECURITY.en.md): checks, GitHub settings and PR acceptance.
