/* Modelo normalizado de la web.
 *
 * Puro e importable en Node sin DOM: recibe los datos por parámetro y nunca
 * lee los globales data-* (BENJAMIN, HISTORY…) ni globalThis/window.
 *
 *   Row    { pos, team, pts, pj, g, e, p, gf, gc, dg, retired }
 *   Match  { season, groupId, roundKey, dateISO, time, venue, home, away,
 *            hs, as, advancer, shootout }
 *   Round  { key, label, n, dateFrom, dateTo, matches: Match[] }
 *   Group  { season, id, cat, name, fullName, phase, island, url, standingsKind,
 *            reordered, kind, compKey, label, standings: Row[], rounds: Round[], currentRound }
 *   Season { name, current, groups: Group[] }     Cups { season, groups: Group[] }
 *
 * El estado de un partido depende del día: no se guarda en Match, se pide a
 * matchState(match, todayISO).
 */
import {
  isCupGroup, isRoundRobinCup, knockoutRoundLabel, sortJornadaKeys, jornadaNumber,
  normalizeTeamName,
} from './state.js';
import { fixtureISO } from './links.js';

const ROW_LENGTHS = [5, 6, 8, 9];
const SEASON_RE = /^\d{4}-\d{4}$/;
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

const textOrNull = v => (v == null || String(v).trim() === '' ? null : String(v).trim());
const numberOrNull = v => (typeof v === 'number' && Number.isFinite(v) ? v : null);
const sideOrNull = v => (v === 'home' || v === 'away' ? v : null);
const shootoutOf = v => (typeof v === 'string' && /^\d+-\d+$/.test(v) ? v : null);

/* Las rondas de copa llevan la fecha en la clave («06-06-2026 ( Final )»)
 * aunque la fila venga sin fecha (Copa de Campeones 2025-26 y 2023-24). */
function dateInKey(key) {
  const m = String(key ?? '').match(/\d{2}-\d{2}-\d{4}/);
  return m ? m[0] : '';
}

/* fixtureISO con la temporada explícita, salvo en julio: una fecha de julio sin
 * año es del año final de la temporada (los torneos de verano), no del primero
 * como en fixtureISO, que sigue con su regla porque la usan otras partes de la app. */
function seasonISO(value, season) {
  const iso = fixtureISO(value, season);
  const noYear = /^\d{1,2}[/-]\d{1,2}$/.test(String(value ?? '').trim());
  if (iso && noYear && iso.slice(5, 7) === '07') return `${season.slice(5)}${iso.slice(4)}`;
  return iso;
}

/* Fecha del partido: la de la fila y, si no trae, la de la clave de ronda. Si
 * la clave trae la fecha completa y la fila solo el día y el mes (DD/MM) de ese
 * mismo día, manda el año de la clave: una final del 14-08-2027 en la
 * temporada 2026-2027 no cae en 2026. */
function rowDateISO(date, roundKey, season) {
  const own = seasonISO(date, season);
  const fromKey = seasonISO(dateInKey(roundKey), season);
  const dayMonth = /^\d{1,2}\/\d{1,2}$/.test(String(date ?? '').trim());
  if (own && fromKey && dayMonth && own.slice(5) === fromKey.slice(5)) return fromKey;
  return own ?? fromKey;
}

function checkSeason(season, fn) {
  // fixtureISO toma PORTAL.season por defecto: sin temporada explícita, el
  // año saldría de config.js, que cambia al activar la temporada siguiente.
  if (!SEASON_RE.test(String(season))) throw new TypeError(`${fn}: temporada no válida (${season})`);
}

/* Fila por posición, el formato único de los datos:
 *   [fecha, local, visitante, gl, gv, pen, hora, campo, tanda?]
 * Acepta 5 (temporadas antiguas), 6 (cuadros antiguos), 8 (HISTORY y
 * temporadas pasadas) y 9 columnas (cuadros de la Maspalomas). La fila en
 * línea de 7 columnas tiene otro orden: se lee con inlineRowToMatch. */
export function rowToMatch(row, { season, groupId, roundKey } = {}) {
  if (!Array.isArray(row) || !ROW_LENGTHS.includes(row.length)) {
    throw new RangeError(`rowToMatch: fila de ${Array.isArray(row) ? row.length : typeof row} columnas; se aceptan 5, 6, 8 y 9`);
  }
  checkSeason(season, 'rowToMatch');
  const [date, home, away, hs, as, pen, time, venue, shootout] = row;
  return {
    season,
    groupId,
    roundKey,
    dateISO: rowDateISO(date, roundKey, season),
    time: textOrNull(time),
    venue: textOrNull(venue),
    home,
    away,
    hs: numberOrNull(hs),
    as: numberOrNull(as),
    advancer: sideOrNull(pen),
    shootout: shootoutOf(shootout),
  };
}

/* Fila en línea de la fase de grupos de la Maspalomas (y de las `matches`
 * de la jornada en curso): [día, hora, local, visitante, gl, gv, campo]. */
export function inlineRowToMatch(row, { season, groupId, roundKey } = {}) {
  if (!Array.isArray(row) || row.length !== 7) {
    throw new RangeError(`inlineRowToMatch: fila de ${Array.isArray(row) ? row.length : typeof row} columnas; se esperan 7`);
  }
  const [date, time, home, away, hs, as, venue] = row;
  return rowToMatch([date, home, away, hs, as, null, time, venue], { season, groupId, roundKey });
}

/* El único detector de copa: copa por el código (PCC/BC/MCP/MCB) o por la fase («copa», «campeon» o
 * «maspalomas»), cuadro por el código (…KO) o porque todas las rondas son «Ronda N», y la regla del
 * embudo (isRoundRobinCup) sobre las rondas ya ordenadas. */
export function groupKind(raw, rounds = []) {
  const id = String((raw && raw.id) || '').toUpperCase();
  const keys = rounds.map(r => r.key);
  const cup = isCupGroup(raw) || id.endsWith('KO')
    || (keys.length > 0 && keys.every(k => /ronda/i.test(k)));
  if (!cup) return 'league';
  // Una copa sin partidos pero con su clasificación ya jugada (la Copa Fuerteventura y la copa
  // prebenjamín de Gran Canaria de las temporadas archivadas, que se juegan como liga y de las que la
  // federación no publicó las actas): la liguilla, con la tabla oficial, que es lo único que hay. Como
  // cuadro saldría vacío. Con la tabla a cero (una copa que no ha empezado), el cuadro de siempre.
  if (!rounds.length && (raw.standings || []).some(r => Array.isArray(r) && numberOrNull(r[3]) > 0)) return 'cup-league';
  const jornadas = Object.fromEntries(rounds.map(r => [r.key, r.matches]));
  return isRoundRobinCup(jornadas) ? 'cup-league' : 'cup-bracket';
}

/* Estado de un partido. dateISO ya salió de seasonISO con la
 * temporada del grupo. «sin fecha» y «sin resultado» nunca son «pendiente». */
export function matchState(match, todayISO) {
  if (!ISO_DATE_RE.test(String(todayISO))) throw new TypeError(`matchState: hoy debe ser AAAA-MM-DD (${todayISO})`);
  if (match.hs != null && match.as != null) return 'jugado';
  if (!match.dateISO) return 'sin fecha';
  return match.dateISO >= todayISO ? 'pendiente' : 'sin resultado';
}

/* Quién pasó por penaltis una eliminatoria jugada y empatada: el nombre del equipo, o null. Una sola
 * condición para todas las pantallas; cada una lo escribe a su manera (el nombre completo o teamShort,
 * con la tanda o sin ella). */
export function penaltyWinner(match) {
  if (match.hs == null || match.as == null || match.hs !== match.as) return null;
  return match.advancer === 'home' ? match.home : match.advancer === 'away' ? match.away : null;
}

/* 'Jornada N' si la clave es numérica ('5', 'Jornada 5'); si no, la clave sin
 * la fecha ni los paréntesis ('14-06-2024 ( Ronda 1 )' → 'Ronda 1'). */
function roundLabel(key) {
  const n = jornadaNumber(key);
  if (n !== null) return `Jornada ${n}`;
  const bare = String(key).replace(/\d{2}-\d{2}-\d{4}/, '').replace(/[()]/g, ' ').replace(/\s+/g, ' ').trim();
  return bare || String(key);
}

/* De dónde salen las jornadas de un grupo:
 * - temporada actual: HISTORY[id], nunca las `matches` en línea, que solo
 *   traen la jornada en curso;
 * - temporadas pasadas y cuadros de la Maspalomas: `jornadas`;
 * - fase de grupos de la Maspalomas: `matches` en línea, en una sola ronda. */
function roundSource(raw, current, history) {
  if (current) return { jornadas: (history && history[raw.id]) || {}, inline: false };
  if (raw.jornadas && typeof raw.jornadas === 'object') return { jornadas: raw.jornadas, inline: false };
  if (Array.isArray(raw.matches) && raw.matches.length) {
    return { jornadas: { [textOrNull(raw.jornada) || 'Fase de Grupos']: raw.matches }, inline: true };
  }
  return { jornadas: {}, inline: false };
}

/* La ronda que la fuente marca como en curso (`jornada` en la temporada
 * actual y en los torneos, `current_jornada` en las pasadas), si existe. */
function currentRoundKey(raw, rounds) {
  const cur = textOrNull(raw.jornada ?? raw.current_jornada);
  if (!cur) return null;
  const exact = rounds.find(r => r.key === cur);
  if (exact) return exact.key;
  const n = jornadaNumber(cur);
  const byNumber = n === null ? null : rounds.find(r => r.n === n);
  return byNumber ? byNumber.key : null;
}

/* [pos, equipo, pts, J, G, E, P, GF, GC, DF] → Row. */
function standingRow(r) {
  return {
    pos: numberOrNull(r[0]),
    team: r[1],
    pts: numberOrNull(r[2]),
    pj: numberOrNull(r[3]),
    g: numberOrNull(r[4]),
    e: numberOrNull(r[5]),
    p: numberOrNull(r[6]),
    gf: numberOrNull(r[7]),
    gc: numberOrNull(r[8]),
    dg: numberOrNull(r[9]),
    retired: false,
  };
}

export function buildGroup(raw, { season, cat, current = false, history = null } = {}) {
  checkSeason(season, 'buildGroup');
  const { jornadas, inline } = roundSource(raw, current, history);
  const toMatch = inline ? inlineRowToMatch : rowToMatch;
  const rounds = sortJornadaKeys(Object.keys(jornadas)).map(key => ({
    key,
    label: null,
    n: jornadaNumber(key),
    dateFrom: null,
    dateTo: null,
    matches: (jornadas[key] || []).map(row => toMatch(row, { season, groupId: raw.id, roundKey: key })),
  }));
  const kind = groupKind(raw, rounds);
  // Una semifinal que se juega aparte («Semifinal Liga Primera Lanzarote», LZ1S) no acaba en la final:
  // su última ronda son las semifinales, una antes de la que daría la posición.
  const tail = /^semifinal/.test(foldText(raw.phase)) ? 1 : 0;
  rounds.forEach((round, idx) => {
    round.label = kind === 'cup-bracket' ? knockoutRoundLabel(round.key, idx, rounds.length + tail) : roundLabel(round.key);
    const dates = round.matches.map(m => m.dateISO).filter(Boolean).sort();
    round.dateFrom = dates.length ? dates[0] : null;
    round.dateTo = dates.length ? dates[dates.length - 1] : null;
  });
  // Quién pasó: solo en los cuadros, y solo lo que dice la fuente: el marcador o, en un empate, la
  // columna pen (rowToMatch la deja en advancer). Un empate sin ella se queda sin nadie: lo dice el
  // propio cuadro, «según el cuadro» (bracket y Copa), y ni Partido ni la nota de un partido hablan
  // de unos penaltis que la fuente no da. No se deduce de las rondas siguientes: un empate pasaría por
  // penaltis sin que la fuente lo diga.
  for (const round of rounds) {
    for (const m of round.matches) {
      m.advancer = kind !== 'cup-bracket' || m.hs == null || m.as == null ? null
        : m.hs > m.as ? 'home' : m.as > m.hs ? 'away' : m.advancer;
    }
  }
  const group = {
    season,
    id: raw.id,
    cat,
    name: raw.name ?? null,
    fullName: raw.fullName ?? null,
    phase: raw.phase ?? null,
    island: raw.island ?? null,
    url: textOrNull(raw.url),
    standingsKind: raw.standingsKind ?? null,
    // La web la ha ordenado por puntos (points_order de scripts/generate_js.py): la federación la publica
    // en otro orden (por puntos por partido). Solo en la temporada en curso; true o false.
    reordered: raw.reordered === true,
    kind,
    compKey: competitionKey({ ...raw, cat }, season).key,
    label: groupLabel({ ...raw, cat, season }),
    standings: (raw.standings || []).map(standingRow),
    rounds,
    currentRound: currentRoundKey(raw, rounds),
    // La clasificación detallada de la federación, {equipo: [Jc, Gc, Ec, Pc, Jf, Gf, Ef, Pf, sanción]}, y
    // qué significa cada puesto de la tabla, [[desde, hasta, tipo, texto]] (app de futbolaspalmas).
    official: raw.detail && typeof raw.detail === 'object' && !Array.isArray(raw.detail) ? raw.detail : null,
    zones: Array.isArray(raw.zones) ? raw.zones : null,
  };
  const retired = retiredTeams(group);
  group.standings.forEach(row => { row.retired = retired.has(row.team); });
  return group;
}

