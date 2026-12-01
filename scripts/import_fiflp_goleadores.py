#!/usr/bin/env python3
"""import_fiflp_goleadores.py — Los goleadores de temporadas pasadas que descarga
el carril del histórico (historico.yml; scripts/fiflp_goleadores_<S>_raw.json), en la base.

Cada grupo de la federación se casa con un grupo de la base de la misma
temporada (match_group):
  1. por sus actas: las del índice de la temporada (fiflp_actas_<S>_index.json,
     cod_acta → competición y grupo) ya importadas en un partido de la base; el
     grupo de la mayoría, si son al menos 3 y dos tercios;
  2. si no, por sus equipos (match_teams: uno a uno, con la letra de filial):
     los de su clasificación contra los de cada grupo de la base de la misma
     categoría; el que más comparte, si son al menos 3, dos tercios de los de
     los dos lados, y ningún otro grupo empata. Sin clasificación (una copa),
     los equipos de sus goleadores, que deben estar en el grupo.
Nunca un grupo de otra categoría (categorias.category_of de su competición): los
clubes de alevín son los de benjamín, y un grupo alevín casaba con el de benjamín
de los mismos equipos. Una competición que no se publica no casa con nada.

Solo se escriben los goleadores de un grupo de la base que no tenga ninguno o
cuyos goleadores vengan de aquí (tabla fiflp_scorer_groups): los que ya trae
futbolaspalmas se quedan, salvo en una temporada cerrada si su lista se quedó
atrás (portal_behind: la de la federación suma más goles, y no más que los
marcadores del grupo). El bot (fetch_futbolaspalmas.py) llama a
import_changed_goleadores: solo los raws cuyo sha1 no está en raw_imports.
"""
import hashlib
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fiflp_names import fed_alias, match_teams, team_key, team_score  # noqa: E402
from import_fiflp_cups_2324 import clean_team_name  # noqa: E402
from update_fiflp import write_scorers  # noqa: E402
from fiflp_tables import official_rows, settle  # noqa: E402
from categorias import category_of  # noqa: E402

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
RAW_FILE = re.compile(r"^fiflp_goleadores_(\d{4}-\d{4})_raw\.json$")
# En la huella: subirla reimporta los goleadores de todas las temporadas. 4 (1/12/2026): las listas del portal que se
# quedaron atrás (portal_behind), con la federación que ya estaba descargada.
GOLEADORES_VERSION = "4"


def _category(comp_name):
    """La categoría de la base de una competición (categorias.category_of): 'ALEVIN',
    'PREBENJAMIN', 'BENJAMIN' o None si no se publica."""
    return category_of(comp_name)


def group_category(conn, group_id):
    """'BENJAMIN', 'PREBENJAMIN' o 'ALEVIN' de un grupo de la base."""
    row = conn.execute("""SELECT upper(c.name) FROM groups g JOIN categories c ON c.id=g.category_id
                          WHERE g.id=?""", (group_id,)).fetchone()
    return row[0] if row else None


def _db_groups(conn, season_id, category):
    """{group_id: [nombres de sus equipos]} (clasificación y calendario) de la categoría."""
    out = {}
    for gid, name in conn.execute("""
        SELECT g.id, t.name FROM groups g JOIN categories c ON c.id=g.category_id
          JOIN standings s ON s.group_id=g.id JOIN teams t ON t.id=s.team_id
         WHERE g.season_id=? AND upper(c.name)=upper(?)
        UNION
        SELECT g.id, t.name FROM groups g JOIN categories c ON c.id=g.category_id
          JOIN matches m ON m.group_id=g.id JOIN teams t ON t.id IN (m.home_team_id, m.away_team_id)
         WHERE g.season_id=? AND upper(c.name)=upper(?)""", (season_id, category, season_id, category)):
        out.setdefault(gid, []).append(name)
    return out


def _db_groups_one(conn, gid):
    """Los nombres de los equipos de un grupo de la base (clasificación y calendario)."""
    return [r[0] for r in conn.execute("""
        SELECT t.name FROM standings s JOIN teams t ON t.id=s.team_id WHERE s.group_id=?
        UNION
        SELECT t.name FROM matches m JOIN teams t ON t.id IN (m.home_team_id, m.away_team_id) WHERE m.group_id=?""",
        (gid, gid))]


