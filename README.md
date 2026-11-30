# sunshine-handoff

Sunshine packages yield to mainstream ones (migration design, section 6.4). `data/package-map.toml` is the one list of Sunshine-supplied
components and their repository or AUR counterparts. When a counterpart is installed, `sunshine-handoff` sets Sunshine's unpackaged copies
aside (they would shadow the real package), records it in `/var/lib/sunshine/handoff.json`, and `sunshine-toolsync` refuses to write those
paths. Removing the mainstream package brings Sunshine's copy back. Only unpackaged files below `/usr/local` are ever moved, and nothing
changes when the package database cannot be read. A pacman hook runs `apply` after each transaction.

`sunshine-handoff status | apply | skip-paths`.

## Preinstalled packages are one-time copies (`sunshine-sources`)

Packages the image ships ready-built (so installing works offline) are listed in `/usr/share/sunshine/preinstalled.toml`, written when the
image is built. With the internet, during installation or otherwise at the first update, each is installed again from its real source:
an official repository, then Chaotic-AUR, then the AUR, then its git repository, never from `[sunshine]`. Builds run as an ordinary user
(only dependencies and the finished package are installed as root); nothing is ever downgraded; a package that cannot be fetched or built stays
as it is and is retried at the next update. Names the `[sunshine]` repository also carries are held with `IgnorePkg` so pacman cannot take
them back, and `sunshine-sources update` (run by `sunshine-update`) updates them from their own source.

`sunshine-sources status | plan | apply | update`. Tests: `tests/run.sh`.
