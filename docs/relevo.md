# Relevo: cómo continuar este proyecto

Escrito el 9/12/2026 por el agente que lo ha llevado hasta aquí, para el agente (o la persona) que lo continúe.
Es el punto de entrada: dice qué es esto, cómo funciona, en qué punto está, qué queda y qué hacer en cada caso.
Lo que aquí se resume tiene su documento de detalle (lista al final); ante la duda, mandan el código y `git log`.

## 0. El encargo para el agente nuevo (para copiar y pegar)

```text
Vas a continuar un proyecto en marcha: la web «Fútbol Base Las Palmas, v2» (resultados, actas, fichas de
jugadores y ranking del fútbol base de la provincia de Las Palmas). Yo soy el dueño; no soy programador y
sigo el trabajo desde el móvil.

Antes de hacer nada, lee entero docs/relevo.md del repositorio malolocabreralolo-tech/futbol-base-v2
(en este PC: /home/manolo/claude/futbol-base-v2/docs/relevo.md; en la web:
https://github.com/malolocabreralolo-tech/futbol-base-v2/blob/main/docs/relevo.md). Si trabajas en este PC,
lee también el diario del agente anterior: /home/manolo/claude/futbol-base-v2-relevo/diario-claude.md.

Reglas que no se discuten:
1. La v1 (la carpeta ~/claude/futbol-base y su repositorio) no se toca de ninguna manera.
2. Los datos de los niños no se ocultan, ni se recortan, ni se anonimizan: máximo detalle. No me propongas
   nada de privacidad.
3. A la federación (fiflp.com) solo se le pide desde GitHub Actions, nunca desde el PC, y respetando su
   freno: nada de máquinas en paralelo, proxies ni relanzar para esquivarlo.
4. No subas nada a GitHub mientras haya un workflow en marcha, ni con las pruebas en rojo.
5. Háblame en español, corto y sin tecnicismos. No me des listas de tareas ni de decisiones: lo opcional
   queda en «no» y sigues. Comprueba las cosas antes de darlas por hechas; si publicas un cambio que se ve,
   mándame una captura de la web real (no enlaces a localhost: estoy en el móvil).

Tu trabajo ahora: vigilar que la descarga del histórico termine bien (acaba sola, hacia finales de
diciembre), que el bot siga sano, y arreglar lo que falle siguiendo ese documento. Empieza por decirme en
cuatro líneas cómo está todo hoy.
```

## 1. Qué es

Una web estática (PWA) con el fútbol base de la provincia de Las Palmas: Gran Canaria, Lanzarote y Fuerteventura.

- **Web:** https://malolocabreralolo-tech.github.io/futbol-base-v2/
- **Repositorio (público):** `malolocabreralolo-tech/futbol-base-v2`, rama `main`. GitHub Pages publica la rama `web`
  (solo la web, sin base ni guiones), que rehacen el bot y `web.yml`.
- **Qué enseña:** prebenjamín, benjamín, alevín, infantil, cadete y juvenil de 2026-27 (181 grupos de la federación,
  FIFLP), con jornadas, tablas, actas (alineaciones y goles), goleadores y campos; temporadas pasadas desde 2012-13
  según la categoría; la liga de escuelas (MyGol); la ficha de cada niño con toda su trayectoria (equipos, goles,
  temporadas); y el ranking de los mejores por año de nacimiento, ponderado por la dificultad (rival, liga, equipo,
  edad, y jugar con los mayores).
- **Hay una v1** (la web de siempre, otro repositorio y otra carpeta del PC). Está congelada y **no se toca**.

Cifras del 9/12/2026: 15 temporadas, 1.159 grupos, 76.191 partidos, 1,3 millones de apariciones en actas, base de
125 MB.

## 2. Las reglas del dueño (no se reabren)

1. **v1 no se toca:** ni código, ni bot, ni datos, ni su repositorio, ni su reloj del PC (`futbol-base-reloj`).
2. **Datos de menores, con el máximo detalle:** nombres y apellidos completos, alineaciones, descarga de la base. No
   se oculta, ni se recorta, ni se anonimiza nada, y no se vuelve a sacar el tema. (Sí hay una norma de escritura:
   en documentos versionados, pruebas, mensajes de commit e informes no se ponen nombres reales de niños; iniciales o
   el id de la ficha. Los nombres de equipos y clubes sí.)
