#!/usr/bin/env python3
"""update_fiflp.py — Pone al día los grupos de la temporada en curso que vienen
de la federación (FIFLP): clasificación y las jornadas que pueden haber
cambiado (las recientes, las próximas, las que tienen resultados pendientes y
las que la base aún no tiene).

Es la pareja de fetch_futbolaspalmas.py para los grupos cuya URL es de
www.fiflp.com (los que dio de alta activate_season.py --fiflp-raw). FIFLP
contesta vacío a las IPs domésticas, así que esto solo tiene sentido dentro de
GitHub Actions: fetch_futbolaspalmas.py lo llama al final si FIFLP_UPDATE=1.

Reglas (las mismas que protegen al resto de importadores):
- La clasificación oficial de FIFLP no está ofuscada y es la referencia; se
  sustituye solo si standings_regression no ve nada raro (tabla vacía, jornada
  que retrocede, equipos que no se parecen).
- Los nombres son los que ya tiene la base para ese grupo: FIFLP escribe
  'MESAS HURACAN, U.D. LAS "A"' donde la base pone 'Las Mesas Hu.'.
- Los marcadores de FIFLP están ofuscados y la lectura del navegador acierta
  ~90%. Un marcador nuevo entra siempre; uno que ya estaba solo se cambia si el
  nuevo cuadra mejor con los goles a favor/en contra de la clasificación.
- Nunca se borra un partido: si la federación lo mueve de jornada, se avisa.
"""
from collections import namedtuple
import copy
from datetime import date, datetime, timedelta, timezone
import json
import os
import re
import sys
import time
import unicodedata
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import categorias
from categorias import category_of
from db import get_or_create_team
from fiflp_names import canonical_names, is_bye
from import_fiflp_cups_2324 import clean_team_name
from activate_season import fiflp_ids, _iso
from fiflp_render import flatten, fiflp_launch_args
from fiflp_carga import BRAKE_ROOM, CATALOG_URL, ready_selector, ready_timeout_ms, wait_ready
from fetch_futbolaspalmas import standings_regression, stored_standings
from generate_js import _repair_incoherent_points
from pasada_sana import seca, veredicto
from fiflp_names import MIN_TEAM_SCORE, team_key, team_score
import source_health

# Qué jornadas se vuelven a leer (rounds_to_refresh). Cada página es ~1/15 del cupo de la federación por
# IP (fiflp_carga), así que la ventana es la justa: la última jornada jugada y la anterior (por si la
# federación corrige un resultado o completa el acta tras el fin de semana), la próxima (horarios y campos)
# y las que la base no tiene. Un resultado que FALTA lo busca PENDING_DAYS, no esta ventana.
BACK_DAYS = 10          # jornadas ya jugadas que se vuelven a mirar
AHEAD_DAYS = 8          # jornadas próximas (horarios y campos se publican tarde)
PENDING_DAYS = 120      # resultados pendientes (aplazados) que se siguen buscando
MAX_ACTAS_PER_RUN = 60   # actas por pasada del bot (~3-6 s cada una); el resto, en la siguiente
MAX_ACTA_TRIES = 4       # lecturas fallidas de un acta antes de dejarla (se puede releer a mano)
# Un acta que ya falló se reintenta solo si la última comprobación correcta de su grupo es de hace un rato
# (retry_actas): los MAX_ACTA_TRIES intentos tienen que dar tiempo a la federación a rellenarla, y un
# prioritario caliente se lee en cada pasada. El 2.º intento, desde ACTA_RETRY_SOON (por debajo de las ~3 h
# de la pasada de un prioritario en una ventana de partidos, por encima de las 1-2 h de las lecturas
# calientes); el 3.º y el 4.º, desde ACTA_RETRY_AFTER: entre el primero y el último, al menos ~11 h. Lo
# medido, en test_bot_pasada_corta y en docs/federacion.md, «El reloj de las pasadas».
ACTA_RETRY_SOON = timedelta(hours=2, minutes=45)
ACTA_RETRY_SOON_TRIES = 2      # las que fallaron menos de esto (una vez) se reintentan desde ACTA_RETRY_SOON
ACTA_RETRY_AFTER = timedelta(hours=4)
# La PASADA CORTA: la federación sirve ~15 documentos por IP y su bloqueo escala dentro de la pasada (~5
# min, ~15, más que el plazo), y cada ejecución de GitHub tiene IP nueva; así que cada pasada espera solo el
# 1.º freno (fiflp_carga.BRAKE_PAUSES) y acaba en el 2.º. El plazo (FIFLP_BUDGET_MIN, desde que arranca
# update_groups) es el de una pasada sin freno (~130 páginas a 7 s); con los 4-8 min del resto del job, cabe
# con holgura en los 49 de update.yml. La espera del freno va dentro del plazo: no lo alarga.
DEADLINE_SECONDS = 16 * 60
# El final del plazo en el que ya no empieza ningún grupo (FIFLP_RESERVE_MIN): es de los goleadores y las
# actas del que se está leyendo (cada grupo, completo: run_passes) y de las competiciones nuevas.
RESERVE_SECONDS = 2 * 60
# La cadencia BASE de las pasadas: una cada 2 h (reloj_pasadas.BASE, que lanza reloj.yml: el cron de GitHub
# casi nunca llega a su hora); en las ventanas de partidos, una cada hora (reloj_pasadas.WINDOW). Lo que va
# por número de pasada (ROTATION_PASSES, priority_slot, closed_turn, extras_turn) se adelanta en ellas; lo
# que mira PASS_EVERY (stale, la franja de run_number fuera de GitHub) va por la base: lee antes, nunca
# después.
PASS_EVERY = timedelta(hours=2)
PASS_SLACK = timedelta(minutes=30)  # lo que puede retrasarse una pasada (stale): ticks del reloj perdidos
CLOSED_DAYS = 21                 # un grupo con todo jugado y la última jornada más vieja: cerrado
# Los prioritarios, SOLO CUANDO TOCA (plan_groups), para no gastar en ellos el cupo de la federación: en su
# pasada (priority_slot, repartidos para que no toquen todos a la vez) si en la siguiente su última
# comprobación correcta pasaría de PRIORITY_MAX_AGE (FIFLP_PRIORITY_MAX_H) con PASS_SLACK de margen, o si
# está CALIENTE (hot_reason: un partido suyo de los últimos HOT_DAYS días, empezado hace más de HOT_AFTER,
# sin resultado o sin acta, durante HOT_FOR como mucho). Si no toca, conserva su comprobación.
PRIORITY_MAX_AGE = timedelta(hours=6)
HOT_DAYS = 2
HOT_AFTER = timedelta(minutes=60)   # un partido de fútbol base dura ~1 h: antes, no hay resultado que leer
# Cuánto se relee en cada pasada un prioritario caliente, desde HOT_AFTER tras el saque. Sin tope, un
# resultado de mesa sin acta posible o un aplazado que conserva su fecha leerían su grupo en todas las
# pasadas durante HOT_DAYS, unas 100-150 páginas del cupo diario.
HOT_FOR = timedelta(hours=12)
# Un partido sin hora (la federación aún no la ha puesto, o un resultado de mesa): el primer saque habitual
# de una mañana de fútbol base (9:00; la base de 2026-27 va de las 9:00 a las 20:00). Contar desde las 0:00
# lo calentaba de madrugada, cuando no se juega.
UNTIMED_KICKOFF = timedelta(hours=9)
LOCAL_ZONE = "Atlantic/Canary"      # la hora de los partidos de la base (date y time de matches)
# Rotación SIN ESTADO (plan_groups): el orden de cada pasada sale solo de su número (run_number), no
# de nada guardado en la base ni en data-health.json, que update.yml no sube en una pasada sin cambios
# publicados (y entonces la siguiente repetía los mismos grupos). Cada nivel se parte en ROTATION_PASSES
# turnos fijos de ceil(N/ROTATION_PASSES) grupos (turn_blocks) y la pasada `number` lee primero el
# turno number % ROTATION_PASSES de cada nivel: en ROTATION_PASSES pasadas seguidas (8 h a la cadencia
# base; 4 en una ventana de partidos) cada grupo tiene el suyo, sea cual sea N. Dentro del turno, el punto
# de partida cambia de una época (ROTATION_PASSES pasadas) a otra (spin): si el cupo de la federación no
# llega al turno entero (lo normal: ~3 grupos no prioritarios por pasada), lo que queda fuera no es siempre
# lo mismo.
ROTATION_PASSES = 4
GOLDEN = (5 ** 0.5 - 1) / 2      # el giro de spin: una fracción irracional, que no repite ciclo
# Un grupo cerrado se lee una vez cada CLOSED_PASSES pasadas (closed_turn: 24 h a la cadencia base), en una
# que salta dos puestos de una época de CLOSED_PASSES a otra.
CLOSED_PASSES = 12
# Las competiciones nuevas (check_competitions), el directorio de campos y las fichas de los equipos que
# no la tienen: una vez cada EXTRAS_PASSES pasadas (extras_turn, como closed_turn: 24 h a la cadencia
# base), tras los prioritarios que tocan, con como mucho EXTRAS_PAGES páginas de fichas; y al final de
# cualquier pasada que acabe sin frenar ni llegar al plazo.
EXTRAS_PASSES = 12
EXTRAS_PAGES = 8
# Las actas NUEVAS (sin intentar) de grupos que no se leen en la pasada (new_actas): las que el segundo freno
# dejó a medias en otra pasada (el último grupo de cada una), o de resultados que llegaron por otra vía. Tras
# los prioritarios que tocan y antes que el turno, como mucho estas: sin ellas esperaban a la lectura
# siguiente del grupo, días después. No las de los CATCHUP_SKIP primeros grupos no prioritarios de la pasada
# (los que se leen en ella, con su calendario: ~2-3 por pasada con el cupo), que las leen tras él.
CATCHUP_ACTAS = 6
CATCHUP_SKIP = 3
# Actas ya importadas sin original (actas_bot) que se releen al final de una pasada a la que aún le sirve
# la federación, dentro del cupo de MAX_ACTAS_PER_RUN (releer_originales): como mucho estas, para que la
# relectura no se lleve la pasada.
RELECTURA_POR_PASADA = 20
# Cuota de alevín (FIFLP_ALEVIN_MIN): su parte del turno, tras los prioritarios y los cerrados que tocan,
# es de al menos estos grupos (y nunca menos que ceil(N/4)), intercalada con el turno de prebenjamín y el
# de benjamín (interleave): ni el último nivel se queda sin leer aunque los otros llenen el plazo, ni ellos
# si lo llena alevín (delante de ellos, con el cupo de la federación, se los llevaría todos:
# test_bot_rotacion).
ALEVIN_MIN_GROUPS = 8
ACTA_URL = "/NFG_CmpPartido?cod_primaria=1000120&CodActa={code}"
GOLEADORES_URL = ("/NFG_CMP_Goleadores?cod_primaria=1000120&CodJornada="
                  "&codcompeticion={comp}&codtemporada={season}&codgrupo={group}")

clock = time.monotonic          # el reloj de los plazos (las pruebas ponen uno falso)


def fiflp_groups(conn, season_id, categories=None):
    """[(id, código, url)] de los grupos de la federación de la temporada: benjamín y prebenjamín por
    código y alevín al final (el orden de la pasada lo decide plan_groups). `categories` ('BENJAMIN',
    'ALEVIN'…): solo esas (update_groups le pasa las de su carril: FIFLP_CATS o, sin ella, las del
    principal); por defecto, todas."""
    rows = conn.execute(
        """SELECT g.id, g.code, g.url, upper(coalesce(c.name, '')) FROM groups g
           LEFT JOIN categories c ON c.id=g.category_id
           WHERE g.season_id=? AND g.url LIKE '%fiflp.com%'
           ORDER BY upper(coalesce(c.name, ''))='ALEVIN', g.code""",
        (season_id,)).fetchall()
    return [tuple(r[:3]) for r in rows if not categories or r[3] in categories]


def full_read_pending(conn):
    """Los grupos recién dados de alta (activate_season.insert_groups) cuya primera pasada aún no
    ha leído todas sus jornadas."""
    try:
        return {r[0] for r in conn.execute("SELECT group_id FROM fiflp_full_pending")}
    except Exception:            # una base sin la tabla: nada pendiente
        return set()


def _minutes_env(name, default_seconds, env=None):
    text = (os.environ if env is None else env).get(name, "").strip().replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        return default_seconds
    return value * 60 if value > 0 else default_seconds


def budget_seconds(env=None):
    """El plazo global de la federación en el bot (FIFLP_BUDGET_MIN minutos; 16 por defecto)."""
    return _minutes_env("FIFLP_BUDGET_MIN", DEADLINE_SECONDS, env)


def reserve_seconds(env=None):
    """El final del plazo en el que ya no empieza ningún grupo (FIFLP_RESERVE_MIN minutos; 2 por defecto)."""
    return _minutes_env("FIFLP_RESERVE_MIN", RESERVE_SECONDS, env)


def priority_max_age(env=None):
    """La frescura de los prioritarios (FIFLP_PRIORITY_MAX_H horas, con coma o punto; 6 por defecto):
    plan_groups. Lo que no se entiende o no es positivo, el de por defecto."""
    text = (os.environ if env is None else env).get("FIFLP_PRIORITY_MAX_H", "").strip().replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        return PRIORITY_MAX_AGE
    return timedelta(hours=value) if value > 0 else PRIORITY_MAX_AGE


# ── El orden de la pasada ────────────────────────────────────────────────────

