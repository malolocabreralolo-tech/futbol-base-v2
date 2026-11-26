# La base en piezas

La web sale de una base de datos, `futbolbase.db`, que el bot actualiza cada hora. Hasta la parte D vivía dentro de
git, entera; el 26/11/2026 ocupaba 46 MB y, con todas las categorías y las actas de siete temporadas, pasará de
200 MB. Y hay tres límites:

- **GitHub no admite ficheros de más de 100 MB** (avisa desde 50). Aquí se avisa desde 80 y no se sube nada
  desde 95, para no llegar nunca a un push rechazado.
- **GitHub Pages admite 1024 MB por sitio.** Hoy publica todo `main`; las tareas siguientes lo dejan en solo
  la web.
- **La base entera no puede ir en un fichero**: con 280 MB ya no cabe en git.

Por eso la base se guarda en git **partida en piezas**, en la carpeta `base/`, y se monta en `futbolbase.db`
al empezar cada trabajo. Para todo el código la base sigue siendo una, con el mismo esquema: solo cambia cómo
se guarda. El módulo que lo hace es `scripts/piezas.py` (solo la biblioteca estándar).

En la fase 1 de la transición **mandaba `futbolbase.db`**: las piezas iban a su lado y se comprobaba en cada
subida que eran iguales a ella. En la fase 2 **mandaron las piezas**: cada pasada montaba la base de `base/`, y
`futbolbase.db` seguía en git, idéntica. Desde la fase 3 **`futbolbase.db` no está en git**: solo sus piezas, y
quien la lee la monta antes (`.gitignore` la deja fuera). Las fases, más abajo.

## Qué hay en `base/`

| Fichero | Qué lleva | Hoy |
|---|---|---|
| `comun.db` | El esquema entero (tablas, índices, la vista `match_staff`) y todas las filas de todas las tablas salvo las de `appearances`, `match_events` y `match_staff_all`, que van vacías (con sus índices). Su `sqlite_sequence`, `user_version` y `application_id`, los de la base. | 10,6 MB |
| `actas-<AAAA-AAAA>.db` | Solo esas tres tablas, con el `CREATE TABLE` de la base letra a letra y sin índices secundarios, y sus filas de los partidos de esa temporada (`matches.group_id → groups.season_id → seasons.name`). Una temporada sin filas no tiene pieza. | de 1,1 (2020-21) a 3,8 MB (2025-26) |
| `piezas.json` | El manifiesto: qué piezas hay, sus bytes y las filas de cada tabla. | 2 KB |

Todas las piezas, 31,9 MB (medido el 25/11/2026 sobre una copia de la base). Con ×7 actas se esperan
45-60 MB la común, 25-30 MB la mayor de temporada y 250-300 MB en total.

Las piezas van en **modo de diario `DELETE`**, nunca WAL: git solo sube el fichero, y lo que quedara en un
`-wal` se perdería. La base montada sí va en WAL, como la de hoy.

El manifiesto tiene este formato (formato 1), escrito con `json.dumps(…, ensure_ascii=False, indent=2,
sort_keys=True)` y un salto de línea al final:

```json
{"formato": 1, "piezas": {"comun.db": {"bytes": 11091968, "filas": {"matches": 41234, "…": 0}},
                          "actas-2025-2026.db": {"bytes": 4005888,
                                                 "filas": {"appearances": 0, "match_events": 0, "match_staff_all": 0}}}}
```

En `comun.db`, todas las tablas menos las tres pesadas y `sqlite_sequence`; en cada `actas-…`, las tres.

### La identidad de cada fila

Cada fila conserva su **identidad**, que es lo que se compara y lo que se copia:

- en una tabla `WITHOUT ROWID` (`appearances`), su clave primaria;
- en una con `INTEGER PRIMARY KEY` (`matches`, `match_events`, `players`…), esa columna, que es el rowid;
- en las demás (`match_staff_all`, `venues`, `fp_goals`, `raw_imports`, `standings_detail`…), su `rowid`, que
  se copia explícito.

Montar devuelve la base con los mismos `rowid`. Y dos filas iguales salvo el rowid (dos veces el mismo cargo
del cuerpo técnico en un acta) siguen siendo dos.

## Las tres órdenes

Desde la raíz del repositorio. Por defecto, `--db futbolbase.db` y `--piezas base`.

### `python3 scripts/piezas.py montar [--db F] [--piezas D] [--solo-comun] [--contra F] [--forzar]`

Arma la base en un temporal junto al destino (`.futbolbase.db.<azar>.tmp`): copia `comun.db` (con su
`quick_check`), le añade las filas de cada pieza de temporada y la deja en WAL. Antes de ponerla en su sitio
comprueba que cuadra con el manifiesto: los `.db` de la carpeta son exactamente los que nombra, cada uno con
sus bytes, cada tabla con sus filas, las pesadas de `comun.db` vacías y el mismo `CREATE TABLE` de las
pesadas en todas. Si algo no cuadra, el destino no se toca.

- Si junto al destino hay un `-wal` (o un `-journal`) **con datos**, no monta: serían cambios sin volcar de
  otra sesión, y una base nueva con el WAL de otra es una base rota. Vacíos, los quita con el `-shm`.
- Con `--contra F`, antes de ponerla la compara con `F` (lo mismo que `comparar`); si no son iguales, para
  sin tocar el destino.
- Con `--solo-comun`, solo `comun.db`: las tres pesadas, vacías. Para los trabajos que solo leen la parte
  común.
- Escribe la marca `<destino>.piezas` («La marca de procedencia», abajo): de qué piezas sale la base montada.
- No pisa una base que se montó o se partió aquí y ha cambiado desde entonces **sin partir** (esos cambios se
  perderían), ni una cuyo `partir` se cortó: lo dice y para. Con `--forzar`, la pisa igual.

Salida: `montada futbolbase.db: 9 piezas, 437942 apariciones`.

### `python3 scripts/piezas.py partir [--db F] [--piezas D]`

Deja en `base/` las piezas de la base, **tocando solo las que cambian**. Lee la base en solo lectura.

1. Quita los temporales de un corte anterior y, si una pieza tiene un `-journal` al lado (una transacción
   cortada), la abre en escritura: SQLite la devuelve a su último commit.
2. Si hay filas pesadas sin temporada (su partido, su grupo o su temporada no están), para y dice cuántas y
   de qué partidos: no se sabría dónde guardarlas.
3. Por cada pieza:
   - si falta, está rota, no está en modo `DELETE` o su esquema no es el de la base, se **rehace entera** en
     un temporal y se pone en su sitio con `os.replace`;
   - si no, se adjunta en solo lectura y se cuentan las diferencias con un `EXCEPT` en los dos sentidos
     contra las filas de la base de esa temporada. **Sin diferencias no se abre en escritura**: ni un byte
     cambia y git no ve nada. Con ellas, en una transacción, se borran por identidad las filas que sobran o
     cambiaron y se insertan las nuevas o cambiadas; antes del commit se comprueba que cada tabla tiene las
     filas de la base. En `comun.db`, además, se igualan `sqlite_sequence`, `user_version` y
     `application_id`.
4. Borra la pieza de una temporada que se ha quedado sin filas.
5. Escribe el manifiesto el último (temporal y `os.replace`), solo si cambia, y después la marca `<db>.piezas`.

Antes de escribir nada mira la marca de la base (si manda: abajo): si las piezas han cambiado desde que se montó o
se partió, **no parte** («es de otras piezas»): la base es vieja (un `git pull` trajo piezas nuevas y no se volvió a
montar) y partirla pisaría en `base/` lo que trajo. Justo antes de la primera escritura la marca pasa a «partiendo»,
y apunta cada pieza que escribe: si `partir` falla antes de escribir nada (una fila sin temporada, un trigger), la
marca se queda como estaba; tras un corte a medias, otro `partir` lo reanuda, pero solo si cada fichero de `base/` es
el de cuando empezó o el que él mismo escribió (si no, «es de otras piezas»).

