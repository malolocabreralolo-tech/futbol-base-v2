# Quién es cada niño: identidades de acta y fichas

Desde la fase 2C la base separa dos cosas:

- la **identidad de acta** (una fila de `players`): lo que el acta dice con certeza;
- la **ficha** (el niño): un conjunto de identidades con una **principal**. `players.ficha_id` apunta a la principal (`NULL` en la principal) y `players.union_por` dice por qué se unió.

Las apariciones y los sucesos cuelgan siempre de la identidad de acta y no se mueven. La capa de fichas la recalcula entera `scripts/identidad.py::resolver`, un resolvedor puro (sin base ni red): para las mismas identidades da siempre lo mismo, en cualquier orden, y aplicado a su propio resultado no une nada más. Ante la duda, dos fichas mejor que una mezclada.

## Identidad de acta

- Con identificador de la federación: una por `fiflp_id` (`norm_name` `NOMBRE` o `NOMBRE#id`).
- Sin identificador: una por (nombre normalizado, equipo, temporada). En otro equipo u otra temporada, otra. En **infantil, cadete y juvenil** (`categorias.MAYORES`), además la **categoría** del grupo del partido: una por (nombre, equipo, temporada, categoría), con `norm_name` `NOMBRE@<equipo>.<temporada>.CADETE` (`…#2` con ordinal) y clave del SHA-1 de `"<nombre>|<equipo>|<año>|CADETE"` (abajo, «Clave pública»). Por qué: los clubes son la misma fila de `teams` en todas las categorías (en 2026-27, 155 de los 259 equipos salen en más de una), así que, sin la categoría, un cadete sin identificador que se llamara como un prebenjamín sin identificador del mismo club y temporada caería en su fila y sus partidos se mezclarían en la base (seis años de diferencia: no son el mismo niño). En prebenjamín, benjamín y alevín (también el de Lanzarote y Fuerteventura), nada cambia: un niño de prebenjamín que juega también en benjamín sigue siendo una fila (`NOMBRE@<equipo>.<temporada>`, la clave de siempre). Unir después a un cadete sin identificador con el juvenil sin identificador del mismo nombre (o con el benjamín) es cosa del resolvedor de fichas, por sus reglas de nombre, club y edad, no de esta fila. La categoría la pone el importador (`_import_one`, del grupo del partido: también el bot en vivo, `apply_acta`, el histórico y la reconstrucción, que importan por él), `separar` y `realinear` (que mueve a la de su categoría la aparición que esté en una identidad de otra; `migrate_identidad.categoria_sin_id`, `norm_sin_id`, `categoria_de`).
- Dos sin identificador con el mismo nombre en la **misma alineación**: el de dorsal más bajo es la identidad normal y el siguiente lleva ordinal (`…#2`, `…#3`), que forma parte de su identidad en ese equipo y temporada. Es una aproximación: el dorsal puede cambiar de un partido a otro y entonces los dos niños pueden cruzarse entre `X` y `X#2`; lo que no puede pasar es que se pierda una aparición o falle el acta.

Nombre normalizado: sin tildes, en mayúsculas y con espacios simples (`identidad.normalizar`, la misma que `import_fiflp_actas._norm_player`).

**El importador** (`import_fiflp_actas._import_one`, también el del bot) crea y usa estas identidades desde la fase 2C (`_get_or_create_player(conn, nombre, fiflp_id, team_id, season_id, ordinal)`): con id, la fila de ese id (nunca adopta una fila sin id ni devuelve la de otro id por el nombre); sin id, la de su nombre, el equipo y la temporada del partido, y el ordinal por dorsal como arriba. Quien sale en un suceso y no en la alineación de su lado es el de la alineación con el mismo nombre normalizado si lo hay (con dos o más, el último, como con el nombre exacto); si no, la identidad sin id de su equipo y temporada. Reimportar un acta deja las mismas filas. Cada pasada del bot, después de importar y de podar (`prune_players`, que no borra una fila a la que apunta otra por `ficha_id`) y antes de publicar, llama a `migrate_identidad.resolver_fichas`; si falla, la pasada se para.

**La identidad sin id sigue a sus apariciones** (`migrate_identidad.realinear`, lo primero de `resolver_fichas` y, en la migración, antes de separar). La verdad es `appearances`: `update_fiflp.merge_twin_teams`, `import_fiflp_grupos` (`_move_teams`, `fix_positions`) y `migrate_team_names` cambian `appearances.team_id` y `match_events.team_id`, y pueden borrar la fila vieja de `teams`, sin mirar `players`. Cada aparición (con los sucesos de ese jugador en ese partido y equipo) y cada suceso sin aparición cuyo equipo, temporada o categoría (la de las mayores; en las demás no cuenta) no son los de su identidad sin id pasan a la identidad sin id de (nombre, ese equipo, esa temporada, mismo ordinal, esa categoría), creándola si falta. Si todo lo de una identidad está en un único equipo y temporada que no es el suyo y esa identidad no existe, cambia la misma fila (`team_id`, `season_id`, `norm_name`): conserva su id y su clave. La aparición que chocaría con otra de la identidad destino en el mismo partido y equipo se queda donde está y se cuenta. Sin nada que mover no escribe nada. Y al publicar (`generate_js._fichas`), una identidad sin clave guardada cuyo equipo o temporada ya no existen toma la clave del equipo y la temporada en los que más aparece (a igualdad, el de `teams.id` menor) y, si ni así, su ficha sale con la clave de otra identidad suya: ninguna ficha se queda sin publicar.

