"""El índice del ranking (scripts/ranking.py).

100 es la media de la categoría: quien marca al ritmo medio, a rivales normales, en una liga de nivel 1 y
en un equipo de nivel 1 (o sin cifras), siendo de los mayores. Aquí se fijan el peso del rival, el nivel de cada
fase y de cada isla, el del equipo, el premio por edad, el plus de los partidos con los mayores, la corrección
de los pocos partidos y qué filas no cuentan, con casos inventados.
"""
import pytest

from ranking import (MIN_PARTIDOS_COMPOSICION, PLUS_ARRIBA, PLUS_ARRIBA_LEJOS, PLUS_PRIMER_ANIO, PRUDENCIA,
                     PRUDENCIA_TRAYECTORIA,
                     SIN_EQUIPO_DE_SU_EDAD, SIN_EQUIPOS, TOPE_GOLES_PARTIDO, UMBRAL_MAYORES, anios_por_debajo,
                     categoria_propia, cuota_de, cuota_mayores, encajados_prudente, factor_edad, fase_que_cuenta,
                     goles_por_rival, goles_que_cuentan, indice,
                     letra_segunda_fase, medias_de, nivel_equipo, nivel_fase, nivel_isla, partidos_arriba,
                     partidos_primer_anio, peso_rival, plus_arriba, plus_primer_anio, primer_anio_con_los_mayores,
                     tiene_nivel)


def fila(t, c, fase, pj, tit, g, gr=None, isla=None, pct=None, club=frozenset(), equipos=SIN_EQUIPOS):
    """Una fila de once campos; sin los goles por rival, los goles tal cual (rivales de la media). `club`: las
    categorías en las que el club de esa fila tiene equipo esa temporada; `equipos`: la composición por años de
    su equipo y la de los otros equipos de su club en esa temporada y categoría (sin ella, ninguna)."""
    return (t, c, fase, pj, tit, g, g if gr is None else gr, isla, pct, frozenset(club), equipos)


def test_nivel_fase():
    assert nivel_fase("Segunda Fase A") == 1.30 and nivel_fase("Segunda Fase A GC") == 1.30
    assert nivel_fase("Segunda Fase B") == 1.15 and nivel_fase("Segunda Fase C GC") == 1.05
    assert nivel_fase("Segunda Fase D GC") == 1.00 and nivel_fase("Segunda Fase E GC") == 0.95
    assert nivel_fase("Segunda Fase F") == 0.90
    assert nivel_fase("Segunda Fase GC") == 1.0            # sin letra (2023-24)
    assert nivel_fase("Preferente GC") == 1.25 and nivel_fase("Preferente Lanzarote") == 1.25
    assert nivel_fase("Copa de Campeones") == 1.25 and nivel_fase("Copa Campeones Benjamin B") == 1.15
    assert nivel_fase("Primera Fase GC") == 1.0 and nivel_fase("Eliminatorias") == 1.0
    assert nivel_fase(None) == 1.0 and nivel_fase("segunda fase a") == 1.30


def test_factor_edad():
    assert factor_edad(2017, 2026, "benjamin") == 1.0      # de los mayores
    assert factor_edad(2018, 2026, "benjamin") == 1.10     # de los pequeños
    assert factor_edad(2019, 2026, "benjamin") == 1.25     # juega con los mayores
    assert factor_edad(2020, 2026, "benjamin") == 1.40
    assert factor_edad(2016, 2026, "benjamin") == 1.0      # más viejo de lo que cabe: sin premio
    assert factor_edad(2010, 2026, "juvenil") == 1.25


MEDIAS = {(2026, "benjamin"): 0.5}


def test_indice_media_es_100():
    # 20 partidos y 10 goles con una media de 0,5: marca al ritmo medio.
    assert indice([fila(2026, "benjamin", "Primera Fase GC", 20, 20, 10)], 2017, MEDIAS) == 100


def test_indice_premia_nivel_y_edad():
    base = indice([fila(2026, "benjamin", "Primera Fase GC", 20, 20, 30)], 2017, MEDIAS)
    assert base == round(100 * (60 + PRUDENCIA) / 26) == 254
    assert indice([fila(2026, "benjamin", "Segunda Fase A", 20, 20, 30)], 2017, MEDIAS) == round(100 * (78 + 6) / 26) == 323
    assert indice([fila(2026, "benjamin", "Primera Fase GC", 20, 20, 30)], 2018, MEDIAS) == round(100 * (66 + 6) / 26) == 277


