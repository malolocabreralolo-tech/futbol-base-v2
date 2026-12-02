#!/usr/bin/env python3
"""
DB sanity tests — regressions for the data cleanup:
  (a) no score > 50 (parser once captured DOM ids like 41736 as away_score)
  (b) no duplicate matches per group once the jornada label is normalized
      ('Jornada 5' vs '5' — double import of FF1-FF23 in 2025-2026)
  (c) no team-against-itself matches (STEAUA vs STEAUA, id=724079)
  (d) no duplicate cod_acta across matches
  (e) referential integrity (PRAGMA foreign_key_check comes back empty)

Run: python3 -m pytest scripts/tests/test_db_sanity.py -v
"""

import os
import re
import sqlite3
import sys
from collections import Counter

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DB_PATH = os.path.join(ROOT, "futbolbase.db")
sys.path.insert(0, os.path.join(ROOT, "scripts"))

MAX_SANE_SCORE = 50


@pytest.fixture(scope="module")
def conn():
    if not os.path.exists(DB_PATH):
        pytest.skip("futbolbase.db not present")
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA foreign_keys=ON")
    yield con
    con.close()


def test_no_absurd_scores(conn):
    """(a) No home/away score above MAX_SANE_SCORE (legit max in DB is 41)."""
    rows = conn.execute(
        """SELECT m.id, m.home_score, m.away_score
           FROM matches m
           WHERE m.home_score > ? OR m.away_score > ?""",
        (MAX_SANE_SCORE, MAX_SANE_SCORE),
    ).fetchall()
    assert rows == [], (
        f"{len(rows)} matches with score > {MAX_SANE_SCORE} "
        f"(corrupt parser output): {rows[:10]}"
    )


def test_no_duplicate_matches_normalized_jornada(conn):
    """(b) No two matches in the same group with the same home/away pair once
    the jornada label is normalized ('Jornada N' -> 'N')."""
    rows = conn.execute(
        """SELECT group_id,
                  TRIM(REPLACE(jornada, 'Jornada ', '')) AS jnorm,
                  home_team_id, away_team_id, COUNT(*) AS n
           FROM matches
           GROUP BY group_id, jnorm, home_team_id, away_team_id
           HAVING n > 1"""
    ).fetchall()
    assert rows == [], (
        f"{len(rows)} duplicated (group, jornada, home, away) tuples "
        f"after normalizing jornada label: {rows[:10]}"
    )


def test_no_self_matches(conn):
    """(c) No match where a team plays against itself."""
    rows = conn.execute(
        "SELECT id, group_id, home_team_id FROM matches WHERE home_team_id = away_team_id"
    ).fetchall()
    assert rows == [], f"team-against-itself matches found: {rows}"


def test_no_duplicate_cod_acta(conn):
    """(d) Each acta code is attached to at most one match."""
    rows = conn.execute(
        """SELECT cod_acta, COUNT(*) AS n FROM matches
           WHERE cod_acta IS NOT NULL
           GROUP BY cod_acta HAVING n > 1"""
    ).fetchall()
    assert rows == [], f"cod_acta values shared by several matches: {rows[:10]}"


def test_foreign_key_integrity(conn):
    """(e) PRAGMA foreign_key_check returns no violations."""
    rows = conn.execute("PRAGMA foreign_key_check").fetchall()
    assert rows == [], f"foreign key violations: {rows[:10]}"


def test_la_base_publicada_pasa_base_sana(tmp_path):
    """La base del repositorio pasa la comprobación con la que el bot la sube (base_sana.comprobar), sobre una
    copia: el volcado del WAL abre en escritura, y la del repositorio no se toca."""
    import shutil
    import base_sana
    if not os.path.exists(DB_PATH):
        pytest.skip("futbolbase.db not present")
    copia = tmp_path / "futbolbase.db"
    shutil.copy2(DB_PATH, copia)
    r = base_sana.comprobar(copia)
    assert r["ok"], r["motivos"]