## Las reglas

**Nombre con coma** (`identidad.nombre_con_coma`): con coma, al menos una palabra antes y al menos una después («APELLIDO(S), NOMBRE»). **Nombre completo** (`identidad.nombre_completo`): con coma y dos o más palabras antes («APELLIDO APELLIDO, NOMBRE»). Un nombre con coma y una sola palabra antes es de **un apellido**; sin coma (nombre de pila suelto, «A.»), **nombre corto**. El sufijo `#…` no cuenta.

**Club de un equipo** (`identidad.club`): el nombre sin la letra de filial. Es la regla de `baseKey` de `src/myteam.js` (la clave con la que la web agrupa los equipos de un club) sobre la normalización C1 que ya existe en Python (`generate_js.normalize_for_teams_mapping`, gemela de `normalizeForTeamsMapping`): quita las siglas (`UD`, `CD`, `CF`…, más `RC`, `US`, `CDA`, `CEF`) y la última palabra si es una letra de la A a la E. No usa escudos ni los alias de `TEAM_ALIASES`, como `baseKey`: dos grafías del mismo club que solo une el escudo cuentan como dos clubes (une menos).

**Edad** (`identidad.intervalo`): quien juega la temporada que empieza el año `Y` nació en prebenjamín `[Y-7, Y-5]`, en benjamín `[Y-9, Y-6]`, en alevín `[Y-11, Y-8]`, en infantil `[Y-13, Y-10]`, en cadete `[Y-15, Y-12]` y en juvenil `[Y-18, Y-14]` (desde benjamín, la ventana natural de `nacimiento.VENTANA` y dos años más por abajo: quien juega con los mayores). Las fichas solo miran las categorías que enseña la web (`categorias.EN_WEB`): las apariciones, los sucesos y los pares «juntas» de infantil, cadete y juvenil están en la base desde que su carril los lee, pero no unen, no separan ni cambian el intervalo, la clave o el año de ninguna ficha hasta que la web los enseñe (el paso E2-D2; abajo, «Lo medido al ampliar EN_WEB»). Una identidad que solo sale en ellas queda suelta (`ficha_id` y `union_por` a `NULL`); la de un niño de benjamín al que la federación da el mismo id en cadete es la misma fila, y su ficha, la de sus vistas de benjamín. Los enlaces con la liga de escuelas (`enlace_mygol.fichas_de`) miran lo mismo.

**Compatibles**: un conjunto de identidades lo es si (a) los intervalos de edad de todas sus apariciones se cruzan y (b) no hay solape imposible: en una misma temporada y categoría, dos clubes distintos con rangos de fechas de partidos que se cruzan. Prebenjamín tres temporadas seguidas cabe; cuatro, no.

**Uniones**, por este orden, cada una sobre las fichas que dejó la anterior:

| | Regla | `union_por` |
|---|---|---|
| U0 | Identidad de un solo uso: el mismo nombre **con coma** (uno o más apellidos) en el mismo equipo y la misma temporada → la misma ficha; la sin identificador, también con **otra grafía** del que lo tiene (abajo). Después, la de los nombres **sin coma** con identificador y la de los **sin coma sin identificador** (abajo). | `equipo` |
| U0 de club | Mismo club y misma temporada: las fichas con el mismo nombre **con coma**, del mismo club, en la misma temporada (equipos «X» y «X B», o prebenjamín y benjamín del club) → una, si en ese cubo hay **como mucho una** con identificador (abajo). | `club` |
| U1 | Mismo club, temporadas seguidas: dos fichas con el mismo nombre, del mismo club, en temporadas consecutivas y compatibles, de uno a uno, cuando **no tienen identificador las dos** (las dos sin él, o una con él y otra sin él, en cualquier orden de temporadas; dos con identificador no: manda el id). Los nombres sin coma solo si `unir_cortos_en_club` (la medida de abajo); los de coma, siempre. | `club` |
| U2 | Candidata única: una ficha sin ningún identificador y de nombre completo se une a la otra ficha con ese nombre cuando es la **única** y son compatibles. Con dos o más, a ninguna. Los de un apellido y los sin coma, nunca. | `nombre` |

