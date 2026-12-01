"""ranking.py — El índice del ranking de los mejores de cada año de nacimiento. Puro: sin base ni red.

El ranking solo sale de las actas, que es donde cada gol y cada partido están atados a una ficha, y es un
ranking de lo medible: favorece a quien marca (defensas y porteros casi no se pueden valorar con lo que dan
las actas). Es más difícil destacar en un equipo bueno y en una liga buena que en un equipo malo y en una
liga mala, así que un gol no vale lo mismo en todas partes. Cuatro factores, cada uno en una frase:

1. El rival (por partido): un gol vale más cuanto menos encaja el rival, medido con toda su temporada en
   la categoría y con prudencia (encajados_prudente, peso_rival).
2. La liga (por grupo): la letra de la Segunda Fase y «Preferente» (nivel_fase), y la isla (nivel_isla).
   En infantil, cadete y juvenil (que entran en el ranking cuando la web los enseña, parte E2), también la
   División de Honor, la Autonómica, la Interinsular, la Fase Oro y la Fase Plata de Preferente, la Segunda
   y la Insular (y su B). Un grupo sin nivel propio (la Primera Fase, las eliminatorias, una copa) cuenta
   como la Segunda Fase en la que la federación puso a su equipo esa temporada (fase_que_cuenta): el equipo
   bueno es el que acabó en la A; en las categorías nuevas, como la liga de su equipo esa temporada.
3. El equipo (por grupo): un poco más si su equipo es de los de arriba de la tabla (nivel_equipo).
4. La edad: más si es de los pequeños de la categoría o juega en la de arriba (factor_edad).

Y no es solo marcar: un niño al que su club sube a jugar por encima de su categoría destaca, marque o no.
Cada partido jugado con los mayores (más joven que el más joven que admite la categoría esa temporada:
anios_por_debajo) suma como si hubiera marcado PLUS_ARRIBA veces lo normal, con los niveles de su fila, y la
mitad (SIN_EQUIPO_DE_SU_EDAD) si su club no tiene equipo de su categoría propia (categoria_propia) esa
temporada: lo más probable es que juegue arriba porque no hay otro equipo (plus_arriba).

El otro «jugar con los mayores» es dentro de su propia categoría: cada una admite dos años (tres en juvenil) y los
clubes con dos equipos suelen hacer uno con los de segundo año y otro con los de primero. Cada partido de un niño
de año firme (no dudoso) del año más joven de la categoría en un equipo de los mayores (al menos UMBRAL_MAYORES de
sus partidos los juegan niños de año firme mayores que él: cuota_mayores), cuando su club tenía esa temporada otro
equipo en la categoría con más niños de su año (cuota_de), suma PLUS_PRIMER_ANIO veces lo normal, con los niveles de
su fila (plus_primer_anio). Si el club no tenía otro equipo, no pudo elegir: nada. La composición de cada equipo
por años la pone el generador en la fila (Equipos).

Y se corrige a quien ha jugado muy pocos partidos, para que tres goles en un partido no lo pongan primero:

    índice = 100 × (GP + PRUDENCIA) / (PJ + PRUDENCIA)

(PRUDENCIA en esta temporada; en toda la trayectoria, PRUDENCIA_TRAYECTORIA, más grande: ahí se juntan niños con
diez partidos y con más de cien.)

PJ son los partidos jugados y GP los goles «que cuentan» de cada fila (temporada, categoría y grupo):
goles por rival / media de goles por partido de esa temporada y categoría × nivel de la fase × nivel de la
isla × nivel del equipo × premio por edad, más el plus de los partidos con los mayores (plus_arriba) y el de los
de primer año en el equipo de los mayores (plus_primer_anio, solo con un año firme), en la misma unidad: partidos
de un niño normal. Los goles por rival son la suma, partido a partido, de cada gol
por el peso de su rival, con como mucho TOPE_GOLES_PARTIDO goles de un partido (goles_por_rival): los de más en
una goleada no suman. 100 es la media de la categoría: quien marca al ritmo medio, a rivales normales,
en una liga de nivel 1, en un equipo de nivel 1 (o sin cifras) y siendo de los mayores, tiene 100. Los
PRUDENCIA partidos de más, a ritmo medio, son la corrección: con pocos partidos el índice se queda cerca de
100; con muchos, manda lo que el niño ha hecho.
"""
import re
import unicodedata
from typing import Iterable, Mapping