Volver a llamarla tras un corte arregla lo que quedó a medias.

Una tabla nueva de la base va sola a `comun.db`. Un cambio de esquema rehace la pieza afectada: `comun.db`
con cualquier cambio (lleva el esquema entero), y las de temporada solo si cambia el `CREATE TABLE` de una
pesada (no llevan índices secundarios, así que un índice nuevo no las toca).

No se parten (para, con `PiezasError`): una base con **triggers** (se dispararían al montarla), con una tabla
interna que no sea `sqlite_sequence` (`sqlite_stat1` de un `ANALYZE`), con tablas virtuales, una base sin
actas cuando las piezas sí tienen (montada con `--solo-comun`), una montada con `--solo-comun` (su marca lo dice) o
una montada de otras piezas (arriba).

### La marca de procedencia (`<db>.piezas`)

La escriben `montar` y `partir` junto a la base (`futbolbase.db.piezas`, fuera de git: es de cada copia), en una línea
de JSON: el estado (`montada`, `partida` o `partiendo`), si se montó solo la parte común y:

- con `montada` y `partida`, la **huella de las piezas** (`huella_piezas`: el sha256 del contenido de `piezas.json` y
  de cada pieza, no solo sus bytes y filas: un cambio en sitio, un marcador, deja la pieza con los mismos bytes y el
  manifiesto igual) y el sha256 de la base en ese momento;
- con `partiendo`, el sha256 de cada fichero de `base/` cuando empezó y el de cada uno que ya ha escrito.

**Solo manda cuando la base no está en git** (`base_en_git`: `git ls-files --error-unmatch futbolbase.db`): en la
fase 2, con `futbolbase.db` versionada, protege git (no trae una base nueva encima de una cambiada a mano) y la base y
las piezas de un mismo commit son la misma; y no hay forma de saber por el fichero si lo escribió git (un `git pull`
puede dejarlo con el mismo inodo y otro contenido). Así, en la fase 2 `partir` y `montar` siguen como siempre, haya
la marca que haya. Fuera de un repositorio (la copia del PC, que monta en su carpeta de copias y borra la marca) y
desde la fase 3, manda la marca:

- `partir` no parte una base montada de otras piezas (arriba);
- `montar` no tira cambios sin partir;
- en GitHub cada pasada empieza de un checkout limpio, sin marca: `montar` la escribe y `partir` la encuentra igual.

La de antes de este cambio (una línea con el sha256 de `piezas.json`) se lee como «sin procedencia», salvo
`solo-comun`.

Salida: `partida futbolbase.db: 0 creadas, 2 cambiadas, 0 borradas, 7 sin cambios` y una línea
`  actas-2025-2026.db: +22 -22` por cada pieza cambiada.

### `python3 scripts/piezas.py verificar [--db F] [--piezas D]`

¿Se pueden subir las piezas? Monta las piezas en un directorio temporal del sistema y compara la montada con
la base, tabla a tabla, con una **huella** de todas sus filas: un sha256 de cada fila como `repr(tuple(fila))`
en el orden de su identidad (`repr` distingue 1, 1.0, '1' y b'1', y da todos los decimales de un REAL). Lo
que no sea idéntico, esquema incluido, no se sube. Además mira:

- un `-journal` en la carpeta: «partir se cortó a medias»;
- una pieza que no está en modo `DELETE` (bytes 18 y 19 de la cabecera);
- una pieza del manifiesto que ha desaparecido mientras su temporada tiene filas;
- un fichero en `base/` que no es una pieza del manifiesto (un resto de un corte);
- la pieza mayor: desde 95 MB, «la pieza … ocupa 96 MB y GitHub no admite más de 100».

Salida: `piezas iguales a la base: 30 tablas; la mayor, comun.db (10,6 MB); en total 31,9 MB`, o una línea
por motivo y sale con 1.

### `python3 scripts/piezas.py comparar --db F --piezas D`

Monta `D` en un temporal y lo compara con `F`. Escribe `iguales` o una línea por diferencia
(«appearances: 437942 filas y 437941»).

## Lo medido (25/11/2026, sobre una copia de la base, en este PC)

| Qué | Tiempo |
|---|---|
| Partir desde cero (9 piezas) | 2,5 s |
| Partir sin cambios (EXCEPT en las 9 piezas) | 3,4 s |
| Partir con un acta cambiada (su pieza y `comun.db`, en sitio) | 4,9 s |
| Montar (437.942 apariciones, 146.619 sucesos, 72.908 del cuerpo técnico) | 2,3 s |
| Comparar (huella de todas las tablas de las dos bases) | 8,1 s |
| Verificar (montar + comparar) | 10,7 s |

La base montada ocupa 42,9 MB (41,0 la de git: los índices se rellenan sin ordenar). Con ×7 actas, todo se
multiplica por algo menos de 7 (unos 20 s partir sin cambios, 70 s verificar).

Otra vez el 26/11/2026, con las seis categorías (la de git, 46,4 MB; montada, 48,1 MB; 442.806 apariciones):
partir desde cero, 4,5 s; partir sin cambios, 4,1 s; montar, 2,9 s (12,6 s con `--contra`, la fase 2); verificar,
12,8 s; `base_sana.py`, 2,0 s. Las piezas: `comun.db` 15,3 MB y las de temporada de 1,1 (2020-21) a 3,8 MB
(2025-26), 36,8 MB en total. El ZIP de la descarga, 13,4 MB con la base de git y 14,0 MB con la montada (la de
la pasada: los índices, sin ordenar), en unos 5 s; la rama `web`, 1244 ficheros y 83,4 MB (el árbol, 0,3 s; la
primera subida a un remoto local, 9 s).

## Cómo se trabaja con la base a mano

Desde la fase 3, `futbolbase.db` no está en git. **Tras cada `git pull`** (o `git switch`, o un rebase que traiga
piezas nuevas), `python3 scripts/piezas.py montar`: la base de la carpeta es la que se montó la última vez, y
`git pull` no la cambia (el `git pull` que trajo la fase 3 la borró: estaba en git y dejó de estarlo). Si no se
monta:

- las órdenes que abren la de la raíz y no la encuentran paran con «futbolbase.db no está montada: python3
  scripts/piezas.py montar» (`db.get_connection`);
- con una base montada de otras piezas, la suite no empieza («futbolbase.db es de otras piezas»: la marca de
  procedencia lleva la huella del contenido de las piezas, así que lo ve también tras un cambio en sitio); sin base,
  en local, las pruebas sobre la base real se saltan como siempre, y en GitHub la suite no empieza;
- y `partir` no parte la base vieja («es de otras piezas»): no pisa lo que trajo el `git pull`.

Para cambiar la base a mano, con el bot parado (como en el cambio a la fase 3, abajo) y sin nada en marcha:

```sh
git pull && python3 scripts/piezas.py montar   # base/ → futbolbase.db, las piezas de main de ahora
python3 scripts/…                              # la orden que sea, sobre futbolbase.db
python3 scripts/piezas.py partir               # futbolbase.db → base/ (solo lo que cambió)
python3 scripts/piezas.py verificar            # las piezas vueltas a montar son la base
git add -A base/                               # y el commit, con lo demás que haya cambiado
```

Si `partir` dice «es de otras piezas», se monta otra vez, se repite la orden y se parte. Si se cambió la base y no
se partió, `montar` no la pisa («tiene cambios sin partir»): se parte antes o, si esos cambios no valen,
`montar --forzar`.

Antes de montar, cierra todo lo que tenga la base abierta: montar la cambia por otro fichero (`os.replace`), y
un programa que la tuviera abierta seguiría escribiendo en la vieja. Si queda un `futbolbase.db-wal` con datos (una
sesión que no cerró), montar se niega: ciérrala o, si lo que tenía no vale, borra la base y su `-wal` y monta.