def _fold(text):
    text = "".join(ch for ch in unicodedata.normalize("NFD", text or "") if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", text.lower()).strip()


def priority_teams(env=None):
    """Los equipos cuyos grupos van los primeros: FIFLP_PRIORITY_TEAMS (separados por comas; vacía,
    ninguno) o, si no está, el equipo inicial del portal (defaultTeam de src/config.js)."""
    env = os.environ if env is None else env
    if "FIFLP_PRIORITY_TEAMS" in env:
        return [t.strip() for t in env["FIFLP_PRIORITY_TEAMS"].split(",") if t.strip()]
    from portal_config import load_config
    name = (load_config().get("defaultTeam") or {}).get("name")
    return [name] if name else []


def pinned_groups():
    """El grupo del equipo inicial del portal: prioritario aunque aún no tenga equipos."""
    from portal_config import load_config
    group = (load_config().get("defaultTeam") or {}).get("groupId")
    return {group} if group else set()


def priority_keys(teams):
    """Las claves de club: «Las Mesas Hu.» → «las mesas hu»."""
    return [k for k in (_fold(t).rstrip(". ") for t in teams) if k]


def is_priority(name, keys):
    """¿Es del club de alguno de los equipos prioritarios? La clave, al principio de una palabra:
    «Las Mesas Hu.» incluye «Las Mesas Hu. B», «Las Mesas Huracán C» o «UD Las Mesas Huracán», y no
    «Atlético Bachicán Las Mesas», que es otro club."""
    folded = _fold(name)
    return any(re.search(r"(?:^|\s)" + re.escape(k), folded) for k in keys)


# Niveles: prebenjamín, benjamín (y lo que no sea de otro nivel), alevín (categoría ALEVIN, códigos AL…) e
# infantil, cadete y juvenil (parte E1: las lee su carril, carril-mayores.yml).
LEVELS = {"PREBENJAMIN": 1, "ALEVIN": 3, "INFANTIL": 4, "CADETE": 5, "JUVENIL": 6}
# El orden de los tramos de plan_groups: el puesto k de un nivel en esta tupla es su lista k de interleave, y
# con él su fase (pass_phase(número, k)). Los tres primeros son los de siempre, en su orden (alevín,
# prebenjamín, benjamín): así las fases de cada nivel de hoy no cambian y el bot de siempre lee en el mismo
# orden que antes de que hubiera más niveles (test_bot_rotacion.test_plan_principal_igual_que_antes); los
# nuevos van detrás. Cada carril tiene sus niveles (el principal, los 1-3; el de mayores, los 4-6: update_groups
# le pasa solo los grupos de sus categorías), así que en una pasada los del otro carril son listas vacías, que
# interleave no cuenta: ni se intercalan con los de hoy ni les quitan sitio.
LEVEL_ORDER = (3, 1, 2, 4, 5, 6)
Plan = namedtuple("Plan", "order resting priority number fresh hot timed")


def _level(category, code):
    return 3 if code.upper().startswith("AL") else LEVELS.get((category or "").upper(), 2)


def _natural(code):
    """FF2 antes que FF10."""
    return [(1, int(p)) if p.isdigit() else (0, p) for p in re.findall(r"\d+|\D+", code)]


def run_number(env=None, now=None):
    """El número de esta pasada del bot, del que sale su orden (plan_groups): GITHUB_RUN_NUMBER, que
    GitHub sube en cada ejecución de update.yml, haga commit o no (por eso el reloj es otro workflow,
    reloj.yml, y no un job de update.yml que mire cada 15 min si toca); fuera de GitHub (a mano, en las
    pruebas), la franja de 2 h de la hora UTC (PASS_EVERY, la cadencia base). Nada guardado: un turno en
    la base (o en data-health.json) se perdía en las pasadas sin cambios publicados, que update.yml no sube, y la
    siguiente repetía los mismos grupos. El número puede saltarse uno (una ejecución pendiente que la
    concurrency cancela al llegar otra la gasta sin pasar por el bot) o repetirse (relanzar una
    ejecución fallida cambia run_attempt, no el número): plan_groups lleva un margen para lo primero,
    y lo segundo repite el orden de una pasada que no llegó a hacerse. Una pasada que cae en un runner que la
    federación no sirve se relanza (desde el 26/11/2026: update.yml, «Relanzar si el runner fue rechazado», hasta 3
    seguidas) con un número nuevo: la rechazada ya gastaba el suyo sin leer su turno, y la relanzada lee el
    siguiente en vez de esperar a la pasada de 2 h después. La franja horaria no sirve de
    número: las pasadas no caen en franjas fijas (cada 1 o 2 h según la ventana de partidos, con los
    retrasos de GitHub) y las tandas y las ejecuciones a mano caen en la franja de otra pasada."""
    env = os.environ if env is None else env
    try:
        return int(env["GITHUB_RUN_NUMBER"])
    except (KeyError, ValueError):
        return int((now or datetime.now(timezone.utc)).timestamp()) // int(PASS_EVERY.total_seconds())


def turn_size(items, passes=None):
    """Cuántos grupos de un nivel forman su turno: ceil(N/passes) (por defecto, ROTATION_PASSES)."""
    return -(-len(items) // (passes or ROTATION_PASSES))


def turn_blocks(items, passes=None):
    """Los `passes` turnos fijos de un nivel (`items`, en su orden fijo; por defecto ROTATION_PASSES):
    bloques seguidos de turn_size grupos (el último, más corto o vacío). Siempre `passes` turnos, sea cual
    sea N: con 3 grupos son tres de uno y uno vacío, no un ciclo de tres pasadas que una ejecución saltada
    cada tres dejaría sin el turno de alguno."""
    passes = passes or ROTATION_PASSES
    size = turn_size(items, passes)
    return [items[j * size:(j + 1) * size] for j in range(passes)]


def spin(items, epoch):
    """`items` empezando en floor(frac(epoch·GOLDEN)·N): de una época a la siguiente el inicio avanza
    ~0,62·N puestos, así que si el plazo solo deja leer el principio de un turno, lo que queda fuera
    cambia de una época a otra: con hasta un tercio fuera, ningún grupo se queda fuera dos épocas
    seguidas (test_bot_plazo comprueba N hasta 39 en 5.000 épocas)."""
    if not items:
        return []
    k = int((epoch * GOLDEN) % 1 * len(items))
    return items[k:] + items[:k]


def rotate(items, number, passes=None):
    """Todo el nivel en el orden de la pasada `number`: su turno (turn_blocks[number % passes]) y
    después los de las pasadas siguientes, cada uno girado según su época (spin, (number + i) //
    passes). Los primeros (los de su bloque) son el turno: en `passes` pasadas seguidas, cada grupo
    una vez."""
    passes = passes or ROTATION_PASSES
    blocks = turn_blocks(items, passes)
    return [g for t in range(number, number + passes) for g in spin(blocks[t % passes], t // passes)]


def interleave(lists, phase=0.0):
    """Las listas intercaladas en proporción a su largo (el i-ésimo de la lista k, de n, va en
    (i + fase_k)/n; a la par, en el orden de las listas): si el plazo corta, corta a todas por igual.
    `phase`: la misma fase para todas (un número) o la de cada una (una lista). Con fase 0, el primero de
    cada una entra antes que el segundo de ninguna. plan_groups da a cada lista y a cada pasada otra fase
    (pass_phase): con el cupo de la federación (~2 grupos por pasada además de los prioritarios), la fase 0
    daba siempre el primer puesto a cada nivel, y los 3 grupos de prebenjamín se leían cada 12 h y los 43 de
    benjamín, una vez en la semana (test_bot_pasada_corta); con la de cada lista y pasada, cada nivel lee en
    proporción a sus grupos, también uno pequeño (en las pasadas en que su puesto cae antes del corte)."""
    phases = phase if isinstance(phase, (list, tuple)) else [phase] * len(lists)
    keyed = [((i + phases[k]) / len(items), k, i) for k, items in enumerate(lists) for i in range(len(items))]
    return [lists[k][i] for _, k, i in sorted(keyed)]


def pass_phase(number, k=0):
    """La fase de interleave de la lista `k` (el nivel) en la pasada `number`: frac(época·GOLDEN + (turno +
    ROTATION_PASSES·k)·GOLDEN²). Cada turno de cada nivel se lee una vez por época, así que las fases de
    sus pasadas se reparten sin repetir ciclo (frac(época·GOLDEN), la de spin), y la constante de cada
    turno y nivel hace que no tengan suerte (una fase baja) todos a la vez: con la misma fase para todos,
    los tres turnos de prebenjamín la tenían en las mismas épocas y en una semana no se leía ninguno."""
    return (number // ROTATION_PASSES * GOLDEN + (number % ROTATION_PASSES + ROTATION_PASSES * k) * GOLDEN ** 2) % 1


def daily_turn(key, number, passes):
    """¿Le toca a `key` en la pasada `number`? Una vez en cada época de `passes` pasadas, sin estado: en la
    pasada (crc32(key) + 2·época) % passes de su época. Repartidos entre las pasadas por la clave; y como la
    suya salta dos puestos de una época a otra, una pasada que se pierde cada día a la misma hora le quita
    como mucho una de cada dos."""
    return (zlib.crc32(key.encode()) + 2 * (number // passes)) % passes == number % passes


def closed_turn(code, number, passes=None):
    """¿Le toca a este grupo cerrado? Una vez en cada época de `passes` pasadas (CLOSED_PASSES: 24 h a la
    cadencia base, menos los días con ventana de partidos), en una que salta dos puestos de una época a otra
    (daily_turn): una pasada que se pierde cada día a la misma hora le quita como mucho una de cada dos (con
    un turno fijo, los de esa hora no se leerían nunca)."""
    return daily_turn(code, number, passes or CLOSED_PASSES)


def extras_turn(number, passes=None):
    """¿Toca en esta pasada leer las competiciones nuevas, el directorio de campos y las fichas de los
    equipos que no la tienen? Una vez cada EXTRAS_PASSES pasadas, al día (daily_turn): run_passes."""
    return daily_turn("competiciones y directorio", number, passes or EXTRAS_PASSES)


def alevin_quota(groups, env=None, turn=None):
    """Cuántos grupos alevín van en el turno (intercalados con el de prebenjamín y el de benjamín):
    FIFLP_ALEVIN_MIN (8 por defecto), nunca menos que su turno (`turn`; por defecto,
    ceil(N/ROTATION_PASSES)) ni más de los que hay."""
    text = (os.environ if env is None else env).get("FIFLP_ALEVIN_MIN", "").strip()
    wanted = int(text) if text.isdigit() else ALEVIN_MIN_GROUPS
    return min(len(groups), max(wanted, turn_size(groups) if turn is None else turn))


def is_closed(conn, group_id, today):
    """¿Todo jugado y la última jornada hace más de CLOSED_DAYS días? (Las jornadas de ese grupo ya
    no entran en rounds_to_refresh: solo se leerían la clasificación y el calendario.)"""
    n, missing, last = conn.execute(
        """SELECT count(*), sum(home_score IS NULL OR away_score IS NULL), max(date)
           FROM matches WHERE group_id=?""", (group_id,)).fetchone()
    return bool(n) and not missing and bool(last) and last < (today - timedelta(days=CLOSED_DAYS)).isoformat()


def _aware(moment):
    """Un instante con zona (sin zona: UTC)."""
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def local_time(moment):
    """La hora de Canarias (LOCAL_ZONE, la de los partidos de la base) de un instante, sin zona. Sin la base
    de zonas del sistema, la de UTC (una hora antes en verano: un partido «caliente» una hora antes)."""
    try:
        from zoneinfo import ZoneInfo
        return _aware(moment).astimezone(ZoneInfo(LOCAL_ZONE)).replace(tzinfo=None)
    except Exception:
        return _aware(moment).astimezone(timezone.utc).replace(tzinfo=None)


def checked_at(check):
    """La hora (con zona) de una comprobación publicada de data-health.json, o None si no la hay."""
    try:
        return _aware(datetime.fromisoformat(str((check or {}).get("checkedAt"))))
    except ValueError:
        return None


def checked_ok(check):
    return isinstance(check, dict) and check.get("status") == "ok"


def stale(check, now, max_age=PRIORITY_MAX_AGE, slot=False):
    """¿Toca leer un prioritario aunque no esté caliente? En su pasada (`slot`, priority_slot: una de cada
    max_age/PASS_EVERY, 3 con 6 h y una cada 2 h); si su última comprobación correcta (data-health.json)
    no está o no es correcta; o si en la pasada siguiente (PASS_EVERY después: la cadencia base; en una
    ventana de partidos llega antes, y así lee antes, nunca después) ya pasaría de `max_age` con PASS_SLACK de
    margen (su pasada se perdió, no llegó a él o las pasadas van más espaciadas). Así, con una pasada cada
    2 h, entre dos lecturas no pasan más de `max_age` (si no se retrasan ni se pierden), y los
    prioritarios se reparten entre las pasadas: con «más de 6 h en la pasada siguiente» y nada más, todos
    tocaban a la vez (~35 páginas para un cupo de ~30) y alguno pasaba a la siguiente, a las 8 h
    (test_bot_pasada_corta)."""
    at = checked_at(check) if checked_ok(check) else None
    return at is None or slot or _aware(now) - at + PASS_EVERY > max_age + PASS_SLACK


def priority_slot(index, number, max_age=PRIORITY_MAX_AGE):
    """¿Es la pasada `number` la del prioritario `index` (su puesto entre los prioritarios abiertos, por
    nivel y código)? Una de cada max_age/PASS_EVERY pasadas (3: 6 h a la cadencia base; ~3 h en una ventana
    de partidos, con una pasada cada hora), repartidos por su puesto."""
    period = max(1, round(max_age / PASS_EVERY))
    return index % period == number % period


def hot_reason(conn, group_id, keys, now, check=None):
    """¿Está caliente un grupo prioritario? Un partido de sus equipos prioritarios (is_priority) de los
    últimos HOT_DAYS días (hora de Canarias: local_time), empezado hace más de HOT_AFTER (sin hora, desde las
    9:00 de su día: UNTIMED_KICKOFF), y en la base: sin resultado («resultado»), o con él y con su acta por
    leer: con código (fiflp_acta), sin importar y aún sin intentar («acta»: el bot la lee tras el
    calendario; la que ya falló se reintenta en las pasadas por edad, que dan tiempo a la federación a
    rellenarla). Como pending_actas: un resultado sin código de acta (uno de mesa, 3-0 a un retirado) no
    tiene acta que leer, nunca (si no, calentaría su grupo ~3 días). Y no si la última
    comprobación correcta del grupo (`check`, la de data-health.json) es de más de HOT_AFTER + HOT_FOR
    después del saque: se leyó pasado ese rato y seguía sin ello (un aplazado que conserva su fecha, un
    resultado o un acta que la federación da al día siguiente): al ritmo de PRIORITY_MAX_AGE. Solo la base y
    la comprobación publicada: ni estado nuevo ni páginas. El motivo, o None."""
    local = local_time(now)
    seen = checked_at(check) if checked_ok(check) else None
    seen = local_time(seen) if seen else None
    rows = conn.execute(
        """SELECT m.date, m.time, m.home_score, m.away_score, m.fiflp_acta, m.cod_acta, m.acta_recheck,
                  m.acta_tries, h.name, a.name
           FROM matches m JOIN teams h ON h.id=m.home_team_id JOIN teams a ON a.id=m.away_team_id
           WHERE m.group_id=? AND m.date >= ? AND m.date <= ? ORDER BY m.date, m.time""",
        (group_id, (local.date() - timedelta(days=HOT_DAYS)).isoformat(), local.date().isoformat())).fetchall()
    for day, hour, hs, as_, acta, cod, recheck, tries, home, away in rows:
        if not (is_priority(home, keys) or is_priority(away, keys)):
            continue
        try:
            kickoff = datetime.fromisoformat(day[:10])
        except ValueError:
            continue
        hm = re.match(r"\s*(\d{1,2}):(\d{2})", hour or "")
        kickoff += timedelta(hours=int(hm.group(1)), minutes=int(hm.group(2))) if hm else UNTIMED_KICKOFF
        if kickoff + HOT_AFTER > local or (seen is not None and seen >= kickoff + HOT_AFTER + HOT_FOR):
            continue
        if hs is None or as_ is None:
            return "resultado"
        if acta is not None and not tries and (cod is None or recheck or cod != acta):
            return "acta"
    return None


def plan_groups(conn, groups, checks, today, number, priority=None, pinned=None, env=None, now=None):
    """El orden de la pasada `number` (run_number), a la hora `now` (UTC). Plan(order, resting, priority,
    number, fresh, hot, timed):
    - order: los grupos que tocan, por este orden:
        1. los de los equipos prioritarios (priority_teams, pinned_groups) a los que les toca: los
           calientes (hot_reason: un partido suyo recién jugado sin resultado o con su acta por leer,
           durante HOT_FOR) y los que en la pasada siguiente pasarían de PRIORITY_MAX_AGE desde su última
           comprobación correcta, o no la tienen (stale; checks: las entradas publicadas de
           data-health.json, cuya hora se publica siempre para ellos: source_health.record). Los calientes
           primero y, dentro, la comprobación más vieja primero: si el cupo no da para todos, el que se
           queda fuera va el primero en la siguiente. Un cerrado prioritario va aquí en su turno de cerrado
           (como cualquier cerrado);
        2. los cerrados a los que les toca (closed_turn: una vez al día), los que fallaron y los nunca
           comprobados (checks);
        3. el turno de cada nivel (rotate, turn_blocks): la cuota de alevín (alevin_quota, ≥ su
           turno), el de prebenjamín y el de benjamín (en el carril de mayores, el de infantil, el de cadete y
           el de juvenil: LEVEL_ORDER), intercalados (interleave: si el plazo o el cupo de la
           federación lo cortan, cortan a todos los niveles por igual), y dentro de cada turno, primero los
           que fallaron o no se han comprobado nunca (los «error» que dejó un freno: se limpian al
           releerlos). Con el cupo (~3 grupos por pasada además de los prioritarios que tocan) cada nivel
           lee el principio de su turno, y cada época otro (spin);
        4. el turno siguiente de cada nivel, intercalados (interleave): el margen para una pasada
           perdida (un número que se salta, o una que cae cada día a la misma hora: la anterior lee
           lo que puede de su turno, cada época una parte distinta) o lenta;
        5. con lo que quede, el resto, intercalado igual.
      Lo que no cabe en el plazo queda para otra pasada. La rotación (3-5) no depende de lo que haya
      hecho la pasada anterior: solo de `number`, de la base y del estado publicado; los prioritarios, de
      la base y de la hora publicada de su última comprobación;
    - resting: los que descansan esta pasada (conservan su comprobación: source_health.carry): los
      cerrados (is_closed) comprobados bien, sin actas pendientes y fuera de su turno, y los prioritarios
      a los que no les toca (fresh);
    - priority: los códigos de los grupos de 1;
    - fresh: los prioritarios abiertos a los que no les toca (al día);
    - hot: {código: motivo} de los calientes;
    - timed: los prioritarios abiertos de 1, cuya hora de comprobación se publica siempre (sin ella la
      pasada siguiente no sabría cuándo se leyeron: update.yml no sube data-health.json si no cambia nada
      que se vea)."""
    if not groups:
        return Plan([], [], set(), number, [], {}, set())
    now = _aware(now or datetime.now(timezone.utc))
    keys = priority_keys(priority_teams() if priority is None else priority)
    pinned = pinned_groups() if pinned is None else set(pinned)
    max_age = priority_max_age(env)
    ids = [g[0] for g in groups]
    marks = ",".join("?" * len(ids))
    categories = dict(conn.execute(
        f"SELECT g.id, c.name FROM groups g JOIN categories c ON c.id=g.category_id WHERE g.id IN ({marks})", ids))
    teams = {}
    for gid, name in conn.execute(
            f"""SELECT s.group_id, t.name FROM standings s JOIN teams t ON t.id=s.team_id WHERE s.group_id IN ({marks})
                UNION SELECT m.group_id, t.name FROM matches m JOIN teams t ON t.id IN (m.home_team_id, m.away_team_id)
                WHERE m.group_id IN ({marks})""", ids + ids):
        teams.setdefault(gid, []).append(name)
    level = lambda g: _level(categories.get(g[0]), g[1])
    mine, due, resting, fresh, levels, hot, timed = [], [], [], [], {n: [] for n in LEVEL_ORDER}, {}, set()
    opened = 0                          # el puesto de cada prioritario abierto (priority_slot)
    for group in sorted(groups, key=lambda g: (level(g), _natural(g[1]))):
        gid, code, _ = group
        closed = is_closed(conn, gid, today)
        if closed and checked_ok(checks.get(code)) and not closed_turn(code, number) and not pending_actas(conn, gid):
            resting.append(group)
        elif code in pinned or any(is_priority(t, keys) for t in teams.get(gid, [])):
            why = None if closed else hot_reason(conn, gid, keys, now, checks.get(code))
            if why:
                hot[code] = why
            slot = not closed and priority_slot(opened, number, max_age)
            opened += not closed
            if closed or why or stale(checks.get(code), now, max_age, slot):
                mine.append(group)
                if not closed:
                    timed.add(code)
            else:
                fresh.append(group)
                resting.append(group)
        elif closed:
            due.append(group)
        else:
            levels[level(group)].append(group)
    # Los calientes primero; dentro, la comprobación más vieja primero (sin ella, la primera). A la par, por
    # nivel y código.
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    mine.sort(key=lambda g: (g[1] not in hot, (checked_at(checks.get(g[1])) if checked_ok(checks.get(g[1]))
                                               else None) or oldest))
    # Alevín, prebenjamín y benjamín (y, en el carril de mayores, infantil, cadete y juvenil): todo el nivel
    # desde su turno (rotate), cuántos van en el 3 (su turno; de alevín, su cuota) y hasta dónde llega el 4
    # (el turno siguiente). Los tramos, intercalados (en el orden de LEVEL_ORDER): con la cuota de alevín
    # delante, el cupo de la federación no pasaba de ella. En el turno, los que fallaron o no se han
    # comprobado nunca, delante.
    lots = []
    for n in LEVEL_ORDER:
        sizes = [len(b) for b in turn_blocks(levels[n], ROTATION_PASSES)]
        own = sizes[number % ROTATION_PASSES]
        head = alevin_quota(levels[n], env, own) if n == 3 else own
        upto = max(head, own + sizes[(number + 1) % ROTATION_PASSES])
        items = rotate(levels[n], number, ROTATION_PASSES)
        items = sorted(items[:head], key=lambda g: checked_ok(checks.get(g[1]))) + items[head:]
        lots.append((items, head, upto))
    phase = [pass_phase(number, k) for k in range(len(lots))]
    turn = interleave([items[:head] for items, head, _ in lots], phase)
    margin = interleave([items[head:upto] for items, head, upto in lots], phase)
    rest = interleave([items[upto:] for items, _, upto in lots], phase)
    return Plan(mine + due + turn + margin + rest, resting, {c for _, c, _ in mine}, number, fresh, hot, timed)


# ── Competiciones nuevas en la federación ─────────────────────────────────────

# El desplegable de competiciones de la temporada (el mismo JS que discover_fiflp_comps.py), en CATALOG_URL
# (de fiflp_carga: con esa página, Federacion prueba si la federación sirve cuando aún no ha cargado ninguna).
COMPETITIONS_JS = """() => {
    const sel = document.querySelector('select[name="competicion"]');
    if (!sel) return [];
    return Array.from(sel.options).filter(o => o.value && o.value !== '0')
        .map(o => ({id: o.value, name: o.text.trim()}));
}"""
# Competiciones de las categorías que el bot activa que no se van a añadir ({id: motivo}): dejan de salir en
# newCompetitions (Datos y fuentes) y activar_auto no las intenta.
IGNORED_COMPETITIONS = {
    # Sin convenio de código, a propósito (scripts/convenio.py): el nombre no dice la isla (hay cadete insular en
    # las tres) y un desempate no es un tipo de competición conocido. Sin esto, desde que cadete sea activable
    # (paso D4 del director) quedaría siempre en activation.failed: activar.yml la volvería a intentar cada 24 h y
    # la portada enseñaría para siempre el aviso de «competiciones aún no cargadas». Mientras cadete no es
    # activable, no cambia nada (new_competitions ya no la apunta).
    "55133947": "ELIMINATORIA DESEMPATE CADETE INSULAR (2026-27): sin convenio de código",
}


def _season_urls(conn, season_id):
    return [u for (u,) in conn.execute(
        "SELECT url FROM groups WHERE season_id=? AND url LIKE '%fiflp.com%'", (season_id,))]


def season_competitions(conn, season_id):
    """Los CodCompeticion de los grupos de la temporada."""
    return {m.group(1) for u in _season_urls(conn, season_id) for m in [re.search(r"CodCompeticion=(\d+)", u)] if m}


def season_code(conn, season_id):
    """El CodTemporada de la federación de la temporada (el de sus grupos), o None."""
    codes = [m.group(1) for u in _season_urls(conn, season_id) for m in [re.search(r"CodTemporada=(\d+)", u)] if m]
    return max(set(codes), key=codes.count) if codes else None


def new_competitions(options, known, previous=(), today=None, ignored=None):
    """[{id, name, firstSeen}] de las opciones del desplegable ([{id, name}]) de las categorías que el bot
    activa solo (categorias.activable: las de ACTIVABLES) que no están en `known` ni en `ignored`;
    firstSeen, el de `previous` si ya se había visto (así el informe no cambia de una pasada a otra).
    Conocer una categoría (category_of) no basta: activar_auto activa todo lo que se apunta aquí, y una
    categoría se activa solo cuando lo decide el director (decisión 1 de la parte E)."""
    ignored = IGNORED_COMPETITIONS if ignored is None else ignored
    seen = {str(c.get("id")): c.get("firstSeen") for c in previous or [] if isinstance(c, dict)}
    out, ids = [], set()
    for c in options or []:
        if not isinstance(c, dict):
            continue
        cid, name = str(c.get("id") or "").strip(), re.sub(r"\s+", " ", str(c.get("name") or "")).strip()
        if (not cid.isdigit() or not name or cid in ids or cid in known or cid in ignored
                or not categorias.activable(name)):
            continue
        ids.add(cid)
        out.append({"id": cid, "name": name, "firstSeen": seen.get(cid) or (today or date.today()).isoformat()})
    return out


def check_competitions(page, F, conn, season_id, today, log=print):
    """Lee el desplegable de competiciones de la temporada en curso y apunta en data-health.json las
    nuevas (newCompetitions, que enseña «Datos y fuentes»; sin aviso fuera de la web). Si la página no
    carga o sale vacía, se queda lo que había. Devuelve las nuevas, o None si no leyó."""
    season = season_code(conn, season_id)
    if not season:
        return None
    if not F.goto(page, F.BASE + CATALOG_URL.format(season=season)):
        log("  ! competiciones: la federación no sirvió su desplegable")
        return None
    options = page.evaluate(COMPETITIONS_JS) or []
    F.delay()
    if not options:
        return None
    fresh = new_competitions(options, season_competitions(conn, season_id), source_health.new_competitions(), today)
    source_health.set_new_competitions(fresh)
    if fresh:
        log("\n  Competiciones nuevas en la federación: " + "; ".join(f"{c['name']} ({c['id']})" for c in fresh))
    return fresh


# ── Grupos nuevos de las competiciones que la web ya sigue ──

# El desplegable de grupos de la competición (el mismo JS que fetch_fiflp_2425.scrape_competition), en el
# calendario de cada grupo que el bot ya carga: un «Grupo 25» añadido o una fase nueva publicada como grupos
# de la misma competición no los ve check_competitions (la competición ya se sigue).
GRUPOS_JS = """() => {
    const sel = document.querySelector('select[name="grupo"]');
    return sel ? Array.from(sel.options).filter(o => o.value && o.value !== '0')
                   .map(o => ({value: o.value, text: o.text.trim()})) : [];
}"""


def group_select(page, comp, selects):
    """DIAGNÓSTICO sin peticiones: los grupos que lista el desplegable de grupos del calendario ya cargado
    (GRUPOS_JS), acumulados en `selects` ({"seen": calendarios con desplegable, "of": calendarios mirados,
    "groups": {CodCompeticion: {CodGrupo: nombre}}}). Si esa página de la federación lo trae no se sabe
    (no hay ninguna guardada): seen lo dirá tras la primera pasada real. Nunca falla: es solo lo visto."""
    selects["of"] = selects.get("of", 0) + 1
    try:
        options = page.evaluate(GRUPOS_JS)
    except Exception:
        return
    names = {}
    for o in options if isinstance(options, list) else []:
        if not isinstance(o, dict):
            continue
        gid, name = str(o.get("value") or "").strip(), re.sub(r"\s+", " ", str(o.get("text") or "")).strip()
        if gid.isdigit() and gid != "0" and name:
            names[gid] = name
    if names:
        selects["seen"] = selects.get("seen", 0) + 1
        selects.setdefault("groups", {}).setdefault(str(comp), {}).update(names)


def season_groups(conn, season_id):
    """Los (CodCompeticion, CodGrupo) de los grupos de la temporada (sus URL)."""
    return {ids for u in _season_urls(conn, season_id) for ids in [fiflp_ids(u)] if ids}


def competition_names(conn, season_id):
    """{CodCompeticion: nombre} de las competiciones de la temporada, con el nombre de la web: el full_name
    de su primer grupo sin « - GRUPO …» (o su fase, o su nombre)."""
    out = {}
    for url, full, phase, name in conn.execute(
            "SELECT url, full_name, phase, name FROM groups WHERE season_id=? AND url LIKE '%fiflp.com%' "
            "ORDER BY id", (season_id,)):
        ids = fiflp_ids(url)
        label = re.sub(r"(?i)\s+-\s+grupo\b.*$", "", (full or "").strip()).strip() or (phase or "").strip() \
            or (name or "").strip()
        if ids and label and ids[0] not in out:
            out[ids[0]] = label
    return out


def new_groups(seen, known, previous=(), today=None, names=None):
    """[{competition, competitionName, id, name, firstSeen}], ordenados por competición y grupo: los de los
    desplegables leídos (`seen`: {CodCompeticion: {CodGrupo: nombre}}, group_select) de las competiciones
    de `known` (los (CodCompeticion, CodGrupo) de la temporada) que la temporada no tiene. firstSeen y,
    sin `names` ({CodCompeticion: nombre}), competitionName, los de `previous` (así el informe no cambia de
    una pasada a otra). Los de `previous` de una competición cuyo desplegable no se leyó siguen; los de una
    que se leyó y ya no los trae, y los ya activados (en `known`), fuera."""
    day = (today or date.today()).isoformat()
    names = names or {}
    comps = {c for c, _ in known}
    before = {}
    for g in previous or []:
        if isinstance(g, dict) and str(g.get("competition") or "").isdigit() and str(g.get("id") or "").isdigit():
            before[(str(g["competition"]), str(g["id"]))] = g
    read = {str(c) for c, options in (seen or {}).items() if isinstance(options, dict) and options}
    out = {}
    for comp, options in (seen or {}).items():
        comp = str(comp)
        if comp not in comps or not isinstance(options, dict):
            continue
        for gid, name in options.items():
            gid, name = str(gid).strip(), re.sub(r"\s+", " ", str(name or "")).strip()
            if not gid.isdigit() or not name or (comp, gid) in known:
                continue
            old = before.get((comp, gid)) or {}
            out[(comp, gid)] = {"competition": comp, "competitionName": names.get(comp) or old.get("competitionName")
                                or comp, "id": gid, "name": name, "firstSeen": old.get("firstSeen") or day}
    for key, old in before.items():
        if key[0] in read or key in known or key[0] not in comps or key in out:
            continue
        out[key] = {**old, **({"competitionName": names[key[0]]} if names.get(key[0]) else {})}
    return [out[k] for k in sorted(out, key=lambda k: (int(k[0]), int(k[1])))]


def option_round(text):
    """'3 - 17-10-2026' (así lo escribe FIFLP; también con barras) ->
    ('Jornada 3', date(2026, 10, 17)); sin fecha, None. La jornada única de una copa, sin « - »
    ('14-11-2026 ( Única )'): la etiqueta de siempre, con la primera fecha del texto (sin fecha, el día de
    sus partidos no se releería)."""
    num, _, day = (text or "").partition(" - ")
    date_re = r"(\d{2})[-/](\d{2})[-/](\d{4})"
    m = re.fullmatch(date_re, day.strip()) or re.search(date_re, text or "")
    when = date(int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None
    return f"Jornada {num.strip()}", when


def stored_rounds(conn, group_id):
    """{jornada: (fecha ISO del primer partido sin resultado, o '' si no falta ninguno con fecha;
    ¿falta algún resultado?)}. La del primero SIN resultado, no la más temprana: un partido adelantado
    y ya jugado no hace leer antes de tiempo su jornada (rounds_to_refresh)."""
    out = {}
    for jornada, day, pending in conn.execute(
            """SELECT jornada, min(CASE WHEN home_score IS NULL OR away_score IS NULL THEN date END),
                      max(home_score IS NULL OR away_score IS NULL)
               FROM matches WHERE group_id=? GROUP BY jornada""", (group_id,)):
        out[jornada] = (day or "", bool(pending))
    return out


def _waiting(day, today):
    """¿Es `day` (una fecha, o ISO) de hace menos de PENDING_DAYS, y ya pasada?"""
    if isinstance(day, str):
        try:
            day = date.fromisoformat(day[:10])
        except ValueError:
            return False
    return day is not None and today - timedelta(days=PENDING_DAYS) <= day < today


def rounds_to_refresh(options, stored, today, full=False):
    """Qué jornadas (las opciones del desplegable de FIFLP) hay que volver a leer: las de la ventana
    (BACK_DAYS atrás y AHEAD_DAYS adelante: la última jugada y la próxima), las que la base no tiene y
    las que tienen un resultado pendiente desde hace menos de PENDING_DAYS (aplazados): por la fecha del
    desplegable o por la guardada (stored_rounds: la del primer partido sin resultado). Lo segundo es una
    jornada entera que la federación pasa a más adelante (fuera de AHEAD_DAYS): la base la tiene en su
    fecha vieja, ya pasada y sin resultados, hasta que se lee una vez y toma la nueva. Con `full` (la
    primera pasada sobre un grupo recién activado: full_read_pending), también todas las ya
    jugadas, por viejas que sean: así se guarda el código de sus actas."""
    picked = []
    for opt in options:
        label, when = option_round(opt.get("text"))
        recent = when is not None and today - timedelta(days=BACK_DAYS) <= when <= today + timedelta(days=AHEAD_DAYS)
        if full and (when is None or when <= today + timedelta(days=AHEAD_DAYS)):
            recent = True
        new = label not in stored
        day, pending = stored.get(label, ("", False))
        overdue = pending and (_waiting(when, today) or _waiting(day, today))
        if recent or new or overdue:
            picked.append(opt)
    return picked


def group_team_names(conn, group_id):
    """Los nombres de la base de los equipos de un grupo, contra los que se traducen los de la
    federación: los de su clasificación y, detrás, los que solo salen en sus partidos (un retirado que la
    federación ya no lista, como en AL11, AL20 y AL32 de 2026-27). Sin estos, el retirado del calendario
    no casaba con nadie, entraba con el nombre de la federación y sus partidos se duplicaban."""
    names = [r[1] for r in stored_standings(conn, group_id)]
    seen = set(names)
    for (name,) in conn.execute(
            """SELECT t.name FROM matches m JOIN teams t ON t.id IN (m.home_team_id, m.away_team_id)
               WHERE m.group_id=? GROUP BY t.id ORDER BY min(m.id), t.name""", (group_id,)):
        if name not in seen:
            names.append(name)
            seen.add(name)
    return names


# Lo que cuelga del acta de un partido (con cod_acta) y lo que lo enlaza con la app de futbolaspalmas:
# al juntar dos partidos gemelos, pasa al que se queda si él no lo tiene. match_staff es una vista de
# match_staff_all desde migrate_compactar: _tables (solo tablas) la salta y sus filas van con match_staff_all.
ACTA_CHILDREN = ("goals", "appearances", "match_events", "match_staff", "match_staff_all")
OTHER_CHILDREN = ("fp_matches",)
# Lo que un partido gemelo puede traer y el que se queda no tiene.
TWIN_FIELDS = ("date", "time", "venue", "venue_code", "fiflp_acta")


def _tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _twin_pairs(conn, group_id):
    """[(gemelo, equipo que se queda, {partido del gemelo: el repetido})] de un grupo. Gemelo: un equipo
    fuera de su clasificación con TODOS sus partidos repetidos por otro equipo de nombre parecido
    (team_score) y más antiguo en el grupo (su primer partido es anterior): la misma jornada, el mismo
    rival y el mismo lado (local o visitante). Nadie juega dos veces contra el mismo rival en una
    jornada, así que es el mismo equipo entrado dos veces, con el nombre de la federación y con el de la
    base ('FOMENTO, ATLÉTICO "A"' y Atlético Fomento en PG2 de 2026-27)."""
    listed = {r[0] for r in conn.execute("SELECT team_id FROM standings WHERE group_id=?", (group_id,))}
    fixtures, first = {}, {}
    for mid, jornada, home, away in conn.execute(
            "SELECT id, jornada, home_team_id, away_team_id FROM matches WHERE group_id=?", (group_id,)):
        fixtures.setdefault(home, {})[(jornada, "local", away)] = mid
        fixtures.setdefault(away, {})[(jornada, "visitante", home)] = mid
        for team in (home, away):
            first[team] = min(first.get(team, mid), mid)
    if len(fixtures) < 2:
        return []
    marks = ",".join("?" * len(fixtures))
    names = dict(conn.execute(f"SELECT id, name FROM teams WHERE id IN ({marks})", tuple(fixtures)))
    pairs, gone = [], set()
    for twin in sorted(fixtures, key=lambda t: -first[t]):
        if twin in listed or twin in gone:
            continue
        for keep in sorted(fixtures, key=lambda t: first[t]):
            if keep == twin or keep in gone or first[keep] >= first[twin]:
                continue
            if (all(key in fixtures[keep] for key in fixtures[twin])
                    and team_score(team_key(names[twin]), team_key(names[keep])) >= MIN_TEAM_SCORE):
                pairs.append((twin, keep, {fixtures[twin][k]: fixtures[keep][k] for k in fixtures[twin]}))
                gone.add(twin)
                break
    return pairs


def merge_twin_teams(conn, group_id, log=print):
    """Junta en su equipo los gemelos de un grupo (_twin_pairs): de cada partido repetido se queda el del
    equipo bueno, con lo que el gemelo traía y a él le faltaba (marcador, fecha, hora, campo, código del
    acta y lo que cuelga del acta), y el equipo gemelo se borra si ya no sale en ningún sitio. Idempotente:
    el bot lo pasa a todos los grupos de la federación al empezar (update_groups) y a cada grupo antes de
    escribirlo (update_group). Un grupo que no se puede juntar (un choque de UNIQUE) se deja como estaba y
    se avisa: nunca para la pasada. Devuelve cuántos equipos juntó."""
    from import_fiflp_grupos import _referenced
    pairs = _twin_pairs(conn, group_id)
    if not pairs:
        return 0
    tables = _tables(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(matches)")}
    fields = [f for f in TWIN_FIELDS if f in cols]
    in_group = "match_id IN (SELECT id FROM matches WHERE group_id=?)"
    select = f"SELECT home_score, away_score, cod_acta, {', '.join(fields)} FROM matches WHERE id=?"

    def has(match, children):
        return any(conn.execute(f"SELECT 1 FROM {t} WHERE match_id=? LIMIT 1", (match,)).fetchone()
                   for t in children if t in tables)

    merged = 0
    for twin, keep, twins in pairs:
        names = dict(conn.execute("SELECT id, name FROM teams WHERE id IN (?, ?)", (twin, keep)))
        conn.execute("SAVEPOINT gemelos")
        try:
            for dup, mid in twins.items():
                old = dict(zip(["home_score", "away_score", "cod_acta", *fields], conn.execute(select, (dup,)).fetchone()))
                new = dict(zip(old, conn.execute(select, (mid,)).fetchone()))
                update = {}
                if new["home_score"] is None and old["home_score"] is not None and old["away_score"] is not None:
                    update.update(home_score=old["home_score"], away_score=old["away_score"])
                for f in fields:
                    if new[f] in (None, "") and old[f] not in (None, ""):
                        update[f] = old[f]
                # El acta del gemelo (su código, su marcador comprobado y lo que cuelga de ella), si el que se
                # queda no tiene ninguna.
                if (new["cod_acta"] is None and not has(mid, ACTA_CHILDREN)
                        and (old["cod_acta"] is not None or has(dup, ACTA_CHILDREN))):
                    update["cod_acta"] = old["cod_acta"]
                    if old["home_score"] is not None and old["away_score"] is not None:
                        update.update(home_score=old["home_score"], away_score=old["away_score"])
                    for t in ACTA_CHILDREN:
                        if t in tables:
                            conn.execute(f"UPDATE {t} SET match_id=? WHERE match_id=?", (mid, dup))
                for t in OTHER_CHILDREN:
                    if t in tables and not has(mid, (t,)):
                        conn.execute(f"UPDATE {t} SET match_id=? WHERE match_id=?", (mid, dup))
                for t in ACTA_CHILDREN + OTHER_CHILDREN:
                    if t in tables:
                        conn.execute(f"DELETE FROM {t} WHERE match_id=?", (dup,))
                conn.execute("DELETE FROM matches WHERE id=?", (dup,))
                if update:
                    conn.execute(f"UPDATE matches SET {', '.join(k + '=?' for k in update)} WHERE id=?",
                                 (*update.values(), mid))
            # Lo demás del gemelo en el grupo (alineaciones, goleadores, casa y fuera), al equipo bueno.
            for t in ("appearances", "match_events", "match_staff", "match_staff_all"):
                if t in tables:
                    conn.execute(f"UPDATE {t} SET team_id=? WHERE team_id=? AND {in_group}", (keep, twin, group_id))
            for t in ("scorers", "standings_detail"):
                if t in tables:
                    conn.execute(f"UPDATE OR IGNORE {t} SET team_id=? WHERE team_id=? AND group_id=?",
                                 (keep, twin, group_id))
                    conn.execute(f"DELETE FROM {t} WHERE team_id=? AND group_id=?", (twin, group_id))
            if not _referenced(conn, twin):
                for t in ("team_seasons", "standings_detail", "match_staff_all", "fp_teams"):
                    if t in tables:
                        conn.execute(f"DELETE FROM {t} WHERE team_id=?", (twin,))
                conn.execute("DELETE FROM teams WHERE id=?", (twin,))
        except Exception as e:      # sqlite3.IntegrityError, sobre todo: el grupo, como estaba
            conn.execute("ROLLBACK TO gemelos")
            conn.execute("RELEASE gemelos")
            log(f"    ! {names.get(twin)} no se junta con {names.get(keep)}: {e}")
            continue
        conn.execute("RELEASE gemelos")
        log(f"    {names.get(twin)} era {names.get(keep)}: {len(twins)} partidos repetidos fuera")
        merged += 1
    return merged


def _renamed_pairs(conn, group_id):
    """[{equipo, equipo}] de un grupo que juegan el mismo partido: dos partidos jugados con el mismo enlace
    al acta (fiflp_acta), la misma jornada y el mismo marcador, con un equipo en el mismo lado y el otro
    distinto. Es un equipo que la federación renombró: la lectura de la jornada no encontró el partido. Sin
    jornada no se sabe si es el mismo partido: no entra."""
    from itertools import combinations
    same = {}
    for jornada, home, away, hs, as_, acta in conn.execute(
            """SELECT jornada, home_team_id, away_team_id, home_score, away_score, fiflp_acta FROM matches
               WHERE group_id=? AND fiflp_acta IS NOT NULL AND home_score IS NOT NULL AND away_score IS NOT NULL
               AND jornada IS NOT NULL ORDER BY id""", (group_id,)):
        same.setdefault((acta, jornada, hs, as_), []).append((home, away))
    pairs = []
    for fixtures in same.values():
        for (h1, a1), (h2, a2) in combinations(fixtures, 2):
            pair = {a1, a2} if h1 == h2 and a1 != a2 else {h1, h2} if a1 == a2 and h1 != h2 else None
            if pair and pair not in pairs:
                pairs.append(pair)
    return pairs


def merge_renamed_teams(conn, group_id, log=print):
    """El mismo partido dos veces porque la federación renombró a un equipo (_renamed_pairs): de los dos
    nombres se queda el de la clasificación del grupo y todos los partidos del grupo del otro pasan a él. De
    un partido que así queda repetido se queda uno: el que tiene el acta importada (cod_acta); si no, el que
    tiene lo que cuelga de ella; si no, el que tiene marcador; si no, el más antiguo; lo que cuelga del otro pasa al que se queda si no
    tiene lo suyo; y lo que cuelga de las actas de los partidos del grupo pasa del equipo viejo al nuevo. Si
    los dos nombres o ninguno están en la clasificación, o juegan entre sí, no se toca nada y se avisa. No
    toca el equipo, su clasificación, sus goleadores ni otros grupos. Idempotente; devuelve cuántos equipos
    juntó. Cada aviso lleva el código del grupo."""
    pairs = _renamed_pairs(conn, group_id)
    if not pairs:
        return 0
    code = (conn.execute("SELECT code FROM groups WHERE id=?", (group_id,)).fetchone() or [group_id])[0]
    listed = {r[0] for r in conn.execute("SELECT team_id FROM standings WHERE group_id=?", (group_id,))}
    tables = _tables(conn)
    acta = [t for t in ACTA_CHILDREN if t in tables]
    other = [t for t in OTHER_CHILDREN if t in tables]

    def has(match, children):
        return any(conn.execute(f"SELECT 1 FROM {t} WHERE match_id=? LIMIT 1", (match,)).fetchone()
                   for t in children)

    def keep_first(match):
        cod, score = conn.execute("SELECT cod_acta, home_score FROM matches WHERE id=?", (match,)).fetchone()
        return (cod is None, not has(match, acta), score is None, match)

    merged = 0
    for pair in pairs:
        names = dict(conn.execute("SELECT id, name FROM teams WHERE id IN (?, ?)", tuple(pair)))
        a, b = sorted(pair)
        if (a in listed) == (b in listed):
            where = "los dos están" if a in listed else "ninguno está"
            log(f"    ! {code}: {a} {names.get(a)} y {b} {names.get(b)} juegan el mismo partido y {where} en la "
                f"clasificación: no se juntan")
            continue
        new, old = (a, b) if a in listed else (b, a)
        # Un partido entre los dos nombres dice que son dos equipos: juntarlos lo dejaría contra sí mismo.
        if conn.execute("""SELECT 1 FROM matches WHERE group_id=? AND home_team_id IN (?, ?)
                           AND away_team_id IN (?, ?)""", (group_id, old, new, old, new)).fetchone():
            log(f"    ! {code}: {old} {names.get(old)} y {new} {names.get(new)} juegan entre sí: no se juntan")
            continue
        conn.execute("SAVEPOINT renombrado")
        try:
            moved = dropped = 0
            for mid, jornada, home, away in conn.execute(
                    """SELECT id, jornada, home_team_id, away_team_id FROM matches WHERE group_id=?
                       AND ? IN (home_team_id, away_team_id) ORDER BY id""", (group_id, old)).fetchall():
                home, away = (new if home == old else home), (new if away == old else away)
                twin = conn.execute("""SELECT id FROM matches WHERE group_id=? AND jornada IS ? AND home_team_id=?
                                       AND away_team_id=? AND id<>?""", (group_id, jornada, home, away, mid)).fetchone()
                keep = mid
                if twin:
                    keep, drop = sorted((mid, twin[0]), key=keep_first)
                    # Lo del que se va es la misma acta: al que se queda si no tiene la suya; si no, fuera.
                    for children in (acta, *([t] for t in other)):
                        if not has(keep, children):
                            for t in children:
                                conn.execute(f"UPDATE {t} SET match_id=? WHERE match_id=?", (keep, drop))
                    for t in acta + other:
                        conn.execute(f"DELETE FROM {t} WHERE match_id=?", (drop,))
                    conn.execute("DELETE FROM matches WHERE id=?", (drop,))
                    dropped += 1
                if keep == mid:
                    conn.execute("UPDATE matches SET home_team_id=?, away_team_id=? WHERE id=?", (home, away, mid))
                moved += 1
            # Lo que cuelga de las actas va con el equipo de su partido (la web pone cada alineación en su lado
            # por él): lo del nombre viejo, al nuevo, solo en los partidos del grupo.
            for t in ("appearances", "match_events", "match_staff", "match_staff_all"):
                if t in tables:
                    conn.execute(f"""UPDATE {t} SET team_id=? WHERE team_id=?
                                     AND match_id IN (SELECT id FROM matches WHERE group_id=?)""", (new, old, group_id))
        except Exception as e:      # sqlite3.IntegrityError, sobre todo: el grupo, como estaba
            conn.execute("ROLLBACK TO renombrado")
            conn.execute("RELEASE renombrado")
            log(f"    ! {code}: {old} {names.get(old)} no se junta con {new} {names.get(new)}: {e}")
            continue
        conn.execute("RELEASE renombrado")
        log(f"    {code}: {names.get(old)} es ahora {names.get(new)} ({old} → {new}): {moved} partidos del grupo, "
            f"{dropped} repetido{'' if dropped == 1 else 's'} fuera")
        merged += 1
    return merged


def name_map(scraped_names, group_teams):
    """{nombre FIFLP limpio: nombre de la base}. Primero contra la plantilla del
    grupo; lo que no casa, con el nombre limpio de FIFLP. Un nombre de la federación
    revisado a mano (fiflp_team_names.json) cuyo equipo ya está en el grupo va con él:
    'FUNDACION GUINIGUADA, C.D. DE LA "A"' es 'Fundación Guini.', que las palabras no
    casan (y, sin él, el bot abría un equipo nuevo con sus partidos repetidos)."""
    from fiflp_names import fed_alias
    crudos = sorted({clean_team_name(n) for n in scraped_names} - {""})
    crudos = [n for n in crudos if not is_bye(n)]
    teams = set(group_teams or ())
    fixed = {n: fed_alias(n) for n in crudos if fed_alias(n) in teams}
    rest = [t for t in group_teams or () if t not in set(fixed.values())]
    mapa = canonical_names([n for n in crudos if n not in fixed], rest, []) if rest else {}
    mapa.update(fixed)
    return {n: mapa.get(n, n) for n in crudos}


def deviation(conn, group_id, override=None):
    """Suma de |GF partidos − GF tabla| + |GC partidos − GC tabla| de los equipos
    COMPARABLES: los que tienen en la tabla oficial tantos partidos como
    resultados en la base (si la tabla va atrasada, la diferencia no dice nada
    del marcador). `override` = (match_id, gl, gv): cómo quedaría con otro.
    None si la tabla no trae goles."""
    table = {tid: (pj, gf, gc) for tid, pj, gf, gc in conn.execute(
        "SELECT team_id, played, gf, gc FROM standings WHERE group_id=?", (group_id,))}
    if not table or any(v[1] is None for v in table.values()):
        return None
    goals = {tid: [0, 0, 0] for tid in table}
    for mid, h, a, hs, as_ in conn.execute(
            """SELECT id, home_team_id, away_team_id, home_score, away_score
               FROM matches WHERE group_id=?""", (group_id,)):
        if override and mid == override[0]:
            hs, as_ = override[1], override[2]
        if hs is None or as_ is None:
            continue
        for tid, f, c in ((h, hs, as_), (a, as_, hs)):
            if tid in goals:
                goals[tid][0] += 1
                goals[tid][1] += f
                goals[tid][2] += c
    return sum(abs(goals[t][1] - table[t][1]) + abs(goals[t][2] - table[t][2])
               for t in table if goals[t][0] == table[t][0])


def _drop_one_digit(n):
    """15 -> {1, 5}; 213 -> {13, 23, 21}. La ofuscación de FIFLP cuela una cifra de más."""
    s = str(n)
    return {int(s[:i] + s[i + 1:]) for i in range(len(s))} if len(s) > 1 else set()


def reconcile_with_table(conn, group_id, log=print):
    """Corrige los marcadores con una cifra de más que la clasificación oficial
    desmiente. Solo acepta un cambio que baje la desviación de los equipos
    comparables; se repite mientras mejore. Devuelve cuántos corrigió."""
    fixed = 0
    while True:
        before = deviation(conn, group_id)
        if not before:
            return fixed
        best = None
        for mid, hs, as_, home, away in conn.execute(
                """SELECT m.id, m.home_score, m.away_score, h.name, a.name FROM matches m
                   JOIN teams h ON h.id=m.home_team_id JOIN teams a ON a.id=m.away_team_id
                   WHERE m.group_id=? AND m.home_score IS NOT NULL AND m.away_score IS NOT NULL
                   AND m.cod_acta IS NULL AND (m.home_score > 9 OR m.away_score > 9)""", (group_id,)).fetchall():
            for cand in [(h, as_) for h in _drop_one_digit(hs)] + [(hs, a) for a in _drop_one_digit(as_)]:
                after = deviation(conn, group_id, (mid, *cand))
                if after is not None and after < before and (best is None or after < best[0]):
                    best = (after, mid, cand, (home, hs, as_, away))
        if best is None:
            return fixed
        _, mid, (hs, as_), (home, old_h, old_a, away) = best
        conn.execute("UPDATE matches SET home_score=?, away_score=? WHERE id=?", (hs, as_, mid))
        log(f"    corregido con la tabla {home} {old_h}-{old_a} {away} → {hs}-{as_}")
        fixed += 1


def write_standings(conn, group_id, rows):
    """Sustituye la clasificación (filas canónicas) si no pierde información."""
    rows, _ = _repair_incoherent_points(rows)
    reason = standings_regression(stored_standings(conn, group_id), rows)
    if reason:
        return reason
    ids = {r[1]: get_or_create_team(conn, r[1]) for r in rows}
    conn.execute("DELETE FROM standings WHERE group_id=?", (group_id,))
    for r in rows:
        conn.execute(
            """INSERT INTO standings(group_id, team_id, position, points, played,
                                     won, drawn, lost, gf, gc, gd)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (group_id, ids[r[1]], r[0], *r[2:]))
    return None


def write_round(conn, group_id, label, matches, log=print):
    """Pone al día los partidos de una jornada. `matches`: dicts con home, away
    (ya con nombre de la base), hs, as, date ISO, time, venue. Devuelve
    (nuevos, actualizados, marcadores)."""
    new = updated = scores = 0
    for m in matches:
        home_id, away_id = get_or_create_team(conn, m["home"]), get_or_create_team(conn, m["away"])
        row = conn.execute(
            """SELECT id, home_score, away_score, date, time, venue, cod_acta FROM matches
               WHERE group_id=? AND jornada=? AND home_team_id=? AND away_team_id=?""",
            (group_id, label, home_id, away_id)).fetchone()
        hs, as_ = (m["hs"], m["as"]) if m["hs"] is not None and m["as"] is not None else (None, None)
        if row is None:
            # El mismo cruce SIN jugar en otra jornada: la federación ha rehecho
            # el calendario, se mueve. Si ya se jugó, es una repetición legítima
            # (liga a más de dos vueltas) y entra como partido nuevo.
            moved = conn.execute(
                """SELECT id, jornada FROM matches WHERE group_id=? AND home_team_id=?
                   AND away_team_id=? AND home_score IS NULL""",
                (group_id, home_id, away_id)).fetchone()
            if moved:
                log(f"    {m['home']} – {m['away']} pasa de {moved[1]} a {label}")
                conn.execute("UPDATE matches SET jornada=? WHERE id=?", (label, moved[0]))
                row = conn.execute(
                    "SELECT id, home_score, away_score, date, time, venue, cod_acta FROM matches WHERE id=?",
                    (moved[0],)).fetchone()
        if row is None:
            conn.execute(
                """INSERT INTO matches(group_id, jornada, date, time, home_team_id,
                                       away_team_id, home_score, away_score, venue, fiflp_acta)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (group_id, label, m["date"], m["time"] or None, home_id, away_id, hs, as_,
                 m["venue"] or None, m.get("fiflp_acta")))
            new += 1
            scores += hs is not None
            continue
        mid, old_hs, old_as, old_date, old_time, old_venue, verified = row
        fields = {}
        if m.get("fiflp_acta"):
            fields["fiflp_acta"] = m["fiflp_acta"]
        if m["date"] and m["date"] != old_date:
            fields["date"] = m["date"]
        if m["time"] and m["time"] != old_time:
            fields["time"] = m["time"]
        if m["venue"] and m["venue"] != old_venue:
            fields["venue"] = m["venue"]
        # Un marcador comprobado con el acta (cod_acta) ya no lo cambia una
        # lectura de la jornada, que puede venir con una cifra de más. Pero si
        # la discrepancia no se explica por una cifra de más (Competición cambia
        # un resultado, la federación rehace el acta), el acta se vuelve a leer.
        # Un acta que entró sin marcador (el histórico importa las incoherentes
        # con sus alineaciones y no toca el del partido) no comprueba ninguno:
        # vale el de la jornada, como en un partido sin acta.
        verified = verified and old_hs is not None
        if hs is not None and (hs, as_) != (old_hs, old_as) and verified:
            # Una cifra de más o de menos en la lectura (21 leído 1, 4 leído 41).
            near = lambda a, b: a == b or a in _drop_one_digit(b) or b in _drop_one_digit(a)
            if not (near(old_hs, hs) and near(old_as, as_)):
                conn.execute("UPDATE matches SET acta_recheck=1 WHERE id=?", (mid,))
                log(f"    {m['home']} {old_hs}-{old_as} {m['away']}: la jornada dice {hs}-{as_}, se releerá el acta")
        if hs is not None and (hs, as_) != (old_hs, old_as) and not verified:
            if old_hs is None:
                fields.update(home_score=hs, away_score=as_)
                scores += 1
            else:
                before, after = deviation(conn, group_id), deviation(conn, group_id, (mid, hs, as_))
                if before is not None and after is not None and after < before:
                    fields.update(home_score=hs, away_score=as_)
                    scores += 1
                    log(f"    corregido {m['home']} {old_hs}-{old_as} {m['away']} → {hs}-{as_} (cuadra con la tabla)")
                else:
                    log(f"    se conserva {m['home']} {old_hs}-{old_as} {m['away']} (la federación lee {hs}-{as_})")
        if fields:
            changed = {k for k in fields if k != "fiflp_acta"}
            conn.execute(f"UPDATE matches SET {', '.join(k + '=?' for k in fields)} WHERE id=?",
                         (*fields.values(), mid))
            updated += bool(changed)
    return new, updated, scores


def current_round(conn, group_id):
    """La última jornada con algún resultado; antes de empezar, la primera."""
    rows = conn.execute(
        """SELECT jornada, max(home_score IS NOT NULL), min(date) FROM matches
           WHERE group_id=? GROUP BY jornada""", (group_id,)).fetchall()
    num = lambda j: int(re.sub(r"\D", "", j) or 0)
    rows.sort(key=lambda r: num(r[0]))
    played = [r[0] for r in rows if r[1]]
    return played[-1] if played else (rows[0][0] if rows else None)


class NotServed(RuntimeError):
    """La federación no sirvió una página del calendario de un grupo (no carga, vacía, un 5xx o un 429, o
    no cabe en el plazo): la red, la federación o el plazo, no los datos del grupo. run_passes mira si fue
    su freno: entonces el grupo conserva su última comprobación; si fue el plazo, también; si
    no (una URL muerta mientras el resto carga), es un error."""


class JornadaVacia(RuntimeError):
    """Una jornada leída vacía que la base tiene con partidos (empty_rounds): la federación (o el lector) no
    la sirvió bien, no se ha borrado. update_group no escribe nada del grupo; run_passes lo da por error y
    el veredicto de la pasada lo nombra (pasada_sana)."""


JORNADAS_TRIES = 3       # dos esperas al desplegable de jornadas y una recarga (scrape_group)
JORNADAS_JS = """() => {
    const sel = document.querySelector('select[name="jornada"]');
    return sel ? Array.from(sel.options).filter(o => o.value && o.value !== '0')
                   .map(o => ({value: o.value, text: o.text.trim()})) : [];
}"""


def _standings(page, F, url):
    """La clasificación de un grupo (con el detalle de add_detail); None si la federación no la sirvió."""
    if not F.goto(page, url):
        F.delay()
        return None
    standings = F.parse_standings(page)
    try:
        add_detail(standings, page.content())
    except Exception:           # una página sin HTML que leer (las de prueba): solo los totales
        pass
    F.delay()
    return standings


# ¿Qué jornada enseña el calendario (NFG_CmpJornada sin CodJornada)? La opción seleccionada del desplegable
# de jornadas, si la hay (calendar_shows). El MISMO desplegable que lee JORNADAS_JS (el primer
# select[name="jornada"] del documento) y el mismo filtro de opciones (ni vacía ni «0»).
SELECTED_JS = """() => {
    const sel = document.querySelector('select[name="jornada"]');
    if (!sel || sel.selectedIndex < 0) return null;
    const o = sel.options[sel.selectedIndex];
    return o && o.value && o.value !== '0' ? {value: o.value, text: o.text.trim()} : null;
}"""


def _match_keys(matches):
    """Lo que se compara de los partidos de una página de jornada (calendar_shows): todo lo que se escribe."""
    return sorted((str(m.get("home")), str(m.get("away")), str(m.get("hs")), str(m.get("as")),
                   str(m.get("fiflp_acta")), str(_iso(m.get("date")) or m.get("date") or ""),
                   str(m.get("time") or ""), str(m.get("venue") or "")) for m in matches or [])


def calendar_shows(page, F, picked):
    """DIAGNÓSTICO, sin peticiones: el calendario de un grupo (la primera carga de
    NFG_CmpJornada, sin CodJornada) puede traer ya los partidos de una jornada, y esa página se podría
    ahorrar (cada página es ~1/15 del cupo de la federación). Pero no hay ninguna guardada (ni fixture ni
    raw: las tandas y el bot leen cada jornada por su URL o con BuscarPartidos), el desplegable lo rellena
    el JS de la federación después de cargar, y leer como una jornada los partidos de otra los escribiría
    en la que no es (write_round mueve de jornada un partido sin jugar). Así que, antes de aprovecharla, se
    mide: si alguna jornada se va a leer igualmente (`picked`), se aplana el calendario y se leen sus
    partidos; scrape_group los compara después con los de cada jornada leída (calendar_check). Da (la
    opción seleccionada de su desplegable o None, los partidos del calendario), o None si no hay nada que
    comparar. Nunca falla: es solo un diagnóstico.

    La comparación no depende del desplegable (se compara con todas las jornadas leídas): SELECTED_JS se
    fía de selectedIndex, y si el JS de la federación rellena el desplegable sin marcar la jornada que
    enseña, selectedIndex es 0, la primera opción (la vacía, «0» o la jornada 1), y no se compararía nada.
    run.calendarShows dice también si había una seleccionada."""
    if not picked:
        return None
    try:
        selected = page.evaluate(SELECTED_JS)
    except Exception:
        selected = None
    try:
        flatten(page)
        return (selected if isinstance(selected, dict) and selected.get("value") else None), F.parse_matches(page)
    except Exception:
        return None


def calendar_check(shown, read, labels):
    """(clave, línea del registro o None) de lo que enseña el calendario (calendar_shows: la seleccionada y
    sus partidos) frente a las jornadas leídas (`read`: {valor: partidos}, por su URL; `labels`: {valor:
    «jornada N»}):
      - «same»: los de la jornada seleccionada, iguales que en su página;
      - «different»: la seleccionada se leyó y sus partidos no son los del calendario;
      - «other»: son los de otra jornada leída (la seleccionada es otra, o no hay ninguna seleccionada:
        selectedIndex no dice cuál enseña);
      - «unread»: no son los de ninguna jornada leída y la seleccionada no se leyó (una de fuera de la
        ventana, como la 1);
      - «unselected»: no son los de ninguna jornada leída y no hay ninguna seleccionada;
      - «empty»: el calendario no trae partidos."""
    (selected, matches), mine = shown, _match_keys(shown[1])
    value = selected["value"] if selected else None
    label = labels.get(value) or (option_round(selected.get("text"))[0].lower() if selected else None)
    if not matches:
        return "empty", None
    equal = [labels.get(v, v) for v, ms in read.items() if _match_keys(ms) == mine]
    if value in read:
        if _match_keys(read[value]) == mine:
            return "same", None
        return "different", (f"    calendario: seleccionada la {label}, pero sus partidos no son los de su página"
                             + (f" (son los de la {equal[0]})" if equal else f" ({len(matches)} partidos)"))
    if equal:
        return "other", (f"    calendario: enseña los partidos de la {equal[0]}"
                         + (f" y la seleccionada es la {label}" if label else ", sin jornada seleccionada"))
    return ("unread" if value else "unselected"), None


def scrape_group(page, F, url, stored, today, full=False, check=None, selects=None):
    """(standings crudas, {jornada: [partidos crudos]}) de un grupo de FIFLP; `full`: todas las
    jornadas ya jugadas (rounds_to_refresh). Si la federación no sirve el calendario o una jornada,
    NotServed: lo leído se queda en memoria y no se escribe nada del grupo (update_group no llega a
    llamarse). Sin clasificación (no cargó) sigue: la escritura la salta, como siempre; pero si la
    federación frenó en la lectura del grupo después (F.brakes: el freno se vio en una página posterior)
    y volvió a servir, se pide otra vez, tras el calendario. Lo que se pide otra vez (la clasificación, el
    calendario recargado) va a la red, no a la caché HTTP: fiflp_render.goto, por F.goto. Cuesta 2 páginas
    (clasificación y calendario) más una por jornada de rounds_to_refresh. `check` (un dict): cuenta qué
    enseña el calendario frente a las jornadas leídas por su URL (calendar_shows, calendar_check: «same»,
    «different», «other», «unread», «unselected» o «empty»), sin pedir nada más. `selects` (un dict): los
    grupos que lista el desplegable de grupos del calendario (group_select), también sin pedir nada."""
    comp, code = fiflp_ids(url)
    season = re.search(r"CodTemporada=(\d+)", url).group(1)
    base = f"{F.BASE}/NFG_VisClasificacion?cod_primaria=1000120&CodTemporada={season}"
    brakes = getattr(F, "brakes", 0)
    standings_url = f"{base}&codcompeticion={comp}&codgrupo={code}&codjornada=99"
    standings = _standings(page, F, standings_url)
    rounds = {}
    calendar = (f"{F.BASE}/NFG_CmpJornada?cod_primaria=1000120&CodTemporada={season}"
                f"&CodCompeticion={comp}&CodGrupo={code}")
    if not F.goto(page, calendar):
        raise NotServed("no carga el calendario de la federación")
    # La carga ya esperó, con tope, al desplegable (fiflp_carga.ready_selector). Si no llegó y el grupo
    # tiene jornadas, FIFLP tarda en servirlo («0J»): hasta dos esperas más, al desplegable y con tope, y si
    # aún no, se recarga el calendario una vez (con una sola espera fallan grupos sanos), de la federación y
    # no de la caché HTTP (fiflp_render.goto: la misma URL otra vez). Sin jornadas (un calendario aún sin
    # publicar), nada que esperar.
    options = page.evaluate(JORNADAS_JS)
    for attempt in range(JORNADAS_TRIES if stored else 0):
        if options:
            break
        if attempt < JORNADAS_TRIES - 1:
            wait_ready(page, ready_selector(calendar), ready_timeout_ms())
        elif not F.goto(page, calendar):
            raise NotServed("la federación no sirvió las jornadas del grupo")
        options = page.evaluate(JORNADAS_JS)
    # Antes de calendar_shows: su aplanado quita lo oculto, y el formulario de los desplegables puede estarlo.
    if selects is not None:
        group_select(page, comp, selects)
    if not options and stored:
        raise RuntimeError("la federación no sirvió las jornadas del grupo")
    picked = rounds_to_refresh(options, stored, today, full)
    shown = calendar_shows(page, F, picked) if check is not None else None
    if standings is None and getattr(F, "brakes", 0) > brakes:      # perdida en el freno: otra vez
        standings = _standings(page, F, standings_url)
    read = {}
    for opt in picked:
        label, when = option_round(opt["text"])
        # Cada jornada por su URL, no con BuscarPartidos: esa función no es
        # AJAX, navega leyendo un formulario OCULTO de la página, y flatten()
        # quita lo oculto (desde la 2.ª jornada fallaba el grupo entero).
        if not F.goto(page, f"{calendar}&CodJornada={opt['value']}"):
            raise NotServed(f"no carga la {label.lower()}")
        flatten(page)            # lo que se ve, sin señuelos (fiflp_render.py)
        read[opt["value"]] = F.parse_matches(page)
        rounds[label] = [{**m, "date": _iso(m.get("date")) or (when.isoformat() if when else "")}
                         for m in read[opt["value"]]]
        F.delay()
    if shown is not None:
        try:
            key, line = calendar_check(shown, read, {o["value"]: option_round(o["text"])[0].lower() for o in picked})
        except Exception:                # solo un diagnóstico: nunca para el grupo
            key, line = None, None
        if key:
            check[key] = check.get(key, 0) + 1
        if line:
            print(line)
    return standings or [], rounds


def add_detail(standings, html):
    """Lo que la clasificación de la federación da además de los totales (fiflp_detalle.
    parse_clasificacion): casa y fuera, puntos de sanción y código de cada equipo, en sus filas."""
    try:
        from fiflp_detalle import parse_clasificacion
        extra = {r["team"]: r for r in parse_clasificacion(html)}
    except Exception:
        return standings
    for row in standings:
        e = extra.get(row.get("team"))
        if e and e.get("home"):
            row.update(home=e["home"], away=e["away"], sanction=e.get("sanction") or 0, codequipo=e.get("codequipo"))
    return standings


def empty_rounds(conn, group_id, raw_rounds, names):
    """Las jornadas de `raw_rounds` que llegan vacías (la lista cruda de parse_matches, con sus descansos) y
    que la base tiene con partidos de este grupo, como mensajes. No lo es la que la federación vació porque
    movió sus partidos sin jugar a otra jornada leída en esta misma llamada (write_round los mueve): todos
    sin resultado y cada cruce en otra de las leídas. Sin jornadas en la base, ninguna."""
    stored = {}
    for jornada, home, away, hs in conn.execute(
            """SELECT m.jornada, h.name, a.name, m.home_score FROM matches m
               JOIN teams h ON h.id=m.home_team_id JOIN teams a ON a.id=m.away_team_id
               WHERE m.group_id=?""", (group_id,)):
        stored.setdefault(jornada, []).append((home, away, hs is None))
    side = lambda name: names.get(clean_team_name(name), clean_team_name(name))     # noqa: E731
    read = {label: {(side(m.get("home")), side(m.get("away"))) for m in ms} for label, ms in raw_rounds.items()}
    out = []
    for label, ms in raw_rounds.items():
        if ms or not stored.get(label):
            continue
        elsewhere = set().union(*(pairs for other, pairs in read.items() if other != label))
        if all(unplayed and (home, away) in elsewhere for home, away, unplayed in stored[label]):
            continue
        n = len(stored[label])
        out.append(f"la {label[:1].lower()}{label[1:]} se leyó vacía y la base tiene {n} partido{'' if n == 1 else 's'}")
    return out


def update_group(conn, group_id, code, raw_standings, raw_rounds, log=print):
    """Escribe en la base lo scrapeado de un grupo. Devuelve (estado, mensaje). Los nombres de la
    federación se traducen a los del grupo (group_team_names), con los retirados que solo salen en el
    calendario, después de juntar los equipos entrados dos veces (merge_twin_teams). Con una jornada
    leída vacía que la base tiene con partidos (empty_rounds), JornadaVacia antes de escribir nada más."""
    merge_twin_teams(conn, group_id, log)
    merge_renamed_teams(conn, group_id, log)
    group_teams = group_team_names(conn, group_id)
    names = name_map([r["team"] for r in raw_standings] +
                     [m[s] for ms in raw_rounds.values() for m in ms for s in ("home", "away")],
                     group_teams)
    empty = empty_rounds(conn, group_id, raw_rounds, names)
    if empty:
        raise JornadaVacia("; ".join(empty))
    rows = [[r["pos"], names.get(clean_team_name(r["team"]), clean_team_name(r["team"])),
             r["pts"], r["j"], r["g"], r["e"], r["p"], r["gf"], r["gc"], r["df"]]
            for r in raw_standings if clean_team_name(r["team"])]
    played = max((r[3] for r in rows), default=0)
    reason = write_standings(conn, group_id, rows) if played else None
    if reason:
        return "rejected", reason
    # Casa/fuera y sanciones de la federación (standings_detail), con los nombres de la base.
    detail = [(names.get(clean_team_name(r["team"]), clean_team_name(r["team"])), r)
              for r in raw_standings if r.get("home") and clean_team_name(r["team"])]
    if detail:
        from import_fiflp_detalle import write_standings_detail
        write_standings_detail(conn, group_id, detail)
    totals = [0, 0, 0]
    for label, ms in raw_rounds.items():
        clean = []
        for m in ms:
            home, away = clean_team_name(m.get("home")), clean_team_name(m.get("away"))
            if not home or not away or home == away or is_bye(home) or is_bye(away):
                continue
            clean.append({"home": names.get(home, home), "away": names.get(away, away),
                          "hs": m.get("hs"), "as": m.get("as"), "date": m.get("date") or "",
                          "time": m.get("time") or "", "venue": m.get("venue") or "",
                          "fiflp_acta": m.get("fiflp_acta")})
        for i, n in enumerate(write_round(conn, group_id, label, clean, log)):
            totals[i] += n
    # Una jornada leída con un nombre que la federación ya cambió entra el partido otra vez: se junta antes de
    # publicarlo y de que se pida su acta.
    merge_renamed_teams(conn, group_id, log)
    totals[2] += reconcile_with_table(conn, group_id, log)
    current = current_round(conn, group_id)
    if current:
        conn.execute("UPDATE groups SET current_jornada=? WHERE id=?", (current, group_id))
    conn.commit()
    msg = (f"{len(raw_rounds)} jornadas leídas: {totals[0]} partidos nuevos, "
           f"{totals[1]} actualizados, {totals[2]} resultados")
    log(f"    {msg}")
    return "ok", msg


def _same_side(acta_name, base_name):
    return team_score(team_key(acta_name or ""), team_key(base_name or ""))


def apply_acta(conn, mid, code, acta, log=print):
    """Importa el acta (fiflp_acta.parse_flat_acta) del partido `mid`. Su
    marcador, si cuadra con los marcadores parciales de los goles, pasa a ser
    el del partido. Un acta incoherente no se importa: se reintenta después."""
    from import_fiflp_actas import _import_one
    h = acta["header"]
    home, away, hs, as_ = conn.execute(
        """SELECT th.name, ta.name, m.home_score, m.away_score FROM matches m
           JOIN teams th ON th.id=m.home_team_id JOIN teams ta ON ta.id=m.away_team_id
           WHERE m.id=?""", (mid,)).fetchone()
    # El código viene de la fila de ESE partido en la jornada; aun así, el acta
    # tiene que traer los dos equipos con alineación, alguno reconocible y no
    # al revés (una página a medio cargar o un acta sin rellenar no vale).
    lineups = acta.get("lineups") or {}
    if not (h.get("home_team") and h.get("away_team") and lineups.get("home") and lineups.get("away")):
        log(f"    ! acta {code} sin equipos o sin alineaciones ({home} – {away}): se reintentará")
        return False
    straight = _same_side(h["home_team"], home) + _same_side(h["away_team"], away)
    swapped = _same_side(h["home_team"], away) + _same_side(h["away_team"], home)
    if straight <= 0 or swapped > straight:
        log(f"    ! acta {code}: {h['home_team']} – {h['away_team']} no casa con {home} – {away}")
        return False
    if not acta.get("consistent") or h.get("home_score") is None:
        log(f"    ! acta {code} incoherente ({home} – {away}): se reintentará")
        return False
    # Un acta sin un solo gol no cambia un marcador que no sea 0-0 (la jornada
    # puede traer un resultado de mesa que el acta en blanco no recoge).
    if not acta.get("events") and (h["home_score"], h["away_score"]) == (0, 0) and (hs or as_):
        log(f"    ! acta {code} en blanco 0-0 frente a {hs}-{as_}: se reintentará")
        return False
    if (h["home_score"], h["away_score"]) != (hs, as_):
        log(f"    marcador del acta {home} {hs}-{as_} {away} → {h['home_score']}-{h['away_score']}")
        conn.execute("UPDATE matches SET home_score=?, away_score=? WHERE id=?",
                     (h["home_score"], h["away_score"], mid))
    _import_one(conn, code, acta, mid)
    conn.execute("UPDATE matches SET acta_recheck=0, acta_tries=0 WHERE id=?", (mid,))
    return True


def pending_actas(conn, group_id, retry=True):
    """Partidos jugados con código de acta y sin acta importada (o marcados para
    releer, o con otro código de acta), los nunca intentados primero y los más
    recientes antes; los que fallaron MAX_ACTA_TRIES veces se dejan. `retry`:
    True, todos; False, solo los nunca intentados; o un número (retry_actas),
    los que han fallado menos veces que él."""
    return conn.execute(
        """SELECT id, fiflp_acta FROM matches WHERE group_id=? AND fiflp_acta IS NOT NULL
           AND home_score IS NOT NULL AND acta_tries < ?
           AND (cod_acta IS NULL OR acta_recheck=1 OR cod_acta <> fiflp_acta)
           ORDER BY acta_tries, date DESC, id""", (group_id, _tries_below(retry))).fetchall()


def _tries_below(retry):
    """El tope de intentos (exclusivo) de pending_actas: True, MAX_ACTA_TRIES; False o None, 1 (las nunca
    intentadas); un número, ese (entre 1 y MAX_ACTA_TRIES)."""
    if retry is True:
        return MAX_ACTA_TRIES
    if retry is False or retry is None:
        return 1
    return max(1, min(int(retry), MAX_ACTA_TRIES))


def retry_actas(check, now):
    """¿Qué actas que ya fallaron se reintentan en esta lectura del grupo? El tope de intentos para
    pending_actas: todas (MAX_ACTA_TRIES) si su última comprobación correcta publicada (`check`,
    data-health.json) es de hace ACTA_RETRY_AFTER (4 h) o más, o no la hay; las que fallaron una vez
    (ACTA_RETRY_SOON_TRIES) si es de hace ACTA_RETRY_SOON (2 h 45) o más; si no, solo las nuevas (1). Al
    ritmo de sus lecturas por edad (cada ~3 h en su pasada en una ventana de partidos, cada 6 h fuera), no en
    cada pasada de un prioritario caliente (cada 1-2 h). Sin estado nuevo."""
    at = checked_at(check) if checked_ok(check) else None
    age = None if at is None else _aware(now) - at
    if age is None or age >= ACTA_RETRY_AFTER:
        return MAX_ACTA_TRIES
    if age >= ACTA_RETRY_SOON:
        return ACTA_RETRY_SOON_TRIES
    return 1


def new_actas(conn, group_ids):
    """[(grupo, cuántas)] de los grupos con actas NUEVAS por leer (las de pending_actas aún sin intentar: lo
    que el freno dejó a medias en otra pasada, o resultados que llegaron por otra vía), los de los partidos
    más recientes primero (run_passes las recupera antes que el turno)."""
    ids = list(group_ids)
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    return [tuple(r) for r in conn.execute(
        f"""SELECT group_id, count(*) FROM matches WHERE group_id IN ({marks}) AND fiflp_acta IS NOT NULL
            AND home_score IS NOT NULL AND acta_tries=0 AND (cod_acta IS NULL OR acta_recheck=1 OR cod_acta <> fiflp_acta)
            GROUP BY group_id ORDER BY max(date) DESC, group_id""", ids)]


def import_actas(page, F, conn, group_id, budget, deadline=None, log=print, tried=None, unloaded=None, retry=True):
    """Lee e importa las actas pendientes del grupo (hasta `budget` y hasta
    `deadline`, en clock()). Devuelve cuántas importó y cuántas leyó.
    Una lectura fallida suma un intento; una página que no carga, no (es la
    red, no el acta), pero tres seguidas cortan la pasada; salvo si la
    federación sirve otras páginas (F.dead, _read_actas): entonces es el acta,
    y gasta su intento. Una que F ni pide
    (pasado el plazo tras la espera del intervalo, o la federación ya
    bloqueada: F.pages no cambia) no es una lectura: no cuenta y corta. `tried`
    (un set): los partidos cuya acta ya se pidió en esta pasada, que no se
    vuelven a pedir (los MAX_ACTA_TRIES intentos son para pasadas distintas,
    que dan tiempo a la federación a rellenarla); se apuntan los que se piden.
    `unloaded` (un set): se apuntan los partidos cuya acta no cargó (run_passes:
    quedan para otra pasada). `retry`, como en pending_actas: True, todas;
    False, solo las nunca intentadas; un número (retry_actas), las que han
    fallado menos veces. El original de cada acta importada se guarda
    (actas_bot)."""
    import actas_bot
    where = actas_bot.de_grupo(conn, group_id)
    season, category = where if where else (None, None)
    pending = [(mid, code, category) for mid, code in pending_actas(conn, group_id, retry)
               if tried is None or mid not in tried]
    return _read_actas(page, F, conn, pending[:budget], season, deadline, log, tried, unloaded)


def _read_actas(page, F, conn, rows, season, deadline=None, log=print, tried=None, unloaded=None):
    """Lee e importa las actas de `rows` ([(partido, CodActa, categoría)], de la temporada `season`), en
    ese orden: las pendientes de un grupo (import_actas) o las ya importadas sin original
    (releer_originales). Como import_actas cuenta (importadas, leídas), con sus intentos y sus cortes.
    Una cuya página no carga aunque la federación sirve otras (F.dead sube en su petición: una página
    muerta, fiflp_carga.Federacion) gasta su intento como una lectura fallida y no corta nada; sin
    F.dead (las federaciones de prueba de antes), como cualquier página que no carga.
    El original de cada una que se importa se guarda (actas_bot.guardar) antes de su commit; si no se
    puede guardar, el acta ya aplicada se queda: se registra y se sigue."""
    import actas_bot
    from fiflp_acta import parse_flat_acta
    done = read = failed_loads = 0
    for mid, code, category in rows:
        if deadline and clock() > deadline:
            break
        if tried is not None:
            tried.add(mid)
        read += 1
        ok = False
        asked, gone = getattr(F, "pages", None), getattr(F, "dead", None)
        try:
            if not F.goto(page, F.BASE + ACTA_URL.format(code=code)):
                if asked is not None and F.pages == asked:      # ni se pidió
                    read -= 1
                    if tried is not None:
                        tried.discard(mid)
                    break
                if gone is None or F.dead <= gone:
                    failed_loads += 1
                    if unloaded is not None:
                        unloaded.add(mid)
                    if failed_loads >= 3:
                        log("    ! la federación no sirve actas: se deja para la próxima pasada")
                        break
                    continue
                # Su página no carga y la federación sirve otras (F.dead: fiflp_carga.Federacion lo ha
                # comprobado): es el acta, no la red ni el freno. Gasta su intento, como una lectura fallida:
                # si no, iría la primera en cada pasada (new_actas) y la pararía entera (las de alevín del
                # 21/11/2026, docs/freno-2026-11.md). Con MAX_ACTA_TRIES, en pasadas distintas, se deja.
                failed_loads = 0                # la federación sirve: no es «no sirve actas»
                log(f"    ! acta {code}: su página no carga (la federación sirve otras): intento gastado")
            else:
                failed_loads = 0
                flatten(page)
                acta = parse_flat_acta(page.content())
                original = copy.deepcopy(acta)      # tal cual lo da el lector, por si la importación lo tocara
                ok = apply_acta(conn, mid, code, acta, log)
        except Exception as e:
            conn.rollback()
            log(f"    ! acta {code}: {e}")
        if ok:
            done += 1
            if season and category:
                try:
                    actas_bot.guardar(season, category, code, original,
                                      datetime.now(timezone.utc).isoformat(timespec="seconds"))
                except Exception as e:
                    log(f"    ! acta {code}: el original no se guardó ({e})")
        else:
            conn.execute("UPDATE matches SET acta_tries=acta_tries+1 WHERE id=?", (mid,))
        conn.commit()
        F.delay()
    return done, read


# El orden de la relectura de los originales: el de los niveles de la web, y detrás los de las mayores (cada
# carril relee solo los de sus grupos: el orden entre los de un carril y los del otro no se usa nunca).
BACKFILL_ORDER = ("PREBENJAMIN", "BENJAMIN", "ALEVIN", "INFANTIL", "CADETE", "JUVENIL")


def sin_original(conn, season_id, group_ids):
    """[(partido, CodActa, categoría)] de las actas ya importadas de los grupos `group_ids` (de la
    temporada `season_id`) cuyo original no está guardado (actas_bot.guardadas), en el orden de la
    relectura (BACKFILL_ORDER: prebenjamín, benjamín y alevín, o infantil, cadete y juvenil) y, dentro, la
    fecha más reciente primero. Sin las que
    relee el camino normal (pending_actas: marcadas para releer o con otro código) ni las que fallaron
    MAX_ACTA_TRIES veces."""
    import actas_bot
    ids = list(group_ids)
    season = conn.execute("SELECT name FROM seasons WHERE id=?", (season_id,)).fetchone()
    if not ids or not season:
        return []
    saved = actas_bot.guardadas(season[0])
    marks = ",".join("?" * len(ids))
    order = " ".join(f"WHEN '{name}' THEN {i}" for i, name in enumerate(BACKFILL_ORDER))
    rows = conn.execute(
        f"""SELECT m.id, m.cod_acta, c.name FROM matches m JOIN groups g ON g.id=m.group_id
            JOIN categories c ON c.id=g.category_id
            WHERE g.season_id=? AND m.group_id IN ({marks}) AND m.cod_acta IS NOT NULL AND m.acta_recheck=0
              AND (m.fiflp_acta IS NULL OR m.fiflp_acta=m.cod_acta) AND m.acta_tries < ?
            ORDER BY CASE c.name {order} ELSE {len(BACKFILL_ORDER)} END, m.date DESC, m.id""",
        (season_id, *ids, MAX_ACTA_TRIES)).fetchall()
    return [(mid, code, category) for mid, code, category in rows if code not in saved]


def releer_originales(page, F, conn, season_id, group_ids, budget, deadline=None, tried=None, log=print):
    """La relectura de los originales: el bot guarda el de cada acta que importa, y las de la temporada
    importadas antes de que lo hiciera no lo tienen. Al final de la pasada
    (run_passes), si la federación no está bloqueada y queda plazo y cupo, relee como mucho
    RELECTURA_POR_PASADA de ellas (sin_original, en su orden), con `budget` (lo que queda de
    MAX_ACTAS_PER_RUN), cada una una vez por pasada (`tried`); cada una se aplica (apply_acta) y se
    guarda. No marca nada para releer (acta_recheck: pediría goleadores, alimentaría catch_up y
    calentaría prioritarios, trampa 15 del mapa). Devuelve (leídas, quedan sin original), o None si no
    queda ninguna (y no pide nada)."""
    rows = [r for r in sin_original(conn, season_id, group_ids) if tried is None or r[0] not in tried]
    if not rows:
        return None
    season = conn.execute("SELECT name FROM seasons WHERE id=?", (season_id,)).fetchone()[0]
    read = 0
    take = min(RELECTURA_POR_PASADA, budget)
    if take > 0 and not bool(getattr(F, "blocked", False)) and not (deadline and clock() > deadline):
        _, read = _read_actas(page, F, conn, rows[:take], season, deadline, log, tried)
    return read, len(sin_original(conn, season_id, group_ids))


def parse_goleadores(html):
    """[(jugador, equipo, partidos, goles, penaltis)] de NFG_CMP_Goleadores
    (tabla 'Jugador | Equipo | Grupo | Partidos Jugados | Goles | Goles partido';
    los goles pueden traer '38 (1 P)')."""
    import html as _h
    rows = []
    for row in re.findall(r"<tr\b.*?</tr>", html, re.S):
        cells = [re.sub(r"\s+", " ", _h.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)]
        if len(cells) < 5:
            continue
        goals = re.match(r"(\d+)(?:\s*\((\d+)\s*P\))?", cells[4])
        games = re.fullmatch(r"\d+", cells[3])
        # El nombre puede venir vacío (la federación no lo publica): basta el equipo.
        if not goals or not games or not cells[1]:
            continue
        rows.append((cells[0], cells[1], int(cells[3]), int(goals.group(1)), int(goals.group(2) or 0)))
    return rows


def write_scorers(conn, group_id, rows, group_teams=None):
    """Sustituye los goleadores del grupo con los de la federación, con los
    nombres de equipo que ya usa la base (`group_teams`; por defecto, los del grupo:
    group_team_names, con los retirados que solo salen en el calendario)."""
    if not rows:
        return 0
    if group_teams is None:
        group_teams = group_team_names(conn, group_id)
    names = name_map([team for _, team, *_ in rows], group_teams)
    ids = {}
    for _, team, *_ in rows:
        clean = clean_team_name(team)
        ids[team] = get_or_create_team(conn, names.get(clean, clean))
    conn.execute("DELETE FROM scorers WHERE group_id=?", (group_id,))
    anon, seen = 0, set()
    for player, team, games, goals, _ in rows:
        if not player:              # sin nombre publicado: clave interna '#n' (el frontend lo dice)
            anon += 1
            player = f"#{anon}"
        # Dos niños del mismo equipo con el mismo nombre (la federación publica a
        # algunos solo con el nombre de pila): no pueden compartir fila.
        base, n = player, 2
        while (player, ids[team]) in seen:
            player, n = f"{base} ({n})", n + 1
        seen.add((player, ids[team]))
        conn.execute("INSERT INTO scorers(group_id, player_name, team_id, goals, games) VALUES (?,?,?,?,?)",
                     (group_id, player, ids[team], goals, games))
    return len(rows)


def update_goleadores(page, F, conn, group_id, url, log=print):
    """Goleadores del grupo desde la federación, si ya se ha jugado algo: cuántos (0 sin nada jugado), o
    None si la federación no sirvió la página."""
    played = conn.execute("SELECT 1 FROM matches WHERE group_id=? AND home_score IS NOT NULL LIMIT 1",
                          (group_id,)).fetchone()
    if not played:
        return 0
    comp, code = fiflp_ids(url)
    season = re.search(r"CodTemporada=(\d+)", url).group(1)
    if not F.goto(page, F.BASE + GOLEADORES_URL.format(comp=comp, season=season, group=code)):
        return None
    flatten(page)
    n = write_scorers(conn, group_id, parse_goleadores(page.content()))
    conn.commit()
    F.delay()
    return n


CAMPOS_URL = "/NFG_LstCampos?cod_primaria=1000122&NPcd_Page={page}&NPcd_PageLines=100"


def parse_campos(html):
    """[(nombre, dirección, localidad, superficie, tipo, código)] de una página
    de NFG_LstCampos, y el total de páginas."""
    import html as _h
    rows = []
    for row in re.findall(r"<tr\b.*?</tr>", html, re.S):
        cells = [re.sub(r"\s+", " ", _h.unescape(re.sub(r"<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)]
        code = re.search(r"Codigo_Campo=(\d+)", row)
        if len(cells) < 6 or not cells[0] or not code:
            continue
        clean = lambda v: None if v in ("", "-") else v
        rows.append((cells[0], clean(cells[1]), clean(cells[2]), clean(cells[4]), clean(cells[5]), int(code.group(1))))
    total = re.search(r'pagination-panel-total">\s*(\d+)', html)
    return rows, int(total.group(1)) if total else 1


def missing_venues(conn, season_id):
    """Campos de los partidos de la temporada que el directorio no tiene."""
    from generate_js import venue_key
    known = {r[0] for r in conn.execute("SELECT norm FROM venues")}
    used = {r[0] for r in conn.execute(
        """SELECT DISTINCT m.venue FROM matches m JOIN groups g ON g.id=m.group_id
           WHERE g.season_id=? AND m.venue IS NOT NULL AND m.venue <> ''""", (season_id,))}
    return sorted(v for v in used if venue_key(v) not in known)


def update_campos(page, F, conn, deadline=None):
    """Refresca el directorio de campos (páginas de 100, hasta `deadline`). Devuelve cuántos leyó. Leído
    entero, sustituye la tabla venues (los campos que ya no están, fuera); a medias (la federación deja de
    servir, F.goto da False: su segundo freno corta la pasada al momento, fiflp_carga.BRAKE_PAUSES; o llega
    el plazo), solo añade o actualiza los leídos y conserva los demás: vaciarla dejaría publicados
    (generate_js, CAMPOS) los de una lectura cortada, 100 de ~250 campos si se corta en la 2.ª página."""
    from generate_js import venue_key
    rows, pages, whole = [], 1, False
    for n in range(1, 30):
        if n > pages:
            whole = True
            break
        if deadline is not None and clock() > deadline:
            break
        if not F.goto(page, F.BASE + CAMPOS_URL.format(page=n)):
            break
        got, pages = parse_campos(page.content())
        rows += got
        F.delay()
    if not rows:
        return 0
    if whole:
        conn.execute("DELETE FROM venues")
    conn.executemany("INSERT OR REPLACE INTO venues(name, norm, address, city, surface, kind, code) VALUES (?,?,?,?,?,?,?)",
                     [(r[0], venue_key(r[0]), *r[1:]) for r in rows])
    conn.commit()
    return len(rows)


# Lo de una vez al día que hace cada carril (run_passes, extras_turn). Las competiciones nuevas y el directorio
# de campos son de la temporada entera, no de unos grupos: los mira el bot de siempre (una página y unas pocas al
# día), y si los mirara también el de mayores serían el doble de páginas por lo mismo. Las fichas de los equipos
# (update_directorio) son de los grupos de cada pasada: cada carril, las de los suyos.
EXTRAS = {"principal": ("competiciones", "campos", "directorio"), "mayores": ("directorio",)}


def dry_hours(since, now):
    """Las horas desde `since` (el drySince de source_health, ISO) hasta `now`; 0 sin él o si no se entiende."""
    try:
        return max(0.0, (now - _aware(datetime.fromisoformat(since))).total_seconds() / 3600)
    except (TypeError, ValueError):
        return 0.0


def update_groups(conn, season_id, today=None, now=None):
    """Recorre los grupos de la federación de la temporada en curso, con el plazo global
    (budget_seconds) contado desde aquí, antes de abrir el navegador. Con FIFLP_CATS
    ('benjamin,prebenjamin', 'alevin', 'infantil,cadete,juvenil'), solo los de esas categorías, que son de
    un solo carril (categorias.carril_de: si no, ValueError antes de pedir nada); sin ella, los del carril
    principal (categorias.CARRILES: prebenjamín, benjamín y alevín, lo que leía el bot antes de que la base
    tuviera otras), nunca los de las mayores, que lee su carril (carril-mayores.yml). Los de las demás
    categorías conservan su entrada de data-health.json (cada pasada lo reescribe entero). Al acabar, el
    veredicto de la pasada (pasada_sana) en data-health.json, con la racha de pasadas secas contada hasta
    `now` (UTC; por defecto, la hora de ahora): el de su carril y su racha, en su parte del informe
    (source_health, `carril`), sin tocar la del otro."""
    from categorias import parse_categories, carril_de, categorias_del_carril
    text = os.environ.get("FIFLP_CATS", "").strip()
    cats = parse_categories(text) if text else categorias_del_carril("principal")
    # Un solo carril por pasada (ValueError antes de abrir el navegador). Su veredicto y sus notas van a su parte
    # de data-health.json (source_health: el principal, runHealth y run, como siempre; los demás, en
    # carriles.<carril>), y sus extras de una vez al día son los suyos (EXTRAS).
    carril = carril_de(cats)
    every = fiflp_groups(conn, season_id)
    groups = fiflp_groups(conn, season_id, categories=cats)
    for group in every:
        if group not in groups:
            source_health.carry(group[1], group[2])
    if not groups:
        source_health.set_run_health([], carril=carril)       # nada que leer: sana
        return
    deadline = clock() + budget_seconds()
    from migrate_actas_schema import migrate
    migrate(conn)                 # fiflp_acta, players.fiflp_id, delegados
    # Los equipos entrados dos veces en un grupo (un retirado del calendario con el nombre de la
    # federación, antes de group_team_names), en todos los grupos, se lean o no en esta pasada.
    for group_id, code, _ in every:
        if merge_twin_teams(conn, group_id, log=lambda line, code=code: print(f"  {code}: {line.strip()}")):
            conn.commit()
        if merge_renamed_teams(conn, group_id, log=lambda line: print(f"  {line.strip()}")):     # ya lleva el código
            conn.commit()
    today = today or date.today()
    print(f"\nFederación (FIFLP): {len(groups)} grupos, plazo de {budget_seconds() / 60:g} min", flush=True)
    pending = {code: url for _, code, url in groups}
    try:
        run = _with_browser(lambda page, F: run_passes(page, F, conn, season_id, groups, today, pending,
                                                       deadline=deadline, extras=EXTRAS[carril], carril=carril),
                            deadline=deadline)
    except Exception as e:      # sin navegador o FIFLP caída: se informa, no se tumba el run
        print(f"  ! la federación no se pudo consultar: {e}")
        for code, url in pending.items():
            source_health.record(code, url, "error", e)
        # Solo ese motivo: sus grupos no se llegaron a pedir (no es que la federación no los sirviera). Sin
        # racha seca: en rojo ya.
        reasons, dry = veredicto({}, 0, interrumpida=str(e) or type(e).__name__), False
    else:
        # Una pasada seca (ningún grupo leído) es una IP frenada desde la primera página: en rojo solo si
        # la racha dura más de pasada_sana.LIMITE_SECA_HORAS.
        dry = seca(run["estados"], run["previstos"])
        since = source_health.dry_since(carril) if dry else None
        hours = dry_hours(since, _aware(now or datetime.now(timezone.utc))) if since else 0
        reasons = veredicto(run["estados"], run["previstos"], run["vacias"], horas_seca=hours)
        if dry and not reasons:
            print(f"  Pasada seca: ningún grupo leído (racha de {hours:.1f} h)", flush=True)
    if reasons:
        print("  ! pasada en rojo: " + "; ".join(reasons), flush=True)
    source_health.set_run_health(reasons, now=now, dry=dry, carril=carril)


def _with_browser(work, deadline=None):
    """Abre Chromium y llama a work(page, F) con el scraper de la federación: los lectores de
    fetch_fiflp_2425 con la carga de fiflp_carga (espera a lo que el lector necesita, sin los 2,5 s
    fijos, y pausa FIFLP_DELAY), y los reintentos, la espera del freno (la primera y sus sondeos) y las
    páginas cortados en `deadline` (en clock(), el reloj de los plazos).

    Sin lo ajeno a la federación ni imágenes desde el lanzamiento (fiflp_render.fiflp_launch_args), sin
    page.route: una ruta desactiva la caché HTTP y cada página volvía a pedir sus ~20 scripts y sus hojas
    (~45-52 peticiones por página; así, ~5 tras la primera). Una sola página (un solo contexto) para
    toda la pasada: la caché es por contexto. Lo que se pide otra vez en la pasada (reintentos, la otra
    página del freno, recargas) pide su documento a la red (fiflp_render.goto): la federación los guarda
    5 min."""
    import fetch_fiflp_2425
    from fiflp_carga import Federacion
    from playwright.sync_api import sync_playwright
    F = Federacion(fetch_fiflp_2425, deadline, clock=clock)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=fiflp_launch_args())
        page = browser.new_page(user_agent=(
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"))
        page.set_default_timeout(30000)
        try:
            return work(page, F)
        finally:
            browser.close()


def _codes(rows, limit=12):
    names = [code for _, code, _ in rows]
    return ", ".join(names[:limit]) + (f" y {len(names) - limit} más" if len(names) > limit else "")


def _mark_db():
    """update.yml solo sube futbolbase.db si cambia algún data-*.js. Lo que el bot guarda para sí en la
    base sin publicarlo (que un grupo recién activado ya tuvo su primera pasada completa) se perdería en
    una pasada sin cambios, y la siguiente, desde la base de main, repetiría la lectura completa: el
    fichero FIFLP_DB_MARK (lo pone update.yml, fuera del repositorio) le dice que la suba también
    entonces. Sin la variable (en local, en las pruebas), nada."""
    path = os.environ.get("FIFLP_DB_MARK")
    if path:
        with open(path, "w", encoding="utf-8") as f:
            f.write("update_fiflp: fiflp_full_pending\n")


def results_digest(conn, group_id):
    """Los resultados de un grupo (partido y marcador), para saber si una lectura los cambió (scorers_due)."""
    return conn.execute(
        """SELECT count(*), group_concat(id || ':' || home_score || '-' || away_score) FROM
           (SELECT id, home_score, away_score FROM matches WHERE group_id=? AND home_score IS NOT NULL
            AND away_score IS NOT NULL ORDER BY id)""", (group_id,)).fetchone()


def scorers_due(conn, group_id, check, today, now, changed=False):
    """¿Se leen los goleadores de un grupo tras su calendario (run_passes)? Lo barato, sin estado nuevo (la
    base y la comprobación publicada `check`):
      - nada jugado: no (update_goleadores no pediría nada);
      - la lectura cambió resultados (`changed`), el grupo no tiene goleadores o tiene un acta nueva (con
        código, del partido jugado, sin importar y sin intentar: la federación ya la cuenta en los suyos):
        sí;
      - un cerrado (is_closed): no (nada cambia);
      - si no, una vez al día: sí si su última comprobación correcta es de otro día (hora de Canarias) o no
        la hay. Un grupo no prioritario se lee cada uno o varios días: casi siempre. Un prioritario (cada
        6 h, o cada pasada mientras está caliente): en la primera lectura del día y cuando cambia algo."""
    if not conn.execute("SELECT 1 FROM matches WHERE group_id=? AND home_score IS NOT NULL LIMIT 1",
                        (group_id,)).fetchone():
        return False
    if changed or not conn.execute("SELECT 1 FROM scorers WHERE group_id=? LIMIT 1", (group_id,)).fetchone():
        return True
    if conn.execute(
            """SELECT 1 FROM matches WHERE group_id=? AND fiflp_acta IS NOT NULL AND home_score IS NOT NULL
               AND acta_tries=0 AND (cod_acta IS NULL OR acta_recheck=1 OR cod_acta <> fiflp_acta) LIMIT 1""",
            (group_id,)).fetchone():
        return True
    if is_closed(conn, group_id, today):
        return False
    at = checked_at(check) if checked_ok(check) else None
    return at is None or local_time(at).date() < local_time(now).date()


def run_passes(page, F, conn, season_id, groups, today, pending, deadline_seconds=None, deadline=None,
               checks=None, number=None, now=None, extras=EXTRAS["principal"], carril="principal"):
    """La pasada del bot sobre una página ya abierta (inyectable en las pruebas), en el orden de
    plan_groups (el de la pasada `number`, por defecto run_number(), a la hora `now`) y con un plazo GLOBAL
    (`deadline`, en clock(); o `deadline_seconds` desde ahora; por defecto, budget_seconds(): 16 min).

    Una PASADA CORTA: la federación sirve ~15 páginas por IP y su bloqueo escala dentro
    de la pasada (~300 s, ~900 s, más que el plazo), así que F (fiflp_carga.Federacion) espera solo el
    primer freno (BRAKE_PAUSES) y, en el segundo, deja de pedir (F.blocked): ~30 páginas en ~9 min, y la
    siguiente pasada, 1-2 h después (reloj.yml) y con otra IP, sigue. Por eso cada grupo se lee COMPLETO
    antes del siguiente, para que el freno final no deje calendarios leídos sin sus goleadores ni sus
    actas (en una segunda pasada, el freno casi nunca las dejaría empezar):
      1. su clasificación y sus jornadas (scrape_group, update_group: todas las jugadas en la primera
         pasada de un grupo recién activado, fiflp_full_pending), si empieza antes de los últimos
         reserve_seconds del plazo; si no, a otra pasada (rotación sin estado);
      2. si fue bien, JUSTO DESPUÉS sus goleadores, si tocan (scorers_due: si la lectura cambió resultados,
         si hay un acta nueva o una vez al día), y sus actas pendientes (pending_actas: como mucho
         MAX_ACTAS_PER_RUN en la pasada, cada una una vez por pasada, `tried`, y MAX_ACTA_TRIES en
         total; las que ya fallaron, solo si su última comprobación es de hace un rato, retry_actas: la
         que falló una vez desde 2 h 45, las demás desde 4 h; no en cada pasada de un prioritario
         caliente), hasta el plazo; lo que el plazo o la federación
         no dejan acabar, a otra pasada
         (run.extrasDeferred).
    El orden, el de plan_groups: los prioritarios a los que les toca (calientes primero), los cerrados que
    tocan y el turno de cada nivel. Tras los prioritarios: una vez al día (extras_turn), los extras del carril
    (`extras`, de EXTRAS: los demás ni se piden ni cuentan como pendientes): las competiciones nuevas
    (check_competitions), el directorio de campos si falta alguno (update_campos) y las fichas de los equipos
    que no la tienen (update_directorio, como mucho EXTRAS_PAGES páginas); y en cada pasada,
    las actas nuevas que el final de otra dejó a medias (catch_up: como mucho CATCHUP_ACTAS páginas, con
    los goleadores del grupo). Al final de cualquier pasada que acabe sin frenar ni llegar al plazo, lo que
    no se hizo de lo de una vez al día; y lo último, los originales de las
    actas ya importadas que no lo tienen (releer_originales: como mucho RELECTURA_POR_PASADA, dentro del
    cupo de actas; run.rawBackfill), que no cuentan como grupo.

    Si la federación deja de servir páginas (F.blocked: su segundo freno, uno que no pasa o una caída), no
    se le pide nada más, esté donde esté. Los que descansan (cerrados, prioritarios al día) y los que no
    caben conservan su última comprobación en data-health.json (source_health.carry): no son un error.
    Tampoco los que la federación no sirvió por su freno («un freno no es un error»: run.unserved): un
    grupo cuyo calendario no carga (NotServed) con una señal del freno en su lectura (una página vacía o
    con un 503 o un 429, cargue o no tras sus reintentos, o una racha sin cargar que no es de URLs muertas:
    F.brakes), o con la federación bloqueada al acabarla; o uno que falló sin señal justo antes del freno
    (sin ninguna página servida entre su fallo y la señal: F.served, F.brake_marks), se pase o no el
    freno. Sin señal de freno (una URL muerta mientras el resto carga, o varias seguidas: la federación
    sirve otra página), sigue siendo un error; también si se cerró el navegador (F.closed: no es la
    federación); un fallo de los datos (lectura, update_group), como siempre. La hora de los prioritarios
    leídos se publica siempre (plan.timed, source_health.record): de ella sale cuándo les vuelve a tocar. Las
    notas de la pasada, a la parte de `carril` de data-health.json (source_health.note_run)."""
    start = clock()
    if deadline is None:
        deadline = start + (budget_seconds() if deadline_seconds is None else deadline_seconds)
    reserve = min(reserve_seconds(), max(0.0, deadline - start) / 4)
    last_start = deadline - reserve                 # ningún grupo empieza después
    checks = source_health.previous_groups() if checks is None else checks
    number = run_number() if number is None else number
    now = _aware(now or datetime.now(timezone.utc))
    plan = plan_groups(conn, groups, checks, today, number, now=now)
    extras_due = extras_turn(number)
    wanted = tuple(extras)
    # Lo que dice el registro de los extras: el de siempre en el carril principal.
    extras_label = "competiciones y directorio" if "competiciones" in wanted else "directorio"
    mine = [c for _, c, _ in plan.order if c in plan.priority]
    hot = ", ".join(f"{c} ({why})" for c, why in plan.hot.items())
    fresh = [c for _, c, _ in plan.fresh]
    closed_resting = [c for _, c, _ in plan.resting if c not in fresh]
    print(f"  Pasada {number} (turno {number % ROTATION_PASSES}, época {number // ROTATION_PASSES}): "
          f"{len(mine)} de equipos prioritarios primero ({', '.join(mine) or '—'}"
          + (f"; calientes: {hot}" if hot else "") + ")"
          + (f", {len(fresh)} al día descansa{'n' if len(fresh) > 1 else ''} ({', '.join(fresh)})" if fresh else "")
          + f"; {len(plan.order)} por refrescar, {len(closed_resting)} cerrados descansan"
          + (f"; hoy, {extras_label}" if extras_due and wanted else ""), flush=True)
    stamp = lambda: now + timedelta(seconds=clock() - start)     # la hora de cada comprobación
    # La federación no sirve páginas (su segundo freno, fiflp_carga.BRAKE_PAUSES; o BLOCKED_AFTER seguidas
    # sin cargar, tras sus reintentos): bloquea o se ha caído. No se le pide nada más en esta pasada; lo que
    # falta, a la siguiente.
    blocked = lambda: bool(getattr(F, "blocked", False))
    closed = lambda: bool(getattr(F, "closed", False))      # el navegador cayó: no es la federación
    # Lo que F cuenta del freno (fiflp_carga.Federacion; las federaciones de prueba, lo que tengan).
    brake_signals = lambda: getattr(F, "brakes", 0)
    paused = lambda: getattr(F, "paused", 0.0)
    served = lambda: getattr(F, "served", None)
    pages_before = getattr(F, "pages", None)
    full = full_read_pending(conn)
    results, stamps, deferred = {}, {}, []
    vacias = []                         # los de una jornada leída vacía que la base tiene (JornadaVacia)
    # Sin federación por su freno: conservan su última comprobación (run.unserved). suspects: los que
    # fallaron sin señal de freno, con las páginas servidas hasta su fallo (si no sirve ninguna más antes
    # de la señal del freno, también eran el freno).
    unserved, suspects = [], {}
    # Actas y goleadores: MAX_ACTAS_PER_RUN actas en toda la pasada, cada una una vez (tried); cut, los
    # grupos cuyos goleadores o actas el plazo o la federación no dejaron acabar.
    cut, tried, unloaded, budget = [], set(), set(), MAX_ACTAS_PER_RUN
    shows = {}                          # ¿qué enseña el calendario? (calendar_shows, calendar_check)
    selects = {"seen": 0, "of": 0, "groups": {}}     # los desplegables de grupos vistos (group_select)
    extras_done = set()

    def note(code, notes):
        if notes:
            print(f"  [{code}] " + ", ".join(notes))
            results[code][1] = f"{results[code][1]}; " + ", ".join(notes)

    def scorers(group_id, code, url, notes):
        """Los goleadores del grupo; False si la federación no sirvió su página."""
        try:
            n = update_goleadores(page, F, conn, group_id, url)
        except Exception as e:
            conn.rollback()
            notes.append(f"goleadores: {e}")
            return True
        if n:
            notes.append(f"{n} goleadores")
        return n is not None

    def complete(group, changed):
        """Lo que completa un grupo leído bien, antes que el siguiente: sus goleadores, si tocan
        (scorers_due), y sus actas pendientes, hasta el plazo; cut, si quedó algo de eso sin hacer."""
        nonlocal budget
        group_id, code, url = group
        if clock() > deadline or blocked():
            cut.append(code)
            return
        notes, loaded = [], True
        # Las que ya fallaron, solo al ritmo de sus lecturas por edad (retry_actas), no en cada pasada.
        retry = retry_actas(checks.get(code), now)
        if scorers_due(conn, group_id, checks.get(code), today, now, changed):
            loaded = scorers(group_id, code, url, notes)
        if clock() <= deadline and not blocked():
            try:
                done, read = import_actas(page, F, conn, group_id, budget, deadline, tried=tried,
                                          unloaded=unloaded, retry=retry)
                budget -= read
                if read:
                    notes.append(f"{done}/{read} actas")
            except Exception as e:
                conn.rollback()
                notes.append(f"actas: {e}")
        # Cortado: sus goleadores sin servir, o actas pendientes sin pedir (el cupo de actas de la pasada, el
        # plazo, la federación frenada) o que no cargaron.
        if not loaded or any(mid not in tried or mid in unloaded for mid, _ in pending_actas(conn, group_id, retry)):
            cut.append(code)
        note(code, notes)

    def read(group):
        """Clasificación y jornadas de un grupo y, si fue bien, lo que lo completa (complete). Si no empieza
        antes de last_start, o la federación ya no sirve, a otra pasada (deferred). Uno que la federación no
        sirve por su freno, también a otra pasada (unserved), sin escribir nada de él ni marcarlo como
        error."""
        group_id, code, url = group
        if clock() > last_start or blocked():
            deferred.append(group)
            return
        print(f"  [{code}]" + (" (primera pasada: todas las jornadas)" if group_id in full else ""), flush=True)
        stamps[code], brakes, before = stamp(), brake_signals(), results_digest(conn, group_id)
        try:
            raw_standings, raw_rounds = scrape_group(page, F, url, stored_rounds(conn, group_id), today,
                                                     full=group_id in full, check=shows, selects=selects)
            status, msg = update_group(conn, group_id, code, raw_standings, raw_rounds)
            if status == "ok" and group_id in full:
                conn.execute("DELETE FROM fiflp_full_pending WHERE group_id=?", (group_id,))
                conn.commit()
                _mark_db()
        except NotServed as e:          # la federación no sirvió: ¿su freno, el plazo o el grupo?
            conn.rollback()
            if (brake_signals() > brakes or blocked()) and not closed():
                unserved.append(group)
                print(f"    sin federación: a otra pasada ({e})")
                return
            if clock() > deadline:
                deferred.append(group)
                print(f"    plazo agotado: a otra pasada ({e})")
                return
            status, msg = "error", e
            print(f"    ! error: {e}")
            suspects[code] = (group, served())
        except JornadaVacia as e:       # sin escribir nada del grupo; el veredicto de la pasada lo nombra
            conn.rollback()
            status, msg = "error", e
            print(f"    ! error: {e}")
            vacias.append(code)
        except Exception as e:          # un grupo que falla no tumba a los demás
            conn.rollback()
            status, msg = "error", e
            print(f"    ! error: {e}")
        results[code] = [status, msg]
        if status == "ok":
            complete(group, results_digest(conn, group_id) != before)

    def daily(rows, label):
        """Los extras del carril (`wanted`): las competiciones nuevas (una página), el directorio de campos si
        falta alguno de la temporada y las fichas de los equipos de `rows` que no la tienen (como mucho
        EXTRAS_PAGES páginas), lo que no se haya hecho ya en esta pasada."""
        if clock() > deadline or blocked() or set(wanted) <= extras_done:
            return
        print(f"\n  {label}", flush=True)
        if "competiciones" in wanted and "competiciones" not in extras_done:
            extras_done.add("competiciones")
            try:
                check_competitions(page, F, conn, season_id, today)
            except Exception as e:
                print(f"  ! competiciones: {e}")
        # Hecho solo si se leyó: en la pasada de los extras (antes del turno) aún no están los campos de los
        # calendarios que se leen después, y al final de la pasada se mira otra vez (si no, el directorio
        # esperaría al día siguiente).
        if "campos" in wanted and "campos" not in extras_done and clock() <= deadline and not blocked():
            try:
                if missing_venues(conn, season_id):
                    extras_done.add("campos")
                    print(f"  Campos: {update_campos(page, F, conn, deadline)} en el directorio de la federación")
            except Exception as e:
                extras_done.add("campos")
                conn.rollback()
                print(f"  ! campos: {e}")
        if "directorio" in wanted and "directorio" not in extras_done and clock() <= deadline and not blocked():
            extras_done.add("directorio")
            try:
                cards, fields = update_directorio(page, F, conn, season_id, rows, deadline, pages=EXTRAS_PAGES)
                if cards or fields:
                    print(f"  Directorio: {cards} fichas de equipo y {fields} de campo")
            except Exception as e:
                conn.rollback()
                print(f"  ! directorio: {e}")

    def catch_up():
        """Lo que el segundo freno dejó a medias en otra pasada (el último grupo de cada una): las actas
        nuevas (new_actas) de los grupos que no son de los prioritarios de esta pasada ni de los
        CATCHUP_SKIP primeros de los demás (esos las leen tras su calendario), las de los partidos más
        recientes primero, con sus goleadores si tocan (scorers_due: con un acta nueva, tocan), como mucho
        CATCHUP_ACTAS páginas. Sin su calendario (lo tiene, o lo tendrá, su lectura)."""
        nonlocal budget
        rows = {g[0]: g for g in groups}
        soon = {c for _, c, _ in [g for g in plan.order if g[1] not in plan.priority][:CATCHUP_SKIP]}
        waiting = [rows[gid] for gid, _ in new_actas(conn, rows) if rows[gid][1] not in plan.priority | soon]
        left = CATCHUP_ACTAS
        if not waiting or left <= 0 or budget <= 0 or clock() > deadline or blocked():
            return
        print("\n  Actas nuevas de otras pasadas", flush=True)
        for group_id, code, url in waiting:
            if left <= 0 or budget <= 0 or clock() > deadline or blocked():
                break
            notes = []
            if scorers_due(conn, group_id, checks.get(code), today, now):
                left -= 1
                scorers(group_id, code, url, notes)
            if left > 0 and clock() <= deadline and not blocked():
                try:
                    done, n = import_actas(page, F, conn, group_id, min(left, budget), deadline, tried=tried,
                                           unloaded=unloaded)
                    budget, left = budget - n, left - n
                    if n:
                        notes.append(f"{done}/{n} actas")
                except Exception as e:
                    conn.rollback()
                    notes.append(f"actas: {e}")
            if notes:
                print(f"  [{code}] " + ", ".join(notes))

    # Los prioritarios que tocan; después, una vez al día, las competiciones y el directorio, y las actas
    # nuevas que quedaron a medias; después, los demás.
    after_priority = True
    for group in plan.order:
        if after_priority and group[1] not in plan.priority:
            after_priority = False
            if extras_due:
                daily(plan.order, f"{extras_label.capitalize()} (una vez al día)")
            catch_up()
        read(group)
    if after_priority:
        if extras_due:
            daily(plan.order, f"{extras_label.capitalize()} (una vez al día)")
        catch_up()
    # Si sobra pasada (ni el segundo freno ni el plazo), lo que no se hizo de eso.
    refreshed = [g for g in plan.order if g[1] in results]
    daily(refreshed, extras_label.capitalize())
    # Lo último, con lo que sobre de plazo y de cupo de actas: los originales de las ya importadas
    # (releer_originales; sin plazo o con la federación bloqueada no pide nada, pero dice cuántas quedan).
    # No es un grupo: ni cuenta en results ni en el veredicto de la pasada.
    backfill = None
    try:
        backfill = releer_originales(page, F, conn, season_id, [g[0] for g in groups], budget, deadline,
                                     tried=tried)
    except Exception as e:
        conn.rollback()
        print(f"  ! originales de las actas: {e}")
    if backfill:
        budget -= backfill[0]
        print(f"  Originales de las actas: {backfill[0]} releídas, quedan {backfill[1]}", flush=True)
    # Los grupos nuevos de lo visto en los desplegables de grupos (sin páginas de más): un fallo, impreso;
    # data-health.json se queda con los de antes (source_health.begin los arrastra).
    try:
        fresh_groups = new_groups(selects["groups"], season_groups(conn, season_id), source_health.new_groups(),
                                  today, competition_names(conn, season_id))
        source_health.set_new_groups(fresh_groups)
        if fresh_groups:
            print("  Grupos nuevos en la federación: " + "; ".join(
                f"{g['competitionName']}, {g['name']} ({g['id']})" for g in fresh_groups), flush=True)
    except Exception as e:
        print(f"  ! grupos nuevos: {e}")
    elapsed, idle = clock() - start, paused()
    pages = getattr(F, "pages", None)
    pages = pages - pages_before if pages is not None and pages_before is not None else None
    print(f"  Pasada: {len(results)} grupos en {elapsed / 60:.1f} min"
          + (f" ({pages} páginas, {(elapsed - idle) / pages:.1f} s cada una)" if pages else "")
          + (f", {idle / 60:.1f} de ellos en pausa por el freno" if round(idle / 60, 1) else ""), flush=True)
    if blocked():
        print("  ! el navegador se ha cerrado" if closed() else "  ! la federación no sirve páginas",
              ": nada más en esta pasada", sep="", flush=True)
    if deferred:
        print(f"  Rotación: {len(deferred)} grupos, a otra pasada ({_codes(deferred)})", flush=True)
    if shows:
        others = ", ".join(f"{k}: {v}" for k, v in sorted(shows.items()) if k != "same")
        print(f"  Calendario (diagnóstico): en {shows.get('same', 0)} de {sum(shows.values())} grupos enseña los "
              "partidos de la jornada seleccionada, iguales que en su página" + (f" ({others})" if others else ""),
              flush=True)
    if cut:
        why = "sin federación" if blocked() else "plazo agotado" if clock() > deadline else "páginas sin cargar"
        print(f"  ({why}: las actas y los goleadores de {len(cut)} "
              f"grupos, en otra pasada: {', '.join(cut[:12])}{' y más' if len(cut) > 12 else ''})")
    # Un calendario que no cargó sin señal de freno justo antes de una (ninguna página servida entre su
    # fallo y la señal: un 503 tras otro hasta que la racha se ve) también era el freno, se pasara o no.
    # Las federaciones sin brake_marks (las de prueba de antes): el bloqueo final es la señal.
    marks = getattr(F, "brake_marks", None)
    if marks is None:
        marks = [served()] if blocked() and served() is not None else []
    for code, (group, mark) in suspects.items():
        if mark in marks:
            results.pop(code, None)
            unserved.append(group)
    if unserved:
        unserved.sort(key=plan.order.index)
        many = len(unserved) > 1
        print(f"  Sin federación: {len(unserved)} grupo{'s' if many else ''} conserva{'n' if many else ''} su "
              f"última comprobación, a otra pasada ({_codes(unserved)})", flush=True)
    for group_id, code, url in groups:
        if code in results:
            source_health.record(code, url, *results[code], now=stamps[code],
                                 publish_time=code in plan.timed and results[code][0] == "ok")
        else:
            source_health.carry(code, url)     # descansa, no cupo o no se sirvió: su última comprobación
        pending.pop(code, None)
    pauses = getattr(F, "pauses", 0)
    # La nube del runner (fiflp_carga.nube: la federación no sirve a los de AWS desde el 13/11/2026), si se
    # sabe; las páginas muertas (las que no cargan aunque la federación sirve otras) y el runner rechazado
    # desde la primera página, si los hubo. Para cruzarlos con los frenos en data-health.json.
    cloud = getattr(F, "cloud", None)
    cloud = cloud if cloud in ("azure", "aws") else None
    dead = getattr(F, "dead", 0)
    source_health.note_run({
        "pass": number, "groups": len(groups), "refreshed": len(results),
        "priority": mine, **({"hot": dict(plan.hot)} if plan.hot else {}), "fresh": fresh,
        "resting": closed_resting, "deferred": [c for _, c, _ in deferred],
        "unserved": [c for _, c, _ in unserved], "extrasDeferred": cut,
        "seconds": round(clock() - start), **({"pages": pages} if pages else {}),
        **({"extras": sorted(extras_done)} if extras_done else {}), **({"blocked": True} if blocked() else {}),
        **({"calendarShows": dict(sorted(shows.items()))} if shows else {}),
        **({"groupSelects": {"seen": selects["seen"], "of": selects["of"]}} if selects["of"] else {}),
        **({"rawBackfill": {"read": backfill[0], "left": backfill[1]}} if backfill else {}),
        **({"pauses": pauses, "resumed": getattr(F, "resumed", 0),
            "brakeAfter": list(getattr(F, "brake_after", []))} if pauses else {}),
        **({"cloud": cloud} if cloud else {}), **({"deadPages": dead} if dead else {}),
        **({"refusedRunner": True} if getattr(F, "refused_runner", False) else {})}, carril=carril)
    print(f"  Federación: {round((clock() - start) / 60, 1)} min de {round((deadline - start) / 60, 1)}", flush=True)
    # Para el veredicto (pasada_sana), tras pasar los sospechosos a unserved: previstos, los que la pasada
    # intentó (leídos, sin servir por el freno y aplazados por plazo; los que descansan, no).
    return {"estados": {code: result[0] for code, result in results.items()},
            "previstos": len(results) + len(unserved) + len(deferred), "vacias": vacias}


def update_directorio(page, F, conn, season_id, groups, deadline=None, pages=None):
    """team_seasons de los equipos de la temporada en curso que no la tienen (el directorio de su
    grupo, fiflp_detalle.parse_directorio, con el nombre de la base) y venue_details de sus campos
    que no la tienen (parse_campo). Es lo que baja el carril del histórico (historico.yml) de las temporadas
    pasadas, para los grupos que van apareciendo (la Segunda Fase). Como mucho `pages` páginas (None:
    hasta el plazo). Devuelve (fichas, campos)."""
    from datetime import date as _date
    from fetch_fiflp_detalle import CAMPO_URL, DIRECTORIO_URL
    from fiflp_detalle import parse_campo, parse_directorio
    from import_fiflp_detalle import migrate as migrate_detalle
    migrate_detalle(conn)
    cards = fields = asked = 0
    full = lambda: (deadline is not None and clock() > deadline) or (pages is not None and asked >= pages)
    for group_id, code, url in groups:
        if full():
            break
        teams = [r[1] for r in stored_standings(conn, group_id)]
        have = {r[0] for r in conn.execute(
            """SELECT t.name FROM team_seasons ts JOIN teams t ON t.id=ts.team_id WHERE ts.season_id=?""",
            (season_id,))}
        if not teams or all(t in have for t in teams):
            continue
        ids = fiflp_ids(url)
        season = re.search(r"CodTemporada=(\d+)", url)
        if not ids or not season:
            continue
        asked += 1
        if not F.goto(page, F.BASE + DIRECTORIO_URL.format(season=season.group(1), comp=ids[0], grupo=ids[1])):
            continue
        rows = parse_directorio(page.content())
        F.delay()
        names = name_map([r["team"] for r in rows], teams)
        for r in rows:
            name = names.get(clean_team_name(r["team"]))
            if name not in teams or name in have:
                continue
            tid = get_or_create_team(conn, name)
            conn.execute(
                """INSERT OR REPLACE INTO team_seasons(team_id, season_id, fiflp_code, fiflp_name, crest_url, shirt,
                       shorts, socks, venue_code, venue_name, surface) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (tid, season_id, r.get("codequipo"), r.get("team"), r.get("crest"), r.get("shirt"), r.get("shorts"),
                 r.get("socks"), r.get("venue_code"), r.get("venue"), r.get("surface")))
            cards += 1
        conn.commit()
    codes = [c for (c,) in conn.execute(
        """SELECT DISTINCT ts.venue_code FROM team_seasons ts WHERE ts.season_id=? AND ts.venue_code IS NOT NULL
           AND ts.venue_code NOT IN (SELECT code FROM venue_details)""", (season_id,))]
    for c in codes:
        if full():
            break
        asked += 1
        if not F.goto(page, F.BASE + CAMPO_URL.format(code=c)):
            continue
        f = parse_campo(page.content())
        F.delay()
        if not f:
            continue
        conn.execute(
            """INSERT OR REPLACE INTO venue_details(code, name, lat, lon, address, city, province, postal_code,
                   surface, photo, fenced, doping_room, referee_room, internet, teams, training, fetched)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (f["code"], f["name"], f["lat"], f["lon"], f["address"], f["city"], f["province"], f["postal_code"],
             f["surface"], f["photo"], *[None if f[k] is None else int(f[k]) for k in
                                         ("fenced", "doping_room", "referee_room", "internet")],
             json.dumps(f["teams"], ensure_ascii=False), json.dumps(f["training"], ensure_ascii=False),
             _date.today().isoformat()))
        fields += 1
    conn.commit()
    return cards, fields