from nacimiento import VENTANA

# Partidos «a ritmo medio» que se suman a todos: con pocos partidos, el índice se acerca a 100. En «esta
# temporada», PRUDENCIA; en «toda su trayectoria», PRUDENCIA_TRAYECTORIA: ahí hay niños con más de 100 partidos, y
# con 6 uno de 16 salía primero por delante de ellos. Con la base del 1/12/2026 (docs/ranking.md): con 20, la
# mediana de partidos de los 10 primeros de la trayectoria pasa de 38 a 56, y en los de los años con historia
# (2011-2017) quedan 2 puestos de niños de menos de 20 partidos (el mismo, 34 goles en 16, en dos listas), frente a 6.
PRUDENCIA = 6
PRUDENCIA_TRAYECTORIA = 20
# Partidos mínimos para salir en el ranking de esta temporada y en el de toda la trayectoria. El de la trayectoria
# no sube con su prudencia: en los años sin historia (los juveniles de 2008-2010, los de 2019) casi nadie tiene 20
# partidos (la mediana de las listas es de 11 a 19) y las listas se quedarían a medias; con 20 de prudencia, uno de
# 10 partidos ya queda cerca de 100.
MIN_TEMPORADA = 3
MIN_TRAYECTORIA = 10
# Como mucho estos niños por lista.
TOPE = 100

# Como mucho estos goles de un niño en un mismo partido cuentan para el índice (goles_que_cuentan): los de más no
# suman, para que no ganen las goleadas (un 26-0 de la primera fase, con siete goles de uno). La columna «Goles»
# sigue con los de verdad, y la media de la categoría (medias_de) también. Medido con la base del 1/12/2026
# (docs/ranking.md): deja fuera el 1,5 % de los goles; de los 45 puestos de los 10 primeros de niños con la mitad o
# más de sus goles en partidos ganados por 10 o más, 11 salen de su top 10 y los demás bajan de índice (el 1.º de
# 2014 en esta temporada, de 1.342 a 987); de los 141 puestos de quienes marcan repartido, 5 (con partidos de
# cinco goles o más) salen. Con 3 salen 14 y 11; con 5, 6 y 3.
TOPE_GOLES_PARTIDO = 4
# Un gol vale la media de lo que se encaja en el grupo entre lo que encaja ese rival, entre estos dos topes:
# al rival que lo encaja todo, la mitad; al que no encaja nada, una vez y media.
RIVAL_MIN = 0.5
RIVAL_MAX = 1.5
# Lo que encaja el rival se mide con toda su temporada en la categoría, con estos partidos de más a la
# media (encajados_prudente): con uno, el rival queda casi en la media; con veinte, pesa lo que ha hecho.
PRUDENCIA_RIVAL = 4
# Con menos partidos en el grupo, el puesto de un equipo aún no dice nada (nivel_equipo).
MIN_PARTIDOS_EQUIPO = 3
# El del último de su grupo y el del primero; entre ellos, en línea recta por el puesto.
EQUIPO_MIN = 0.90
EQUIPO_MAX = 1.15
# Las ligas de Lanzarote y Fuerteventura tienen menos equipos y menos nivel que las de Gran Canaria. Es una
# apreciación fija, no una medida: los equipos de islas distintas no se cruzan en las actas.
# Las de varias islas (interinsular: la División de Honor, la Autonómica, la Interinsular de infantil, cadete y
# juvenil), explícitas: no se rebajan.
NIVEL_ISLA = {"grancanaria": 1.0, "lanzarote": 0.85, "fuerteventura": 0.85, "interinsular": 1.0}