def test_pocos_partidos_no_gana():
    uno = indice([fila(2026, "benjamin", "Primera Fase GC", 1, 1, 3)], 2017, MEDIAS)      # 3 goles en 1 partido
    veinte = indice([fila(2026, "benjamin", "Primera Fase GC", 20, 20, 30)], 2017, MEDIAS)
    assert uno == round(100 * (6 + 6) / 7) == 171 and uno < veinte


def test_la_prudencia_de_la_trayectoria():
    # En toda la trayectoria se juntan niños de 16 partidos y de 110: ahí la corrección es de 20 partidos, no de 6.
    assert PRUDENCIA == 6 and PRUDENCIA_TRAYECTORIA == 20
    corto = [fila(2026, "benjamin", "Primera Fase GC", 16, 16, 32)]      # 2 por partido: GP = 32 ÷ 0,5 = 64
    largo = [fila(2026, "benjamin", "Primera Fase GC", 110, 110, 165)]   # 1,5 por partido: GP = 330
    # Con 6: 100 × (64 + 6) ÷ (16 + 6) = 318 frente a 100 × (330 + 6) ÷ (110 + 6) = 290: el de 16, delante.
    assert indice(corto, 2017, MEDIAS) == 318 and indice(largo, 2017, MEDIAS) == 290
    # Con 20: 100 × (64 + 20) ÷ (16 + 20) = 233 frente a 100 × (330 + 20) ÷ (110 + 20) = 269: el de 110, delante.
    assert indice(corto, 2017, MEDIAS, prudencia=PRUDENCIA_TRAYECTORIA) == 233
    assert indice(largo, 2017, MEDIAS, prudencia=PRUDENCIA_TRAYECTORIA) == 269
    # La media sigue siendo 100 con cualquier prudencia.
    assert indice([fila(2026, "benjamin", "Primera Fase GC", 20, 20, 10)], 2017, MEDIAS, prudencia=20) == 100


def test_filas_que_no_cuentan():
    filas = [fila(2026, "benjamin", None, 10, 10, 5), fila(2025, "benjamin", None, 30, 30, 90), fila(2026, "veteranos", None, 9, 9, 9)]
    assert indice(filas, 2017, MEDIAS) == 100          # 2025 no tiene media y «veteranos» no es una categoría
    assert indice([], 2017, MEDIAS) == 0
    assert indice([fila(2026, "benjamin", None, 10, 10, 5)], 2017, {(2026, "benjamin"): 0}) == 0


def test_medias_de():
    filas = [fila(2026, "benjamin", None, 10, 10, 5), fila(2026, "benjamin", None, 30, 0, 5), fila(2025, "alevin", None, 4, 4, 0)]
    assert medias_de(filas) == {(2026, "benjamin"): pytest.approx(0.25), (2025, "alevin"): 0.0}


def test_peso_rival():
    assert peso_rival(2.0, 2.0) == 1.0
    assert peso_rival(4.0, 2.0) == 0.5 and peso_rival(8.0, 2.0) == 0.5      # el rival más goleado: el mínimo
    assert peso_rival(1.0, 2.0) == 1.5 and peso_rival(1.6, 2.0) == 1.25      # el que menos encaja: hasta 1,5
    assert peso_rival(0, 2.0) == 1.5
    assert peso_rival(None, 2.0) == 1.0 and peso_rival(2.0, None) == 1.0 and peso_rival(2.0, 0) == 1.0


def test_nivel_equipo():
    assert nivel_equipo(1.0) == 1.15 and nivel_equipo(0.0) == 0.90
    assert nivel_equipo(0.5) == pytest.approx(1.025) and nivel_equipo(None) == 1.0
    assert nivel_equipo(1.7) == 1.15 and nivel_equipo(-0.2) == 0.90


def test_nivel_isla():
    assert nivel_isla("grancanaria") == 1.0 and nivel_isla("lanzarote") == 0.85
    assert nivel_isla("fuerteventura") == 0.85 and nivel_isla(None) == 1.0 and nivel_isla("otra") == 1.0


