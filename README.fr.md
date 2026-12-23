[English](README.md) | [Українська](README.uk.md) | [Español](README.es.md) | [Français](README.fr.md)

# sunshine-handoff

Version actuelle : 0.4.1.

Les paquets Sunshine s'effacent devant les paquets courants (conception de la migration, section 6.4). `data/package-map.toml` est l'unique liste des composants fournis par Sunshine
et de leurs équivalents dans les dépôts ou l'AUR. Quand un équivalent est installé, `sunshine-handoff` met de côté les copies non empaquetées de Sunshine
(elles masqueraient le vrai paquet), l'enregistre dans `/var/lib/sunshine/handoff.json`, et `sunshine-toolsync` refuse d'écrire dans ces
chemins. Retirer le paquet courant ramène la copie de Sunshine. Seuls les fichiers non empaquetés sous `/usr/local` sont déplacés, et rien
ne change quand la base de données des paquets est illisible. Un hook pacman exécute `apply` après chaque transaction.

`sunshine-handoff status | apply | skip-paths`.

## Les paquets préinstallés sont des copies uniques (`sunshine-sources`)

Les paquets que l'image fournit déjà compilés (pour que l'installation fonctionne hors ligne) sont listés dans `/usr/share/sunshine/preinstalled.toml`, écrit lors de la
construction de l'image. Avec internet, pendant l'installation ou sinon à la première mise à jour, chacun est réinstallé depuis sa vraie source :
un dépôt officiel, puis Chaotic-AUR, puis l'AUR, puis son dépôt git, jamais depuis `[sunshine]`.

`lib/sunshine-handoff/variants.py` choisit le remplaçant et `pkgquery.py` l'alimente à partir des bases de synchronisation de pacman et de la RPC de l'AUR.
En dehors des dépôts officiels, un candidat doit fournir le nom de base exact (ou porter le nom installé) et désigner une URL amont connue :
l'URL du paquet installé, ou `url_aliases` (détectés à partir des recettes de compilation lors de la construction de l'image). Une source illisible bloque
toute source plus faible. Une variante de nom différent ne remplace le paquet installé que si elle déclare un conflit avec lui et que l'échange
ne supprimerait rien d'autre.

**L'URL et `provides` sont écrits par celui qui téléverse et ne prouvent rien sur ce qui est compilé.** Une recette AUR n'est donc compilée qu'après relecture :
de façon interactive dans un terminal, ou avec `sunshine-sources review NAME` et `--approve COMMIT`. L'approbation est par commit, de sorte que chaque changement de recette
est relu, et les exécutions sans surveillance (installateur) laissent les paquets AUR en attente. Les dépôts git de la liste propre à l'image n'ont pas besoin d'approbation.

Les compilations s'exécutent sous un utilisateur ordinaire (seuls les dépendances et le paquet terminé sont installés en root) ; rien n'est jamais rétrogradé ; un paquet
qui ne peut pas être récupéré ou compilé reste tel quel et est retenté à la prochaine mise à jour. Les noms que le dépôt `[sunshine]` porte aussi sont retenus
avec `IgnorePkg`. Les composants marqués `adopt = true` dans la carte des paquets (la boutique et UNI) sont aussi adoptés : lorsque l'un est installé alors que `[sunshine]` porte le même nom, il est
enregistré comme provenant de l'AUR, retenu avec `IgnorePkg` et mis à jour depuis l'AUR, de sorte que l'ancien miroir du dépôt ne puisse jamais le remplacer. `sunshine-sources update` (exécuté par `sunshine-update`) met à jour les paquets transférés depuis leurs sources. Un paquet d'un dépôt git n'est recompilé que si son propre dossier y a changé (l'arbre git du dossier est enregistré ; la première fois, la version de la recette est comparée à celle installée), et non à chaque push vers un dépôt qui contient de nombreux paquets.
Si un paquet de l'image n'a jamais été installé, `apply` peut aussi l'installer directement depuis sa source git enregistrée, en utilisant le nom exact du manifeste
et le sous-répertoire. Les paquets manquants déjà transférés ne sont pas réinstallés.

Choix facultatifs de l'administrateur, `/etc/sunshine/sources.toml` : `[defaults]` et `[package.NAME]` avec `preferred`, `pinned`, `excluded`,
`allow_prerelease`, `url_aliases`.

`sunshine-sources status | plan [--explain] | review | apply | update`. Tests : `tests/run.sh` (jeux de données ; ils ne contactent pas l'AUR réel).

## Politique d'empaquetage et cet outil

Sunshine OS suit une politique « amont d'abord » : un paquet qui existe en amont (dépôts officiels, Chaotic-AUR, AUR) garde son nom
amont, les noms `sunshine-*` ne sont que pour les outils propres à Sunshine, et `[sunshine]` est traité comme faisant partie du côté AUR et est le **dernier**
dépôt dans `pacman.conf` (core, extra, multilib, chaotic-aur, dépôts facultatifs choisis avec `sunshine-repos`, puis sunshine).
Conséquences pour cet outil :

- pacman prend un paquet dans le premier dépôt qui le possède, donc un paquet au nom amont dans `[sunshine]` ne peut plus masquer
  l'officiel. Le transfert compte moins qu'avant, et la carte ne garde que les composants dont l'équivalent amont existe vraiment.
- La retenue `IgnorePkg` (`sunshine-sources`) reste : elle protège toujours les paquets compilés depuis l'AUR ou git (ils ne sont dans aucune base
  de synchronisation) contre le remplacement par une copie plus récente dans `[sunshine]`.
- Les éditions et Moons (`sunshine-edition-*`, `sunshine-moon-*`) sont propres à Sunshine et ne sont jamais transférées.

## Licence

Code : GPL-3.0-or-later, voir [LICENSE](LICENSE).