En la fase 2, la base y sus piezas se subían siempre juntas (`partir`, `verificar`, `git add futbolbase.db` y
`git add -A base/`) y la pasada siguiente exigía que fueran la misma (`--contra`), sin montar en local (con la base
en git la marca no manda, y `montar` habría pisado sin avisar una base cambiada a mano); en la fase 1 bastaba con
cambiar `futbolbase.db`.

Casos raros, con la marca mandando (desde la fase 3; el último, también en la fase 2):

- **Una pieza tocada a mano** (no por git: rota, pasada a WAL…) cuenta como piezas que han cambiado: `partir` dice
  «es de otras piezas». Si la buena es la base, se borra la marca (`rm futbolbase.db.piezas`) y se parte: la rehace.
  Si la buena son las demás piezas y la base no tiene cambios propios, `montar --forzar` y se repite la orden.
- **Restaurar la base con `cp` encima** de la montada: `montar` dice «tiene cambios sin partir» (no se sabe que la
  restaurada no los tiene). Para volver a la base de las piezas, `rm futbolbase.db` y `montar`, o `montar --forzar`;
  para quedarse con la restaurada, se parte (si las piezas no han cambiado, la parte).
- **Un programa con la base abierta y datos en su `-wal` mientras se parte**: la marca guarda el sha del fichero sin
  el `-wal`, y cuando se vuelque, `montar` dirá «tiene cambios sin partir» aunque estén partidos. Se parte otra vez
  (con el programa cerrado) o `montar --forzar`. En los workflows no pasa: «Base sana» vuelca el `-wal` antes.
- **Un `partir` que muere justo entre escribir una pieza y apuntarla en la marca** (un hueco de microsegundos): al
  reanudar, esa pieza no es ni la del principio ni una de las apuntadas, y `partir` se niega («es de otras piezas»)
  aunque la escribió él. No se pierde nada: se borra la marca y se parte.
- **Sin `git` en el PATH** (o si `git ls-files` falla), `base_en_git` no puede decir que la base está en git y la
  marca manda también en la fase 2: vuelven los falsos «es de otras piezas» y «tiene cambios sin partir» tras un
  `git pull`, sin perder nada (se borra la marca). En el PC y en el runner hay git.

## Decisiones y detalles

- **La comparación de `partir` y la de `verificar` no son la misma, a propósito.** `partir` usa `EXCEPT` (en
  SQLite, rápido), y `EXCEPT` tiene puntos ciegos: da por iguales 'a' y 'A' en una columna `NOCASE`, y 1 y 1.0
  en una columna sin tipo. Se tapan los dos: cada columna va con `COLLATE BINARY`, y en las columnas sin
  afinidad (sin tipo o `BLOB`) se compara también `typeof()`. Queda uno: 0.0 y -0.0 en una columna sin tipo
  (en una `REAL`, SQLite no guarda el signo de un cero). Hoy no hay ninguna columna así fuera de
  `sqlite_sequence`; si la hubiera, `verificar` lo vería (la huella sí los distingue) y no se subiría, pero
  `partir` no lo arreglaría solo: habría que borrar la pieza para que se rehaga.
- **Los rowid se copian siempre explícitos** (`INSERT INTO t (rowid, …) SELECT rowid, …`). Un
  `INSERT INTO t SELECT * FROM …` los conserva solo cuando SQLite aplica su copia rápida, y si no la aplica
  los renumera sin decir nada.
- **Montar no se queda con una de dos filas repetidas.** La misma identidad en dos piezas (un corte a mitad
  de mover un partido de temporada) hace fallar el `INSERT` por la clave: nada de `OR IGNORE` ni
  `OR REPLACE`.
- **Un `VACUUM` de la base renumera los rowid** de las tablas sin `INTEGER PRIMARY KEY` (`match_staff_all`,
  `venues`, `standings_detail`…). No se pierde nada (la identidad es el rowid de la base), pero el siguiente
  `partir` reescribe esas tablas enteras y el cambio en git es grande. Hoy solo hace `VACUUM`
  `migrate_compactar`, una vez.
- **Un diario cortado antes de escribir nada** tiene la cabecera a ceros: SQLite no lo considera «caliente»
  (la pieza no llegó a cambiar) y no lo borra al abrirla. `partir` lo borra; si tuviera cabecera, sería un
  diario caliente que SQLite no pudo deshacer, y para.
- **`comun.db` se rehace con los índices después de las filas** (se ordenan de una vez y la pieza sale más
  pequeña). El orden de `sqlite_master` cambia respecto a la base; el esquema (tipo, nombre, tabla y SQL de
  cada objeto) es el mismo.
- **La temporada de cada partido va en una tabla temporal con índice por conexión**, no una vez por llamada:
  una tabla temporal es de su conexión, y cada pieza que se escribe usa la suya (la pieza es la base
  principal, para ejecutar los `CREATE` de la base letra a letra). Cuesta unos milisegundos por pieza.
- **`partir` lee la base con varias conexiones** (una para contar, otra por pieza que escribe): supone que
  nadie la escribe mientras tanto. Si alguien lo hiciera, la cuenta de filas de antes del commit no cuadraría
  y pararía; y si cuadrara por casualidad, `verificar` lo vería.
- **Los temporales salen con permisos 0644** (o los del fichero de antes): `mkstemp` los crea con 0600.

## Quién lee la base

Lo que abre `futbolbase.db`, lo que la escribe y lo que la sube, en todos los workflows y órdenes (26/11/2026), y
lo que hace cada uno en cada fase. Desde la fase 3 la base no está en git: quien la lee la monta antes
(`test_workflows.test_los_que_leen_la_base_la_montan`), y ninguno la sube ni la saca de git
(`test_ningun_workflow_sube_ni_restaura_futbolbase_db`).