def test_indice_pondera_rival_liga_y_equipo():
    medias = {(2026, "benjamin"): 0.5}
    # 20 partidos y 30 goles, todos a rivales de la media: como antes.
    assert indice([fila(2026, "benjamin", "Primera Fase GC", 20, 20, 30, gr=30.0)], 2017, medias) == 254
    # Los mismos 30 goles, pero a los rivales más goleados (cada gol vale la mitad).
    assert indice([fila(2026, "benjamin", "Primera Fase GC", 20, 20, 30, gr=15.0)], 2017, medias) == round(100 * (30 + 6) / 26) == 138
    # En Lanzarote: 60 × 0,85.
    assert indice([fila(2026, "benjamin", "Lanzarote", 20, 20, 30, gr=30.0, isla="lanzarote")], 2017, medias) == round(100 * (51 + 6) / 26) == 219
    # En el primero del grupo: 60 × 1,15.
    assert indice([fila(2026, "benjamin", "Primera Fase GC", 20, 20, 30, gr=30.0, isla="grancanaria", pct=1.0)], 2017, medias) == round(100 * (69 + 6) / 26) == 288
    # En el último: 60 × 0,90.
    assert indice([fila(2026, "benjamin", "Primera Fase GC", 20, 20, 30, gr=30.0, pct=0.0)], 2017, medias) == round(100 * (54 + 6) / 26) == 231


def test_como_mucho_cuatro_goles_de_un_partido():
    # Los goles de más en un mismo partido no suman.
    assert TOPE_GOLES_PARTIDO == 4
    assert [goles_que_cuentan(g) for g in (None, 0, 1, 3, 4, 5, 7, 26)] == [0, 0, 1, 3, 4, 4, 4, 4]
    # Cuenta a mano: 7 goles a un rival que lo encaja todo (× 0,5), 2 al que menos encaja (× 1,5), 4 y 5 a rivales
    # de la media, y dos partidos sin goles. Sin tope serían 7 × 0,5 + 2 × 1,5 + 4 + 5 = 15,5; con él,
    # 4 × 0,5 + 2 × 1,5 + 4 + 4 = 13.
    apariciones = [(7, 0.5), (2, 1.5), (4, 1.0), (5, 1.0), (0, 1.2), (None, 1.0)]
    assert goles_por_rival(apariciones) == pytest.approx(13.0)
    assert goles_por_rival([]) == 0
    # En el índice: 6 partidos, esos goles (18 de verdad) con una media de 0,5 en benjamín, de los mayores.
    # 100 × (13 ÷ 0,5 + 6) ÷ (6 + 6) = 267; sin el tope, 100 × (31 + 6) ÷ 12 = 308. Los goles de la fila (18), los de
    # verdad: la media (medias_de) también sale con ellos.
    f = fila(2026, "benjamin", "Primera Fase GC", 6, 6, 18, gr=goles_por_rival(apariciones))
    assert indice([f], 2017, MEDIAS) == round(100 * (26 + 6) / 12) == 267
    assert medias_de([f]) == {(2026, "benjamin"): 3.0}


def test_medias_de_con_los_goles_sin_ponderar():
    # La media es de goles de verdad: los goles por rival (7.º campo) no la mueven.
    filas = [fila(2026, "benjamin", None, 10, 10, 5, gr=50.0), fila(2026, "benjamin", None, 10, 0, 5, gr=0.0)]
    assert medias_de(filas) == {(2026, "benjamin"): 0.5}


def test_encajados_prudente():
    # Lo que encaja un equipo en toda su temporada, con PRUDENCIA_RIVAL partidos de más a la media.
    assert encajados_prudente(0, 0, 2.0) == 2.0
    assert encajados_prudente(20, 1, 2.0) == pytest.approx(28 / 5)
    assert encajados_prudente(10, 20, 2.0) == pytest.approx(18 / 24)
    assert encajados_prudente(5, 3, None) is None and encajados_prudente(5, 3, 0) is None
    # Una goleada en un solo partido ya no hunde el peso al mínimo… salvo que sea de 20.
    assert peso_rival(encajados_prudente(20, 1, 2.0), 2.0) == 0.5
    assert peso_rival(encajados_prudente(3, 1, 2.0), 2.0) == pytest.approx(2.0 / (11 / 5))