def _overlap(fiflp_teams, db_teams):
    """(parejas, puntuación) de los equipos de la federación en el grupo de la base,
    uno a uno (match_teams). La puntuación desempata: 'TITE, C.D. "B"' casa mejor
    con 'Tite B' que con 'CD Tite' (la letra de filial)."""
    pairs = match_teams(sorted({clean_team_name(t) for t in fiflp_teams} - {""}), db_teams)
    return len(pairs), round(sum(team_score(team_key(a), team_key(b)) for a, b in pairs.items()), 6)


def by_actas(conn, index, comp, grupo):
    """El grupo de la base de las actas de ese grupo de la federación ya importadas."""
    cods = [int(cod) for cod, e in index.items() if str(e.get("comp_id")) == str(comp) and str(e.get("grupo")) == str(grupo)]
    if not cods:
        return None
    votes = Counter()
    for i in range(0, len(cods), 500):
        chunk = cods[i:i + 500]
        for (gid,) in conn.execute(f"SELECT group_id FROM matches WHERE cod_acta IN ({','.join('?' * len(chunk))})", chunk):
            votes[gid] += 1
    if not votes:
        return None
    gid, n = votes.most_common(1)[0]
    total = sum(votes.values())
    return gid if n >= 3 and n * 3 >= total * 2 else None


def _is_cup(text):
    t = (text or "").upper()
    return any(w in t for w in ("COPA", "CAMPEON", "FINAL", "TORNEO", "CLAUSURA", "ELIMINATORIA"))


def by_teams(conn, season_id, entry):
    """Con clasificación, sus equipos deben estar en los dos lados (dos tercios de
    cada uno); sin ella (una copa: solo los equipos de sus goleadores, que no son
    todos), basta con que los de los goleadores estén en el grupo."""
    standings = [r["team"] for r in entry.get("standings") or []]
    teams = standings or sorted({r[1] for r in entry.get("scorers") or []})
    category = _category(entry.get("comp_name"))
    if len(teams) < 3 or not category:
        return None
    # Desempates (una copa insular con los mismos equipos que un grupo de su liga): el mismo tipo
    # de competición (copa o liga), el tamaño más parecido y la puntuación de los nombres.
    cup = _is_cup(entry.get("comp_name"))
    phases = dict(conn.execute("SELECT id, phase FROM groups WHERE season_id=?", (season_id,)).fetchall())
    scored = []
    for gid, db_teams in _db_groups(conn, season_id, category).items():
        n, quality = _overlap(teams, db_teams)
        if n >= 3 and n * 3 >= len(teams) * 2 and (not standings or n * 3 >= len(db_teams) * 2):
            same_kind = _is_cup(phases.get(gid)) == cup
            scored.append(((n, same_kind, -abs(len(db_teams) - len(teams)), quality), gid))
    scored.sort(reverse=True)
    if not scored or (len(scored) > 1 and scored[1][0] == scored[0][0]):
        return None
    return scored[0][1]


def by_owner(conn, season_id, entry):
    """El grupo que creó import_fiflp_grupos.py para ese grupo de la federación."""
    try:
        row = conn.execute("SELECT group_id FROM fiflp_groups WHERE season_id=? AND comp=? AND grupo=?",
                           (season_id, str(entry["comp"]), str(entry["grupo"]))).fetchone()
    except Exception:            # sin la tabla todavía
        return None
    return row[0] if row else None


def match_group(conn, season_id, index, entry):
    """El grupo de la base de un grupo de la federación: el que creó import_fiflp_grupos, el de sus
    actas o el de sus equipos, en ese orden, y siempre de la categoría de su competición. Un voto
    de otra categoría (un acta alevín que cayó en un partido de benjamín antes de que el
    reconciliador mirara la categoría) no vale: se sigue con el siguiente."""
    category = _category(entry.get("comp_name"))
    if not category:
        return None
    for find in (lambda: by_owner(conn, season_id, entry),
                 lambda: by_actas(conn, index, entry["comp"], entry["grupo"]),
                 lambda: by_teams(conn, season_id, entry)):
        gid = find()
        if gid and group_category(conn, gid) == category:
            return gid
    return None