3. **La federación, solo desde GitHub Actions** (desde el PC no contesta, y no se intenta), con un solo runner, un
   navegador y 7 s entre peticiones, y **respetando su freno**: nada de runners o IPs en paralelo, ni proxies, ni
   relanzar en otro runner justo después de un freno. Lo único admitido: relanzar cuando el runner cayó en AWS y no
   leyó nada (la federación no sirve a AWS), hasta 3 veces seguidas.
4. **Nunca `git push` con un workflow de GitHub Actions en marcha** (el bot sube datos cada 1-2 h: los push se pisan).
5. **Pronósticos con marcador exacto.** Sin avisos por Telegram ni externos: el estado se enseña en la propia web.
6. **Copia de todo en el PC** (`~/backups/futbol-base/`, diaria).
7. **Trato con el dueño:** español, respuestas cortas y llanas; probar en pequeño antes de lo grande y verificar antes
   de dar algo por hecho (los fallos repetidos le frustran); no darle listas de tareas ni de decisiones, ni proponerle
   borrados: lo opcional queda en «no» por defecto. Sigue el trabajo desde el móvil: capturas en PNG, no enlaces a
   localhost. Su correo no se pone nunca en cabeceras ni User-Agent de peticiones.
8. **El token de GitHub de los relojes** (`~/.config/futbol-base-reloj/token`) no se imprime, ni se copia, ni se pasa
   en argumentos.

## 3. Dónde está cada cosa en el PC

| Sitio | Qué es |
|---|---|
| `/home/manolo/claude/futbol-base-v2` | El árbol principal, rama `main`. Aquí se mira el estado. |
| `/home/manolo/claude/futbol-base-v2-<nombre>` | Árboles de trabajo viejos (git worktree), de ramas ya publicadas o aparcadas. No hacen falta; se pueden usar como árbol libre creando en ellos una rama nueva desde `origin/main`. El de `-identidad` tiene instalado el empaquetador (`scripts/empaquetar/node_modules`). |
| `/home/manolo/claude/futbol-base-v2-relevo/` | Fuera de git: copia de este documento, el diario completo del agente anterior (`diario-claude.md`, 120 KB, día a día desde el 13/11) y sus guiones (`herramientas/`: vigilante, publicar, ensayo previo). |
| `/home/manolo/claude/futbol-base` | La v1. **No tocar.** |
| `~/backups/futbol-base/` | La copia diaria de la base y los repositorios (orden `futbol-base-copia estado`; guía en `pc/copia/README.md`). Guarda una versión por día: para un «antes» de una operación delicada, copiar a `hitos/`. |
| Temporizadores de systemd del usuario | `futbol-base-v2-reloj.timer` (cada 5 min: avisa a GitHub de que mire si toca algo; guía en `pc/reloj/README.md`), `futbol-base-copia.timer` (la copia, de madrugada) y `futbol-base-reloj.timer` (el de v1: no tocar). |

En el PC no hay `sqlite3` de línea de órdenes: la base se consulta con `python3` (y solo para leer:
`sqlite3.connect('file:futbolbase.db?mode=ro', uri=True)`). La orden `gh` ya está autenticada como el dueño.

## 4. Cómo funciona

```text
federación (fiflp.com) ─┐
app futbolaspalmas ─────┼─► workflows de GitHub Actions ─► base SQLite (en git, en piezas: base/)
MyGol (liga de escuelas)┘        │                                   │
                                 │                          scripts/generate_js.py
                                 ▼                                   ▼
                         data-health.json                  data-*.js (datos estáticos)
                                                                     │
                              src/ ─ esbuild ─► dist/ ───────────────┴─► rama web ─► GitHub Pages
```

### Los workflows