def test_tiene_nivel_y_fase_que_cuenta():
    assert tiene_nivel("Segunda Fase D")                   # aunque valga 1,00
    assert tiene_nivel("Preferente GC") and tiene_nivel("Copa de Campeones")
    assert not tiene_nivel("Primera Fase GC") and not tiene_nivel("Eliminatorias")
    assert not tiene_nivel("Segunda Fase GC") and not tiene_nivel(None)
    assert fase_que_cuenta("Primera Fase GC", "A") == "Segunda Fase A"
    assert fase_que_cuenta("Eliminatorias", "F") == "Segunda Fase F"
    assert fase_que_cuenta("Segunda Fase C", "A") == "Segunda Fase C"
    assert fase_que_cuenta("Primera Fase GC", None) == "Primera Fase GC"
    assert fase_que_cuenta(None, "B") == "Segunda Fase B"
    assert letra_segunda_fase("Segunda Fase A GC") == "A" and letra_segunda_fase("segunda fase f") == "F"
    assert letra_segunda_fase("Segunda Fase GC") is None and letra_segunda_fase("Copa Campeones Benjamin B") is None
    assert letra_segunda_fase(None) is None


def test_nivel_fase_de_las_categorias_nuevas():
    """Los niveles de infantil, cadete y juvenil (parte E; entran en el ranking cuando la web los enseña)."""
    assert nivel_fase("División de Honor") == 1.50
    assert nivel_fase("Autonómica") == 1.45
    assert nivel_fase("Interinsular") == 1.35
    assert nivel_fase("Preferente GC Fase Oro") == 1.30
    assert nivel_fase("Preferente GC Fase Plata") == 1.15
    assert nivel_fase("Preferente GC") == 1.25
    assert nivel_fase("Primera GC") == 1.0
    assert nivel_fase("Segunda GC") == 0.95
    assert nivel_fase("Segunda Fase B") == 1.15              # sin cambio
    assert nivel_fase("Insular GC Fase 1") == 0.90
    assert nivel_fase("Insular B Lanzarote") == 0.85
    assert nivel_fase("Copa Insular Lanzarote") == 1.0        # una copa mezcla niveles
    # Lo que no empieza por el nivel no lo tiene: la fase de ascenso no es la liga a la que asciende.
    assert nivel_fase("Fase de Ascenso a División de Honor") == 1.0


def test_tiene_nivel_y_fase_que_cuenta_de_las_categorias_nuevas():
    assert tiene_nivel("Interinsular") and tiene_nivel("Insular GC")
    assert tiene_nivel("División de Honor") and tiene_nivel("Autonómica") and tiene_nivel("Segunda GC")
    assert tiene_nivel("Insular B Lanzarote") and tiene_nivel("Preferente GC Fase Oro")
    assert not tiene_nivel("Primera GC") and not tiene_nivel("Copa Insular Lanzarote")
    # Con la fase entera de la liga de su equipo esa temporada (la calcula E2), esa.
    assert fase_que_cuenta("Copa Insular Lanzarote", "Insular Lanzarote") == "Insular Lanzarote"
    assert fase_que_cuenta("Insular GC Fase 1", "Preferente GC") == "Insular GC Fase 1"   # tiene la suya
    assert fase_que_cuenta("Primera Fase GC", "A") == "Segunda Fase A"                   # hoy


def test_la_copa_de_campeones_de_las_nuevas_cuenta_con_su_liga():
    """En infantil, cadete y juvenil (por_liga: las del convenio, generate_js._cuenta_su_liga) la Copa de
    Campeones es una copa más: cuenta con la mejor liga de su equipo y, sin ella (una liga sin nivel propio,
    como la Primera), con 1, como las demás copas; nunca con su 1,25 fijo. En benjamín, prebenjamín y alevín
    de Gran Canaria, como siempre."""
    assert fase_que_cuenta("Copa de Campeones", "Primera Lanzarote", por_liga=True) == "Primera Lanzarote"
    assert fase_que_cuenta("Copa de Campeones", "Insular Fuerteventura", por_liga=True) == "Insular Fuerteventura"
    assert nivel_fase(fase_que_cuenta("Copa de Campeones", None, por_liga=True)) == 1.0
    assert fase_que_cuenta("Copa de Campeones", "Preferente GC Fase Oro", por_liga=True) == "Preferente GC Fase Oro"
    # Las demás, igual con por_liga.
    assert fase_que_cuenta("Copa Insular Lanzarote", "Insular Lanzarote", por_liga=True) == "Insular Lanzarote"
    assert fase_que_cuenta("Insular GC Fase 1", "Preferente GC", por_liga=True) == "Insular GC Fase 1"
    # Las de siempre: la suya, 1,25 (o la de su letra).
    assert fase_que_cuenta("Copa de Campeones", "A") == "Copa de Campeones"
    assert fase_que_cuenta("Copa Campeones Benjamin B", None) == "Copa Campeones Benjamin B"
    assert nivel_fase(fase_que_cuenta("Copa de Campeones", None)) == 1.25


