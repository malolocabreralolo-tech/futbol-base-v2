"""
SQLite database schema and helpers for futbol-base.

Tables: seasons, categories, groups, teams, standings, matches, goals, scorers.
Uses WAL mode and foreign keys. No external dependencies.
"""

import os
import sqlite3

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(PROJECT_ROOT, "futbolbase.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS seasons (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT    NOT NULL UNIQUE,
    start_year  INTEGER NOT NULL,
    end_year    INTEGER NOT NULL,
    is_current  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS categories (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT    NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS teams (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL UNIQUE,
    shield_filename TEXT
);

CREATE TABLE IF NOT EXISTS groups (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    season_id       INTEGER NOT NULL REFERENCES seasons(id),
    category_id     INTEGER NOT NULL REFERENCES categories(id),
    code            TEXT    NOT NULL,
    name            TEXT,
    full_name       TEXT,
    phase           TEXT,
    island          TEXT,
    url             TEXT,
    current_jornada TEXT,
    UNIQUE(season_id, category_id, code)
);

CREATE TABLE IF NOT EXISTS standings (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id  INTEGER NOT NULL REFERENCES groups(id),
    team_id   INTEGER NOT NULL REFERENCES teams(id),
    position  INTEGER,
    points    INTEGER,
    played    INTEGER,
    won       INTEGER,
    drawn     INTEGER,
    lost      INTEGER,
    gf        INTEGER,
    gc        INTEGER,
    gd        INTEGER,
    UNIQUE(group_id, team_id)
);

CREATE TABLE IF NOT EXISTS matches (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id      INTEGER NOT NULL REFERENCES groups(id),
    jornada       TEXT,
    date          TEXT,
    time          TEXT,
    home_team_id  INTEGER NOT NULL REFERENCES teams(id),
    away_team_id  INTEGER NOT NULL REFERENCES teams(id),
    home_score    INTEGER,
    away_score    INTEGER,
    venue         TEXT,
    UNIQUE(group_id, jornada, home_team_id, away_team_id)
);

CREATE TABLE IF NOT EXISTS goals (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    match_id      INTEGER NOT NULL REFERENCES matches(id),
    minute        INTEGER,
    player_name   TEXT,
    running_score TEXT,
    side          TEXT,
    type          TEXT
);

CREATE TABLE IF NOT EXISTS scorers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id    INTEGER NOT NULL REFERENCES groups(id),
    player_name TEXT    NOT NULL,
    team_id     INTEGER NOT NULL REFERENCES teams(id),
    goals       INTEGER,
    games       INTEGER,
    UNIQUE(group_id, player_name, team_id)
);
"""


def get_connection(db_path=None):
    """Return a connection to the SQLite database with WAL and FK enabled.

    Desde la parte D, fase 3 (docs/almacenamiento.md), futbolbase.db no está en git: se monta de sus piezas
    (base/). Si la que se pide es la de la raíz (sin ruta, la de DB_PATH), no está y sí sus piezas
    (base/piezas.json), para con un error que lo dice: sqlite3.connect crearía un fichero vacío, init_db le
    pondría tablas, base_sana lo daría por bueno y la web saldría vacía. Con otra ruta, como siempre."""
    path = db_path or DB_PATH
    # La de la raíz del repositorio (no DB_PATH: una prueba que lo cambia a una base suya la quiere creada).
    if (os.path.abspath(os.fspath(path)) == os.path.abspath(os.path.join(PROJECT_ROOT, "futbolbase.db"))
            and not os.path.exists(path) and os.path.exists(os.path.join(PROJECT_ROOT, "base", "piezas.json"))):
        raise FileNotFoundError("futbolbase.db no está montada: python3 scripts/piezas.py montar")
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(conn):
    """Create all tables if they don't exist."""
    conn.executescript(SCHEMA)
    conn.commit()


# Child tables whose rows reference matches(id). With foreign_keys=ON (see
# get_connection) they must be cleared BEFORE the matches themselves or the
# DELETE raises an IntegrityError. match_staff es una vista de match_staff_all
# desde migrate_compactar (_table_exists la salta); tabla en una base de antes.
# match_staff_all no está (tampoco antes de la compactación): un grupo con actas
# no se borra con las claves ajenas activas (docs/SP-1-actas.md).
MATCH_CHILD_TABLES = ("appearances", "match_events", "match_staff", "goals")


def _table_exists(conn, name):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def delete_group_matches(conn, group_id):
    """Delete a group's matches and every row referencing them (acta data and
    goals) first, so the DELETE is FK-safe. Does NOT commit — the caller owns
    the transaction. Mirrors the pattern in import_fiflp.py."""
    for tbl in MATCH_CHILD_TABLES:
        if _table_exists(conn, tbl):
            conn.execute(
                f"DELETE FROM {tbl} WHERE match_id IN "
                f"(SELECT id FROM matches WHERE group_id=?)",
                (group_id,),
            )
    conn.execute("DELETE FROM matches WHERE group_id=?", (group_id,))


def delete_group(conn, group_id):
    """Delete a group whole: its matches (with their acta/goal rows), its
    standings and its scorers. FK-safe, in dependency order. Does NOT commit.

    Only for groups that should never have existed — a duplicate of another
    group, typically born from a renumbered source slug. Deleting a real group
    loses data no importer will bring back."""
    delete_group_matches(conn, group_id)
    for tbl in ("standings", "scorers"):
        if _table_exists(conn, tbl):
            conn.execute(f"DELETE FROM {tbl} WHERE group_id=?", (group_id,))
    conn.execute("DELETE FROM groups WHERE id=?", (group_id,))


def existing_played_count(conn, season_id, code):
    """Partidos CON marcador ya almacenados para este (temporada, code).
    0 si el grupo aún no existe. Helper compartido por los importadores para
    el guard de NO-REGRESIÓN: solo sobrescribir un grupo cuando el scrape
    nuevo trae ESTRICTAMENTE más partidos jugados que lo ya guardado."""
    row = conn.execute(
        """SELECT COUNT(*) FROM matches m JOIN groups g ON g.id=m.group_id
           WHERE g.season_id=? AND g.code=? AND m.home_score IS NOT NULL""",
        (season_id, code),
    ).fetchone()
    return row[0] if row else 0


def get_or_create_season(conn, name, start_year, end_year, is_current=False):
    """Return the season id, creating it if needed."""
    cur = conn.execute("SELECT id FROM seasons WHERE name=?", (name,))
    row = cur.fetchone()
    if row:
        return row[0]
    cur = conn.execute(
        "INSERT INTO seasons (name, start_year, end_year, is_current) VALUES (?,?,?,?)",
        (name, start_year, end_year, int(is_current)),
    )
    conn.commit()
    return cur.lastrowid


def get_or_create_category(conn, name):
    """Return the category id, creating it if needed.

    Sin distinguir mayúsculas y, si hay dos filas que solo se diferencian en eso (la 'prebenjamin'
    que dejaba import_history.py), la del nombre canónico en mayúsculas, que es
    la que leen generate_js y los importadores. Una categoría nueva se crea en mayúsculas
    ('alevin' → 'ALEVIN')."""
    row = conn.execute(
        "SELECT id FROM categories WHERE upper(name)=upper(?) ORDER BY name<>upper(name), id LIMIT 1",
        (name,)).fetchone()
    if row:
        return row[0]
    cur = conn.execute("INSERT INTO categories (name) VALUES (?)", (name.upper(),))
    conn.commit()
    return cur.lastrowid


def _teams_key(name):
    """Clave de club (TEAMS_<temporada>; la misma en la web): identifica al CLUB.

    Import perezoso: generate_js importa db, así que hacerlo arriba sería un
    ciclo. La normalización conserva la letra de filial, de modo que 'Arucas' y
    'Arucas B' siguen siendo clubes distintos.
    """
    from generate_js import normalize_for_teams_mapping
    return normalize_for_teams_mapping(name)


def get_or_create_team(conn, name, shield_filename=None):
    """Return the team id, creating it if needed. Updates shield if provided.

    Antes de crear uno nuevo se busca el mismo club con OTRA GRAFÍA. El portal
    escribe 'Arucas CF' donde la base tiene 'Arucas', así que emparejar solo por
    nombre exacto hacía que cada scrape volviera a partir el club en dos: la
    clasificación con un nombre y el calendario con el otro, la ficha del equipo
    vacía y la clave de TEAMS_ duplicada. Manda el nombre que ya está en la
    base; para cambiarlo a propósito está el fixer de _archive.
    """
    cur = conn.execute("SELECT id FROM teams WHERE name=?", (name,))
    row = cur.fetchone()
    if row:
        if shield_filename:
            conn.execute(
                "UPDATE teams SET shield_filename=? WHERE id=?",
                (shield_filename, row[0]),
            )
        return row[0]

    clave = _teams_key(name)
    if clave:
        for tid, existente in conn.execute("SELECT id, name FROM teams").fetchall():
            if _teams_key(existente) == clave:
                if shield_filename:
                    conn.execute("UPDATE teams SET shield_filename=? WHERE id=?",
                                 (shield_filename, tid))
                return tid

    cur = conn.execute(
        "INSERT INTO teams (name, shield_filename) VALUES (?,?)",
        (name, shield_filename),
    )
    conn.commit()
    return cur.lastrowid


def get_or_create_group(conn, season_id, category_id, code, **kwargs):
    """Return the group id, creating it if needed. kwargs: name, full_name, phase, island, url, current_jornada."""
    cur = conn.execute(
        "SELECT id FROM groups WHERE season_id=? AND category_id=? AND code=?",
        (season_id, category_id, code),
    )
    row = cur.fetchone()
    if row:
        # Update fields if provided
        updates = []
        values = []
        for col in ("name", "full_name", "phase", "island", "url", "current_jornada"):
            if col in kwargs and kwargs[col] is not None:
                updates.append(f"{col}=?")
                values.append(kwargs[col])
        if updates:
            values.append(row[0])
            conn.execute(
                f"UPDATE groups SET {','.join(updates)} WHERE id=?", values
            )
        return row[0]
    cols = ["season_id", "category_id", "code"]
    vals = [season_id, category_id, code]
    for col in ("name", "full_name", "phase", "island", "url", "current_jornada"):
        if col in kwargs:
            cols.append(col)
            vals.append(kwargs[col])
    placeholders = ",".join(["?"] * len(vals))
    cur = conn.execute(
        f"INSERT INTO groups ({','.join(cols)}) VALUES ({placeholders})", vals
    )
    conn.commit()
    return cur.lastrowid