def grupos_duplicados(conn):
    """Los pares de grupos de la misma temporada y categoría con el 90 % del calendario (jornada, local, visitante)
    en común, con 10 partidos o más: test_no_duplicate_groups."""
    fixtures = {}
    for gid, code, season, category in conn.execute(
            """SELECT g.id, g.code, s.name, g.category_id FROM groups g
               JOIN seasons s ON s.id=g.season_id"""):
        rows = conn.execute(
            """SELECT jornada, home_team_id, away_team_id FROM matches
               WHERE group_id=?""", (gid,)).fetchall()
        if len(rows) >= 10:
            fixtures[(season, category, code)] = set(rows)

    duplicados = []
    claves = sorted(fixtures)
    for i, a in enumerate(claves):
        for b in claves[i + 1:]:
            if a[:2] != b[:2]:                     # distinta temporada o categoría
                continue
            comun = len(fixtures[a] & fixtures[b])
            if comun and comun / min(len(fixtures[a]), len(fixtures[b])) >= 0.9:
                duplicados.append(f"{a[0]}: {a[2]} ~ {b[2]} ({comun} partidos comunes)")

    return duplicados


def test_grupos_duplicados_solo_en_su_categoria():
    """El mismo calendario en alevín y en benjamín de una isla no es un grupo fantasma; en la misma categoría, sí."""
    import sqlite3
    c = sqlite3.connect(":memory:")
    c.executescript("""CREATE TABLE seasons (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE groups (id INTEGER PRIMARY KEY, season_id INTEGER, category_id INTEGER, code TEXT);
        CREATE TABLE matches (group_id INTEGER, jornada TEXT, home_team_id INTEGER, away_team_id INTEGER);
        INSERT INTO seasons VALUES (1, '2023-2024');
        INSERT INTO groups VALUES (1, 1, 1, 'LZ11'), (2, 1, 3, 'AL1L1');""")
    calendario = [(str(j), j, j + 100) for j in range(12)]
    for gid in (1, 2):
        c.executemany("INSERT INTO matches VALUES (?, ?, ?, ?)", [(gid, *m) for m in calendario])
    assert grupos_duplicados(c) == []
    c.execute("INSERT INTO groups VALUES (3, 1, 1, 'LZ12')")
    c.executemany("INSERT INTO matches VALUES (?, ?, ?, ?)", [(3, *m) for m in calendario])
    assert grupos_duplicados(c) == ["2023-2024: LZ11 ~ LZ12 (12 partidos comunes)"]


def test_no_duplicate_groups(conn):
    """(f) Ningún grupo repite el calendario de otro de su misma temporada.

    Los slugs de futbolaspalmas se renumeran entre snapshots del archivo, así
    que el mismo grupo puede llegar dos veces con códigos distintos. Pasó en
    2021-22: GC7 era GC5 con menos resultados y PGC3 era PGC2 clavado. Un
    grupo fantasma duplica sus partidos en los recuentos, mete una fase que no
    existió en el selector y aparece en la web como una liga más.

    Se compara el CALENDARIO (jornada + local + visitante), no la plantilla:
    una copa la juegan los mismos equipos de su liga y sería un falso positivo.
    Y solo dentro de la misma categoría: el club es la misma fila de teams en
    todas, y en una isla la federación puede dar a sus equipos de alevín y de
    benjamín el mismo calendario (el ensayo del paso D6, con el alevín de las
    islas de 2023-24 fabricado con el benjamín de esa temporada, lo daba por
    trece grupos duplicados); un grupo fantasma es siempre de su categoría.
    """
    duplicados = grupos_duplicados(conn)
    assert not duplicados, "Grupos duplicados: " + "; ".join(duplicados)


# ─── (k) El mismo grupo sacado de dos fuentes ────────────────────────────────
# test_no_duplicate_groups compara (jornada, local, visitante) con ids de
# equipo, y eso solo caza la copia que llega dos veces de UNA fuente. FIFLP y
# futbolaspalmas escriben los nombres cada una a su manera ('Pto.del Carmen' /
# 'PUERTO DEL CARMEN, F.C. "A"') y la jornada también ('7' / 'Jornada 7'), así
# que entre fuentes se compara lo que las dos comparten: número de jornada,
# fecha ISO y marcador.
MIN_JUGADOS_SOLAPE = 10
MAX_SOLAPE_FUENTES = 0.7