def test_nivel_isla_interinsular():
    """Las ligas de varias islas no se rebajan."""
    assert nivel_isla("interinsular") == 1.0


# ------------------------------------------------------------------ jugar con los mayores

def test_anios_por_debajo():
    """Cuántos años es más joven que el más joven que admite la categoría esa temporada (no que el mayor, como
    factor_edad): dentro de la ventana, 0 o menos."""
    # Benjamín 2026-27 admite 2017 y 2018.
    assert anios_por_debajo(2017, 2026, "benjamin") == -1 and anios_por_debajo(2018, 2026, "benjamin") == 0
    assert anios_por_debajo(2019, 2026, "benjamin") == 1 and anios_por_debajo(2021, 2026, "benjamin") == 3
    assert anios_por_debajo(2015, 2026, "benjamin") == -3
    # Juvenil admite tres años (2008, 2009 y 2010): el de tercer año de ventana NO juega con los mayores,
    # aunque factor_edad lo premie (dos años más joven que el mayor).
    assert [anios_por_debajo(a, 2026, "juvenil") for a in (2008, 2009, 2010, 2011)] == [-2, -1, 0, 1]
    assert factor_edad(2010, 2026, "juvenil") == 1.25


def test_categoria_propia():
    """La categoría cuya ventana contiene su año esa temporada, con los dos bordes; fuera de todas, None."""
    esperado = {"miniprebenjamin": (2021, 2022), "prebenjamin": (2019, 2020), "benjamin": (2017, 2018),
                "alevin": (2015, 2016), "infantil": (2013, 2014), "cadete": (2011, 2012), "juvenil": (2008, 2010)}
    for cat, (viejo, joven) in esperado.items():
        assert categoria_propia(viejo, 2026) == cat and categoria_propia(joven, 2026) == cat, cat
    assert categoria_propia(2009, 2026) == "juvenil"
    assert categoria_propia(2023, 2026) is None and categoria_propia(2007, 2026) is None
    # Cada temporada todo se mueve un año.
    assert categoria_propia(2017, 2025) == "benjamin" and categoria_propia(2017, 2027) == "alevin"


def test_plus_arriba_escalones():
    """Por partido con los mayores: 2 un año por debajo, 2,5 dos y 3 tres o más (con su club con equipo de su
    edad, en una liga, isla y equipo de nivel 1)."""
    assert PLUS_ARRIBA == {1: 2.0, 2: 2.5} and PLUS_ARRIBA_LEJOS == 3.0 and SIN_EQUIPO_DE_SU_EDAD == 0.5
    # Alevín 2026-27 (2015 y 2016), 10 partidos, sin marcar.
    assert plus_arriba(fila(2026, "alevin", None, 10, 10, 0, club={"benjamin"}), 2017) == pytest.approx(20.0)
    assert plus_arriba(fila(2026, "alevin", None, 10, 10, 0, club={"benjamin"}), 2018) == pytest.approx(25.0)
    assert plus_arriba(fila(2026, "alevin", None, 10, 10, 0, club={"prebenjamin"}), 2019) == pytest.approx(30.0)
    assert plus_arriba(fila(2026, "alevin", None, 10, 10, 0, club={"prebenjamin"}), 2020) == pytest.approx(30.0)


def test_plus_arriba_niveles():
    """Con los niveles de esa fila: la liga, la isla y el equipo."""
    f = fila(2026, "alevin", "Segunda Fase A", 10, 10, 0, isla="lanzarote", pct=1.0, club={"benjamin"})
    assert plus_arriba(f, 2017) == pytest.approx(10 * 2.0 * 1.30 * 0.85 * 1.15)
    f = fila(2026, "alevin", "Primera Fase GC", 10, 10, 0, isla="grancanaria", pct=0.0, club={"benjamin"})
    assert plus_arriba(f, 2017) == pytest.approx(10 * 2.0 * 0.90)


