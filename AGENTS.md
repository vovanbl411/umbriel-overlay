# Repository instructions

## Scope and sources

This Gentoo overlay packages `gui-wm/umbriel` and `gui-libs/xdg-desktop-portal-umbriel`. Follow [Gentoo Overlay Standard v0.5](https://github.com/vovanbl411/gentoo-overlay-standard/blob/5a471980b05a351bf57b7b60e6ebf0b2a8aa46c8/STANDARD.md) and the [Noctalia reference](https://github.com/vovanbl411/noctalia-overlay/tree/f70ee0614902ae309454f21aa82da08701e1a3fc). The overlay's accepted version and commit pairs are defined only by `automation/accepted-pairs.json`. Keep its `current` and `previous` pairs consistent with ebuilds, Manifests and the marked tables in both READMEs.

Select the highest published stable releases independently, reject drafts, prereleases and RCs, resolve tags to full commit SHAs, and verify `VERSION` at those SHAs. Do not downgrade, change the SHA of an accepted version, overwrite an existing version or replace SHA-based source URIs with tags. Reuse an unchanged component's ebuild. Rotate both components atomically, retaining only the current and previous pairs. Maintain the existing EAPI, slot, keywords and USE semantics. Check upstream packaging and Meson dependencies when reviewing changes. Manual updates require the same source and validation checks.

## Boundaries

Keep changes within the package directories, `automation/accepted-pairs.json`, `scripts/`, `tests/`, `.github/`, `docs/`, `.gitignore`, the READMEs and this file. Do not modify upstream or other overlays, install packages on the host, push, merge, or publish a test PR without explicit authorization. Preserve unrelated work. Keep prepare read-only with respect to the repository, keep GitHub credentials out of the Gentoo container, and publish only a checked candidate as a Draft PR. Do not add a PAT or auto-merge.

## Validation and acceptance

Run:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
git diff --check
```

Prepare verifies sources, archives and Manifests, runs pkgcheck and checks both candidate atoms with the Portage resolver in pinned Gentoo containers. These checks do not prove a build or a working session. Before merge, the owner reviews the exact PR head and CI and builds and tests both components together, including private Wayland protocols and IPC. Document only checks actually performed. See [automation](docs/AUTOMATION.en.md) and [CI and security](docs/CI_AND_SECURITY.en.md) for the workflow and recovery procedures.