**U0 de los nombres sin coma** (añadida el 14/11/2026, tras la medida de abajo; hasta la ronda 2 valía también para los de un apellido, que ahora van por la U0 normal): cubo de identidades **con identificador** y nombre sin coma, mismo nombre, mismo equipo y misma temporada. «De un solo uso» es la que tiene exactamente 1 aparición en total (sumando todas sus vistas); «asentada», todas las demás. Con **exactamente una** asentada, cada una de un solo uso se une a ella si caben; con dos o más asentadas (dos niños con el mismo nombre de pila en el equipo) o con ninguna (todas de un solo uso), no se une ninguna. Las sin identificador de nombre sin coma no entran (ya son una sola por nombre, equipo y temporada).

**Las otras grafías de un jugador con identificador** (añadida el 29/11/2026, para la segunda fase de 2026-27). La fila con identificador guarda el nombre de su **primera lectura** (`_get_or_create_player` no lo cambia después), y la federación corrige nombres (una letra) o los completa (el nombre entero donde venía solo el de pila, en filas creadas en temporadas antiguas). Desde el 20/11/2026 publica las actas de la segunda fase de benjamín y alevín (grupos `D1`, `D2`, `E1`, `E2` y `ALD1`…`ALF2`) **sin ningún identificador**: el mismo niño llega como identidad sin identificador con el nombre de hoy, y la U0 no lo unía a su fila. Por eso cada acta que trae a un jugador con identificador con un nombre normalizado distinto del de su fila apunta esa grafía en la tabla `grafias_con_id` (`cod_acta`, `fiflp_id`, `norm`; la crea `migrate_identidad.asegurar_esquema`): por identificador de la federación, no por id de fila (las filas se borran y se vuelven a crear), y por acta, para que reimportar un acta deje lo de su última lectura, como sus apariciones (`import_fiflp_actas._import_one`, `_apuntar_grafia`; camino del bot y de las temporadas pasadas). Las de las actas importadas antes de la tabla (las de 2026-27 hasta el 29/11) las recupera **una vez** la pasada (`migrate_identidad.recuperar_grafias`, al principio de `resolver_fichas`) de los originales del bot (`actas_bot_*.jsonl`): de cada acta importada, cada jugador con identificador con fila y otro nombre; sin red, y lo marca en `raw_imports` (`grafias:actas_bot`): desde entonces no lee nada. `vista_web` las quita con las actas de lo que quita (`quitar_categoria`). El niño es conocido por todas sus grafías: **no se renombra la fila** (ensayado: ponerle a cada fila el nombre de su acta más reciente cambia 19 filas y pierde uniones de hoy, la de una identidad sin identificador de una temporada antigua con el nombre corto de entonces).

El resolvedor las usa **solo en la U0 de equipo** (`Identidad.grafias`): una identidad con identificador está también en el cubo de U0 de cada una de sus otras grafías con coma, y una sin identificador con ese nombre en ese equipo y temporada es de ella, con las salvaguardas de siempre (el ordinal, `cabe_con`, las juntas, las separadas a mano, `por_edad`). Dos reglas más, para que ninguna unión de hoy cambie: en el cubo de una grafía la que está por ella solo atrae a las sin identificador (**una grafía nunca junta dos identificadores**: dos fichas con identificador de hoy no se juntan por ella), y va detrás de las que tienen identificador y se llaman así en su fila (la sin identificador que hoy es de una de ellas sigue siéndolo; si no cabe con ninguna, a la de la grafía). Con dos con identificador de esa grafía, a la primera con la que cabe (la de más partidos), como hace la U0 con dos fichas con identificador que no caben juntas. En la U0 de club, U1 y U2, el nombre de siempre. Y en la de los sin coma sin identificador (abajo), las grafías sin coma.

**U0 de los nombres sin coma sin identificador** (añadida el 29/11/2026, tras su medida: abajo; `identidad.U0_CORTOS_SIN_ID`): una identidad sin identificador y de nombre sin coma, en un equipo, temporada y **categoría** donde hay **una sola** ficha con identificador con ese nombre (el de su fila o una de sus grafías sin coma), es de ella; con dos o más (dos niños con ese nombre de pila en el equipo), de ninguna; y tampoco si hay dos sin identificador de ese nombre en una alineación (el ordinal). Cuenta las fichas tal como las dejaron las U0 de antes (dos identificadores que la U0 de los cortos ya juntó son una). La categoría va en el cubo: el club es la misma fila de `teams` en todas, y un infantil con identificador no es una segunda ficha para el benjamín sin identificador, ni el infantil sin identificador se une al de benjamín. Una sin identificador con vistas en dos categorías del mismo equipo (prebenjamín y benjamín: una fila) se une solo si todos sus cubos con alguna ficha con identificador dicen la misma. `cabe_con` lo mira todo lo demás (la edad, las juntas, las separadas a mano).

