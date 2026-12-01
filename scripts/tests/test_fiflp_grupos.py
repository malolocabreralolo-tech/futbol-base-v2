"""Grupos de temporadas pasadas que la base no tiene, desde la federación (2026-10):
import_fiflp_grupos.py con el raw de goleadores (grupos y clasificaciones) y las
actas aplanadas (partidos)."""
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from db import SCHEMA
from migrate_actas_schema import migrate
import import_fiflp_grupos as GR


def base():
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA)
    migrate(conn)
    conn.executescript("""
      INSERT INTO seasons(id, name, start_year, end_year, is_current) VALUES (1, '2021-2022', 2021, 2022, 0);
      INSERT INTO categories(id, name) VALUES (1, 'BENJAMIN'), (2, 'PREBENJAMIN');
      INSERT INTO groups(id, season_id, category_id, code, name, full_name, phase, island) VALUES
        (1, 1, 1, 'GC1', 'Grupo 1', 'BENJAMIN PRIMERA FASE GC - Grupo 1', 'Primera Fase GC', 'grancanaria');
      INSERT INTO teams(id, name) VALUES (1, 'Tamaraceite'), (2, 'AD Huracán'), (3, 'Moya'), (4, 'Arucas'), (5, 'Haría'),
        (6, 'FUTBOL P.D.C. 2016, C.D.');
      INSERT INTO standings(group_id, team_id, position, points, played, won, drawn, lost, gf, gc, gd) VALUES
        (1, 1, 1, 9, 3, 3, 0, 0, 9, 1, 8), (1, 2, 2, 6, 3, 2, 0, 1, 5, 3, 2),
        (1, 3, 3, 3, 3, 1, 0, 2, 2, 5, -3), (1, 4, 4, 0, 3, 0, 0, 3, 1, 8, -7);
    """)
    return conn


def acta(cod, jornada, date, home, away, hs, as_, scorer=None):
    goals = [{"kind": "goal", "side": "home", "player_name": scorer, "minute": 10, "goal_type": "normal",
              "score": [1, 0]}] if scorer else []
    return {"header": {"season": "2021/2022", "jornada": jornada, "date": date, "time": "10:00", "home_team": home,
                       "away_team": away, "home_score": hs, "away_score": as_, "venue": "MUNICIPAL"},
            "lineups": {"home": [{"dorsal": 9, "name": scorer or "X, Y", "role": "starter", "fiflp_id": cod}],
                        "away": [{"dorsal": 1, "name": f"P, {cod}", "role": "starter", "fiflp_id": cod + 1}]},
            "events": goals, "staff": {}, "consistent": True}


def write(folder, raw, index, actas):
    (folder / "fiflp_goleadores_2021-2022_raw.json").write_text(json.dumps(raw), encoding="utf-8")
    (folder / "fiflp_actas_2021-2022_index.json").write_text(json.dumps(index), encoding="utf-8")
    (folder / "fiflp_actas_2021-2022_raw.json").write_text(json.dumps(actas), encoding="utf-8")


def entry(comp, grupo, comp_name, grupo_name, teams):
    return {"comp": comp, "grupo": grupo, "comp_name": comp_name, "grupo_name": grupo_name, "ok": True,
            "standings": [{"pos": i + 1, "team": t, "pts": 9 - 3 * i, "j": 3, "g": 3 - i, "e": 0, "p": i,
                           "gf": 9, "gc": 1, "df": 8} for i, t in enumerate(teams)], "scorers": []}


def test_missing_groups_are_created_with_their_matches_lineups_and_table(tmp_path):
    conn = base()
    raw = {
        # Ya está en la base (GC1, por sus equipos).
        "893:1": entry("893", "1", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 1",
                       ["TAMARACEITE, U.D. A", "HURACAN, A.D. A", "MOYA, U.D.", "ARUCAS, C.F."]),
        # Su hermano no: GC2, con el prefijo, la fase y la isla de GC1.
        "893:2": entry("893", "2", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 2",
                       ["GUIA, U.D.", "GALDAR, C.D.", "FIRGAS, U.D.", "TEROR, C.F."]),
        # Una final insular (EXTRA_META): LZ1F1, un partido; Haría ya existe en la base.
        "956:7": entry("956", "7", "FINAL LIGA PRIMERA BENJAMIN LANZAROTE", "GRUPO ÚNICO", []),
        # Una competición sin código conocido.
        "999:1": entry("999", "1", "LIGA RARA BENJAMIN", "GRUPO 1", ["A, C.D.", "B, C.D.", "C, C.D."]),
    }
    index = {"699": {"comp_id": "956", "grupo": "7", "jornada": "1"},
             "700": {"comp_id": "893", "grupo": "2", "jornada": "1"},
             "701": {"comp_id": "893", "grupo": "2", "jornada": "1"},
             "702": {"comp_id": "893", "grupo": "2", "jornada": "2"},
             "800": {"comp_id": "956", "grupo": "7", "jornada": "1"}}
    actas = {"699": acta(699, "1", "06-11-2021", "FUTBOL P.D.C. 2016, C.D.", "SAN ISIDRO, U.D.", 2, 1),
             "700": acta(700, "1", "06-11-2021", "GUIA, U.D.", "GALDAR, C.D.", 1, 0, "PEREZ, LUIS"),
             "701": acta(701, "1", "06-11-2021", "FIRGAS, U.D.", "TEROR, C.F.", 0, 0),
             "702": {"header": {"season": "2021/2022"}},          # sin aplanar: no cuenta
             "800": acta(800, "1", "12-06-2022", "HARIA, C.D.", "TEGUISE, U.D.", 1, 0, "LOPEZ, ANA")}
    write(tmp_path, raw, index, actas)
    lines = []
    reports = GR.import_changed_grupos(conn, str(tmp_path), log=lines.append)
    assert reports["2021-2022"] == {"created": 2, "redone": 0, "existing": 1, "no_meta": 1, "clash": 0, "empty": 0,
                                    "with_actas": 0}
    groups = conn.execute("SELECT code, phase, island, name FROM groups ORDER BY id").fetchall()
    assert groups == [("GC1", "Primera Fase GC", "grancanaria", "Grupo 1"),
                      ("GC2", "Primera Fase GC", "grancanaria", "Grupo 2"),
                      ("LZ1F1", "Final Liga Primera Lanzarote", "lanzarote", "Grupo 1")]
    gc2 = conn.execute("SELECT id FROM groups WHERE code='GC2'").fetchone()[0]
    rows = conn.execute("""SELECT m.jornada, m.date, t1.name, t2.name, m.home_score, m.away_score, m.cod_acta
        FROM matches m JOIN teams t1 ON t1.id=m.home_team_id JOIN teams t2 ON t2.id=m.away_team_id
        WHERE m.group_id=? ORDER BY m.cod_acta""", (gc2,)).fetchall()
    assert rows == [("1", "06-11-2021", "Guía", "Gáldar", 1, 0, 700), ("1", "06-11-2021", "Firgas", "Teror", 0, 0, 701)]
    assert conn.execute("SELECT count(*) FROM standings WHERE group_id=?", (gc2,)).fetchone()[0] == 4
    assert conn.execute("""SELECT a.goals FROM appearances a JOIN players p ON p.id=a.player_id
                           WHERE p.full_name='PEREZ, LUIS'""").fetchone()[0] == 1
    # Haría, con el nombre que ya tiene la base (no 'HARIA, C.D.').
    final = conn.execute("""SELECT t1.name FROM matches m JOIN groups g ON g.id=m.group_id
                            JOIN teams t1 ON t1.id=m.home_team_id WHERE g.code='LZ1F1'""").fetchone()[0]
    assert final == "Haría"
    # Un equipo que la base ya tiene con la grafía de la federación conserva su fila (no se duplica
    # con forma de portal); uno que no tiene, entra con forma de portal.
    names = {r[0] for r in conn.execute("""SELECT DISTINCT t.name FROM matches m JOIN groups g ON g.id=m.group_id
        JOIN teams t ON t.id IN (m.home_team_id, m.away_team_id) WHERE g.code='LZ1F1'""")}
    assert names == {"Haría", "Teguise", "FUTBOL P.D.C. 2016, C.D.", "San Isidro"}
    # Sin cambios en las fuentes, nada. Con una fuente que cambia, un grupo con actas no se rehace (sus filas no se
    # borran: db.MATCH_CHILD_TABLES), y se dice; antes lo intentaba, creaba los equipos de los nombres nuevos (que se
    # quedaban sin grupo) y fallaba en el borrado, con un «código ocupado» que no lo era.
    assert GR.import_changed_grupos(conn, str(tmp_path), log=lines.append) == {}
    index["703"] = {"comp_id": "893", "grupo": "2", "jornada": "2"}
    actas["703"] = acta(703, "2", "13-11-2021", "GALDAR, C.D.", "FIRGAS, U.D.", 2, 2)
    raw["893:2"]["standings"][0]["team"] = "GUIA NUEVO NOMBRE, U.D."
    write(tmp_path, raw, index, actas)
    teams = conn.execute("SELECT count(*) FROM teams").fetchone()[0]
    lines.clear()
    again = GR.import_changed_grupos(conn, str(tmp_path), log=lines.append)["2021-2022"]
    assert again["redone"] == 0 and again["created"] == 0 and again["with_actas"] == 2 and again["clash"] == 0
    assert sum("con actas, no se rehace" in line for line in lines) == 2, lines
    assert conn.execute("SELECT count(*) FROM matches WHERE group_id=?", (gc2,)).fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM teams").fetchone()[0] == teams
    assert conn.execute("SELECT count(*) FROM groups").fetchone()[0] == 3