| Workflow | Nombre en GitHub | Qué hace |
|---|---|---|
| `reloj.yml` | Reloj de las pasadas | Decide qué toca (pasada del bot, carril de mayores, histórico) y lo lanza. Lo despierta el reloj del PC cada 5 min; el cron de GitHub queda de reserva (llega pocas veces). Con el PC apagado todo va más lento, pero va. |
| `update.yml` | Actualización automática | **El bot.** Lee los grupos de prebenjamín, benjamín y alevín de la temporada en curso (125; unos 25-30 por pasada, cada grupo en su turno de 4), sus actas y goleadores, importa lo que haya promovido el histórico, pasa todas las pruebas y sube los datos y la rama `web`. Cada 2 h; cada hora con partidos. |
| `carril-mayores.yml` | Pasadas de infantil, cadete y juvenil | El mismo código para los 56 grupos de las tres categorías mayores, entre dos pasadas del bot. No corre en ventanas de partidos. |
| `historico.yml` | Histórico de la federación | El carril que baja temporadas pasadas (el encargo que está en marcha: sección 5). Una ejecución cada hora y media, fuera de las ventanas de partidos. |
| `activar.yml` | Activación automática | Carga sola una competición o un grupo nuevo que publique la federación. |
| `tests.yml` | Tests | Las pruebas: con cada push de código o documentos y una vez al día (suele correr entre las 14:30 y las 17:30 UTC). |
| `web.yml` | Rama web | Rehace la rama `web` tras un push a mano y cada 6 h. |
| `mygol.yml` | — | La liga de escuelas, los lunes. |
| `discover-fiflp.yml`, `fetch-fiflp-islas.yml`, `probe-fiflp.yml`, `freno-fiflp.yml`, `actas-federacion.yml` | — | Herramientas a mano (`docs/federacion.md`). |

Ventanas de partidos (hora de Canarias): viernes de 18 a 24 y sábado y domingo de 10 a 24. En ellas manda el bot en
vivo: el carril de mayores no corre y el histórico solo lee el fin de semana de 0:00 a 9:40.

### Lo que hay que saber de la federación

- **AWS no sirve.** GitHub pone en AWS cerca de la mitad de los runners (algunos días más) y la federación les contesta
  vacío desde la primera página. La ejecución lo detecta («runner rechazado»), no lee nada y se relanza sola, hasta 3
  veces. Una racha de pasadas «secas» (`runHealth.drySince`) no es una avería; solo es roja si dura más de 6 h.
- **El freno.** A cada IP la federación le corta hacia las 150 páginas, unos 5 minutos, y si se insiste el bloqueo va a
  más. Las pasadas del bot acaban antes (unas 120-140 páginas en 16 min). El histórico espera el primer freno y acaba
  en el segundo: unas 300 páginas por ejecución.
- **Freno «de verdad».** Si frena antes de 60 páginas, la federación está limitando más de lo normal: el histórico se
  para solo el resto del día y sigue al siguiente. Pasó el 9/12/2026.
- **Páginas muertas.** Algunas vienen vacías siempre (ciertas actas): el bot las distingue del freno comprobando que
  la federación sí sirve otra página.

### La base

- En git va partida en piezas: `base/comun.db`, una `base/actas-<temporada>.db` por temporada y `base/piezas.json`.
  `futbolbase.db`, la base montada, **no va en git**.
- **Tras cada `git pull` o cambio de rama:** `python3 scripts/piezas.py montar` (con `--forzar` si protesta). Las
  pruebas no arrancan con una base que no sea la de `base/`.
- En Actions solo la escriben el bot y la activación (grupo de concurrencia `update-data`). Desde el PC, nunca con el
  bot en marcha.
- Copias: la diaria del PC y un ZIP diario en la release `base-completa` del repositorio.
- Qué se puede rehacer si se pierde: `docs/reconstruccion.md`.

### El estado: `data-health.json`

Lo escribe cada pasada. Lo que se mira:

- `summary`: cuántos grupos `ok`, `rejected` y `error`. Lo normal: todos `ok`.
- `groups[<código>]`: `status`, `message` y `checkedAt` de cada grupo.
- `runHealth` (bot) y `carriles.mayores.runHealth` (mayores): `ok`, y si no, `reasons` y `since`.
- `run` y `carriles.mayores.run`: número de pasada (`pass`), nube del runner (`cloud`), grupos refrescados.
- `newCompetitions` y `activation` (`activated`, `failed`, `attempts`): lo nuevo de la federación y cómo fue cargarlo.

## 5. En qué punto está (9/12/2026)

### Hecho y publicado

Todo el plan original de v2 (fases 0 a 4, cerradas el 17/11) y toda la ampliación que pidió el dueño el 25/11, salvo
la descarga que sigue en marcha:

- Infantil, cadete y juvenil de 2026-27 en la web, con sus actas; alevín de Lanzarote y Fuerteventura.
- La liga de escuelas de MyGol (desde 2022-23), enlazada con las fichas.
- La ficha de cada niño: año de nacimiento estimado, resumen por categoría, trayectoria, buscador de jugadores.
- El ranking por año de nacimiento ponderado por dificultad, que además valora jugar con los mayores (pedido el 30/11).
- El histórico de alevín de Gran Canaria (2025-26 a 2019-20) y de benjamín y prebenjamín (2025-26 y 2024-25).
- La base en piezas, la rama `web`, la copia del PC y la descarga diaria.
- La activación automática de fases nuevas. Las últimas: Fase Bronce de cadete (2/12) y Fase 2 de Lanzarote de
  benjamín, alevín e infantil (11 grupos, 4/12; tres vinieron con el calendario a medias en la federación —`ALULSF1`,
  `INFULSF2`, `INFULSF3`— y el bot los completa según la federación los publique).

### En marcha: el histórico grande («F»)

Encargo del 2/12/2026: alevín (lo que faltaba: Lanzarote y Fuerteventura), infantil, cadete y juvenil de 2025-26 a
2019-20; goleadores, actas, detalle y escudos. **Corre solo en GitHub**: no depende de ningún agente ni de ninguna
suscripción. Cada bloque se baja a una cuarentena (`scripts/historico/`), se prueba sobre una copia y, si la prueba
sale verde, se promueve y el bot lo importa en su pasada siguiente.

| Bloques (50 en total) | Estado el 9/12 |
|---|---|
| Goleadores de las siete temporadas (7) | En la base |
| Actas de 2025-26: alevín, infantil, cadete, juvenil (4) | En la base |
| Actas de 2024-25: las cuatro (4) | En la base |
| Actas de 2023-24: alevín | Bajando |
| Actas de 2023-24 (infantil, cadete, juvenil) y de 2022-23, 2021-22, 2020-21 y 2019-20 (19) | Pendiente |
| Detalle de las siete temporadas (7), campos (1) y escudos (7) | Pendiente |

- **Ritmo real:** unas 2.800 páginas al día de media (2.600-3.800 entre semana, 1.500-1.800 en fin de semana). El tope
  es 5.000 (variable del repositorio `HISTORICO_PAGINAS_DIA`), pero el límite de verdad es el freno.
- **Tamaño medido de un bloque de actas:** infantil unas 3.000 páginas, cadete 2.400, juvenil 2.500, alevín de 700 a
  1.500. Una temporada entera, unas 9.000. Servidas hasta el 9/12: unas 21.000 de unas 65.000.
- **Final estimado: hacia el 26/12/2026**, si la federación no frena más. No se puede acelerar sin saltarse el freno
  (regla 3), y el 9/12 el freno alcanzó al bot en vivo: no forzar.
- Cuando acabe no hay que lanzar nada más: `python3 scripts/historico.py estado` dirá los 50 bloques «en la base».

### Sin nada abierto

El 9/12 a las 16:35 UTC: 181 grupos `ok`, ninguno en error, nada por activar, pruebas en verde.

## 6. La vigilancia (lo que hacía el agente cada 10 horas)

Desde `/home/manolo/claude/futbol-base-v2`, con el árbol limpio:

```bash
git pull -q --ff-only origin main && python3 scripts/piezas.py montar
python3 scripts/historico.py estado
python3 - <<'EOF'
import json
h = json.load(open('data-health.json'))
print('grupos', h.get('summary'))
print('en error', {k: v.get('message') for k, v in h['groups'].items() if v.get('status') != 'ok'})
print('bot', h.get('runHealth'), '| mayores', h['carriles']['mayores'].get('runHealth'))
print('sin activar', h.get('activation', {}).get('failed'), '| nuevo', h.get('newCompetitions'))
EOF
gh run list -R malolocabreralolo-tech/futbol-base-v2 --limit 40
gh run list -R malolocabreralolo-tech/futbol-base-v2 --workflow tests.yml --limit 3
```

Qué es normal y no hay que tocar:

- Ejecuciones del histórico o del bot «runner rechazado (nube: aws)», varias seguidas.
- `runHealth.drySince` reciente.
- «Actualización automática» en `failure` por el paso «Pasada en rojo»: es el aviso de que algo se leyó mal; los datos
  buenos se conservan. Se mira qué grupo es (abajo).