/* Temporada de la FIFLP (ligas y copas de las seis categorías). `history` (HISTORY) solo alimenta la
 * temporada actual: los códigos se repiten entre temporadas (BCA1 existe en 2024-25 y en 2025-26), pero nunca
 * entre las categorías de una temporada (los de alevín llevan el prefijo AL; los de infantil, cadete y juvenil,
 * INF, CAD y JUV: scripts/convenio.py), así que una sola tabla de jornadas sirve para todas. Cada categoría
 * perezosa (LAZY_CATS), con la forma de benjamín: una lista de grupos por su clave. */
export function buildSeason({ name, current = false, benjamin = [], prebenjamin = [], history = null, ...lazy } = {}) {
  const opts = cat => ({ season: name, cat, current: !!current, history: current ? history : null });
  return {
    name,
    current: !!current,
    groups: [
      ...(benjamin || []).map(raw => buildGroup(raw, opts('benjamin'))),
      ...(prebenjamin || []).map(raw => buildGroup(raw, opts('prebenjamin'))),
      ...LAZY_CATS.flatMap(cat => (lazy[cat] || []).map(raw => buildGroup(raw, opts(cat)))),
    ],
  };
}

/* Torneos (Maspalomas): capa aparte del Season memorizado. Nunca toman
 * HISTORY: la fase de grupos va en línea y los cuadros en `jornadas`. */
export function buildCups({ season, benjamin = [], prebenjamin = [], ...lazy } = {}) {
  const opts = cat => ({ season, cat, current: false, history: null });
  return {
    season,
    groups: [
      ...(benjamin || []).map(raw => buildGroup(raw, opts('benjamin'))),
      ...(prebenjamin || []).map(raw => buildGroup(raw, opts('prebenjamin'))),
      ...LAZY_CATS.flatMap(cat => (lazy[cat] || []).map(raw => buildGroup(raw, opts(cat)))),
    ],
  };
}

/* ── Competición y etiqueta de grupo ──────────────────────────────────────
 *
 * competitionKey(raw, season) → { cat, island, division, phase, cup, key, label }
 *   division: 'preferente' | 'primera' | 'unica' | null, y en infantil, cadete y juvenil también
 *             'division-de-honor' | 'autonomica' | 'interinsular' | 'territorial' | 'segunda' |
 *             'insular-b' | 'insular'
 *   phase:    'primera-fase' | 'segunda-fase' | 'segunda-a'…'segunda-z' |
 *             'fase-1' | 'fase-2' | 'superliga' | 'oro' | 'plata' | 'bronce' | null,
 *             y con subgrupo ('fase-2-c')
 *   cup:      'campeones' | 'eliminatorias' | 'insular' | 'final' | 'torneo' | 'maspalomas' |
 *             'ascenso' | null
 *   key:      clave de la competición para #/ligas?f= (única en su temporada
 *             y categoría; sin categoría ni temporada, que van en c y s)
 *   label:    nombre legible de la competición, sin categoría ni grupo
 * Una fase que no está en la tabla sale sin clasificar (division null), con
 * una clave 'otra-…' (tras la isla, fuera de Gran Canaria) y la fase de la
 * fuente como nombre: una fase nueva no rompe la interfaz, pero ninguna prueba
 * la detecta, porque phases.json está congelada. Además, myteam.js le da nivel
 * 1, el de la Primera Fase: una «Tercera Fase» nunca provocaría un cambio de
 * fase. Por eso docs/temporada-nueva.md pide comprobar a mano, tras activar
 * una temporada, que ninguna fase cae en 'otra-…'. */

// «interinsular»: las competiciones de varias islas de infantil, cadete y juvenil (División de Honor,
// Autonómica, Interinsular, Territorial y las de Lanzarote-Fuerteventura: scripts/convenio.py). Su nombre ya
// lo dice: islandSuffix no le añade «de Interinsular».
const ISLAND_NAMES = { grancanaria: 'Gran Canaria', lanzarote: 'Lanzarote', fuerteventura: 'Fuerteventura', interinsular: 'Interinsular' };
// Las categorías de la app en su orden y sus nombres, una sola vez: el de títulos y etiquetas
// («Benjamín»), el de dentro de una frase («benjamín») y el corto de «Vistos hace poco» («benj.»). Los
// usan el modelo y las pantallas. Alevín (solo Gran Canaria, fútbol 7) va detrás de las dos de siempre, e
// infantil, cadete y juvenil (parte E), detrás de alevín, de menor a mayor: así no cambia ningún orden ni
// ningún respaldo de las de antes.
export const CATEGORIES = ['benjamin', 'prebenjamin', 'alevin', 'infantil', 'cadete', 'juvenil'];
export const CAT_NAMES = { benjamin: 'Benjamín', prebenjamin: 'Prebenjamín', alevin: 'Alevín', infantil: 'Infantil', cadete: 'Cadete', juvenil: 'Juvenil' };
export const CAT_WORDS = { benjamin: 'benjamín', prebenjamin: 'prebenjamín', alevin: 'alevín', infantil: 'infantil', cadete: 'cadete', juvenil: 'juvenil' };
export const CAT_SHORT = { benjamin: 'benj.', prebenjamin: 'preb.', alevin: 'alev.', infantil: 'inf.', cadete: 'cad.', juvenil: 'juv.' };
// Las categorías perezosas: cada una en su fichero (data-<cat>.js en la temporada en curso,
// data-season-<S>-<cat>.js en las pasadas; generate_js.LAZY), que la web pide cuando hace falta y nunca va
// en la carga inicial.
export const LAZY_CATS = ['alevin', 'infantil', 'cadete', 'juvenil'];
// Los niveles de infantil, cadete y juvenil (scripts/convenio.py, NIVELES) con su nombre, para la tabla.
const LEVEL_NAMES = {
  'division de honor': 'División de Honor', autonomica: 'Autonómica', interinsular: 'Interinsular',
  territorial: 'Territorial', preferente: 'Preferente', primera: 'Primera', segunda: 'Segunda',
  'insular b': 'Insular B', insular: 'Insular',
};
const STAGE_NAMES = { 1: 'Fase 1', 2: 'Fase 2', oro: 'Fase Oro', plata: 'Fase Plata', bronce: 'Fase Bronce' };
const STAGE_KEYS = { 1: 'fase-1', 2: 'fase-2', oro: 'oro', plata: 'plata', bronce: 'bronce' };
const COPA_KINDS = { cabildo: 'Cabildo', delegacion: 'Delegación' };
const upperFirst = s => s.charAt(0).toUpperCase() + s.slice(1);
const foldText = s => String(s ?? '').normalize('NFD').replace(/\p{M}/gu, '')
  .toLowerCase().replace(/\s+/g, ' ').trim();
const slugOf = s => foldText(s).replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
const seasonEndYear = season => (/^\d{4}-(\d{4})$/.exec(String(season)) || [])[1] || '';

/* Tabla de equivalencias. Cubre las fases reales de la base: las de 2021-22 a
 * 2025-26 (56 combinaciones de temporada, categoría y fase, en phases.json), las
 * de las temporadas archivadas de 2017-18 a 2020-21 (phases-archivo.json) y la
 * Maspalomas Cup. Se lee sobre la fase sin tildes y en
 * minúsculas, y manda la primera regla que casa. Cada regla da los ejes que
 * no son los de por defecto (division 'unica', phase null, cup null) y:
 *   name:   nombre legible, sin categoría ni isla ('' = la liga de la isla);
 *   cupKey: parte de copa de la clave;
 *   group:  sustituye al nombre del grupo en la etiqueta ('' lo omite). */
const PHASE_TABLE = [
  // «Maspalomas Cup» (fase de grupos y cuadros) → «Maspalomas Cup 2026»
  [/maspalomas/, (m, raw, season) => ({
    cup: 'maspalomas', cupKey: 'maspalomas', name: `Maspalomas Cup ${seasonEndYear(season)}`.trim(),
  })],
  // «Copa de Campeones» (2023-24 y 2025-26) y «Copa Campeones Benjamin A…E»
  // (2024-25), también la de alevín: una sola competición; en 2024-25 la letra
  // es la fase del grupo.
  [/^copa (?:de )?campeones(?: (?:(?:pre)?benjamin|alevin))?(?: ([a-e]))?$/, m => ({
    cup: 'campeones', cupKey: 'copa-campeones', name: 'Copa de Campeones',
    ...(m[1] ? { group: `Fase ${m[1].toUpperCase()}` } : {}),
  })],
  // Finales y semifinales de la federación que se juegan aparte de su liga o su copa («Final Liga
  // Primera Lanzarote», «Semifinal Copa Cabildo Primera Lanzarote»): cada una, su competición.
  [/^(?:semi)?final\b/, (m, raw) => ({ cup: 'final', cupKey: `final-${slugOf(raw.phase)}`, name: String(raw.phase).trim() })],
  // Torneos de cierre y de clausura de temporada («Torneo Cierre Prebenjamín», «Clausura Benjamín»).
  [/^(?:torneo|clausura)\b/, (m, raw) => ({ cup: 'torneo', cupKey: `torneo-${slugOf(raw.phase)}`, name: String(raw.phase).trim() })],
  // Las eliminatorias con apellido de infantil, cadete y juvenil (scripts/convenio.py): «Eliminatorias de
  // Ascenso a Interinsular Lanzarote», «Eliminatorias Copa Insular GC» y las de una liga («Eliminatorias
  // Preferente GC», sus grupos …EL). Cada una, su competición: en una temporada puede haber dos.
  [/^eliminatorias (.+)$/, (m, raw) => ({
    cup: 'eliminatorias', cupKey: `eliminatorias-${slugOf(m[1])}`, name: String(raw.phase).trim(),
  })],
  // «Eliminatorias» de benjamín (EL1…), prebenjamín (PEL1…) y alevín (ALEL1…), las que reparten los
  // puestos de la fase siguiente: una copa, como isCupGroup.
  [/^eliminatorias\b/, () => ({ cup: 'eliminatorias', cupKey: 'eliminatorias', name: 'Eliminatorias' })],
  // «Copa Cabildo Preferente Lanzarote» y «Copa Cabildo Primera Lanzarote» (2023-24)
  [/^copa cabildo (preferente|primera)\b/, m => ({
    cup: 'insular', cupKey: 'copa-cabildo', division: m[1], name: `Copa Cabildo ${upperFirst(m[1])}`,
  })],
  // Las copas con nivel de infantil, cadete y juvenil: «Copa Insular GC», «Copa Cabildo Insular B
  // Lanzarote», «Copa Preferente Lanzarote», «Copa Territorial»… Una por nivel (en Lanzarote hay a la vez
  // la Copa Insular y la Copa Preferente) y la de Cabildo o Delegación aparte de la que no lo es.
  [/^copa (cabildo |delegacion )?(division de honor|autonomica|interinsular|territorial|preferente|primera|segunda|insular b|insular)\b/, m => ({
    cup: 'insular', cupKey: `copa-${m[1] ? `${m[1].trim()}-` : ''}${slugOf(m[2])}`, division: slugOf(m[2]),
    name: ['Copa', m[1] ? COPA_KINDS[m[1].trim()] : null, LEVEL_NAMES[m[2]]].filter(Boolean).join(' '),
  })],
  // «Copa Delegación Fuerteventura» (2022-23)
  [/^copa delegacion\b/, () => ({ cup: 'insular', cupKey: 'copa-delegacion', name: 'Copa Delegación' })],
  // «Copa Fuerteventura» (2022-23 y 2023-24) y cualquier otra copa insular
  [/^copa\b/, (m, raw) => ({ cup: 'insular', cupKey: 'copa', name: String(raw.phase).trim() })],
  // «Segunda Fase A GC»…«E GC» (2024-25), «Segunda Fase A»…«C» (2025-26) y la «F» que la federación
  // publica desde 2026-27: cualquier letra es su propia fase.
  [/^segunda fase ([a-z])\b/, m => ({ phase: `segunda-${m[1]}`, name: `Segunda Fase ${m[1].toUpperCase()}` })],
  // «Segunda Fase GC» (2023-24: 14 grupos sin letra)
  [/^segunda fase\b/, () => ({ phase: 'segunda-fase', name: 'Segunda Fase' })],
  // «Primera Fase GC»: en prebenjamín (2021-22 a 2023-24) es la liga de Gran
  // Canaria, la misma que luego se llama «Gran Canaria»; en benjamín 2021-22 y
  // 2022-23 es la división Primera, bajo «Preferente GC»; desde 2023-24, la
  // primera fase, antes de la Segunda Fase.
  [/^primera fase\b/, (m, raw, season, cat) => {
    if (cat === 'prebenjamin') return {};
    return String(season) <= '2022-2023'
      ? { division: 'primera', name: 'Primera' }
      : { phase: 'primera-fase', name: 'Primera Fase' };
  }],
  // Las fases de ascenso de infantil, cadete y juvenil («Fase de Ascenso a Interinsular», «… a Preferente
  // GC»): copas, cada una con su destino.
  [/^fase de ascenso a (.+)$/, (m, raw) => ({ cup: 'ascenso', cupKey: `ascenso-${slugOf(m[1])}`, name: String(raw.phase).trim() })],
  // Las ligas de infantil, cadete y juvenil por su nivel (scripts/convenio.py): «División de Honor»,
  // «Interinsular», «Insular B Lanzarote», «Insular GC Fase 1», «División de Honor Fase 2 C» (subgrupo C de
  // la segunda fase), «Insular GC Fase Oro», «… Fase Plata» y «… Fase Bronce» (la segunda fase de la Insular de
  // cadete de Gran Canaria, 2026-27)… La isla del nombre no entra: ya es la del grupo.
  [/^(division de honor|autonomica|interinsular|territorial|segunda|insular b|insular)\b(?: (?:gc|lanzarote|fuerteventura|lanzarote-fuerteventura))?(?: fase (1|2|oro|plata|bronce))?(?: ([a-z]))?$/, m => ({
    division: slugOf(m[1]),
    phase: [m[2] ? STAGE_KEYS[m[2]] : null, m[3] || null].filter(Boolean).join('-') || null,
    name: [LEVEL_NAMES[m[1]], m[2] ? STAGE_NAMES[m[2]] : null, m[3] ? m[3].toUpperCase() : null].filter(Boolean).join(' '),
  })],
  // «Preferente GC Fase Oro» y «… Fase Plata» (infantil de Gran Canaria): la Preferente, en dos (o en tres, con
  // una «Fase Bronce»: el convenio también le da código).
  [/^preferente\b.* fase (oro|plata|bronce)$/, m => ({ division: 'preferente', phase: m[1], name: `Preferente ${STAGE_NAMES[m[1]]}` })],
  // «Fase 1 Fuerteventura» (2023-24, 2024-25), «Fuerteventura Fase 1» (2025-26), «Fase 2 Fuerteventura»
  [/\bfase ([12])\b/, m => ({ phase: `fase-${m[1]}`, name: `Fase ${m[1]}` })],
  // «Preferente GC» (2021-22, 2022-23) y «Preferente Lanzarote»
  [/^preferente\b/, () => ({ division: 'preferente', name: 'Preferente' })],
  // «Primera Lanzarote»
  [/^primera\b/, () => ({ division: 'primera', name: 'Primera' })],
  // «Superliga Fuerteventura» (2017-18 y 2018-19): los seis primeros de la liga, después de ella; una
  // fase de nivel 2, como la Fase 2.
  [/^superliga\b/, () => ({ phase: 'superliga', name: 'Superliga' })],
  // La liga de la isla: «Gran Canaria», «Lanzarote» y «Fuerteventura». En
  // benjamín de Fuerteventura 2025-26 el nivel va en el nombre del grupo
  // («Liga Oro», «Liga Plata», «Liga Bronce»), que pasa a ser la competición.
  [/^(?:gran canaria|lanzarote|fuerteventura)$/, (m, raw) => {
    const level = foldText(raw.name).match(/^liga (oro|plata|bronce)$/);
    return level ? { phase: level[1], name: `Liga ${upperFirst(level[1])}`, group: '' } : {};
  }],
];