def test_un_grupo_de_la_federacion_sin_actas_se_rehace_sin_duplicar(tmp_path):
    """Uno sin actas (solo la clasificación y el calendario de las actas que no se leyeron) sí se rehace."""
    conn = base()
    raw = {"893:1": entry("893", "1", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 1",
                          ["TAMARACEITE, U.D. A", "HURACAN, A.D. A", "MOYA, U.D.", "ARUCAS, C.F."]),
           "893:2": entry("893", "2", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 2",
                          ["GUIA, U.D.", "GALDAR, C.D.", "FIRGAS, U.D.", "TEROR, C.F."])}
    write(tmp_path, raw, {}, {})
    assert GR.import_changed_grupos(conn, str(tmp_path), log=lambda *a: None)["2021-2022"]["created"] == 1
    raw["893:2"]["standings"][0]["pts"] = 7
    write(tmp_path, raw, {}, {})
    again = GR.import_changed_grupos(conn, str(tmp_path), log=lambda *a: None)["2021-2022"]
    assert again["redone"] == 1 and again["with_actas"] == 0
    assert conn.execute("SELECT count(*) FROM groups").fetchone()[0] == 2
    assert conn.execute("SELECT points FROM standings st JOIN groups g ON g.id=st.group_id "
                        "WHERE g.code='GC2' AND st.position=1").fetchone()[0] == 7


def test_a_missing_group_whose_code_is_taken_is_skipped(tmp_path):
    conn = base()
    # El grupo 1 de la federación con otros equipos: no casa con GC1, pero su código sería GC1.
    raw = {"893:1": entry("893", "1", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 1",
                          ["GUIA, U.D.", "GALDAR, C.D.", "FIRGAS, U.D."]),
           "893:2": entry("893", "2", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 2",
                          ["TAMARACEITE, U.D. A", "HURACAN, A.D. A", "MOYA, U.D.", "ARUCAS, C.F."])}
    write(tmp_path, raw, {}, {})
    report = GR.import_changed_grupos(conn, str(tmp_path), log=lambda *_: None)["2021-2022"]
    # El 2 casa con GC1 y da el prefijo «GC» desde el número 2… que no es el de GC1: sin hermano útil,
    # COMP_META no tiene 893 → sin código; nunca se pisa GC1.
    assert report["created"] == 0
    assert conn.execute("SELECT count(*) FROM groups").fetchone()[0] == 1


def test_two_clubs_never_share_a_name():
    conn = base()
    conn.execute("INSERT INTO teams(name) VALUES ('UD Tarajalejo')")
    names = GR.unique_names({"TARAJALEJO, U.D.": "UD Tarajalejo",
                             "GRAN TARAJAL SOC. TAMAS., U.D.": "UD Tarajalejo",
                             'INGENIO "B", C.D. "B"': "Ingenio B", 'INGENIO B, C.D. "B"': "Ingenio B"}, conn)
    assert names["TARAJALEJO, U.D."] == "UD Tarajalejo"
    assert names["GRAN TARAJAL SOC. TAMAS., U.D."] not in ("UD Tarajalejo",)
    # Las variantes del mismo club sí comparten nombre.
    assert names['INGENIO "B", C.D. "B"'] == names['INGENIO B, C.D. "B"'] == "Ingenio B"


def test_a_failing_import_never_stops_the_bot_update(monkeypatch):
    import fetch_futbolaspalmas as FB
    import import_fiflp_actas
    import import_fiflp_goleadores
    import import_fiflp_grupos
    conn = base()
    lines, done = [], []
    def boom(conn):
        raise RuntimeError("roto")
    # Nada de leer los raws de verdad: cada paso, sustituido.
    monkeypatch.setattr(import_fiflp_actas, "import_changed_raws", lambda conn: done.append("actas"))
    monkeypatch.setattr(import_fiflp_grupos, "import_changed_grupos", boom)
    monkeypatch.setattr(import_fiflp_goleadores, "import_changed_goleadores", lambda conn: done.append("goleadores"))
    FB.import_past_seasons(conn, log=lines.append)
    assert any("ERROR" in line and "roto" in line for line in lines)
    assert done == ["actas", "goleadores"]                  # el paso siguiente se hace igual



