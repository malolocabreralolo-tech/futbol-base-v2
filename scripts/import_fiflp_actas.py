"""Import a fiflp_actas_<season>_raw.json into the DB.

Idempotent: for each acta whose match is reconciled, DELETE the prior rows from
appearances/match_events/match_staff_all for that match and re-insert (match_staff
es una vista de match_staff_all: migrate_compactar.py). Unmatched
actas are appended to scripts/fiflp_actas_unmatched.json (deduplicated by
cod_acta key).

El bot (fetch_futbolaspalmas.py) llama a import_changed_raws: importa cada
scripts/fiflp_actas_<S>_raw.json (benjamín y prebenjamín) y cada
scripts/fiflp_actas_<S>_alevin_raw.json (alevín, aparte: actas_lotes.py) que haya
cambiado desde la última vez (sha1 por fichero en la tabla raw_imports), por
temporada y el de siempre antes que el de alevín, con solo las actas leídas
aplanadas (las descargan el carril del histórico, historico.yml, y actas-federacion.yml).

CLI: python3 scripts/import_fiflp_actas.py path/to/raw.json [--db futbolbase.db]
"""
import hashlib
import json
import os
import re
import sqlite3
import sys
import unicodedata

try:
    from scripts.acta_reconciler import reconcile_acta, _contradicts, same_round_and_score
    from scripts.fiflp_acta import clean_scorer, scorer_minute
    from scripts.migrate_actas_schema import STAFF_KINDS
    from scripts import actas_lotes
    from scripts.migrate_identidad import nombre_base, norm_sin_id, poner_claves
    from scripts.escritura import escribir_atomico
except ImportError:
    # Direct CLI run (`python3 scripts/import_fiflp_actas.py`): sys.path[0] is
    # scripts/, so the `scripts.` package is not importable. Add the repo root.
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from scripts.acta_reconciler import reconcile_acta, _contradicts, same_round_and_score
    from scripts.fiflp_acta import clean_scorer, scorer_minute
    from scripts.migrate_actas_schema import STAFF_KINDS
    from scripts import actas_lotes
    from scripts.migrate_identidad import nombre_base, norm_sin_id, poner_claves
    from scripts.escritura import escribir_atomico

UNMATCHED_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fiflp_actas_unmatched.json")


# ---------------------------------------------------------------------------
# Player helpers
# ---------------------------------------------------------------------------