def team_bridge(conn, group_id, entry):
    """{nombre de la federación: nombre en la base} de los equipos de un grupo ya
    casado. Primero por su fila de la clasificación oficial, que es la misma en
    las dos fuentes (puntos, partidos, victorias, empates y derrotas iguales, y
    única en los dos lados); después por el nombre (match_teams); y lo que quede,
    por el puesto. Así casan 'MUELLE MESA Y LOPEZ, U.D.' y 'Muelle Mesa Lz.' del
    archivo antiguo."""
    from fetch_futbolaspalmas import stored_standings
    db_rows = stored_standings(conn, group_id)
    fed = {clean_team_name(r.get("team")): r for r in entry.get("standings") or [] if clean_team_name(r.get("team"))}
    stats = lambda r: (r.get("pts"), r.get("j"), r.get("g"), r.get("e"), r.get("p"))
    out, used = {}, set()
    for name, row in fed.items():
        same = [d for d in db_rows if tuple(d[2:7]) == stats(row)]
        twins = [n for n, r in fed.items() if stats(r) == stats(row)]
        if len(same) == 1 and len(twins) == 1 and same[0][1] not in used:
            out[name] = same[0][1]
            used.add(same[0][1])
    rest = sorted((set(fed) | {clean_team_name(r[1]) for r in entry.get("scorers") or []}) - set(out) - {""})
    free = sorted(set(_db_groups_one(conn, group_id)) - used)
    for name, db_name in match_teams(rest, free).items():
        out[name] = db_name
        used.add(db_name)
    # Lo que sobra de los dos lados en un grupo ya casado: el nombre más parecido letra a letra
    # ('MUELLE MESA Y LOPEZ, U.D.' y 'Muelle Mesa Lz.', 'GUINIGUADA APOLINARIO' y 'Guniguada').
    import difflib
    letters = lambda t: re.sub(r"[^a-z]", "", fold(re.sub(r"\b(?:C\.?\s?[DF]|U\.?\s?D|A\.?\s?D|S\.?\s?D)\.?", " ", t.upper())))
    pairs = sorted(((difflib.SequenceMatcher(None, letters(a), letters(b)).ratio(), a, b)
                    for a in fed if a not in out for b in set(_db_groups_one(conn, group_id)) - used), reverse=True)
    for ratio, a, b in pairs:
        if ratio >= 0.5 and a not in out and b not in used:
            out[a] = b
            used.add(b)
    for name, row in fed.items():
        if name not in out:
            pick = next((d for d in db_rows if d[1] not in used and d[0] == row.get("pos")), None)
            if pick:
                out[name] = pick[1]
                used.add(pick[1])
    return out


def fold(text):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", text or "") if unicodedata.category(c) != "Mn").lower()


def scorer_team(name, bridge):
    """El nombre en la base del equipo de un goleador: la página de goleadores escribe a veces el
    nombre sin las comillas de la letra ('ATLETICO G.C. A, C.F. A' por '… C.F. "A"')."""
    clean = clean_team_name(name)
    if clean in bridge:
        return bridge[clean]
    key = lambda t: re.sub(r"\s+", " ", t.replace('"', "")).strip().upper()
    same = next((v for k, v in bridge.items() if key(k) == key(clean)), None)
    if same:
        return same
    # La letra en otro sitio ('PLAYAS DE SOTAVENTO "C", U.D. "C"' en una jornada y '… C, U.D. "C"'
    # en la clasificación): la misma clave de equipo (núcleo y letra de filial), si es única.
    hits = {v for k, v in bridge.items() if team_key(k) == team_key(clean)}
    if len(hits) == 1:
        return hits.pop()
    # Un club cuyo nombre de la federación ya se revisó a mano (fiflp_team_names.json): el de la base,
    # nunca una fila nueva con la grafía de la federación.
    return fed_alias(clean) or name