def test_pretty_names_without_the_federation_letter_marks():
    from activate_season import pretty_name
    assert pretty_name('PEÑA DE LA AMISTAD "A", C.D. A') == "Peña de La Amistad"
    assert pretty_name('35600 "A", C.D. A') == "35600"
    assert pretty_name('PLAYAS DE SOTAVENTO "A", U.D A') == "Playas de Sotavento"
    assert pretty_name('PLAYAS DE SOTAVENTO B, U.D. "B"') == "Playas de Sotavento B"
    assert pretty_name('INTERNACIONAL PH D "DB"') == "Internacional Ph D"
    assert pretty_name("COSTA AYALA, UNION JUVENIL") == "Unión Juvenil Costa Ayala"


def test_pretty_names_capitalise_every_part_of_a_hyphenated_word():
    from activate_season import pretty_name
    assert pretty_name("MAJORERAS-GUAYADEQUE, C.F. LAS") == "Las Majoreras-Guayadeque"
    assert pretty_name("SAN ANTONIO-MARPE, U.D.") == "San Antonio-Marpe"
    assert pretty_name("JOVERO-LAS ROSAS, C.D.") == "Jovero-Las Rosas"



def test_una_temporada_pasada_nombra_con_las_fichas_de_la_federacion(tmp_path):
    """Los equipos de una temporada pasada se nombran también con las fichas de la federación (team_seasons) de esa
    temporada y, para lo que no tengan, de la que está en curso: el club que hoy se llama así es esa fila. Solo por
    palabras, 'SAN PEDRO ATALAYA' y 'SAN PEDRO MARTIR' empataban con 'San Pedro' (la fila del Mártir: su ficha) y se
    la llevaba el primero por orden alfabético (alevín 2021-22, en el ensayo de la parte F): dos clubes en una fila."""
    conn = base()
    conn.executescript("""
      INSERT INTO seasons(id, name, start_year, end_year, is_current) VALUES (2, '2026-2027', 2026, 2027, 1);
      INSERT INTO groups(id, season_id, category_id, code, name, phase, island) VALUES
        (2, 2, 1, 'FF1', 'Grupo 1', 'Primera Fase GC', 'grancanaria');
      INSERT INTO teams(id, name) VALUES (20, 'San Pedro');
      INSERT INTO standings(group_id, team_id, position) VALUES (2, 20, 1);
    """)
    D = __import__("import_fiflp_detalle")
    D.migrate(conn)
    conn.execute("""INSERT INTO team_seasons(team_id, season_id, fiflp_name) VALUES (20, 2, 'SAN PEDRO MARTIR, C.D.')""")
    raw = {"893:1": entry("893", "1", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 1",
                          ["TAMARACEITE, U.D. A", "HURACAN, A.D. A", "MOYA, U.D.", "ARUCAS, C.F."]),
           "893:2": entry("893", "2", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 2",
                          ["SAN PEDRO ATALAYA, C.D.", "SAN PEDRO MARTIR, C.D.", "GUIA, U.D.", "TEROR, C.F."])}
    write(tmp_path, raw, {}, {})
    GR.import_changed_grupos(conn, str(tmp_path), log=lambda *a: None)
    gc2 = conn.execute("SELECT id FROM groups WHERE code='GC2'").fetchone()[0]
    rows = dict(conn.execute("""SELECT st.position, t.name FROM standings st JOIN teams t ON t.id=st.team_id
                                WHERE st.group_id=?""", (gc2,)))
    assert rows[2] == "San Pedro" and rows[1] != "San Pedro", rows


def test_a_team_written_two_ways_in_one_group_gets_one_name():
    """'TINAJOB "B"' en la clasificación y 'TINAJO "B"' en las actas: el mismo equipo, un nombre."""
    name = lambda raw: {"TINAJOB, C.D. \"B\"": "Tinajob B", "TINAJO \"B\", C.D. B": "Tinajo B"}.get(raw, raw.title())
    entry = {"standings": [{"team": 'TINAJOB, C.D. "B"'}, {"team": "HARIA, C.F."}]}
    matches = [("1", 'TINAJO "B", C.D. B', "HARIA, C.F.", 1, 0, "", "", "", 1, {})]
    fixed = GR._same_team_in_group(name, entry, matches)
    assert fixed('TINAJOB, C.D. "B"') == "Tinajo B" and fixed("HARIA, C.F.") == "Haria, C.F."


def test_un_grupo_sin_numero_va_detras_de_los_de_su_competicion(tmp_path):
    """Un grupo de la federación sin número en su nombre («FASE B», un «DESEMPATE» dentro de una liga) daba el
    número 1 y chocaba con el grupo 1 de su competición: se saltaba con sus actas (alevín 2025-26: el desempate de
    la Fase Liga B y las Copas de Campeones B y C). Ahora va detrás de los de su competición, con el nombre de la
    federación; el que ya está en la base conserva su código, y uno solo sin número sigue siendo el 1."""
    conn = base()
    raw = {"893:1": entry("893", "1", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 1",
                          ["TAMARACEITE, U.D. A", "HURACAN, A.D. A", "MOYA, U.D.", "ARUCAS, C.F."]),
           "893:2": entry("893", "2", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 2",
                          ["GUIA, U.D.", "GALDAR, C.D.", "FIRGAS, U.D.", "TEROR, C.F."]),
           "893:9": entry("893", "9", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "DESEMPATE",
                          ["GUIA, U.D.", "MOYA, U.D.", "TEROR, C.F."]),
           "893:8": entry("893", "8", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "FASE B",
                          ["GALDAR, C.D.", "ARUCAS, C.F.", "FIRGAS, U.D."]),
           "956:7": entry("956", "7", "FINAL LIGA PRIMERA BENJAMIN LANZAROTE", "GRUPO ÚNICO",
                          ["HARIA, C.D.", "TEGUISE, U.D.", "SAN ISIDRO, U.D."])}
    write(tmp_path, raw, {}, {})
    lines = []
    report = GR.import_changed_grupos(conn, str(tmp_path), log=lines.append)["2021-2022"]
    assert report["clash"] == 0 and report["created"] == 4, (report, lines)
    groups = dict(conn.execute("SELECT code, name FROM groups"))
    # Por su nombre (DESEMPATE, FASE B), detrás de GC1 y GC2.
    assert {k: groups[k] for k in ("GC3", "GC4")} == {"GC3": "Desempate", "GC4": "Fase B"}
    assert groups["LZ1F1"] == "Grupo 1"
    owned = conn.execute("SELECT g.code, f.grupo FROM fiflp_groups f JOIN groups g ON g.id=f.group_id").fetchall()
    # Una fuente que cambia rehace los grupos con los mismos códigos (no se corren).
    raw["893:8"]["standings"][0]["pts"] = 7
    write(tmp_path, raw, {}, {})
    again = GR.import_changed_grupos(conn, str(tmp_path), log=lines.append)["2021-2022"]
    assert again["redone"] == 4 and again["clash"] == 0
    assert conn.execute("SELECT g.code, f.grupo FROM fiflp_groups f JOIN groups g ON g.id=f.group_id").fetchall() == owned