/* La categoría del grupo: `cat` si es una de la app, y si no, la de fullName
 * (los grupos crudos de data-*.js no la llevan, ni las filas de las fichas de
 * jugador): «PREBENJAMIN…» antes que «BENJAMIN…», que es parte de su nombre;
 * alevín, infantil («INFANTILL» incluido), cadete y juvenil, entre las dos. */
function catOfGroup(raw) {
  const c = foldText(raw && raw.cat);
  if (CATEGORIES.includes(c)) return c;
  const full = foldText(raw && raw.fullName);
  if (full.includes('prebenjamin')) return 'prebenjamin';
  for (const cat of LAZY_CATS) if (full.includes(cat)) return cat;
  return full.includes('benjamin') ? 'benjamin' : null;
}

function classifyPhase(raw, season) {
  const cat = catOfGroup(raw);
  const island = (raw && raw.island) || null;
  const phase = foldText(raw && raw.phase);
  for (const [re, make] of PHASE_TABLE) {
    const m = phase.match(re);
    if (m) {
      return { cat, island, known: true, division: 'unica', phase: null, cup: null, name: '', ...make(m, raw, season, cat) };
    }
  }
  return { cat, island, known: false, division: null, phase: null, cup: null, name: String((raw && raw.phase) || '').trim() };
}

/* « de <isla>» si la isla no es Gran Canaria o si no hay otro calificativo, y
 * nunca si el texto ya la nombra («Copa Fuerteventura»). */
function islandSuffix(c, qualifier, textSoFar) {
  const isla = ISLAND_NAMES[c.island];
  if (!isla || c.island === 'interinsular' || textSoFar.includes(isla)) return '';
  return c.island !== 'grancanaria' || !qualifier ? ` de ${isla}` : '';
}

export function competitionKey(raw, season) {
  const c = classifyPhase(raw, season);
  const islandPart = c.island && c.island !== 'grancanaria' ? c.island : null;
  const parts = c.known
    ? [islandPart, c.division !== 'unica' ? c.division : null, c.phase, c.cupKey || null]
    : [islandPart, `otra-${slugOf(c.name) || 'fase'}`];
  const key = parts.filter(Boolean).join('-') || c.island || 'sin-isla';
  const label = c.name
    ? c.name + islandSuffix(c, c.name, c.name)
    : (ISLAND_NAMES[c.island] || c.island || '');
  return { cat: c.cat, island: c.island, division: c.division, phase: c.phase, cup: c.cup, key, label };
}

/* «Prebenjamín, Grupo 2 de Gran Canaria», «Benjamín, Segunda Fase A, Grupo 2».
 * Recibe un Group o un grupo crudo con {season, cat, phase, island, name}. */
export function groupLabel(group) {
  const c = classifyPhase(group, group.season);
  const groupPart = c.group !== undefined ? c.group : String(group.name ?? '').trim();
  const base = [CAT_NAMES[c.cat] || '', c.name, groupPart].filter(Boolean).join(', ');
  return base + islandSuffix(c, c.name, base);
}

// ─── Análisis de grupo ─────────────────────────────────────────────────────

function playedMatch(m) {
  return m.hs != null && m.as != null;
}

function groupMatches(group) {
  return (group.rounds || []).flatMap(round => round.matches);
}

/* Partidos del grupo en orden de fecha (seasonISO, ya en m.dateISO). Un
 * partido sin fecha toma la primera fecha de su jornada o, si la jornada no
 * tiene ninguna, la última conocida; a igual fecha manda el orden de jornada
 * y de fila. Así los grupos antiguos de Fuerteventura y Lanzarote, con
 * partidos jugados sin fecha, no se desordenan. */
function chronologicalMatches(group) {
  const items = [];
  let carry = '';
  (group.rounds || []).forEach((round, ri) => {
    const first = round.matches.map(m => m.dateISO).filter(Boolean).sort()[0] || carry;
    round.matches.forEach((m, mi) => items.push({ m, key: m.dateISO || first, ri, mi }));
    carry = first;
  });
  items.sort((a, b) => (a.key < b.key ? -1 : a.key > b.key ? 1 : 0) || a.ri - b.ri || a.mi - b.mi);
  return items.map(item => item.m);
}

/* Resultados jugados de un equipo, sin los partidos contra retirados, en
 * orden cronológico y desde su punto de vista:
 * {match, letter: 'G'|'E'|'P', gf, gc, rival, side: 'casa'|'fuera'}.
 * Es el criterio común de seasonSummary y lastResults; homeAwayTable y
 * bestStreaks aplican los mismos filtros en una sola pasada. */
function teamResults(group, team, retired) {
  const out = [];
  for (const match of chronologicalMatches(group)) {
    if (!playedMatch(match) || (match.home !== team && match.away !== team)) continue;
    const home = match.home === team;
    const rival = home ? match.away : match.home;
    if (retired.has(rival)) continue;
    const gf = home ? match.hs : match.as;
    const gc = home ? match.as : match.hs;
    out.push({ match, letter: gf > gc ? 'G' : gf === gc ? 'E' : 'P', gf, gc, rival, side: home ? 'casa' : 'fuera' });
  }
  return out;
}

/* Balance {pj, g, e, p, gf, gc, pts} de una lista de resultados {gf, gc}. */
function recordOf(results) {
  const rec = { pj: results.length, g: 0, e: 0, p: 0, gf: 0, gc: 0, pts: 0 };
  for (const { gf, gc } of results) {
    if (gf > gc) rec.g += 1;
    else if (gf === gc) rec.e += 1;
    else rec.p += 1;
    rec.gf += gf;
    rec.gc += gc;
  }
  rec.pts = rec.g * 3 + rec.e;
  return rec;
}

/* Partidos con resultado que hacen falta para tomar por retirado a un equipo de la tabla que también
 * está en el calendario (regla 3 de retiredTeams): una derrota 0-1 o 0-3 suelta es un resultado de
 * verdad (la final de una Copa de Campeones); cinco seguidas sin marcar, no. */
const ADMIN_LOSSES = 5;

/* Única definición de retirado. Es retirado:
 * 1. el de la tabla que no está en el calendario, con J > 0 y sin ganar ni empatar (CD Batán en PG2 de
 *    2025-26, de la tabla del portal), o con J = 0 en un grupo terminado;
 * 2. el del calendario que no está en la tabla (la federación lo quita de su clasificación) y que no ha
 *    competido: sin resultados o con todos sus partidos con resultado perdidos sin marcar, los 0-1 y
 *    0-3 administrativos (AL15, AL20 y AL32 de 2026-27);
 * 3. el de la tabla y el calendario sin ganar ni empatar y con al menos ADMIN_LOSSES partidos con
 *    resultado, todos derrotas 0-1 o 0-3 (la tabla del portal lo lista y el calendario trae sus
 *    resultados administrativos: Atlético Fomento en PG2 de 2025-26, los de 2013-14 y 2014-15).
 * «Grupo terminado» en la regla de pj = 0 no puede depender de hoy (la firma no lo recibe): cuenta como
 * terminado el grupo cuya última jornada ya tiene algún resultado. */
export function retiredTeams(group) {
  const rounds = group.rounds || [];
  const standings = group.standings || [];
  const inCalendar = new Set();
  const results = new Map();     // partidos con resultado de cada equipo
  const competed = new Set();    // con algún resultado que no es una derrota sin marcar
  const notAdmin = new Set();    // con algún resultado que no es una derrota 0-1 o 0-3
  rounds.forEach(round => round.matches.forEach(m => {
    inCalendar.add(m.home);
    inCalendar.add(m.away);
    if (!playedMatch(m)) return;
    for (const [team, gf, gc] of [[m.home, m.hs, m.as], [m.away, m.as, m.hs]]) {
      results.set(team, (results.get(team) || 0) + 1);
      if (gf > 0 || gc === 0) competed.add(team);
      if (gf !== 0 || (gc !== 1 && gc !== 3)) notAdmin.add(team);
    }
  }));
  const lastRound = rounds[rounds.length - 1];
  const finished = Boolean(lastRound && lastRound.matches.some(playedMatch));
  const retired = new Set();
  for (const row of standings) {
    const n = results.get(row.team) || 0;
    if (n > 0) {
      if (n >= ADMIN_LOSSES && !notAdmin.has(row.team) && (row.g || 0) + (row.e || 0) === 0) retired.add(row.team);
      continue;
    }
    // Sin calendario (los grupos archivados de los que la federación no publicó las actas), no estar en
    // él no dice nada: el que perdió todos sus partidos no es un retirado.
    const gone = inCalendar.size > 0 && !inCalendar.has(row.team) && row.pj > 0 && row.g + row.e === 0;
    if (gone || (row.pj === 0 && finished)) retired.add(row.team);
  }
  if (standings.length && results.size) {
    const listed = new Set(standings.map(row => row.team));
    for (const team of inCalendar) {
      if (!listed.has(team) && !competed.has(team)) retired.add(team);
    }
  }
  return retired;
}

function liveMatch(retired) {
  return m => !retired.has(m.home) && !retired.has(m.away);
}

/* Grupo terminado: ningún partido pendiente (sin contar los de retirados) y,
 * además, temporada distinta de la del portal o a partir del 1 de junio del
 * año final. */
export function groupFinished(group, todayISO, portalSeason) {
  const live = liveMatch(retiredTeams(group));
  if (groupMatches(group).some(m => live(m) && matchState(m, todayISO) === 'pendiente')) return false;
  if (group.season !== portalSeason) return true;
  return todayISO >= `${String(group.season).split('-')[1]}-06-01`;
}

/* La jornada por defecto: la del primer partido pendiente por fecha (a igual fecha, la
 * primera jornada), para que un aplazado no devuelva una jornada vieja; si no
 * hay pendientes, la última con resultados; si tampoco, la primera. */
export function defaultRound(group, todayISO) {
  const rounds = group.rounds || [];
  const live = liveMatch(retiredTeams(group));
  let next = null, nextDate = null;
  for (const round of rounds) {
    for (const m of round.matches) {
      if (!live(m) || matchState(m, todayISO) !== 'pendiente') continue;
      if (nextDate === null || m.dateISO < nextDate) {
        next = round;
        nextDate = m.dateISO;
      }
    }
  }
  if (next) return next;
  const withResults = rounds.filter(round => round.matches.some(playedMatch));
  return withResults[withResults.length - 1] || rounds[0] || null;
}

/* Equipos activos: los de la clasificación (en su orden) o, si llega vacía,
 * los del calendario; nunca los retirados. */
function activeTeams(group, retired) {
  const standings = group.standings || [];
  const names = standings.length
    ? standings.map(row => row.team)
    : [...new Set(groupMatches(group).flatMap(m => [m.home, m.away]))];
  return names.filter(team => !retired.has(team));
}

/* Moda de partidos por jornada; en empate, la menor (nunca inventa «faltan»). */
function usualMatchesPerRound(group, live) {
  const freq = new Map();
  for (const round of group.rounds || []) {
    const n = round.matches.filter(live).length;
    freq.set(n, (freq.get(n) || 0) + 1);
  }
  let best = 0, bestFreq = 0;
  for (const [n, f] of freq) {
    if (f > bestFreq || (f === bestFreq && n < best)) {
      best = n;
      bestFreq = f;
    }
  }
  return best;
}

/* Aviso de jornada. Los partidos contra retirados no cuentan y los
 * retirados nunca figuran como ausentes. */