**U0 de club** (ronda de arreglo 3; va después de las dos U0 de equipo y antes de U1): cubo de fichas, tal como las dejaron las U0 de equipo, con el mismo nombre con coma, el mismo club (`club(equipo)`, no vacío) y la misma temporada. Si en el cubo hay como mucho una ficha con identificador, se unen todas (las sin identificador entre sí y con la que lo tiene), cada una a la primera del cubo con la que cabe (la que sería principal primero), como en U0; la que no cabe con ninguna se queda fuera. Con dos o más con identificador, nada (manda el id, y no se sabe de cuál es la que no lo tiene). Los nombres sin coma no entran (dos «DANIEL» en dos categorías de un club son probablemente dos niños), y una ficha con ordinal bloquea su cubo. El caso que la trajo: un niño sin identificador en prebenjamín de un club dos temporadas, con un partido con identificador en el benjamín B del club la segunda y el mismo identificador en otro club la tercera, salía en tres fichas (U0 no unía «X» y «X B»; U1 veía dos fichas en el club esa temporada); ahora la U0 de club une las dos de la segunda temporada y U1 la primera con ellas: una ficha, con la principal del identificador. Detrás de `identidad.U0_CLUB_COMPLETOS` y `U0_CLUB_UN_APELLIDO` (la medida de abajo).

Nada más une. Lo imposible por edad no se une nunca (tampoco en U0). Dos identidades que salen en el mismo partido con el mismo equipo (`migrate_identidad.pares_juntas`, solo las del mismo nombre: las demás no las une ninguna regla) son dos niños: dos fichas con una de cada una no se unen por ninguna regla, ni directa ni a través de otra (`resolver(…, juntas=pares)`; el caso que lo trajo: U0 unía dos identificadores del mismo nombre, equipo y temporada que jugaron el mismo partido).

**Las categorías nuevas no crean dudas imposibles** (`identidad.NIVELES_NUEVOS`; desde el paso E2-D2, cuando la web enseña infantil, cadete y juvenil). Las reglas que «ante la duda» no unen cuentan cuántas fichas hay en su cubo: U0 (las que tienen ordinal en el equipo y la temporada; de los nombres sin coma, las asentadas), la U0 de club (las que tienen identificador), U1 (uno a uno) y U2 (candidata única). Como el club es la misma fila de `teams` en todas las categorías, un cadete que se llama como dos prebenjamines del club caería en sus cubos y desharía su ficha de hoy, aunque por la edad no pueda ser ninguno de ellos (seis años o más). Por eso cada regla se aplica **por separado a cada grupo del cubo que cabe por la edad** (`por_edad`, dentro de `resolver`):

- el **grupo de hoy**: todo lo que está en el cubo por alguna vista de prebenjamín, benjamín o alevín (o de categoría desconocida), quepa o no por la edad entre sí, como siempre, y lo de las nuevas que cabe por la edad con algo de ello (la duda de verdad: un infantil homónimo del alevín del cubo; en U1, con algo del otro año);
- un grupo por cada **conjunto de lo demás de las nuevas que cabe entre sí** (sus componentes por la edad): no cabe con nada de hoy, así que no puede ser ninguno de ellos, sean cuantos sean y quepan o no entre sí; entre ellos, las reglas de siempre (dos cadetes homónimos con id del club son una duda; un cadete sin id y el mismo con id la temporada siguiente se unen por U1);
- lo de las nuevas del grupo de hoy que cabe por la edad también con algo de otro grupo (un infantil entre el alevín y el cadete del cubo) **cuenta en los dos y no se une en ninguno**: puede ser el uno o el otro.

Así ningún homónimo de las nuevas que no cabe por la edad con ninguna ficha de hoy de su cubo deshace ni impide una unión de hoy; uno que sí cabe sigue siendo la duda de siempre (une menos), y un homónimo de prebenjamín, benjamín o alevín que no cabe, también (las de hoy son siempre un solo grupo). Nunca se une lo que no cabe por la edad ni dos identificadores (`cabe_con` y las reglas de siempre). Sin vistas de las categorías nuevas cada cubo es un solo grupo, el cubo entero en su orden, y el resolvedor recorre los mismos cubos con los mismos miembros que antes: el resultado es el de antes **por construcción**, identidad a identidad (comprobado además sobre la base real el 26/11/2026: 19.962 identidades, 0 distintas; y `test_las_nuevas_que_no_caben_con_ninguna_de_hoy_no_cambian_nada_de_hoy`, con identidades al azar). La primera versión de esta regla (`sin_ajenas`, tanda 2 de E2) solo sacaba del cubo a la de las nuevas que no cabía con nadie: dos homónimos de las nuevas que cabían entre sí seguían siendo una duda para los de hoy (re-revisión del 26/11, I1). Lo mismo en el enlace con la liga de escuelas ([mygol.md](mygol.md), regla 3): una ficha que solo ha jugado en las nuevas y cuya edad no cuadra con la del niño de escuela no le quita el enlace.