def test_la_a_del_primer_equipo_en_las_actas_es_el_de_la_clasificacion():
    """Las actas de las mayores escriben el primer equipo con la A suelta ('BAÑADEROS, C.D. UNION COSTA A') y la
    clasificación lo trae con su nombre de la base ('Bañaderos'): la A restaba lo justo para no emparejarlos y, con
    otro equipo así en el grupo, ninguno se emparejaba (el ensayo de la parte F: INF1G1, y test_db_sanity en rojo).
    El grupo queda con un nombre por equipo, el de la base si uno de los dos tiene la grafía de la federación."""
    name = lambda raw: raw
    entry = {"standings": [{"team": "Bañaderos"}, {"team": "Gáldar CF"}, {"team": "Moya"}]}
    matches = [("1", "BAÑADEROS, C.D. UNION COSTA A", "HM-ROQUE AMAGRO, C.D. A", 1, 0, "", "", "", 1, {}),
               ("2", "Moya", "BAÑADEROS, C.D. UNION COSTA A", 0, 2, "", "", "", 2, {})]
    fixed = GR._same_team_in_group(name, entry, matches)
    assert {fixed(n) for n in ("Bañaderos", "BAÑADEROS, C.D. UNION COSTA A")} == {"Bañaderos"}
    assert {fixed(n) for n in ("Gáldar CF", "HM-ROQUE AMAGRO, C.D. A")} == {"Gáldar CF"}
    assert fixed("Moya") == "Moya"


def test_muchos_grupos_con_un_equipo_escrito_de_dos_formas_no_se_encadenan(tmp_path, monkeypatch):
    """Cada grupo con un equipo escrito de dos formas (la clasificación y las actas) arregla solo sus nombres. Hasta
    el 1/12/2026 cada uno envolvía la función de nombres del anterior y cada envoltorio la llamaba dos veces: el
    coste se doblaba en cada grupo así. Con las mayores, 2025-26 tenía 26 y la importación no acababa (el ensayo
    de la parte F). Aquí, 12 grupos: con la cadena, más de 2^12 llamadas por nombre."""
    llamadas = []
    limpio = GR.clean_team_name
    monkeypatch.setattr(GR, "clean_team_name", lambda n: llamadas.append(1) or limpio(n))
    conn = base()
    # El grupo 1, ya en la base (GC1): da a sus hermanos el prefijo, la fase y la isla.
    raw = {"893:1": entry("893", "1", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 1",
                          ["TAMARACEITE, U.D. A", "HURACAN, A.D. A", "MOYA, U.D.", "ARUCAS, C.F."])}
    index, actas = {}, {}
    for g in range(2, 14):
        equipos = [f'EQUIPO{g}X, C.D. "B"', f"RIVAL{g}A, U.D.", f"RIVAL{g}B, U.D.", f"RIVAL{g}C, U.D."]
        raw[f"893:{g}"] = entry("893", str(g), "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", f"GRUPO {g}", equipos)
        cod = 1000 + g
        index[str(cod)] = {"comp_id": "893", "grupo": str(g), "jornada": "1"}
        # En el acta, el primero escrito de otra forma (como 'TINAJOB "B"' y 'TINAJO "B"').
        actas[str(cod)] = acta(cod, "1", "06-11-2021", f'EQUIPO{g} "B", C.D. B', f"RIVAL{g}A, U.D.", 1, 0)
    write(tmp_path, raw, index, actas)
    report = GR.import_changed_grupos(conn, str(tmp_path), log=lambda *a: None)["2021-2022"]
    assert report["created"] == 12
    assert len(llamadas) < 5000, len(llamadas)
    # Cada grupo, con su equipo una sola vez (el de la clasificación es el del acta).
    for g in range(2, 14):
        gid = conn.execute("SELECT id FROM groups WHERE code=?", (f"GC{g}",)).fetchone()[0]
        en_tabla = {r[0] for r in conn.execute("SELECT team_id FROM standings WHERE group_id=?", (gid,))}
        en_partidos = {r[0] for r in conn.execute("SELECT home_team_id FROM matches WHERE group_id=?", (gid,))}
        assert len(en_tabla) == 4 and en_partidos <= en_tabla


# ── Temporadas archivadas (2017-18 a 2020-21): alta perezosa desde la federación ──

ARCHIVE_COMPS = [
    # (nombre en el catálogo, código, fase, isla), los 14 de CodTemporada 13 a 16.
    ("LIGA PREFERENTE BENJAMIN F-8 GRAN CANARIA", "BPGC", "Preferente GC", "grancanaria"),
    ("LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GC", "Primera Fase GC", "grancanaria"),
    ("LIGA PREFERENTE BENJAMIN F-8 DE LANZAROTE", "LZP", "Preferente Lanzarote", "lanzarote"),
    ("LIGA PRIMERA BENJAMIN F-8 DE LANZAROTE", "LZ1", "Primera Lanzarote", "lanzarote"),
    ("SEMIFINALES LIGA PRIMERA BENJAMIN LANZAROTE", "LZ1S", "Semifinal Liga Primera Lanzarote", "lanzarote"),
    ("FINAL LIGA PRIMERA BENJAMIN LANZAROTE", "LZ1F", "Final Liga Primera Lanzarote", "lanzarote"),
    ("LIGA BENJAMIN F-8 FUERTEVENTURA", "FV1", "Fuerteventura", "fuerteventura"),
    ("COPA BENJAMIN F-8 FUERTEVENTURA", "CFV", "Copa Fuerteventura", "fuerteventura"),
    ("FINAL COPA BENJAMIN FUERTEVENTURA", "CFVF", "Final Copa Fuerteventura", "fuerteventura"),
    ("SUPERLIGA BENJAMIN FUERTEVENTURA", "FVS", "Superliga Fuerteventura", "fuerteventura"),
    ("COPA DE CAMPEONES BENJAMIN GRAN CANARIA", "BC", "Copa de Campeones", "grancanaria"),
    ("COPA DE CAMPEONES PREBENJAMIN GRAN CANARIA", "PCC", "Copa de Campeones", "grancanaria"),
    ("LIGA PREBENJAMIN DE GRAN CANARIA", "PGC", "Primera Fase GC", "grancanaria"),
    ("COPA PREBENJAMIN", "PCGC", "Copa Gran Canaria", "grancanaria"),
]


def test_archive_competitions_get_their_code_phase_and_island_from_the_name():
    for name, prefix, phase, island in ARCHIVE_COMPS:
        assert GR.meta_by_name(name) == (prefix, phase, island), name
    # Fútbol sala, una copa prebenjamín de otra isla o un formato que no se conoce: sin código.
    assert GR.meta_by_name("LIGA BENJAMIN FUTBOL SALA GRAN CANARIA") is None
    assert GR.meta_by_name("COPA PREBENJAMIN LANZAROTE") is None
    assert GR.meta_by_name("TORNEO RARO") is None
    # Las finales y semifinales, las de su competición base con F o S detrás.
    assert GR.meta_by_name("FINAL LIGA PREFERENTE BENJAMIN F-8 DE LANZAROTE") == (
        "LZPF", "Final Liga Preferente Lanzarote", "lanzarote")
    assert GR.meta_by_name("SEMIFINAL COPA BENJAMIN F-8 FUERTEVENTURA") == (
        "CFVS", "Semifinal Copa Fuerteventura", "fuerteventura")
    assert GR.meta_by_name("FINAL LIGA FUTBOL SALA") is None