def test_plus_arriba_la_mitad_sin_equipo_de_su_edad():
    """La mitad si su club no tiene equipo de su categoría propia esa temporada; sin categoría propia, o si la
    suya no la juega la federación (miniprebenjamín), también."""
    assert plus_arriba(fila(2026, "alevin", None, 10, 10, 0, club={"alevin", "prebenjamin"}), 2017) == pytest.approx(10.0)
    assert plus_arriba(fila(2026, "alevin", None, 10, 10, 0), 2017) == pytest.approx(10.0)
    # 2023 no cabe en ninguna categoría en 2026-27: 3 años por debajo del prebenjamín, la mitad.
    assert categoria_propia(2023, 2026) is None
    assert plus_arriba(fila(2026, "prebenjamin", None, 4, 4, 0, club={"prebenjamin"}), 2023) == pytest.approx(4 * 3.0 * 0.5)
    # De miniprebenjamín (2021) en prebenjamín: la mitad, aunque el club la tuviera apuntada.
    f = fila(2026, "prebenjamin", None, 4, 4, 0, club={"miniprebenjamin", "prebenjamin"})
    assert plus_arriba(f, 2021) == pytest.approx(4 * 2.0 * 0.5)


def test_plus_arriba_cero_dentro_de_la_ventana():
    for anio in (2015, 2016, 2010):                            # los de alevín y uno más viejo de lo que cabe
        assert plus_arriba(fila(2026, "alevin", "Segunda Fase A", 10, 10, 5, club={"benjamin"}), anio) == 0.0
    # El juvenil de tercer año de ventana no juega con los mayores.
    assert plus_arriba(fila(2026, "juvenil", None, 10, 10, 0, club={"cadete"}), 2010) == 0.0
    # Una categoría que no es del ranking, nada.
    assert plus_arriba(fila(2026, "veteranos", None, 10, 10, 0), 2020) == 0.0


def test_partidos_arriba():
    filas = [fila(2026, "benjamin", None, 12, 12, 3), fila(2026, "alevin", None, 7, 2, 0),
             fila(2025, "alevin", None, 3, 0, 0), fila(2026, "veteranos", None, 9, 9, 0)]
    # Nacido en 2017: benjamín es lo suyo; alevín 2026 (2015-2016) y alevín 2025 (2014-2015), con los mayores.
    assert partidos_arriba(filas, 2017) == 10
    # Nacido en 2016: alevín 2026 es lo suyo; alevín 2025 (2014-2015) no.
    assert partidos_arriba(filas, 2016) == 3
    assert partidos_arriba(filas, 2015) == 0 and partidos_arriba([], 2017) == 0


MEDIAS_ALEVIN = {(2026, "alevin"): 0.5}


def test_indice_suma_el_plus_de_los_mayores():
    """La comprobación a mano: nacido en 2017, 8 partidos sin marcar en alevín 2026-27 (un año por debajo), en una
    Segunda Fase B (1,15) de Gran Canaria, en un equipo sin puesto. Con benjamín en su club: 8 × 2 × 1,15 = 18,4 y
    100 × (18,4 + 6) ÷ (8 + 6) = 174; sin él, 9,2 y 109. Sin el plus (como antes) tendría 43."""
    f = fila(2026, "alevin", "Segunda Fase B", 8, 8, 0, isla="grancanaria", club={"benjamin", "alevin"})
    assert indice([f], 2017, MEDIAS_ALEVIN) == round(100 * (18.4 + 6) / 14) == 174
    f = fila(2026, "alevin", "Segunda Fase B", 8, 8, 0, isla="grancanaria", club={"alevin"})
    assert indice([f], 2017, MEDIAS_ALEVIN) == round(100 * (9.2 + 6) / 14) == 109
    assert round(100 * 6 / 14) == 43
    # Si además marca, el plus se suma a lo de sus goles, que conservan su premio por edad (dos años más joven
    # que el mayor de alevín: × 1,25): 4 goles ÷ 0,5 × 1,15 × 1,25 = 11,5.
    f = fila(2026, "alevin", "Segunda Fase B", 8, 8, 4, isla="grancanaria", club={"benjamin"})
    assert indice([f], 2017, MEDIAS_ALEVIN) == round(100 * (11.5 + 18.4 + 6) / 14) == 256
    # Dentro de su ventana, nada: solo los goles.
    assert indice([f], 2016, MEDIAS_ALEVIN) == round(100 * (4 / 0.5 * 1.15 * 1.10 + 6) / 14)


def test_el_plus_solo_de_las_filas_que_cuentan():
    """Una fila sin media (o de una categoría que no es del ranking) no suma plus, como no suma partidos."""
    f = fila(2025, "alevin", None, 8, 8, 0, club={"benjamin"})
    assert indice([f, fila(2026, "alevin", None, 10, 10, 5)], 2017, MEDIAS_ALEVIN) == \
        round(100 * (5 / 0.5 * 1.25 + 10 * 2.0 * 0.5 + 6) / 16)