def _retired_names(conn, season_id, rows, known, words):
    """Las filas de goleadores de una temporada archivada con el equipo resuelto: el de los equipos que
    no tienen pareja en el grupo (los retirados, que no salen en la clasificación), el de un equipo de
    la base de esa temporada si casa (match_teams, con la misma letra de filial) y, si no, su nombre
    con forma de portal (pretty_name de modern_fed_name): nunca 'SAN ISIDRO B, C.D. B' en la web. Antes
    que todo eso, el de import_fiflp_grupos.ARCHIVE_NAMES, si lo tiene."""
    from activate_season import pretty_name, _filial
    from fiflp_names import modern_fed_name
    from import_fiflp_grupos import ARCHIVE_NAMES
    loose = sorted({r[1] for r in rows if r[1] not in known})
    if not loose:
        return rows
    season_teams = sorted({r[0] for r in conn.execute("""
        SELECT t.name FROM teams t JOIN standings s ON s.team_id=t.id JOIN groups g ON g.id=s.group_id
         WHERE g.season_id=?""", (season_id,))} - set(known))
    modern = {name: modern_fed_name(clean_team_name(name), words) for name in loose}
    pairs = {a: b for a, b in match_teams(sorted(set(modern.values())), season_teams).items()
             if _filial(a) == _filial(b)}
    resolved = {name: ARCHIVE_NAMES.get(m) or fed_alias(m) or pairs.get(m) or pretty_name(m) for name, m in modern.items()}
    return [(r[0], resolved.get(r[1], r[1]), *r[2:]) for r in rows]


def portal_behind(conn, group_id, entry):
    """¿La lista de goleadores del portal de un grupo de una temporada cerrada se quedó atrás? Si la de la
    federación (`entry`) suma más goles que ella y no más que los marcadores del grupo (si los pasa, no es la de
    ese grupo, o no cuadra: se queda la del portal). futbolaspalmas dejó de poner al día las listas de benjamín y
    prebenjamín de 2025-26 a mitad de temporada: 21 grupos con 3.148 goles menos que la federación (medido el
    1/12/2026), cuando la federación ya estaba descargada. En la temporada en curso, nunca: su lista la lee el bot."""
    row = conn.execute("""SELECT s.is_current FROM groups g JOIN seasons s ON s.id=g.season_id WHERE g.id=?""",
                       (group_id,)).fetchone()
    if not row or row[0]:
        return False
    fed = sum(int(r[3] or 0) for r in entry.get("scorers") or [] if len(r) > 3 and str(r[3]).isdigit())
    portal = conn.execute("SELECT coalesce(sum(goals), 0) FROM scorers WHERE group_id=?", (group_id,)).fetchone()[0]
    marcadores = conn.execute("""SELECT coalesce(sum(home_score + away_score), 0) FROM matches
                                 WHERE group_id=? AND home_score IS NOT NULL AND away_score IS NOT NULL""",
                              (group_id,)).fetchone()[0]
    return portal < fed <= marcadores


def import_raw(conn, path, log=print):
    """Escribe los goleadores de cada grupo del raw que case con uno de la base
    sin goleadores (o con los de aquí). Devuelve {escritos, sin_grupo, ya_tenían}."""
    season = RAW_FILE.match(os.path.basename(path)).group(1)
    row = conn.execute("SELECT id FROM seasons WHERE name=?", (season,)).fetchone()
    report = {"written": 0, "unmatched": 0, "kept": 0, "tables": 0, "behind": 0}
    if not row:
        return report
    season_id = row[0]
    with open(path, encoding="utf-8") as f:
        raw = json.load(f)
    # Los índices de actas de la temporada, de todos los lotes (los de alevín van aparte: actas_lotes).
    # Cada uno, una lista de {cod_acta, comp_id, grupo, jornada} o un dict por cod_acta.
    from actas_lotes import load_merged
    index = load_merged(os.path.dirname(os.path.abspath(path)), season, "index")
    conn.execute("""CREATE TABLE IF NOT EXISTS fiflp_scorer_groups (
        group_id INTEGER PRIMARY KEY, comp TEXT NOT NULL, grupo TEXT NOT NULL)""")
    # Importación perezosa: import_fiflp_grupos importa este módulo.
    from import_fiflp_grupos import ARCHIVE_SEASONS
    archived = season in ARCHIVE_SEASONS
    if archived:
        from fiflp_names import fed_words
        words = fed_words([r[1] for e in raw.values() for r in e.get("scorers") or []]
                          + [r.get("team") for e in raw.values() for r in e.get("standings") or []],
                          [r[0] for r in conn.execute("SELECT name FROM teams")])
    claimed = set()
    for key in sorted(raw):
        entry = raw[key]
        if not entry.get("ok") or not entry.get("scorers"):
            continue
        gid = match_group(conn, season_id, index, entry)
        if not gid or gid in claimed:
            report["unmatched"] += 1
            continue
        claimed.add(gid)
        # La clasificación oficial, si no aleja el grupo de su calendario (fiflp_tables.settle).
        if settle(conn, gid, {}, official_rows(conn, gid, entry)).startswith("official"):
            report["tables"] += 1
        mine = conn.execute("SELECT 1 FROM fiflp_scorer_groups WHERE group_id=?", (gid,)).fetchone()
        has = conn.execute("SELECT 1 FROM scorers WHERE group_id=? LIMIT 1", (gid,)).fetchone()
        if has and not mine:
            if not portal_behind(conn, gid, entry):
                report["kept"] += 1
                continue
            report["behind"] += 1
        teams = sorted(_db_groups_one(conn, gid))
        bridge = team_bridge(conn, gid, entry)
        rows = [(r[0], scorer_team(r[1], bridge), *r[2:]) for r in entry["scorers"]]
        if archived:
            rows = _retired_names(conn, season_id, rows, set(bridge.values()) | set(teams), words)
        write_scorers(conn, gid, rows, group_teams=teams)
        conn.execute("INSERT OR REPLACE INTO fiflp_scorer_groups(group_id, comp, grupo) VALUES (?, ?, ?)",
                     (gid, str(entry["comp"]), str(entry["grupo"])))
        report["written"] += 1
    conn.commit()
    return report


