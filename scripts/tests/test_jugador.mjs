// La ficha de jugador (#/jugador?id) y los jugadores seguidos: followed.js, la pantalla, la ruta y
// los enlaces desde la plantilla y el acta. Una ficha por niño: su clave es la de su
// identidad principal (el id de la federación o «n» + 9 cifras en base 36) y las demás son alias.
import { test } from 'node:test';
import { strict as assert } from 'node:assert';
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { ctxFor, datasetsFor } from './fixtures/rediseno/screens.mjs';
import { memoryStorage } from './fixtures/rediseno/fake-browser.mjs';
import { FOLLOWED_KEY, clearStore } from '../../src/store.js';
import { MAX_FOLLOWED, cleanFollowed, isFollowed, loadFollowed, saveFollowed, toggleFollowed } from '../../src/followed.js';
import { screen, followedBlock, birthLabel } from '../../src/screen-jugador.js';
import { resolveParams } from '../../src/router.js';
import { parseRoute, playerHref } from '../../src/links.js';
import { jugadoresShard } from '../../src/state.js';
import { birthText, categoryName, playerMatches, teamSquad, timelineFor } from '../../src/model.js';
import { screen as partido } from '../../src/screen-partido.js';

const s = (h) => String(h);
const ID = '55181078';
const SIN_ID = 'n0k3z9q2ab';
// Un trozo de data-jugadores-<k>.js con la forma de generate_js.jugadores_files.
const SHARD = {
  p: {
    [ID]: { n: 'SERRANO DOMINGUEZ, LEYRE', c: [
      ['2024-2025', 'PGC2', 'Las Mesas Hu.', 12, 10, 3, 1, 0],
      ['2025-2026', 'PG2', 'Las Mesas Hu.', 20, 18, 7, 0, 0],
      ['2025-2026', 'BCB1', 'Las Mesas Hu.', 2, 2, 0, 0, 0],
    ] },
  },
  g: {
    '2024-2025/PGC2': ['prebenjamin', 'Grupo 2', 'Gran Canaria', 'grancanaria'],
    '2025-2026/PG2': ['prebenjamin', 'Grupo 2', 'Gran Canaria', 'grancanaria'],
  },
};
const ctxWith = (params, { shard = SHARD, followed = [] } = {}) => {
  const datasets = datasetsFor();
  datasets.jugadores = { [jugadoresShard(ID)]: shard };
  return { ...ctxFor('jugador', params, { datasets }), followed };
};

test('followed: limpia, alterna (el nuevo el primero), guarda en su clave y «Borrar datos» la borra', () => {
  assert.deepEqual(cleanFollowed([{ id: 1, n: 'A' }, { id: '1', n: 'B' }, { id: 'x', n: 'C' }, { id: '2', n: '' }, null]), [{ id: '1', n: 'A' }]);
  // Una clave sin id de la federación también se sigue; una que no es clave, no.
  assert.deepEqual(cleanFollowed([{ id: SIN_ID, n: 'A' }, { id: 'n12', n: 'B' }, { id: 'NABCDEFGHI', n: 'C' }]), [{ id: SIN_ID, n: 'A' }]);
  assert.deepEqual(toggleFollowed([], { id: SIN_ID, n: 'A' }), [{ id: SIN_ID, n: 'A' }]);
  let list = toggleFollowed([], { id: ID, n: 'SERRANO DOMINGUEZ, LEYRE' });
  list = toggleFollowed(list, { id: '7', n: 'OTRO, NIÑO' });
  assert.deepEqual(list.map(p => p.id), ['7', ID]);
  assert.ok(isFollowed(list, Number(ID)));
  assert.deepEqual(toggleFollowed(list, { id: '7', n: 'OTRO, NIÑO' }).map(p => p.id), [ID]);
  const many = Array.from({ length: MAX_FOLLOWED + 3 }, (_, i) => ({ id: String(i), n: `N${i}` }));
  assert.equal(cleanFollowed(many).length, MAX_FOLLOWED);
  const storage = memoryStorage();
  assert.deepEqual(loadFollowed(storage), []);
  assert.equal(saveFollowed(storage, list), true);
  assert.deepEqual(loadFollowed(storage), list);
  storage.setItem(FOLLOWED_KEY, '{roto');
  assert.deepEqual(loadFollowed(storage), []);
  saveFollowed(storage, list);
  clearStore(storage);
  assert.equal(storage.getItem(FOLLOWED_KEY), null);
  const blocked = { getItem() { throw new Error('SecurityError'); }, setItem() { throw new Error('SecurityError'); } };
  assert.deepEqual(loadFollowed(blocked), []);
  assert.equal(saveFollowed(blocked, list), false);
});

// La ruta acepta cualquier clave pública (el id de la federación o la clave propia de una ficha).
test('ruta: #/jugador?id con una clave (un número o «n» + 9 cifras en base 36); cualquier otra cosa se queda sin id', () => {
  assert.equal(playerHref(ID), `#/jugador?id=${ID}`);
  assert.equal(playerHref(SIN_ID), `#/jugador?id=${SIN_ID}`);
  assert.equal(playerHref(Number(ID)), `#/jugador?id=${ID}`);
  for (const bad of [null, undefined, '', 'abc', '12x', 'n12345678', 'n1234567890', 'N0ABCDEFGH', 'n0abcdefg_', ' 7']) {
    assert.equal(playerHref(bad), null, String(bad));
  }
  assert.deepEqual(parseRoute(playerHref(ID)), { screen: 'jugador', params: { id: ID } });
  assert.deepEqual(parseRoute(playerHref(SIN_ID)), { screen: 'jugador', params: { id: SIN_ID } });
  const ctx = ctxWith({ id: ID });
  assert.deepEqual(resolveParams({ screen: 'jugador', params: { id: ID, s: '2024-2025' } }, ctx), { params: { id: ID } });
  assert.deepEqual(resolveParams({ screen: 'jugador', params: { id: SIN_ID } }, ctx), { params: { id: SIN_ID } });
  for (const bad of ['12x', 'n12345678', 'NABCDEFGHI']) {
    assert.deepEqual(resolveParams({ screen: 'jugador', params: { id: bad } }, ctx), { params: {} }, bad);
  }
});