# ------------------------------------------------------------------ primer año en el equipo de los mayores
# Benjamín 2026-27 admite 2017 (los mayores) y 2018 (los de primer año). Un club con dos equipos de benjamín: el A,
# de los mayores (80 de sus 100 partidos los juegan niños de 2017; 12, uno de 2018; 8, niños de año dudoso), y el
# B, de los de primer año (60 de sus 90 partidos, niños de 2018).
EQ_A = (((2017, 80), (2018, 12)), 100)
EQ_B = (((2017, 10), (2018, 60)), 90)
EN_EL_A = (EQ_A, (EQ_B,))


def test_primer_anio_constantes():
    assert PLUS_PRIMER_ANIO == 1.0 and UMBRAL_MAYORES == 0.70 and MIN_PARTIDOS_COMPOSICION == 30
    assert SIN_EQUIPOS == (((), 0), ())


def test_cuota_mayores():
    """La parte de los partidos del equipo que juegan niños de año firme mayores que el más joven que admite la
    categoría; los de año dudoso cuentan en el total, no como mayores. Con menos de 30 partidos, None."""
    assert cuota_mayores(EQ_A, 2026, "benjamin") == pytest.approx(0.80)
    assert cuota_mayores(EQ_B, 2026, "benjamin") == pytest.approx(10 / 90)
    # Uno más viejo de lo que cabe también es de los mayores.
    assert cuota_mayores((((2016, 5), (2017, 65), (2018, 30)), 100), 2026, "benjamin") == pytest.approx(0.70)
    # Los dudosos (40 partidos sin año firme) restan.
    assert cuota_mayores((((2017, 60),), 100), 2026, "benjamin") == pytest.approx(0.60)
    assert cuota_mayores((((2017, 29),), 29), 2026, "benjamin") is None
    assert cuota_mayores((((2017, 30),), 30), 2026, "benjamin") == 1.0
    assert cuota_mayores(SIN_EQUIPOS[0], 2026, "benjamin") is None
    # Juvenil 2026-27 admite 2008, 2009 y 2010: los mayores son los dos primeros.
    assert cuota_mayores((((2008, 30), (2009, 40), (2010, 30)), 100), 2026, "juvenil") == pytest.approx(0.70)


def test_cuota_de():
    assert cuota_de(EQ_A, 2018) == pytest.approx(0.12) and cuota_de(EQ_B, 2018) == pytest.approx(60 / 90)
    assert cuota_de(EQ_A, 2019) == 0.0 and cuota_de(SIN_EQUIPOS[0], 2018) == 0.0


def test_primer_anio_con_los_mayores():
    def f(equipos, cat="benjamin"):
        return fila(2026, cat, None, 12, 12, 0, equipos=equipos)
    assert primer_anio_con_los_mayores(f(EN_EL_A), 2018)
    # El de segundo año en el de los mayores está en lo suyo.
    assert not primer_anio_con_los_mayores(f(EN_EL_A), 2017)
    # El de prebenjamín en el benjamín juega con los mayores de otra categoría (plus_arriba): esto no suma.
    assert not primer_anio_con_los_mayores(f(EN_EL_A), 2019)
    # En el B, el de los de su año, no.
    assert not primer_anio_con_los_mayores(f((EQ_B, (EQ_A,))), 2018)
    # Sin otro equipo en la categoría, el club no pudo elegir: nada (no hay mitad).
    assert not primer_anio_con_los_mayores(f((EQ_A, ())), 2018)
    # Otro equipo con menos niños de su año que el suyo, o con menos de 30 partidos: tampoco.
    assert not primer_anio_con_los_mayores(f((EQ_A, ((((2017, 95), (2018, 5)), 100),))), 2018)
    assert not primer_anio_con_los_mayores(f((EQ_A, ((((2018, 29),), 29),))), 2018)
    assert primer_anio_con_los_mayores(f((EQ_A, ((((2018, 30),), 30),))), 2018)
    # El umbral: 70 % de los partidos de su equipo, de los mayores; 69 %, no.
    assert primer_anio_con_los_mayores(f(((((2017, 70), (2018, 12)), 100), (EQ_B,))), 2018)
    assert not primer_anio_con_los_mayores(f(((((2017, 69), (2018, 12)), 100), (EQ_B,))), 2018)
    # Su equipo con menos de 30 partidos entre todos sus niños: aún no se sabe de quién es.
    assert not primer_anio_con_los_mayores(f(((((2017, 25), (2018, 3)), 28), (EQ_B,))), 2018)
    # Sin composición (SIN_EQUIPOS), nada.
    assert not primer_anio_con_los_mayores(f(SIN_EQUIPOS), 2018)
    # Juvenil (2008, 2009 y 2010): solo el más joven (2010) en un equipo de los dos años mayores.
    j = ((((2008, 50), (2009, 30), (2010, 5)), 100), ((((2009, 10), (2010, 60)), 80),))
    assert primer_anio_con_los_mayores(f(j, "juvenil"), 2010)
    assert not primer_anio_con_los_mayores(f(j, "juvenil"), 2009)
    # Una categoría que no es del ranking, o que la federación no juega, nada.
    assert not primer_anio_con_los_mayores(f(EN_EL_A, "veteranos"), 2018)
    assert not primer_anio_con_los_mayores(fila(2026, "miniprebenjamin", None, 5, 5, 0, equipos=EN_EL_A), 2022)


