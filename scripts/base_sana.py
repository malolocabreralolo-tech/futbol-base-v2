#!/usr/bin/env python3
"""¿Está entera la base que va a subir el bot? Va entre la lectura y las pruebas (update.yml y activar.yml,
paso «Base sana»): una base dañada no se sube nunca y la web lo dice (el paso de diagnóstico la marca en rojo).

Mira, por este orden:
  - que el WAL esté volcado al fichero principal: la base va en modo WAL y el -wal no va a ningún sitio
    (.gitignore; tampoco a la copia de la descarga ni a la del PC), así que lo que se quedara en él se perdería;
    se vuelca (wal_checkpoint(TRUNCATE)) y se comprueba que no queda nada;
  - PRAGMA integrity_check (la entera, no quick_check: unos segundos con la base real);
  - que tenga alguna tabla: un fichero de 0 bytes o recién creado pasa integrity_check y borraría la web;
  - PRAGMA foreign_key_check.

El tamaño ya no se mira aquí: desde la parte D, fase 3 (docs/almacenamiento.md), la base no va en git sino en
piezas (base/), y el límite de GitHub (100 MB por fichero) es de cada pieza: lo mira `piezas.py verificar`, y
`verificar --salud` deja en data-health.json (`base`) el aviso de la pieza mayor.

Uso, desde la raíz del repositorio:
  python3 scripts/base_sana.py [--db futbolbase.db]
Imprime una línea por motivo y sale con 1 si la base no está bien. No escribe nada más que el volcado del WAL.
"""
import argparse
import sqlite3
import sys
from pathlib import Path

from source_health import MB

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "futbolbase.db"


def _uri(db_path):
    """La URI de la base sin crearla si no existe (mode=rw): un fichero que falta es una base mala."""
    return Path(db_path).resolve().as_uri() + "?mode=rw"


def _integridad(error):
    return f"la base de datos no pasa la comprobación de integridad: {str(error)[:200]}"


def comprobar(db_path) -> dict:
    """{'ok': bool, 'motivos': [str], 'bytes': int}. Vuelca el WAL al fichero (wal_checkpoint(TRUNCATE)), y
    mira: que no quede `-wal` con contenido, PRAGMA integrity_check y PRAGMA foreign_key_check. Nunca lanza por
    una base mala: lo devuelve en `motivos`."""
    db_path = Path(db_path)
    motivos = []
    try:
        con = sqlite3.connect(_uri(db_path), uri=True)
    except sqlite3.Error as e:
        con, motivos = None, [_integridad(e)]
    if con is not None:
        try:
            # El volcado es lo único que escribe; las comprobaciones, con la conexión en solo lectura (query_only).
            # Con una sola conexión, al cerrarla SQLite borra el -wal y el -shm: no quedan sueltos en el árbol.
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            con.execute("PRAGMA query_only = ON")
            filas = con.execute("PRAGMA integrity_check").fetchall()
            if filas != [("ok",)]:
                motivos.append(_integridad(filas[0][0] if filas else "sin respuesta"))
            elif con.execute("SELECT count(*) FROM sqlite_master WHERE type = 'table'").fetchone()[0] == 0:
                motivos.append("la base de datos está vacía")
            else:
                rotas = con.execute("PRAGMA foreign_key_check").fetchall()
                if rotas:
                    motivos.append(f"la base de datos tiene referencias rotas: {len(rotas)} filas")
        except sqlite3.Error as e:
            motivos.append(_integridad(e))
        finally:
            con.close()
    # Después de cerrar: con otra conexión abierta, TRUNCATE lo deja en 0 bytes; si no pudo volcarlo entero
    # (un lector que no suelta), queda contenido. Un -wal vacío o un -shm no son datos sin volcar.
    wal = Path(f"{db_path}-wal")
    if wal.exists() and wal.stat().st_size > 0:
        motivos.append("quedan datos sin volcar a la base (-wal)")
    size = db_path.stat().st_size if db_path.exists() else 0
    return {"ok": not motivos, "motivos": motivos, "bytes": size}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Comprueba la base antes de subirla.")
    parser.add_argument("--db", default=str(DB_PATH), help="la base (por defecto, futbolbase.db del repositorio)")
    args = parser.parse_args(argv)
    r = comprobar(args.db)
    for motivo in r["motivos"]:
        print(motivo)
    if not r["ok"]:
        return 1
    print(f"Base sana: {r['bytes'] // MB} MB.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