**Principal**: la identidad con identificador que más apariciones tiene (a igualdad, el `fiflp_id` menor); si ninguna lo tiene, la de la temporada más antigua (a igualdad, la de más apariciones y luego el `id` menor). `union_por` de cada identidad es la regla de la unión que la juntó con la principal: si dos sin identificador de clubes distintos se unieron por U2 a la ficha de una con identificador, llevan `nombre`; si una sin identificador va a la del mismo club la temporada anterior o la siguiente, `club`.

**Clave pública** (`identidad.clave_publica`): el `fiflp_id` en decimal o, sin identificador, `n` + las 9 primeras cifras en base 36 (minúsculas) del SHA-1 de `"<nombre normalizado>|<nombre del equipo>|<año de inicio>"` en UTF-8 (en infantil, cadete y juvenil, con `"|<CATEGORÍA>"` detrás: `"…|2026|CADETE"`), con el número escrito con 31 cifras (relleno con ceros por la izquierda: 31 es lo que ocupa un SHA-1 en base 36). El nombre lleva el ordinal si lo tiene (`X#2`). La de una identidad sin id se calcula **una vez**, con el nombre del equipo de ese momento, al crearla (el importador, `separar`, `realinear`; las que ya existían, `asegurar_esquema`), y se guarda en `players.clave` (índice único): renombrar o cambiar la fila del equipo (`activate_season.club_id`, `realinear`) no la cambia. Si otra fila ya la tiene (un equipo que hoy se llama como se llamaba otro), la nueva lleva la del nombre con `|<id de la fila>` (`X|1234`). Las que tienen id no la guardan (su clave es el id). La clave de una ficha es la de su principal; las de las demás identidades son **alias** que llevan a ella. **Trozo** (`identidad.trozo(clave, 64)`): numérica, `id % 64`; `n…`, `parseInt(resto, 36) % 64` (9 cifras en base 36 caben enteras en un número de JavaScript). Son 64 ficheros `data-jugadores-<k>.js` (`generate_js.JUGADORES_SHARDS`, `src/state.js` `JUGADORES_SHARDS`); eran 16 antes de la ampliación. La tabla `TABLA_CLAVES` de `scripts/tests/test_identidad.py` (22 casos) fija lo que deben dar Python y JavaScript; en JavaScript, `BigInt('0x' + sha1).toString(36).padStart(31, '0').slice(0, 9)`.

## Decisiones (lecturas de las reglas que unen menos)

1. **U1 es de uno a uno.** Si en una de las dos temporadas hay dos o más fichas con ese nombre en el club (con identificador o sin él; por ejemplo, un «LUCAS» en el equipo A y otro en el B al año siguiente), no se une ninguna: unir los tres por la cadena mezclaría a dos niños de la misma temporada, y el solape imposible no lo impide porque es el mismo club.
2. **U1 y los identificadores** (cambiada en la ronda de arreglo 2; antes U1 solo unía dos fichas sin ningún identificador). U1 une una ficha sin identificador con otra con o sin él; dos con identificador, nunca. Si los enlaces de uno a uno de un nombre en un club llevan de una ficha con identificador a otra con otro (con id en 2024, sin id en 2025, con id en 2026), la sin identificador puede ser de cualquiera de los dos niños: ese grupo de enlaces no se une entero (decisión de la ronda 2).
3. **El ordinal.** Las identidades `X` y `X#2` del mismo equipo y temporada no se unen nunca entre sí (U0 se salta a las que no tienen identificador en ese equipo y temporada si hay un ordinal), una ficha con ordinal no se une por U1 ni por U2, y cuenta como otra ficha del nombre `X` (así bloquea U2: no se sabe cuál de los dos es el otro).
4. **Sin fechas, se cruzan.** Si una vista no tiene fechas, no se puede descartar el solape imposible: se trata como si se cruzara.
5. **La fila «sin nombre publicado»** (`#SIN NOMBRE PUBLICADO`) y un nombre vacío no se unen nunca a nada.
6. **U0 reparte por compatibilidad.** En cada (nombre, equipo, temporada), cada identidad va a la primera ficha del grupo con la que cabe (la que sería principal primero); si no cabe con ninguna, empieza otra. Así el resultado es un punto fijo. La U0 de club hace lo mismo con las fichas de su cubo.

## La medida de los nombres cortos