def _norm_player(name: str) -> str:
    """Accent-strip, uppercase, collapse whitespace — canonical player key."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    s = re.sub(r"\s+", " ", s).strip().upper()
    return s


def _tiene_identidades(conn) -> bool:
    return {"team_id", "season_id", "ordinal", "clave"} <= {r[1] for r in conn.execute("PRAGMA table_info(players)")}


def _tiene_grafias(conn) -> bool:
    """¿Tiene la base la tabla de las grafías de los jugadores con id (migrate_identidad.asegurar_esquema)? Una base
    de antes no la tiene: se importa igual, sin apuntarlas."""
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='grafias_con_id'").fetchone() is not None


def _apuntar_grafia(conn, cod_acta: int, fiflp_id: int, nombre: str, pid: int) -> None:
    """Si el acta trae al jugador con id `fiflp_id` (su fila, `pid`) con un nombre normalizado distinto del de su
    fila, lo apunta en grafias_con_id: la fila se queda con el de su primera lectura, y la identidad sin id del
    equipo que se llama como hoy lo llama la federación tiene que poder ser de él (identidad.resolver, U0)."""
    norm = _norm_player(nombre or "")
    (norm_name,) = conn.execute("SELECT norm_name FROM players WHERE id=?", (pid,)).fetchone()
    if norm and norm != nombre_base(norm_name):
        conn.execute("INSERT OR IGNORE INTO grafias_con_id(cod_acta, fiflp_id, norm) VALUES (?, ?, ?)",
                     (cod_acta, fiflp_id, norm))


def _fiflp_id(valor):
    """El id de la federación de una fila del acta, o None (los raws traen None, '' o 0 sin id)."""
    return int(valor) if valor not in (None, "", 0) else None


def _get_or_create_player(conn, name: str, fiflp_id: int = None, team_id: int = None, season_id: int = None,
                          ordinal: int = 1, categoria: str = None) -> int:
    """La identidad de acta del jugador (docs/identidad.md), creándola si falta.

    Con id de la federación: la fila de ese id (el mismo niño de prebenjamín a benjamín), en cualquier
    equipo y temporada; nueva con 'NOMBRE', o 'NOMBRE#id' si otra fila ya tiene ese nombre. Nunca se le
    pone el id a una fila que no lo tenía ni se devuelve la de otro id por el nombre.
    Sin id: la fila sin id de (nombre normalizado, equipo, temporada, ordinal), con norm_name
    'NOMBRE@<equipo>.<temporada>' ('#n' si es el n-ésimo homónimo de la alineación); en infantil, cadete y
    juvenil (`categoria`, la del grupo del partido), además la categoría: 'NOMBRE@<equipo>.<temporada>.CADETE'
    (migrate_identidad.norm_sin_id), para que nunca sea la fila de un niño de prebenjamín, benjamín o alevín
    sin id del mismo nombre, club y temporada. Sin equipo o temporada no se puede saber cuál es: error, nunca
    un pegado por nombre."""
    norm = _norm_player(name)
    if fiflp_id is not None:
        r = conn.execute("SELECT id FROM players WHERE fiflp_id=? ORDER BY id LIMIT 1", (fiflp_id,)).fetchone()
        if r:
            return r[0]
        clave, n = norm, 1
        while conn.execute("SELECT 1 FROM players WHERE norm_name=?", (clave,)).fetchone():
            clave = f"{norm}#{fiflp_id}" if n == 1 else f"{norm}#{fiflp_id}.{n}"
            n += 1
        return conn.execute("INSERT INTO players(full_name, norm_name, fiflp_id) VALUES(?, ?, ?)",
                            (name, clave, fiflp_id)).lastrowid
    if team_id is None or season_id is None:
        raise ValueError(f"un jugador sin id de la federación ({name!r}) necesita equipo y temporada: "
                         "sin ellos se pegaría por el nombre a otro niño")
    if not _tiene_identidades(conn):
        raise RuntimeError("players no tiene las columnas de las identidades de acta: "
                           "migrate_identidad.asegurar_esquema(conn) antes de importar")
    # El primero del nombre guarda el ordinal vacío, como la migración (migrate_identidad.separar).
    ordinal = ordinal if ordinal and ordinal > 1 else None
    clave = norm_sin_id(norm, team_id, season_id, ordinal, categoria)
    r = conn.execute("SELECT id FROM players WHERE norm_name=?", (clave,)).fetchone()
    if r:
        return r[0]
    pid = conn.execute("INSERT INTO players(full_name, norm_name, team_id, season_id, ordinal) VALUES (?,?,?,?,?)",
                       (name, clave, team_id, season_id, ordinal)).lastrowid
    # Su clave pública, una vez y con el nombre del equipo de hoy: un renombre no la cambia.
    poner_claves(conn, [pid])
    return pid


def _clave_dorsal(dorsal, orden):
    """Orden de los homónimos de una alineación: el dorsal más bajo primero; sin dorsal, detrás, por orden
    de aparición (la misma que migrate_identidad._clave_dorsal)."""
    return (dorsal is None, dorsal if dorsal is not None else 0, orden)


def _ordinales(lineups: dict, team_of: dict) -> dict:
    """{(lado, posición en la alineación): ordinal} de los jugadores sin id: 1 si es el único de su nombre
    normalizado en la alineación de su equipo; si no, 1, 2, 3… por _clave_dorsal."""
    grupos: dict = {}
    orden = 0
    for side in ("home", "away"):
        for i, p in enumerate(lineups.get(side) or []):
            if _fiflp_id(p.get("fiflp_id")) is None:
                grupos.setdefault((team_of[side], _norm_player(p["name"])), []).append(
                    (_clave_dorsal(p.get("dorsal"), orden), (side, i)))
            orden += 1
    out = {}
    for lista in grupos.values():
        for rango, (_, pos) in enumerate(sorted(lista), start=1):
            out[pos] = rango
    return out


ANON_NORM = "#SIN NOMBRE PUBLICADO"


def _anonymous_player(conn) -> int:
    """La fila única de «jugador sin nombre publicado» (full_name vacío)."""
    r = conn.execute("SELECT id FROM players WHERE norm_name=?", (ANON_NORM,)).fetchone()
    if r:
        return r[0]
    return conn.execute("INSERT INTO players(full_name, norm_name) VALUES('', ?)", (ANON_NORM,)).lastrowid


def _team_id_by_side(conn, mid: int, side: str) -> int:
    col = "home_team_id" if side == "home" else "away_team_id"
    return conn.execute(f"SELECT {col} FROM matches WHERE id=?", (mid,)).fetchone()[0]


# ---------------------------------------------------------------------------
# Core import logic for a single acta
# ---------------------------------------------------------------------------

def _clear_acta_rows(conn, mid: int) -> None:
    """Delete every acta-derived row of a match (appearances/events/staff; match_staff es su vista)."""
    conn.execute("DELETE FROM appearances  WHERE match_id=?", (mid,))
    conn.execute("DELETE FROM match_events WHERE match_id=?", (mid,))
    conn.execute("DELETE FROM match_staff_all WHERE match_id=?", (mid,))


# Los cuatro cargos de match_staff, con el nombre que les da el acta: para las actas leídas antes de
# que se guardara el cuerpo técnico entero (staff.all_*).
LEGACY_ROLES = STAFF_KINDS
_REFEREE_ROLE = re.compile(r"^(Árbitro/a Principal|Árbitro/a Asistente\s*\d*|Asistente\s*\d*|"
                           r"Cuarto/a Árbitro/a|Cuarto Árbitro|Informador/a|Informador)\s+(.+)$")


def staff_rows(acta: dict) -> list:
    """[(lado o None, cargo, nombre)] de todo el cuerpo técnico y los árbitros del acta."""
    staff = acta.get("staff") or {}
    rows = []
    for line in staff.get("referees") or []:
        m = _REFEREE_ROLE.match(line.strip())
        if m:
            rows.append((None, m.group(1), m.group(2).strip()))
        elif line.strip():
            rows.append((None, "Árbitro/a", line.strip()))
    if not rows and staff.get("referee"):
        rows.append((None, LEGACY_ROLES["referee"], staff["referee"]))
    for side in ("home", "away"):
        lines = staff.get(f"all_{side}")
        if lines is None:          # acta leída antes del cuerpo técnico entero
            delegates = staff.get(f"delegates_{side}") or {}
            lines = [[LEGACY_ROLES[k], v] for k, v in (("delegate_field", delegates.get("campo")),
                                                        ("delegate_team", delegates.get("equipo")),
                                                        ("coach", staff.get(f"coach_{side}"))) if v]
        rows += [(side, role, name) for role, name in lines]
    return rows


def _import_one(conn, cod_acta: int, acta: dict, mid: int = None) -> bool:
    """Import one parsed acta into the DB. Returns True if reconciled.

    `mid` may be precomputed by the caller (import_raw reconciles first for
    duplicate detection); when None, it is resolved here.
    """
    if mid is None:
        mid = reconcile_acta(conn, acta.get("header") or {})
    if not mid:
        return False

    # If this acta was previously assigned to a DIFFERENT match (reconciliation
    # changed between runs), clear the stale assignment and its stale rows —
    # otherwise the old match would keep publishing obsolete lineups.
    for (old_mid,) in conn.execute(
        "SELECT id FROM matches WHERE cod_acta=? AND id<>?", (cod_acta, mid)
    ).fetchall():
        _clear_acta_rows(conn, old_mid)
        conn.execute("UPDATE matches SET cod_acta=NULL WHERE id=?", (old_mid,))
        print(f"  ! cleared stale cod_acta={cod_acta} from match {old_mid} "
              f"(acta now reconciles to match {mid})")

    # Mark the match with its acta code
    conn.execute("UPDATE matches SET cod_acta=? WHERE id=?", (cod_acta, mid))

    # Idempotency: wipe prior rows for this match before re-inserting
    _clear_acta_rows(conn, mid)
    # Las grafías de esta acta, también: las de su última lectura (migrate_identidad.GRAFIAS).
    grafias = cod_acta is not None and _tiene_grafias(conn)
    if grafias:
        conn.execute("DELETE FROM grafias_con_id WHERE cod_acta=?", (cod_acta,))

    # Insert appearances and build name -> (player_id, team_id) map. ord: el orden del acta (local,
    # visitante y los que solo salen en los sucesos), que desempata la alineación publicada.
    # La identidad sin id es de un equipo y una temporada: las del partido; y en infantil, cadete y juvenil, de
    # su categoría (la del grupo: categoria_sin_id), para no caer en la fila de un niño de las pequeñas.
    home_id, away_id, season_id, categoria = conn.execute(
        "SELECT m.home_team_id, m.away_team_id, g.season_id, c.name FROM matches m JOIN groups g ON g.id=m.group_id "
        "LEFT JOIN categories c ON c.id=g.category_id WHERE m.id=?", (mid,)).fetchone()
    team_of = {"home": home_id, "away": away_id}
    lineups = acta.get("lineups") or {}
    ordinal = _ordinales(lineups, team_of)
    name_to_pid: dict = {}
    norm_to_pids: dict = {}     # (lado, nombre normalizado) -> [(player_id, team_id)] en el orden del acta
    order = 0
    for side in ("home", "away"):
        team_id = team_of[side]
        for i, p in enumerate(lineups.get(side) or []):
            fid = _fiflp_id(p.get("fiflp_id"))
            pid = _get_or_create_player(conn, p["name"], fid, team_id, season_id,
                                        1 if fid is not None else ordinal[(side, i)], categoria=categoria)
            if fid is not None and grafias:
                _apuntar_grafia(conn, cod_acta, fid, p["name"], pid)
            name_to_pid[(side, p["name"])] = (pid, team_id)
            norm_to_pids.setdefault((side, _norm_player(p["name"])), []).append((pid, team_id))
            conn.execute(
                """INSERT INTO appearances
                       (match_id, team_id, player_id, dorsal, role, goals, yellow, red, ord)
                   VALUES (?, ?, ?, ?, ?, 0, 0, 0, ?)""",
                (mid, team_id, pid, p.get("dorsal"), p["role"], order),
            )
            order += 1

    # Insert events and bump appearance counters
    # pair_idx -> first event id (for sub_in/sub_out linking)
    event_id_by_pair: dict = {}

    for ev in acta.get("events") or []:
        side = ev["side"]
        # Los raws leídos antes de que el lector quitara la marca «(')» o «(60'+1)» la traen pegada al
        # nombre: fuera, y el minuto de la marca si el evento no lo tenía.
        minute = ev.get("minute") if ev.get("minute") is not None else scorer_minute(ev.get("player_name"))
        ev = {**ev, "player_name": clean_scorer(ev.get("player_name")) or None, "minute": minute}
        if not ev.get("player_name"):
            # Gol de un niño cuyo nombre la federación no publica: queda en la
            # cronología con un jugador «sin nombre» (sin aparición ni ficha).
            if ev["kind"] == "goal" and side in ("home", "away"):
                conn.execute(
                    """INSERT INTO match_events(match_id, team_id, player_id, kind, minute, goal_type, pair_id)
                       VALUES (?, ?, ?, 'goal', ?, ?, NULL)""",
                    (mid, _team_id_by_side(conn, mid, side), _anonymous_player(conn), ev.get("minute"),
                     ev.get("goal_type")))
            continue
        key = (side, ev["player_name"])

        # El mismo nombre que uno de la alineación de su lado salvo tildes o mayúsculas: es él. Con dos o
        # más así, el último, como con el nombre exacto (name_to_pid se queda con el último).
        if key not in name_to_pid and norm_to_pids.get((side, _norm_player(ev["player_name"]))):
            name_to_pid[key] = norm_to_pids[(side, _norm_player(ev["player_name"]))][-1]

        # Player in event but not in lineup (e.g. scorer who was unlisted sub): la identidad sin id de su
        # equipo y temporada (los goleadores vienen sin id), nunca la de otro niño por el nombre.
        if key not in name_to_pid:
            team_id = _team_id_by_side(conn, mid, side)
            pid = _get_or_create_player(conn, ev["player_name"], None, team_id, season_id, categoria=categoria)
            order += conn.execute(
                """INSERT OR IGNORE INTO appearances
                       (match_id, team_id, player_id, dorsal, role, goals, yellow, red, ord)
                   VALUES (?, ?, ?, NULL, 'sub', 0, 0, 0, ?)""",
                (mid, team_id, pid, order),
            ).rowcount
            name_to_pid[key] = (pid, team_id)

        pid, team_id = name_to_pid[key]
        kind = ev["kind"]

        # Determine pair_id for sub_in/sub_out pairs
        pair_id = None
        pair_idx = ev.get("pair_idx")
        if pair_idx is not None:
            other = event_id_by_pair.get(pair_idx)
            if other is not None:
                pair_id = other

        cur = conn.execute(
            """INSERT INTO match_events
                   (match_id, team_id, player_id, kind, minute, goal_type, pair_id)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (mid, team_id, pid, kind, ev.get("minute"), ev.get("goal_type"), pair_id),
        )
        new_id = cur.lastrowid

        # Record first event of a pair; link second event's pair_id backward
        if pair_idx is not None:
            if pair_idx not in event_id_by_pair:
                # This is the first event of the pair
                event_id_by_pair[pair_idx] = new_id
            else:
                # This is the second event; update the first to point back
                conn.execute(
                    "UPDATE match_events SET pair_id=? WHERE id=?",
                    (new_id, event_id_by_pair[pair_idx]),
                )

        # Bump appearance counters. Un gol en propia puerta no es gol del
        # jugador (suma al rival): queda en match_events, pero no en su ficha.
        if kind == "goal" and ev.get("goal_type") == "own":
            pass
        elif kind == "goal":
            conn.execute(
                "UPDATE appearances SET goals=goals+1 WHERE match_id=? AND player_id=?",
                (mid, pid),
            )
        elif kind == "yellow":
            conn.execute(
                "UPDATE appearances SET yellow=yellow+1 WHERE match_id=? AND player_id=?",
                (mid, pid),
            )
        elif kind == "red":
            conn.execute(
                "UPDATE appearances SET red=red+1 WHERE match_id=? AND player_id=?",
                (mid, pid),
            )

    # Todo el cuerpo técnico y los árbitros, con el cargo que pone el acta. El árbitro principal, los
    # entrenadores y los delegados salen de aquí también en match_staff (su vista).
    conn.execute("DELETE FROM match_staff_all WHERE match_id=?", (mid,))
    for i, (side, role, name) in enumerate(staff_rows(acta)):
        conn.execute("INSERT INTO match_staff_all(match_id, team_id, role, name, ord) VALUES (?,?,?,?,?)",
                     (mid, _team_id_by_side(conn, mid, side) if side else None, role, name, i))
    fill_from_header(conn, mid, acta.get("header") or {})

    return True