# La composición de un equipo en una temporada y categoría por año de nacimiento: ((año, partidos), ...) de sus
# niños de año firme (un solo año posible, estimado o confirmado), en orden de año, y los partidos de todos sus
# niños (también los de año dudoso). Los partidos son apariciones en sus actas: un partido de doce niños cuenta 12.
Composicion = tuple[tuple[tuple[int, int], ...], int]
# Su equipo y los otros equipos de su club (identidad.club) con actas esa temporada en esa categoría.
Equipos = tuple[Composicion, tuple[Composicion, ...]]
SIN_EQUIPOS: Equipos = (((), 0), ())
# (temporada, categoría, fase, partidos, titular, goles, goles por rival, isla, percentil, del club, equipos): «del
# club», las categorías (en minúsculas, como en VENTANA) en las que el club del equipo de esa fila tiene algún
# equipo esa temporada; «equipos», la composición por años de su equipo y la de los otros de su club.
Fila = tuple[int, str, str | None, int, int, int, float, str | None, float | None, frozenset[str], Equipos]

# El nivel de cada grupo de la segunda fase (A el más fuerte) y el de Preferente y la Copa de Campeones,
# que juntan a los mejores equipos. Lo que no se reconoce es una liga normal: 1.
_NIVEL_LETRA = {"a": 1.30, "b": 1.15, "c": 1.05, "d": 1.00, "e": 0.95}
_NIVEL_OTRA_LETRA = 0.90
_NIVEL_PREFERENTE = 1.25
_NIVEL_CAMPEONES = 1.25
_NIVEL_NORMAL = 1.0
# Infantil, cadete y juvenil (fútbol 11, parte E): los niveles por encima de las ligas de isla (División de
# Honor, Autonómica e Interinsular, que juntan a los mejores de varias islas), la Fase Oro y la Fase Plata de
# Preferente, y por debajo de Primera, la Segunda y la Insular (y la Insular B, el escalón de debajo). Es una
# apreciación fija, como la de las islas: los grupos de niveles distintos no se cruzan.
_NIVEL_DIVISION_HONOR = 1.50
_NIVEL_AUTONOMICA = 1.45
_NIVEL_INTERINSULAR = 1.35
_NIVEL_ORO = 1.30
_NIVEL_PLATA = 1.15
_NIVEL_SEGUNDA = 0.95
_NIVEL_INSULAR = 0.90
_NIVEL_INSULAR_B = 0.85
# Por dónde empieza la fase (groups.phase, normalizada) y su nivel, por este orden.
_NIVEL_POR_PRINCIPIO = (("division de honor", _NIVEL_DIVISION_HONOR), ("autonomica", _NIVEL_AUTONOMICA),
                        ("interinsular", _NIVEL_INTERINSULAR))
_SEGUNDA_FASE = re.compile(r"^segunda fase ([a-z])\b")
_CAMPEONES = re.compile(r"^copa (de )?campeones\b")
_LETRA_FINAL = re.compile(r" ([a-e])$")

# Premio por edad, por cuántos años es más joven que el mayor que admite la categoría: 1, de los pequeños;
# 2, juega con los mayores; 3 o más, dos categorías por encima de la suya.
_PREMIO_EDAD = {1: 1.10, 2: 1.25}
_PREMIO_EDAD_LEJOS = 1.40

# Jugar con los mayores (plus_arriba): lo que cuenta cada partido, por cuántos años es más joven que el más joven
# que admite la categoría (anios_por_debajo), en «partidos de un niño normal»: 2, como marcar el doble de lo normal
# en esa categoría; 2,5 dos años; 3 tres o más. Y la mitad si su club no tiene equipo de su edad esa temporada.
PLUS_ARRIBA = {1: 2.0, 2: 2.5}
PLUS_ARRIBA_LEJOS = 3.0
SIN_EQUIPO_DE_SU_EDAD = 0.5
# Las categorías de VENTANA que no juega la federación (la liga de escuelas, nacimiento.VENTANA): ningún club
# tiene equipo federado de ellas.
_NO_FEDERADAS = frozenset({"miniprebenjamin"})

# El primer año en el equipo de los mayores de su categoría (plus_primer_anio): cada partido cuenta como marcar lo
# normal (1), claramente menos que subir de categoría (PLUS_ARRIBA, 2). Un equipo es «de los mayores» si al menos
# UMBRAL_MAYORES de sus partidos los juegan niños de año firme mayores que los de primer año (los de año dudoso
# cuentan en el total, no como mayores: el umbral no se cumple por un año mal estimado), y solo se mira con
# MIN_PARTIDOS_COMPOSICION partidos o más entre todos sus niños (unos tres partidos). Con la base del 1/12/2026: con
# el 70 %, unos 560 niños-temporada y 7.600 partidos; en las listas de 100 entran de 0 a 6 nuevos.
PLUS_PRIMER_ANIO = 1.0
UMBRAL_MAYORES = 0.70
MIN_PARTIDOS_COMPOSICION = 30