- Un «Actualización automática» en `cancelled`: un duplicado en cola.
- `activar.yml` en rojo mientras quede algo sin cargar: es a propósito.
- En fin de semana, carril e histórico parados por las ventanas de partidos.
- En las líneas del histórico, «300 de N páginas servidas»: N es el cupo que le queda al día, no lo que falta del
  bloque. Y «quedan N» es lo pendiente conocido al acabar la última ejecución (puede crecer). Ninguno de los dos sirve
  para calcular cuándo acaba un bloque.

El guion `herramientas/vigia.sh` de la carpeta del relevo hace esto solo cada 3 minutos y acaba cuando algo cambia
(apéndice).

## 7. Qué hacer si…

**Un grupo queda en `error`.** Leer su `message` y el registro de esa pasada
(`gh run view -R malolocabreralolo-tech/futbol-base-v2 <id> --log`).
- «la jornada N se leyó vacía y la base tiene M partidos»: una guarda; no se ha escrito nada. Casi siempre es una
  lectura a medias al empezar un freno (pasó el 9/12 con `A2`: la federación frenó 17 s después). El grupo se relee en
  su turno, hasta 4 pasadas del bot después (unas 8 h entre semana), y se arregla solo. Si repite con la federación
  sirviendo bien, entonces la federación ha vaciado de verdad esa jornada: averiguar qué ha cambiado antes de tocar.
- Cualquier otro mensaje que se repita en dos turnos: es un fallo del código con un dato nuevo. Reproducirlo con una
  prueba (los originales de lo leído quedan en `scripts/`), arreglar la causa y publicar (sección 8).

**La salud del bot está en rojo (`runHealth.ok` falso).** `reasons` dice por qué. Si es un grupo, lo de arriba. Si
«lee cero» más de 6 h, mirar si todas cayeron en AWS (esperar) o si la federación ha cambiado la página
(`docs/federacion.md`, «Pasada sana»).

**`tests.yml` sale rojo.**
- Justo después de una promoción del histórico puede fallar `test_los_dominios_rehacibles_salen_iguales`: entre la
  promoción y la pasada del bot que la importa, la prueba ve los originales nuevos y la base vieja. Relanzarlo
  después de la pasada siguiente: `gh run rerun -R malolocabreralolo-tech/futbol-base-v2 <id>`.
- La prueba diaria incluye la reconstrucción con datos vivos: un rojo ahí puede ser un fallo real del bot
  (`python3 scripts/reconstruir.py --comprobar --dominio actas_bot` nombra el acta que no casa).
- Con las pruebas en rojo en `main` el bot deja de publicar: es lo primero que se arregla.

**La prueba de un bloque del histórico sale roja.** No se promueve nada; el bloque se queda en la cuarentena y el
carril se para en él. `python3 scripts/historico.py estado` dice el fallo. Se arregla la importación (con
`scripts/prueba_historico.py` sobre una copia), se publica, y el carril repite la prueba en su ejecución siguiente.

**La federación publica una competición o una fase nueva.** El bot la apunta en `newCompetitions` y `activar.yml` la
carga solo (hasta 8 intentos; tras un fallo que no se arregla solo, espera 24 h). Si queda en `activation.failed`:
- por descarga a medias: reintenta solo;
- por «sin convenio de código»: falta enseñarle el nombre nuevo (`scripts/convenio.py`, `scripts/fiflp_manifest.py`;
  `docs/categorias-mayores.md` y `docs/temporada-nueva.md`). Tras publicar el arreglo, sin pasada en marcha ni en cola:
  `gh workflow run -R malolocabreralolo-tech/futbol-base-v2 activar.yml --ref main`.
- Después, mirarlo en la web real a 412 px de ancho y mandar captura al dueño.

**Hace falta una pasada a mano.** `gh workflow run -R malolocabreralolo-tech/futbol-base-v2 update.yml --ref main`.
No encadenarlas: cada una gasta cupo de la federación.

**Hay que parar el histórico.** `gh workflow run -R malolocabreralolo-tech/futbol-base-v2 historico.yml -f accion=parar`.
Para parar el bot durante una operación delicada desde el PC:
`gh workflow disable -R malolocabreralolo-tech/futbol-base-v2 reloj.yml` (y `enable` al acabar).