export function roundNotice(group, round) {
  const retired = retiredTeams(group);
  const live = liveMatch(retired);
  const matches = round.matches.filter(live);
  const playing = new Set(matches.flatMap(m => [m.home, m.away]));
  const teams = activeTeams(group, retired).filter(team => !playing.has(team));
  const usual = usualMatchesPerRound(group, live);
  if (matches.length < usual) {
    return { kind: 'faltan', teams, retired: [...retired], missing: usual - matches.length };
  }
  if (teams.length) return { kind: 'sin-partido', teams, retired: [...retired], missing: 0 };
  return null;
}

/* Cobertura de las cifras calculadas con el calendario frente al PJ de
 * la clasificación. `calendar` son los partidos del equipo sin retirados,
 * también los que aún no se han jugado; `withResult`, los que tienen marcador;
 * `vsRetired`, los partidos contra retirados: los del calendario más, si algún
 * retirado no aparece en él (Batán en PG2), los que la clasificación cuenta de
 * más. Eso se mide con los partidos con resultado (pj − withResult), nunca con
 * el calendario entero, que a mitad de temporada trae los futuros; y como
 * mucho son tantos como veces se enfrenta a cualquier otro rival por cada
 * ausente, para no achacarle un marcador que falta. null si los partidos con
 * resultado explican todo el PJ. */
export function coverageNote(team, group) {
  const row = (group.standings || []).find(r => r.team === team);
  const retired = retiredTeams(group);
  if (!row || retired.has(team)) return null;
  const all = groupMatches(group);
  const mine = all.filter(m => m.home === team || m.away === team);
  const rivalOf = m => (m.home === team ? m.away : m.home);
  const calendar = mine.filter(m => !retired.has(rivalOf(m)));
  const withResult = calendar.filter(playedMatch).length;
  if (withResult === row.pj) return null;
  const inCalendar = new Set(all.flatMap(m => [m.home, m.away]));
  const faced = mine.map(rivalOf).filter(rival => retired.has(rival));
  const absent = [...retired].filter(t => !inCalendar.has(t));
  const meetings = new Map();
  for (const m of calendar) meetings.set(rivalOf(m), (meetings.get(rivalOf(m)) || 0) + 1);
  const perRival = Math.max(0, ...meetings.values());
  const extra = absent.length ? Math.min(Math.max(0, row.pj - withResult), absent.length * perRival) : 0;
  const names = [...new Set([...faced, ...(extra ? absent : [])])];
  return { played: row.pj, calendar: calendar.length, vsRetired: faced.length + extra, retired: names, withResult };
}

/* Vistas Casa y Fuera de la Tabla, desde el calendario. Mismos equipos
 * que la clasificación oficial (o los del calendario si llega vacía), con
 * `retired` marcado. Orden: retirados al final; luego puntos, diferencia,
 * goles a favor y puesto oficial. Otra condición que 'casa' o 'fuera' lanza
 * RangeError: una errata no enseña la tabla de fuera en silencio. */
export function homeAwayTable(group, side) {
  if (side !== 'casa' && side !== 'fuera') {
    throw new RangeError(`homeAwayTable: condición «${side}» no válida; se acepta 'casa' o 'fuera'`);
  }
  const retired = retiredTeams(group);
  const standings = group.standings || [];
  const names = standings.length ? standings.map(row => row.team) : activeTeams(group, retired);
  const home = side === 'casa';
  const results = new Map(names.map(team => [team, []]));
  for (const m of groupMatches(group)) {
    if (!playedMatch(m) || retired.has(m.home) || retired.has(m.away)) continue;
    const list = results.get(home ? m.home : m.away);
    if (list) list.push(home ? { gf: m.hs, gc: m.as } : { gf: m.as, gc: m.hs });
  }
  const rows = names.map((team, index) => {
    const rec = recordOf(results.get(team));
    return {
      index,
      row: { pos: 0, team, pts: rec.pts, pj: rec.pj, g: rec.g, e: rec.e, p: rec.p, gf: rec.gf, gc: rec.gc, dg: rec.gf - rec.gc, retired: retired.has(team) },
    };
  });
  rows.sort((a, b) => a.row.retired - b.row.retired || b.row.pts - a.row.pts || b.row.dg - a.row.dg
    || b.row.gf - a.row.gf || a.index - b.index);
  return rows.map(({ row }, i) => ({ ...row, pos: i + 1 }));
}

/* Racha actual de una lista de resultados (de más antiguo a más reciente, con gf y gc):
 * { kind: 'victorias' | 'sin perder' | 'derrotas', n } si dura al menos 2 partidos, o null.
 * Manda la más fuerte: tres victorias seguidas no se dicen «tres sin perder». */
export function formStreak(results) {
  const list = Array.isArray(results) ? results : [];
  const run = (test) => {
    let n = 0;
    for (let i = list.length - 1; i >= 0 && test(list[i]); i -= 1) n += 1;
    return n;
  };
  const wins = run(r => r.gf > r.gc);
  if (wins >= 2) return { kind: 'victorias', n: wins };
  const unbeaten = run(r => r.gf >= r.gc);
  if (unbeaten >= 2) return { kind: 'sin perder', n: unbeaten };
  const losses = run(r => r.gf < r.gc);
  return losses >= 2 ? { kind: 'derrotas', n: losses } : null;
}

/* «La temporada en cifras» y «Así terminó». Puesto, puntos, balance y
 * goles, de la clasificación; el resto, del calendario sin retirados. best,
 * worst y last tienen la forma de lastResults, o null. */
export function seasonSummary(team, group) {
  const standings = group.standings || [];
  const row = standings.find(r => r.team === team) || null;
  const results = teamResults(group, team, retiredTeams(group));
  const total = recordOf(results);
  let best = null, worst = null;
  for (const r of results) {
    const dg = r.gf - r.gc;
    if (!best || dg > best.gf - best.gc || (dg === best.gf - best.gc && r.gf > best.gf)) best = r;
    if (dg < 0 && (!worst || dg < worst.gf - worst.gc || (dg === worst.gf - worst.gc && r.gc > worst.gc))) worst = r;
  }
  return {
    pos: row ? row.pos : null,
    of: standings.length,
    pts: row ? row.pts : null,
    g: row ? row.g : null,
    e: row ? row.e : null,
    p: row ? row.p : null,
    gf: row ? row.gf : null,
    gc: row ? row.gc : null,
    perMatch: total.pj ? { gf: total.gf / total.pj, gc: total.gc / total.pj } : null,
    home: recordOf(results.filter(r => r.side === 'casa')),
    away: recordOf(results.filter(r => r.side === 'fuera')),
    best,
    worst,
    last: results[results.length - 1] || null,
    streak: formStreak(results),
    cleanSheets: results.filter(r => r.gc === 0).length,
    blanks: results.filter(r => r.gf === 0).length,
    coverage: coverageNote(team, group),
  };
}

/* Forma («Últimos cinco» de la portada, vista Forma de la Tabla y «Contexto» del
 * partido): los `n` últimos resultados de liga del equipo en el grupo, del
 * más antiguo al más reciente, con el criterio de teamResults. En un grupo
 * que no es de liga, ninguno. */
export function lastResults(team, group, n = 5) {
  if (group.kind !== 'league') return [];
  const results = teamResults(group, team, retiredTeams(group));
  return results.slice(Math.max(0, results.length - n));
}

/* Partidos de un equipo en el grupo, sin los que son contra retirados:
 * `next`, el primer `pendiente` por fecha (a igual fecha, por jornada), que es
 * el «Próximo partido» de la portada; `last`, el último jugado; y cuántos hay
 * jugados (`played`), sin fecha (`undated`) y todavía sin resultado
 * (`remaining`). Con `remaining` a 0, el equipo ya ha jugado todo su
 * calendario aunque el grupo siga abierto. */
export function teamFixtures(team, group, todayISO) {
  const retired = retiredTeams(group);
  let next = null, last = null, played = 0, undated = 0, remaining = 0;
  for (const m of chronologicalMatches(group)) {
    if ((m.home !== team && m.away !== team) || retired.has(m.home) || retired.has(m.away)) continue;
    const state = matchState(m, todayISO);
    if (state === 'jugado') {
      played += 1;
      last = m;
      continue;
    }
    remaining += 1;
    if (state === 'sin fecha') undated += 1;
    if (state === 'pendiente' && !next) next = m;
  }
  return { next, last, played, undated, remaining };
}

/* Cara a cara: los partidos entre `a` y `b` en ese grupo, en los dos
 * sentidos y por fecha. Solo del grupo: nunca mezcla otra fase ni otra
 * categoría. */
export function headToHead(group, a, b) {
  return chronologicalMatches(group)
    .filter(m => (m.home === a && m.away === b) || (m.home === b && m.away === a));
}

/* Récords: la mejor racha de victorias y la mejor invicta de cada
 * equipo en cada grupo de liga de la categoría, en orden de fecha. Una
 * entrada por equipo y grupo, de mayor a menor; a igual racha, por nombre y
 * grupo. */
export function bestStreaks(season, cat) {
  const wins = [], unbeaten = [];
  for (const group of season.groups) {
    if (group.cat !== cat || group.kind !== 'league') continue;
    const retired = retiredTeams(group);
    const runs = new Map();
    for (const m of chronologicalMatches(group)) {
      if (!playedMatch(m) || retired.has(m.home) || retired.has(m.away)) continue;
      for (const [team, gf, gc] of [[m.home, m.hs, m.as], [m.away, m.as, m.hs]]) {
        const run = runs.get(team) || { w: 0, u: 0, bestW: 0, bestU: 0 };
        run.w = gf > gc ? run.w + 1 : 0;
        run.u = gf < gc ? 0 : run.u + 1;
        run.bestW = Math.max(run.bestW, run.w);
        run.bestU = Math.max(run.bestU, run.u);
        runs.set(team, run);
      }
    }
    for (const [team, run] of runs) {
      if (run.bestW) wins.push({ team, n: run.bestW, groupId: group.id });
      if (run.bestU) unbeaten.push({ team, n: run.bestU, groupId: group.id });
    }
  }
  const order = (a, b) => b.n - a.n || a.team.localeCompare(b.team, 'es') || a.groupId.localeCompare(b.groupId, 'es');
  return { wins: wins.sort(order), unbeaten: unbeaten.sort(order) };
}

// ─── Nombres y cronología ─────────────────────────────────────────────────────

/* «Apellidos, Nombre» → «Nombre Apellidos». Si el texto llega entero en
 * MAYÚSCULAS (actas), cada palabra pasa a mayúscula inicial, también «De» y
 * «La» y cada parte de un compuesto con guion. Nunca añade tildes: solo cambia
 * mayúsculas por minúsculas. El texto con minúsculas se respeta tal cual. */