| Sitio | Qué hace con la base | Fase 2 | Fase 3 |
|---|---|---|---|
| `update.yml` (el bot) y `carril-mayores.yml` (lo llama con `cats`: los mismos pasos) | La lee y la escribe (`fetch_futbolaspalmas.py`), la comprueba (`base_sana.py`), la parte (`piezas.py`), las suites la leen y la sube con sus piezas | Monta con `--contra`; parte y bloquea; sube las dos | Monta; sube solo `base/` |
| `activar.yml` | «Qué hay pendiente» (`activar_auto.py --temporada` y `--tandas`, la de la temporada en curso), «Activar» la escribe, las suites la leen; la sube con sus piezas; «Publicar el fallo» la devuelve a la de `main` y la abre (`--pruebas-fallaron`) | Como el bot | Monta; sube y devuelve `base/`; vuelve a montar antes de `--pruebas-fallaron` |
| `tests.yml`, job `pytest` | Las pruebas sobre la base real (`test_db_sanity.py`, `test_data_integrity.py`… se saltan sin ella), `PIEZAS_REAL` y `test_reconstruir.py` | Monta con `--contra` | Monta; en GitHub, sin base montada la suite falla en vez de saltarse |
| `tests.yml`, los demás jobs | No la leen (los smokes, solo `data-*.js`) | — | — |
| `historico.yml`, «Descargar» | `fetch_fiflp_detalle.py` lee los códigos de `venues` (solo lectura; sin base, se los salta **en silencio**) | Igual que hoy (en git) | «Montar la base», entera, antes de nada (si no se puede, el carril no hace nada: ni descarga ni registra una prueba fallida que no lo es) |
| `historico.yml`, «Preparar la copia» … «Tests Node» | Un `git worktree` de `main` en `$RUNNER_TEMP/prueba`: «Importar sin red» escribe la base de la copia, «Base sana» y las suites la leen. Nunca la sube | Igual que hoy (la copia trae `futbolbase.db`) | «Montar la base de la copia», en su carpeta, desde su `base/`; la importación parte la base de la copia en las piezas de la copia y el veredicto mira la pieza mayor (`prueba_historico.py`) |
| `historico.yml`, «¿Qué toca?», «Promover», «Registrar», «Subir» | No la leen (`historico.py`, `cuarentena.py`; solo `scripts/historico/` y lo promovido) | — | — |
| `freno-fiflp.yml` (a mano) | `freno_experimento.py` lee `groups` y `seasons` (`sqlite3.connect`: sin base, crea una vacía y falla) | Igual que hoy | «Montar la base (solo la parte común)» antes |
| `mygol.yml`, `actas-federacion.yml`, `fetch-fiflp-islas.yml`, `discover-fiflp.yml`, `probe-fiflp.yml`, `reloj.yml`, `web.yml` (la rama `web`: solo lo de la web, ni la base ni `base/`) | No la leen | — | — |
| `scripts/reconstruir.py` (`--db`, por defecto la de la raíz) | Lee la de la raíz y trabaja en copias | Con la de git | Montar antes |
| `scripts/prueba_mayores.py`, `scripts/prueba_historico.py` | Copian la de la raíz (o la de su copia) y trabajan allí | Con la de git | Montar antes (`prueba_mayores.py` copia la de la raíz); `prueba_historico.py` mide la pieza mayor y no la base entera, que ya no tiene límite |
| Órdenes a mano que la abren: `activate_season.py`, `quitar_categoria.py`, `fiflp_manifest.py`, `medir_identidad.py`, `migrate_*.py`, `synth_copa_campeones.py`, `discover_temporada.py`, `escudos_federacion.py`, `import_*.py` | La leen o la escriben en la raíz | La de git (el bot parte y sube) | Montar antes; `partir`, `verificar` y `git add -A base/` después; sin montar, `db.get_connection` para con «monta la base» |
| `pc/copia/` (la copia del PC: `copia/fuentes.py`, `extraer_base`) | Saca `futbolbase.db` del commit del día | La de git (desde la tarea 4, si un commit no la trae, la monta de su `base/`) | La monta de la `base/` del commit (tarea 4, instalada en el PC antes de la 7) |
| `update.yml`, «Base completa del día» (`scripts/descarga.py`) | La primera pasada sana de cada día (UTC), también del carril de las mayores, copia la base (copia de páginas de SQLite, en solo lectura) a un ZIP y lo sube a la release `base-completa` | Igual | Igual (la montada) |
| «Datos y fuentes» (`src/screen-fuentes.js`) y `generate_js.py` (`COBERTURA.mb`) | El botón de descarga y el tamaño de la base descomprimida | El ZIP del día de la release (`descarga` de `data-health.json`); hasta que haya uno, sin botón | Igual |

## Fases

Tres, publicables por separado. Las describen las tareas 2, 3 y 7 del plan
`docs/superpowers/plans/2026-11-25-ampliacion-d-almacenamiento.md`, que completan esta sección.

1. Sombra (tarea 2): abajo.
2. Cambio de fuente de verdad (tarea 3): abajo.
3. `futbolbase.db` fuera de git (tarea 7): abajo, tras la copia del PC, la descarga y la web, que van antes.

### Fase 1: en sombra

La fuente de verdad sigue siendo `futbolbase.db`, en git como hasta ahora. Las piezas se generan al lado y
se suben con ella, para ver durante unos días que salen siempre iguales antes de fiarse de ellas. **Nada de lo
nuevo puede dejar al bot sin publicar**: si algo de las piezas falla, la pasada publica igual que hoy.

En cada pasada del bot (`update.yml`) y en cada activación con datos (`activar.yml`), justo después de «Base
sana», el paso **«Piezas de la base (en sombra)»**:

1. `python3 scripts/piezas.py partir`: pone `base/` al día con la base de esta pasada (solo las piezas que
   cambian).
2. `python3 scripts/piezas.py verificar`: monta las piezas en un temporal y comprueba que son la base, fila a
   fila. En el registro: `piezas iguales a la base: 30 tablas; la mayor, comun.db (10,6 MB); en total 31,9 MB`.
3. Si cualquiera de las dos falla (o se cuelga: 5 min de plazo), `base/` vuelve a lo que hay en `main` (las
   piezas nuevas y los diarios de una cortada, fuera), el paso sale en rojo con su motivo en el registro y la
   pasada **sigue** (`continue-on-error`): pruebas, commit y lo demás, como hoy.

Al subir («Commit y push si hay cambios» y «Subir la activación»), `base/` va **con la base y solo con ella**:
dentro de la misma puerta (si no cambió nada publicado ni hay marca de `update_fiflp`, no se sube ni la base ni
las piezas) y solo si el paso de las piezas salió bien. Con las piezas en rojo, la pasada sube la base y lo
demás, y `base/` en `main` se queda como estaba (la pasada siguiente lo pone al día). Si las pruebas fallan tras
activar, «Publicar el fallo» devuelve también `base/` a lo de `main`.

La primera pasada con datos sube `base/` entera (unos 32 MB: la común y una pieza por temporada); las
siguientes, solo la pieza que cambia y `piezas.json`, que se comprimen en git a unos KB.

`tests.yml` (cada día y en cada push que toque la base o `base/`) añade dos cosas al job de Python:

- `PIEZAS_REAL=1` en la suite: la base de verdad partida y vuelta a montar en una copia
  (`test_piezas_real.py`).
- **«Las piezas son la base»**: `python3 scripts/piezas.py comparar --db futbolbase.db --piezas base`. Es el aviso
  de que la sombra se ha desviado: las piezas que subió la última pasada, montadas, tienen que ser la base que
  subió. En rojo, se mira el registro de la última pasada con datos (el paso de las piezas dice por qué). Antes
  de que la primera pasada suba `base/`, no hay nada que comparar y sale en verde con un aviso.

Cómo se mira que va bien:

- En el registro de cada pasada con datos, la línea `piezas iguales a la base: …`
  (`gh run view <id> -R malolocabreralolo-tech/futbol-base-v2 --log | grep "piezas iguales"`).
- `git show --stat origin/main -- base/` tras una pasada con datos: las piezas que cambiaron.
- `tests.yml` en verde cada día, con «Las piezas son la base».
- Antes de pasar a la fase 2, las últimas pasadas una a una (en un clon limpio):

```bash
for c in $(git log -n 12 --format=%H origin/main -- futbolbase.db); do
  d=$(mktemp -d); git archive "$c" base futbolbase.db | tar -x -C "$d"
  python3 scripts/piezas.py comparar --db "$d/futbolbase.db" --piezas "$d/base" > /dev/null || echo "DISTINTO $c"
  rm -rf "$d"
done
```

Sin ninguna línea `DISTINTO`, se puede seguir. Vuelta atrás: `git revert` de los commits de esta fase (con el
bot sin nada en marcha); las piezas que haya en `base/` se quedan sin uso.

Lo que cuesta: en cada pasada, unos 15 s del paso de las piezas (partir sin cambios, 3,4 s; verificar, 10,7 s)
y unos 25 s más de la suite (`test_piezas.py`); con todas las actas, alrededor de 1,5 min del paso.

### Fase 2: mandan las piezas

La base de cada pasada sale de sus piezas. `futbolbase.db` sigue en git, idéntica a ellas: las dos se suben
siempre juntas, en el mismo commit, y así la vuelta a la fase 1 es segura en cualquier momento.

En `update.yml`, `activar.yml` y el job de Python de `tests.yml`, el primer paso que ejecuta algo de `scripts/`
es **«Montar la base»**: `python3 scripts/piezas.py montar --contra futbolbase.db` (en `update.yml`, justo antes
del bot y después de la IP y la nube del runner, que así salen en el registro también si no se puede montar; en
`activar.yml`, antes de «Qué hay pendiente», que abre la base). Monta `base/` en
`futbolbase.db` y, antes de ponerla en su sitio, la compara fila a fila con la `futbolbase.db` del commit
(`--contra`). Si no son la misma base, alguien ha subido solo una de las dos (a mano, o una pasada vieja de la
fase 1 cuyas piezas salieron mal) y hay que decidir a mano cuál vale: el paso sale en rojo, la pasada **no se
hace** y «Datos y fuentes» lo dice («no se pudo montar la base desde sus piezas: esta pasada no se ha hecho»).
Con las piezas rotas o sin `base/`, lo mismo.

