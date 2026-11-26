"""db.get_connection con la base en piezas (parte D, fase 3, docs/almacenamiento.md): sin montar, la de la raíz no
se crea vacía; las demás, como siempre."""
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import db  # noqa: E402


def test_get_connection_no_crea_la_base_sin_montar(tmp_path, monkeypatch):
    raiz = tmp_path / "repo"
    (raiz / "base").mkdir(parents=True)
    monkeypatch.setattr(db, "PROJECT_ROOT", str(raiz))
    monkeypatch.setattr(db, "DB_PATH", str(raiz / "futbolbase.db"))
    (raiz / "base" / "piezas.json").write_text('{"formato": 1, "piezas": {}}\n', encoding="utf-8")
    for ruta in (None, db.DB_PATH, Path(db.DB_PATH)):
        with pytest.raises(FileNotFoundError, match=r"piezas\.py montar"):
            db.get_connection(ruta)
    assert not (raiz / "futbolbase.db").exists(), "ni un fichero vacío"
    # Montada (aquí, una base cualquiera en su sitio), se abre como siempre.
    sqlite3.connect(raiz / "futbolbase.db").close()
    db.get_connection().close()
    # Sin base/ (un repositorio de antes de la fase 3, o una copia sin piezas), la crea como siempre.
    (raiz / "futbolbase.db").unlink()
    (raiz / "base" / "piezas.json").unlink()
    db.get_connection().close()
    assert (raiz / "futbolbase.db").exists()
    # Con otra ruta, como siempre, aunque haya piezas y la de la raíz falte.
    (raiz / "futbolbase.db").unlink()
    (raiz / "base" / "piezas.json").write_text("{}", encoding="utf-8")
    otra = tmp_path / "otra.db"
    db.get_connection(str(otra)).close()
    assert otra.exists() and not (raiz / "futbolbase.db").exists()
