[English](README.md) | [Українська](README.uk.md) | [Español](README.es.md) | [Français](README.fr.md)

# sunshine-handoff

Current version: 0.4.1.

Sunshine packages yield to mainstream ones (migration design, section 6.4). `data/package-map.toml` is the one list of Sunshine-supplied
components and their repository or AUR counterparts. When a counterpart is installed, `sunshine-handoff` sets Sunshine's unpackaged copies
aside (they would shadow the real package), records it in `/var/lib/sunshine/handoff.json`, and `sunshine-toolsync` refuses to write those
paths. Removing the mainstream package brings Sunshine's copy back. Only unpackaged files below `/usr/local` are ever moved, and nothing
changes when the package database cannot be read. A pacman hook runs `apply` after each transaction.

`sunshine-handoff status | apply | skip-paths`.

## Preinstalled packages are one-time copies (`sunshine-sources`)

Packages the image ships ready-built (so installing works offline) are listed in `/usr/share/sunshine/preinstalled.toml`, written when the
image is built. With the internet, during installation or otherwise at the first update, each is installed again from its real source:
an official repository, then Chaotic-AUR, then the AUR, then its git repository, never from `[sunshine]`.

`lib/sunshine-handoff/variants.py` chooses the replacement and `pkgquery.py` feeds it from pacman's sync databases and the AUR RPC.
Outside the official repositories a candidate must provide the exact base name (or have the installed name) and name a known upstream URL:
the installed package's URL, or `url_aliases` (detected from the build recipes by the image build). A source that cannot be read blocks
every weaker source. A differently named variant replaces the installed package only when it declares a conflict with it and the swap
would remove nothing else.

**URL and `provides` are written by the uploader and prove nothing about what is built.** So an AUR recipe is built only after review:
interactively in a terminal, or with `sunshine-sources review NAME` and `--approve COMMIT`. Approval is per commit, so every recipe change
is reviewed again, and unattended runs (installer) leave AUR packages waiting. Git repositories from the image's own list need no approval.

Builds run as an ordinary user (only dependencies and the finished package are installed as root); nothing is ever downgraded; a package
that cannot be fetched or built stays as it is and is retried at the next update. Names the `[sunshine]` repository also carries are held
with `IgnorePkg`. Components marked `adopt = true` in the package map (the store and UNI) are adopted too: when one is installed while `[sunshine]` carries the same name, it is
recorded as AUR-sourced, held with `IgnorePkg` and updated from the AUR, so the repository's older mirror can never replace it. `sunshine-sources update` (run by `sunshine-update`) updates handed-over packages from their sources. A package from a git repository is rebuilt only when its own folder changed there (the git tree of the folder is recorded; the first time, the recipe's version is compared with the installed one), not at every push to a repository that holds many packages.
If an image package was never installed, `apply` can also install it directly from its recorded git source, using the exact manifest name
and subdirectory. Missing packages already handed over are not reinstalled.

Optional administrator choices, `/etc/sunshine/sources.toml`: `[defaults]` and `[package.NAME]` with `preferred`, `pinned`, `excluded`,
`allow_prerelease`, `url_aliases`.

`sunshine-sources status | plan [--explain] | review | apply | update`. Tests: `tests/run.sh` (fixtures; they do not contact the live AUR).

## Packaging policy and this tool

Sunshine OS follows an upstream-first policy: a package that exists upstream (official repositories, Chaotic-AUR, AUR) keeps its upstream
name, `sunshine-*` names are only for Sunshine-specific tools, and `[sunshine]` is treated as part of the AUR side and is the **last**
repository in `pacman.conf` (core, extra, multilib, chaotic-aur, optional repositories chosen with `sunshine-repos`, then sunshine).
Consequences for this tool:

- pacman takes a package from the first repository that has it, so an upstream-named package in `[sunshine]` can no longer shadow the
  official one. The hand-over matters less than before, and the map keeps only components whose upstream counterpart really exists.
- The `IgnorePkg` hold (`sunshine-sources`) stays: it still protects packages that were built from the AUR or git (they are in no sync
  database) from being replaced by a newer copy in `[sunshine]`.
- Editions and moons (`sunshine-edition-*`, `sunshine-moon-*`) are Sunshine-specific and are never handed over.

## Licence

Code: GPL-3.0-or-later, see [LICENSE](LICENSE).