Al acabar, **«Partir la base y comprobarla (bloquea el commit si falla)»** (`partir && verificar`), justo
después de «Base sana». Si las piezas no salen iguales a la base, ni suites ni subida, y el diagnóstico lo
publica («las piezas de la base no salieron iguales a la base: los datos de esta pasada no se publicaron»). En
el commit, `git add -A base/` va siempre junto a `git add futbolbase.db`, dentro de su puerta.

Si algo de esto falla, la web no se queda en blanco: sigue con lo último publicado, y «Datos y fuentes» lo
marca en rojo hasta que una pasada salga bien. Lo que sí se pierde es esa pasada. Si el fallo se repite
(`--contra` que no cuadra), el bot no publica hasta que alguien lo arregle.

Cómo se arregla un `--contra` que no cuadra: se mira qué commit subió solo una de las dos
(`git log -3 --stat -- futbolbase.db base/`) y se decide cuál es la buena. Si la buena es `futbolbase.db`:
`python3 scripts/piezas.py partir && python3 scripts/piezas.py verificar` y se suben las piezas. Si son las
piezas: `python3 scripts/piezas.py montar` (sin `--contra`) y se sube la base. En los dos casos, con el bot
parado (`gh workflow disable reloj.yml -R malolocabreralolo-tech/futbol-base-v2`).

Vuelta atrás: con el bot parado y nada en marcha, `git revert` del commit de esta fase. Es segura en
cualquier momento, porque cada subida de la fase 2 lleva `futbolbase.db` al día, que es lo que lee la fase 1.

Cuesta, por pasada: unos 11 s de montar (la comparación de `--contra` es casi todo) y los 14 s de partir y
verificar que ya había en la fase 1.

Si falla «Montar la base» o el paso de las piezas, lo que va después en la pasada sigue funcionando como con
cualquier otro fallo: «Publicar diagnóstico…» sube el informe en rojo, y «Relanzar si el runner fue rechazado»
corre igual (no lee la base) y, con el job en rojo, no relanza: la pasada la retoma el reloj. Una pasada rechazada
por AWS en la que montar y las piezas salen bien sube su informe y se relanza como hasta ahora.

Los demás workflows en la fase 2 (la tabla de arriba, «Quién lee la base»):

- **El carril de las mayores** (`carril-mayores.yml`) no tiene pasos: llama a `update.yml`, y hereda montar,
  partir y la subida de `base/` (lo prueba `test_el_carril_de_las_mayores_monta_y_parte_como_el_bot`).
- **El carril del histórico** (`historico.yml`) no cambia: no sube la base, y la que lee (la copia de la prueba,
  un `git worktree` de `main`) trae `futbolbase.db`, idéntica a las piezas. Montar en su checkout cambiaría un
  fichero versionado sin necesidad.
- **`mygol.yml`, las tandas de la federación, `reloj.yml`** y los demás no leen la base.
- **`freno-fiflp.yml`** (a mano) lee `futbolbase.db` del checkout, que en la fase 2 está en git: igual que hoy.

#### El cambio a la fase 2 (PASO DEL DIRECTOR)

Sin carrera con ninguna pasada: hoy lanzan el bot el reloj de GitHub (`reloj.yml`), el reloj del PC (`pc/reloj/`,
que cada 5 min lanza `reloj.yml`), el carril de las mayores (`carril-mayores.yml`, y su relanzamiento), el del
histórico (`historico.yml`, «Importar y publicar (bot)») y la propia pasada («Relanzar si el runner fue
rechazado»).

1. Parar todo lo que lanza o escribe el bot, y `mygol.yml` (su cron de los lunes, 04:17 UTC, sube a `main`):
   `for wf in reloj.yml carril-mayores.yml historico.yml update.yml activar.yml mygol.yml; do gh workflow disable "$wf" -R malolocabreralolo-tech/futbol-base-v2; done`.
   El reloj del PC solo lanza `reloj.yml`, que desactivado no corre; para que su registro no se llene de fallos,
   `systemctl --user stop futbol-base-v2-reloj.timer` en el PC (y `start` en el paso 7). Desactivar no cancela lo
   que ya estaba en marcha o esperando.
2. Esperar a que no quede nada en marcha ni esperando, de ningún workflow (la norma de no empujar con un workflow en
   marcha; una ejecución del histórico puede durar horas). Una ejecución parada por su grupo de concurrencia sale
   como `pending` o `waiting`, no como `queued`, y entre que acaba una y arranca la que espera hay un momento en que
   `in_progress` y `queued` salen vacías: se miran los cinco estados, hasta que todos den `[]`:

   ```sh
   for st in in_progress queued pending waiting requested; do gh run list -R malolocabreralolo-tech/futbol-base-v2 --status "$st" --json workflowName,databaseId; done
   ```
3. Antes de empujar, que el `main` de ahora tenga sus piezas iguales a su base (si la última pasada de la fase 1 salió
   con las piezas en rojo, subió `futbolbase.db` sin `base/`, y la primera de la fase 2 se pararía en «Montar»):

   ```sh
   git fetch origin && d=$(mktemp -d) && git archive origin/main base futbolbase.db | tar -x -C "$d" \
     && python3 scripts/piezas.py comparar --db "$d/futbolbase.db" --piezas "$d/base"; rm -rf "$d"
   ```

   Tiene que decir `iguales`. Si no, no se sigue: se vuelve a habilitar todo (paso 7) y se espera a una pasada de la
   fase 1 con las piezas en verde (`piezas iguales a la base` en su registro); después, otra vez desde el paso 1.
4. Subir el commit de la fase 2, rebasado sobre `main`: `git push origin <sha>:main`.
5. `for wf in update.yml activar.yml; do gh workflow enable "$wf" -R malolocabreralolo-tech/futbol-base-v2; done`, una pasada y seguirla. La ejecución
   nueva tarda unos segundos en salir en la lista: se sigue la creada después de lanzarla, no la última
   que haya (que puede ser una vieja, ya acabada):

   ```sh
   antes=$(date -u +%Y-%m-%dT%H:%M:%SZ); gh workflow run update.yml -R malolocabreralolo-tech/futbol-base-v2 --ref main
   until id=$(gh run list -R malolocabreralolo-tech/futbol-base-v2 --workflow update.yml -L 5 --json databaseId,createdAt --jq "map(select(.createdAt >= \"$antes\")) | .[0].databaseId // empty") && [ -n "$id" ]; do sleep 5; done
   gh run watch -R malolocabreralolo-tech/futbol-base-v2 "$id" --exit-status
   ```
6. Comprobación: en su registro, `montada …/futbolbase.db: 9 piezas, …` y `piezas iguales a la base: …`; si subió
   algo, el commit lleva `futbolbase.db` y lo cambiado de `base/` (`git fetch origin && git show --stat
   origin/main`). Con `CARRIL_MAYORES` a 1, lo mismo en la primera pasada del carril.
7. `for wf in carril-mayores.yml historico.yml mygol.yml reloj.yml; do gh workflow enable "$wf" -R malolocabreralolo-tech/futbol-base-v2; done`
   (y el reloj del PC, si se paró).
8. Si algo falla en el paso 5 o en las pasadas siguientes: 1 y 2, `git revert --no-edit <commit de la fase 2>`,
   `git push origin main`, y 5 y 7. Volver es seguro en cualquier momento: en la fase 2 cada subida lleva
   `futbolbase.db` al día, que es lo que lee la fase 1. El revert solo sale limpio mientras la fase 2 sea lo último de
   la serie en `main`: con la descarga o la rama `web` ya encima, chocan `update.yml` y las huellas de
   `test_workflows.py`; entonces se revierten antes los de encima, del último al primero (o se resuelve el choque y
   se recalculan las huellas, como dice su comentario).

## La copia del PC