def fill_from_header(conn, mid: int, header: dict) -> None:
    """El campo y la hora del acta en el partido si el calendario no los traía (los partidos de
    futbolaspalmas de 2025-26 no tienen campo), y el código del campo en la federación."""
    venue = (header.get("venue") or "").strip()
    if venue:
        conn.execute("UPDATE matches SET venue=? WHERE id=? AND (venue IS NULL OR venue='')", (venue, mid))
    kickoff = (header.get("time") or "").strip()
    if re.fullmatch(r"\d{1,2}:\d{2}", kickoff) and kickoff not in ("0:00", "00:00"):
        conn.execute("UPDATE matches SET time=? WHERE id=? AND (time IS NULL OR time='')", (kickoff.zfill(5), mid))
    code = header.get("venue_code")
    if code:
        conn.execute("UPDATE matches SET venue_code=? WHERE id=?", (int(code), mid))


def repair_added_time(conn, folder: str = None) -> int:
    """Reimporta (_import_one) las actas ya importadas cuyos goles traen el minuto del descuento
    pegado al nombre («(60'+1) PEREZ, ANA»: un jugador falso en la plantilla), si la base tiene
    alguno de esos jugadores; al final borra los que se quedan sin uso. Devuelve cuántas actas."""
    if not conn.execute("SELECT 1 FROM players WHERE full_name LIKE '(%''+%' LIMIT 1").fetchone():
        return 0
    folder = folder or SCRIPTS_DIR
    fixed = 0
    for name, _season, _lote in actas_lotes.raw_files(folder):
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            raw = json.load(f)
        for cod, acta in raw.items():
            if not isinstance(acta, dict) or not str(cod).isdigit():
                continue
            if not any("'" in (e.get("player_name") or "") and "+" in (e.get("player_name") or "")
                       for e in acta.get("events") or []):
                continue
            row = conn.execute("SELECT id FROM matches WHERE cod_acta=?", (int(cod),)).fetchone()
            if row and _import_one(conn, int(cod), acta, row[0]):
                fixed += 1
    if fixed:
        prune_players(conn)
        conn.commit()
    return fixed