test('ficha: nombre, resumen, «Seguir» y su trayectoria de la temporada más reciente a la más antigua', () => {
  const out = s(screen.render(ctxWith({ id: ID })));
  assert.match(out, /<h1>Leyre Serrano Dominguez<\/h1>/);
  assert.match(out, /2 temporadas · 34 partidos · 10 goles/);
  assert.match(out, /data-action="seguir-jugador" aria-pressed="false">Seguir</);
  // Cada temporada, con sus totales (todas sus filas).
  const seasons = [...out.matchAll(/<h3 class="traj-season">([^<]+)<\/h3>/g)].map(m => m[1]);
  assert.deepEqual(seasons, ['2025/26 · 22 partidos · 7 goles', '2024/25 · 12 partidos · 3 goles']);
  // Cada fila, a la ficha de su equipo en su grupo; el grupo con su nombre de la app (o su código sin él).
  assert.match(out, /href="#\/equipo\?s=2025-2026&amp;g=PG2&amp;t=Las%20Mesas%20Hu\."/);
  assert.match(out, /<span class="traj-group">Prebenjamín, Grupo 2 de Gran Canaria · 18 de titular<\/span>/);
  assert.match(out, /<span class="traj-group">BCB1 · 2 de titular<\/span>/);
  assert.match(out, /Grupo 2 de Gran Canaria · 10 de titular · 1 amarilla</);
  assert.match(out, /<span class="traj-pts">20 partidos<\/span>/);
  assert.match(out, /<span class="traj-pos">sin goles<\/span>/);
  assert.match(s(screen.render(ctxWith({ id: ID }, { followed: [{ id: ID, n: 'X' }] }))), /aria-pressed="true">Siguiendo</);
});

test('ficha: sin id, sin el trozo (error con «Reintentar») o sin el jugador en las actas', () => {
  assert.match(s(screen.render(ctxWith({}))), /Abre la ficha de un jugador/);
  assert.match(s(screen.render(ctxWith({ id: ID }, { shard: null }))), /data-action="retry"/);
  assert.match(s(screen.render(ctxWith({ id: '16' }))), /No encontramos a ese jugador/);
});

test('needs: pide el trozo de su id una vez; con él ya cargado, nada', async () => {
  const datasets = {};
  assert.deepEqual(screen.needs({}, datasets), []);
  const fetched = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    fetched.push(String(url));
    return { ok: true, status: 200, text: async () => `const JUGADORES_${jugadoresShard(ID)} = ${JSON.stringify(SHARD)};\n` };
  };
  try {
    await Promise.all(screen.needs({ id: ID }, datasets));
  } finally {
    globalThis.fetch = realFetch;
  }
  assert.equal(fetched.length, 1);
  assert.match(fetched[0], new RegExp(`data-jugadores-${jugadoresShard(ID)}\\.js`));
  assert.deepEqual(datasets.jugadores[jugadoresShard(ID)], SHARD);
  assert.deepEqual(screen.needs({ id: ID }, datasets), []);
});

test('mount: «Seguir» pasa el jugador a nav.toggleFollow', () => {
  const ctx = ctxWith({ id: ID });
  let listener = null;
  const button = { getAttribute: () => 'seguir-jugador' };
  const section = {
    matches: () => true,
    contains: () => true,
    addEventListener: (type, fn) => { listener = fn; },
  };
  const calls = [];
  screen.mount(section, ctx, { toggleFollow: (p) => calls.push(p) });
  listener({ target: { closest: () => button } });
  assert.deepEqual(calls, [{ id: ID, n: 'SERRANO DOMINGUEZ, LEYRE' }]);
});

test('Mi equipo: los jugadores seguidos, cada uno con su ficha; sin ninguno, nada', () => {
  assert.equal(s(followedBlock({ followed: [] })), '');
  const out = s(followedBlock({ followed: [{ id: ID, n: 'SERRANO DOMINGUEZ, LEYRE' }] }));
  assert.match(out, /Jugadores que sigues/);
  assert.match(out, new RegExp(`href="#/jugador\\?id=${ID}"`));
  assert.match(out, /Leyre Serrano Dominguez/);
});

test('plantilla: la fila del jugador lleva su id de la federación si el acta lo trae', () => {
  const match = { home: 'A', away: 'B', hs: 1, as: 0, roundKey: 'Jornada 1', season: '2025-2026', groupId: 'PG2', dateISO: '2025-10-04' };
  const group = { id: 'PG2', season: '2025-2026', rounds: [{ key: 'Jornada 1', matches: [match] }] };
  const lineups = { 'A|B|1-0': { s: '2025-2026', gr: 'PG2', home: [{ n: 'X, Y', id: 7, dn: 3, r: 'starter', g: 1 }], away: [{ n: 'Z, W', dn: 4, r: 'starter', g: 0 }], events: [] } };
  assert.deepEqual(teamSquad(lineups, { group, team: 'A' }).rows, [{ name: 'X, Y', id: 7, dorsal: 3, ap: 1, st: 1, g: 1, y: 0, rd: 0 }]);
  assert.deepEqual(teamSquad(lineups, { group, team: 'B' }).rows, [{ name: 'Z, W', dorsal: 4, ap: 1, st: 1, g: 0, y: 0, rd: 0 }]);
});

// ── claves, alias y lo que la ficha dice de cada fila ──────────────────────────────────────

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..', '..');

// TABLA_CLAVES de scripts/tests/test_identidad.py: la clave que da identidad.clave_publica y su trozo de 64.
const TABLA_CLAVES = [
  ['153432', 24], ['55329034', 10], ['214080', 0], ['1000017', 17], ['nisxwgmjvp', 37], ['ns8zin819i', 38],
  ['nphzk2mnyf', 7], ['njkibiyk9d', 17], ['n22zp0f76w', 40], ['n1ddjsy73e', 42], ['nb6t8ejz2s', 20],
  ['n8qeq0zomr', 51], ['nccuo4q7lp', 61], ['ni6iou2qm2', 58], ['nc7n9df8hm', 58], ['npp634adwo', 40],
  ['n06wbfdyqg', 24], ['nogme3ruur', 51], ['nib8aqb17c', 24], ['njzprohv7i', 62], ['nlaihmii3x', 45],
  ['ns9cly007v', 27],
];