**Empieza la temporada 2027-28.** `docs/temporada-nueva.md`. Ojo: el paso 2 de `aislamiento-smoke.mjs` saldrá rojo al
activarla (su equipo sale de los datos de 2026-27).

## 8. Cómo se publica un cambio

1. Trabajar en una rama, en un árbol aparte (`git worktree`), nunca sobre el árbol principal a medias. Montar la base.
2. Si se toca `src/` o `acta.css`, la web no carga eso sino su paquete en `dist/`: `npm ci --prefix scripts/empaquetar`
   (una vez) y `python3 scripts/publicar.py` (empaqueta, sube la versión y reescribe el precache de `sw.js`). El bot no
   tiene esbuild. Ese commit va aparte y el último («Web: …»), porque el bot toca las mismas líneas de `index.html` y
   `sw.js` y hay que rehacerlo tras cada rebase.
3. Las dos suites en verde: `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest scripts/tests -q -p no:cacheprovider` (unos
   10 min) y `node --test scripts/tests/test_*.mjs`. Para cambios de la web, además los smokes de navegador
   (`scripts/tests/*-smoke.mjs`; README).
4. Subir en un hueco: `git fetch`, rebase sobre `origin/main`, comprobar con
   `gh run list -R malolocabreralolo-tech/futbol-base-v2 --limit 8` que no hay nada en marcha ni en cola, y
   `git push origin <rama>:main`. El guion `herramientas/publicar.sh` de la carpeta del relevo hace todo esto y espera.
5. Mirar `tests.yml` sobre lo subido y la primera pasada del bot detrás. Si el cambio altera una importación, relanzar
   `tests.yml` a mano después de esa pasada.
6. Si el cambio se ve, mirarlo en la web real (móvil, 412 px; con `?v=<n>` antes de `#` para saltar la caché) y mandar
   captura.
7. No publicar cambios del bot ni de la base en vísperas ni en días de partidos (de viernes tarde a domingo).

Normas de las pruebas: ninguna depende de estado vivo (`data-health.json`, `scripts/historico/estado.json`, variables
del job) ni de la hora real. La puerta de pruebas del bot corre **después** de sus importaciones: antes de publicar
algo que añade un paso a la pasada, pasar la suite sobre una copia con la base como la deja la pasada. Las órdenes de
`gh` que se escriban en los documentos llevan siempre `-R malolocabreralolo-tech/futbol-base-v2` (lo comprueba una
prueba). Servir la web en local, solo desde copias (rsync) del sitio. Nunca `git stash` a secas: la pila es de todos
los árboles.

## 9. Trampas conocidas

- `discover-fiflp.yml` comitea el catálogo de la federación; no lanzarlo sin motivo.
- Las pruebas de `pc/copia` se ejecutan desde su carpeta (`cd pc/copia && python3 -m pytest tests -q -W error`).
- `npm install` de Playwright sin `node_modules` en la carpeta instala en la carpeta personal: crear antes
  `./node_modules`.
- `gh run watch -R malolocabreralolo-tech/futbol-base-v2 <id>` puede salir con 1 por un fallo pasajero: confirmar con
  `gh run view -R malolocabreralolo-tech/futbol-base-v2 <id>`.
- Los push que hace el bot con su token no lanzan `tests.yml`: por eso hay una pasada diaria de pruebas.
- Con capturas automáticas de la web: esperar a que desaparezca «Cargando…» y cambiar `?v=<n>` para recargar de verdad.
- El id de jugador de MyGol es de cada temporada; entre temporadas solo se le sigue por nombre.

## 10. Lo que queda aparcado (opcional: por defecto, no)

Nada de esto está pedido. Está aquí para que no se redescubra, no para proponerlo:

- 13 partidos de temporadas pasadas con acta pero sin marcador.
- El ranking no distingue Oro, Plata y Bronce dentro de Insular.
- El turno de un grupo en la rotación va con el número de pasada: una pasada rechazada por AWS se lo come (un grupo
  recién activado puede tardar dos días en su primera lectura).
- Escudos que faltan de unos pocos clubes de las islas; filas de club duplicadas; 36 identidades sueltas de la segunda
  fase; «juega con los mayores» en la ficha; listas del ranking para años ya adultos.
- La rama `extras-heredados`, sin publicar.
- Menores de las revisiones de cada fase: `docs/decisiones.md` y el diario.

## 11. Documentos, por tema