def import_changed_goleadores(conn, folder=SCRIPTS_DIR, log=print):
    """import_raw de cada fiflp_goleadores_<S>_raw.json que haya cambiado desde la
    última vez (sha1 en raw_imports). El de una temporada que no está en la base
    (una archivada, hasta que la da de alta import_fiflp_grupos) se salta sin
    grabar su huella."""
    conn.execute("""CREATE TABLE IF NOT EXISTS raw_imports (
        path TEXT PRIMARY KEY, sha1 TEXT NOT NULL, imported_at TEXT NOT NULL)""")
    reports = {}
    for name in sorted(os.listdir(folder)):
        if not RAW_FILE.match(name):
            continue
        season = RAW_FILE.match(name).group(1)
        if not conn.execute("SELECT 1 FROM seasons WHERE name=?", (season,)).fetchone():
            continue
        path = os.path.join(folder, name)
        with open(path, "rb") as f:
            content = f.read()
        # También los grupos que creó import_fiflp_grupos.py en esa temporada: una final creada después
        # (cuando llegan sus actas) se quedaba sin goleadores porque el raw no había cambiado.
        try:
            owned = conn.execute("""SELECT f.group_id FROM fiflp_groups f JOIN seasons s ON s.id=f.season_id
                                    WHERE s.name=? ORDER BY f.group_id""", (season,)).fetchall()
        except Exception:          # sin la tabla todavía
            owned = []
        # Y la huella de sus grupos (grupos:<S>): al rehacer un grupo, un equipo que cambia de nombre
        # deja de ser el de sus goleadores, que se quedaban con el team_id viejo.
        grupos = conn.execute("SELECT sha1 FROM raw_imports WHERE path=?", (f"grupos:{season}",)).fetchone()
        digest = hashlib.sha1(GOLEADORES_VERSION.encode() + content + repr(owned).encode()
                              + (grupos[0].encode() if grupos else b"")).hexdigest()
        row = conn.execute("SELECT sha1 FROM raw_imports WHERE path=?", (name,)).fetchone()
        if row and row[0] == digest:
            continue
        report = import_raw(conn, path, log=log)
        conn.execute("INSERT OR REPLACE INTO raw_imports(path, sha1, imported_at) VALUES (?, ?, datetime('now'))",
                     (name, digest))
        conn.commit()
        log(f"  {name}: goleadores de {report['written']} grupos; {report['unmatched']} grupos sin pareja en la base; "
            f"{report['kept']} ya tenían los de futbolaspalmas ({report['behind']} más con su lista atrás, cambiados); "
            f"{report['tables']} clasificaciones oficiales")
        reports[name] = report
    return reports


if __name__ == "__main__":
    from db import get_connection
    c = get_connection()
    import_changed_goleadores(c)
    c.close()