test('jugadoresShard da lo mismo que identidad.trozo: la tabla de las pruebas de Python', () => {
  for (const [clave, k] of TABLA_CLAVES) {
    assert.equal(jugadoresShard(clave), k, clave);
    assert.equal(playerHref(clave), `#/jugador?id=${clave}`);
  }
});

test('jugadoresShard da lo mismo que identidad.trozo con 200 claves de identidad.clave_publica', () => {
  // 100 sin id (nombre, equipo, año inventados) y 100 ids de la federación: las calcula Python.
  const code = [
    'import json, sys', `sys.path.insert(0, ${JSON.stringify(join(ROOT, 'scripts'))})`,
    'from identidad import clave_publica, trozo',
    'claves = [clave_publica(None, f"APELLIDO{i} OTRO, NOMBRE{i % 7}", f"Equipo {i % 13}", 2019 + i % 8) for i in range(100)]',
    'claves += [clave_publica(37 + i * 104729 + i * i * 7919, "", "", 0) for i in range(100)]',
    'print(json.dumps([[c, trozo(c, 64)] for c in claves]))',
  ].join('\n');
  const run = spawnSync('python3', ['-c', code], { encoding: 'utf8', timeout: 60000 });
  assert.equal(run.status, 0, run.stderr);
  const pares = JSON.parse(run.stdout);
  assert.equal(pares.length, 200);
  assert.equal(new Set(pares.map(([c]) => c)).size, 200);
  for (const [clave, k] of pares) {
    assert.match(clave, /^(?:\d+|n[0-9a-z]{9})$/);
    assert.equal(jugadoresShard(clave), k, clave);
  }
});

// Una ficha unida, con su alias en otro trozo: la del id de la federación (ID), que fue SIN_ID la temporada
// anterior (unida por nombre) y que tuvo otro id de un solo uso (ALIAS_UN_USO, unido por equipo). UNIDA es
// como la publicaban los datos de antes (una fila por identidad, grupo y equipo); UNIDA_HOY, como hoy
// (generate_js._juntar_filas: una por temporada, grupo y equipo, con los partidos unidos).
const ALIAS_UN_USO = '55181090';
const OTRA = 'n0k3z9q2b0';
const UNIDA = {
  n: 'SERRANO DOMINGUEZ, LEYRE',
  c: [
    ['2024-2025', 'PGC2', 'Las Mesas Hu.', 12, 10, 3, 1, 0, 1, 'n'],
    ['2025-2026', 'PG2', 'Las Mesas Hu.', 20, 18, 7, 0, 0],
    ['2025-2026', 'PG2', 'Las Mesas Hu.', 1, 0, 1, 0, 0, 1, 'e'],
    ['2025-2026', 'BCB1', 'Las Mesas Hu.', 2, 2, 0, 0, 0, 1, 'c'],
  ],
  h: [[OTRA, 'Guayarmina', '2025-2026'], ['900001', 'UD Guía', '2023-2024']],
  al: [SIN_ID, ALIAS_UN_USO],
};
const UNIDA_HOY = {
  ...UNIDA,
  c: [
    ['2024-2025', 'PGC2', 'Las Mesas Hu.', 12, 10, 3, 1, 0, 1, 'n', 12],
    ['2025-2026', 'PG2', 'Las Mesas Hu.', 21, 18, 8, 0, 0, 1, 'e', 1],
    ['2025-2026', 'BCB1', 'Las Mesas Hu.', 2, 2, 0, 0, 0, 1, 'c', 2],
  ],
};
const shardsWith = (entries) => {
  const out = {};
  const put = (k) => (out[k] = out[k] || { p: {}, a: {}, g: SHARD.g });
  for (const [clave, entry] of Object.entries(entries)) {
    put(jugadoresShard(clave)).p[clave] = entry;
    for (const alias of entry.al || []) put(jugadoresShard(alias)).a[alias] = clave;
  }
  return out;
};
const ctxShards = (params, shards, followed = []) => {
  const datasets = datasetsFor();
  datasets.jugadores = shards;
  return { ...ctxFor('jugador', params, { datasets }), followed };
};

test('los alias de la prueba caen en otro trozo que su ficha', () => {
  assert.notEqual(jugadoresShard(SIN_ID), jugadoresShard(ID));
  assert.notEqual(jugadoresShard(ALIAS_UN_USO), jugadoresShard(ID));
});