`python3 scripts/medir_identidad.py` (solo lectura): con los originales de 2019-20 a 2023-24, cuando prebenjamín también traía el identificador, hace como si los jugadores con identificador no lo trajeran (cada nombre, equipo y temporada, una identidad sin identificador) y cuenta, de los pares que uniría U1 (mismo nombre, mismo club, temporadas consecutivas, compatibles), cuántos son el mismo niño (el mismo identificador, o el mismo niño tras U0: `resolver` sobre las identidades con identificador) y cuántos no, con los nombres completos, los de un apellido y los sin coma aparte. Los equipos son los de la base, por el `CodActa` del acta (con los nombres de la federación, la letra de filial no sale bien). «Todos» cuenta cada niño de un lado con cada niño del otro; «uno a uno», lo que une de verdad el resolvedor (decisión 1), y es la que decide para los sin coma. Salida del 14/11/2026, con las reglas de la ronda 2:

```
Originales: 2019-2020, 2020-2021, 2021-2022, 2022-2023, 2023-2024 (equipos de la base, por CodActa).
  actas: 11292
  actas de una categoría que no se publica: 0
  actas sin partido en la base: 32
  apariciones: 261636
  apariciones sin id: 8
  apariciones con id: 261628
  ids de la federación: 12027; niños tras U0: 9525
  cubos de U0 sin coma: 0 con una asentada (se unen), 0 con dos o más (no se unen), 0 sin ninguna (no se unen)
Pares todos:
  nombres       pares   mismo distinto mezcla precisión
  completos      4378    4365       13      0     99.7%
  un apellido     102      99        3      0     97.1%
  sin coma         59      59        0      0    100.0%
Pares uno a uno:
  nombres       pares   mismo distinto mezcla precisión
  completos      3930    3919        6      5     99.7%
  un apellido      83      80        2      1     96.4%
  sin coma         53      53        0      0    100.0%
Precisión sin coma (uno a uno) 100.0 % ≥ 95 % → unir_cortos_en_club = True
```

**Resultado: `unir_cortos_en_club = True`** (`identidad.UNIR_CORTOS_EN_CLUB`). Los de un apellido, 96,4 % uno a uno. Los cubos cuentan solo los que tienen algo que unir: con una asentada y alguna de un solo uso, con dos o más asentadas y alguna de un solo uso, o sin asentada y con dos o más de un solo uso; entre 2019-20 y 2023-24 no hay ninguno sin coma (los identificadores de un solo uso de nombre corto eran de nombres de un apellido).

Historia de la cifra: sin ninguna U0 para los cortos (un apellido y sin coma juntos), la misma medida daba 33,2 % (todos) y 94,9 % (uno a uno), y los 318 pares distintos tenían todos en un lado un identificador con una sola aparición; con la U0 de una asentada (ronda 1), 35,7 % y 97,8 %, y los 285 pares distintos que quedaban eran de identificadores de un solo uso en cubos sin asentada (de 2 a 30 cada uno). Con la U0 normal para los de un apellido (ronda 2), esos cubos se unen: quedan 3 pares distintos de un apellido en «todos» y ninguno sin coma.

**La U0 de club**, medida igual (entre jugadores con identificador, tras U0): de los pares de (nombre con coma, equipo, temporada) con el mismo nombre, club y temporada y equipos distintos, que caben, cuántos son el mismo niño (`pares_club`); «cubos» cuenta los (nombre, club, temporada) con dos o más equipos, con un solo niño o con varios. Si la precisión de los completos bajara del 95 %, la regla no se activaría; si solo la de un apellido, quedaría solo para completos.

```
U0 de club (mismo nombre, club y temporada, equipos distintos):
  nombres       pares   mismo distinto no caben cubos 1 niño cubos varios precisión
  completos       324     322        2        0          319            2     99.4%
  un apellido      17      17        0        0           17            0    100.0%
  → U0_CLUB_COMPLETOS = True, U0_CLUB_UN_APELLIDO = True
```

**Resultado: la U0 de club, activa para completos (99,4 %) y de un apellido (100 %).**

## La medida de los nombres sin coma sin identificador

`python3 scripts/medir_identidad.py --sin-coma-sin-id [--db <copia>]` (solo lectura): con los originales del bot de la primera fase de 2026-27 de benjamín y alevín (las actas con algún identificador; los equipos, los de la base por `CodActa`) hace como si el **último tercio de los partidos de cada equipo y categoría** hubiera llegado sin identificador (la segunda fase): una identidad sin identificador por nombre, equipo y temporada (con el ordinal de la alineación), y una con identificador por cada identificador con lo de antes (su nombre, el que más lleva; sus grafías, los demás). Resuelve con la regla y sin ella y cuenta, de las sin identificador y sin coma que la regla une a una ficha con identificador, cuántas son el mismo niño (el mismo identificador, o el mismo niño tras U0 entre los identificadores, `ninos`), distinto o mezcla. Salida del 29/11/2026 sobre la base de verdad:

```
U0 de los nombres sin coma sin id: la primera fase de 2026-2027 (benjamin, alevin), con el último tercio de los partidos de cada equipo y categoría sin id.
  actas: 1262
  apariciones: 27202
  actas sin ningún id (segunda fase): 97
  lados de la primera fase: 2330
  sin coma sin id: 79
  con alguna ficha con id de su nombre en su equipo: 76
  uniones: 72
  mismo: 72
  distinto: 0
  mezcla: 0
  unidas por una grafía: 0
Precisión 100.0 % ≥ 95 % → U0_CORTOS_SIN_ID = True
```

**Resultado: `U0_CORTOS_SIN_ID = True`** (72 de 72). Con la mitad de los partidos sin identificador, 77 de 78 (98,7 %; una mezcla: dos niños del mismo nombre de pila en un equipo que nunca jugaron el mismo partido, una sola identidad sin identificador); y con los originales de 2019-20 a 2023-24 (prebenjamín incluido), el último tercio sin identificador, 189 de 189.

**En la base de verdad del 29/11/2026** (una copia; `resolver_fichas` antes y después): la pasada recupera 138 grafías de los originales del bot y cambian 38 filas de 26.242 identidades (fichas: 20.599 → 20.563; uniones `equipo` 4.638 → 4.674, `club` 821 y `nombre` 184 igual). Ninguna ficha de antes se parte ni se juntan dos con identificador. 34 eran sueltas y pasan a una ficha con identificador (`equipo`): 31 de la segunda fase (5 por una grafía, 3 con coma y 2 sin coma; 26 por los sin coma sin identificador) y 3 prebenjamines sin identificador de la liga de Gran Canaria de 2024-25 con un nombre sin coma, en el equipo y la temporada de su ficha con identificador de prebenjamín. Las otras 4 son dos fichas sin ningún identificador de dos prebenjamines (liga de Gran Canaria de 2024-25 y 2025-26, unidas por U1) que pasan enteras a la ficha con identificador del niño por una grafía: la federación lo llamaba con el nombre de pila en la fila y hoy con el nombre entero, el mismo que el prebenjamín sin identificador de 2025-26 de su equipo; las dos siguen juntas (una pasa de `club` a `equipo`, la otra, que era la principal, a `club`) y su clave de antes sigue llevando a la ficha. De las **67 sueltas de la segunda fase quedan 36**. `resolver_fichas` tarda unos 0,3 s más (11,2 → 11,5 s; la primera pasada, con la recuperación, 0,6 s más).

## Lo medido al ampliar EN_WEB

`python3 scripts/medir_identidad.py --entre-categorias --db <copia>` (solo lee: resuelve en memoria con el `EN_WEB` de antes y con el de las seis) es la medida del paso E2-D2 ([categorias-mayores.md](categorias-mayores.md), «En la web»): cuántas fichas une el resolvedor entre una categoría de antes y una nueva, por regla, cuántas fichas de antes se parten o se juntan, cuántos pares de fichas del mismo nombre y club (una de antes y una solo de las nuevas) no se unen por la edad o por otra cosa, y los segundos. El paso se para si las unidas entre categorías por una regla sin identificador pasan del 2 % de las fichas, o si alguna ficha de antes se parte. Cuenta también, con cada `EN_WEB`, las fichas con una edad imposible, con dos ids o más y con dos categorías no contiguas en una temporada: la vigilancia de los datos reales de las nuevas, que la puerta de pruebas no mira (`test_fichas_ampliadas.py` solo comprueba lo fabricado por `base_mayores`); no bloquea nada.

Medido el 26/11/2026 sobre la base de después de `scripts/tests/base_mayores.py` (la base real con 13 grupos inventados de infantil, cadete y juvenil, 258 actas, 612 niños de la base con su id en la categoría de su edad, 12 sin id con el nombre, el club y la temporada de un alevín o un prebenjamín sin id, y los dos homónimos de `HOMONIMOS`: un cadete con id y un juvenil sin id con el nombre de una ficha de hoy unida por U2); **los números de verdad se medirán con las categorías activadas y leídas**:

```
  identidades con el EN_WEB de antes: 19962
  identidades con el de después: 21186
  fichas con el EN_WEB de antes: 15112
  fichas con el de después: 16332
  segundos de las vistas y el resolvedor, antes: 8.2 + 3.1
  segundos de las vistas y el resolvedor, después: 7.3 + 2.8
  fichas entre categorías: 615
    por el mismo identificador (la misma fila): 612
    por U0 (mismo nombre, equipo y temporada): 3
    por U0 de club o U1 (mismo club): 0
    por U2 (candidata única): 0
    por una regla sin identificador: 3
  fichas de antes que se parten: 0
  fichas de después que juntan dos de antes: 0
  pares del mismo nombre y club que no se unen por la edad: 9
  pares del mismo nombre y club que no se unen por otra cosa: 0
  fichas unidas entre categorías por una regla sin identificador: 0.02 % de las fichas
```