La copia de seguridad del PC (`pc/copia/`) guarda cada día la base de v2 sacándola del commit del día
(`copia/fuentes.py`, `extraer_base`). Mientras el commit traiga `futbolbase.db` (fases 1 y 2), la saca tal cual,
byte a byte, como siempre. Si no la trae y trae `base/piezas.json` (desde la fase 3), saca las piezas a una carpeta
temporal y la **monta** (`copia/piezas.py` es un enlace a `scripts/piezas.py`; `instalar.sh` copia el fichero). Unas
piezas que no montan son un fallo de la fuente, como una base rota: la buena anterior se queda. Lo que se guarda
(`actual/v2/futbolbase.db`, las versiones, los volcados y la cuarentena) no cambia. La entrada `v2` de
`pc/copia/origenes.json` lleva `"piezas": "base"`; la de `v1`, igual que antes, byte a byte.

### Instalarla en el PC (PASO DEL DIRECTOR, antes de la fase 3)

1. Con este commit en `main` y traído al árbol del PC (`git -C ~/claude/futbol-base-v2 pull --ff-only`, con el árbol
   limpio): `cd ~/claude/futbol-base-v2/pc/copia && python3 -m pytest tests -q -W error && bash instalar.sh`.
2. Comprobación: `futbol-base-copia ejecutar` y `futbol-base-copia estado`: la línea de `v2` dice `(aceptada)` o
   `(sin cambios)`, la de `v1` sigue como estaba y no sale `AVISO`; `instalado: commit <el de este cambio>`. El día
   siguiente a la fase 3, otra vez `estado`: `v2 … (aceptada)`, con la base montada.
3. Este commit trae el primer enlace simbólico del repositorio (`pc/copia/copia/piezas.py`, que apunta a
   `scripts/piezas.py`) y Pages, hasta la rama `web`, publica `main` entero. Con `.nojekyll` no debería afectarle,
   pero tras el push se mira que su despliegue sale bien:
   `gh api repos/malolocabreralolo-tech/futbol-base-v2/pages/builds/latest --jq '{status, commit, error}'` con
   `status` `built`, `commit` el de `main` y sin `error`. Si saliera `errored`, se revierte este commit y se
   instala desde un árbol con el fichero copiado (sin el enlace).
4. Vuelta atrás: en un árbol aparte con el commit anterior
   (`git -C ~/claude/futbol-base-v2 worktree add <carpeta temporal> <commit anterior>`), `cd <carpeta
   temporal>/pc/copia && bash instalar.sh`.

## La base completa para descargar

«Datos y fuentes» tenía un botón que bajaba `./futbolbase.db` del sitio. Cuando Pages publique solo la web (la
rama `web`, tarea 6) y la base vaya solo en piezas (fase 3), ese fichero ya no estará en el sitio: por eso el botón
baja un ZIP de la release fija **`base-completa`** del repositorio, fuera de git y de Pages (`scripts/descarga.py`):

- La primera pasada sana de cada día (UTC), del bot o del carril de las mayores, en el paso **«Base completa del
  día»** de `update.yml` (tras las suites y antes del commit): `descarga.py toca` mira si `descarga.fecha` de
  `data-health.json` es de hoy; si no, `preparar` copia la base (copia de páginas de SQLite, desde una conexión de
  solo lectura: `VACUUM INTO` renumera los rowid de `fp_goals`) a un ZIP con una sola entrada, `futbolbase.db`, en
  modo de diario `DELETE`; `gh release upload … --clobber` sustituye el de ayer, y `apuntar` deja `descarga: {url,
  fecha, bytes}` en `data-health.json`, que sube en el commit de la pasada.
- Un fallo (sin la release, `gh` en rojo, colgado: 5 min de plazo) no para la pasada (`continue-on-error`) ni
  apunta un ZIP que no se ha subido: la pasada siguiente lo vuelve a intentar.
- La web enseña el botón solo con una `descarga` válida (una URL de una release de este repositorio, una fecha y
  un tamaño); sin ella, «La copia para descargar se prepara una vez al día y todavía no está lista.».
- Con la base en piezas, el aviso de tamaño de la portada es el de la pieza mayor (`base.pieza`: «La parte común de
  la base de datos ocupa …» o «La parte de 2025/26 …»), que pone la fase 3.

Medido el 26/11/2026 (copia de la base de hoy, 46,4 MB): el ZIP, 13,4 MB; la copia y el ZIP, 4,7 s.

### Crear la release y publicar (PASO DEL DIRECTOR)

1. Antes de publicar:
   `gh release create base-completa -R malolocabreralolo-tech/futbol-base-v2 --target main --latest=false --title "Base de datos completa" --notes "La base de datos de la web en un ZIP. El bot la renueva una vez al día; la fecha está en «Datos y fuentes» de la web."`.
   Comprobación: `gh release view base-completa -R malolocabreralolo-tech/futbol-base-v2 --json tagName,isPrerelease,assets`
   da `"tagName":"base-completa"` y `assets` vacío.
2. Este cambio toca `src/` (`screen-fuentes.js`, `estado.js`) y `dist/` hay que empaquetarlo **antes de subir y en
   el mismo push**: el bot pasa en cada pasada `test_empaquetar.py` y `test_season_preparation.py`, que con `dist/`
   viejo salen en rojo («dist/ es de las fuentes …, y las del árbol son …»), y no publicaría nada. Sin nada en marcha
   ni esperando (los cinco estados del paso 2 de la fase 2), en un árbol limpio:

   ```sh
   git fetch origin && git switch -c publicar-descarga <sha de este commit>
   git rebase origin/main                    # la serie, hasta este commit, sobre el main de ahora
   npm ci --prefix scripts/empaquetar        # esbuild, si este árbol no lo tiene: sin él publicar.py para sin escribir nada
   python3 scripts/publicar.py               # empaqueta dist/ y sube las marcas de versión de index.html y sw.js
   git add dist index.html sw.js && git commit -m "Publicación: el botón de la base completa del día"
   python3 -m pytest -q -p no:cacheprovider scripts/tests/ && node --test scripts/tests/test_*.mjs   # en verde, entero
   git push origin HEAD:main                 # el commit de la publicación, no el de la serie
   ```

   Se empuja ese último commit (el de la publicación, con `dist/`), nunca el de la serie solo. Cada pasada del bot
   cambia las marcas de versión de `index.html` y `sw.js`: si `main` se ha movido antes de empujar (`git fetch origin
   && git log --oneline HEAD..origin/main` no vacío, o el push rechazado), `git reset --hard HEAD~1`, `git rebase
   origin/main`, otra vez `publicar.py`, su commit y las suites. Lo mismo tras cada rebase. Los commits que van
   después en la serie (la rama `web` y la fase 3) se rebasan sobre este `main` ya empaquetado
   (`git rebase --onto origin/main <sha de este commit> <rama de la serie>`) y se vuelven a pasar sus suites. Después
   del push, `gh workflow run update.yml -R malolocabreralolo-tech/futbol-base-v2 --ref main` para no esperar a la pasada siguiente.
3. Comprobación: el registro de esa pasada sube `futbolbase.zip`;
   `gh release view base-completa -R malolocabreralolo-tech/futbol-base-v2 --json assets --jq '.assets[] | {name, size}'`
   da `futbolbase.zip`, de unos 13 MB; `data-health.json` de `main` tiene `descarga` con la fecha de hoy; el ZIP,
   bajado a una carpeta temporal, tiene una sola entrada, `futbolbase.db`; en la web, «Datos y fuentes» enseña el
   botón con su tamaño y su fecha.
4. Vuelta atrás: `git revert` de este cambio y publicar la web (el botón vuelve a `./futbolbase.db`, que Pages
   sirve mientras publique `main`). La release se queda.

## La web

Hasta la parte D, GitHub Pages publicaba `main` entero: la web y, con ella, la base, sus piezas, los originales
de `scripts/`, los documentos y la copia del PC (340 MB el 26/11/2026). Pages admite 1024 MB por sitio y, con
todas las actas, `main` los pasaría. Por eso Pages publica la rama **`web`**, que lleva solo lo que la web sirve
(`scripts/rama_web.py`):