def _jornada_num(label):
    """'Jornada 7' y '7' son la misma jornada; una ronda de copa se queda tal cual."""
    s = (label or "").strip()
    m = re.fullmatch(r"(?:Jornada\s+)?(\d+)", s, re.IGNORECASE)
    return str(int(m.group(1))) if m else s


def _iso_date(raw, start_year, end_year):
    """YYYY-MM-DD, DD-MM-YYYY o DD/MM (año según la temporada) -> ISO; si no, None."""
    s = (raw or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s
    m = re.fullmatch(r"(\d{2})-(\d{2})-(\d{4})", s)
    if m:
        return f"{m.group(3)}-{m.group(2)}-{m.group(1)}"
    m = re.fullmatch(r"(\d{2})/(\d{2})", s)
    if m:
        year = start_year if int(m.group(2)) >= 7 else end_year
        return f"{year}-{m.group(2)}-{m.group(1)}"
    return None


def _claves_jugadas(con, group_id, start_year, end_year):
    """Multiconjunto (jornada, fecha ISO, gl, gv) de los partidos con fecha y marcador."""
    claves = Counter()
    for jornada, fecha, gl, gv in con.execute(
            """SELECT jornada, date, home_score, away_score FROM matches
               WHERE group_id=? AND home_score IS NOT NULL AND away_score IS NOT NULL""",
            (group_id,)):
        iso = _iso_date(fecha, start_year, end_year)
        if iso:
            claves[(_jornada_num(jornada), iso, gl, gv)] += 1
    return claves


def grupos_repetidos(con):
    """Parejas de grupos de la misma temporada, categoría e isla que comparten al
    menos un 70 % de sus partidos jugados. Solo entran grupos con al menos 10
    partidos con fecha y marcador, y el denominador es el grupo menor.
    Devuelve [(temporada, código_a, código_b, comunes, proporción)]."""
    por_contexto = {}
    for gid, code, season, sy, ey, cat, island in con.execute(
            """SELECT g.id, g.code, s.name, s.start_year, s.end_year, UPPER(c.name),
                      COALESCE(g.island, '')
               FROM groups g JOIN seasons s ON s.id=g.season_id
               JOIN categories c ON c.id=g.category_id
               ORDER BY s.name, g.code"""):
        claves = _claves_jugadas(con, gid, sy, ey)
        if sum(claves.values()) >= MIN_JUGADOS_SOLAPE:
            por_contexto.setdefault((season, cat, island), []).append((code, claves))
    repetidos = []
    for (season, _cat, _island), grupos in sorted(por_contexto.items()):
        for i, (code_a, a) in enumerate(grupos):
            for code_b, b in grupos[i + 1:]:
                comunes = sum((a & b).values())
                ratio = comunes / min(sum(a.values()), sum(b.values()))
                if ratio >= MAX_SOLAPE_FUENTES:
                    repetidos.append((season, code_a, code_b, comunes, round(ratio, 2)))
    return repetidos


def test_no_group_repeats_another_source(conn):
    """(k) Ningún grupo es otro de su misma temporada, categoría e isla sacado de
    otra fuente.

    Pasó en 2025-26 con Lanzarote benjamín: LZ1-4 (futbolaspalmas) y LZS1-4
    (FIFLP) eran la misma liga, la web la publicaba dos veces y STATS sumaba
    los partidos de las dos (CD Tahiche: 36 entradas de pointsHistory para 18
    partidos). Coincidían entre el 73 y el 79 % de los partidos jugados; el
    siguiente par de toda la base se queda en el 13 %.
    """
    repetidos = grupos_repetidos(conn)
    assert not repetidos, "Grupos repetidos entre fuentes: " + "; ".join(
        f"{s}: {a} ~ {b} ({n} partidos comunes, {r:.0%})" for s, a, b, n, r in repetidos)


def test_source_overlap_guard_ignores_plz_2024_25(conn):
    """(k) Negativo real: PLZ1 y PLZ2 de 2024-25 son grupos distintos que
    comparten jornadas y fechas SIN marcador. Contando esas filas, 5 de las 6
    de PLZ2 coinciden con PLZ1 (83 %); el guardián no debe saltar."""
    codigos = {r[0] for r in conn.execute(
        """SELECT g.code FROM groups g JOIN seasons s ON s.id=g.season_id
           WHERE s.name='2024-2025' AND g.code IN ('PLZ1', 'PLZ2')""")}
    if codigos != {"PLZ1", "PLZ2"}:
        pytest.skip("PLZ1/PLZ2 de 2024-25 no están en la base")
    assert not [r for r in grupos_repetidos(conn) if {r[1], r[2]} == {"PLZ1", "PLZ2"}]


def _base_dos_grupos(filas_a, filas_b, isla_b="lanzarote"):
    """Base en memoria con LZ1 y LZS1. Cada fila es (jornada, fecha, gl, gv) y
    cada partido lleva equipos propios, como pasa entre fuentes distintas."""
    import db
    con = sqlite3.connect(":memory:")
    db.init_db(con)
    con.execute("INSERT INTO seasons (id,name,start_year,end_year,is_current) "
                "VALUES (1,'2025-2026',2025,2026,1)")
    con.execute("INSERT INTO categories (id,name) VALUES (1,'BENJAMIN')")
    con.execute("INSERT INTO groups (id,season_id,category_id,code,island) VALUES "
                "(1,1,1,'LZ1','lanzarote'),(2,1,1,'LZS1',?)", (isla_b,))
    for gid, filas in ((1, filas_a), (2, filas_b)):
        for i, (jornada, fecha, gl, gv) in enumerate(filas):
            h = con.execute("INSERT INTO teams (name) VALUES (?)", (f"L{gid}-{i}",)).lastrowid
            a = con.execute("INSERT INTO teams (name) VALUES (?)", (f"V{gid}-{i}",)).lastrowid
            con.execute("INSERT INTO matches (group_id,jornada,date,home_team_id,away_team_id,"
                        "home_score,away_score) VALUES (?,?,?,?,?,?,?)",
                        (gid, jornada, fecha, h, a, gl, gv))
    return con


_FUTBOLASPALMAS = [(f"Jornada {j}", f"2026-02-{j:02d}", j, j % 3) for j in range(1, 13)]
_FIFLP = [(str(j), f"{j:02d}-02-2026", j, j % 3) for j in range(1, 13)]


def test_source_overlap_flags_same_league_from_two_sources():
    con = _base_dos_grupos(_FUTBOLASPALMAS, _FIFLP)
    assert grupos_repetidos(con) == [("2025-2026", "LZ1", "LZS1", 12, 1.0)]


def test_source_overlap_ignores_shared_dates_without_score():
    """Como PLZ1/PLZ2 2024-25: dos grupos distintos (marcadores distintos) que
    comparten 30 jornadas y fechas sin resultado. Contando esas filas saldría
    30/40 = 75 % y el guardián saltaría."""
    jugados_b = [(j, d, gl + 20, gv) for j, d, gl, gv in _FIFLP[:10]]
    pendientes_a = [(f"Jornada {j}", "2026-05-02", None, None) for j in range(13, 43)]
    pendientes_b = [(str(j), "02-05-2026", None, None) for j in range(13, 43)]
    con = _base_dos_grupos(_FUTBOLASPALMAS[:10] + pendientes_a, jugados_b + pendientes_b)
    assert grupos_repetidos(con) == []


def test_source_overlap_needs_ten_played_matches_in_both_groups():
    assert grupos_repetidos(_base_dos_grupos(_FUTBOLASPALMAS, _FIFLP[:9])) == []


def test_source_overlap_only_compares_the_same_island():
    assert grupos_repetidos(_base_dos_grupos(_FUTBOLASPALMAS, _FIFLP, "fuerteventura")) == []


@pytest.fixture(scope="module")
def lineups_publicados():
    """{ruta: el objeto de su const LINEUPS_… (None si no se encuentra)} de cada data-lineups-*.js del árbol, en
    orden: leídos y descifrados UNA vez para las dos pruebas que los miran (g e i). Son cientos de ficheros (más de
    100 MB, y crecen con cada temporada de actas) y descifrarlos era lo más caro de las dos."""
    import glob
    out = {}
    for ruta in sorted(glob.glob(os.path.join(ROOT, "data-lineups-*.js"))):
        with open(ruta, encoding="utf-8") as f:
            out[ruta] = _lineup_obj(f.read())
    return out


def test_lineup_keys_point_at_teams_that_played(conn, lineups_publicados):
    """(g) Las claves de data-lineups-*.js nombran equipos de esa temporada.

    La clave es '<local>|<visitante>|<goles>', así que un nombre desactualizado
    deja el partido sin alineación en el modal, en silencio. Y hay temporadas
    (2022-23, 2024-25) con CERO actas en la base: sus ficheros publicados son de
    una generación anterior y generate_js.py ya no los reescribe, así que un
    renombrado de equipos los deja atrás sin que nada falle (pasó al fusionar clubes duplicados).
    Los equipos de cada temporada, una vez por temporada (no por fichero: son cientos).
    """
    import re

    problemas = []
    vivos_de = {}
    for ruta, objeto in lineups_publicados.items():
        temporada = re.search(r"data-lineups-(\d{4}-\d{4})-\w+\.js", ruta).group(1)
        fila = conn.execute("SELECT id FROM seasons WHERE name=?", (temporada,)).fetchone()
        if not fila:
            continue
        if fila[0] not in vivos_de:
            vivos_de[fila[0]] = {r[0] for r in conn.execute(
                """SELECT DISTINCT t.name FROM matches m
                   JOIN teams t ON t.id IN (m.home_team_id, m.away_team_id)
                   JOIN groups g ON g.id=m.group_id WHERE g.season_id=?""", (fila[0],))}
        vivos = vivos_de[fila[0]]
        nombres = {n for clave in (list(objeto) if objeto is not None else [])
                   for n in clave.split("|")[:2]}
        muertos = sorted(n for n in nombres if n not in vivos)
        if muertos:
            problemas.append(f"{temporada}: {muertos[:5]}")

    assert not problemas, ("Alineaciones publicadas con equipos que no jugaron "
                           "esa temporada: " + "; ".join(problemas))


def test_island_ids_are_the_ones_the_frontend_knows(conn):
    """(h) La isla de cada grupo usa el identificador que entiende el frontend.

    renderIsla (src/render.js) tiene la lista de islas cableada
    ('grancanaria'/'lanzarote'/'fuerteventura') y descarta lo que no case. Los
    importadores de Wayback escribían 'gran_canaria' con guión bajo, así que 66
    grupos —incluidos los 23 de la Primera Fase de la temporada en curso— no
    aparecían en la sección POR ISLA.

    Benjamín, prebenjamín y alevín, solo las tres islas. Las categorías nuevas (infantil, cadete,
    juvenil) admiten además «interinsular», la del convenio para las ligas de varias islas
    (activate_season.isla_admitida), estén o no en categorias.EN_WEB: la web la entiende desde E2
    (ISLAND_NAMES de src/model.js), y la puerta del bot no puede pararse el día que se amplíe EN_WEB.
    """
    malas = _islas_que_la_web_no_conoce(conn)
    assert not malas, f"islas que el frontend no conoce: {sorted(malas)}"


def _islas_que_la_web_no_conoce(conn):
    """[(categoría, isla)] de los grupos cuya isla no admite la web para su categoría."""
    from categorias import MAYORES
    validas = {"grancanaria", "lanzarote", "fuerteventura"}
    malas = []
    for island, categoria in conn.execute(
            """SELECT DISTINCT g.island, upper(coalesce(c.name, '')) FROM groups g
               LEFT JOIN categories c ON c.id = g.category_id WHERE g.island IS NOT NULL AND g.island != ''"""):
        admitidas = validas | ({"interinsular"} if categoria in MAYORES else set())
        if island not in admitidas:
            malas.append((categoria, island))
    return malas


@pytest.mark.parametrize("en_web", [("BENJAMIN", "PREBENJAMIN", "ALEVIN"),
                                    ("BENJAMIN", "PREBENJAMIN", "ALEVIN", "INFANTIL", "CADETE", "JUVENIL")])
def test_interinsular_solo_en_las_mayores(monkeypatch, en_web):
    """Base inventada: «interinsular» vale en infantil, cadete y juvenil con el EN_WEB de hoy y con el ampliado;
    en benjamín, prebenjamín y alevín no vale nunca, como tampoco una isla mal escrita."""
    import categorias
    monkeypatch.setattr(categorias, "EN_WEB", en_web)
    con = sqlite3.connect(":memory:")
    con.executescript("""
      CREATE TABLE categories(id INTEGER PRIMARY KEY, name TEXT);
      CREATE TABLE groups(id INTEGER PRIMARY KEY, category_id INTEGER, island TEXT);
      INSERT INTO categories VALUES (1,'BENJAMIN'),(2,'PREBENJAMIN'),(3,'ALEVIN'),(4,'INFANTIL'),(5,'CADETE'),
                                    (6,'JUVENIL');
      INSERT INTO groups(category_id, island) VALUES (1,'grancanaria'),(3,'lanzarote'),(4,'interinsular'),
                                                     (5,'interinsular'),(6,'interinsular'),(6,'fuerteventura');
    """)
    assert _islas_que_la_web_no_conoce(con) == []
    con.executescript("""INSERT INTO groups(category_id, island) VALUES (1,'interinsular'),(2,'interinsular'),
                                                                        (3,'interinsular'),(5,'gran_canaria')""")
    assert sorted(_islas_que_la_web_no_conoce(con)) == [
        ("ALEVIN", "interinsular"), ("BENJAMIN", "interinsular"), ("CADETE", "gran_canaria"),
        ("PREBENJAMIN", "interinsular")]


def _lineup_obj(texto):
    """El objeto de la const LINEUPS_… de un data-lineups-*.js, parseando el JSON de verdad (None si no está).

    Con una regex ingenua se pierden los equipos cuyo nombre lleva comillas
    ('VETERANOS DEL PILA., C.D. "A"'), que son justo los que peor reconcilian.
    """
    import json
    import re as _re
    m = _re.search(r"const LINEUPS_\d{4}_\d{4}_\w+\s*=\s*(\{[\s\S]*?\});\s*$", texto.strip())
    return json.loads(m.group(1)) if m else None


def _lineup_keys(texto):
    """Claves de un data-lineups-*.js (_lineup_obj)."""
    objeto = _lineup_obj(texto)
    return list(objeto) if objeto is not None else []


def _cuenta(objeto):
    """Partidos de un objeto LINEUPS_… (None: ninguno).

    Dos partidos con la misma clave `local|visitante|gl-gv`
    salen como {"dup": true, "list": [...]} en vez de pisarse, así que una clave
    repetida vale tantos partidos como su lista.
    """
    if objeto is None:
        return 0
    return sum(len(v["list"]) if v.get("dup") else 1 for v in objeto.values())


def _lineup_count(texto):
    """Partidos publicados en un data-lineups-*.js (no claves): _cuenta de su objeto."""
    return _cuenta(_lineup_obj(texto))


def test_lineup_count_counts_every_match_of_a_dup_key():
    """(i) cuenta partidos: una clave repetida no descuadra la comparación."""
    texto = ('// Auto-generated by scripts/generate_js.py — do not edit\n'
             'const LINEUPS_2025_2026_A1 = {"A|B|1-0": {"s": "2025-2026", "gr": "A1"}, '
             '"CD Calero|La Garita|1-11": {"dup": true, "list": ['
             '{"s": "2025-2026", "gr": "A1"}, {"s": "2025-2026", "gr": "A1"}]}};\n')
    assert _lineup_keys(texto) == ["A|B|1-0", "CD Calero|La Garita|1-11"]
    assert _lineup_count(texto) == 3


def test_published_lineups_match_the_database(conn, lineups_publicados):
    """(i) Cada data-lineups-<S>-<grupo>.js tiene EXACTAMENTE las actas que dice la base.

    Las temporadas 2022-23 y 2024-25 llegaron a tener 0 actas en la base
    mientras el sitio seguía sirviendo ficheros de una generación anterior: la
    'fuente de verdad' no respaldaba lo publicado, así que auditar contra la DB
    daba un falso negativo y cualquier renombrado dejaba atrás los ficheros sin
    que nada fallara. Este test ata las dos cosas. (Los ficheros, descifrados una vez: lineups_publicados.)
    """
    import re as _re

    descuadres = []
    publicados = set()
    for ruta, objeto in lineups_publicados.items():
        nombre = _re.search(r"data-lineups-(\d{4}-\d{4})-(\w+)\.js$", ruta)
        assert nombre, f"{os.path.basename(ruta)}: las actas van por grupo (data-lineups-<S>-<grupo>.js)"
        temporada, grupo = nombre.groups()
        publicados.add((temporada, grupo))
        en_db = conn.execute(
            """SELECT COUNT(*) FROM matches m JOIN groups g ON g.id=m.group_id
               JOIN seasons s ON s.id=g.season_id
               WHERE s.name=? AND g.code=? AND m.cod_acta IS NOT NULL""", (temporada, grupo)).fetchone()[0]
        publicadas = _cuenta(objeto)
        if en_db != publicadas:
            descuadres.append(f"{temporada} {grupo}: base={en_db} publicado={publicadas}")
    # Y ningún grupo con actas en la base se queda sin su fichero, si es de una categoría que enseña la web
    # (categorias.EN_WEB): las de infantil, cadete y juvenil están en la base desde que su carril las lee, pero
    # no se publican hasta su parte (E2; el generador trabaja sobre vista_web.copia_web). Esas, al revés: ni un
    # fichero.
    from categorias import EN_WEB
    for temporada, grupo, categoria in conn.execute(
            """SELECT DISTINCT s.name, g.code, upper(c.name) FROM matches m JOIN groups g ON g.id=m.group_id
               JOIN seasons s ON s.id=g.season_id JOIN categories c ON c.id=g.category_id
               WHERE m.cod_acta IS NOT NULL"""):
        if categoria not in EN_WEB:
            if (temporada, grupo) in publicados:
                descuadres.append(f"{temporada} {grupo}: publicado, y su categoría ({categoria}) no la enseña la web")
        elif (temporada, grupo) not in publicados:
            descuadres.append(f"{temporada} {grupo}: sin data-lineups-{temporada}-{grupo}.js")

    assert not descuadres, ("Alineaciones publicadas que la base no respalda: "
                            + "; ".join(descuadres))


def test_standings_and_calendar_name_the_same_teams(conn):
    """(j) Dentro de un grupo, la tabla y el calendario nombran igual.

    FIFLP escribe la letra de filial en la clasificación pero no en el
    calendario ('CORRALEJO B, C.D. "B"' arriba, 'CORRALEJO, C.D. "B"' en los
    partidos), así que el mismo equipo entraba dos veces en el mismo grupo: uno
    con clasificación y sin partidos, otro al revés. En la web ese equipo abre
    su ficha vacía y su columna de forma sale en blanco. Eran 24 grupos.
    """
    problemas = []
    for gid, code, temporada in conn.execute(
            """SELECT g.id, g.code, se.name FROM groups g
                 JOIN seasons se ON se.id=g.season_id"""):
        tabla = {r[0] for r in conn.execute(
            """SELECT t.name FROM standings s JOIN teams t ON t.id=s.team_id
               WHERE s.group_id=?""", (gid,))}
        calendario = {r[0] for r in conn.execute(
            """SELECT DISTINCT t.name FROM matches m
               JOIN teams t ON t.id IN (m.home_team_id, m.away_team_id)
               WHERE m.group_id=?""", (gid,))}
        if not tabla or not calendario:
            continue
        # Un equipo de la tabla sin NINGÚN partido es normal si el archivo está
        # incompleto; lo que no puede pasar es que exista con otro nombre.
        huerfanos = tabla - calendario
        fantasmas = calendario - tabla
        if huerfanos and fantasmas:
            problemas.append(f"{temporada} {code}: tabla-only={sorted(huerfanos)[:2]} "
                             f"calendario-only={sorted(fantasmas)[:2]}")

    assert not problemas, ("Grupos donde tabla y calendario usan nombres "
                           "distintos: " + "; ".join(problemas[:6]))