// Las filas de la trayectoria: [equipo, detalle, goles, partidos] de cada una (el «Resumen» usa las mismas
// clases: lo de después de «Trayectoria»).
const careerRows = (out) => [...out.slice(out.indexOf('Trayectoria')).matchAll(
  /<a class="traj-row" href="#\/equipo[^"]*"><span class="traj-team">([^<]+)<\/span><span class="traj-group">([^<]+)<\/span><span class="traj-pos">([^<]+)<\/span><span class="traj-pts">([^<]+)<\/span><\/a>/g)].map(m => m.slice(1));

test('ficha unida: una fila por temporada, grupo y equipo, que dice la unión una vez; con los datos de hoy y con los de antes, igual; las otras fichas del mismo nombre al pie', () => {
  const out = s(screen.render(ctxShards({ id: ID }, shardsWith({ [ID]: UNIDA_HOY }))));
  assert.match(out, /<h1>Leyre Serrano Dominguez<\/h1>/);
  assert.match(out, /2 temporadas · 35 partidos · 11 goles/);
  assert.match(out, /<h3 class="traj-season">2025\/26 · 23 partidos · 8 goles<\/h3>/);
  // Con partidos de la principal y de una unida, cuántos son los unidos; todos unidos, como siempre.
  assert.deepEqual(careerRows(out), [
    ['Las Mesas Hu.', 'Prebenjamín, Grupo 2 de Gran Canaria · 18 de titular · 1 partido unido por nombre (mismo equipo y temporada)', '8 goles', '21 partidos'],
    ['Las Mesas Hu.', 'BCB1 · 2 de titular · unido por nombre (mismo club)', 'sin goles', '2 partidos'],
    ['Las Mesas Hu.', 'Prebenjamín, Grupo 2 de Gran Canaria · 10 de titular · 1 amarilla · unido por nombre', '3 goles', '12 partidos'],
  ]);
  // Los datos de antes (una fila por identidad): la web nueva los junta igual (durante un despliegue conviven).
  assert.equal(s(screen.render(ctxShards({ id: ID }, shardsWith({ [ID]: UNIDA })))), out);
  assert.doesNotMatch(out, /En las actas figura solo con este nombre/);
  // Al pie, las otras fichas del mismo nombre: cada una a su ficha, con su último equipo y temporada.
  const at = out.indexOf('Otras fichas con este mismo nombre');
  assert.ok(at > out.indexOf('Trayectoria'));
  const foot = out.slice(at);
  assert.match(foot, new RegExp(`<a class="traj-row" href="#/jugador\\?id=${OTRA}"><span class="traj-team">Guayarmina</span><span class="traj-group">2025/26</span></a>`));
  assert.match(foot, /<a class="traj-row" href="#\/jugador\?id=900001"><span class="traj-team">UD Guía<\/span><span class="traj-group">2023\/24<\/span><\/a>/);
});

test('ficha sin ningún id: «En las actas figura solo con este nombre.»; sin homónimos, sin el bloque del pie', () => {
  const entry = { n: 'RUIZ, LEO', c: [['2025-2026', 'PG2', 'Las Mesas Hu.', 3, 3, 1, 0, 0]], s: 1 };
  const out = s(screen.render(ctxShards({ id: SIN_ID }, shardsWith({ [SIN_ID]: entry }))));
  assert.match(out, /<h1>Leo Ruiz<\/h1>/);
  assert.match(out, /<p class="notice">En las actas figura solo con este nombre\.<\/p>/);
  assert.doesNotMatch(out, /Otras fichas con este mismo nombre/);
  assert.doesNotMatch(out, /unido por nombre/);
});

test('un alias abre la ficha a la que lleva (la URL no cambia) y el «Seguir» de esa ficha sigue al alias guardado', () => {
  const shards = shardsWith({ [ID]: UNIDA });
  for (const alias of [SIN_ID, ALIAS_UN_USO]) {
    const out = s(screen.render(ctxShards({ id: alias }, shards)));
    assert.match(out, /<h1>Leyre Serrano Dominguez<\/h1>/, alias);
    assert.match(out, /aria-pressed="false">Seguir</);
  }
  // Seguido con la clave antigua (hoy alias): sale como seguido abriéndolo por su clave o por el alias…
  const followed = [{ id: SIN_ID, n: 'SERRANO DOMINGUEZ, LEYRE' }];
  for (const id of [ID, SIN_ID, ALIAS_UN_USO]) {
    assert.match(s(screen.render(ctxShards({ id }, shards, followed))), /aria-pressed="true">Siguiendo</, id);
  }
  // …y dejar de seguirlo quita esa entrada, no añade otra.
  const calls = [];
  let listener = null;
  const section = { matches: () => true, contains: () => true, addEventListener: (type, fn) => { listener = fn; } };
  screen.mount(section, ctxShards({ id: ID }, shards, followed), { toggleFollow: (p) => calls.push(p) });
  listener({ target: { closest: () => ({}) } });
  assert.deepEqual(calls, [{ id: SIN_ID, n: 'SERRANO DOMINGUEZ, LEYRE' }]);
  assert.deepEqual(toggleFollowed(followed, calls[0]), []);
  // Sin seguir, abierto por un alias: se sigue la ficha por su clave.
  calls.length = 0;
  screen.mount(section, ctxShards({ id: ALIAS_UN_USO }, shards), { toggleFollow: (p) => calls.push(p) });
  listener({ target: { closest: () => ({}) } });
  assert.deepEqual(calls, [{ id: ID, n: 'SERRANO DOMINGUEZ, LEYRE' }]);
  // En Mi equipo, el seguido con el alias lleva a su ficha por el alias.
  assert.match(s(followedBlock({ followed })), new RegExp(`href="#/jugador\\?id=${SIN_ID}"`));
});

test('needs con un alias: pide su trozo y después el de la ficha a la que lleva; un alias a nada, «No encontramos»', async () => {
  // Otra ficha que la de arriba: ensureJugadores guarda cada trozo ya pedido (el de ID lo pidió otra prueba).
  const FICHA = '55181081';
  const shards = shardsWith({ [FICHA]: { ...UNIDA, al: [SIN_ID] } });
  const datasets = {};
  const fetched = [];
  const realFetch = globalThis.fetch;
  globalThis.fetch = async (url) => {
    fetched.push(String(url));
    const k = Number(String(url).match(/data-jugadores-(\d+)\.js/)[1]);
    return { ok: true, status: 200, text: async () => `const JUGADORES_${k} = ${JSON.stringify(shards[k] || { p: {}, a: {}, g: {} })};\n` };
  };
  try {
    await Promise.all(screen.needs({ id: SIN_ID }, datasets));
  } finally {
    globalThis.fetch = realFetch;
  }
  assert.notEqual(jugadoresShard(SIN_ID), jugadoresShard(FICHA));
  assert.deepEqual(fetched.map(u => Number(u.match(/data-jugadores-(\d+)\.js/)[1])), [jugadoresShard(SIN_ID), jugadoresShard(FICHA)]);
  assert.deepEqual(screen.needs({ id: SIN_ID }, datasets), []);
  assert.match(s(screen.render(ctxShards({ id: SIN_ID }, datasets.jugadores))), /<h1>Leyre Serrano Dominguez<\/h1>/);
  // El trozo de la ficha falló: su caja de error, con «Reintentar».
  const broken = { ...shards, [jugadoresShard(FICHA)]: null };
  assert.match(s(screen.render(ctxShards({ id: SIN_ID }, broken))), /data-action="retry"/);
  const lost = { [jugadoresShard('n000000000')]: { p: {}, a: {}, g: {} }, [jugadoresShard(SIN_ID)]: { p: {}, a: { [SIN_ID]: 'n000000000' }, g: {} } };
  assert.match(s(screen.render(ctxShards({ id: SIN_ID }, lost))), /No encontramos a ese jugador/);
});

// La pantalla Partido con un acta inventada en PG2 (Las Mesas Hu. 2–7 AD Huracán, sin cronología).
const PG2_J30 = { s: '2025-2026', g: 'PG2', r: 'Jornada 30', h: 'Las Mesas Hu.', a: 'AD Huracán' };
const partidoCon = (events) => {
  const datasets = datasetsFor();
  datasets.matchDetail = {};
  datasets.lineups = { '2025-2026/PG2': { 'Las Mesas Hu.|AD Huracán|2-7': {
    s: '2025-2026', gr: 'PG2', cod: 1, events, coachH: null, coachA: null, ref: null,
    home: [{ n: 'RUIZ, LEO', id: SIN_ID, dn: 4, r: 'starter', g: 1 }, { n: 'PEREZ, ANA', id: 7, dn: 5, r: 'starter', g: 1 }],
    away: [{ n: 'GOMEZ, LUIS', dn: 9, r: 'starter', g: 0 }] } } };
  return s(partido.render(ctxFor('partido', PG2_J30, { datasets })));
};

test('Partido: el autor de cada gol del acta enlaza a su ficha (con minuto y sin él); sin clave, solo el nombre', () => {
  const timed = partidoCon([
    { t: 'goal', s: 'h', n: 'RUIZ, LEO', m: 3, gt: 'normal', id: SIN_ID },
    { t: 'goal', s: 'h', n: 'PEREZ, ANA', m: 10, gt: 'penalty', id: 7 },
    { t: 'goal', s: 'a', n: 'GOMEZ, LUIS', m: 12, gt: 'normal' },
  ]);
  assert.match(timed, new RegExp(`<td class="pt-g-home(?: pt-mine)?"><a href="#/jugador\\?id=${SIN_ID}">Leo Ruiz</a></td>`));
  assert.match(timed, /<td class="pt-g-home(?: pt-mine)?"><a href="#\/jugador\?id=7">Ana Perez \(p\)<\/a><\/td>/);
  assert.match(timed, /<td class="pt-g-away(?: pt-mine)?">Luis Gomez<\/td>/);
  // Las alineaciones, también con la clave sin id.
  assert.match(timed, new RegExp(`<th scope="row" class="pt-player"><a href="#/jugador\\?id=${SIN_ID}">Leo Ruiz</a></th>`));
  const lists = partidoCon([
    { t: 'goal', s: 'h', n: 'RUIZ, LEO', m: null, gt: 'normal', id: SIN_ID },
    { t: 'goal', s: 'h', n: 'RUIZ, LEO', m: 20, gt: 'normal', id: SIN_ID },
  ]);
  assert.match(lists, new RegExp(`<li><a href="#/jugador\\?id=${SIN_ID}">Leo Ruiz</a> <span class="pt-glist-n">\\(2`));
});

test('timelineFor: los goles del acta llevan la clave de la ficha de su autor; los de futbolaspalmas, ninguna', () => {
  const match = { home: 'A', away: 'B', hs: 1, as: 1, season: '2025-2026', groupId: 'PG2' };
  const lineups = { 'A|B|1-1': { s: '2025-2026', gr: 'PG2', home: [], away: [], events: [
    { t: 'goal', s: 'h', n: 'X, Y', m: 3, gt: 'normal', id: SIN_ID }, { t: 'goal', s: 'a', n: 'Z, W', m: 5, gt: 'normal' }] } };
  assert.deepEqual(timelineFor(match, {}, lineups).goals.map(g => g.id ?? null), [SIN_ID, null]);
  const detail = { 'A|B|1-1': { s: '2025-2026', gr: 'PG2', g: [[3, 'X', '1-0', 'h', 'r'], [5, 'Z', '1-1', 'a', 'r']] } };
  assert.deepEqual(timelineFor(match, detail, lineups).goals.map(g => g.id ?? null), [null, null]);
});

test('plantilla: agrupa por la clave de la ficha (dos niños con el mismo nombre, dos filas); sin clave, por el nombre', () => {
  const m1 = { home: 'A', away: 'B', hs: 1, as: 0, roundKey: 'Jornada 1', season: '2025-2026', groupId: 'PG2', dateISO: '2025-10-04' };
  const m2 = { ...m1, roundKey: 'Jornada 2', dateISO: '2025-10-11', hs: 2 };
  const group = { id: 'PG2', season: '2025-2026', rounds: [{ key: 'Jornada 1', matches: [m1] }, { key: 'Jornada 2', matches: [m2] }] };
  const acta = (home) => ({ s: '2025-2026', gr: 'PG2', home, away: [{ n: 'Z, W', dn: 4, r: 'starter', g: 0 }], events: [] });
  const lineups = {
    'A|B|1-0': acta([{ n: 'DANIEL', id: SIN_ID, dn: 3, r: 'starter', g: 1 }, { n: 'DANIEL', id: OTRA, dn: 8, r: 'sub', g: 0 }]),
    'A|B|2-0': acta([{ n: 'DANIEL', id: SIN_ID, dn: 3, r: 'starter', g: 2 }]),
  };
  assert.deepEqual(teamSquad(lineups, { group, team: 'A' }).rows, [
    { name: 'DANIEL', id: SIN_ID, dorsal: 3, ap: 2, st: 2, g: 3, y: 0, rd: 0 },
    { name: 'DANIEL', id: OTRA, dorsal: 8, ap: 1, st: 0, g: 0, y: 0, rd: 0 },
  ]);
  assert.deepEqual(teamSquad(lineups, { group, team: 'B' }).rows, [{ name: 'Z, W', dorsal: 4, ap: 2, st: 2, g: 0, y: 0, rd: 0 }]);
  // Los partidos de cada uno, por su clave: el segundo DANIEL solo jugó la jornada 1.
  assert.deepEqual(playerMatches(lineups, { group, team: 'A', player: 'DANIEL', id: OTRA }).map(x => x.match.roundKey), ['Jornada 1']);
  assert.deepEqual(playerMatches(lineups, { group, team: 'A', player: 'DANIEL', id: SIN_ID }).map(x => x.goals), [1, 2]);
});

test('fila unida sin motivo conocido: «unido por nombre», como las demás (y dos así, una fila)', () => {
  const entry = { n: 'RUIZ, LEO', c: [['2025-2026', 'PG2', 'Las Mesas Hu.', 1, 0, 0, 0, 0, 1], ['2025-2026', 'PG2', 'Las Mesas Hu.', 1, 0, 0, 0, 0, 1, 'x']] };
  const out = s(screen.render(ctxShards({ id: SIN_ID }, shardsWith({ [SIN_ID]: entry }))));
  const groups = [...out.matchAll(/<span class="traj-group">([^<]+)<\/span>/g)].map(m => m[1]);
  assert.deepEqual(groups, ['Prebenjamín, Grupo 2 de Gran Canaria · unido por nombre']);
  // Los datos de hoy: sin motivo conocido, null.
  const today = { n: 'RUIZ, LEO', c: [['2025-2026', 'PG2', 'Las Mesas Hu.', 2, 0, 0, 0, 0, 1, null, 2]] };
  assert.equal(s(screen.render(ctxShards({ id: SIN_ID }, shardsWith({ [SIN_ID]: today })))), out);
});

// Varias identidades en el mismo grupo y equipo, con dos motivos distintos: con goles y partidos de la
// principal (2025-26) y sin goles ni principal (2024-25). Una fila cada una, que dice los motivos distintos
// una vez; los datos de antes (cuatro filas en 2025-26 y dos en 2024-25) dan lo mismo.
test('varias identidades en el mismo grupo y equipo, con dos motivos: una fila, los motivos distintos una vez', () => {
  const today = { n: 'MORA, NOE', c: [
    ['2024-2025', 'PGC2', 'Las Mesas Hu.', 3, 1, 0, 0, 0, 1, 'e', 3, ['e', 'n']],
    ['2025-2026', 'PG2', 'Las Mesas Hu.', 14, 10, 5, 1, 0, 1, 'e', 4, ['e', 'c']],
  ] };
  const before = { n: 'MORA, NOE', c: [
    ['2024-2025', 'PGC2', 'Las Mesas Hu.', 1, 0, 0, 0, 0, 1, 'n'],
    ['2024-2025', 'PGC2', 'Las Mesas Hu.', 2, 1, 0, 0, 0, 1, 'e'],
    ['2025-2026', 'PG2', 'Las Mesas Hu.', 10, 8, 3, 1, 0],
    ['2025-2026', 'PG2', 'Las Mesas Hu.', 1, 1, 0, 0, 0, 1, 'e'],
    ['2025-2026', 'PG2', 'Las Mesas Hu.', 2, 1, 2, 0, 0, 1, 'c'],
    ['2025-2026', 'PG2', 'Las Mesas Hu.', 1, 0, 0, 0, 0, 1, 'e'],
  ] };
  const out = s(screen.render(ctxShards({ id: ID }, shardsWith({ [ID]: today }))));
  assert.deepEqual(careerRows(out), [
    ['Las Mesas Hu.', 'Prebenjamín, Grupo 2 de Gran Canaria · 10 de titular · 1 amarilla · 4 partidos unidos por nombre (mismo equipo y temporada; mismo club)', '5 goles', '14 partidos'],
    ['Las Mesas Hu.', 'Prebenjamín, Grupo 2 de Gran Canaria · 1 de titular · unido por nombre (mismo equipo y temporada; único con ese nombre)', 'sin goles', '3 partidos'],
  ]);
  assert.match(out, /2 temporadas · 17 partidos · 5 goles/);
  assert.equal(s(screen.render(ctxShards({ id: ID }, shardsWith({ [ID]: before })))), out);
});

test('título de la pestaña: el nombre del jugador; sin jugador, el de la pantalla (null)', () => {
  assert.equal(screen.title(ctxShards({ id: ID }, shardsWith({ [ID]: UNIDA }))), 'Leyre Serrano Dominguez');
  assert.equal(screen.title(ctxShards({ id: SIN_ID }, shardsWith({ [ID]: UNIDA }))), 'Leyre Serrano Dominguez');
  assert.equal(screen.title(ctxShards({}, {})), null);
  assert.equal(screen.title(ctxShards({ id: '16' }, shardsWith({ [ID]: UNIDA }))), null);
});

// ── Año de nacimiento y resumen por categoría (data-jugadores "y", "yc" y la categoría de "g") ──────

test('birthText y birthLabel: lo estimado se dice estimado; uno, dos o tres años; sin años, nada', () => {
  assert.equal(birthText([2018], false), '2018 (estimado)');
  assert.equal(birthText([2018], true), '2018');
  assert.equal(birthText([2018, 2019], false), '2018 o 2019 (estimado)');
  assert.equal(birthText([2008, 2009, 2010], false), 'entre 2008 y 2010 (estimado)');
  assert.equal(birthText([], false), '');
  assert.equal(birthText(undefined, true), '');
  const at = (y, yc) => birthLabel({ n: 'X, Y', c: [], ...(y ? { y } : {}), ...(yc ? { yc } : {}) });
  assert.equal(at([2018]), 'Nacido en 2018 (estimado)');
  assert.equal(at([2018, 2019]), 'Nacido en 2018 o 2019 (estimado)');
  assert.equal(at([2008, 2009, 2010]), 'Nacido entre 2008 y 2010 (estimado)');
  assert.equal(at([2018], 1), 'Nacido en 2018');
  assert.equal(at(null), '');
  // Dos años nunca son «confirmados»: lo estimado se enseña siempre como estimado.
  assert.equal(at([2018, 2019], 1), 'Nacido en 2018 o 2019 (estimado)');
});

test('ficha: el subtítulo empieza por el año de nacimiento; sin año, no dice «Nacido»', () => {
  const con = s(screen.render(ctxWith({ id: ID }, { shard: { ...SHARD, p: { [ID]: { ...SHARD.p[ID], y: [2018] } } } })));
  assert.match(con, /<p class="screen-sub">Nacido en 2018 \(estimado\) · 2 temporadas · 34 partidos · 10 goles<\/p>/);
  const confirmado = s(screen.render(ctxWith({ id: ID }, { shard: { ...SHARD, p: { [ID]: { ...SHARD.p[ID], y: [2018], yc: 1 } } } })));
  assert.match(confirmado, /<p class="screen-sub">Nacido en 2018 · 2 temporadas/);
  const sin = s(screen.render(ctxWith({ id: ID })));
  assert.match(sin, /<p class="screen-sub">2 temporadas · 34 partidos · 10 goles<\/p>/);
  assert.doesNotMatch(sin, /Nacido/);
});

// Un niño inventado con benjamín (2024/25) y alevín (2025/26, dos grupos).
const RAUL = 'n0k3z9q2c1';
const RAUL_SHARD = (entry) => shardsWith({ [RAUL]: entry });
const G_RAUL = {
  '2024-2025/BX1': ['benjamin', 'Grupo 1', 'Primera Fase', 'grancanaria'],
  '2025-2026/AX1': ['alevin', 'Grupo 1', 'Primera Fase', 'grancanaria'],
  '2025-2026/AX2': ['alevin', 'Grupo 2', 'Segunda Fase', 'grancanaria'],
  '2023-2024/IX1': ['infantil', 'Grupo 1', 'Primera Fase', 'grancanaria'],
};
const RAUL_ENTRY = { n: 'GOMEZ PEREZ, RAUL', y: [2014, 2015], c: [
  ['2024-2025', 'BX1', 'Club Uno', 20, 18, 30, 0, 0],
  ['2025-2026', 'AX1', 'Club Uno', 12, 10, 18, 1, 0],
  ['2025-2026', 'AX2', 'Club Uno', 10, 9, 13, 0, 0],
] };
const renderRaul = (entry) => {
  const shards = RAUL_SHARD(entry);
  for (const shard of Object.values(shards)) shard.g = G_RAUL;
  return s(screen.render(ctxShards({ id: RAUL }, shards)));
};
// Las filas del bloque «Resumen»: [categoría, detalle, goles, partidos].
const summaryRows = (out) => {
  const at = out.indexOf('<h2 class="block-title">Resumen</h2>');
  if (at < 0) return null;
  const block = out.slice(at, out.indexOf('</section>', at));
  return [...block.matchAll(/<div class="traj-row"><span class="traj-team">([^<]+)<\/span><span class="traj-group">([^<]+)<\/span><span class="traj-pos">([^<]+)<\/span><span class="traj-pts">([^<]+)<\/span><\/div>/g)]
    .map(m => m.slice(1));
};

test('ficha: «Resumen» antes de «Trayectoria», una fila por categoría de la más alta a la más baja, con goles por partido', () => {
  const out = renderRaul(RAUL_ENTRY);
  assert.match(out, /<p class="screen-sub">Nacido en 2014 o 2015 \(estimado\) · 2 temporadas · 42 partidos · 61 goles<\/p>/);
  assert.ok(out.indexOf('Resumen') < out.indexOf('Trayectoria'));
  assert.deepEqual(summaryRows(out), [
    ['Alevín', '1 temporada · 1,4 goles por partido', '31 goles', '22 partidos'],
    ['Benjamín', '1 temporada · 1,5 goles por partido', '30 goles', '20 partidos'],
  ]);
  // El título de cada temporada, con sus totales.
  assert.match(out, /<h3 class="traj-season">2025\/26 · 22 partidos · 31 goles<\/h3>/);
  assert.match(out, /<h3 class="traj-season">2024\/25 · 20 partidos · 30 goles<\/h3>/);
});

test('ficha: el «Resumen» dice «Otras» de lo que el trozo no nombra, la categoría que la app no tiene con mayúscula y «–» sin partidos', () => {
  const out = renderRaul({ ...RAUL_ENTRY, c: [
    ...RAUL_ENTRY.c,
    ['2023-2024', 'IX1', 'Club Uno', 0, 0, 0, 0, 0],
    ['2025-2026', 'ZZ9', 'Club Dos', 4, 4, 0, 0, 0],
    ['2024-2025', 'ZZ8', 'Club Dos', 2, 2, 1, 0, 0],
  ] });
  assert.deepEqual(summaryRows(out), [
    ['Infantil', '1 temporada · – goles por partido', 'sin goles', '0 partidos'],
    ['Alevín', '1 temporada · 1,4 goles por partido', '31 goles', '22 partidos'],
    ['Benjamín', '1 temporada · 1,5 goles por partido', '30 goles', '20 partidos'],
    ['Otras', '2 temporadas · 0,2 goles por partido', '1 gol', '6 partidos'],
  ]);
  assert.equal(categoryName('alevin'), 'Alevín');
  assert.equal(categoryName('cadete'), 'Cadete');
  assert.equal(categoryName('juvenil'), 'Juvenil');
});

// Un niño inventado que empezó en benjamín y llega a juvenil (la parte E: infantil, cadete y juvenil en la
// web): el «Resumen», de la más alta a la más baja, aunque la ficha las traiga en orden de temporada.
test('ficha: el «Resumen» con filas de juvenil, cadete y benjamín va en ese orden', () => {
  const g = {
    '2019-2020/BX1': ['benjamin', 'Grupo 1', 'Primera Fase GC', 'grancanaria'],
    '2025-2026/CADI1': ['cadete', 'Grupo 1', 'Interinsular', 'interinsular'],
    '2026-2027/JUV2G1': ['juvenil', 'Grupo 1', 'Segunda GC', 'grancanaria'],
  };
  const shards = RAUL_SHARD({ n: 'GOMEZ PEREZ, RAUL', y: [2010], c: [
    ['2019-2020', 'BX1', 'Club Uno', 10, 10, 8, 0, 0],
    ['2025-2026', 'CADI1', 'Club Uno', 12, 11, 6, 1, 0],
    ['2026-2027', 'JUV2G1', 'Club Uno', 5, 5, 2, 0, 0],
  ] });
  for (const shard of Object.values(shards)) shard.g = g;
  const out = s(screen.render(ctxShards({ id: RAUL }, shards)));
  assert.deepEqual(summaryRows(out).map(r => r[0]), ['Juvenil', 'Cadete', 'Benjamín']);
  assert.deepEqual(summaryRows(out)[1], ['Cadete', '1 temporada · 0,5 goles por partido', '6 goles', '12 partidos']);
});

test('ficha: con un solo grupo, sin «Resumen» (no aporta nada)', () => {
  const out = renderRaul({ ...RAUL_ENTRY, c: [RAUL_ENTRY.c[0]] });
  assert.equal(summaryRows(out), null);
  assert.doesNotMatch(out, /Resumen/);
  // Dos filas del mismo grupo (una unida) siguen siendo un grupo.
  const twice = renderRaul({ ...RAUL_ENTRY, c: [RAUL_ENTRY.c[0], [...RAUL_ENTRY.c[0].slice(0, 8), 1, 'e']] });
  assert.equal(summaryRows(twice), null);
});

// Los enlaces «Ver los mejores de <año>» (#/ranking?y=<año>): uno por año posible.
const rankingLinks = (out) => [...out.matchAll(/<a class="more" href="(#\/ranking[^"]*)">([^<]+)<\/a>/g)].map(m => [m[1], m[2]]);

test('ficha: con año, «Ver los mejores de <año>» al final del «Resumen» (o bajo la trayectoria), uno por año', () => {
  const out = renderRaul(RAUL_ENTRY);
  assert.deepEqual(rankingLinks(out), [['#/ranking?y=2014', 'Ver los mejores de 2014'], ['#/ranking?y=2015', 'Ver los mejores de 2015']]);
  const resumen = out.slice(out.indexOf('Resumen'), out.indexOf('Trayectoria'));
  assert.equal(rankingLinks(resumen).length, 2, 'en el bloque «Resumen»');
  // Sin «Resumen» (un solo grupo), bajo la trayectoria; con tres años, tres enlaces.
  const one = renderRaul({ ...RAUL_ENTRY, y: [2008, 2009, 2010], c: [RAUL_ENTRY.c[0]] });
  assert.deepEqual(rankingLinks(one).map(([href]) => href), ['#/ranking?y=2008', '#/ranking?y=2009', '#/ranking?y=2010']);
  assert.ok(one.indexOf('Ver los mejores de 2008') > one.indexOf('Trayectoria'));
  const single = s(screen.render(ctxWith({ id: ID }, { shard: { ...SHARD, p: { [ID]: { ...SHARD.p[ID], y: [2018], yc: 1 } } } })));
  assert.deepEqual(rankingLinks(single), [['#/ranking?y=2018', 'Ver los mejores de 2018']]);
  // Sin año, ninguno.
  assert.deepEqual(rankingLinks(s(screen.render(ctxWith({ id: ID })))), []);
  assert.deepEqual(rankingLinks(renderRaul({ ...RAUL_ENTRY, y: undefined })), []);
});

test('acta.css: en la ficha del jugador el nombre parte línea en vez de cortarse; las demás cabeceras siguen igual', () => {
  const css = readFileSync(join(ROOT, 'acta.css'), 'utf8');
  const rule = css.match(/\[data-screen="jugador"\] \.screen-head h1 \{([^}]*)\}/);
  assert.ok(rule, 'falta la regla de la ficha');
  assert.match(rule[1], /white-space: normal/);
  assert.match(rule[1], /overflow: visible/);
  assert.match(css, /\.screen-head h1 \{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; \}/);
});