def backfill_from_raws(conn, folder: str = None) -> int:
    """fill_from_header de todas las actas ya importadas (matches.cod_acta), leyendo los raws:
    para las importadas antes de que el acta completara campo y hora. Devuelve cuántas mira."""
    folder = folder or SCRIPTS_DIR
    seen = 0
    for name, _season, _lote in actas_lotes.raw_files(folder):
        with open(os.path.join(folder, name), encoding="utf-8") as f:
            raw = json.load(f)
        for cod, acta in raw.items():
            if not isinstance(acta, dict) or not str(cod).isdigit():
                continue
            row = conn.execute("SELECT id FROM matches WHERE cod_acta=?", (int(cod),)).fetchone()
            if row:
                fill_from_header(conn, row[0], acta.get("header") or {})
                seen += 1
    return seen


# ---------------------------------------------------------------------------
# Unmatched log helpers
# ---------------------------------------------------------------------------

def _load_unmatched() -> dict:
    if not os.path.exists(UNMATCHED_PATH):
        return {}
    with open(UNMATCHED_PATH, encoding="utf-8") as f:
        return json.load(f)


def _save_unmatched(d: dict) -> None:
    escribir_atomico(UNMATCHED_PATH, json.dumps(d, ensure_ascii=False, indent=2, sort_keys=True))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def _purge_orphan_cod_actas(conn, raw: dict, also_known=()) -> int:
    """NULL out matches.cod_acta (and drop their stale acta rows) when the
    acta no longer exists in the raw being imported (ni en `also_known`: las
    claves de los raws del otro lote de la misma temporada, actas_lotes; las de
    alevín van aparte y un raw de benjamín no las deja huérfanas, ni al revés).

    Scoped to the seasons covered by the raw's headers, so importing one
    season's raw never touches other seasons' assignments. Assumes the raw is
    the COMPLETE harvest for its season(s).

    Y solo en lo que el raw cubre de verdad: las temporadas cerradas (en la que
    está en curso el bot importa actas en cada pasada, update_fiflp, y un raw de
    las tandas nunca las tiene todas) y las categorías de sus actas
    (categorias.category_of de la competición): un raw con solo las de alevín no
    deja sin acta a los partidos de benjamín. Nunca las que leyó el bot por el
    código que da la federación en la jornada (cod_acta = fiflp_acta, desde
    2026-27): no salen de ningún raw, y cuando su temporada se archive un raw
    parcial (una tanda, una competición) que se reimporte las borraría.
    """
    try:
        from scripts.categorias import category_of
        from scripts.migrate_actas_schema import column_exists
    except ImportError:
        from categorias import category_of
        from migrate_actas_schema import column_exists
    season_ids, categories = set(), set()
    for acta in raw.values():
        header = acta.get("header") or {}
        s = (header.get("season") or "").replace("/", "-")
        if not s:
            continue
        r = conn.execute("SELECT id FROM seasons WHERE name=? AND is_current=0", (s,)).fetchone()
        if r:
            season_ids.add(r[0])
            categories.add(category_of(header.get("competition")))
    if not season_ids:
        return 0
    known = set()
    for k in list(raw.keys()) + list(also_known):
        try:
            known.add(int(k))
        except (TypeError, ValueError):
            pass
    qmarks = ",".join("?" * len(season_ids))
    # Un acta sin categoría reconocible (cabeceras antiguas) deja la purga como estaba, sin filtro.
    by_category = "" if None in categories else \
        f" AND upper(c.name) IN ({','.join('?' * len(categories))})"
    by_bot = " AND (m.fiflp_acta IS NULL OR m.cod_acta <> m.fiflp_acta)" \
        if column_exists(conn, "matches", "fiflp_acta") else ""
    rows = conn.execute(
        f"""SELECT m.id, m.cod_acta
              FROM matches m
              JOIN groups g ON g.id=m.group_id
              JOIN categories c ON c.id=g.category_id
             WHERE g.season_id IN ({qmarks}) AND m.cod_acta IS NOT NULL{by_category}{by_bot}""",
        tuple(season_ids) + (() if None in categories else tuple(sorted(categories))),
    ).fetchall()
    cleared = 0
    for mid, cod in rows:
        if cod not in known:
            _clear_acta_rows(conn, mid)
            conn.execute("UPDATE matches SET cod_acta=NULL WHERE id=?", (mid,))
            print(f"  ! orphan cod_acta={cod} on match {mid} (acta no longer in raw) — cleared")
            cleared += 1
    return cleared


def flattened(acta) -> bool:
    """Un acta leída aplanada (fiflp_render.FLATTEN_JS + fiflp_acta; trae
    `consistent`). Las leídas con acta_parser, sin aplanar, traen marcadores y
    minutos mal descifrados: las tandas de actas las vuelven a descargar, y
    hasta entonces se quedan como estén en la base."""
    return isinstance(acta, dict) and "consistent" in acta