def _normalizar(texto: str) -> str:
    """Sin tildes, en minúsculas y con espacios simples."""
    s = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s).strip().lower()


def nivel_fase(fase: str | None) -> float:
    """El nivel de la liga por la fase del grupo, tal como está en groups.phase, por este orden: empieza
    por «División de Honor» 1,50, «Autonómica» 1,45, «Interinsular» 1,35; «Preferente …» 1,25 (con «Fase
    Oro» 1,30 y con «Fase Plata» 1,15); la Copa de Campeones sin letra 1,25 (con letra A-E, la de esa
    letra); «Segunda Fase A» (o «… A GC») 1,30, B 1,15, C 1,05, D 1,00, E 0,95 y otra letra 0,90; empieza
    por «Segunda» sin ser la Segunda Fase («Segunda GC», de juvenil) 0,95; «Insular B …» 0,85; «Insular …»
    0,90; lo demás («Primera GC», una copa, una fase de ascenso), y sin fase, 1."""
    if not fase:
        return _NIVEL_NORMAL
    f = _normalizar(fase)
    for principio, nivel in _NIVEL_POR_PRINCIPIO:
        if f.startswith(principio):
            return nivel
    if f.startswith("preferente"):
        if " fase oro" in f:
            return _NIVEL_ORO
        if " fase plata" in f:
            return _NIVEL_PLATA
        return _NIVEL_PREFERENTE
    if _CAMPEONES.match(f):
        letra = _LETRA_FINAL.search(f)
        return _NIVEL_LETRA[letra.group(1)] if letra else _NIVEL_CAMPEONES
    segunda = _SEGUNDA_FASE.match(f)
    if segunda:
        return _NIVEL_LETRA.get(segunda.group(1), _NIVEL_OTRA_LETRA)
    if f.startswith("segunda") and not f.startswith("segunda fase"):
        return _NIVEL_SEGUNDA
    if f.startswith("insular b"):
        return _NIVEL_INSULAR_B
    if f.startswith("insular"):
        return _NIVEL_INSULAR
    return _NIVEL_NORMAL


def factor_edad(anio: int, temporada: int, categoria: str) -> float:
    """El premio por jugar siendo más joven que el mayor que admite la categoría: 1 si es de los mayores
    (o más viejo de lo que cabe), 1,10 un año menos, 1,25 dos y 1,40 tres o más."""
    mayor, _ = VENTANA[categoria]
    e = anio - (temporada - mayor)
    if e <= 0:
        return 1.0
    return _PREMIO_EDAD.get(e, _PREMIO_EDAD_LEJOS)


def anios_por_debajo(anio: int, temporada: int, categoria: str) -> int:
    """Cuántos años es más joven que el más joven que admite `categoria` la temporada que empieza `temporada`
    (no que el mayor, como factor_edad): 1, 2, 3… juega con los mayores; 0 o menos, está en su ventana (o es
    más viejo). Categoría desconocida: KeyError."""
    _, menor = VENTANA[categoria]
    return anio - (temporada - menor)


def categoria_propia(anio: int, temporada: int) -> str | None:
    """La categoría de quien nació en `anio` la temporada que empieza `temporada`: la de VENTANA cuya ventana
    contiene su año (son contiguas y no se pisan); fuera de todas, None."""
    for categoria, (mayor, menor) in VENTANA.items():
        if temporada - mayor <= anio <= temporada - menor:
            return categoria
    return None