// La liga de escuelas (MyGol): "e" de data-jugadores, [temporada, equipo, categoría, jornadas], en orden de
// temporada y de equipo (generate_js._escuela). Equipos inventados.
const ESCUELA = [
  ['2022-2023', 'CD UNO A', 'miniprebenjamin', 1],
  ['2024-2025', 'CD UNO A', 'prebenjamin', 12],
  ['2024-2025', 'ESCUELA TRES', null, 0],
];
const schoolRows = (out) => {
  const at = out.indexOf('<h2 class="block-title">Liga de escuelas</h2>');
  if (at < 0) return null;
  const block = out.slice(at, out.indexOf('</section>', at));
  return [...block.matchAll(/<div class="traj-row"><span class="traj-team">([^<]+)<\/span><span class="traj-group">([^<]+)<\/span><span class="traj-pts">([^<]+)<\/span><\/div>/g)]
    .map(m => m.slice(1));
};

test('ficha: «Liga de escuelas» tras la trayectoria, enlazada por el nombre, de la temporada más reciente a la más antigua', () => {
  const out = renderRaul({ ...RAUL_ENTRY, e: ESCUELA, h: [['900001', 'UD Otra', '2023-2024']] });
  assert.deepEqual(schoolRows(out), [
    ['CD UNO A', 'Prebenjamín · 2024/25', '12 jornadas'],
    ['ESCUELA TRES', '2024/25', 'en la plantilla'],
    ['CD UNO A', 'Miniprebenjamín · 2022/23', '1 jornada'],
  ]);
  assert.match(out, /<h2 class="block-title">Liga de escuelas<\/h2><p class="block-context">enlazado por el nombre y los dos apellidos<\/p>/);
  // Después de «Trayectoria» y antes de «Otras fichas con este mismo nombre»; las filas no son enlaces.
  const at = out.indexOf('Liga de escuelas');
  assert.ok(out.indexOf('Trayectoria') < at && at < out.indexOf('Otras fichas con este mismo nombre'));
  const block = out.slice(at, out.indexOf('</section>', at));
  assert.doesNotMatch(block, /<a /);
  // La cabecera no cambia: ni temporadas ni partidos de la escuela.
  assert.match(out, /<p class="screen-sub">Nacido en 2014 o 2015 \(estimado\) · 2 temporadas · 42 partidos · 61 goles<\/p>/);
});

test('ficha: sin "e" (o vacío), sin «Liga de escuelas»', () => {
  assert.doesNotMatch(renderRaul(RAUL_ENTRY), /Liga de escuelas/);
  assert.doesNotMatch(renderRaul({ ...RAUL_ENTRY, e: [] }), /Liga de escuelas/);
  assert.equal(categoryName('miniprebenjamin'), 'Miniprebenjamín');
  assert.equal(categoryName('prebenjamin'), 'Prebenjamín');
});