def import_raw(conn, raw_path: str, only=None, owned=None) -> dict:
    """Read raw_path JSON and import each acta into conn.

    `only(acta)`: si se da, solo se importan las actas que lo cumplen; las demás
    cuentan en "skipped" y no se tocan (tampoco se purgan: siguen en el raw).
    `owned`: {(competición, grupo) de la federación: grupo de la base} de los
    grupos creados desde la federación (fiflp_groups). Sus actas las importa
    import_fiflp_grupos por su cod_acta: aquí cuentan en "owned", salen de las
    sin partido y no se reconcilian; y ningún acta de otro grupo cae en sus
    partidos (el de liga de los mismos equipos que una final).
    Returns {"matched": int, "unmatched": int, "duplicates": int,
    "orphans_cleared": int, "skipped": int}. Commits the connection after processing all actas.
    Unmatched actas are written to fiflp_actas_unmatched.json (by cod_acta key).
    Two actas reconciling to the same match are reported as duplicates (first
    one wins, the rest are skipped with a warning). Matches holding a cod_acta
    that no longer exists in the raw (same seasons) get it cleared.
    """
    with open(raw_path, encoding="utf-8") as f:
        raw = json.load(f)

    matched = 0
    unmatched = 0
    duplicates = 0
    skipped = 0
    fixed = 0
    um = _load_unmatched()
    claimed = {}  # match_id -> cod_acta that claimed it in this run

    orphans_cleared = _purge_orphan_cod_actas(conn, raw, also_known=actas_lotes.sibling_raw_keys(raw_path))

    owned = owned or {}
    owned_groups = set(owned.values())
    from_owned = 0
    votes = {}       # grupo de la federación -> {grupo de la base: actas}
    first, pending = [], []
    for cod_acta_str, acta in raw.items():
        if only is not None and not only(acta):
            skipped += 1
            continue
        if _fed_group(acta) in owned:
            from_owned += 1
            um.pop(str(cod_acta_str), None)
            continue
        mid = reconcile_acta(conn, acta.get("header") or {})
        if not mid:
            pending.append((cod_acta_str, acta))
            continue
        gid = conn.execute("SELECT group_id FROM matches WHERE id=?", (mid,)).fetchone()[0]
        first.append((cod_acta_str, acta, mid, gid))
        fed = _fed_group(acta)
        if fed and gid not in owned_groups:
            votes.setdefault(fed, {}).setdefault(gid, 0)
            votes[fed][gid] += 1
    major = {fed: _majority(v) for fed, v in votes.items()}
    # Los grupos creados desde la federación, sembrados con su grupo de la federación: sin esto, la
    # protección de abajo sale de los votos de sus propias actas, que aquí no se reconcilian, y un acta
    # de liga de los mismos equipos caería en el partido de una final.
    major.update(owned)
    owner = {gid: fed for fed, gid in major.items() if gid}
    gol = _gol_entries(raw_path)
    official = {gid: gol[fed] for fed, gid in major.items() if gid and fed in gol}
    fixes = {}       # grupo de la base -> {partido: marcador del acta}
    unsure = {}      # grupo de la base -> {partido: acta incoherente de otro marcador}

    for cod_acta_str, acta, mid, gid in first:
        cod_acta = int(cod_acta_str)
        # Casada por nombres en un grupo que no es el de su grupo de la federación, o que es el
        # de otro grupo de la federación (el acta de una copa con el partido de liga de los
        # mismos equipos): a la segunda pasada. Tampoco en un grupo creado desde la federación.
        fed = _fed_group(acta)
        if gid in owned_groups or (fed and ((major.get(fed) and major[fed] != gid)
                                            or owner.get(gid) not in (None, fed))):
            pending.append((cod_acta_str, acta))
            continue
        prev = claimed.get(mid)
        if prev is not None and prev != cod_acta:
            duplicates += 1
            print(f"  ! DUPLICATE: acta {cod_acta} reconciles to match {mid} "
                  f"already claimed by acta {prev} in this run — skipped")
            continue
        claimed[mid] = cod_acta
        _propose_fix(conn, fixes, gid, mid, acta)
        _propose_unsure(conn, unsure, gid, mid, acta)
        _import_one(conn, cod_acta, acta, mid=mid)
        matched += 1

    # Segunda pasada: las que no casaron por nombres ('BECERRIL VALKYRIAS, C.D.' frente a
    # 'Valkyrias Bec.'), dentro del grupo de la base de su grupo de la federación. Un acta
    # coherente manda sobre un marcador mal leído del calendario (un 16-0 guardado como 6-0).
    known = {int(k) for k in raw if str(k).isdigit()}
    in_group, more_official = reconcile_in_groups(conn, raw_path, pending, votes, exclude=owned_groups)
    official.update(more_official)
    for cod_acta_str, acta in pending:
        cod_acta = int(cod_acta_str)
        mid, fix = in_group.get(cod_acta_str, (None, False))
        held = conn.execute("SELECT cod_acta FROM matches WHERE id=?", (mid,)).fetchone() if mid else None
        if (not mid or claimed.get(mid) not in (None, cod_acta)
                or (held and held[0] not in (None, cod_acta) and held[0] in known)):
            unmatched += 1
            um[str(cod_acta_str)] = {"header": (acta.get("header") or {}), "reason": "no candidate match"}
            continue
        claimed[mid] = cod_acta
        gid = conn.execute("SELECT group_id FROM matches WHERE id=?", (mid,)).fetchone()[0]
        if fix:
            fixes.setdefault(gid, {})[mid] = (acta["header"]["home_score"], acta["header"]["away_score"])
        _propose_unsure(conn, unsure, gid, mid, acta)
        _import_one(conn, cod_acta, acta, mid=mid)
        um.pop(str(cod_acta_str), None)
        matched += 1

    # Huecos del calendario: un acta coherente sin partido, de un grupo claro, cuyo cruce no
    # existe en ese grupo (LZ12 2024-25 tenía 90 de sus 132 partidos), crea el suyo.
    left = [(c, a) for c, a in pending if str(c) in um]
    added = fill_gaps(conn, raw_path, left, votes, claimed)
    for cod_acta_str in added:
        um.pop(str(cod_acta_str), None)
        unmatched -= 1
        matched += 1

    # Los marcadores de las actas y la clasificación oficial, grupo a grupo, sin alejar nunca
    # el grupo de su clasificación (fiflp_tables.settle).
    from fiflp_tables import official_rows, settle
    tables = 0
    for gid, group_fixes in fixes.items():
        entry = official.get(gid)
        choice = settle(conn, gid, group_fixes, official_rows(conn, gid, entry) if entry else None)
        fixed += len(group_fixes) if "fixes" in choice else 0
        tables += choice.startswith("official")
    # Y después, uno a uno, los de las actas incoherentes que acercan el grupo a su clasificación.
    for gid, proposals in unsure.items():
        fixed += unsure_fixes(conn, gid, proposals)

    # En temporadas cerradas, la jornada «en curso» de cada grupo con actas, la última.
    for (gid,) in conn.execute(f"SELECT DISTINCT group_id FROM matches WHERE id IN ({','.join('?' * len(claimed))})",
                               list(claimed)).fetchall() if claimed else []:
        _last_round(conn, gid)

    conn.commit()
    _save_unmatched(um)
    return {
        "matched": matched,
        "unmatched": unmatched,
        "duplicates": duplicates,
        "orphans_cleared": orphans_cleared,
        "skipped": skipped,
        "scores_fixed": fixed,
        "official_tables": tables,
        "gaps_filled": len(added),
        "owned": from_owned,
    }


def _fed_group(acta):
    e = acta.get("enumeration") or {}
    return (str(e["comp_id"]), str(e["grupo"])) if e.get("comp_id") and e.get("grupo") else None


def _gol_entries(raw_path):
    """{grupo de la federación: su entrada del raw de goleadores de la temporada}."""
    m = RAW_FILE.match(os.path.basename(raw_path))
    path = os.path.join(os.path.dirname(os.path.abspath(raw_path)), f"fiflp_goleadores_{m.group(1)}_raw.json") if m else ""
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return {(str(e["comp"]), str(e["grupo"])): e for e in json.load(f).values()}


def _propose_fix(conn, fixes, gid, mid, acta):
    """Un acta coherente casada con un partido de otro marcador (un 1-11 guardado como 1-1, la
    cifra que perdía la ofuscación antigua) propone el suyo; lo decide fiflp_tables.settle."""
    h = acta.get("header") or {}
    if not acta.get("consistent") or h.get("home_score") is None or h.get("away_score") is None:
        return
    row = conn.execute("SELECT home_score, away_score FROM matches WHERE id=?", (mid,)).fetchone()
    if row and tuple(row) != (h["home_score"], h["away_score"]):
        fixes.setdefault(gid, {})[mid] = (h["home_score"], h["away_score"])


def _propose_unsure(conn, unsure, gid, mid, acta):
    """Un acta incoherente casada con un partido de otro marcador: candidata para unsure_fixes."""
    if acta.get("consistent"):
        return
    row = conn.execute("SELECT home_score, away_score FROM matches WHERE id=?", (mid,)).fetchone()
    if row and row[0] is not None and any(s != tuple(row) for s in _scores(acta)):
        unsure.setdefault(gid, {})[mid] = acta