| Entra | Por qué |
|---|---|
| `index.html`, `sw.js`, `manifest.json`, `data-health.json` | La página, el SW, el manifiesto de la app y la salud que leen «Datos y fuentes» y la portada |
| `.nojekyll` | Sin él, Pages pasaría la web por Jekyll |
| `data-*.js` de la raíz | Los datos: los inmediatos de `index.html` y los perezosos de `src/state.js` (`data-season-*`, `data-lineups-*`, `data-jugadores-*`, `data-buscar-*`, `data-ranking*`, `data-matchdetail.js`…), también los de cada categoría de la web (`categorias.EN_WEB`, las seis desde E2-D2: `data-<cat>.js`, `data-matchdetail-<cat>.js`, `data-season-<S>-<cat>.js` y los `data-lineups-*` de sus grupos) |
| `dist/` | El código empaquetado |
| `src/` y `acta.css` | La app de antes del empaquetado, que se sirve mientras un móvil se pone al día (`scripts/tests/copia-web.mjs`, `DEL_SITIO`); y `src/config.js`, que el paquete deja fuera |
| `fonts/`, `icons/`, `escudos/` | La fuente, los iconos y los escudos |

Fuera: `data-history-2024.json` (no lo pide la web), `scripts/`, `base/`, `futbolbase.db`, `docs/`, `pc/`,
`.github/` y `README.md`. Medido el 26/11/2026, con las seis categorías: 1244 ficheros y 83,4 MB, de ellos 63,9 MB
de `data-lineups-*` (357 ficheros); hacer el árbol, 0,3 s. Con todas las actas, unos 520 MB. Desde 800 MB la
subida lo avisa en el registro; desde 950, no se sube.

Cómo se pone al día (`python3 scripts/rama_web.py publicar`):

1. Un solo `git fetch` de `main` y, si existe, de `web`: las dos puntas, del mismo instante (en el clon
   superficial del runner, con `--depth=1`; en un clon entero, sin él, para no cortarle la historia).
2. El árbol de la web de esa `main`: sus mismas entradas (modos y blobs) filtradas, escritas con un índice
   temporal y `git write-tree`. Ni el índice del repositorio ni el árbol de trabajo se tocan. En git no duplica
   nada: cada subida añade un árbol y un commit, unos KB.
3. La comprobación: el árbol tiene que llevar cada entrada del precache de su `sw.js`, el código, la hoja y
   `src/config.js` de `dist/origen.json`, los iconos de `manifest.json`, los `data-*.js` de los `<script defer>` de
   `index.html` y `.nojekyll`. Sin uno de ellos el SW no se instalaría en ningún móvil: no se sube nada.
4. Si el árbol es el de la punta de `web`, nada («la rama web ya está al día»). Si no, un commit con ese árbol,
   la punta anterior de `web` como padre y el mensaje «Web de main <12 cifras>», y un push **sin forzar**. Si
   no pasa (otro la puso al día entretanto), otra vez desde el fetch, hasta tres veces. Así la rama nunca
   retrocede: un push que pasa sin forzar no tiene a nadie delante, y su `main` es la de ese mismo fetch.

Quién la pone al día:

- **El bot** (`update.yml`, y con él el carril de las mayores, que lo llama), en su propio job, tras sus dos subidas (la de los datos y la del diagnóstico:
  `data-health.json` también es de la web) y antes de lanzar la activación: «Poner al día la rama web», también
  con algo en rojo, con `continue-on-error` y 5 min de plazo. El push con `GITHUB_TOKEN` no lanza otros
  workflows pero sí la publicación de Pages, así que la web llega tan pronto como antes (unos 3 s más).
- **La activación** (`activar.yml`), igual, tras sus subidas.
- **`web.yml`**: tras un push a mano a `main`, a mano y cada 6 h, por si alguno de los dos falló (de reserva: el
  cron de GitHub no siempre llega, y la pasada siguiente del bot la pone al día igual).
- Los demás que suben a `main` (el histórico, `mygol.yml`, las tandas de la federación) solo suben originales a
  `scripts/`, que no van en la rama: no hace falta que la pongan al día.

Si falla (el push no pasa tres veces, al árbol le falta algo), la pasada publica igual en `main` y Pages sigue
con la `web` de antes hasta la vez siguiente. Lo que no llega a la web es solo el cambio de esa pasada. Pero si al
árbol de la web le falta algo de verdad (un fichero nuevo del precache que `es_web` no recoge, o más de 950 MB),
la suite del bot también lo ve (`test_arbol_web_del_repositorio` y `test_todo_lo_que_la_web_puede_pedir_va_en_la_rama`
miran el árbol de `HEAD`): la primera pasada aún sube a `main`, y desde la siguiente el bot entero sale en rojo
(«las pruebas fallaron»). Es ruidoso, no silencioso; la señal temprana es `web.yml` en rojo (cada 6 h).

Para mirar: `python3 scripts/rama_web.py arbol [--commit C]` escribe el árbol de la web de `C` y su tamaño, y
sale con 1 si le falta algo. Tras cambiar Pages a `web`, `python3 scripts/rama_web.py sitio
https://malolocabreralolo-tech.github.io/futbol-base-v2/` pide cada entrada del precache del sitio publicado,
como el SW (`?h=<huella>`), y dice lo que no responde 200 o no da su huella.

Por qué una rama y no el despliegue por artefacto (`upload-pages-artifact` y `deploy-pages`): tardan lo mismo
(el grueso es subir el sitio, entero en los dos), pero el artefacto obliga a cambiar Pages a `build_type:
workflow`, a dar `pages: write` e `id-token: write` al bot y a la activación, a un job de despliegue en cada uno y
en otro para los push a mano, a uno a la vez y, para volver a una versión, a tener aún su artefacto. Con la rama,
el despliegue de siempre sigue igual, cada versión publicada es un commit de `web`, y volver atrás es apuntar
Pages a `main` otra vez.

La base completa ya no está en el sitio: «Datos y fuentes» enlaza el ZIP del día de la release `base-completa`
(`scripts/descarga.py`), que rehace la primera pasada sana de cada día (UTC) y apunta en `data-health.json`
(`descarga`).

### Publicar la rama y cambiar Pages (PASO DEL DIRECTOR)

Con la descarga (la tarea anterior) ya publicada: con Pages en `web`, `./futbolbase.db` daría 404.

1. Push de este cambio a `main`, rebasado sobre el `main` ya empaquetado de la tarea anterior y con sus suites otra
   vez en verde, sin nada en marcha ni esperando (los cinco estados del paso 2 de la fase 2):
   `antes=$(date -u +%Y-%m-%dT%H:%M:%SZ); git push origin <sha>:main`. El push lanza `web.yml`, que crea la rama; se
   sigue esa ejecución (la creada tras el push, no la última de la lista):

   ```sh
   until id=$(gh run list -R malolocabreralolo-tech/futbol-base-v2 --workflow web.yml -L 5 --json databaseId,createdAt --jq "map(select(.createdAt >= \"$antes\")) | .[0].databaseId // empty") && [ -n "$id" ]; do sleep 5; done
   gh run watch -R malolocabreralolo-tech/futbol-base-v2 "$id" --exit-status
   ```
2. Comprobación de la rama: `git fetch origin web && git ls-tree -r --name-only origin/web | grep -cE '^(scripts|base|docs|pc|\.github)/|^futbolbase\.db$'`
   da `0`; `git ls-tree -r --name-only origin/web | wc -l` da unos 1250 (1244 el 26/11/2026); `git ls-tree --name-only origin/web | grep -E '^data-(infantil|cadete|juvenil)\.js$'`
   da los tres; `python3 scripts/rama_web.py arbol --commit origin/main` da el mismo árbol que
   `git rev-parse origin/web^{tree}`. Tras la pasada siguiente del bot (o del carril), `web` tiene un commit nuevo
   (`git log -2 --oneline origin/web`).