def test_comp_meta_reads_the_name_only_for_archived_seasons_and_last():
    conn = base()
    name = "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA"
    assert GR.comp_meta(conn, "174", [], name) is None                      # 2021-26: nunca por nombre
    assert GR.comp_meta(conn, "174", [], name, by_name=True) == ("GC", "Primera Fase GC", "grancanaria")
    # Antes que el nombre: los hermanos, EXTRA_META y COMP_META.
    sibling = ({"grupo_name": "GRUPO 1"}, 1)
    assert GR.comp_meta(conn, "174", [sibling], "COPA PREBENJAMIN", by_name=True) == (
        "GC", "Primera Fase GC", "grancanaria")
    assert GR.comp_meta(conn, "956", [], "COPA PREBENJAMIN", by_name=True) == GR.EXTRA_META["956"]
    assert GR.comp_meta(conn, "892", [], "COPA PREBENJAMIN", by_name=True) == (
        "LZP", "Preferente Lanzarote", "lanzarote")


ARCHIVED = "2018-2019"


def archive_base():
    """La base de hoy en miniatura: 2021-22 (con UD Guía, Teror y Arucas B) y la temporada en curso;
    ninguna archivada."""
    conn = sqlite3.connect(":memory:")
    conn.executescript(SCHEMA)
    migrate(conn)
    conn.executescript("""
      INSERT INTO seasons(id, name, start_year, end_year, is_current) VALUES
        (1, '2021-2022', 2021, 2022, 0), (2, '2026-2027', 2026, 2027, 1);
      INSERT INTO categories(id, name) VALUES (1, 'BENJAMIN'), (2, 'PREBENJAMIN');
      INSERT INTO groups(id, season_id, category_id, code, name, full_name, phase, island) VALUES
        (1, 1, 1, 'GC1', 'Grupo 1', 'BENJAMIN PRIMERA FASE GC - Grupo 1', 'Primera Fase GC', 'grancanaria');
      INSERT INTO teams(id, name) VALUES (1, 'UD Guía'), (2, 'Teror'), (3, 'Arucas B'), (4, 'Moya');
      INSERT INTO standings(group_id, team_id, position, points, played, won, drawn, lost, gf, gc, gd) VALUES
        (1, 1, 1, 9, 3, 3, 0, 0, 9, 1, 8), (1, 2, 2, 6, 3, 2, 0, 1, 5, 3, 2),
        (1, 3, 3, 3, 3, 1, 0, 2, 2, 5, -3), (1, 4, 4, 0, 3, 0, 0, 3, 1, 8, -7);
    """)
    return conn


def archive_acta(cod, jornada, date, home, away, hs, as_, scorer):
    a = acta(cod, jornada, date, home, away, hs, as_, scorer)
    a["header"]["season"] = "2018/2019"
    return a


def write_archive(folder, raw, actas, status="complete", season=ARCHIVED):
    """Los raws de una temporada archivada con los formatos de la federación de 2017-2021 y, según
    `status`, su _status.json: 'complete' (pending 0), 'pending' (quedan actas) o None (sin él)."""
    (folder / f"fiflp_goleadores_{season}_raw.json").write_text(json.dumps(raw), encoding="utf-8")
    index = {cod: {"comp_id": "303", "grupo": "11", "jornada": a["header"]["jornada"]} for cod, a in actas.items()}
    (folder / f"fiflp_actas_{season}_index.json").write_text(json.dumps(index), encoding="utf-8")
    (folder / f"fiflp_actas_{season}_raw.json").write_text(json.dumps(actas), encoding="utf-8")
    path = folder / f"fiflp_actas_{season}_status.json"
    if status is None:
        path.unlink(missing_ok=True)
    else:
        pending = 0 if status == "complete" else 12
        path.write_text(json.dumps({"season": season, "pending": pending, "fetched": 40, "unenumerated_comps": 0}),
                        encoding="utf-8")


def archive_raw():
    name = "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA"
    return {"303:11": entry("303", "11", name, "GRUPO 1", ["GUIAA, U.D. \"A\"", "TEROR BALOMPIE A, U.D.",
                                                          "FIRGAS, C.D.", "GALDAR, C.D."]),
            "303:12": entry("303", "12", name, "GRUPO 2", ["ARUCAS B, C.F. \"B\"", "MOYA, U.D.", "VALLESECO, U.D."])}


def archive_actas():
    return {"901": archive_acta(901, "1", "06-10-2018", 'GUIAA, U.D. "A"', "FIRGAS, C.D.", 3, 0, "PEREZ, LUIS"),
            "902": archive_acta(902, "1", "06-10-2018", "TEROR BALOMPIE A, U.D.", "GALDAR, C.D.", 1, 1, None)}


def test_an_archived_season_is_created_with_its_first_group_once_its_actas_are_downloaded(tmp_path):
    conn = archive_base()
    write_archive(tmp_path, archive_raw(), archive_actas())
    lines = []
    report = GR.import_changed_grupos(conn, str(tmp_path), log=lines.append)[ARCHIVED]
    assert report["created"] == 2 and report["season_created"] and report["clash"] == 0
    assert any("temporada nueva" in line for line in lines)
    assert conn.execute("SELECT start_year, end_year, is_current FROM seasons WHERE name=?",
                        (ARCHIVED,)).fetchone() == (2018, 2019, 0)
    groups = conn.execute("""SELECT g.code, g.phase, g.island, g.name FROM groups g JOIN seasons s ON s.id=g.season_id
                             WHERE s.name=? ORDER BY g.code""", (ARCHIVED,)).fetchall()
    assert groups == [("GC1", "Primera Fase GC", "grancanaria", "Grupo 1"),
                      ("GC2", "Primera Fase GC", "grancanaria", "Grupo 2")]
    # Los partidos de sus actas aplanadas, con su cod_acta y sus alineaciones.
    rows = conn.execute("""SELECT t1.name, t2.name, m.home_score, m.away_score, m.cod_acta FROM matches m
        JOIN teams t1 ON t1.id=m.home_team_id JOIN teams t2 ON t2.id=m.away_team_id JOIN groups g ON g.id=m.group_id
        JOIN seasons s ON s.id=g.season_id WHERE s.name=? ORDER BY m.cod_acta""", (ARCHIVED,)).fetchall()
    assert rows == [("UD Guía", "Firgas", 3, 0, 901), ("Teror", "Gáldar", 1, 1, 902)]
    assert conn.execute("""SELECT a.goals FROM appearances a JOIN players p ON p.id=a.player_id
                           WHERE p.full_name='PEREZ, LUIS'""").fetchone()[0] == 1
    # Los nombres de 2021-22 a pesar de los formatos de entonces ('GUIAA', 'TEROR BALOMPIE A').
    gc2 = {r[0] for r in conn.execute("""SELECT t.name FROM standings st JOIN teams t ON t.id=st.team_id
        JOIN groups g ON g.id=st.group_id JOIN seasons s ON s.id=g.season_id WHERE s.name=? AND g.code='GC2'""",
        (ARCHIVED,))}
    assert gc2 == {"Arucas B", "Moya", "Valleseco"}
    assert conn.execute("SELECT 1 FROM raw_imports WHERE path=?", (f"grupos:{ARCHIVED}",)).fetchone()
    # Sin cambios, nada; con un acta más, los mismos grupos y los mismos nombres. GC1 tiene actas y no se rehace (el
    # acta nueva no entra; antes lo intentaba y, con cuerpo técnico, como en las de verdad, fallaba igual); GC2, sin
    # ninguna, se rehace.
    ids = conn.execute("SELECT id, code FROM groups ORDER BY id").fetchall()
    teams = conn.execute("SELECT id, name FROM teams ORDER BY id").fetchall()
    assert GR.import_changed_grupos(conn, str(tmp_path), log=lines.append) == {}
    actas = archive_actas()
    actas["903"] = archive_acta(903, "2", "13-10-2018", "FIRGAS, C.D.", "TEROR BALOMPIE A, U.D.", 0, 2, None)
    write_archive(tmp_path, archive_raw(), actas)
    again = GR.import_changed_grupos(conn, str(tmp_path), log=lines.append)[ARCHIVED]
    assert again["with_actas"] == 1 and again["redone"] == 1 and again["created"] == 0
    assert not again.get("season_created")
    assert conn.execute("SELECT id, code FROM groups ORDER BY id").fetchall() == ids
    assert conn.execute("SELECT id, name FROM teams ORDER BY id").fetchall() == teams
    assert conn.execute("SELECT count(*) FROM matches WHERE cod_acta IS NOT NULL").fetchone()[0] == 2