def _like(sample, value, kind):
    """La jornada o la fecha de un partido nuevo con la forma de las del grupo."""
    if kind == "jornada":
        return f"Jornada {value}" if str(sample or "").startswith("Jornada ") else str(value)
    d, m, y = value.split("-") if value and re.match(r"^\d{2}-\d{2}-\d{4}$", value) else (None, None, None)
    if not d:
        return value or ""
    if re.match(r"^\d{2}/\d{2}$", sample or ""):
        return f"{d}/{m}"
    if re.match(r"^\d{4}-\d{2}-\d{2}$", sample or ""):
        return f"{y}-{m}-{d}"
    return value


def fill_gaps(conn, raw_path, left, votes, claimed):
    """[cod_acta] de las actas que crean su partido: coherentes, de un grupo de la federación con
    grupo de la base claro (la mayoría de sus actas casadas), con los dos equipos en ese grupo y
    sin ningún partido de ese cruce (local y visitante) en él. Por grupo, dentro de un SAVEPOINT:
    si el grupo se aleja de su clasificación (la medida de score_deviation), se deshace; sin ningún
    equipo con el calendario completo antes (un archivo cortado, LZP1 2021-22 hasta la jornada 15 de
    26), no hay medida que empeorar y las actas coherentes se quedan. Después, las incoherentes del
    mismo grupo (su marcador no es seguro) solo si completan el calendario de algún equipo y la
    clasificación lo confirma (rows_that_fit)."""
    sys.path.insert(0, SCRIPTS_DIR)
    from fiflp_names import match_teams
    from score_deviation import group_deviation
    import import_fiflp_goleadores as G
    gol = _gol_entries(raw_path)
    by_group = {}
    for cod, acta in left:
        fed = _fed_group(acta)
        h = acta.get("header") or {}
        if not fed or not _scores(acta):
            continue
        gid = _majority(votes.get(fed, {}))
        if gid:
            by_group.setdefault((gid, fed), []).append((cod, acta))
    added = []
    for (gid, fed), actas in by_group.items():
        teams = sorted(G._db_groups_one(conn, gid))
        bridge = G.team_bridge(conn, gid, gol[fed]) if fed in gol else {}
        sample = conn.execute("SELECT jornada, date FROM matches WHERE group_id=? LIMIT 1", (gid,)).fetchone() or ("", "")
        before = group_deviation(conn, gid)
        d0 = before["dev"]
        conn.execute("SAVEPOINT huecos")
        mine = []
        for cod, acta in actas:
            if not acta.get("consistent"):
                continue
            h = acta["header"]
            names = [G.scorer_team(G.clean_team_name(h.get(side)), bridge) for side in ("home_team", "away_team")]
            loose = match_teams([n for n in names if n not in teams], teams)
            home, away = (loose.get(n, n) for n in names)
            if home not in teams or away not in teams or home == away:
                continue
            ids = [conn.execute("SELECT id FROM teams WHERE name=?", (t,)).fetchone()[0] for t in (home, away)]
            # Un cruce que ya está: se salta, salvo que todos sus partidos tengan ya su propia acta (ligas
            # en las que los mismos equipos se enfrentan más de dos veces: es otro enfrentamiento).
            if conn.execute("""SELECT 1 FROM matches WHERE group_id=? AND home_team_id=? AND away_team_id=?
                               AND (cod_acta IS NULL OR cod_acta=?)""", (gid, *ids, int(cod))).fetchone():
                continue
            cur = conn.execute("""INSERT INTO matches (group_id, jornada, date, time, home_team_id, away_team_id,
                                  home_score, away_score, venue) VALUES (?,?,?,?,?,?,?,?,?)""",
                               (gid, _like(sample[0], h.get("jornada") or "", "jornada"),
                                _like(sample[1], h.get("date"), "date"), h.get("time") or "", *ids,
                                h["home_score"], h["away_score"], h.get("venue") or ""))
            claimed[cur.lastrowid] = int(cod)
            _import_one(conn, int(cod), acta, mid=cur.lastrowid)
            mine.append(cod)
        # Con partidos nuevos: la clasificación oficial si cuadra con el calendario completado (la
        # preferida, como en fiflp_tables.settle); si no, la guardada, si no se aleja; si ninguna, fuera.
        if (mine and not _official_fits(conn, gid, gol.get(fed), d0) and before["complete"]
                and group_deviation(conn, gid)["dev"] > d0):
            conn.execute("ROLLBACK TO huecos")
            for cod in mine:
                claimed.pop(next((m for m, c in claimed.items() if c == int(cod)), None), None)
            mine = []
        conn.execute("RELEASE huecos")
        added += mine
        added += _fill_unsure(conn, gid, [(c, a) for c, a in actas if not a.get("consistent")], teams, bridge,
                              sample, claimed, gol.get(fed))
    return added


def _scores(acta):
    """Los marcadores posibles de un acta incoherente: el de su cabecera y el de su último gol."""
    h = acta.get("header") or {}
    out = []
    if h.get("home_score") is not None and h.get("away_score") is not None:
        out.append((h["home_score"], h["away_score"]))
    goals = [e.get("score") for e in acta.get("events") or [] if e.get("kind") == "goal" and e.get("score")]
    if goals and tuple(goals[-1]) not in out:
        out.append(tuple(goals[-1]))
    return out


def _fill_unsure(conn, gid, actas, teams, bridge, sample, claimed, entry):
    """Las actas incoherentes de un grupo que crean su partido: una a una, con el marcador de su
    cabecera o el de su último gol, solo si así algún equipo más tiene su calendario completo y el
    desvío con la clasificación no sube (los equipos que completa cuadran). Vueltas hasta que no
    entra ninguna más; al final, la oficial si ya cuadra con el calendario."""
    from fiflp_names import match_teams
    from score_deviation import group_deviation
    import import_fiflp_goleadores as G
    added, waiting = [], list(actas)
    while waiting:
        progress = False
        for cod, acta in list(waiting):
            h = acta["header"]
            names = [G.scorer_team(G.clean_team_name(h.get(side)), bridge) for side in ("home_team", "away_team")]
            loose = match_teams([n for n in names if n not in teams], teams)
            home, away = (loose.get(n, n) for n in names)
            if home not in teams or away not in teams or home == away:
                waiting.remove((cod, acta))
                continue
            ids = [conn.execute("SELECT id FROM teams WHERE name=?", (t,)).fetchone()[0] for t in (home, away)]
            if conn.execute("""SELECT 1 FROM matches WHERE group_id=? AND home_team_id=? AND away_team_id=?
                               AND (cod_acta IS NULL OR cod_acta=?)""", (gid, *ids, int(cod))).fetchone():
                waiting.remove((cod, acta))
                continue
            before = group_deviation(conn, gid)
            for hs, as_ in _scores(acta):
                conn.execute("SAVEPOINT incoherente")
                cur = conn.execute("""INSERT INTO matches (group_id, jornada, date, time, home_team_id, away_team_id,
                                      home_score, away_score, venue) VALUES (?,?,?,?,?,?,?,?,?)""",
                                   (gid, _like(sample[0], h.get("jornada") or "", "jornada"),
                                    _like(sample[1], h.get("date"), "date"), h.get("time") or "", *ids, hs, as_,
                                    h.get("venue") or ""))
                after = group_deviation(conn, gid)
                if after["complete"] > before["complete"] and after["dev"] <= before["dev"]:
                    claimed[cur.lastrowid] = int(cod)
                    _import_one(conn, int(cod), acta, mid=cur.lastrowid)
                    conn.execute("UPDATE matches SET home_score=?, away_score=? WHERE id=?", (hs, as_, cur.lastrowid))
                    conn.execute("RELEASE incoherente")
                    added.append(cod)
                    waiting.remove((cod, acta))
                    progress = True
                    break
                conn.execute("ROLLBACK TO incoherente")
                conn.execute("RELEASE incoherente")
        if not progress:
            break
    if added:
        _official_fits(conn, gid, entry, group_deviation(conn, gid)["dev"])
    return added