export function playerName(raw) {
  let text = String(raw ?? '').replace(/\s+/g, ' ').trim();
  // Un niño cuyo nombre la federación no publica (el club no lo autoriza):
  // generate_js le da la clave '#<grupo>-<n>' para que cuente en la lista.
  if (text.startsWith('#')) return 'Sin nombre publicado';
  const comma = text.indexOf(',');
  if (comma !== -1) {
    text = [text.slice(comma + 1).trim(), text.slice(0, comma).trim()].filter(Boolean).join(' ');
  }
  if (/\p{Lu}/u.test(text) && !/\p{Ll}/u.test(text)) {
    text = text.toLowerCase().replace(/(^|[\s\-.'(])(\p{Ll})/gu, (_, before, letter) => before + letter.toUpperCase());
  }
  return text;
}

/* El año de nacimiento en palabras, uno solo para la ficha, el buscador y el ranking: el "y" de
 * data-jugadores (de uno a tres años, que estima scripts/nacimiento.py por las categorías jugadas) y su
 * "yc" (confirmed: el año es seguro). Lo estimado se dice siempre estimado: «2018 (estimado)», «2018 o
 * 2019 (estimado)», «entre 2008 y 2010 (estimado)»; solo un año confirmado va sin la marca, «2018».
 * Con más de un año nunca es seguro, aunque llegue confirmed. Sin años, ''. */
export function birthText(years, confirmed = false) {
  const list = (Array.isArray(years) ? years : []).map(Number).filter(Number.isInteger).sort((a, b) => a - b);
  if (!list.length) return '';
  if (list.length === 1) return confirmed ? `${list[0]}` : `${list[0]} (estimado)`;
  if (list.length === 2) return `${list[0]} o ${list[1]} (estimado)`;
  return `entre ${list[0]} y ${list[list.length - 1]} (estimado)`;
}

// «nacido en 2018 (estimado)» o «nacido entre 2008 y 2010 (estimado)», en minúscula (el buscador lo pone
// tras el equipo y la temporada; la ficha, con mayúscula, al principio); '' sin años.
export function bornText(years, confirmed = false) {
  const text = birthText(years, confirmed);
  if (!text) return '';
  return text.startsWith('entre ') ? `nacido ${text}` : `nacido en ${text}`;
}

/* El nombre de una categoría para la pantalla: el de CAT_NAMES y, si la app no la tiene (las fichas y el
 * ranking ya traen infantil, cadete o juvenil), la palabra con la inicial en mayúscula. */
// Las categorías que solo juega la liga de escuelas (MyGol): salen en la ficha de un niño enlazado, nunca
// entre las de la federación (CATEGORIES, CAT_NAMES).
const SCHOOL_CAT_NAMES = { miniprebenjamin: 'Miniprebenjamín' };

export function categoryName(cat) {
  const word = String(cat ?? '');
  if (Object.hasOwn(CAT_NAMES, word)) return CAT_NAMES[word];
  if (Object.hasOwn(SCHOOL_CAT_NAMES, word)) return SCHOOL_CAT_NAMES[word];
  return word.charAt(0).toUpperCase() + word.slice(1);
}

const CLUB_ACRONYM = String.raw`(?:U\.?D\.?|C\.?D\.?A?|A\.?D\.?|R\.?C\.?|C\.?F\.?|S\.?D\.?|F\.?C\.?|Real Club|REAL CLUB)`;
const LEADING_ACRONYMS = new RegExp(String.raw`^(?:${CLUB_ACRONYM}\s+)+`);
const TRAILING_ACRONYMS = new RegExp(String.raw`(?:\s+${CLUB_ACRONYM})+$`);

/* Nombre corto para casillas estrechas: quita las siglas del club al
 * principio o al final (UD, CD, AD, RC, CF, C.D., U.D., «Real Club»…) y
 * conserva la letra de filial. La forma de la federación «NOMBRE, C.D. EL "B"»
 * pasa a «EL NOMBRE B»: se queda el artículo y se quita el resto del sufijo.
 * No cambia mayúsculas ni tildes. Si no queda ninguna letra, devuelve el
 * nombre entero («CD 35600»). */
export function teamShort(name) {
  const full = String(name ?? '').replace(/\s+/g, ' ').trim();
  let text = full;
  let filial = '';
  const quoted = text.match(/\s*"([^"]*)"$/);
  if (quoted) {
    if (/^[A-E]$/.test(quoted[1])) filial = quoted[1];
    text = text.slice(0, quoted.index).trim();
  }
  const comma = text.lastIndexOf(',');
  if (comma !== -1) {
    const article = text.slice(comma + 1).trim().match(/(?:^|\s)(EL|LA|LAS|LOS)$/);
    text = (article ? article[1] + ' ' : '') + text.slice(0, comma).trim();
  }
  if (!filial) {
    const letter = text.match(/\s([A-E])$/);
    if (letter) {
      filial = letter[1];
      text = text.slice(0, letter.index);
    }
  }
  text = text.replace(LEADING_ACRONYMS, '').replace(TRAILING_ACRONYMS, '').trim();
  if (!/\p{L}/u.test(text)) return full;
  if (filial && !text.endsWith(' ' + filial)) text += ' ' + filial;
  return text;
}

/* La entrada de la cronología o de las actas que corresponde al partido: la
 * única, o el único elemento de `list`, cuyo (s, gr) es el del partido. */
function entryForMatch(entry, match) {
  if (!entry) return null;
  const list = entry.dup ? entry.list || [] : [entry];
  const hits = list.filter(item => item && item.s === match.season && item.gr === match.groupId);
  return hits.length === 1 ? hits[0] : null;
}

const GOAL_MARK = { o: '(p.p.)', own: '(p.p.)', p: '(p)', penalty: '(p)' };

/* Nombre del goleador para mostrar. La fuente a veces pone el marcador donde
 * va el nombre («0-1»): entonces no hay nombre (null). */
function scorerName(raw, type) {
  const name = playerName(raw);
  if (!name || /^\d+\s*-\s*\d+$/.test(name)) return null;
  const mark = GOAL_MARK[type];
  return mark && !name.includes(mark) ? `${name} ${mark}` : name;
}

/* Goles de un partido: la cronología de futbolaspalmas si hay una
 * entrada inequívoca; si no, los goles del acta (sin marcador parcial si le
 * falta algún minuto); si no, null. Cada gol del acta lleva en `id` la clave de
 * la ficha de su autor, si la tiene. mismatch compara los goles de cada lado
 * con el marcador: {timeline: 'h-a', score: 'h-a'} si no cuadran. */
export function timelineFor(match, matchDetail, lineups) {
  if (match.hs == null || match.as == null) return null;
  const key = `${match.home}|${match.away}|${match.hs}-${match.as}`;
  const side = s => (s === 'h' ? 'home' : 'away');
  let source, goals;
  const detail = entryForMatch(matchDetail && matchDetail[key], match);
  if (detail) {
    source = 'futbolaspalmas';
    // futbolaspalmas no dice quién es cada goleador en las actas: sin clave de ficha.
    goals = (detail.g || []).map(([minute, name, score, s, type]) => ({
      minute: minute ?? null, score: score || null, side: side(s), name: scorerName(name, type),
    }));
  } else {
    const acta = entryForMatch(lineups && lineups[key], match);
    if (!acta) return null;
    source = 'acta';
    const events = (acta.events || [])
      .map((event, index) => ({ event, index }))
      .filter(({ event }) => event.t === 'goal')
      .sort((a, b) => ((a.event.m ?? Infinity) - (b.event.m ?? Infinity)) || a.index - b.index)
      .map(({ event }) => event);
    const timed = events.every(event => event.m != null);
    let h = 0, a = 0;
    goals = events.map(event => {
      if (event.s === 'h') h += 1; else a += 1;
      return { minute: event.m ?? null, score: timed ? `${h}-${a}` : null, side: side(event.s), name: scorerName(event.n, event.gt),
        ...(event.id != null ? { id: event.id } : {}) };
    });
  }
  const home = goals.filter(goal => goal.side === 'home').length;
  const away = goals.length - home;
  const mismatch = home === match.hs && away === match.as
    ? null
    : { timeline: `${home}-${away}`, score: `${match.hs}-${match.as}` };
  return { source, goals, mismatch };
}

/* ── Registro de datos y modelo ───────────────────────────────────────────
 *
 * datasets = { ...readGlobals(), seasonRaw: {}, matchDetail: null, matchDetailLazy: {}, lineups: {}, health: undefined,
 * lazy: { alevin: undefined, infantil: undefined, cadete: undefined, juvenil: undefined },
 * seasonLazy: { alevin: {}, infantil: {}, cadete: {}, juvenil: {} } }: los globales inmediatos y lo que
 * traen los cargadores perezosos de state.js (health: undefined sin pedir y null si falló). El modelo
 * los lee al pedirlos, así que una temporada pasada aparece en cuanto se guarda en seasonRaw. Las
 * categorías perezosas (LAZY_CATS) van aparte, porque nunca están en la carga inicial: la de la
 * temporada del portal en lazy[cat] (lazyData de state.js: { groups, stats, history, gol, estados,
 * equipos, campos? }; undefined sin pedir) y la de cada temporada pasada en seasonLazy[cat][S] (el
 * SEASON_<S>_<CAT> de data-season-<S>-<cat>.js, o {} si esa temporada no la tiene); la temporada se
 * reconstruye en cuanto llega. */

// La Maspalomas Cup es de 2025/26 y lo sigue siendo después de activar 2026/27.
const CUPS_SEASON = '2025-2026';

// Todos los nombres de equipo de temporadas y torneos ya construidos: clasificación y partidos.
function teamNamesOf(collections) {
  const names = new Set();
  for (const { groups } of collections) {
    for (const group of groups) {
      for (const row of group.standings) names.add(row.team);
      for (const round of group.rounds) for (const match of round.matches) { names.add(match.home); names.add(match.away); }
    }
  }
  return [...names];
}

// buildClubIndex (myteam.js) llega inyectado: myteam.js importa de este módulo, y al revés sería un
// ciclo. Quien no pide clubIndex() no lo necesita (las pantallas reciben el índice ya hecho).
export function createModel(datasets, { portalSeason, buildClubIndex = null } = {}) {
  checkSeason(portalSeason, 'createModel');
  const data = datasets || {};
  // El data-season-<S>.js ya cargado de una temporada pasada, o null.
  const seasonRawOf = season => (SEASON_RE.test(String(season)) && data.seasonRaw && Object.hasOwn(data.seasonRaw, season)
    ? data.seasonRaw[season] || null : null);
  // Una categoría perezosa (LAZY_CATS) de una temporada: la de su data-<cat>.js (lazyData de state.js) en
  // la del portal y su SEASON_<S>_<CAT> en una pasada; null mientras no se ha pedido.
  const lazyOf = (cat, season) => {
    const past = data.seasonLazy && data.seasonLazy[cat];
    const value = season === portalSeason ? (data.lazy || {})[cat]
      : (past && SEASON_RE.test(String(season)) && Object.hasOwn(past, season) ? past[season] : null);
    return value && typeof value === 'object' ? value : null;
  };
  const lazyAll = season => LAZY_CATS.map(cat => lazyOf(cat, season));
  // Cada Season memorizada va con las perezosas con las que se construyó: si llega otra (o la primera), se
  // reconstruye: si no, no saldría hasta recargar la página.
  const seasons = new Map();
  let cups = null;
  let index = null;
  let indexCollections = null;
  const camposMemo = new Map();
  const model = {
    // Season memorizada. La del portal, de benjamin, prebenjamin e history, más los grupos de cada
    // perezosa con su history; una pasada, de seasonRaw[name] (lo que devuelve ensureSeasonData) más lo
    // de cada perezosa de seasonLazy[cat][name] (su clave, la de la categoría), o null mientras no esté
    // cargada.
    season(name) {
      const lazy = lazyAll(name);
      const memo = seasons.get(name);
      if (memo && memo.lazy.every((value, i) => value === lazy[i])) return memo.season;
      let built = null;
      if (name === portalSeason) {
        const extra = lazy.filter(value => value && value.history);
        const history = extra.length ? Object.assign({}, data.history || {}, ...extra.map(value => value.history)) : data.history;
        built = buildSeason({ name, current: true, benjamin: data.benjamin, prebenjamin: data.prebenjamin, history,
          ...Object.fromEntries(LAZY_CATS.map((cat, i) => [cat, lazy[i] ? lazy[i].groups : []])) });
      } else if (SEASON_RE.test(String(name)) && data.seasonRaw && Object.hasOwn(data.seasonRaw, name) && data.seasonRaw[name]) {
        const raw = data.seasonRaw[name];
        built = buildSeason({ name, current: false, benjamin: raw.benjamin, prebenjamin: raw.prebenjamin,
          ...Object.fromEntries(LAZY_CATS.map((cat, i) => [cat, lazy[i] ? lazy[i][cat] : []])) });
      }
      if (built) seasons.set(name, { season: built, lazy });
      return built;
    },
    group(season, id) {
      const built = model.season(season);
      return (built && built.groups.find(group => group.id === id)) || null;
    },
    // Torneos de 2025-26 (capa aparte), memorizados en cuanto hay datos; null si no hay.
    cups() {
      if (!cups && (data.cupBenjamin || data.cupPrebenjamin)) {
        cups = buildCups({ season: CUPS_SEASON, benjamin: data.cupBenjamin, prebenjamin: data.cupPrebenjamin });
      }
      return cups;
    },
    // Índice de clubes sobre los nombres de las temporadas cargadas y los torneos,
    // con los escudos. Se rehace cuando se carga otra temporada, llegan los torneos o llega una perezosa
    // de una temporada ya construida (que la reconstruye): cada colección se compara por identidad.
    clubIndex() {
      const loaded = [portalSeason, ...Object.keys(data.seasonRaw || {}).filter(name => name !== portalSeason).sort()];
      const collections = [...loaded.map(name => model.season(name)).filter(Boolean), model.cups()].filter(Boolean);
      const same = indexCollections !== null && indexCollections.length === collections.length
        && collections.every((collection, i) => collection === indexCollections[i]);
      if (!index || !same) {
        if (typeof buildClubIndex !== 'function') throw new TypeError('createModel: clubIndex() necesita buildClubIndex');
        index = buildClubIndex(teamNamesOf(collections), data.shields || {});
        indexCollections = collections;
      }
      return index;
    },
    // Ficha de un equipo en una temporada: { shirt, shorts, socks, venue, surface, kit } (directorio de la
    // federación y app de futbolaspalmas: EQUIPOS en la del portal, `equipos` de su data-season-<S>.js en
    // una pasada, y los de cada perezosa, EQUIPOS_<S> o el `equipos` de su data-season-<S>-<cat>.js), o
    // null. `cat`, la categoría del grupo: un homónimo (Las Mesas Hu. en prebenjamín y en alevín; el club
    // de benjamín y de juvenil) lleva la ficha de la suya y, si esa no la trae, la de las otras.
    teamInfo(season, team, cat = null) {
      const main = season === portalSeason ? data.equipos : (seasonRawOf(season) || {}).equipos;
      const lazy = LAZY_CATS.map(c => [c, (lazyOf(c, season) || {}).equipos]);
      const own = lazy.find(([c]) => c === cat);
      const maps = own ? [own[1], main, ...lazy.filter(([c]) => c !== cat).map(([, m]) => m)] : [main, ...lazy.map(([, m]) => m)];
      const row = maps.map(map => (map && typeof map === 'object' && Object.hasOwn(map, team) ? map[team] : null)).find(Array.isArray);
      if (!Array.isArray(row)) return null;
      const [shirt, shorts, socks, venue, surface, kit] = row;
      return { shirt: shirt || null, shorts: shorts || null, socks: socks || null, venue: venue || null,
        surface: surface || null, kit: kit || null };
    },
    // Los campos de una temporada ({campo: [dirección, localidad, superficie, tipo(, lat, lon)]}): CAMPOS
    // en la del portal (los de benjamín, prebenjamín y alevín) con los CAMPOS_<S> de infantil, cadete y
    // juvenil, y `campos` de su data-season-<S>.js en una pasada con los de sus data-season-<S>-<cat>.js;
    // null si no hay. La unión se memoriza por los mapas: el mismo objeto mientras no cambien.
    campos(season) {
      const own = season === portalSeason ? data.campos : (seasonRawOf(season) || {}).campos;
      const map = own && typeof own === 'object' ? own : null;
      const extras = LAZY_CATS.map(cat => (lazyOf(cat, season) || {}).campos).filter(extra => extra && typeof extra === 'object');
      if (!extras.length) return map;
      const memo = camposMemo.get(season);
      if (memo && memo.map === map && memo.extras.length === extras.length && memo.extras.every((e, i) => e === extras[i])) return memo.merged;
      const merged = Object.assign({}, ...extras, map || {});
      camposMemo.set(season, { map, extras, merged });
      return merged;
    },
    // Lo que la app de futbolaspalmas dice de un partido de la temporada del portal que el marcador no
    // dice: { state: 'aplazado' | 'suspendido' | 'retirado' | 'anulado' | null, note, start } o null. De
    // ESTADOS o, en un grupo de una perezosa, de su ESTADOS_<S> (los códigos no se repiten entre categorías).
    matchStatus(match) {
      if (!match || match.season !== portalSeason) return null;
      const states = [data.estados, ...lazyAll(portalSeason).map(lazy => lazy && lazy.estados)]
        .find(map => map && typeof map === 'object' && Object.hasOwn(map, match.groupId));
      if (!states) return null;
      const round = states[match.groupId][match.roundKey] || {};
      const row = round[`${match.home}|${match.away}`];
      return Array.isArray(row) ? { state: row[0] || null, note: row[1] || null, start: row[2] || null } : null;
    },
    // Goleadores (GOL_BENJ, GOL_PREBENJ o el GOL_<S> de una perezosa: [{ id, g, s: [[jugador, equipo,
    // goles, partidos]] }]), los que recibe teamScorers. De una temporada pasada, los de su
    // data-season-<S>.js (`gol`) o, en una perezosa, los de su data-season-<S>-<cat>.js, si los trae; si
    // no, o sin cargar, [].
    scorers(season, cat) {
      if (LAZY_CATS.includes(cat)) {
        const lazy = lazyOf(cat, season);
        const gol = !lazy ? null : season === portalSeason ? lazy.gol : (lazy.gol || {})[cat];
        return Array.isArray(gol) ? gol : [];
      }
      if (season !== portalSeason) {
        const raw = data.seasonRaw && Object.hasOwn(data.seasonRaw, season) ? data.seasonRaw[season] : null;
        const gol = raw && raw.gol ? raw.gol[cat] : null;
        return Array.isArray(gol) ? gol : [];
      }
      const gol = cat === 'benjamin' ? data.golBenj : cat === 'prebenjamin' ? data.golPrebenj : null;
      return Array.isArray(gol) ? gol : [];
    },
  };
  return model;
}

/* Procedencia de la clasificación: datos, no HTML.
 *   kind:   'oficial' (la de la fuente tal cual), 'calculada' (reconstruida con los resultados) o
 *           'corregida' (con los puntos corregidos), según standingsKind;
 *   source: el dominio de la fuente («futbolaspalmas.com»), o null sin URL;
 *   url:    la de la fuente, solo http o https, o null.
 * En una temporada pasada (historical) no hay enlace: la URL de la fuente es la de la actual. */
const SOURCE_KINDS = { reconstructed: 'calculada', corrected: 'corregida' };
export function sourceInfo(group, historical = false) {
  const kind = SOURCE_KINDS[group && group.standingsKind] || 'oficial';
  const m = historical ? null : String((group && group.url) || '').match(/^https?:\/\/(?:www\.)?([^/?#:@\s]+)/i);
  return { kind, source: m ? m[1].toLowerCase() : null, url: m ? group.url : null };
}

// «2025-2026» → «2025/26», la forma de las temporadas en pantalla; lo demás, tal cual.
export function seasonLabel(season) {
  return String(season ?? '').replace(/^(\d{4})-\d{2}(\d{2})$/, '$1/$2');
}

// La ronda de un partido en su grupo (la de su clave, match.roundKey), o null.
export function roundOf(group, match) {
  return (group.rounds || []).find((round) => round.key === match.roundKey) || null;
}

// La ronda `r` de un grupo: la de esa clave (Round.key) o, si no hay, la del mismo número
// («30» o «Jornada 30» en un enlace escrito a mano o antiguo; las claves '1'…'14' de PFV2). null si
// no hay ninguna. La usan el router (una jornada que la pantalla sabe leer no se quita) y Jornada.
export function findRound(group, r) {
  if (r == null || r === '') return null;
  const rounds = group.rounds || [];
  const exact = rounds.find((round) => round.key === r);
  if (exact) return exact;
  const n = jornadaNumber(r);
  return n === null ? null : rounds.find((round) => round.n === n) || null;
}

// (r, h, a) identifica un partido del grupo: en su ronda (findRound) y, si ahí no está, el único
// partido de h contra a del grupo (un enlace con otra jornada). null si no hay ninguno o hay dos.
// La usan el router y la pantalla Partido.
export function findMatch(group, { r, h, a } = {}) {
  const round = findRound(group, r);
  const inRound = round ? round.matches.find((m) => m.home === h && m.away === a) : null;
  if (inRound) return inRound;
  const all = (group.rounds || []).flatMap((x) => x.matches.filter((m) => m.home === h && m.away === a));
  return all.length === 1 ? all[0] : null;
}

// El grupo de una ruta: de la temporada (ligas y copas de la federación) o, si no está ahí, de los
// torneos (Cups de esa temporada, como la Maspalomas Cup). null si la temporada no está cargada o si no
// hay ningún grupo con ese id en ninguno de los dos sitios. Una sola regla para el router (qué rutas
// acepta) y la pantalla Partido (qué grupo pinta), para que no puedan divergir.
export function findGroup(model, season, id) {
  const group = model.group(season, id);
  if (group) return group;
  const cups = model.cups();
  return cups && cups.season === season ? cups.groups.find((g) => g.id === id) || null : null;
}

/* El acta de la federación de un partido («Alineaciones»): la
 * entrada de LINEUPS_<S> con el mismo criterio que timelineFor, la única cuya
 * (s, gr) es la del partido. null si no hay marcador, si no hay entrada o si
 * la entrada es de otro partido con la misma clave. */
export function actaFor(match, lineups) {
  if (match.hs == null || match.as == null || !lineups) return null;
  return entryForMatch(lineups[`${match.home}|${match.away}|${match.hs}-${match.as}`], match);
}

/* ── Ficha de Equipo: plantilla ── */

// Las actas de los partidos del equipo en el grupo, en orden de fecha: la entrada de su (s, gr)
// (actaFor, también dentro de las {dup}). Un acta con un lado vacío no cuenta para nadie: las 10
// de Goleta en A1 traen al rival en `home` y `away` vacío. `side` es el lado del equipo.
function teamActas(lineups, group, team) {
  const list = [];
  let skipped = 0;
  for (const match of chronologicalMatches(group)) {
    if (match.home !== team && match.away !== team) continue;
    const acta = actaFor(match, lineups);
    if (!acta) continue;
    const full = side => Array.isArray(acta[side]) && acta[side].length > 0;
    if (!full('home') || !full('away')) skipped += 1;
    else list.push({ match, acta, side: match.home === team ? 'home' : 'away' });
  }
  return { list, skipped };
}

// Las actas del grupo en esas alineaciones, con o sin el equipo (la plantilla solo sale si hay).
function groupActas(lineups, group) {
  let n = 0;
  for (const entry of Object.values(lineups || {})) {
    for (const item of entry && entry.dup ? entry.list || [] : [entry]) {
      if (item && item.s === group.season && item.gr === group.id) n += 1;
    }
  }
  return n;
}

// El cargo como lo escribe el acta, en palabras: «DEL. Campo» → «Delegado/a de campo», «2ºEntrenador»
// → «2.º entrenador/a», «ENTRENADOR EN PRACTICAS» → «Entrenador/a en prácticas».
const ROLES = [
  [/^del\.?\s*campo$/i, 'Delegado/a de campo'], [/^del\.?\s*equipo$/i, 'Delegado/a'],
  [/^entrenador$/i, 'Entrenador/a'], [/^2\s*[ºo.]*\s*entrenador$/i, '2.º entrenador/a'],
  [/^entrenador en pr[aá]cticas$/i, 'Entrenador/a en prácticas'], [/^[áa]rbitro\/a principal$/i, 'Árbitro/a'],
];
export function roleLabel(role) {
  const text = String(role || '').replace(/\s+/g, ' ').trim();
  const hit = ROLES.find(([re]) => re.test(text));
  if (hit) return hit[1];
  const lower = text.toLowerCase();
  return lower ? lower[0].toUpperCase() + lower.slice(1) : 'Cargo';
}
/* Cuerpo técnico de un equipo en su grupo, desde las actas (stH/stA: [[cargo, nombre]]; las que no los
 * traen, su entrenador y sus delegados): por cargo, el nombre más repetido (si empatan, el de la más
 * reciente) y en cuántas actas sale. [{ role, name, n }]: entrenador, 2.º entrenador, en prácticas,
 * delegados y el resto en el orden en que aparecen. */
const STAFF_ORDER = [/^entrenador$/i, /^2\s*[ºo.]*\s*entrenador$/i, /^entrenador en pr[aá]cticas$/i, /^del\.?\s*equipo$/i, /^del\.?\s*campo$/i];
export function teamStaff(lineups, { group, team }) {
  const { list } = teamActas(lineups, group, team);
  const roles = new Map();
  list.forEach(({ acta, side }, at) => {
    const home = side === 'home';
    let lines = home ? acta.stH : acta.stA;
    if (!Array.isArray(lines) || !lines.length) {
      const d = (home ? acta.delH : acta.delA) || {};
      lines = [['DEL. Campo', d.campo], ['DEL. Equipo', d.equipo], ['Entrenador', home ? acta.coachH : acta.coachA]]
        .filter(([, name]) => name);
    }
    for (const [role, name] of lines) {
      if (!role || !name) continue;
      const names = roles.get(role) || new Map();
      const seen = names.get(name) || { n: 0, last: -1 };
      names.set(name, { n: seen.n + 1, last: at });
      roles.set(role, names);
    }
  });
  const rank = (role) => { const i = STAFF_ORDER.findIndex((re) => re.test(String(role).trim())); return i < 0 ? STAFF_ORDER.length : i; };
  return [...roles.entries()]
    .map(([role, names], i) => {
      const [name, best] = [...names.entries()].sort((a, b) => b[1].n - a[1].n || b[1].last - a[1].last)[0];
      return { role, name, n: best.n, i };
    })
    .sort((a, b) => rank(a.role) - rank(b.role) || a.i - b.i)
    .map(({ role, name, n }) => ({ role, name, n }));
}

/* Plantilla de un equipo en su grupo, desde las actas de la federación (LINEUPS_<S>), nunca desde
 * PLAYERS_<S>: { rows, actas, skipped, groupActas }.
 * - rows: [{ name, dorsal, ap, st, g, y, rd }] (partidos, de titular, goles y tarjetas), por goles,
 *   partidos y nombre. El dorsal es el más repetido en sus actas y, si empatan, el de la más reciente;
 *   en A1, 42 jugadores llevan más de uno.
 * - actas: las del equipo que cuentan; skipped: las suyas con un lado vacío, que no cuentan;
 *   groupActas: las del grupo, de cualquier equipo. */
export function teamSquad(lineups, { group, team }) {
  const { list, skipped } = teamActas(lineups, group, team);
  const players = new Map();
  list.forEach(({ acta, side }, at) => {
    for (const p of acta[side]) {
      // Por la clave de su ficha: dos niños con el mismo nombre son dos filas. Sin clave, por el nombre.
      const key = p.id != null ? `id:${p.id}` : `n:${p.n}`;
      const row = players.get(key) || { name: p.n, dorsals: new Map(), ap: 0, st: 0, g: 0, y: 0, rd: 0 };
      if (row.id == null && p.id != null) row.id = p.id;
      row.ap += 1;
      if (p.r === 'starter') row.st += 1;
      row.g += p.g | 0;
      row.y += p.y | 0;
      row.rd += p.rd | 0;
      if (p.dn != null) row.dorsals.set(p.dn, { n: (row.dorsals.get(p.dn)?.n || 0) + 1, at });
      players.set(key, row);
    }
  });
  const dorsalOf = dorsals => [...dorsals].sort(([, a], [, b]) => b.n - a.n || b.at - a.at)[0]?.[0] ?? null;
  // id: la clave de su ficha de jugador, si el acta la trae.
  const rows = [...players.values()].map(({ name, id, dorsals, ap, st, g, y, rd }) => ({ name, ...(id != null ? { id } : {}), dorsal: dorsalOf(dorsals), ap, st, g, y, rd }));
  rows.sort((a, b) => b.g - a.g || b.ap - a.ap || playerName(a.name).localeCompare(playerName(b.name), 'es'));
  return { rows, actas: list.length, skipped, groupActas: groupActas(lineups, group) };
}

/* Los partidos de un jugador del equipo en el grupo, en orden de fecha, desde las mismas actas que
 * la plantilla: [{ match, side, goals }], con `match` el partido del modelo (su marcador y su enlace)
 * y `side` el lado de su equipo, para dar el marcador desde su equipo. Con `id` (la clave de su
 * ficha), los de esa ficha; sin ella, los de su nombre. */
export function playerMatches(lineups, { group, team, player, id = null }) {
  const his = id != null ? (x => x.id != null && String(x.id) === String(id)) : (x => x.n === player);
  return teamActas(lineups, group, team).list.flatMap(({ match, acta, side }) => {
    const p = acta[side].find(his);
    return p ? [{ match, side, goals: p.g | 0 }] : [];
  });
}

/* ¿Hay alguna tarjeta en las actas de la temporada? La columna de tarjetas de la plantilla solo sale
 * entonces; hoy la fuente no las recoge y no hay ninguna. */
export function anyCards(lineups) {
  return Object.values(lineups || {}).some(entry => (entry && entry.dup ? entry.list || [] : [entry])
    .some(acta => acta && [...(acta.home || []), ...(acta.away || [])].some(p => (p.y | 0) + (p.rd | 0) > 0)));
}

/* ── Explorar y Ligas ─────────────────────────────────────────────────────
 *
 * phaseLevel(group) → 1 | 2                 el nivel de su fase («la fase más alta»)
 * topPhase(entries) → entries               de unos { group, … }, los de la fase más alta
 * searchKey(text) → texto plegado            lo que compara el buscador
 * searchTeams(model, season, query) → { leagues: [{ name, cat, group }], cups: [{ name, cat, group }] }
 * competitions(model, season, { cat, island }) → [{ cat, key, label, kind: 'liga'|'copa', groups }]
 * groupSummary(group) → { label, teams, round, leader, champion }
 */

/* Nivel de la fase de un grupo: 2 para la Segunda Fase (con letra, de la A a la Z, o sin ella), la
 * Fase 2 de Fuerteventura, sus ligas Oro, Plata y Bronce y su Superliga (2017-18 y 2018-19), que se
 * juegan después de la primera fase; 1 para
 * todo lo demás. Es la regla de «la fase más alta» de mi equipo (myteam.js), del buscador y del orden
 * de las competiciones: vive aquí porque model.js no puede importar de myteam.js (sería un ciclo).
 * Memorizado por identidad del objeto Group: el valor sale solo del propio grupo (su fase, vía
 * competitionKey), y el WeakMap no retiene los grupos que ya no se usan. */
// Las fases de la Segunda Fase, sin letra y con cada letra en su orden ('segunda-a'…'segunda-z'): las
// que salen de la regla de PHASE_TABLE, la F de 2026-27 incluida.
const SECOND_PHASES = ['segunda-fase', ...[...'abcdefghijklmnopqrstuvwxyz'].map(letter => `segunda-${letter}`)];
// La fase de ascenso (cup 'ascenso': la juega el equipo al acabar su liga, que la tiene como su fase más
// alta, como la Segunda Fase) y la Fase 2 con subgrupo de infantil, cadete y juvenil ('fase-2-c', como
// 'fase-2') también son 2.
const PHASE_LEVEL = {
  ...Object.fromEntries(SECOND_PHASES.map(phase => [phase, 2])),
  'fase-2': 2, oro: 2, plata: 2, bronce: 2, superliga: 2, ascenso: 2,
};
const levelOf = ({ phase, cup }) => (phase
  ? PHASE_LEVEL[phase] ?? PHASE_LEVEL[phase.replace(/-[a-z]$/, '')]
  : PHASE_LEVEL[cup]) ?? 1;
const levels = new WeakMap();
export function phaseLevel(group) {
  if (!levels.has(group)) levels.set(group, levelOf(competitionKey(group, group.season)));
  return levels.get(group);
}

/* De una lista de { group, … }, los de la fase más alta (phaseLevel): la regla de los candidatos de mi
 * equipo y de su trayectoria (myteam.js), y del buscador de Explorar. */
export function topPhase(entries) {
  const top = Math.max(...entries.map(entry => phaseLevel(entry.group)));
  return entries.filter(entry => phaseLevel(entry.group) === top);
}

const ISLAND_ORDER = ['grancanaria', 'lanzarote', 'fuerteventura', 'interinsular'];
// Dentro de un nivel y una isla: la división, la fase y la copa, de la primera a la última de la
// temporada (la Liga Oro antes que la Plata; la Preferente antes que la Primera). La fuente ordena los
// grupos por su código (FB, FO, FP), y ese orden no sirve.
// Los niveles de infantil, cadete y juvenil, del más alto al más bajo (scripts/convenio.py), alrededor de
// los de siempre, que no cambian de orden entre sí.
const DIVISION_ORDER = ['division-de-honor', 'autonomica', 'interinsular', 'territorial', 'preferente', 'primera',
  'segunda', 'insular', 'insular-b', 'unica'];
const PHASE_ORDER = [...SECOND_PHASES, 'fase-2', 'superliga', 'oro', 'plata', 'bronce', 'primera-fase', 'fase-1', null];
// Las Eliminatorias, que reparten los puestos de la fase siguiente, antes que las copas de final de temporada.
// Las fases de ascenso, al acabar la liga, antes que ellas.
const CUP_ORDER = [null, 'ascenso', 'eliminatorias', 'campeones', 'insular', 'final', 'torneo', 'maspalomas'];
const rankOf = (list, value) => (list.includes(value) ? list.indexOf(value) : list.length);
// En infantil, cadete y juvenil hay muchas divisiones y varias islas por división: el nivel de la liga manda
// sobre la isla y sobre la fase (si no, la Insular de Gran Canaria saldría antes que la Interinsular, y la
// Segunda antes que la División de Honor). El nivel es el de DIVISION_ORDER y, dentro de una división, la
// Fase Oro antes y la Fase Plata y la Fase Bronce después (los niveles de scripts/ranking.py: Oro 1,30,
// Preferente 1,25 y Plata 1,15). Benjamín, prebenjamín y alevín siguen con su clave de siempre. Las copas de las
// nuevas (copas, ascensos, eliminatorias y finales, detrás de las ligas), en cambio, por isla y después por
// división, como las ligas de benjamín: cada isla tiene las suyas, y así las de Lanzarote no se cuelan entre las
// de Gran Canaria.
const LEVEL_FIRST_CATS = ['infantil', 'cadete', 'juvenil'];
const leagueTier = ck => rankOf(DIVISION_ORDER, ck.division) * 4 + ({ oro: 0, plata: 2, bronce: 3 }[ck.phase] ?? 1);
// Orden de nombres sin tildes ni mayúsculas, el mismo en todos los motores (sin datos de idioma).
function byName(a, b) {
  const x = foldText(a), y = foldText(b);
  return x < y ? -1 : x > y ? 1 : a < b ? -1 : a > b ? 1 : 0;
}
// Orden natural: las cifras como números («Grupo 2» antes que «Grupo 10»).
function naturalOrder(a, b) {
  const x = foldText(a).match(/\d+|\D+/g) || [];
  const y = foldText(b).match(/\d+|\D+/g) || [];
  for (let i = 0; i < Math.min(x.length, y.length); i++) {
    if (x[i] === y[i]) continue;
    if (/^\d/.test(x[i]) && /^\d/.test(y[i])) return Number(x[i]) - Number(y[i]);
    return x[i] < y[i] ? -1 : 1;
  }
  return x.length - y.length;
}
// El nombre de un grupo dentro de su competición: «Grupo 2», «Fase A» (la letra de la Copa de
// Campeones de 2024-25, que la fuente llama «Grupo 1»), «Copa Oro», «Liga Oro».
function shortLabel(group) {
  const c = classifyPhase(group, group.season);
  const own = c.group !== undefined ? c.group : String(group.name ?? '').trim();
  return own || String(group.name ?? '').trim() || group.id;
}

/* El texto que compara el buscador: sin tildes, en minúsculas y con cada tramo que no es letra o
 * cifra en un espacio («Las Mesas Hu.» → «las mesas hu»). */
export function searchKey(text) {
  return foldText(text).replace(/[^a-z0-9]+/g, ' ').trim();
}

/* ─── Buscador de jugadores ───
 * El índice va troceado por las dos primeras letras de cada palabra del nombre (data-buscar-<xy>.js,
 * generate_js.buscar_files): la búsqueda pide el trozo de su primera palabra, y por eso las palabras se
 * sacan EXACTAMENTE como _palabras y prefijos_de de Python (si no, una búsqueda iría a un fichero que no
 * es): NFD y fuera las marcas («ñ» → «n»), minúsculas, y lo que no es una letra de la a a la z separa
 * palabras. No cuentan las de una letra ni las partículas. Las pruebas comparan las dos con la misma tabla
 * y con nombres difíciles que calcula Python (test_rediseno_model_nombres.mjs). */
const NAME_PARTICLES = new Set(['de', 'del', 'la', 'las', 'los', 'y', 'da', 'do']);
const nameWords = text => String(text ?? '').normalize('NFD').replace(/\p{M}/gu, '').toLowerCase()
  .split(/[^a-z]+/).filter(Boolean);
const countedWords = text => nameWords(text).filter(w => w.length > 1 && !NAME_PARTICLES.has(w));

// Los prefijos de un nombre, cada uno una vez y en el orden en que salen: prefijos_de de Python.
export function playerPrefixes(name) {
  return [...new Set(countedWords(name).map(w => w.slice(0, 2)))];
}

// El trozo del índice de una búsqueda: el prefijo de su primera palabra que cuenta, o null sin ninguna.
export function playerSearchPrefix(q) {
  return playerPrefixes(q)[0] ?? null;
}

/* Los jugadores de un trozo del índice (entries: [[clave, nombre, último equipo, última temporada,
 * [años]]]) que casan con `q`: cada palabra de q que cuenta es el principio de alguna palabra del nombre,
 * en cualquier orden («garcia jo» encuentra «GARCÍA PÉREZ, JOSÉ»; «arcia», no). De la última temporada
 * más reciente a la más antigua y, dentro, por nombre. { total, list }: list, como mucho `limit`, de
 * { id, name, team, season, years }. Las palabras de cada nombre se sacan una vez por trozo (cada tecla
 * vuelve a buscar en el mismo). */
const playerWords = new WeakMap();
export function searchPlayers(entries, q, limit = 30) {
  const words = countedWords(q);
  const list = Array.isArray(entries) ? entries : [];
  if (!words.length || !list.length) return { total: 0, list: [] };
  if (!playerWords.has(list)) playerWords.set(list, list.map(e => (Array.isArray(e) ? nameWords(e[1]) : [])));
  const keyed = playerWords.get(list);
  const hits = list.filter((e, i) => Array.isArray(e) && words.every(w => keyed[i].some(n => n.startsWith(w))));
  const season = e => String(e[3] ?? '');
  hits.sort((a, b) => (season(a) < season(b) ? 1 : season(a) > season(b) ? -1 : 0) || byName(String(a[1] ?? ''), String(b[1] ?? '')));
  return {
    total: hits.length,
    list: hits.slice(0, limit).map(([id, name, team, last, years]) => ({ id, name, team, season: last, years: Array.isArray(years) ? years : [] })),
  };
}

/* Los equipos de una temporada o de los torneos, una sola vez: [{ name, key, bare, group }], de la
 * clasificación y del calendario de cada grupo, en el orden de los grupos. `key` es searchKey(name)
 * y `bare`, normalizeTeamName(name) (sin las siglas del club: «UD Las Mesas Huracán» → «las mesas
 * huracan»). Memorizado por la colección: el modelo memoriza sus Season y sus Cups. */
const teamLists = new WeakMap();
function teamList(collection) {
  if (!teamLists.has(collection)) {
    const out = [];
    for (const group of collection.groups) {
      const names = new Set(group.standings.map(row => row.team));
      for (const round of group.rounds) for (const m of round.matches) { names.add(m.home); names.add(m.away); }
      for (const name of names) {
        if (typeof name === 'string' && name.trim()) out.push({ name, key: searchKey(name), bare: normalizeTeamName(name), group });
      }
    }
    teamLists.set(collection, out);
  }
  return teamLists.get(collection);
}

/* Buscador de Explorar. Busca `query` por nombre normalizado, desde 2
 * letras, en los grupos de las dos categorías de la temporada y, si son de esa temporada, en los
 * torneos (model.cups()). Un nombre casa si contiene la búsqueda plegada (searchKey) o, sin las
 * siglas del club, la búsqueda sin ellas (normalizeTeamName: «ud las mesas» encuentra «Las Mesas Hu.»).
 * - leagues: los grupos de liga, uno por nombre y categoría, en el de la fase más alta (la regla de
 *   topPhase de mi equipo); dos grupos de esa fase con el mismo nombre son dos equipos (Santa Brígida en
 *   B1 y B2), y salen los dos. Abren #/equipo.
 * - cups: los grupos que no son de liga (Copa de Campeones, copas insulares y torneos), uno por nombre y
 *   grupo. Abren #/copa.
 * Orden: primero los nombres que empiezan por la búsqueda, después los que tienen
 * una palabra que empieza por ella y después el resto (searchKey: «la» pone «Las Mesas Hu.» antes que
 * «UD Las Mesas Huracán», y los dos antes que «Atalaya B»); dentro, por nombre; a igual nombre, de
 * benjamín a prebenjamín, y después en el orden de los grupos. */
export function searchTeams(model, season, query) {
  const key = searchKey(query);
  if (key.length < 2) return { leagues: [], cups: [] };
  const bare = normalizeTeamName(String(query ?? ''));
  const built = model.season(season);
  const cups = model.cups();
  const hits = [...(built ? teamList(built) : []), ...(cups && cups.season === season ? teamList(cups) : [])]
    .filter(entry => entry.key.includes(key) || (bare.length >= 2 && entry.bare.includes(bare)));
  const byTeam = new Map();
  for (const hit of hits) {
    if (hit.group.kind !== 'league') continue;
    const id = `${hit.group.cat}|${hit.name}`;
    byTeam.set(id, [...(byTeam.get(id) || []), hit]);
  }
  const leagues = [...byTeam.values()].flatMap(list => topPhase(list));
  const tier = entry => (entry.key.startsWith(key) ? 0 : ` ${entry.key}`.includes(` ${key}`) ? 1 : 2);
  const order = (a, b) => tier(a) - tier(b) || byName(a.name, b.name) || rankOf(CATEGORIES, a.group.cat) - rankOf(CATEGORIES, b.group.cat);
  const out = list => list.sort(order).map(({ name, group }) => ({ name, cat: group.cat, group }));
  return { leagues: out(leagues), cups: out(hits.filter(hit => hit.group.kind !== 'league')) };
}

/* Competiciones de una temporada: una entrada por categoría y clave
 * (Group.compKey), con su nombre (el label de competitionKey), si es liga o copa y sus grupos. Entran
 * los grupos de la temporada y, si son de esa temporada, los torneos.
 * - kind: 'copa' en la Copa de Campeones, las copas insulares y los torneos (competitionKey.cup); si
 *   no, 'liga'.
 * - Orden: benjamín y prebenjamín; en cada una, las ligas y después las copas; dentro, la fase más
 *   alta primero, después Gran Canaria, Lanzarote y Fuerteventura, y después la división, la fase y la
 *   copa (PHASE_ORDER…) y el nombre. En infantil, cadete y juvenil, las ligas por el nivel de la liga
 *   (leagueTier: División de Honor… Insular B), después la isla y después la fase; sus copas, por la isla
 *   y después por el nivel de la liga y la fase.
 * - Los grupos, en orden natural de su nombre («Grupo 2» antes que «Grupo 10»).
 * - cat e island filtran; sin ellos, todas. Una temporada sin cargar da []. */
export function competitions(model, season, { cat = null, island = null } = {}) {
  const built = model.season(season);
  const cups = model.cups();
  const groups = [...(built ? built.groups : []), ...(cups && cups.season === season ? cups.groups : [])];
  const entries = new Map();
  for (const group of groups) {
    if ((cat && group.cat !== cat) || (island && group.island !== island)) continue;
    const id = `${group.cat}|${group.compKey}`;
    if (!entries.has(id)) {
      const ck = competitionKey(group, group.season);
      entries.set(id, { ck, cat: group.cat, key: group.compKey, label: ck.label, kind: ck.cup ? 'copa' : 'liga', level: phaseLevel(group), groups: [] });
    }
    entries.get(id).groups.push(group);
  }
  const rank = e => (LEVEL_FIRST_CATS.includes(e.cat)
    ? (e.kind === 'liga'
      ? [rankOf(CATEGORIES, e.cat), 0, leagueTier(e.ck), rankOf(ISLAND_ORDER, e.ck.island), -e.level,
        rankOf(PHASE_ORDER, e.ck.phase), rankOf(CUP_ORDER, e.ck.cup)]
      : [rankOf(CATEGORIES, e.cat), 1, rankOf(ISLAND_ORDER, e.ck.island), leagueTier(e.ck), -e.level,
        rankOf(PHASE_ORDER, e.ck.phase), rankOf(CUP_ORDER, e.ck.cup)])
    : [rankOf(CATEGORIES, e.cat), e.kind === 'liga' ? 0 : 1, -e.level, rankOf(ISLAND_ORDER, e.ck.island),
      rankOf(DIVISION_ORDER, e.ck.division), rankOf(PHASE_ORDER, e.ck.phase), rankOf(CUP_ORDER, e.ck.cup)]);
  return [...entries.values()]
    .sort((a, b) => {
      const x = rank(a), y = rank(b);
      const i = x.findIndex((v, k) => v !== y[k]);
      return i >= 0 ? x[i] - y[i] : byName(a.label, b.label);
    })
    .map(e => ({
      cat: e.cat, key: e.key, label: e.label, kind: e.kind,
      groups: e.groups.map(g => [shortLabel(g), g]).sort((a, b) => naturalOrder(a[0], b[0]) || naturalOrder(a[1].id, b[1].id)).map(([, g]) => g),
    }));
}

/* Un grupo en una línea (Ligas y la Copa de Campeones de Explorar):
 * - label: su nombre dentro de la competición («Grupo 2», «Fase A», «Copa Oro», «Liga Oro»);
 * - teams: los equipos de su clasificación o, sin ella (los cuadros de la Maspalomas), los del calendario;
 * - round: la etiqueta de la ronda en curso que marca la fuente («Jornada 22», «Final»), o null;
 * - leader: el 1.º de la clasificación, en ligas y liguillas, si ya ha jugado; si no, null;
 * - champion: en un cuadro, el de bracket: quien pasó de su final; si no, null. Una sola
 *   regla para Copa, Ligas y Explorar. */
export function groupSummary(group) {
  const rounds = group.rounds || [];
  const standings = group.standings || [];
  const round = group.currentRound ? rounds.find(r => r.key === group.currentRound) : null;
  const inCalendar = new Set(rounds.flatMap(r => r.matches.flatMap(m => [m.home, m.away])).filter(Boolean));
  const first = standings[0];
  return {
    label: shortLabel(group),
    teams: standings.length || inCalendar.size,
    round: round ? round.label : null,
    leader: group.kind !== 'cup-bracket' && first && first.pj > 0 ? first.team : null,
    champion: group.kind === 'cup-bracket' ? bracket(group).champion : null,
  };
}

/* Los grupos hermanos de un grupo de liga (la tira de grupos de Tabla y Jornada): los de liga de su
 * misma competición (compKey) y categoría en su temporada, en el orden de Ligas (competitions: orden
 * natural, «Grupo 2» antes que «Grupo 10»). Sirve para cualquier categoría de CATEGORIES.
 *   → { entry: { cat, key, label }, list: Group[] } (el grupo, dentro de list), o null si el grupo no es
 *     de liga o su competición no tiene al menos dos. */
export function siblingGroups(model, group) {
  if (!group || group.kind !== 'league') return null;
  const entry = competitions(model, group.season, { cat: group.cat }).find(e => e.key === group.compKey);
  const list = entry ? entry.groups.filter(g => g.kind === 'league') : [];
  if (list.length < 2 || !list.some(g => g.id === group.id)) return null;
  return { entry: { cat: entry.cat, key: entry.key, label: entry.label }, list };
}

/* La jornada que enseña «Todos los grupos» de una competición (Jornada sin `g`): el número de la de
 * defaultRound del grupo de mi equipo (mineId) si está en la lista; si no, el más repetido entre las de
 * defaultRound de sus grupos y, a igualdad, el menor. Se alinea por número porque las claves cambian de
 * un grupo a otro («Jornada 4» y «4»). null si ningún grupo tiene jornadas numeradas. */
export function competitionRound(groups, todayISO, mineId = null) {
  const mine = (groups || []).find(g => g.id === mineId);
  const own = mine ? defaultRound(mine, todayISO) : null;
  if (own && own.n !== null) return own.n;
  const freq = new Map();
  for (const g of groups || []) {
    const n = defaultRound(g, todayISO)?.n;
    if (n != null) freq.set(n, (freq.get(n) || 0) + 1);
  }
  let best = null;
  for (const [n, count] of freq) {
    if (best === null || count > freq.get(best) || (count === freq.get(best) && n < best)) best = n;
  }
  return best;
}

/* «Comparar grupos» de Ligas, la comparativa de prebenjamín para cualquier competición: la clasificación
 * oficial de sus grupos de liga en una sola tabla, por puntos por partido (pts / pj; 0 sin partidos) y, a
 * igualdad, por puntos, diferencia de goles y nombre. Los retirados, al final. Los grupos que no son de liga
 * no entran.
 * → [{ team, groupId, groupLabel, pj, pts, ppj, dg, retired }], con groupLabel el de groupSummary. */
export function compareGroups(groups) {
  const rows = (groups || []).filter(group => group.kind === 'league').flatMap(group => {
    const groupLabel = shortLabel(group);
    return group.standings.map(row => {
      const pj = row.pj ?? 0;
      const pts = row.pts ?? 0;
      return { team: row.team, groupId: group.id, groupLabel, pj, pts, ppj: pj ? pts / pj : 0, dg: row.dg ?? 0, retired: Boolean(row.retired) };
    });
  });
  return rows.sort((a, b) => (a.retired - b.retired) || (b.ppj - a.ppj) || (b.pts - a.pts) || (b.dg - a.dg) || byName(a.team, b.team));
}

// ─── Copa: el cuadro ──────────────────────────────────────────────────────

/* El cuadro de una copa o de un torneo: sus rondas, con quién pasó cada partido, y el campeón.
 * Quién pasó sale del propio cuadro cuando lo dice: el único de los dos que juega la ronda
 * siguiente. Si no lo dice (la última ronda, o una siguiente en la que no está ninguno), sale de
 * Match.advancer: el marcador o la columna de penaltis. Si el cuadro contradice
 * al marcador (sigue el que perdió), `conflict`: en 2024-25 BCC1 pasa dos veces, y la pantalla dice
 * las dos cosas. El campeón es quien pasó de la final (la última ronda, «Final», con un
 * solo partido), o null si aún no tiene resultado. null si el grupo no es un cuadro.
 *   → { rounds: [{ key, label, dateFrom, matches: [{ match, advancer, conflict }] }], champion } */
export function bracket(group) {
  if (!group || group.kind !== 'cup-bracket') return null;
  const rounds = group.rounds.map((round, i) => {
    const next = group.rounds[i + 1];
    const later = new Set(next ? next.matches.flatMap(m => [m.home, m.away]) : []);
    return {
      key: round.key,
      label: round.label,
      dateFrom: round.dateFrom,
      matches: round.matches.map(match => {
        const home = later.has(match.home);
        const away = later.has(match.away);
        const seen = home === away ? null : home ? 'home' : 'away';
        const byScore = playedMatch(match) && match.hs !== match.as ? (match.hs > match.as ? 'home' : 'away') : null;
        return { match, advancer: seen || match.advancer, conflict: Boolean(seen && byScore && seen !== byScore) };
      }),
    };
  });
  const last = rounds[rounds.length - 1];
  const final = last && last.label === 'Final' && last.matches.length === 1 ? last.matches[0] : null;
  return { rounds, champion: final && final.advancer ? final.match[final.advancer] : null };
}

/* ── Récords de una temporada ────────────────────────────────────────────
 * Con el modelo y nunca con data-stats.js: solo el modelo tiene las temporadas pasadas y aplica los
 * mínimos. Cuentan los grupos de liga de la categoría (sin copas ni torneos, que no son la temporada
 * de liga), y de ellos, los partidos con marcador. `season` es un Season del modelo.
 *   totals:      { matches, goals, avg } (avg null sin partidos);
 *   biggestWin:  el Match de mayor diferencia; a igualdad, el de más goles y después el primero en
 *                el orden de los grupos, las jornadas y las filas;
 *   mostGoals:   el Match con más goles; a igualdad, el primero en ese orden;
 *   bestAttack y bestDefense: { team, groupId, pj, gf, gc }, de la clasificación, con PJ ≥ 10 y sin
 *                retirados: más goles a favor (a igualdad, menos PJ) y menos en contra (a igualdad,
 *                más PJ); después, el orden de los grupos y de la clasificación;
 *   bestHome y bestAway: los 3 mejores por puntos por partido con 5 partidos o más en casa o fuera
 *                (homeAwayTable), { team, groupId, pj, pts, ppj, g, e, p, gf, gc }; a igual ppj, más
 *                puntos, diferencia y goles a favor, y el orden de los grupos y de su tabla;
 *   streaks:     bestStreaks(season, cat).
 * Sin nada que cumpla un mínimo, null (o [] en bestHome y bestAway). */
export const RECORD_MIN_PJ = 10;
export const RECORD_MIN_SIDE = 5;

export function seasonRecords(season, cat) {
  const groups = season.groups.filter(group => group.cat === cat && group.kind === 'league');
  let matches = 0, goals = 0, biggestWin = null, mostGoals = null;
  for (const group of groups) {
    for (const round of group.rounds) {
      for (const m of round.matches) {
        if (!playedMatch(m)) continue;
        matches += 1;
        goals += m.hs + m.as;
        const diff = Math.abs(m.hs - m.as);
        const best = biggestWin && Math.abs(biggestWin.hs - biggestWin.as);
        if (!biggestWin || diff > best || (diff === best && m.hs + m.as > biggestWin.hs + biggestWin.as)) biggestWin = m;
        if (!mostGoals || m.hs + m.as > mostGoals.hs + mostGoals.as) mostGoals = m;
      }
    }
  }
  const rows = groups.flatMap(group => group.standings
    .filter(row => !row.retired && row.pj != null && row.pj >= RECORD_MIN_PJ && row.gf != null && row.gc != null)
    .map(row => ({ team: row.team, groupId: group.id, pj: row.pj, gf: row.gf, gc: row.gc })));
  let bestAttack = null, bestDefense = null;
  for (const row of rows) {
    if (!bestAttack || row.gf > bestAttack.gf || (row.gf === bestAttack.gf && row.pj < bestAttack.pj)) bestAttack = row;
    if (!bestDefense || row.gc < bestDefense.gc || (row.gc === bestDefense.gc && row.pj > bestDefense.pj)) bestDefense = row;
  }
  const bestSide = side => groups
    .flatMap((group, gi) => homeAwayTable(group, side)
      .filter(row => !row.retired && row.pj >= RECORD_MIN_SIDE)
      .map(row => ({ gi, pos: row.pos, team: row.team, groupId: group.id, pj: row.pj, pts: row.pts, ppj: row.pts / row.pj, g: row.g, e: row.e, p: row.p, gf: row.gf, gc: row.gc })))
    .sort((a, b) => b.ppj - a.ppj || b.pts - a.pts || (b.gf - b.gc) - (a.gf - a.gc) || b.gf - a.gf || a.gi - b.gi || a.pos - b.pos)
    .slice(0, 3)
    .map(({ gi, pos, ...row }) => row);
  return {
    totals: { matches, goals, avg: matches ? goals / matches : null },
    biggestWin,
    mostGoals,
    bestAttack,
    bestDefense,
    bestHome: bestSide('casa'),
    bestAway: bestSide('fuera'),
    streaks: bestStreaks(season, cat),
  };
}
