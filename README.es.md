[English](README.md) | [Українська](README.uk.md) | [Español](README.es.md) | [Français](README.fr.md)

# sunshine-handoff

Versión actual: 0.4.1.

Los paquetes de Sunshine ceden ante los principales (diseño de migración, sección 6.4). `data/package-map.toml` es la única lista de los componentes que aporta Sunshine
y sus equivalentes en los repositorios o el AUR. Cuando hay un equivalente instalado, `sunshine-handoff` aparta las copias sin empaquetar de Sunshine
(taparían al paquete real), lo registra en `/var/lib/sunshine/handoff.json` y `sunshine-toolsync` se niega a escribir en esas
rutas. Quitar el paquete principal devuelve la copia de Sunshine. Solo se mueven archivos sin empaquetar bajo `/usr/local`, y nada
cambia cuando no se puede leer la base de datos de paquetes. Un hook de pacman ejecuta `apply` tras cada transacción.

`sunshine-handoff status | apply | skip-paths`.

## Los paquetes preinstalados son copias de una sola vez (`sunshine-sources`)

Los paquetes que la imagen incluye ya compilados (para que la instalación funcione sin conexión) figuran en `/usr/share/sunshine/preinstalled.toml`, escrito al
construir la imagen. Con internet, durante la instalación o, si no, en la primera actualización, cada uno se instala de nuevo desde su fuente real:
un repositorio oficial, luego Chaotic-AUR, luego el AUR, luego su repositorio git, nunca desde `[sunshine]`.

`lib/sunshine-handoff/variants.py` elige el reemplazo y `pkgquery.py` lo alimenta con las bases de datos de sincronización de pacman y la RPC del AUR.
Fuera de los repositorios oficiales, un candidato debe proporcionar el nombre base exacto (o tener el nombre instalado) y nombrar una URL de upstream conocida:
la URL del paquete instalado, o `url_aliases` (detectados de las recetas de compilación al construir la imagen). Una fuente que no se puede leer bloquea
todas las fuentes más débiles. Una variante con otro nombre sustituye al paquete instalado solo cuando declara un conflicto con él y el cambio
no eliminaría nada más.

**La URL y `provides` los escribe quien sube el paquete y no prueban nada sobre lo que se compila.** Por eso una receta del AUR se compila solo tras su revisión:
de forma interactiva en un terminal, o con `sunshine-sources review NAME` y `--approve COMMIT`. La aprobación es por commit, de modo que cada cambio de receta
se revisa de nuevo, y las ejecuciones desatendidas (instalador) dejan los paquetes del AUR en espera. Los repositorios git de la lista propia de la imagen no necesitan aprobación.

Las compilaciones se ejecutan como usuario normal (solo las dependencias y el paquete terminado se instalan como root); nunca se degrada nada; un paquete
que no se puede obtener o compilar se queda como está y se reintenta en la siguiente actualización. Los nombres que el repositorio `[sunshine]` también incluye se retienen
con `IgnorePkg`. Los componentes marcados `adopt = true` en el mapa de paquetes (la tienda y UNI) también se adoptan: cuando uno está instalado mientras `[sunshine]` lleva el mismo nombre, se
registra como procedente del AUR, se retiene con `IgnorePkg` y se actualiza desde el AUR, de modo que el espejo más antiguo del repositorio nunca pueda sustituirlo. `sunshine-sources update` (lo ejecuta `sunshine-update`) actualiza los paquetes cedidos desde sus fuentes. Un paquete de un repositorio git se recompila solo cuando cambió su propia carpeta allí (se registra el árbol git de la carpeta; la primera vez se compara la versión de la receta con la instalada), no en cada push a un repositorio que contiene muchos paquetes.
Si un paquete de la imagen nunca se instaló, `apply` también puede instalarlo directamente desde su fuente git registrada, usando el nombre exacto del manifiesto
y el subdirectorio. Los paquetes ausentes ya cedidos no se reinstalan.

Elecciones opcionales del administrador, `/etc/sunshine/sources.toml`: `[defaults]` y `[package.NAME]` con `preferred`, `pinned`, `excluded`,
`allow_prerelease`, `url_aliases`.

`sunshine-sources status | plan [--explain] | review | apply | update`. Pruebas: `tests/run.sh` (fixtures; no contactan con el AUR real).

## Política de empaquetado y esta herramienta

Sunshine OS sigue una política de upstream primero: un paquete que existe en el upstream (repositorios oficiales, Chaotic-AUR, AUR) conserva su nombre
del upstream, los nombres `sunshine-*` son solo para herramientas específicas de Sunshine, y `[sunshine]` se trata como parte del lado AUR y es el **último**
repositorio en `pacman.conf` (core, extra, multilib, chaotic-aur, repositorios opcionales elegidos con `sunshine-repos`, y luego sunshine).
Consecuencias para esta herramienta:

- pacman toma un paquete del primer repositorio que lo tiene, así que un paquete con nombre del upstream en `[sunshine]` ya no puede tapar al
  oficial. La cesión importa menos que antes, y el mapa solo conserva los componentes cuyo equivalente del upstream existe de verdad.
- La retención con `IgnorePkg` (`sunshine-sources`) se mantiene: sigue protegiendo a los paquetes compilados desde el AUR o git (no están en ninguna base de datos
  de sincronización) de ser reemplazados por una copia más nueva en `[sunshine]`.
- Las ediciones y lunas (`sunshine-edition-*`, `sunshine-moon-*`) son específicas de Sunshine y nunca se ceden.

## Licencia

Código: GPL-3.0-or-later, véase [LICENSE](LICENSE).