def test_an_archived_season_waits_for_its_actas_and_leaves_no_fingerprint(tmp_path):
    conn = archive_base()
    lines = []
    for status in ("pending", None):
        write_archive(tmp_path, archive_raw(), archive_actas(), status=status)
        assert GR.import_changed_grupos(conn, str(tmp_path), log=lines.append) == {}
        assert not conn.execute("SELECT 1 FROM seasons WHERE name=?", (ARCHIVED,)).fetchone()
        assert not conn.execute("SELECT 1 FROM raw_imports WHERE path LIKE 'grupos:%'").fetchone()
    assert any("esperando a que acabe la descarga de sus actas" in line for line in lines)
    # Un raw suelto de una temporada que no está en la lista (2015-16) no da de alta nada.
    write_archive(tmp_path, archive_raw(), archive_actas(), season="2015-2016")
    GR.import_changed_grupos(conn, str(tmp_path), log=lines.append)
    assert not conn.execute("SELECT 1 FROM seasons WHERE name='2015-2016'").fetchone()
    assert not conn.execute("SELECT 1 FROM raw_imports WHERE path='grupos:2015-2016'").fetchone()


def test_an_old_fingerprint_of_a_missing_archived_season_does_not_block_it(tmp_path):
    """La base de hoy ya tiene huellas grupos:2017-2018…2020-2021, de cuando esas temporadas se
    saltaban: una archivada que falta se evalúa siempre, sin mirar su huella."""
    conn = archive_base()
    write_archive(tmp_path, archive_raw(), archive_actas())
    conn.execute("CREATE TABLE IF NOT EXISTS raw_imports (path TEXT PRIMARY KEY, sha1 TEXT NOT NULL, imported_at TEXT NOT NULL)")
    conn.execute("INSERT INTO raw_imports VALUES (?, ?, datetime('now'))",
                 (f"grupos:{ARCHIVED}", GR.sources_digest(str(tmp_path), ARCHIVED)))
    assert GR.import_changed_grupos(conn, str(tmp_path), log=lambda *_: None)[ARCHIVED]["created"] == 2
    assert conn.execute("SELECT 1 FROM seasons WHERE name=?", (ARCHIVED,)).fetchone()


def test_an_archived_season_without_any_group_created_is_removed(tmp_path):
    conn = archive_base()
    # 'GUIA, U.D.' y 'GUIAA, U.D. "A"' son el mismo equipo (la A es el primer equipo): el grupo se salta.
    raw = {"303:11": entry("303", "11", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 1",
                           ["GUIA, U.D.", "GUIAA, U.D. \"A\"", "FIRGAS, C.D."])}
    write_archive(tmp_path, raw, {})
    lines = []
    report = GR.import_changed_grupos(conn, str(tmp_path), log=lines.append)[ARCHIVED]
    assert report["created"] == 0 and report["clash"] == 1
    assert not conn.execute("SELECT 1 FROM seasons WHERE name=?", (ARCHIVED,)).fetchone()
    assert not conn.execute("SELECT 1 FROM raw_imports WHERE path=?", (f"grupos:{ARCHIVED}",)).fetchone()
    assert any("la temporada no se queda en la base" in line for line in lines)


def test_empty_federation_groups_are_counted(tmp_path):
    conn = archive_base()
    raw = archive_raw()
    raw["258:1"] = entry("258", "1", "FINAL LIGA PRIMERA BENJAMIN LANZAROTE", "GRUPO 1", [])
    write_archive(tmp_path, raw, archive_actas())
    report = GR.import_changed_grupos(conn, str(tmp_path), log=lambda *_: None)[ARCHIVED]
    assert report["created"] == 2 and report["empty"] == 1


def test_the_sources_fingerprint_ignores_the_folder_and_follows_the_import_version(tmp_path, monkeypatch):
    import import_fiflp_actas
    one, two = tmp_path / "uno", tmp_path / "dos"
    for folder in (one, two):
        folder.mkdir()
        write_archive(folder, archive_raw(), archive_actas())
    assert GR.sources_digest(str(one), ARCHIVED) == GR.sources_digest(str(two), ARCHIVED)
    before = GR.sources_digest(str(one), ARCHIVED)
    monkeypatch.setattr(import_fiflp_actas, "IMPORT_VERSION", import_fiflp_actas.IMPORT_VERSION + "x")
    assert GR.sources_digest(str(one), ARCHIVED) != before


def test_an_archived_season_prefers_the_names_of_2021_onwards_to_those_invented_by_another():
    conn = archive_base()
    # 2017-18 ya archivada, con un nombre inventado (pretty_name) para el mismo club.
    conn.executescript("""
      INSERT INTO seasons(id, name, start_year, end_year, is_current) VALUES (3, '2017-2018', 2017, 2018, 0);
      INSERT INTO groups(id, season_id, category_id, code, name, full_name, phase, island) VALUES
        (2, 3, 1, 'GC1', 'Grupo 1', 'BENJAMIN PRIMERA FASE GC - Grupo 1', 'Primera Fase GC', 'grancanaria');
      INSERT INTO teams(id, name) VALUES (5, 'Guia Inventado');
      INSERT INTO standings(group_id, team_id, position, points, played, won, drawn, lost, gf, gc, gd) VALUES
        (2, 5, 1, 3, 1, 1, 0, 0, 3, 0, 3);
    """)
    raw = {"303:11": entry("303", "11", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 1",
                           ["GUIA, U.D.", "FIRGAS, C.D.", "GALDAR, C.D."])}
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        write_archive(Path(folder), raw, {})
        GR.import_changed_grupos(conn, folder, log=lambda *_: None)
    names = {r[0] for r in conn.execute("""SELECT t.name FROM standings st JOIN teams t ON t.id=st.team_id
        JOIN groups g ON g.id=st.group_id JOIN seasons s ON s.id=g.season_id WHERE s.name=?""", (ARCHIVED,))}
    assert "UD Guía" in names and "Guia Inventado" not in names