def unsure_fixes(conn, gid, proposals):
    """Los marcadores de actas incoherentes casadas con un partido de otro marcador ({partido:
    acta}): uno a uno, el de su cabecera o el de su último gol, solo si acerca el grupo a su
    clasificación (un 12-2 guardado como 2-2 cuyo acta solo llega al 11-2). Devuelve cuántos."""
    from score_deviation import group_deviation
    fixed = 0
    for mid, acta in proposals.items():
        row = conn.execute("SELECT home_score, away_score FROM matches WHERE id=?", (mid,)).fetchone()
        if not row:
            continue
        now = group_deviation(conn, gid)["dev"]
        best = min(((group_deviation(conn, gid, {mid: s})["dev"], s) for s in _scores(acta) if s != tuple(row)),
                   default=None)
        if best and best[0] < now:
            conn.execute("UPDATE matches SET home_score=?, away_score=? WHERE id=?", (*best[1], mid))
            fixed += 1
    return fixed


def _official_fits(conn, gid, entry, d0):
    """Con el calendario ya completado por las actas, ¿cuadra la clasificación oficial de la federación
    (la tabla guardada del archivo antiguo puede ser de media temporada: LZP1 2021-22 llegaba a la
    jornada 15 de 26)? Si cuadra (sus partidos jugados son los del calendario y el desvío no pasa del
    que había), la pone y devuelve True."""
    if not entry:
        return False
    from fiflp_tables import admissible, is_league, official_rows, write_table
    from score_deviation import group_deviation
    rows = official_rows(conn, gid, entry)
    if not rows or not is_league(conn, gid) or not admissible(conn, gid, rows):
        return False
    conn.execute("SAVEPOINT oficial")
    write_table(conn, gid, rows)
    if group_deviation(conn, gid)["dev"] > d0:
        conn.execute("ROLLBACK TO oficial")
        conn.execute("RELEASE oficial")
        return False
    conn.execute("RELEASE oficial")
    return True


def _last_round(conn, gid):
    """En una temporada cerrada, la jornada «en curso» del grupo es la última (con los partidos
    nuevos, LZ12 2024-25 seguía diciendo «jornada 15, final» con 22)."""
    row = conn.execute("""SELECT g.current_jornada, s.is_current FROM groups g JOIN seasons s ON s.id=g.season_id
                          WHERE g.id=?""", (gid,)).fetchone()
    if not row or row[1]:
        return
    numbers = [int(m.group(1)) for (j,) in conn.execute("SELECT DISTINCT jornada FROM matches WHERE group_id=?", (gid,))
               for m in [re.match(r"^(?:Jornada )?(\d+)$", j or "")] if m]
    current = re.match(r"^(?:Jornada )?(\d+)$", row[0] or "")
    if numbers and current and int(current.group(1)) < max(numbers):
        label = f"Jornada {max(numbers)}" if (row[0] or "").startswith("Jornada ") else str(max(numbers))
        conn.execute("UPDATE groups SET current_jornada=? WHERE id=?", (label, gid))


def _majority(v):
    """El grupo de la base de la mayoría (al menos 3 actas y dos tercios), o None."""
    if not v:
        return None
    gid, n = max(v.items(), key=lambda kv: kv[1])
    return gid if n >= 3 and n * 3 >= sum(v.values()) * 2 else None


def reconcile_in_groups(conn, raw_path, pending, votes, exclude=frozenset()):
    """({cod_acta: (match_id, corregir el marcador)}, {grupo de la base: su entrada del raw de
    goleadores}) de las actas que no casaron por nombres, buscadas en el
    grupo de la base de su grupo de la federación: el de la mayoría de sus actas ya
    casadas (al menos 3 y dos tercios) o, si no, el que casa con su entrada del raw
    de goleadores (import_fiflp_goleadores.match_group). Los nombres se traducen con
    team_bridge (la clasificación oficial) y, si no, match_teams; el partido debe
    tener esos dos equipos en ese orden y la fecha (±1 día) no puede contradecir
    el acta; el marcador tampoco, salvo que el acta sea coherente (entonces se
    propone corregir el del calendario: lo decide fiflp_tables.settle). Los
    grupos de `exclude` (los creados desde la federación) no son de nadie más."""
    sys.path.insert(0, SCRIPTS_DIR)
    from fiflp_names import match_teams
    import import_fiflp_goleadores as G
    folder = os.path.dirname(os.path.abspath(raw_path))
    m = RAW_FILE.match(os.path.basename(raw_path))
    season = m.group(1) if m else None
    row = conn.execute("SELECT id FROM seasons WHERE name=?", (season,)).fetchone() if season else None
    if not row:
        return {}, {}
    season_id = row[0]
    gol_path = os.path.join(folder, f"fiflp_goleadores_{season}_raw.json")
    gol = {}
    if os.path.exists(gol_path):
        with open(gol_path, encoding="utf-8") as f:
            gol = {(str(e["comp"]), str(e["grupo"])): e for e in json.load(f).values()}
    # Los índices de todos los lotes (el de alevín va aparte): match_group casa por las actas importadas.
    index = actas_lotes.load_merged(folder, season, "index")

    groups, bridges, out, official = {}, {}, {}, {}
    for cod, acta in pending:
        fed = _fed_group(acta)
        if not fed:
            continue
        if fed not in groups:
            gid = _majority(votes.get(fed, {}))
            if not gid and fed in gol:
                gid = G.match_group(conn, season_id, index, gol[fed])
            gid = None if gid in exclude else gid
            groups[fed] = gid
            if gid and fed in gol:
                official[gid] = gol[fed]
            if gid:
                teams = sorted(G._db_groups_one(conn, gid))
                bridge = G.team_bridge(conn, gid, gol[fed]) if fed in gol else {}
                bridges[fed] = (bridge, teams)
        gid = groups[fed]
        if not gid:
            continue
        bridge, teams = bridges[fed]
        h = acta.get("header") or {}
        names = []
        for side in ("home_team", "away_team"):
            raw_name = G.clean_team_name(h.get(side))
            names.append(G.scorer_team(raw_name, bridge) if raw_name else None)
        loose = match_teams([n for n in names if n and n not in teams], teams)
        home, away = (loose.get(n, n) if n else None for n in names)
        if home not in teams or away not in teams:
            continue
        rows = conn.execute("""SELECT m.id, t1.name, t2.name, m.date, m.home_score, m.away_score, m.jornada
            FROM matches m JOIN teams t1 ON t1.id=m.home_team_id JOIN teams t2 ON t2.id=m.away_team_id
            WHERE m.group_id=? AND t1.name=? AND t2.name=?""", (gid, home, away)).fetchall()
        # Con el acta coherente, el marcador no descarta: es el del calendario el que puede estar mal.
        consistent = bool(acta.get("consistent")) and h.get("home_score") is not None and h.get("away_score") is not None
        same = [r for r in rows if not _contradicts(h, r, check_score=not consistent)]
        if not same and not consistent:
            # Un acta incoherente del mismo cruce el mismo día (el calendario antiguo con el marcador mal
            # leído): se vincula por sus alineaciones, pero su marcador no manda.
            same = [r for r in rows if not _contradicts(h, r, check_score=False)]
        if not same:
            # La fecha del calendario antiguo no cuadra, pero la jornada y el marcador sí; con el acta
            # coherente, basta la jornada (el marcador del calendario puede estar mal: lo decide settle).
            same = [r for r in rows if same_round_and_score(h, r)
                    or (consistent and same_round_and_score(h, (*r[:4], h["home_score"], h["away_score"], r[6])))]
        if len(same) == 1:
            r = same[0]
            out[cod] = (r[0], consistent and (r[4], r[5]) != (h["home_score"], h["away_score"]))
    return out, official