def plus_arriba(fila: Fila, anio: int) -> float:
    """Lo que suman al índice (a GP) los partidos de esta fila si los jugó con los mayores, marque o no:
    partidos × PLUS_ARRIBA (por anios_por_debajo; PLUS_ARRIBA_LEJOS tres o más) × nivel de la fase × nivel de la
    isla × nivel del equipo, y × SIN_EQUIPO_DE_SU_EDAD si el club de esa fila no tiene esa temporada equipo de
    su categoría propia (o no tiene categoría propia, o la suya no la juega la federación). 0.0 si no juega con
    los mayores en esa fila o la categoría no es del ranking."""
    temporada, categoria, fase, partidos, _titular, _goles, _por_rival, isla, percentil, del_club, _equipos = fila
    if categoria not in VENTANA:
        return 0.0
    debajo = anios_por_debajo(anio, temporada, categoria)
    if debajo < 1:
        return 0.0
    propia = categoria_propia(anio, temporada)
    elegido = propia is not None and propia not in _NO_FEDERADAS and propia in del_club
    return (partidos * PLUS_ARRIBA.get(debajo, PLUS_ARRIBA_LEJOS) * nivel_fase(fase) * nivel_isla(isla)
            * nivel_equipo(percentil) * (1.0 if elegido else SIN_EQUIPO_DE_SU_EDAD))


def partidos_arriba(filas: Iterable[Fila], anio: int) -> int:
    """Los partidos jugados con los mayores (anios_por_debajo de 1 o más) de quien nació en `anio`, en estas
    filas: las que cuentan para indice (el que llama las elige); una de categoría que no es del ranking, no."""
    return sum(f[3] for f in filas if f[1] in VENTANA and anios_por_debajo(anio, f[0], f[1]) >= 1)


def cuota_mayores(comp: Composicion, temporada: int, categoria: str) -> float | None:
    """La parte de los partidos de un equipo (`comp`) que juegan niños de año firme mayores que el más joven que
    admite `categoria` esa temporada (en juvenil, los de los dos años mayores; uno más viejo de lo que cabe, también):
    sus partidos entre los de todos sus niños, también los de año dudoso. None con menos de
    MIN_PARTIDOS_COMPOSICION partidos entre todos: aún no se sabe de quién es el equipo."""
    anios, total = comp
    if total < MIN_PARTIDOS_COMPOSICION:
        return None
    _, menor = VENTANA[categoria]
    return sum(n for a, n in anios if a < temporada - menor) / total


def cuota_de(comp: Composicion, anio: int) -> float:
    """La parte de los partidos de un equipo que juegan niños de año firme nacidos en `anio`; sin partidos, 0."""
    anios, total = comp
    return sum(n for a, n in anios if a == anio) / total if total else 0.0


def primer_anio_con_los_mayores(fila: Fila, anio: int) -> bool:
    """¿Juega quien nació en `anio` esta fila de primer año en el equipo de los mayores de su categoría, elegido por
    su club? Es del año más joven que admite la categoría (anios_por_debajo 0: el de más abajo juega con los
    mayores de otra categoría y suma por plus_arriba, no por esto); su equipo es de los mayores (cuota_mayores de
    UMBRAL_MAYORES o más); y su club tenía esa temporada otro equipo en la categoría, con MIN_PARTIDOS_COMPOSICION
    partidos o más, con más niños de su año que el suyo (cuota_de). Sin otro equipo, el club no pudo elegir: no.
    El año tiene que ser firme: eso lo mira quien llama (indice, con dudoso)."""
    temporada, categoria, *_, (suyo, otros) = fila
    if categoria not in VENTANA or categoria in _NO_FEDERADAS:
        return False
    if anios_por_debajo(anio, temporada, categoria) != 0:
        return False
    cuota = cuota_mayores(suyo, temporada, categoria)
    if cuota is None or cuota < UMBRAL_MAYORES:
        return False
    mia = cuota_de(suyo, anio)
    return any(otro[1] >= MIN_PARTIDOS_COMPOSICION and cuota_de(otro, anio) > mia for otro in otros)


def plus_primer_anio(fila: Fila, anio: int) -> float:
    """Lo que suman al índice (a GP) los partidos de esta fila si los jugó de primer año en el equipo de los
    mayores de su categoría (primer_anio_con_los_mayores), marque o no: partidos × PLUS_PRIMER_ANIO × nivel de la
    fase × nivel de la isla × nivel del equipo. 0.0 si no."""
    if not primer_anio_con_los_mayores(fila, anio):
        return 0.0
    _t, _c, fase, partidos, _titular, _goles, _por_rival, isla, percentil, *_ = fila
    return partidos * PLUS_PRIMER_ANIO * nivel_fase(fase) * nivel_isla(isla) * nivel_equipo(percentil)


