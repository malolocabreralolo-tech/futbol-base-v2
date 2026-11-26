"""La guarda de conftest.py para la base en piezas (parte D, fase 3, docs/almacenamiento.md): en GitHub, una suite
sin la base montada no empieza (las pruebas sobre la base real se saltarían y saldría en verde sin mirarla), y una
base montada de otras piezas tampoco. Con el conftest.py de verdad, en una raíz de mentira (sus scripts/ copiados),
en un pytest aparte: lo que se mira es si la sesión empieza."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NO_MONTADA = "futbolbase.db no está montada: python3 scripts/piezas.py montar"
OTRAS = "futbolbase.db es de otras piezas: python3 scripts/piezas.py montar"


@pytest.fixture
def raiz(tmp_path):
    r = tmp_path / "repo"
    (r / "scripts" / "tests").mkdir(parents=True)
    (r / "base").mkdir()
    for f in (ROOT / "scripts").glob("*.py"):
        shutil.copy2(f, r / "scripts" / f.name)
    for nombre in ("conftest.py", "base_mayores.py"):
        shutil.copy2(ROOT / "scripts" / "tests" / nombre, r / "scripts" / "tests" / nombre)
    (r / "scripts" / "tests" / "test_algo.py").write_text("def test_algo():\n    assert True\n", encoding="utf-8")
    (r / "base" / "piezas.json").write_text('{"formato": 1, "piezas": {}}\n', encoding="utf-8")
    return r


def _sesion(raiz, ci):
    env = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}
    if ci:
        env["GITHUB_ACTIONS"] = "true"
    hecho = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "scripts/tests/"],
                           cwd=raiz, env=env, capture_output=True, text=True, timeout=120)
    return hecho.returncode, hecho.stdout + hecho.stderr


def _marca(raiz, estado="montada", solo_comun=False):
    """La marca que escribiría montar (o partir) junto a la base de la raíz (piezas.escribir_marca)."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import piezas
    piezas.escribir_marca(raiz / "futbolbase.db", estado, raiz / "base", solo_comun=solo_comun)


def test_en_ci_la_base_tiene_que_estar_montada(raiz):
    code, out = _sesion(raiz, ci=True)
    assert code == 4 and NO_MONTADA in out, out                         # error de uso: la sesión no empieza
    (raiz / "futbolbase.db").write_bytes(b"")
    _marca(raiz)
    code, out = _sesion(raiz, ci=True)
    assert code == 0 and "1 passed" in out, out


def test_en_local_sin_base_se_salta_como_hoy(raiz):
    code, out = _sesion(raiz, ci=False)
    assert code == 0 and "1 passed" in out, out
    # Y sin la marca (una copia hecha con otra herramienta, como prueba_mayores.py), también.
    (raiz / "futbolbase.db").write_bytes(b"")
    code, out = _sesion(raiz, ci=False)
    assert code == 0 and "1 passed" in out, out


def test_base_de_otras_piezas(raiz):
    (raiz / "futbolbase.db").write_bytes(b"")
    _marca(raiz)
    # Un git pull que trae piezas nuevas sin volver a montar; aquí, el mismo manifiesto con otro contenido (un cambio
    # en sitio deja bytes y filas iguales: la marca mira el contenido).
    (raiz / "base" / "piezas.json").write_text('{"formato": 1, "piezas": {} }\n', encoding="utf-8")
    for ci in (False, True):
        code, out = _sesion(raiz, ci=ci)
        assert code == 4 and OTRAS in out, (ci, out)
    _marca(raiz, solo_comun=True)                               # sin las actas
    code, out = _sesion(raiz, ci=False)
    assert code == 4 and "solo con la parte común" in out, out
    _marca(raiz, estado="partiendo")                            # un partir cortado
    code, out = _sesion(raiz, ci=False)
    assert code == 4 and "se cortó" in out, out
    _marca(raiz)
    code, out = _sesion(raiz, ci=True)
    assert code == 0 and "1 passed" in out, out
    (raiz / "futbolbase.db.piezas").unlink()                    # en GitHub todo se monta: sin marca, no se sabe
    code, out = _sesion(raiz, ci=True)
    assert code == 4 and OTRAS in out, out


def test_sin_piezas_como_siempre(raiz):
    """Un repositorio sin base/piezas.json (de antes de la parte D): la guarda no dice nada."""
    (raiz / "base" / "piezas.json").unlink()
    code, out = _sesion(raiz, ci=True)
    assert code == 0 and "1 passed" in out, out


def test_con_la_base_en_git_la_marca_no_manda(raiz, tmp_path):
    """Un árbol de antes de la fase 3 (futbolbase.db en git): la marca no manda (piezas.base_en_git), aunque quede una
    de otras piezas al lado."""
    env = {**os.environ, "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}
    (tmp_path / "gitconfig").write_text("[user]\n\tname = t\n\temail = t@t\n", encoding="utf-8")
    (raiz / "futbolbase.db").write_bytes(b"")
    _marca(raiz)
    (raiz / "base" / "piezas.json").write_text('{"formato": 1, "piezas": {} }\n', encoding="utf-8")
    for orden in (["init", "-q"], ["add", "futbolbase.db"], ["commit", "-qm", "la base"]):
        subprocess.run(["git", *orden], cwd=raiz, env=env, check=True, capture_output=True)
    for ci in (False, True):
        code, out = _sesion(raiz, ci=ci)
        assert code == 0 and "1 passed" in out, (ci, out)