def test_las_mesas_with_another_sponsor_is_the_same_club_and_its_b_keeps_its_name(tmp_path):
    """U.D. Las Mesas Bachicao (2017-20) es Las Mesas Hu. (desde 2020-21), y su B, con el mismo nombre
    de la federación en 2018-19 y en 2021-24, Las Mesas B: nunca 'Las Mesas Bachicao B'."""
    conn = archive_base()
    conn.executescript("""
      INSERT INTO groups(id, season_id, category_id, code, name, full_name, phase, island) VALUES
        (2, 1, 1, 'BPGC1', 'Grupo 1', 'BENJAMIN PREFERENTE GC - Grupo 1', 'Preferente GC', 'grancanaria');
      INSERT INTO teams(id, name) VALUES (15, 'Las Mesas Hu.'), (57, 'Las Mesas B');
      INSERT INTO standings(group_id, team_id, position, points, played, won, drawn, lost, gf, gc, gd) VALUES
        (2, 15, 1, 3, 1, 1, 0, 0, 3, 0, 3), (1, 57, 5, 0, 3, 0, 0, 3, 0, 9, -9);
    """)
    raw = {"280:1": entry("280", "1", "LIGA PREFERENTE BENJAMIN F-8 GRAN CANARIA", "GRUPO 1",
                          ['MESAS BACHICAO A, U.D. LAS "A"', "FIRGAS, C.D."]),
           "303:12": entry("303", "12", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 2",
                           ['MESAS B, U.D. LAS "B"', "MOYA, U.D.", "VALLESECO, U.D."])}
    write_archive(tmp_path, raw, {})
    GR.import_changed_grupos(conn, str(tmp_path), log=lambda *_: None)
    rows = dict(conn.execute("""SELECT t.name, t.id FROM standings st JOIN teams t ON t.id=st.team_id
        JOIN groups g ON g.id=st.group_id JOIN seasons s ON s.id=g.season_id WHERE s.name=?""", (ARCHIVED,)))
    assert rows["Las Mesas Hu."] == 15 and rows["Las Mesas B"] == 57
    assert not any("Bachicao" in name for name, in conn.execute("SELECT name FROM teams"))


def test_a_2021_onwards_season_never_looks_at_archived_names_nor_modernises_them(tmp_path, monkeypatch):
    import fiflp_names
    conn = base()
    # Un club que solo está, con otro nombre, en una temporada archivada.
    conn.executescript("""
      INSERT INTO seasons(id, name, start_year, end_year, is_current) VALUES (2, '2020-2021', 2020, 2021, 0);
      INSERT INTO groups(id, season_id, category_id, code, name, full_name, phase, island) VALUES
        (2, 2, 1, 'GC1', 'Grupo 1', 'BENJAMIN PRIMERA FASE GC - Grupo 1', 'Primera Fase GC', 'grancanaria');
      INSERT INTO teams(id, name) VALUES (7, 'UD Firgas Viejo');
      INSERT INTO standings(group_id, team_id, position, points, played, won, drawn, lost, gf, gc, gd) VALUES
        (2, 7, 1, 3, 1, 1, 0, 0, 3, 0, 3);
    """)
    monkeypatch.setattr(fiflp_names, "modern_fed_name", lambda *a: (_ for _ in ()).throw(AssertionError("2021-26")))
    raw = {"893:2": entry("893", "2", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 2",
                          ["FIRGAS, U.D.", "GALDAR, C.D.", "TEROR, C.F."])}
    raw["893:1"] = entry("893", "1", "LIGA PRIMERA BENJAMIN F-8 GRAN CANARIA", "GRUPO 1",
                         ["TAMARACEITE, U.D. A", "HURACAN, A.D. A", "MOYA, U.D.", "ARUCAS, C.F."])
    write(tmp_path, raw, {}, {})
    GR.import_changed_grupos(conn, str(tmp_path), log=lambda *_: None)
    names = {r[0] for r in conn.execute("""SELECT t.name FROM standings st JOIN teams t ON t.id=st.team_id
        JOIN groups g ON g.id=st.group_id WHERE g.code='GC2'""")}
    assert names == {"Firgas", "Gáldar", "Teror"}


def test_the_letter_a_is_the_first_team_when_two_clubs_share_a_name():
    conn = base()
    names = GR.unique_names({'UNION VIERA A, C.F. "A"': "Unión Viera", "UNION VIERA, C.F.": "Unión Viera"}, conn)
    assert names == {'UNION VIERA A, C.F. "A"': "Unión Viera", "UNION VIERA, C.F.": "Unión Viera"}


def test_two_teams_crossed_in_a_closed_table_are_put_back_by_position(monkeypatch):
    conn = base()
    conn.executescript("""
      INSERT INTO seasons(id, name, start_year, end_year, is_current) VALUES (2, '2016-2017', 2016, 2017, 0);
      INSERT INTO groups(id, season_id, category_id, code, name, phase, island) VALUES
        (2, 2, 1, 'FV13', 'Grupo 3', 'Fuerteventura', 'fuerteventura');
      INSERT INTO teams(id, name) VALUES (10, 'Gran Tarajal'), (11, 'UD Tarajalejo'), (12, 'UD Tarajalejo B'),
        (13, 'Playa Negra');
      INSERT INTO standings(group_id, team_id, position, points, played, won, drawn, lost, gf, gc, gd) VALUES
        (2, 13, 1, 6, 2, 2, 0, 0, 5, 1, 4), (2, 10, 2, 3, 2, 1, 0, 1, 4, 3, 1),
        (2, 12, 3, 3, 2, 1, 0, 1, 2, 2, 0), (2, 11, 4, 0, 2, 0, 0, 2, 1, 6, -5);
      INSERT INTO matches(id, group_id, jornada, home_team_id, away_team_id, home_score, away_score) VALUES
        (1, 2, 'Jornada 1', 10, 11, 3, 1);
      INSERT INTO scorers(group_id, player_name, team_id, goals, games) VALUES (2, 'PEPE', 10, 3, 1);
    """)
    monkeypatch.setattr(GR, "POSITION_FIXES", {("2016-2017", "FV13"): {2: "UD Tarajalejo", 3: "Gran Tarajal B",
                                                                       4: "Gran Tarajal"}})
    assert GR.fix_positions(conn, log=lambda *_: None) == 3
    table = conn.execute("""SELECT st.position, t.name FROM standings st JOIN teams t ON t.id=st.team_id
                            WHERE st.group_id=2 ORDER BY st.position""").fetchall()
    assert table == [(1, "Playa Negra"), (2, "UD Tarajalejo"), (3, "Gran Tarajal B"), (4, "Gran Tarajal")]
    match = conn.execute("""SELECT h.name, a.name FROM matches m JOIN teams h ON h.id=m.home_team_id
                            JOIN teams a ON a.id=m.away_team_id""").fetchone()
    assert match == ("UD Tarajalejo", "Gran Tarajal")
    assert conn.execute("SELECT t.name FROM scorers s JOIN teams t ON t.id=s.team_id").fetchone() == ("UD Tarajalejo",)
    # El B que ya no usa nadie, fuera; la otra temporada, intacta.
    assert not conn.execute("SELECT 1 FROM teams WHERE name='UD Tarajalejo B'").fetchone()
    assert conn.execute("SELECT count(*) FROM standings WHERE group_id=1").fetchone()[0] == 4
    # Por posición: otra pasada no deshace nada.
    assert GR.fix_positions(conn, log=lambda *_: None) == 0
    assert conn.execute("""SELECT t.name FROM standings st JOIN teams t ON t.id=st.team_id
                           WHERE st.group_id=2 AND st.position=2""").fetchone() == ("UD Tarajalejo",)