def test_plus_primer_anio():
    """Por partido, PLUS_PRIMER_ANIO (1: como marcar lo normal), por los niveles de la fila."""
    f = fila(2026, "benjamin", "Segunda Fase C", 12, 12, 0, isla="lanzarote", pct=0.5, equipos=EN_EL_A)
    assert plus_primer_anio(f, 2018) == pytest.approx(12 * 1.0 * 1.05 * 0.85 * 1.025)
    assert plus_primer_anio(f, 2017) == 0.0
    # No se cuenta dos veces: el de prebenjamín en ese equipo suma por jugar con los mayores, no por esto.
    f = fila(2026, "benjamin", None, 12, 12, 0, club={"prebenjamin"}, equipos=EN_EL_A)
    assert plus_primer_anio(f, 2019) == 0.0 and plus_arriba(f, 2019) == pytest.approx(24.0)
    # Y el de primer año no suma por jugar con los mayores de otra categoría.
    assert plus_arriba(f, 2018) == 0.0


def test_partidos_primer_anio():
    filas = [fila(2026, "benjamin", None, 12, 12, 3, equipos=EN_EL_A),
             fila(2026, "benjamin", None, 5, 5, 0, equipos=(EQ_B, (EQ_A,))),
             fila(2025, "prebenjamin", None, 9, 9, 0), fila(2026, "veteranos", None, 4, 4, 0, equipos=EN_EL_A)]
    assert partidos_primer_anio(filas, 2018) == 12
    assert partidos_primer_anio(filas, 2017) == 0 and partidos_primer_anio([], 2018) == 0


MEDIAS_BENJAMIN = {(2026, "benjamin"): 0.25}


def test_indice_suma_el_primer_anio():
    """La cuenta a mano: nacido en 2018 (de primer año en benjamín 2026-27), 12 partidos y 3 goles en el A de su club
    (el de los mayores: EN_EL_A), en una Segunda Fase C (1,05) de Gran Canaria, a mitad de tabla (1,025); la media
    de benjamín es 0,25. Sus goles: 3 ÷ 0,25 × 1,05 × 1,025 × 1,10 (de los pequeños) = 14,2065. Con el plus:
    12 × 1 × 1,05 × 1,025 = 12,915. Índice: 100 × (14,2065 + 12,915 + 6) ÷ (12 + 6) = 184; sin el plus, 112."""
    f = fila(2026, "benjamin", "Segunda Fase C", 12, 12, 3, isla="grancanaria", pct=0.5, equipos=EN_EL_A)
    assert indice([f], 2018, MEDIAS_BENJAMIN) == round(100 * (14.2065 + 12.915 + 6) / 18) == 184
    # Con un año dudoso no suma: el año es la base de todo.
    assert indice([f], 2018, MEDIAS_BENJAMIN, dudoso=True) == round(100 * (14.2065 + 6) / 18) == 112
    # En el B, el de su edad, solo sus goles.
    g = fila(2026, "benjamin", "Segunda Fase C", 12, 12, 3, isla="grancanaria", pct=0.5, equipos=(EQ_B, (EQ_A,)))
    assert indice([g], 2018, MEDIAS_BENJAMIN) == 112
    # Una fila sin media no suma plus, como no suma partidos.
    h = fila(2025, "benjamin", None, 8, 8, 0, equipos=EN_EL_A)
    assert indice([f, h], 2018, MEDIAS_BENJAMIN) == 184