def partidos_primer_anio(filas: Iterable[Fila], anio: int) -> int:
    """Los partidos jugados de primer año en el equipo de los mayores de su categoría (primer_anio_con_los_mayores)
    de quien nació en `anio`, en estas filas (las que cuentan para indice: el que llama las elige, y no las pide
    para un año dudoso)."""
    return sum(f[3] for f in filas if primer_anio_con_los_mayores(f, anio))


def tiene_nivel(fase: str | None) -> bool:
    """¿Tiene la fase un nivel propio en nivel_fase: una Segunda Fase con letra (aunque valga 1, como la D),
    «Preferente …», la Copa de Campeones o uno de los niveles de infantil, cadete y juvenil (División de
    Honor, Autonómica, Interinsular, Segunda, Insular)? La Primera Fase («Primera GC» también: vale 1), las
    eliminatorias, las copas y las ligas de isla, no."""
    if not fase:
        return False
    f = _normalizar(fase)
    return (f.startswith(("preferente", "insular") + tuple(p for p, _ in _NIVEL_POR_PRINCIPIO))
            or (f.startswith("segunda") and not f.startswith("segunda fase"))
            or bool(_CAMPEONES.match(f)) or bool(_SEGUNDA_FASE.match(f)))


def letra_segunda_fase(fase: str | None) -> str | None:
    """La letra («A», «B»…) de una fase «Segunda Fase X» (o «… X GC»); None si no lo es."""
    m = _SEGUNDA_FASE.match(_normalizar(fase)) if fase else None
    return m.group(1).upper() if m else None


def fase_que_cuenta(fase: str | None, mejor: str | None, *, por_liga: bool = False) -> str | None:
    """La fase con la que se mide el nivel de una fila: la suya si tiene nivel propio (tiene_nivel); si no,
    «Segunda Fase <mejor>», la mejor letra de Segunda Fase de su equipo esa temporada (la que le puso la
    federación), si la tiene; y si tampoco, la suya. Los goles de la Primera Fase o de las eliminatorias de
    un equipo que acabó en la A valen como de la A. En infantil, cadete y juvenil `mejor` es una fase entera
    (más de un carácter: la de la mejor liga de su equipo esa temporada, generate_js._rival_y_puesto), y se
    usa tal cual: la «Copa Insular Lanzarote» de un equipo de la Insular cuenta como «Insular Lanzarote».
    En ellas (por_liga: las que cuentan con su liga, generate_js._cuenta_su_liga) la Copa de Campeones es una
    copa más, no la de los mejores equipos de una sola liga como en benjamín: cuenta con la mejor liga de su
    equipo y, sin ella (una liga sin nivel propio, como la Primera), sin nivel (None: 1), como las demás
    copas; nunca con su 1,25 fijo, que valdría más que la liga del equipo."""
    if por_liga and fase and _CAMPEONES.match(_normalizar(fase)):
        return mejor
    if tiene_nivel(fase) or not mejor:
        return fase
    if len(mejor) > 1:
        return mejor
    return f"Segunda Fase {mejor}"


def encajados_prudente(en_contra: int, partidos: int, media: float | None) -> float | None:
    """Lo que encaja un equipo por partido en su temporada, con PRUDENCIA_RIVAL partidos de más a la `media`
    (lo que encaja un equipo por partido de media en esa temporada y categoría): (en contra + PRUDENCIA_RIVAL
    × media) / (partidos + PRUDENCIA_RIVAL). Sin partidos, la media; sin media (None o no positiva), None."""
    if media is None or media <= 0:
        return None
    return (en_contra + PRUDENCIA_RIVAL * media) / (partidos + PRUDENCIA_RIVAL)


def peso_rival(encajados: float | None, media: float | None) -> float:
    """Lo que vale un gol marcado a un rival que encaja `encajados` goles por partido en un grupo donde se
    encajan `media` de media: media / encajados, entre RIVAL_MIN y RIVAL_MAX. Sin datos (None, o una media
    que no es positiva), 1; a un rival que no ha encajado ninguno, RIVAL_MAX."""
    if encajados is None or media is None or media <= 0:
        return 1.0
    if encajados <= 0:
        return RIVAL_MAX
    return min(RIVAL_MAX, max(RIVAL_MIN, media / encajados))