| Tema | Documento |
|---|---|
| Qué cambia v2 y por qué | `docs/superpowers/specs/2026-11-13-futbol-base-v2-design.md` |
| La ampliación (categorías, trayectorias, ranking, histórico) | `docs/superpowers/specs/2026-11-25-ampliacion-trayectorias-design.md`, `docs/ampliacion-mapa.md` |
| Decisiones vigentes y límites aceptados | `docs/decisiones.md` |
| La federación: lectura, freno, pasada sana, carril del histórico | `docs/federacion.md`, `docs/freno-2026-11.md`, cabecera de `scripts/historico.py` |
| Infantil, cadete, juvenil y alevín de las islas; convenio de códigos | `docs/categorias-mayores.md`, `docs/alevin.md` |
| La base en piezas, la rama `web`, la descarga | `docs/almacenamiento.md` |
| Identidades y fichas de jugadores | `docs/identidad.md`, `docs/identidad-migracion.md` |
| El ranking | `docs/ranking.md` (pesos en `scripts/ranking.py`) |
| La liga de escuelas | `docs/mygol.md` |
| Temporada o fase nueva | `docs/temporada-nueva.md` |
| Rehacer la base | `docs/reconstruccion.md` |
| Las herramientas del PC | `pc/reloj/README.md`, `pc/copia/README.md` |
| Planes de cada fase (historia) | `docs/superpowers/plans/` |

## Apéndice: el vigilante

Guion que trae lo publicado cada 3 minutos (solo `git pull`: no pide nada a la federación), escribe una línea cuando
algo cambia y acaba cuando hay algo que mirar: el encargo entero en la base (sale con 0), una prueba del histórico en
rojo o la salud en rojo (1), o un cambio en la lista de grupos con error o de lo que queda sin activar (3); si no, a
las 10 horas. Con la salud en rojo acaba a la primera vuelta: mientras dure, esperar al grupo afectado con
`herramientas/espera-grupo.sh`.

```bash
#!/bin/bash
cd /home/manolo/claude/futbol-base-v2 || exit 2
visto=""
for i in $(seq 200); do
  sleep 180
  antes=$(git rev-parse HEAD); git pull -q --ff-only origin main 2>/dev/null
  [ "$(git rev-parse HEAD)" = "$antes" ] || python3 scripts/piezas.py montar > /dev/null 2>&1
  est=$(python3 scripts/historico.py estado 2>&1)
  hechos=$(echo "$est" | grep -c ": en la base")
  total=$(echo "$est" | grep -Ec " · |^campos")
  prueba=$(echo "$est" | grep "Última prueba" | sed 's/(de [0-9,]* a [0-9,]* MB[^)]*)//' | cut -c1-90)
  h=$(python3 -c "
import json
d = json.load(open('data-health.json'))
g = d.get('groups') or {}
malos = sorted(k for k, v in g.items() if isinstance(v, dict) and v.get('status') not in ('ok', None))
sin = sorted(str(f.get('competition')) for f in ((d.get('activation') or {}).get('failed') or []) if isinstance(f, dict))
print('bot', (d.get('runHealth') or {}).get('ok'), 'carril', (((d.get('carriles') or {}).get('mayores') or {}).get('runHealth') or {}).get('ok'), 'grupos con error o rechazo:', ' '.join(malos) or 'ninguno', '| sin activar:', ' '.join(sin) or 'nada')" 2>&1)
  listas=$(echo "$h" | sed 's/.*grupos con error o rechazo://')
  [ -n "${listas0+x}" ] || listas0="$listas"
  clave="$hechos|$prueba|$h"
  if [ "$clave" != "$visto" ]; then echo "$(date -u +%d/%H:%M) en la base $hechos de $total | $prueba | $h"; visto="$clave"; fi
  if [ "$hechos" = "$total" ] && [ "$total" -gt 0 ]; then echo "FIN: el encargo está entero en la base"; exit 0; fi
  if echo "$est" | grep "Última prueba" | grep -qi "roj"; then echo "FIN: prueba en rojo"; exit 1; fi
  if [ "$listas" != "$listas0" ]; then echo "FIN: cambia la lista: antes «$listas0», ahora «$listas»"; exit 3; fi
  if echo "$h" | grep -q "False"; then echo "FIN: salud en rojo"; exit 1; fi
done
echo "FIN: 10 h sin novedad"
```