3. El cambio: `gh api -X PUT repos/malolocabreralolo-tech/futbol-base-v2/pages --input - <<< '{"build_type": "legacy", "source": {"branch": "web", "path": "/"}}'`.
   Comprobación: `gh api repos/malolocabreralolo-tech/futbol-base-v2/pages --jq .source` da `{"branch":"web","path":"/"}`;
   `gh api -X POST repos/malolocabreralolo-tech/futbol-base-v2/pages/builds` y, hasta que salga `built`,
   `gh api repos/malolocabreralolo-tech/futbol-base-v2/pages/builds/latest --jq '{status, commit}'`, con `commit` igual a
   `git rev-parse origin/web`.
4. Comprobación del sitio (tras los 10 min de caché de Pages): `python3 scripts/rama_web.py sitio
   https://malolocabreralolo-tech.github.io/futbol-base-v2/` no dice nada; `curl -s -o /dev/null -w '%{http_code}\n'` da
   200 para `index.html`, `sw.js`, `data-health.json` y `data-infantil.js`, y 404 para `futbolbase.db` y
   `scripts/generate_js.py`; la web, abierta en el móvil con la app instalada, se pone al día sola. Tras la pasada
   siguiente, `pages/builds/latest` es del commit nuevo de `web` (el push con `GITHUB_TOKEN` lanza la publicación
   «legacy»). Si no lo fuera, volver a `main` (paso 5) antes de nada más.
5. Vuelta atrás: `gh api -X PUT repos/malolocabreralolo-tech/futbol-base-v2/pages --input - <<< '{"build_type": "legacy", "source": {"branch": "main", "path": "/"}}'`
   y la misma comprobación con `main`. La rama `web` puede seguir poniéndose al día sin que nadie la publique.

### Fase 3: `futbolbase.db` fuera de git

Solo `base/` va en git. `futbolbase.db` se monta de sus piezas en cada copia (`.gitignore` la deja fuera, con su
marca `futbolbase.db.piezas`), y nadie la sube ni la saca de git:

- **El bot** (`update.yml`, y con él el carril de las mayores) y **la activación** (`activar.yml`): «Montar la
  base» sin `--contra` (unos 3 s); «Base sana» ya no mira el tamaño; «Partir la base y comprobarla»
  (`partir && verificar --salud`) deja en `data-health.json` el aviso de la pieza mayor desde 80 MB (`base.pieza`,
  que la portada dice: «La parte común de la base de datos ocupa …»); el commit sube `base/` (`git add -A base/`),
  en la misma puerta de siempre. «Publicar el fallo» de la activación devuelve `base/` a la de `main` y vuelve a
  montar la base antes de `--pruebas-fallaron`, que la abre.
- **`tests.yml`** monta antes de las suites; y en GitHub una suite sin la base montada, o con la de otras piezas, no
  empieza (`conftest.py`): las pruebas sobre la base real (`test_db_sanity.py`, `test_data_integrity.py`…) se
  saltarían y saldría en verde sin haber mirado la base.
- **`historico.yml`** monta en su checkout antes de nada (la descarga del detalle lee los códigos de `venues`) y en
  la copia de la prueba antes de importar. La prueba mide la pieza mayor de la copia, partida como la partirá el
  bot: la base entera ya no tiene límite.
- **`freno-fiflp.yml`** monta solo la parte común (`--solo-comun`).
- **En local**: tras cada `git pull`, `python3 scripts/piezas.py montar` («Cómo se trabaja con la base a mano»,
  arriba). Una orden que abra la de la raíz sin montar para con «futbolbase.db no está montada»
  (`db.get_connection`), en vez de crear una vacía.
- **La copia del PC** la monta de la `base/` del commit del día (instalada antes: «La copia del PC»).

#### El cambio a la fase 3 (PASO DEL DIRECTOR)

Antes: la copia del PC instalada con el cambio de la tarea 4, la descarga (tarea 5, empaquetada) y la rama `web`
(tarea 6) publicadas y Pages en `web` (si Pages siguiera en `main`, `./futbolbase.db` daría 404 y nada más: el botón
ya es el ZIP), y el commit de la marca de procedencia (el anterior a la fase 3) publicado. Con el bot parado como en
el cambio a la fase 2 (pasos 1 y 2: `reloj.yml`, `carril-mayores.yml`, `historico.yml`, `update.yml`, `activar.yml`
y `mygol.yml` desactivados, el reloj del PC parado, y nada en marcha ni esperando en ninguno de los cinco estados):

1. Subir los dos commits de la fase 3 (el del cambio y el de los documentos), rebasados sobre `main`:
   `git push origin <sha del de los documentos>:main`. Tras el rebase, el commit del cambio tiene que seguir
   borrando `futbolbase.db` del índice (`git show --stat <sha del cambio> -- futbolbase.db` dice `Bin … -> 0 bytes`):
   si una pasada subió la base entre medias, el rebase choca en ella y se resuelve con `git rm --cached futbolbase.db`.
2. `for wf in update.yml activar.yml; do gh workflow enable "$wf" -R malolocabreralolo-tech/futbol-base-v2; done`, una pasada y seguirla, como en la
   fase 2 (paso 5: la ejecución creada tras lanzarla, por `createdAt`, no la última de la lista).
3. Comprobación: `git fetch origin && git ls-tree origin/main futbolbase.db` no da nada; el registro de la pasada trae
   `montada …/futbolbase.db: 9 piezas, …` y `piezas iguales a la base: …`; si subió algo, el commit lleva solo `base/`
   de la base (`git show --stat origin/main`); `tests.yml`, lanzado y seguido igual (`gh workflow run tests.yml -R malolocabreralolo-tech/futbol-base-v2 --ref main`
   y su ejecución por `createdAt`), sale en verde, con el job `pytest` montando y `test_db_sanity.py` con sus pruebas
   `PASSED` (no `SKIPPED`) en su registro. Después, `for wf in carril-mayores.yml historico.yml mygol.yml reloj.yml; do gh workflow enable "$wf" -R malolocabreralolo-tech/futbol-base-v2; done`
   y el reloj del PC. En el árbol del PC (`~/claude/futbol-base-v2`), `git pull` borra su `futbolbase.db`:
   `python3 scripts/piezas.py montar`. Al día siguiente, `futbol-base-copia estado` en el PC: `v2 … (aceptada)`.
4. Vuelta atrás, con el bot parado: en un clon limpio de `main`, `git revert --no-edit <sha del de los documentos>
   <sha del cambio>`, `python3 scripts/piezas.py montar` (con el revert, `.gitignore` ya no la ignora y los workflows
   vuelven a la fase 2, que la quiere idéntica a las piezas: lo es), `git add futbolbase.db && git commit --amend
   --no-edit`, `git push origin main`, y habilitar, una pasada y lo demás, como arriba. En cada árbol con la base
   montada (el del PC), antes del `git pull` que trae la vuelta atrás, `rm futbolbase.db futbolbase.db.piezas`: la
   montada no está en git y `git pull` se negaría a pisarla con la que vuelve.

### Riesgos conocidos

- **Si «Montar la base» falla en «Publicar el fallo» de `activar.yml`** (fase 3): el paso sale antes de
  `--pruebas-fallaron`, no se apunta el intento fallido y la pasada siguiente del bot vuelve a lanzar la activación,
  en cada pasada, hasta que se arregle. Casi imposible (son las mismas piezas que montó al empezar el job); se deja
  así.
- **Un fallo del árbol de la web acaba parando al bot** («La web», arriba): la señal temprana es `web.yml` en rojo.
- **Montar en rojo para al bot** hasta que alguien lo arregle (la web sigue con lo último; «Datos y fuentes» lo
  marca), y una pasada rechazada por AWS con montar en rojo no se relanza: el bot no llegó a preguntar.