# fiflp_actas_<S>_raw.json y fiflp_actas_<S>_alevin_raw.json (grupo 1, la temporada; actas_lotes).
RAW_FILE = actas_lotes.RAW_FILE
# Entra en la huella de cada raw: al cambiar la lógica de importación, subirla
# hace que el bot reimporte una vez todos los raws (7: huecos del calendario, también otro enfrentamiento del mismo cruce).
# También entra en la huella de grupos (import_fiflp_grupos.sources_digest): subirla los rehace.
IMPORT_VERSION = "11"
SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))


def owned_groups(conn, season) -> dict:
    """{(competición, grupo) de la federación: grupo de la base} de los grupos que import_fiflp_grupos
    creó en `season` (fiflp_groups): sus actas solo las importa él (import_raw con `owned`)."""
    try:
        return {(comp, grupo): gid for gid, comp, grupo in conn.execute(
            """SELECT f.group_id, f.comp, f.grupo FROM fiflp_groups f JOIN seasons s ON s.id=f.season_id
               WHERE s.name=?""", (season,))}
    except sqlite3.OperationalError:          # sin la tabla todavía
        return {}


def import_changed_raws(conn, folder: str = SCRIPTS_DIR, log=print) -> dict:
    """Importa cada fiflp_actas_<S>_raw.json y fiflp_actas_<S>_alevin_raw.json de
    `folder` que haya cambiado desde la última importación (su sha1, por fichero,
    en la tabla raw_imports), con solo las actas aplanadas (`flattened`): por
    temporada y, en cada una, el de siempre antes que el de alevín
    (actas_lotes.raw_files). Las tandas de actas (el carril del histórico, historico.yml, y actas-federacion.yml) solo
    descargan y comitean el raw; el bot lo importa en su pasada siguiente. El raw de una
    temporada que no está en la base (una archivada, hasta que la da de alta
    import_fiflp_grupos) se salta sin grabar su huella; las actas de los grupos
    creados desde la federación las importa import_fiflp_grupos (import_raw con
    `owned`). Devuelve {fichero: informe de import_raw} de los importados."""
    conn.execute("""CREATE TABLE IF NOT EXISTS raw_imports (
        path TEXT PRIMARY KEY, sha1 TEXT NOT NULL, imported_at TEXT NOT NULL)""")
    reports = {}
    for name, season, _lote in actas_lotes.raw_files(folder):
        path = os.path.join(folder, name)
        with open(path, "rb") as f:
            digest = hashlib.sha1(IMPORT_VERSION.encode() + f.read()).hexdigest()
        row = conn.execute("SELECT sha1 FROM raw_imports WHERE path=?", (name,)).fetchone()
        if row and row[0] == digest:
            continue
        if not conn.execute("SELECT 1 FROM seasons WHERE name=?", (season,)).fetchone():
            log(f"  {name}: la temporada {season} no está en la base todavía (la da de alta import_fiflp_grupos)")
            continue
        report = import_raw(conn, path, only=flattened, owned=owned_groups(conn, season))
        conn.execute("INSERT OR REPLACE INTO raw_imports(path, sha1, imported_at) VALUES (?, ?, datetime('now'))",
                     (name, digest))
        conn.commit()
        log(f"  {name}: {report['matched']} actas importadas, {report['unmatched']} sin partido, "
            f"{report['skipped']} sin aplanar (pendientes de volver a descargar); "
            f"{report['scores_fixed']} marcadores corregidos por su acta, "
            f"{report['official_tables']} clasificaciones oficiales, {report['gaps_filled']} partidos que faltaban; "
            f"{report['owned']} de grupos creados desde la federación (los importa import_fiflp_grupos)")
        reports[name] = report
    # Las actas importadas con la marca del descuento pegada al nombre («(60'+1) PEREZ, ANA»), otra vez.
    fixed = repair_added_time(conn, folder)
    if fixed:
        log(f"  {fixed} actas con el minuto del descuento pegado al goleador, reimportadas")
    return reports


def prune_players(conn, log=print) -> int:
    """Borra los jugadores que ya no salen en ninguna alineación ni suceso (los
    que dejó una importación anterior, como los «(') NOMBRE» de goles cuyo minuto
    no publicó la federación). Devuelve cuántos. Nunca la principal de una ficha
    a la que apunta otra por ficha_id (resolver_fichas la suelta y entonces sí)."""
    ficha = ("AND NOT EXISTS (SELECT 1 FROM players q WHERE q.ficha_id=players.id)"
             if any(r[1] == "ficha_id" for r in conn.execute("PRAGMA table_info(players)")) else "")
    n = conn.execute(f"""DELETE FROM players WHERE
                          NOT EXISTS (SELECT 1 FROM appearances a WHERE a.player_id=players.id)
                          AND NOT EXISTS (SELECT 1 FROM match_events e WHERE e.player_id=players.id)
                          {ficha}""").rowcount
    conn.commit()
    if n:
        log(f"  {n} jugadores sin alineaciones ni sucesos borrados")
    return n


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    if len(sys.argv) < 2:
        sys.exit("usage: import_fiflp_actas.py path/to/raw.json [--db PATH]")
    raw_path = sys.argv[1]
    db_path = "futbolbase.db"
    if "--db" in sys.argv:
        idx = sys.argv.index("--db")
        if idx + 1 >= len(sys.argv):
            sys.exit("--db requires a path argument")
        db_path = sys.argv[idx + 1]
    conn = sqlite3.connect(db_path)
    # El esquema de las actas (el compacto: migrate_compactar), antes de escribir en él.
    from scripts.migrate_actas_schema import migrate
    migrate(conn)
    m = RAW_FILE.match(os.path.basename(raw_path))
    rpt = import_raw(conn, raw_path, owned=owned_groups(conn, m.group(1)) if m else None)
    print(f"Imported {raw_path}: matched={rpt['matched']} unmatched={rpt['unmatched']} "
          f"duplicates={rpt['duplicates']} orphans_cleared={rpt['orphans_cleared']}")


if __name__ == "__main__":
    main()