def goles_que_cuentan(goles: int | None) -> int:
    """Los goles de un niño en un partido que cuentan para el índice: como mucho TOPE_GOLES_PARTIDO. Sin goles
    (None o 0), 0."""
    return min(goles or 0, TOPE_GOLES_PARTIDO)


def goles_por_rival(apariciones: Iterable[tuple[int | None, float]]) -> float:
    """Los goles por rival de una fila: la suma, aparición a aparición, de los goles que cuentan
    (goles_que_cuentan) por el peso de su rival en ese partido (peso_rival). `apariciones`: (goles, peso). Es lo
    que suma la consulta grande del generador (generate_js._datos_fichas, con MIN(goles, TOPE_GOLES_PARTIDO))."""
    return sum(goles_que_cuentan(g) * peso for g, peso in apariciones)


def nivel_equipo(percentil: float | None) -> float:
    """El nivel del equipo por su puesto en el grupo: `percentil` es 1 el primero y 0 el último (por puntos
    por partido), y el nivel va en línea recta de EQUIPO_MIN a EQUIPO_MAX (un percentil fuera de [0, 1] se
    recorta). None (sin datos, una copa, menos de MIN_PARTIDOS_EQUIPO partidos): 1."""
    if percentil is None:
        return 1.0
    p = min(1.0, max(0.0, percentil))
    return EQUIPO_MIN + (EQUIPO_MAX - EQUIPO_MIN) * p


def nivel_isla(isla: str | None) -> float:
    """El nivel de la isla del grupo (groups.island), de NIVEL_ISLA; una desconocida o None, 1."""
    return NIVEL_ISLA.get(isla, 1.0) if isla else 1.0


def indice(filas: Iterable[Fila], anio: int, medias: Mapping[tuple[int, str], float], *,
           dudoso: bool = False, prudencia: float = PRUDENCIA) -> int:
    """round(100 × (GP + prudencia) / (PJ + prudencia)) de un niño nacido en `anio` (`prudencia`: PRUDENCIA en
    esta temporada, PRUDENCIA_TRAYECTORIA en toda su trayectoria; la elige quien llama): GP, sus goles que cuentan
    más el plus de sus partidos con los mayores (plus_arriba) y, si su año no es dudoso (`dudoso`: la ficha tiene
    más de un año posible y `anio` es uno de ellos), el de sus partidos de primer año en el equipo de los mayores
    de su categoría (plus_primer_anio). Una fila de categoría que no está en VENTANA o cuya (temporada, categoría)
    no tiene media (o la tiene a 0) no cuenta: ni sus partidos, ni sus goles, ni su plus. Sin ninguna fila que
    cuente, 0."""
    pj, gp, cuenta = 0, 0.0, False
    for fila in filas:
        temporada, categoria, fase, partidos, _titular, _goles, por_rival, isla, percentil, *_ = fila
        media = medias.get((temporada, categoria))
        if categoria not in VENTANA or not media:
            continue
        cuenta = True
        pj += partidos
        gp += (por_rival / media * nivel_fase(fase) * nivel_isla(isla) * nivel_equipo(percentil)
               * factor_edad(anio, temporada, categoria))
        gp += plus_arriba(fila, anio)
        if not dudoso:
            gp += plus_primer_anio(fila, anio)
    if not cuenta:
        return 0
    return round(100 * (gp + prudencia) / (pj + prudencia))


def medias_de(filas_de_todos: Iterable[Fila]) -> dict[tuple[int, str], float]:
    """Goles por partido de cada (temporada, categoría): la suma de goles (los de verdad, sin ponderar por
    el rival) entre la suma de partidos de todas las filas. Una (temporada, categoría) sin ningún partido no
    tiene media (no sale)."""
    partidos, goles = {}, {}
    for temporada, categoria, _fase, pj, _titular, g, *_ in filas_de_todos:
        clave = (temporada, categoria)
        partidos[clave] = partidos.get(clave, 0) + pj
        goles[clave] = goles.get(clave, 0) + g
    return {clave: goles[clave] / pj for clave, pj in partidos.items() if pj}