def test_in_the_current_season_a_team_is_put_right_by_its_name(monkeypatch):
    conn = base()
    conn.execute("INSERT INTO teams(id, name) VALUES (20, 'O. Marítima')")
    conn.execute("""INSERT INTO standings(group_id, team_id, position, points, played, won, drawn, lost, gf, gc, gd)
                    VALUES (1, 20, 5, 0, 0, 0, 0, 0, 0, 0, 0)""")
    monkeypatch.setattr(GR, "POSITION_FIXES", {("2021-2022", "GC1"): {"O. Marítima": "Juventud Marítima"}})
    assert GR.fix_positions(conn, log=lambda *_: None) == 1
    assert conn.execute("""SELECT t.name FROM standings st JOIN teams t ON t.id=st.team_id
                           WHERE st.position=5""").fetchone() == ("Juventud Marítima",)
    assert not conn.execute("SELECT 1 FROM teams WHERE name='O. Marítima'").fetchone()
    assert GR.fix_positions(conn, log=lambda *_: None) == 0




def test_a_fix_that_would_repeat_a_match_leaves_its_group_and_does_the_rest(monkeypatch):
    """Un cambio que dejaría un partido repetido (UNIQUE de matches: el gemelo de un equipo con sus mismos
    partidos) no se hace en su grupo, y los de los demás grupos sí: antes el IntegrityError tumbaba el paso."""
    conn = base()
    conn.executescript("""
      INSERT INTO groups(id, season_id, category_id, code, name, phase, island) VALUES (2, 1, 1, 'GC2', 'Grupo 2', 'Primera Fase GC', 'grancanaria');
      INSERT INTO teams(id, name) VALUES (20, 'O. Marítima'), (21, 'MORA, C.D.');
      INSERT INTO standings(group_id, team_id, position, points, played, won, drawn, lost, gf, gc, gd)
        VALUES (2, 20, 1, 0, 0, 0, 0, 0, 0, 0, 0);
      INSERT INTO matches(group_id, jornada, home_team_id, away_team_id) VALUES (1, '1', 3, 4), (1, '1', 21, 4);
    """)
    monkeypatch.setattr(GR, "POSITION_FIXES", {("2021-2022", "GC1"): {"MORA, C.D.": "Moya"},
                                               ("2021-2022", "GC2"): {"O. Marítima": "Juventud Marítima"}})
    logs = []
    assert GR.fix_positions(conn, log=logs.append) == 1
    assert any("GC1" in line and "UNIQUE" in line for line in logs)
    assert conn.execute("SELECT count(*) FROM matches WHERE home_team_id=21").fetchone()[0] == 1, "GC1, como estaba"
    assert conn.execute("""SELECT t.name FROM standings st JOIN teams t ON t.id=st.team_id
                           WHERE st.group_id=2""").fetchone() == ("Juventud Marítima",)


def test_the_retired_atletico_fomento_of_pg2_2025_26_keeps_its_name_and_its_calendar(tmp_path):
    """«CD Batán» en la tabla del portal de PG2 de 2025-26 es el Atlético Fomento que se retiró ('ATLETICO
    FOMENTO, CLUB' en la federación, con sus 28 derrotas 0-3 y fuera de su clasificación). Las pasadas del
    bot (fix_positions y, como cambia la tabla, el detalle de 2025-26) lo dejan con su nombre, con sus
    partidos del calendario de la federación y con el grupo cuadrado (desvío 0); otra pasada no cambia
    nada. Sobre una copia de la base del repo."""
    import shutil
    import pytest
    from import_fiflp_detalle import import_changed_detalle
    from score_deviation import group_deviation, load_baseline
    if not (ROOT / "futbolbase.db").exists():
        pytest.skip("futbolbase.db no está disponible")
    shutil.copy(ROOT / "futbolbase.db", tmp_path / "futbolbase.db")
    conn = sqlite3.connect(tmp_path / "futbolbase.db")
    gid, = conn.execute("""SELECT g.id FROM groups g JOIN seasons s ON s.id=g.season_id
                           WHERE s.name='2025-2026' AND g.code='PG2'""").fetchone()

    def state():
        row = conn.execute("""SELECT t.name, st.points, st.played FROM standings st JOIN teams t ON t.id=st.team_id
                              WHERE st.group_id=? AND st.position=15""", (gid,)).fetchone()
        scores = conn.execute("""SELECT CASE WHEN m.home_team_id=t.id THEN m.home_score ELSE m.away_score END,
                                        CASE WHEN m.home_team_id=t.id THEN m.away_score ELSE m.home_score END
                                 FROM matches m JOIN teams t ON t.id IN (m.home_team_id, m.away_team_id)
                                 WHERE m.group_id=? AND t.name='Atlético Fomento'""", (gid,)).fetchall()
        return row, sorted(set(scores)), len(scores)

    quiet = lambda *_: None  # noqa: E731
    for _ in range(2):
        GR.fix_positions(conn, log=quiet)
        import_changed_detalle(conn, folder=str(ROOT / "scripts"), log=quiet)
        assert state() == (("Atlético Fomento", 0, 28), [(0, 3)], 28)
        assert not conn.execute("""SELECT 1 FROM standings st JOIN teams t ON t.id=st.team_id
                                   WHERE st.group_id=? AND t.name='CD Batán'""", (gid,)).fetchone()
    assert GR.fix_positions(conn, log=quiet) == 0
    # La tabla del portal daba 10 goles a favor de más a Santa Brígida y a Las Huesas: el detalle les pone
    # los de la federación (68 y 64, los del calendario) y el grupo cuadra, sin subir la línea base.
    assert conn.execute("""SELECT t.name, st.gf, st.gd FROM standings st JOIN teams t ON t.id=st.team_id
                           WHERE st.group_id=? AND t.name IN ('Santa Brígida', 'Las Huesas') ORDER BY t.name""",
                        (gid,)).fetchall() == [("Las Huesas", 64, -78), ("Santa Brígida", 68, -98)]
    assert group_deviation(conn, gid)["dev"] == 0 == load_baseline()["2025-2026|PREBENJAMIN|PG2"]