Las 3 por U0 son infantiles sin id que se llaman como un alevín sin id de su club y temporada (el cuarto no cabe: su ficha de alevín ya es de otra edad); los 9 pares que no se unen por la edad, los cadetes y juveniles sin id con el nombre de un prebenjamín del club. Con el resolvedor de antes de «Las categorías nuevas no crean dudas imposibles», la misma base (sin `HOMONIMOS`) partía 5 fichas de hoy (11 claves publicadas llevaban a una ficha con menos filas): las de dos prebenjamines unidos por U1 o U2 a los que un cadete homónimo del club deshacía la unión. Con el de la tanda 2 (`sin_ajenas`), la de hoy de `HOMONIMOS` («fichas de antes que se parten: 1»); y sobre la misma base con los datos raros de la re-revisión (`raro2.py`: dos homónimos de cadete y juvenil para una unión U2 y una U0 de club de hoy), 3. Con el de ahora, 0 en las dos. El resolvedor sigue tardando lo mismo (unos 2-3 s; con las vistas, unos 8-10 s, según la carga del PC).

## El año de nacimiento

Nadie publica la fecha de nacimiento: la ficha lleva un año **estimado** por las categorías en las que jugó el niño, con todas las filas de sus identidades (`scripts/nacimiento.py`, `estimar`). Salen de uno a tres años posibles (`"y"` en `data-jugadores-<k>.js`), y la web los enseña siempre como estimados («Nacido en 2017 (estimado)», «2016 o 2017», «entre 2007 y 2009»). Un año **confirmado** por una fuente pública se pone a mano en `scripts/anios_confirmados.json` (`{"<clave>": {"anio": 2016, "fuente": "…"}}`), con la clave de la ficha o de uno de sus alias; ese manda sobre el estimado y se publica con `"yc": 1`. Si la ficha está enlazada con la liga de escuelas (MyGol), sus temporadas de escuela también cuentan para el año ([`docs/mygol.md`](mygol.md)). El estimador no influye en las uniones (el resolvedor usa sus propias edades, `_EDAD` e `intervalo`).

**El enlace con MyGol no une fichas**: va de un niño de la liga de escuelas a una ficha ya resuelta (`mygol_enlaces`, que se rehace después de `resolver_fichas`), nunca de una ficha a otra, y no cambia ninguna identidad ni ninguna unión. Para qué sirve el año (el ranking de los mejores de cada año) y cómo se explica al dueño: [`docs/ranking.md`](ranking.md).

## Limitaciones

- La segunda fase de 2026-27 (sin identificadores): de las 67 identidades sin identificador que quedaban sueltas el 29/11/2026 siguen sueltas 36. 31 no se parecen a nadie con identificador de su equipo (niños nuevos, o nombres muy distintos); 2 tienen un nombre sin coma de dos fichas con identificador de su equipo (no se sabe de cuál son; una, además, con un homónimo en la misma alineación); y 3 tienen el nombre con coma de una ficha con identificador de su equipo que no cabe por la edad con nadie (un alevín con un partido de cadete o juvenil: su intervalo de edad es imposible). Un niño que la federación llama en la segunda fase con un nombre que no ha traído nunca con su identificador tampoco se une (la grafía sale de las actas con identificador).
- De cada acta se guardan las grafías de su última lectura: la de una lectura que se sustituyó solo cuenta si otra acta la trae.
- Cuando `realinear` pasa las apariciones de una identidad sin id a otra que ya existía (el niño jugó con los dos equipos que luego se juntaron), la vieja se queda vacía, la poda la borra y su clave deja de abrir la ficha (no queda como alias). Si todo lo suyo cambió a un único equipo y temporada donde no había identidad de su nombre, la fila se mueve entera y conserva la clave.

## Deshacer una unión

Una unión que no venga de un mismo identificador queda marcada (`union_por`). Para deshacerla, se añade la clave pública de la identidad (la que lleva a ella en la web: su `fiflp_id` o su `n…`, la de `players.clave`) a `scripts/identidad_separadas.json`, una lista versionada (hoy `[]`), por ejemplo `["n0abc12345", "228567"]`, y se sube; la siguiente pasada del bot la separa: `resolver_fichas` lee el fichero en cada pasada y esas identidades no se unen a nadie (su ficha son ellas solas, con su clave propia; sus apariciones no se mueven porque nunca se movieron). Siguen contando como otra ficha de su nombre, así que apartar una no hace que se una lo que antes no se unía (U1 de uno a uno, U2 de candidata única). Para separar a la principal de su ficha se pone su clave: las demás siguen unidas entre ellas. Quitar la clave de la lista la vuelve a unir en la pasada siguiente. Una clave que no es de ninguna identidad se ignora con un aviso en el registro de la pasada; un fichero que no sea una lista de textos para la pasada. Poner `ficha_id` a `NULL` a mano no sirve: `resolver` no recuerda nada y la pasada siguiente lo rehace.
