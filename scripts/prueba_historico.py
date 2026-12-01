#!/usr/bin/env python3
"""prueba_historico.py — Lo bajado del histórico se prueba sobre una copia antes de pasar al bot.

Por qué. Lo que pasa de scripts/historico/ a scripts/ (cuarentena.promover) lo importa el bot en su pasada
siguiente, y una pasada que sale en rojo no publica nada, tampoco la jornada de la temporada en curso. Así que
antes de promover se hace sobre una copia del repositorio lo mismo que hará el bot con esos raws
(fetch_futbolaspalmas.py --solo-historico: importar las temporadas pasadas, las fichas y los data-*.js, sin
leer ninguna fuente), se pasan sobre esa copia la base sana y todas las suites, y el veredicto es todo o nada:
verde solo si la importación acabó bien, las pruebas salieron bien, la base no llega a MB_MAX y la importación
cabe en una pasada del bot (IMPORTACION_MAX_S). Con la base en piezas (la copia trae base/: parte D, fase 3,
docs/almacenamiento.md), lo que no puede llegar a MB_MAX es la pieza mayor, como en el bot: la base entera ya no va
en git y no tiene límite; la importación parte la base de la copia en sus piezas (las de la copia), las verifica
(como el bot antes de subirlas) y mide la mayor.

  python3 scripts/prueba_historico.py importar --raiz DIR --medida FICHERO
      ejecuta DIR/scripts/fetch_futbolaspalmas.py --solo-historico con cwd=DIR, mide los segundos y el tamaño
      de DIR/futbolbase.db (más su -wal) antes y después, escribe {"mb_antes", "mb_despues", "segundos",
      "codigo"} (con DIR/base/piezas.json y la importación bien, también "pieza_mayor": [fichero, MB] o, si no se
      pudo partir o las piezas no salen iguales a la base, "piezas_error") y sale con el código de la importación;
  python3 scripts/prueba_historico.py veredicto --medida FICHERO --pruebas success|failure --salida FICHERO
      escribe el veredicto, pone verde=true|false en $GITHUB_OUTPUT y sale con 0 (el rojo lo dice el
      veredicto, no el código: el carril apunta el motivo y sigue).
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import piezas  # noqa: E402
from escritura import escribir_atomico  # noqa: E402
from source_health import MB  # noqa: E402

# El job del bot dura 49 min y una pasada, ~24-31: una importación de más de 10 min no cabe en la primera
# pasada que la haga (y esa pasada no publicaría nada).
IMPORTACION_MAX_S = 600
# Desde AVISO_MB (80) la web avisa del tamaño; el bot no sube una pieza desde PARADA_MB (95: GitHub no admite
# ficheros de 100). Lo del histórico no puede llevar hasta ahí la pieza mayor (con la base en piezas) ni, en una
# copia sin piezas, la base entera.
MB_MAX = piezas.AVISO_MB


def veredicto(mb_antes, mb_despues, segundos, pruebas, pieza_mayor=None):
    """{"verde", "motivo", "mb_antes", "mb_despues", "segundos"}: verde sin motivo, o rojo con el primero que
    se cumpla (las pruebas; el tamaño, desde MB_MAX; el tiempo, más de IMPORTACION_MAX_S). El tamaño es el de
    `pieza_mayor` ([fichero, MB], con la base en piezas) o, sin ella, el de la base entera."""
    if not pruebas:
        motivo = "las pruebas fallaron"
    elif pieza_mayor is not None and pieza_mayor[1] >= MB_MAX:
        motivo = (f"la pieza {pieza_mayor[0]} pasaría a {pieza_mayor[1]:.1f} MB (desde {MB_MAX} se avisa; GitHub "
                  "no admite ficheros de 100)")
    elif pieza_mayor is None and mb_despues >= MB_MAX:
        motivo = f"la base pasaría a {mb_despues:.1f} MB (desde {MB_MAX} hace falta la parte D)"
    elif segundos > IMPORTACION_MAX_S:
        motivo = (f"la importación tarda {segundos / 60:.0f} min (más de {IMPORTACION_MAX_S / 60:.0f}: no cabe en "
                  "una pasada del bot)")
    else:
        motivo = ""
    return {"verde": not motivo, "motivo": motivo, "mb_antes": mb_antes, "mb_despues": mb_despues,
            "segundos": segundos}


def _mb(db):
    """Los MB de la base `db` con su -wal (va en modo WAL: lo escrito puede estar aún en él); 0 sin base."""
    total = sum(p.stat().st_size for p in (Path(db), Path(f"{db}-wal")) if p.exists())
    return round(total / MB, 3)


def importar(raiz, medida):
    """La importación del histórico sobre la copia de `raiz`, medida; da su código de salida."""
    raiz = Path(raiz).resolve()
    db = raiz / "futbolbase.db"
    antes = _mb(db)
    t0 = time.monotonic()
    codigo = subprocess.run([sys.executable, str(raiz / "scripts" / "fetch_futbolaspalmas.py"), "--solo-historico"],
                            cwd=raiz).returncode
    segundos = round(time.monotonic() - t0, 1)
    datos = {"mb_antes": antes, "mb_despues": _mb(db), "segundos": segundos, "codigo": codigo}
    if codigo == 0 and (raiz / "base" / piezas.MANIFIESTO).is_file():
        # Como hará el bot tras importarlo: la base partida en sus piezas (las de la copia), y la mayor medida.
        # Y verificadas, como el bot antes de subirlas: lo que el bot no subiría no se promueve.
        try:
            piezas.partir(db, raiz / "base")
            v = piezas.verificar(db, raiz / "base")
            if not v["ok"]:
                raise piezas.PiezasError("; ".join(v["motivos"]) or "verificar no dio las piezas por buenas")
            fichero, bytes_ = v["mayor"]
            datos["pieza_mayor"] = [fichero, round(bytes_ / MB, 3)]
        except (piezas.PiezasError, ValueError, TypeError) as e:
            datos["piezas_error"] = str(e)[:300]
    escribir_atomico(Path(medida), json.dumps(datos, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    print(f"Importación del histórico: código {codigo}, {segundos:.0f} s, la base de {antes:.1f} a "
          f"{datos['mb_despues']:.1f} MB")
    return codigo


def veredicto_de(medida, pruebas):
    """El veredicto de la orden `veredicto`: rojo si no hay medida o si la importación no acabó bien (código
    distinto de 0: un importador falló, aunque las pruebas salieran bien); si no, veredicto()."""
    try:
        m = json.loads(Path(medida).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"verde": False, "motivo": "no hay medida de la importación", "mb_antes": None, "mb_despues": None,
                "segundos": None}
    if m.get("codigo") != 0:
        return {"verde": False, "motivo": f"la importación falló (código {m.get('codigo')})",
                "mb_antes": m.get("mb_antes"), "mb_despues": m.get("mb_despues"), "segundos": m.get("segundos")}
    if m.get("piezas_error"):
        return {"verde": False, "motivo": f"la base no se pudo partir en sus piezas: {m['piezas_error']}",
                "mb_antes": m.get("mb_antes"), "mb_despues": m.get("mb_despues"), "segundos": m.get("segundos")}
    return veredicto(m["mb_antes"], m["mb_despues"], m["segundos"], pruebas == "success", m.get("pieza_mayor"))


def main(argv=None):
    ap = argparse.ArgumentParser(description="La prueba del histórico sobre una copia")
    sub = ap.add_subparsers(dest="orden", required=True)
    imp = sub.add_parser("importar", help="importa el histórico en la copia y lo mide")
    imp.add_argument("--raiz", required=True, help="la raíz de la copia (su scripts/ y su futbolbase.db)")
    imp.add_argument("--medida", required=True, help="dónde escribir la medida (JSON)")
    ver = sub.add_parser("veredicto", help="el veredicto de la prueba")
    ver.add_argument("--medida", required=True)
    ver.add_argument("--pruebas", default="", help="success si la base sana y las suites salieron bien")
    ver.add_argument("--salida", required=True, help="dónde escribir el veredicto (JSON)")
    args = ap.parse_args(argv)
    if args.orden == "importar":
        return importar(args.raiz, args.medida)
    v = veredicto_de(args.medida, args.pruebas)
    escribir_atomico(Path(args.salida), json.dumps(v, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"verde={'true' if v['verde'] else 'false'}\n")
    print("Veredicto: " + ("verde" if v["verde"] else f"rojo, {v['motivo']}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
