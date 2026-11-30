# sunshine-handoff

Sunshine packages yield to mainstream ones (migration design, section 6.4). `data/package-map.toml` is the one list of Sunshine-supplied
components and their repository or AUR counterparts. When a counterpart is installed, `sunshine-handoff` sets Sunshine's unpackaged copies
aside (they would shadow the real package), records it in `/var/lib/sunshine/handoff.json`, and `sunshine-toolsync` refuses to write those
paths. Removing the mainstream package brings Sunshine's copy back. Only unpackaged files below `/usr/local` are ever moved, and nothing
changes when the package database cannot be read. A pacman hook runs `apply` after each transaction.

`sunshine-handoff status | apply | skip-paths`. Tests: `tests/run.sh`.
