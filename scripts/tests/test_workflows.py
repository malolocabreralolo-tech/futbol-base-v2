"""Regression tests for the GitHub Actions workflows (.github/workflows/).

Guards the CI contracts:

1. update.yml runs BOTH test suites BEFORE committing. Bot pushes made with
   the default GITHUB_TOKEN never trigger other workflows (GitHub's
   anti-recursion), so tests.yml does not run on those pushes and a red
   pytest would be invisible. Running the suites inside update.yml makes a red
   suite block the data commit and show up as a red run.
2. tests.yml has a daily schedule + workflow_dispatch as a safety net, and
   its node job runs the glob `scripts/tests/test_*.mjs` so
   new suites (e.g. test_sp2_modules.mjs) are picked up automatically.
3. Every workflow that runs scripts/generate_js.py stages ALL of its
   outputs: `data-*.js` glob (covers data-seasons.js, data-season-*.js,
   data-lineups-*.js, future files), plus index.html, sw.js
   (CACHE_NAME bump) and the DB, in its pieces (base/: Parte D, fase 3).
4. update.yml no tiene cron: lo lanza el reloj (reloj.yml, con
   scripts/reloj_pasadas.py), cada 15 min, con los permisos justos (también
   en el job) y solo sus disparadores, sin pip, y solo cuando toca
   (test_reloj_pasadas.py prueba la decisión). El guion del paso que decide
   se ejecuta con un gh de mentira: un fallo de gh lo deja en rojo y sin due.

5. update.yml publica el diagnóstico (solo
   data-health.json) también cuando fallan las pruebas, y pone el job en rojo
   después del commit si la pasada no fue sana (runHealth). El guion del paso
   de diagnóstico se ejecuta en un repositorio de mentira con su remoto.

Static YAML checks — no network, no workflow execution (except those two
step scripts, run locally with bash, a fake gh and a throwaway git remote).
"""
import json
import os
import re
import subprocess
from datetime import timedelta
from fnmatch import fnmatch
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WF_DIR = ROOT / ".github" / "workflows"

OWNED = ["update.yml", "tests.yml", "reloj.yml", "activar.yml", "carril-mayores.yml"]

# Los workflows que hay: uno nuevo o uno que vuelve se piensa antes (¿escribe la base?, ¿va en cola?) y se apunta aquí.
WORKFLOWS = {"actas-federacion.yml", "activar.yml", "carril-mayores.yml", "discover-fiflp.yml", "fetch-fiflp-islas.yml", "freno-fiflp.yml",
             "historico.yml", "mygol.yml", "probe-fiflp.yml", "reloj.yml", "tests.yml", "update.yml",
             "web.yml"}
# Lo que publica una pasada: quien lo sube tiene que hacer cola con el bot, o dos subidas se pisan la base. Las
# piezas de la base (base/, docs/almacenamiento.md), también.
# Desde la parte D, fase 3, la base va en git solo en sus piezas (base/): futbolbase.db ya no se sube.
PUBLICADO = ("data-*.js", "index.html", "sw.js", "base/*")


def _load(name):
    return yaml.safe_load((WF_DIR / name).read_text(encoding="utf-8"))


def _triggers(data):
    # PyYAML parses the bare `on:` key as boolean True.
    return data.get("on", data.get(True))


def _steps(data, job):
    return data["jobs"][job]["steps"]


def _runs(data, job):
    return [(s.get("run") or "") for s in _steps(data, job)]


# ------------------------------------------------------------------ generic

@pytest.mark.parametrize("name", OWNED)
def test_workflow_yaml_is_valid(name):
    data = _load(name)
    assert isinstance(data, dict) and "jobs" in data


def _all_runs(name):
    data = _load(name)
    return [step.get("run") or "" for job in data["jobs"].values() for step in job.get("steps", [])]


def _git_add_paths(run):
    """Las rutas de cada «git add» del guion, también las que pasan por una función suya que lo llama
    (add_if_exists f); una ruta en una variable no se resuelve."""
    wrappers = set(re.findall(r"(\w+)\s*\(\)\s*\{[^}]*\bgit add\b", run))
    paths = []
    for line in run.splitlines():
        if line.lstrip().startswith("#"):
            continue
        calls = [m.group(1) for m in re.finditer(r"\bgit add\s+([^;&|\n]*)", line)]
        calls += [m.group(1) for w in wrappers for m in re.finditer(rf"(?:^|[;&|]|\bdo\b|\bthen\b|\belse\b)\s*{w}\s+([^;&|\n]*)", line)]
        for args in calls:
            paths += [a.strip("'\"") for a in args.split() if not a.startswith(("2>", ">"))]
    return paths


def _publica(path):
    return path in (".", "-A", "--all", "-u") or any(fnmatch(path, pat) or fnmatch(pat, path) for pat in PUBLICADO)


def test_workflows_que_hay():
    assert {path.name for path in WF_DIR.glob("*.yml")} == WORKFLOWS
    assert not list(WF_DIR.glob("*.yaml"))


def _grupo(data, job):
    """El grupo de concurrencia de un job: el suyo o, sin él, el del workflow."""
    return (job.get("concurrency") or data.get("concurrency") or {}).get("group")


def test_solo_el_bot_escribe_la_base():
    """Solo el bot (update.yml) y la activación (activar.yml) suben la base o lo publicado, y cada job que la sube,
    en el grupo update-data (el del bot, desde el carril de las mayores, en su job; el de activar.yml, en el
    workflow): así ninguna subida pisa la base de otra. El carril de las mayores (carril-mayores.yml) la sube a
    través de update.yml (workflow_call), en el mismo job y el mismo grupo, y sin grupo propio: con el del
    llamante y el del llamado iguales, GitHub los daría por bloqueo mutuo."""
    escriben = set()
    for path in sorted(WF_DIR.glob("*.yml")):
        data = _load(path.name)
        for job_name, job in data["jobs"].items():
            runs = [step.get("run") or "" for step in job.get("steps", [])]
            if any(_publica(p) for run in runs for p in _git_add_paths(run)):
                escriben.add(path.name)
                assert _grupo(data, job) == "update-data", (path.name, job_name)
    assert escriben == {"update.yml", "activar.yml"}, escriben
    llaman = {}
    for path in sorted(WF_DIR.glob("*.yml")):
        data = _load(path.name)
        for job_name, job in data["jobs"].items():
            if "uses" in job:
                llaman[(path.name, job_name)] = job["uses"]
                assert "concurrency" not in job and "concurrency" not in data, path.name
    assert llaman == {("carril-mayores.yml", "pasada"): "./.github/workflows/update.yml"}, llaman


def test_git_add_paths_sees_through_a_wrapper():
    run = 'add_if_exists() {\n  for f in "$@"; do [ -e "$f" ] && git add "$f"; done\n}\nadd_if_exists data-*.js sw.js\n'
    assert _publica("data-seasons.js") and not _publica("data-health.json")
    assert {"data-*.js", "sw.js"} <= set(_git_add_paths(run))
    assert _git_add_paths("git add 'scripts/x_*_raw.json' 2>/dev/null || true") == ["scripts/x_*_raw.json"]


def test_quien_sube_va_en_cola():
    """Todo el que empuja a main va en un grupo de concurrencia (no se adelanta a otra subida suya) y rebasa
    con --autostash, nunca con git stash: un stash pop que choca deja el árbol a medias y sube igual. El grupo,
    del workflow o del job que empuja (historico.yml: el encargo y el carril, cada uno en el suyo)."""
    for path in sorted(WF_DIR.glob("*.yml")):
        data = _load(path.name)
        for job_name, job in data["jobs"].items():
            runs = [step.get("run") or "" for step in job.get("steps", [])]
            if not any(re.search(r"\bgit push\b", run) for run in runs):
                continue
            grupo = (job.get("concurrency") or data.get("concurrency") or {}).get("group")
            assert grupo, (path.name, job_name)
            assert not any(re.search(r"\bgit stash\b", run) for run in runs), (path.name, job_name)


@pytest.mark.parametrize("name", ["discover-fiflp.yml", "fetch-fiflp-islas.yml", "mygol.yml"])
def test_las_descargas_manuales_no_paran_al_bot(name):
    """discover-fiflp.yml y fetch-fiflp-islas.yml no escriben la base: van en su propio grupo, sin cancelar a
    nadie, y no en update-data (una descarga de hasta 180 min dejaría al bot sin pasadas, y con un solo hueco de
    espera por grupo se cancelarían entre sí); no pisan un push porque rebasan como el bot (tres intentos,
    --autostash, y un conflicto aborta en rojo)."""
    data = _load(name)
    assert data.get("concurrency") == {"group": "descargas-manuales", "cancel-in-progress": False}, name
    assert data["concurrency"]["group"] != "update-data", name
    push = next(run for run in _all_runs(name) if "git push" in run)
    assert "for intento in 1 2 3; do" in push, name
    assert "git pull --rebase --autostash origin main || { git rebase --abort;" in push, name


def test_islas_entradas_por_env():
    """Las entradas del dispatch van al guion por env:, nunca interpoladas en el run (una entrada con comillas
    o $() se ejecutaría como guion)."""
    for run in _all_runs("fetch-fiflp-islas.yml"):
        assert "${{ inputs." not in run, run


def test_mygol_baja_la_temporada_en_curso_y_sube_solo_sus_originales():
    """mygol.yml (docs/mygol.md): cada lunes, la temporada en curso de la liga de escuelas; a mano, las que se le
    digan. Sube solo scripts/mygol_*_raw.json (la base la importa el bot en su pasada), sin Playwright y sin
    pedir nada a la federación."""
    data = _load("mygol.yml")
    trig = _triggers(data)
    assert set(trig) == {"workflow_dispatch", "schedule"}
    assert [e.get("cron") for e in trig["schedule"]] == ["17 4 * * 1"]
    entradas = trig["workflow_dispatch"]["inputs"]
    assert set(entradas) == {"temporadas", "max_peticiones"}
    assert entradas["temporadas"].get("default", "") == "" and str(entradas["max_peticiones"]["default"]) == "2000"
    assert data.get("permissions") == {"contents": "write"}
    job = data["jobs"]["descargar"]
    assert job["timeout-minutes"] == 120
    texto = (WF_DIR / "mygol.yml").read_text(encoding="utf-8")
    assert "fiflp" not in texto.lower() and "playwright" not in texto.lower()
    runs = _all_runs("mygol.yml")
    baja = next(run for run in runs if "scripts/fetch_mygol.py" in run)
    assert "--en-curso" in baja and '--temporadas "$TEMPORADAS"' in baja and "--max-peticiones" in baja
    assert "${{ inputs." not in " ".join(runs)          # las entradas, por env:
    anadidos = [p for run in runs for p in _git_add_paths(run)]
    assert anadidos == ["scripts/mygol_*_raw.json"], anadidos
    sube = next(s for s in job["steps"] if "git push" in (s.get("run") or ""))
    assert sube.get("if") == "always()"                  # lo bajado hasta un corte también se sube


# --------------------------------------------------------------- update.yml

def test_update_runs_both_suites_before_commit():
    """Suites must run after the data refresh and before the commit step,
    so a red suite aborts the run (exit != 0) and nothing is published."""
    runs = _runs(_load("update.yml"), "update")
    pytest_idx = next(
        (i for i, r in enumerate(runs) if re.search(r"python3? -m pytest scripts/tests/", r)),
        None,
    )
    node_idx = next(
        (i for i, r in enumerate(runs) if "node --test scripts/tests/test_*.mjs" in r),
        None,
    )
    fetch_idx = next((i for i, r in enumerate(runs) if "fetch_futbolaspalmas" in r), None)
    commit_idx = next((i for i, r in enumerate(runs) if "git commit" in r), None)
    assert pytest_idx is not None, "update.yml must run pytest before committing"
    assert node_idx is not None, "update.yml must run node --test (glob) before committing"
    assert fetch_idx is not None and commit_idx is not None
    assert fetch_idx < pytest_idx < commit_idx, "pytest must run between fetch and commit"
    assert fetch_idx < node_idx < commit_idx, "node suite must run between fetch and commit"


def test_update_installs_test_dependencies():
    # pyyaml is needed by this very test file when CI runs pytest.
    runs = " ".join(_runs(_load("update.yml"), "update"))
    assert "pip install -r scripts/requirements-tests.txt" in runs
    assert "pip install -r scripts/requirements-bot.txt" in runs
    assert {"pytest", "pyyaml"} <= set(_requisitos("requirements-tests.txt"))


def test_update_has_concurrency_and_timeout():
    """La concurrencia, en el job (desde el carril de las mayores): llamado desde carril-mayores.yml, una en el
    workflow llamado y otra igual en el llamante serían un bloqueo mutuo, y en el job vale igual para las dos
    formas de lanzarlo. El mismo grupo que activar.yml (en su workflow): una sola escritura de la base a la vez."""
    data = _load("update.yml")
    assert "concurrency" not in data, "en el job, no en el workflow"
    conc = data["jobs"]["update"].get("concurrency")
    assert conc, "update.yml must declare a concurrency group"
    assert conc == {"group": "update-data", "cancel-in-progress": False}
    # 49 min desde el 1/12/2026 (40 hasta entonces): 16 min de plazo de la federación más el resto del job, que
    # crece con la base (el generador y las pruebas sobre la base real: las pasadas completas, 24-31 min hoy, y
    # ~37-41 con el histórico de infantil, cadete y juvenil, informe F). El máximo que cabe en la cadencia más
    # corta del reloj, la de las ventanas, menos su holgura (test_the_clock_cadence_…: 60 - 10, sin llegar).
    assert data["jobs"]["update"].get("timeout-minutes") == 49


def test_the_federation_budget_fits_in_the_update_job():
    """El plazo del bot (update_fiflp.DEADLINE_SECONDS), el resto del job (4-8 min: preparación, app,
    importaciones, generate_js, pruebas y commit) y lo que puede pasarse la última página (empezada justo
    antes del plazo: sus tres intentos de hasta 30 s y sus esperas de 15 y 30 s, ~2 min) caben en el
    timeout de update.yml con margen: si sube el plazo sin subir el timeout, esto falla."""
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import update_fiflp
    timeout = _load("update.yml")["jobs"]["update"]["timeout-minutes"]
    worst = update_fiflp.DEADLINE_SECONDS / 60 + 8 + 2.25
    assert worst + 10 <= timeout, (worst, timeout)
    # El final del plazo en el que no empieza ningún grupo, en proporción (run_passes no da más de un cuarto).
    assert update_fiflp.RESERVE_SECONDS <= update_fiflp.DEADLINE_SECONDS / 4


def test_update_has_no_schedule_the_clock_launches_it():
    """update.yml no tiene cron: su '23 */2 * * *' casi no llegaba (5 de 13 en ~26 h) y lo
    lanza el reloj (reloj.yml) con workflow_dispatch, que también usan las tandas y quien lo lance a mano. Un
    cron aquí volvería a sumar ejecuciones fuera del reloj (y GITHUB_RUN_NUMBER, del que sale la rotación).
    Una sola pasada a la vez: la concurrency las pone en fila, sin cancelar ninguna."""
    data = _load("update.yml")
    trig = _triggers(data)
    assert "schedule" not in trig, "el reloj (reloj.yml) es el único reloj del bot"
    assert set(trig) == {"workflow_dispatch", "workflow_call"}, "y carril-mayores.yml, que lo llama"
    assert data["jobs"]["update"]["concurrency"] == {"group": "update-data", "cancel-in-progress": False}


def _reloj_job():
    data = _load("reloj.yml")
    assert list(data["jobs"]) == ["reloj"]
    return data, data["jobs"]["reloj"]


def test_the_clock_ticks_every_15_minutes_off_the_hour():
    """El reloj: un tick cada 15 min, nunca a en punto ni a y media (GitHub retrasa o pierde más
    esos), cada hora del día: si GitHub pierde uno, el siguiente lanza la pasada que toque. Y a mano."""
    data, _ = _reloj_job()
    assert data["name"] == "Reloj de las pasadas"
    trig = _triggers(data)
    assert set(trig) == {"schedule", "workflow_dispatch"}, "solo el tick y a mano (con actions: write)"
    crons = [e.get("cron") for e in (trig.get("schedule") or [])]
    assert len(crons) == 1
    minute, *rest = crons[0].split()
    minutes = sorted(int(m) for m in minute.split(","))
    assert rest == ["*", "*", "*", "*"], crons
    assert not {0, 30} & set(minutes), minutes
    steps = [b - a for a, b in zip(minutes, minutes[1:] + [minutes[0] + 60])]
    assert len(minutes) >= 4 and max(steps) <= 15, minutes


def test_the_clock_has_minimal_permissions_and_is_light():
    """Solo lee y lanza workflows (actions: write) y lee el repositorio (contents: read), nada más; un job
    corto, uno cada vez (dos ticks juntos, en fila y sin cancelarse), con un checkout disperso de su guion,
    sin credenciales guardadas, con el python3 del sistema y sin pip ni setup-python."""
    data, job = _reloj_job()
    assert data["permissions"] == {"actions": "write", "contents": "read"}
    assert "permissions" not in job, "los del job sustituirían a los del workflow"
    assert data["concurrency"]["cancel-in-progress"] is False and data["concurrency"]["group"]
    assert data["concurrency"]["group"] != "update-data", "no comparte fila con las pasadas"
    assert job["runs-on"] == "ubuntu-24.04" and job.get("timeout-minutes", 99) <= 10
    uses = [st["uses"] for st in job["steps"] if "uses" in st]
    assert uses == ["actions/checkout@v5"], uses
    checkout = next(st for st in job["steps"] if "uses" in st)
    assert checkout["with"]["sparse-checkout"].split() == ["scripts/reloj_pasadas.py"]
    assert checkout["with"].get("sparse-checkout-cone-mode") is False
    assert checkout["with"].get("persist-credentials") is False
    runs = " ".join(st.get("run") or "" for st in job["steps"])
    assert not re.search(r"\bpip3?\b", runs) and "setup-python" not in runs
    for st in job["steps"]:
        assert "${{" not in (st.get("run") or ""), "nada interpolado en el guion"


def test_the_clock_launches_update_on_main_only_when_due():
    """El paso que decide lee las ejecuciones de update.yml con gh y se las pasa a reloj_pasadas.py (que
    escribe due en $GITHUB_OUTPUT), con pipefail: un fallo de gh tumba el job a la vista y no lanza nada. El
    que lanza, solo si toca, y sobre main (como las tandas: el GITHUB_TOKEN sí puede lanzar workflow_dispatch)."""
    _, job = _reloj_job()
    steps = job["steps"]
    decide = next(st for st in steps if "reloj_pasadas.py" in (st.get("run") or ""))
    launch = next(st for st in steps if "gh workflow run update.yml" in (st.get("run") or ""))
    assert steps.index(decide) < steps.index(launch)
    assert "set -euo pipefail" in decide["run"]
    assert re.search(r"gh run list [^\n]*--workflow update\.yml", decide["run"])
    fields = re.search(r"--json (\S+)", decide["run"]).group(1).split(",")
    assert {"status", "createdAt", "startedAt"} <= set(fields), "startedAt: un relanzamiento cuenta desde que se relanza"
    assert "||" not in decide["run"], "un fallo de gh no se cambia por otra cosa: el job, en rojo"
    assert "python3 scripts/reloj_pasadas.py <" in decide["run"]
    assert decide["env"]["GH_TOKEN"] == "${{ github.token }}" and decide.get("id")
    assert not decide.get("continue-on-error")
    assert launch["if"] == f"steps.{decide['id']}.outputs.due == 'true'"
    assert "gh workflow run update.yml --ref main" in launch["run"]
    assert launch["env"]["GH_TOKEN"] == "${{ github.token }}"
    # Y nada más que la pasada, el carril (test_the_clock_launches_the_lane_…) y el histórico (…_the_historico_…).
    assert [st for st in steps if "gh workflow run" in (st.get("run") or "")] == [
        launch, _lanzar_carril(steps), _reloj_step(LANZAR_HISTORICO)]


def _run_decide_step(tmp_path, gh_script, env_extra=None):
    """El guion del paso que decide de reloj.yml, con bash y un gh de mentira (`gh_script`, su cuerpo), desde
    la raíz del repositorio, con `env_extra` (lo que GitHub pondría por el env: del paso, ya interpolado): (código
    de salida, lo que escribió en $GITHUB_OUTPUT o None, la salida)."""
    _, job = _reloj_job()
    decide = next(st for st in job["steps"] if "reloj_pasadas.py" in (st.get("run") or ""))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    gh = bin_dir / "gh"
    gh.write_text("#!/bin/bash\n" + gh_script + "\n", encoding="utf-8")
    gh.chmod(0o755)
    out = tmp_path / "salida"
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}", "RUNNER_TEMP": str(tmp_path),
           "GITHUB_OUTPUT": str(out), "GITHUB_REPOSITORY": "dueño/futbol-base", "GH_TOKEN": "x", **(env_extra or {})}
    done = subprocess.run(["bash", "-c", decide["run"]], cwd=ROOT, env=env, capture_output=True, text=True,
                          timeout=60)
    return done.returncode, (out.read_text() if out.exists() else None), done.stdout + done.stderr


def test_a_gh_failure_fails_the_clock_and_launches_nothing(tmp_path):
    """El guion de verdad del paso que decide: con un gh que falla (sin red, sin permisos, la API caída), sale
    en rojo y sin due, así que el paso que lanza no corre (con un `|| echo '[]'`, «no hay ninguna» y una pasada
    en cada tick). Con un gh que responde, decide y escribe due."""
    code, out, log = _run_decide_step(tmp_path / "falla", 'echo "HTTP 502: Bad Gateway" >&2; exit 1')
    assert code != 0 and out is None, (code, out, log)
    code, out, log = _run_decide_step(tmp_path / "basura", 'echo "<html>no es la lista</html>"')
    assert code != 0 and out is None, (code, out, log)
    code, out, log = _run_decide_step(tmp_path / "vacia", 'echo "[]"')
    assert code == 0 and out == "due=true\ndue_carril=false\n", (code, out, log)


def test_every_workflow_that_launches_the_bot_is_named_where_the_bot_is():
    """Quien lanza update.yml sube GITHUB_RUN_NUMBER (el orden de cada pasada) y, para parar las pasadas, hay
    que desactivarlo: los comentarios de update.yml y de reloj.yml los nombran a todos (el reloj, que lo
    lanza, el carril del histórico al promover lo probado y lo que quede de las tandas de la federación)."""
    launchers = sorted(f.name for f in WF_DIR.glob("*.yml")
                       if "gh workflow run update.yml" in f.read_text(encoding="utf-8"))
    assert "reloj.yml" in launchers and "historico.yml" in launchers, launchers
    for name in ("update.yml", "reloj.yml"):
        head = "\n".join(line for line in (WF_DIR / name).read_text(encoding="utf-8").splitlines()
                         if line.lstrip().startswith("#"))
        missing = [f for f in launchers if f != name and f not in head]
        assert not missing, (name, missing)


def test_how_to_wake_the_clock_after_60_days_is_written_down():
    """En un repositorio público GitHub desactiva los workflows con schedule tras 60 días sin actividad, sin
    nada en rojo: reloj.yml, docs/federacion.md y el arranque de temporada dicen cómo verlo y reactivarlo (en
    verano de 2026 hubo 43 días sin commits)."""
    for path in (WF_DIR / "reloj.yml", ROOT / "docs" / "federacion.md", ROOT / "docs" / "temporada-nueva.md"):
        text = path.read_text(encoding="utf-8")
        assert "gh workflow enable reloj.yml" in text and "disabled_inactivity" in text, path.name
        assert "60 días" in text, path.name


def test_the_clock_cadence_is_the_bots_and_a_pass_fits_in_the_shortest_one():
    """La cadencia base del reloj es la del bot (update_fiflp.PASS_EVERY: de ella salen la frescura de los
    prioritarios, sus turnos y la franja de run_number), con la misma zona horaria que la base; y el job
    entero de update.yml (su timeout) cabe en la cadencia más corta, la de las ventanas, menos la holgura."""
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import reloj_pasadas
    import update_fiflp
    assert reloj_pasadas.BASE == update_fiflp.PASS_EVERY
    assert reloj_pasadas.HOT_AFTER == update_fiflp.HOT_AFTER
    assert reloj_pasadas.LOCAL_ZONE == update_fiflp.LOCAL_ZONE
    timeout = _load("update.yml")["jobs"]["update"]["timeout-minutes"]
    assert timedelta(minutes=timeout) < reloj_pasadas.WINDOW - reloj_pasadas.SLACK


def test_two_passes_in_a_row_do_not_step_on_each_other():
    """Con una pasada cada 1-2 h (y las tandas de la federación lanzando el bot), dos pasadas seguidas no se
    pisan: la concurrency update-data las pone en fila (sin cancelar la que corre); cada una parte del main de
    cuando arranca (checkout ref: main), con la base y data-health.json que subió la anterior; y al subir,
    si main se ha movido (una tanda sube su raw), se rebasa con --autostash y se reintenta, también el
    diagnóstico de una pasada fallida. Un conflicto aborta el rebase y se deja para la pasada siguiente."""
    data = _load("update.yml")
    steps = _steps(data, "update")
    checkout = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout"))
    assert checkout["with"]["ref"] == "main"
    for name in ("Commit y push si hay cambios", DIAGNOSTICO):
        run = next(s for s in steps if s.get("name") == name)["run"]
        assert "for intento in 1 2 3" in run and "git pull --rebase --autostash origin main" in run, name
        assert "git rebase --abort" in run, name


DIAGNOSTICO = "Publicar diagnóstico si la fuente o las pruebas fallan"
MOTIVO_PRUEBAS = "las pruebas fallaron: los datos de esta pasada no se publicaron"


def _update_step(name):
    steps = _steps(_load("update.yml"), "update")
    return steps, next(s for s in steps if s.get("name") == name)


def test_update_suites_have_ids_for_the_diagnosis():
    """El paso de diagnóstico mira si fallaron las pruebas (steps.pytest y steps.node): sus ids, y solo tras
    una base sana (que solo se comprueba tras un scrape bueno)."""
    for name, step_id in (("Tests Python (bloquean el commit si fallan)", "pytest"),
                          ("Tests Node (bloquean el commit si fallan)", "node")):
        _, step = _update_step(name)
        assert step.get("id") == step_id, name
        assert step.get("if") == "steps.piezas.outcome == 'success'", name


BASE_SANA = "Base sana (bloquea el commit si falla)"
MOTIVO_BASE = "la base de datos no pasó la comprobación: los datos de esta pasada no se publicaron"


def test_update_comprueba_la_base_antes_de_las_pruebas():
    """La base se comprueba (base_sana.py: integridad, referencias y WAL volcado; el tamaño, desde la parte D,
    fase 3, es el de cada pieza: verificar --salud) después de la lectura y antes de las pruebas y del commit; si
    falla, ni pruebas ni commit (sin continue-on-error), y el diagnóstico lo publica con su motivo."""
    steps, step = _update_step(BASE_SANA)
    names = [s.get("name") for s in steps]
    ids = [s.get("id") for s in steps]
    assert step.get("id") == "base"
    assert step.get("if") == "steps.scrape.outcome == 'success'"
    assert step["run"].strip() == "python3 scripts/base_sana.py"
    assert not step.get("continue-on-error")
    assert ids.index("scrape") < ids.index("base") < ids.index("pytest") < ids.index("node") \
        < names.index("Commit y push si hay cambios") < names.index(DIAGNOSTICO)
    _, diag = _update_step(DIAGNOSTICO)
    assert "steps.base.outcome == 'failure'" in diag["if"]
    assert "${{ steps.base.outcome }}" in (diag.get("env") or {}).values(), "el resultado de la base, por env"
    commit = next(s for s in steps if s.get("name") == "Commit y push si hay cambios")
    assert commit["if"] == "success() && steps.scrape.outcome == 'success'", "una base mala lo deja sin commit"


def test_update_publishes_the_diagnosis_when_the_source_or_the_tests_fail():
    """Con pruebas en rojo, el diagnóstico se publica igual.
    Corre si falló el scrape o una de las suites (no si solo falló el push de los datos: un conflicto se
    rehace en la pasada siguiente). Si fallaron las pruebas, parte del data-health.json publicado (el de
    esta pasada da por leído lo que no se publica) y lo marca en rojo; solo sube ese fichero y acaba en
    rojo."""
    steps, step = _update_step(DIAGNOSTICO)
    assert not any(s.get("name") == "Publicar diagnóstico si la fuente falla" for s in steps)
    assert step["if"] == ("${{ !cancelled() && (steps.montar.outcome == 'failure' || "
                          "steps.scrape.outcome == 'failure' || steps.pytest.outcome == 'failure' || "
                          "steps.node.outcome == 'failure' || steps.base.outcome == 'failure' || "
                          "steps.piezas.outcome == 'failure') }}")
    commit = next(s for s in steps if s.get("name") == "Commit y push si hay cambios")
    assert steps.index(commit) < steps.index(step)
    assert "${{ steps.scrape.outcome }}" in (step.get("env") or {}).values(), "el resultado del scrape, por env"
    run = step["run"]
    assert "${{" not in run
    restore = run.index("git checkout HEAD -- data-health.json")
    assert restore < run.index(f'python3 scripts/source_health.py marcar "{MOTIVO_PRUEBAS}"')
    assert re.findall(r"git add .*", run) == ["git add data-health.json"], "nunca otro fichero"
    assert 'git commit -m "Estado de las fuentes' in run
    assert [l.strip() for l in run.strip().splitlines()][-1] == "exit 1"


def _run_diagnosis_step(tmp_path, scrape_outcome, montar_outcome="success", piezas_outcome=None):
    """El guion de verdad del paso de diagnóstico, con bash, en un clon de un repositorio de mentira (con su
    remoto) que tiene un data-health.json publicado y un source_health.py de mentira que hace de `marcar`.
    La pasada deja data-health.json y un data-x.js cambiados sin subir. Devuelve (código de salida, el
    data-health.json del remoto, los ficheros del último commit del remoto, la salida)."""
    _, step = _update_step(DIAGNOSTICO)
    tmp_path.mkdir(parents=True)
    git_env ={**os.environ, "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}
    (tmp_path / "gitconfig").write_text("[init]\n\tdefaultBranch = main\n[user]\n\tname = t\n\temail = t@t\n")

    def git(*args, cwd):
        return subprocess.run(["git", *args], cwd=cwd, env=git_env, check=True, capture_output=True,
                              text=True).stdout

    remote, work = tmp_path / "remoto.git", tmp_path / "clon"
    git("init", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    git("clone", str(remote), str(work), cwd=tmp_path)
    (work / "scripts").mkdir()
    (work / "scripts" / "source_health.py").write_text(
        "import json, sys\n"
        "assert sys.argv[1] == 'marcar'\n"
        "d = json.load(open('data-health.json'))\n"
        "d['runHealth'] = {'ok': False, 'reasons': [sys.argv[2]]}\n"
        "json.dump(d, open('data-health.json', 'w'))\n", encoding="utf-8")
    (work / "data-health.json").write_text('{"publicado": true}', encoding="utf-8")
    (work / "data-x.js").write_text("publicado", encoding="utf-8")
    git("add", ".", cwd=work)
    git("commit", "-m", "publicado", cwd=work)
    git("push", "origin", "main", cwd=work)
    (work / "data-health.json").write_text('{"de esta pasada": true}', encoding="utf-8")
    (work / "data-x.js").write_text("de esta pasada", encoding="utf-8")
    ok = scrape_outcome == "success"
    if piezas_outcome is None:
        piezas_outcome = "success" if ok else "skipped"
    env = {**git_env, **_diagnosis_env(step, scrape_outcome, "success" if ok else "skipped",
                                       montar_outcome=montar_outcome, piezas_outcome=piezas_outcome)}
    done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=work, env=env, capture_output=True, text=True,
                          timeout=60)
    published = json.loads(git("show", "main:data-health.json", cwd=remote))
    files = git("show", "--name-only", "--format=", "main", cwd=remote).split()
    return done.returncode, published, files, done.stdout + done.stderr


def _diagnosis_env(step, scrape_outcome, base_outcome, montar_outcome="success", piezas_outcome=None):
    """El env: del paso de diagnóstico con lo que GitHub interpolaría en él."""
    if piezas_outcome is None:
        piezas_outcome = "success" if base_outcome == "success" else "skipped"
    outcomes = {"${{ steps.scrape.outcome }}": scrape_outcome, "${{ steps.base.outcome }}": base_outcome,
                "${{ steps.montar.outcome }}": montar_outcome, "${{ steps.piezas.outcome }}": piezas_outcome}
    env = {k: outcomes.get(v, v) for k, v in (step.get("env") or {}).items()}
    assert not any("${{" in v for v in env.values()), env
    return env


def test_guion_de_diagnostico_con_base_mala(tmp_path):
    """Una pasada cuya base no pasa la comprobación no publica ni datos ni
    base, y la portada lo dice. Los guiones de verdad de «Base sana» y del diagnóstico, uno tras otro, con
    base_sana.py y source_health.py de verdad (copiados con lo que importan), en un clon de un repositorio de
    mentira con su remoto: la pasada deja la base con una página pisada, un data-x.js y su data-health.json."""
    import shutil
    import sqlite3
    _, base_step = _update_step(BASE_SANA)
    _, step = _update_step(DIAGNOSTICO)
    db_fixture = tmp_path / "base.db"
    con = sqlite3.connect(db_fixture)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, texto TEXT)")
    con.executemany("INSERT INTO t VALUES (?, ?)", [(i, f"fila {i} " * 30) for i in range(300)])
    con.commit()
    page_size = con.execute("PRAGMA page_size").fetchone()[0]
    con.close()
    published_db = db_fixture.read_bytes()
    git, remote, work, env = _repo(tmp_path / "repo", {"data-x.js": "publicado", "data-health.json": json.dumps(
        {"version": 1, "season": "2026-2027", "runHealth": {"ok": True}, "groups": {}})})
    (work / "scripts").mkdir()
    for name in ("base_sana.py", "source_health.py", "portal_config.py", "escritura.py", "categorias.py"):
        shutil.copy2(ROOT / "scripts" / name, work / "scripts" / name)
    # Desde la parte D, fase 3, la base va en git en sus piezas (base/) y futbolbase.db, montada, fuera.
    (work / "base").mkdir()
    (work / "base" / "comun.db").write_text("pieza publicada", encoding="utf-8")
    (work / ".gitignore").write_text("/futbolbase.db\n", encoding="utf-8")
    git("add", ".", cwd=work)
    git("commit", "-m", "los guiones y las piezas de la base", cwd=work)
    git("push", "origin", "main", cwd=work)
    (work / "futbolbase.db").write_bytes(published_db)                        # la montada
    # La pasada: datos nuevos, su informe y la base con la página 3 pisada con ceros.
    (work / "data-x.js").write_text("de esta pasada", encoding="utf-8")
    (work / "data-health.json").write_text('{"de esta pasada": true}', encoding="utf-8")
    with open(work / "futbolbase.db", "r+b") as f:
        f.seek(2 * page_size)
        f.write(b"\0" * page_size)
    done = subprocess.run(["bash", "-e", "-c", base_step["run"]], cwd=work, env=env, capture_output=True, text=True,
                          timeout=120)
    log = done.stdout + done.stderr
    assert done.returncode == 1, log
    assert "la base de datos no pasa la comprobación de integridad: " in done.stdout, log
    assert json.loads((work / "data-health.json").read_text()) == {"de esta pasada": True}, "base_sana no lo toca"
    done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=work, env={**env, **_diagnosis_env(step, "success", "failure")},
                          capture_output=True, text=True, timeout=60)
    log += done.stdout + done.stderr
    assert done.returncode == 1, log
    assert _last_commit(git, remote) == ["data-health.json"], log
    published = json.loads(git("show", "main:data-health.json", cwd=remote))
    health = published.pop("runHealth")
    assert health["ok"] is False and health["reasons"] == [MOTIVO_BASE] and health["since"], log
    assert published == {"version": 1, "season": "2026-2027", "groups": {}}, log
    assert git("show", "main:data-x.js", cwd=remote) == "publicado"
    assert git("show", "main:base/comun.db", cwd=remote) == "pieza publicada", "la base mala no se sube"
    assert "futbolbase.db" not in git("ls-tree", "-r", "--name-only", "main", cwd=remote).split()


def test_the_diagnosis_after_failed_tests_publishes_the_published_report_in_red(tmp_path):
    """Con las pruebas en rojo: el data-health.json publicado (no el de esta pasada), con runHealth en rojo
    por las pruebas, y nada más; el job, en rojo. Con el scrape en rojo, el de esta pasada, como antes."""
    code, published, files, log = _run_diagnosis_step(tmp_path / "pruebas", "success")
    assert code == 1, log
    assert published == {"publicado": True, "runHealth": {"ok": False, "reasons": [MOTIVO_PRUEBAS]}}, log
    assert files == ["data-health.json"], log
    code, published, files, log = _run_diagnosis_step(tmp_path / "fuente", "failure")
    assert code == 1, log
    assert published == {"de esta pasada": True}, log
    assert files == ["data-health.json"], log


def test_a_pass_in_red_turns_the_job_red_after_publishing():
    """El veredicto de la pasada (runHealth) pone el job en rojo, pero después del commit: los
    datos de los grupos leídos bien ya están publicados. Solo si todo fue bien hasta ahí (si no, el job ya
    está en rojo)."""
    steps, step = _update_step("Pasada en rojo")
    assert step.get("if") == "success()"
    assert step["run"].strip() == "python3 scripts/source_health.py veredicto"
    for name in ("Commit y push si hay cambios", DIAGNOSTICO):
        assert steps.index(next(s for s in steps if s.get("name") == name)) < steps.index(step), name


def test_update_logs_the_federation_pass_as_it_goes():
    """El tiempo de cada grupo se mide en el log (plazo global y rotación de update_fiflp.py): sin
    búfer, cada línea sale con su hora y un corte por tiempo no se lleva el final del log."""
    steps = _steps(_load("update.yml"), "update")
    scrape = next(s for s in steps if "fetch_futbolaspalmas" in (s.get("run") or ""))
    assert scrape["env"].get("PYTHONUNBUFFERED") == "1"
    assert scrape["env"].get("FIFLP_UPDATE") == "1"


def test_update_admite_pasada_de_pocas_categorias():
    """A mano, una pasada puede leer solo algunas categorías (la entrada cats, que llega a FIFLP_CATS de
    update_fiflp.update_groups): así la primera de un repositorio nuevo es pequeña. El reloj y las tandas la
    lanzan sin entradas: vacía, el carril principal, como siempre. carril-mayores.yml la pasa por workflow_call
    (infantil,cadete,juvenil). FIFLP_CATS va en el env del JOB: la ven todos los pasos, no solo el del bot (la
    marca del diagnóstico y el veredicto, source_health.py marcar y veredicto, eligen por ella el carril cuyo
    informe tocan), y ningún paso la cambia. Y por env, nunca interpolada en un guion."""
    data = _load("update.yml")
    trig = _triggers(data)
    for event in ("workflow_dispatch", "workflow_call"):
        entrada = trig[event]["inputs"]["cats"]
        assert entrada["required"] is False and entrada["default"] == "", event
        assert entrada["type"] == "string", event
        assert set(trig[event]["inputs"]) == {"cats", "reintento"}, event
    assert data["jobs"]["update"]["env"] == {"FIFLP_CATS": "${{ inputs.cats }}"}
    for paso in _steps(data, "update"):
        assert "FIFLP_CATS" not in (paso.get("env") or {}), paso.get("name")
        assert "inputs." not in (paso.get("run") or ""), paso.get("name")


def test_update_prints_the_runner_ip_before_the_bot_and_never_fails():
    """Diagnóstico del freno de la federación: la IP pública del runner en el log, antes del
    paso del bot, para cruzar frenos con IPs. Nunca para el job (continue-on-error, tope de 5 s y una
    alternativa si curl falla), sin secretos, sin variables ni nada interpolado."""
    steps = _steps(_load("update.yml"), "update")
    runs = [(s.get("run") or "") for s in steps]
    ip = next(i for i, r in enumerate(runs) if "api.ipify.org" in r)
    bot = next(i for i, r in enumerate(runs) if "fetch_futbolaspalmas" in r)
    step = steps[ip]
    assert ip < bot
    assert step.get("continue-on-error") is True and step.get("timeout-minutes", 99) <= 2
    assert "--max-time 5" in step["run"] and "||" in step["run"]
    assert "${{" not in step["run"] and not step.get("env") and "secrets" not in step["run"]


def test_update_no_abre_issues():
    """Sin aviso por issue de las competiciones nuevas: el repositorio tiene las issues desactivadas (un paso
    que las abriera fallaría en cada pasada, tapado por continue-on-error) y no se quieren avisos fuera de
    la web. Las nuevas siguen en newCompetitions de data-health.json, que
    enseña «Datos y fuentes» (update_fiflp.check_competitions)."""
    data = _load("update.yml")
    # actions: write, solo para lanzar activar.yml y relanzar la pasada tras un runner rechazado (sus pasos, los
    # únicos con GH_TOKEN, con el de la base completa del día: la release base-completa, con contents: write, el de
    # siempre).
    assert data["permissions"] == {"contents": "write", "actions": "write"}
    assert "permissions" not in data["jobs"]["update"], "los del job sustituirían a los del workflow"
    for step in _steps(data, "update"):
        assert "avisar_competiciones" not in (step.get("run") or ""), step.get("name")
        assert "gh issue" not in (step.get("run") or ""), step.get("name")
        assert "GH_TOKEN" not in (step.get("env") or {}) or step.get("name") in (LANZAR, RELANZAR, "Base completa del día"), \
            step.get("name")
    assert not (ROOT / "scripts" / "avisar_competiciones.py").exists()


def test_update_stages_all_generate_js_outputs():
    """generate_js.py (via fetch_futbolaspalmas.py) writes data-*.js,
    index.html (?v= bump) and sw.js (CACHE_NAME bump, C3/C4). The old
    explicit list silently dropped data-seasons.js and data-season-*.js."""
    runs = _runs(_load("update.yml"), "update")
    commit_run = next(r for r in runs if "git add" in r)
    for needed in ("data-*.js", "index.html", "sw.js", "git add -A base/"):
        assert needed in commit_run, f"update.yml git add must stage {needed}"
    # Desde la parte D, fase 3, la base solo en sus piezas (base/).
    assert "futbolbase.db" not in _git_add_paths(commit_run)


def test_update_gates_db_commit_on_published_changes():
    """futbolbase.db churns every run (SQLite header) even when no data-*.js
    changes -> ~13/14 noise commits. The commit must be gated on the published
    artifacts: stage data-*.js/index.html/sw.js first, and only add the DB (and
    commit) when that set actually changed. Desde la parte D, fase 3, la base va en
    sus piezas (base/), con la misma puerta."""
    runs = _runs(_load("update.yml"), "update")
    commit_run = next(r for r in runs if "git commit" in r)
    lines = commit_run.splitlines()
    pub_idx = next(
        i for i, l in enumerate(lines)
        if re.search(r"git add .*data-\*\.js.*index\.html.*sw\.js", l)
    )
    assert "futbolbase.db" not in lines[pub_idx] and "base/" not in lines[pub_idx], (
        "the first git add must NOT stage the DB (that is the churn we gate)"
    )
    gate_idx = next(i for i, l in enumerate(lines) if "git diff --cached --quiet" in l)
    assert not any(re.search(r"git add .*futbolbase\.db", l) for l in lines), "desde la fase 3, solo base/"
    base_idx = next(i for i, l in enumerate(lines) if "git add -A base/" in l)
    assert pub_idx < gate_idx < base_idx, (
        "the DB pieces (base/) must be staged only inside the else branch, after the published-artifact gate"
    )


def _run_commit_step(tmp_path, actas_bot=True, data_changed=False, cats=None):
    """El guion de verdad de «Commit y push si hay cambios», con bash, en un clon de un repositorio de mentira
    (con su remoto) con data-x.js, una pieza de la base (base/: desde la parte D, fase 3, futbolbase.db no va en
    git, y su .gitignore la deja fuera) y data-health.json publicados. La pasada cambia la base (sus bytes cambian
    siempre) y su pieza y, si `actas_bot`, guarda un original nuevo (scripts/actas_bot_*.jsonl); si
    `data_changed`, también un dato publicado.
    Devuelve (código de salida, ficheros del último commit del remoto, la salida)."""
    _, step = _update_step("Commit y push si hay cambios")
    tmp_path.mkdir(parents=True)
    git_env = {**os.environ, "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
               "RUNNER_TEMP": str(tmp_path / "runner")}
    (tmp_path / "runner").mkdir()
    (tmp_path / "gitconfig").write_text("[init]\n\tdefaultBranch = main\n[user]\n\tname = t\n\temail = t@t\n")

    def git(*args, cwd):
        return subprocess.run(["git", *args], cwd=cwd, env=git_env, check=True, capture_output=True,
                              text=True).stdout

    remote, work = tmp_path / "remoto.git", tmp_path / "clon"
    git("init", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    git("clone", str(remote), str(work), cwd=tmp_path)
    (work / "scripts").mkdir()
    (work / "base").mkdir()
    for name, text in (("data-x.js", "publicado"), ("index.html", "i"), ("sw.js", "s"), (".gitignore", "/futbolbase.db\n"),
                       ("data-health.json", "{}"), ("base/comun.db", "pieza")):
        (work / name).write_text(text, encoding="utf-8")
    git("add", ".", cwd=work)
    git("commit", "-m", "publicado", cwd=work)
    git("push", "origin", "main", cwd=work)
    (work / "futbolbase.db").write_text("base montada, con otros bytes", encoding="utf-8")
    (work / "base" / "comun.db").write_text("pieza con otros bytes", encoding="utf-8")
    if actas_bot:
        (work / "scripts" / "actas_bot_2026-2027_benjamin.jsonl").write_text('{"cod_acta":1}\n', encoding="utf-8")
        (work / "scripts" / ".actas_bot_2026-2027_benjamin.jsonl.x.tmp").write_text("a medias", encoding="utf-8")
    if data_changed:
        (work / "data-x.js").write_text("de esta pasada", encoding="utf-8")
    lane = {} if cats is None else {"FIFLP_CATS": cats}            # la del env del job
    done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=work, env={**git_env, **lane},
                          capture_output=True, text=True, timeout=60)
    files = git("show", "--name-only", "--format=", "main", cwd=remote).split()
    return done.returncode, files, done.stdout + done.stderr


def test_update_commits_the_bots_acta_originals_always_and_only_in_the_data_commit(tmp_path):
    """El bot guarda el original de cada acta que lee (scripts/actas_bot_*.jsonl,
    actas_bot.py). Se suben siempre, como data-health.json: una relectura de las ya importadas no cambia nada
    publicado (y la base no se sube), pero su original sí. Después de la puerta de la base (no la abren), solo
    en el paso «Commit y push si hay cambios» (el de diagnóstico sube solo data-health.json: arriba), y sin
    fallar si no hay ninguno."""
    _, step = _update_step("Commit y push si hay cambios")
    lines = step["run"].splitlines()
    gate = next(i for i, l in enumerate(lines) if "git diff --cached --quiet" in l)
    add = [i for i, l in enumerate(lines) if "actas_bot_" in l and "git add" in l]
    assert len(add) == 1 and add[0] > gate and "'scripts/actas_bot_*.jsonl'" in lines[add[0]]
    assert "|| true" in lines[add[0]], "sin ningún original, el git add no casa con nada y no debe fallar"
    code, files, log = _run_commit_step(tmp_path / "solo-originales")
    assert code == 0, log
    assert files == ["scripts/actas_bot_2026-2027_benjamin.jsonl"], log          # ni la base ni el temporal
    code, files, log = _run_commit_step(tmp_path / "con-datos", data_changed=True)
    assert code == 0, log
    assert sorted(files) == ["base/comun.db", "data-x.js", "scripts/actas_bot_2026-2027_benjamin.jsonl"], log
    code, files, log = _run_commit_step(tmp_path / "sin-originales", actas_bot=False)
    # Nada que subir: el último commit sigue siendo el publicado.
    assert code == 0 and files == [".gitignore", "base/comun.db", "data-health.json", "data-x.js", "index.html",
                                   "sw.js"], log


def test_update_also_commits_the_db_when_the_bot_marks_it():
    """La base guarda estado del bot que no se publica (update_fiflp: la primera pasada completa de
    un grupo recién activado, fiflp_full_pending). Con la puerta de arriba se perdía en una pasada sin
    cambios publicados y la siguiente repetía la lectura completa: el bot deja FIFLP_DB_MARK (fuera
    del repositorio) y update.yml sube la base también entonces."""
    data = _load("update.yml")
    scrape = next(s for s in _steps(data, "update") if s.get("id") == "scrape")
    mark = scrape["env"]["FIFLP_DB_MARK"]
    assert mark.startswith("${{ runner.temp }}/"), "la marca, fuera del repositorio (nunca se comitea)"
    name = mark.split("/")[-1]
    commit_run = next(r for r in _runs(data, "update") if "git commit" in r)
    gate = next(l for l in commit_run.splitlines() if "git diff --cached --quiet" in l)
    assert f'[ -f "$RUNNER_TEMP/{name}" ]' in gate, gate


# ------------------------------------------------- las piezas de la base (parte D, fase 2: mandan ellas)

MONTAR = "Montar la base"
PIEZAS = "Partir la base y comprobarla (bloquea el commit si falla)"
MOTIVO_MONTAR = "no se pudo montar la base desde sus piezas: esta pasada no se ha hecho"
MOTIVO_PIEZAS = "las piezas de la base no salieron iguales a la base: los datos de esta pasada no se publicaron"


def _primer_python(steps):
    return next(i for i, s in enumerate(steps) if "python3 scripts/" in (s.get("run") or ""))


def test_montar_va_antes_que_todo_lo_que_lee_la_base():
    """La base de la pasada sale de sus piezas: «Montar la base» es el primer paso que ejecuta algo de scripts/
    (en update.yml, justo antes del bot, tras la IP y la nube del runner, que así salen en el log también si no
    se puede montar; en activar.yml, antes de «Qué hay pendiente», que abre la base; en tests.yml, antes de las
    suites). Desde la fase 3, sin --contra: futbolbase.db ya no está en git."""
    for name, job in (("update.yml", "update"), ("activar.yml", "activar"), ("tests.yml", "pytest")):
        steps = _steps(_load(name), job)
        names = [s.get("name") for s in steps]
        assert MONTAR in names, name
        i = names.index(MONTAR)
        assert _primer_python(steps) == i, (name, names)
        assert steps[i]["run"].strip() == "python3 scripts/piezas.py montar", name
        assert not steps[i].get("continue-on-error") and not steps[i].get("if"), name
        # Con plazo propio: colgado, el job entero se cancelaría y no saldría el diagnóstico.
        assert 0 < steps[i].get("timeout-minutes", 0) <= 10, name
        if name != "tests.yml":
            assert steps[i].get("id") == "montar", name
    update = [s.get("name") for s in _steps(_load("update.yml"), "update")]
    assert (update.index("IP pública del runner") + 1 == update.index(MONTAR)
            == update.index("Actualizar datos desde futbolaspalmas.com y la federación") - 1)
    activar = [s.get("name") for s in _steps(_load("activar.yml"), "activar")]
    assert activar.index("Set up Node") + 1 == activar.index(MONTAR) < activar.index("Qué hay pendiente")
    pytest_job = _steps(_load("tests.yml"), "pytest")
    setup = next(i for i, s in enumerate(pytest_job) if str(s.get("uses", "")).startswith("actions/setup-python"))
    assert [s.get("name") for s in pytest_job].index(MONTAR) == setup + 1
    assert not any("Las piezas son la base" == s.get("name") for s in pytest_job), "lo hace verificar en cada subida"


def test_partir_bloquea():
    """Partir y verificar, en ese orden y justo tras «Base sana», bloquean: sin continue-on-error ni vuelta atrás
    de base/ (si fallan no se sube nada). Las suites dependen de ellas; el diagnóstico de update.yml mira también
    montar y las piezas, y la activación publica su fallo también con las piezas en rojo."""
    for name, job, cond in (("update.yml", "update", "steps.base.outcome == 'success'"),
                            ("activar.yml", "activar",
                             "steps.cambios.outputs.datos == 'true' && steps.base.outcome == 'success'")):
        steps = _steps(_load(name), job)
        names = [s.get("name") for s in steps]
        assert "Piezas de la base (en sombra)" not in names, name
        step = steps[names.index(PIEZAS)]
        assert names.index(PIEZAS) == names.index(BASE_SANA) + 1, name
        assert step.get("id") == "piezas" and not step.get("continue-on-error"), name
        assert step.get("if") == cond, name
        assert 0 < step.get("timeout-minutes", 0) <= 10, name
        assert step["run"].strip() == "python3 scripts/piezas.py partir && python3 scripts/piezas.py verificar --salud", name
        for suite in ("Tests Python (bloquean el commit si fallan)", "Tests Node (bloquean el commit si fallan)"):
            assert steps[names.index(suite)]["if"] == "steps.piezas.outcome == 'success'", (name, suite)
    _, diag = _update_step(DIAGNOSTICO)
    assert "steps.montar.outcome == 'failure'" in diag["if"] and "steps.piezas.outcome == 'failure'" in diag["if"]
    assert diag["env"]["MONTAR_OUTCOME"] == "${{ steps.montar.outcome }}"
    assert diag["env"]["PIEZAS_OUTCOME"] == "${{ steps.piezas.outcome }}"
    assert "steps.piezas.outcome == 'failure'" in _activar_step("Publicar el fallo si las pruebas fallan")["if"]


def test_las_piezas_suben_siempre_con_la_base():
    """«Commit y push si hay cambios»: git add -A base/ sin condición, dentro de la puerta de la base: todas las
    piezas de la pasada juntas o ninguna (la pasada siguiente las monta). Desde la fase 3, sin futbolbase.db. Y en
    «Subir la activación», con los datos."""
    _, step = _update_step("Commit y push si hay cambios")
    assert "env" not in step
    lines = [l.strip() for l in step["run"].splitlines() if not l.strip().startswith("#")]
    puerta = next(i for i, l in enumerate(lines) if l.startswith("if ") and "git diff --cached --quiet" in l)
    fin = next(i for i in range(puerta, len(lines)) if lines[i] == "fi")
    assert lines[puerta + 1] == "git add -A base/", lines[puerta:fin + 1]
    assert sum("base/" in l and "git add" in l for l in lines) == 1
    assert "futbolbase.db" not in " ".join(lines)
    act = _activar_step("Subir la activación")
    assert "PIEZAS" not in act["env"]
    lineas = [l.strip() for l in act["run"].splitlines()]
    dentro = lineas[lineas.index('if [ "$DATOS" = true ]; then') + 1:]
    dentro = dentro[:dentro.index("fi")]
    assert "git add -A base/" in dentro, dentro


def test_diagnostico_si_no_se_puede_montar(tmp_path):
    """Sin base montada no hay pasada: el diagnóstico (el guion de verdad, en el repositorio de mentira) sube
    solo data-health.json, el publicado, en rojo con su motivo, y el job acaba en rojo."""
    code, published, files, log = _run_diagnosis_step(tmp_path / "montar", "skipped", montar_outcome="failure")
    assert code == 1, log
    assert files == ["data-health.json"], log
    assert published == {"publicado": True, "runHealth": {"ok": False, "reasons": [MOTIVO_MONTAR]}}, log
    code, published, files, log = _run_diagnosis_step(tmp_path / "piezas", "success", piezas_outcome="failure")
    assert code == 1 and files == ["data-health.json"], log
    assert published == {"publicado": True, "runHealth": {"ok": False, "reasons": [MOTIVO_PIEZAS]}}, log


def _cargar_test_piezas():
    """La base de mentira de test_piezas.py (el esquema de verdad, dos temporadas con actas)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_base_de_piezas", ROOT / "scripts" / "tests" / "test_piezas.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _simular(steps, fallan=(), inputs=None):
    """Qué pasos de `steps` correría GitHub y cómo saldrían, con las reglas de los `if` de los pasos: sin una
    función de estado (success(), always(), cancelled(), failure()) va implícito success(); success() es «ningún
    paso anterior ha fallado» (un paso con continue-on-error que falla no cuenta). Los pasos de `fallan` (por
    nombre o id) salen en rojo; los demás que corren, en verde; las salidas de los pasos (outputs) son vacías.
    Solo las expresiones que usan los workflows de aquí. Devuelve ({nombre: outcome}, el estado del job)."""
    inputs = {"cats": "", "reintento": "0", **(inputs or {})}
    outcome, por_id, job_ok = {}, {}, True
    for st in steps:
        cond = str(st.get("if", "success()")).strip()
        if cond.startswith("${{"):
            cond = cond[3:-2].strip()
        if not re.search(r"\b(success|always|cancelled|failure)\(\)", cond):
            cond = f"success() && ({cond})"
        expr = re.sub(r"steps\.(\w+)\.outcome", lambda m: repr(por_id.get(m.group(1), "")), cond)
        expr = re.sub(r"steps\.(\w+)\.outputs\.(\w+)", "''", expr)
        expr = re.sub(r"inputs\.(\w+)", lambda m: repr(inputs[m.group(1)]), expr)
        expr = (expr.replace("&&", " and ").replace("||", " or ").replace("!cancelled()", "True")
                .replace("cancelled()", "False").replace("always()", "True").replace("success()", repr(job_ok))
                .replace("failure()", repr(not job_ok)))
        expr = re.sub(r"!(?!=)", " not ", expr)
        corre = eval(expr, {"__builtins__": {}})                          # noqa: S307 (los if de aquí)
        if not corre:
            res = "skipped"
        elif st.get("name") in fallan or (st.get("id") and st["id"] in fallan):
            res = "failure"
            job_ok = job_ok and bool(st.get("continue-on-error"))
        else:
            res = "success"
        outcome[st.get("name") or st.get("uses")] = res
        if st.get("id"):
            por_id[st["id"]] = res
    return outcome, "success" if job_ok else "failure"


def test_si_falla_lo_nuevo_el_diagnostico_y_el_relanzamiento_corren_igual():
    """Una pasada rechazada por AWS no se queda sin su informe ni sin relanzar por culpa de montar o de las
    piezas. Con todo bien, corre todo lo de antes, el commit y «Relanzar si el runner fue rechazado» con el job
    en verde (relanza si la nota de la pasada lo dice: test_una_pasada_rechazada_se_relanza_hasta_tres_veces). Si
    no se puede montar: la IP y la nube del runner ya están en el log, ni bot ni commit, el diagnóstico publica
    el informe en rojo y el relanzamiento corre (con el job en rojo no relanza: la retoma el reloj, como con
    cualquier fallo que no es del runner). Si fallan las piezas, lo mismo, con la lectura ya hecha. En el carril de
    las mayores (inputs.cats), igual. Y ni el relanzamiento ni el diagnóstico leen la base (_run_relanzar y
    _run_diagnosis_step corren sin futbolbase.db)."""
    steps = _steps(_load("update.yml"), "update")
    for cats in ("", CATS_MAYORES):
        bien, job = _simular(steps, inputs={"cats": cats})
        assert job == "success" and all(v == "success" for k, v in bien.items()
                                        if k not in (DIAGNOSTICO, LANZAR if cats else None)), bien
        assert bien[DIAGNOSTICO] == "skipped" and bien[RELANZAR] == "success"
        sin_montar, job = _simular(steps, fallan={"montar"}, inputs={"cats": cats})
        assert job == "failure"
        assert sin_montar["IP pública del runner"] == "success", "la IP y la nube, en el log antes de montar"
        for paso in ("Actualizar datos desde futbolaspalmas.com y la federación", BASE_SANA, PIEZAS,
                     "Tests Python (bloquean el commit si fallan)", "Commit y push si hay cambios", LANZAR,
                     "Pasada en rojo"):
            assert sin_montar[paso] == "skipped", (cats, paso)
        assert sin_montar[DIAGNOSTICO] == "success" and sin_montar[RELANZAR] == "success", cats
        sin_piezas, job = _simular(steps, fallan={"piezas"}, inputs={"cats": cats})
        assert job == "failure" and sin_piezas["Actualizar datos desde futbolaspalmas.com y la federación"] == "success"
        for paso in ("Tests Python (bloquean el commit si fallan)", "Tests Node (bloquean el commit si fallan)",
                     "Commit y push si hay cambios"):
            assert sin_piezas[paso] == "skipped", (cats, paso)
        assert sin_piezas[DIAGNOSTICO] == "success" and sin_piezas[RELANZAR] == "success", cats
    for paso in (DIAGNOSTICO, RELANZAR):
        run = "\n".join(l for l in next(st for st in steps if st.get("name") == paso)["run"].splitlines()
                        if not l.strip().startswith("#"))
        assert "futbolbase.db" not in run and "piezas.py" not in run, paso


def test_el_carril_de_las_mayores_monta_y_parte_como_el_bot(tmp_path):
    """carril-mayores.yml no tiene pasos propios: llama a update.yml, así que hereda «Montar la base», el paso de
    las piezas y la subida de base/. Ninguno de esos pasos mira las entradas (corren igual con cats), y el commit
    de una pasada del carril sube la base con sus piezas."""
    job = _load(CARRIL)["jobs"]["pasada"]
    assert job["uses"] == "./.github/workflows/update.yml" and "steps" not in job
    assert "workflow_call" in _triggers(_load("update.yml"))
    steps = _steps(_load("update.yml"), "update")
    for paso in (MONTAR, BASE_SANA, PIEZAS, "Commit y push si hay cambios", DIAGNOSTICO, "Poner al día la rama web"):
        st = next(s for s in steps if s.get("name") == paso)
        assert "inputs." not in str(st.get("if", "")) and "inputs." not in (st.get("run") or ""), paso
    mayores, _ = _simular(steps, inputs={"cats": CATS_MAYORES})
    for paso in (MONTAR, PIEZAS, "Commit y push si hay cambios", "Poner al día la rama web"):
        assert mayores[paso] == "success", paso
    code, files, log = _run_commit_step(tmp_path / "carril", data_changed=True, cats=CATS_MAYORES)
    assert code == 0 and {"base/comun.db", "data-x.js"} <= set(files), log


def test_pasada_en_seco_sube_solo_la_pieza_que_cambia(tmp_path):
    """Los guiones de verdad de «Montar la base», «Base sana», «Partir la base y comprobarla» y «Commit y push si
    hay cambios» (y el diagnóstico, cuando GitHub lo lanzaría), con piezas.py, base_sana.py y lo que importan
    copiados, en un clon de un repositorio de mentira con su remoto, las piezas de una base con el esquema de
    verdad en git y, desde la fase 3, sin futbolbase.db (el .gitignore de verdad la deja fuera). Cada pasada parte
    de un checkout limpio de main, como en GitHub. 1-2: sube solo la pieza que cambia; 3: nada publicado cambia,
    ninguna pieza; 4: cortada a mitad de una pieza, no sube nada más que el diagnóstico; 5: la siguiente monta y
    sube; 6: alguien sube a mano una pieza rota, y la pasada no se hace."""
    import shutil
    import sqlite3
    tp = _cargar_test_piezas()
    steps = _steps(_load("update.yml"), "update")
    por_nombre = {s.get("name"): s for s in steps}
    git, remote, work, env = _repo(tmp_path / "repo", {"data-x.js": "publicado", "index.html": "i", "sw.js": "s",
                                                       "data-health.json": "{}\n"})
    (work / "scripts").mkdir()
    for name in ("piezas.py", "base_sana.py", "source_health.py", "portal_config.py", "escritura.py", "db.py",
                 "categorias.py"):
        shutil.copy2(ROOT / "scripts" / name, work / "scripts" / name)
    shutil.copy2(ROOT / ".gitignore", work / ".gitignore")
    tp._base(work / "futbolbase.db")
    hecho = subprocess.run(["python3", "scripts/piezas.py", "partir"], cwd=work, env=env, capture_output=True,
                           text=True, timeout=120)
    assert hecho.returncode == 0, hecho.stdout + hecho.stderr
    git("add", ".", cwd=work)
    git("commit", "-m", "los guiones y las piezas de la base", cwd=work)
    git("push", "origin", "main", cwd=work)
    assert "futbolbase.db" not in git("ls-files", cwd=work).split(), "desde la fase 3, fuera de git"

    def un_gol_mas(temporada):
        conn = sqlite3.connect(work / "futbolbase.db", isolation_level=None)
        mid = tp._partidos_con_acta(conn, temporada)[-1]
        local = conn.execute("SELECT home_team_id FROM matches WHERE id = ?", (mid,)).fetchone()[0]
        conn.execute("INSERT INTO match_events (match_id, team_id, player_id, kind, minute, goal_type) "
                     "VALUES (?, ?, ?, 'goal', 33, 'normal')", (mid, local, local * 10 + 1))
        conn.execute("UPDATE appearances SET goals = goals + 1 WHERE match_id = ? AND team_id = ? AND ord = 1",
                     (mid, local))
        conn.close()

    def correr(nombre, extra=None):
        done = subprocess.run(["bash", "-e", "-c", por_nombre[nombre]["run"]], cwd=work, env={**env, **(extra or {})},
                              capture_output=True, text=True, timeout=180)
        return done.returncode, done.stdout + done.stderr

    def pasada(lectura, corte=None):
        """Checkout limpio de main, montar, la «lectura» (lo que haría el bot en la base), y los pasos que GitHub
        ejecutaría según cómo salgan los anteriores. Devuelve (resultados, ficheros del último commit, log)."""
        git("fetch", "-q", "origin", cwd=work)
        git("reset", "-q", "--hard", "origin/main", cwd=work)
        git("clean", "-fdqx", cwd=work)
        r, log = {}, ""
        code, out = correr(MONTAR)
        r[MONTAR], log = code, log + out
        if code == 0:
            lectura()
            code, out = correr(BASE_SANA)
            r[BASE_SANA], log = code, log + out
            assert code == 0, log
            code, out = correr(PIEZAS, {"PIEZAS_CORTE_PRUEBA": corte} if corte else None)
            r[PIEZAS], log = code, log + out
            if code == 0:                  # success(): las suites (aquí no) y el commit
                code, out = correr("Commit y push si hay cambios", {"RUNNER_TEMP": env["RUNNER_TEMP"]})
                assert code == 0, log + out
                log += out
        if r[MONTAR] or r.get(PIEZAS):      # lo que GitHub lanzaría: el diagnóstico
            assert "${{" not in por_nombre[DIAGNOSTICO]["run"]
            de = _diagnosis_env(por_nombre[DIAGNOSTICO], "skipped" if r[MONTAR] else "success",
                                "skipped" if r[MONTAR] else "success",
                                montar_outcome="failure" if r[MONTAR] else "success",
                                piezas_outcome="skipped" if r[MONTAR] else "failure")
            code, out = correr(DIAGNOSTICO, de)
            r[DIAGNOSTICO], log = code, log + out
        return r, sorted(git("show", "--name-only", "--format=", "main", cwd=remote).split()), log

    def lectura(temporada, n):
        def hacer():
            un_gol_mas(temporada)
            (work / "data-x.js").write_text(f"pasada {n}", encoding="utf-8")
        return hacer

    # 1 y 2: la pieza que cambia y el manifiesto, y ninguna otra pieza (ni la base).
    for n, temporada in ((1, "2024-2025"), (2, "2025-2026")):
        r, ficheros, log = pasada(lectura(temporada, n))
        assert r[MONTAR] == 0 and r[PIEZAS] == 0, log
        assert "montada " in log and "piezas iguales a la base: " in log, log
        assert ficheros == [f"base/actas-{temporada}.db", "base/piezas.json", "data-x.js"], log
    # 3. Cambia la base, pero nada publicado (solo el informe): ni la base ni las piezas.
    def solo_el_informe():
        un_gol_mas("2024-2025")
        (work / "data-health.json").write_text('{"pasada": 3}\n', encoding="utf-8")
    r, ficheros, log = pasada(solo_el_informe)
    assert r[PIEZAS] == 0 and ficheros == ["data-health.json"], log
    # 4. Cortada dentro de una pieza: ni datos ni base ni piezas; el diagnóstico, en rojo, y nada más.
    r, ficheros, log = pasada(lectura("2025-2026", 4), corte="dentro:1")
    assert r[PIEZAS] != 0 and r[DIAGNOSTICO] == 1, log
    assert ficheros == ["data-health.json"], log
    assert json.loads(git("show", "main:data-health.json", cwd=remote))["runHealth"]["reasons"] == [MOTIVO_PIEZAS]
    assert git("show", "main:data-x.js", cwd=remote) == "pasada 2"
    # Lo que quedó en main es una base y sus piezas iguales: la pasada siguiente monta.
    r, ficheros, log = pasada(lectura("2025-2026", 5))
    assert r[MONTAR] == 0 and r[PIEZAS] == 0, log
    assert ficheros == ["base/actas-2025-2026.db", "base/piezas.json", "data-x.js"], log
    # 6. Alguien sube a mano una pieza rota (otro clon): no se monta, la pasada no se hace y lo dice.
    otro = tmp_path / "repo" / "otro"
    git("clone", "-q", str(remote), str(otro), cwd=tmp_path)
    pieza = otro / "base" / "actas-2024-2025.db"
    pieza.write_bytes(pieza.read_bytes()[: pieza.stat().st_size // 2])
    git("commit", "-qam", "una pieza a mano", cwd=otro)
    git("push", "-q", "origin", "main", cwd=otro)
    antes = git("rev-parse", "main", cwd=remote)
    r, ficheros, log = pasada(lambda: pytest.fail("sin base montada no se lee nada"))
    assert r[MONTAR] == 1 and PIEZAS not in r, log
    assert "actas-2024-2025.db" in log, log
    assert ficheros == ["data-health.json"], log
    assert git("rev-parse", "main~1", cwd=remote) == antes, "solo el diagnóstico encima de la subida a mano"
    # (el motivo de la pasada 4 sigue: aquí no hay bot que reescriba runHealth en la 5)
    assert MOTIVO_MONTAR in json.loads(git("show", "main:data-health.json", cwd=remote))["runHealth"]["reasons"]


def _sin_comentarios(run):
    return "\n".join(l for l in (run or "").splitlines() if not l.strip().startswith("#"))


def test_ningun_workflow_sube_ni_restaura_futbolbase_db():
    """Parte D, fase 3: futbolbase.db no está en git. Ningún workflow la añade ni la saca de git (git checkout
    HEAD -- futbolbase.db fallaría: no está en HEAD); la base va y vuelve en sus piezas (base/)."""
    for path in sorted(WF_DIR.glob("*.yml")):
        for job in _load(path.name)["jobs"].values():
            for st in job.get("steps", []):
                run = _sin_comentarios(st.get("run"))
                assert not any("futbolbase.db" in p for p in _git_add_paths(run)), (path.name, st.get("name"))
                assert not re.search(r"git (checkout|restore|show)[^\n]*futbolbase\.db", run), (path.name, st.get("name"))
    lineas = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/futbolbase.db" in lineas and "/futbolbase.db.piezas" in lineas
    hecho = subprocess.run(["git", "ls-files", "--error-unmatch", "futbolbase.db"], cwd=ROOT, capture_output=True)
    if (ROOT / ".git").exists():
        assert hecho.returncode != 0, "futbolbase.db sigue en git"


def _paso(steps, nombre):
    return next(i for i, st in enumerate(steps) if st.get("name") == nombre)


def test_los_que_leen_la_base_la_montan():
    """Parte D, fase 3 (docs/almacenamiento.md, «Quién lee la base»): cada workflow que abre futbolbase.db la monta
    de sus piezas antes de su primer paso de Python que la lee. update.yml (y con él el carril de las mayores),
    activar.yml y el job pytest de tests.yml: «Montar la base» es su primer paso de scripts/. historico.yml: en su
    checkout, antes de nada (la descarga del detalle lee los códigos de venues; sin base se los saltaría en
    silencio) y, en la copia de la prueba (un worktree de main, sin la base), antes de «Importar sin red», en su
    carpeta. freno-fiflp.yml: solo la parte común (los grupos), antes del experimento. Ninguno con
    continue-on-error: sin base no se hace nada que la lea."""
    montar = "python3 scripts/piezas.py montar"
    for name, job in (("update.yml", "update"), ("activar.yml", "activar"), ("tests.yml", "pytest")):
        steps = _steps(_load(name), job)
        i = _paso(steps, MONTAR)
        assert _primer_python(steps) == i and steps[i]["run"].strip() == montar, name
    assert _load(CARRIL)["jobs"]["pasada"]["uses"] == "./.github/workflows/update.yml"
    # El histórico: su checkout y su copia.
    steps = _steps(_load(HISTORICO), "carril")
    i = _paso(steps, MONTAR)
    st = steps[i]
    assert _primer_python(steps) == i and st["run"].strip() == montar and "if" not in st
    assert not st.get("continue-on-error") and 0 < st.get("timeout-minutes", 0) <= 10
    assert i < _paso(steps, "Descargar") and i < _paso(steps, "¿Qué toca?")
    copia = steps[_paso(steps, "Montar la base de la copia")]
    importar = steps[_paso(steps, "Importar sin red")]
    assert _paso(steps, "Preparar la copia") < _paso(steps, "Montar la base de la copia") < _paso(steps, "Importar sin red")
    assert copia["run"].strip() == montar and copia["if"] == importar["if"] == "steps.toca.outputs.accion == 'probar'"
    assert copia["working-directory"] == importar["working-directory"] == "${{ runner.temp }}/prueba"
    assert not copia.get("continue-on-error")
    for paso in ("Base sana", "Tests Python", "Tests Node"):
        assert steps[_paso(steps, paso)]["working-directory"] == "${{ runner.temp }}/prueba", paso
    # El experimento del freno: solo la parte común.
    steps = _steps(_load("freno-fiflp.yml"), "freno")
    i = _paso(steps, "Montar la base (solo la parte común)")
    assert _primer_python(steps) == i and steps[i]["run"].strip() == montar + " --solo-comun"
    assert i < _paso(steps, "Experimento") and not steps[i].get("continue-on-error")
    # Y nadie más ejecuta lo que la abre: los demás workflows no llaman a ninguno de estos.
    lectores = ("fetch_futbolaspalmas.py", "base_sana.py", "activar_auto.py", "freno_experimento.py",
                "fetch_fiflp_detalle.py", "prueba_historico.py importar", "historico.py descargar", "pytest",
                "generate_js.py", "descarga.py preparar")
    con_montar = {"update.yml", "activar.yml", "tests.yml", HISTORICO, "freno-fiflp.yml"}
    for path in sorted(WF_DIR.glob("*.yml")):
        if path.name in con_montar:
            continue
        texto = "\n".join(_sin_comentarios(st.get("run")) for j in _load(path.name)["jobs"].values()
                          for st in j.get("steps", []))
        assert not any(l in texto for l in lectores), path.name


def test_tests_yml_lanza_las_suites_sobre_la_base_montada():
    """La suite de tests.yml, sobre la base montada de las piezas (con la prueba de la base real partida y
    montada, PIEZAS_REAL); y un cambio solo en base/ lanza tests.yml."""
    steps = _steps(_load("tests.yml"), "pytest")
    names = [s.get("name") for s in steps]
    assert names.index(MONTAR) < names.index("Run Python tests")
    assert steps[names.index("Run Python tests")]["env"]["PIEZAS_REAL"] == "1"
    trig = _triggers(_load("tests.yml"))
    for event in ("push", "pull_request"):
        paths = trig[event]["paths"]
        assert "base/**" in paths and "futbolbase.db" not in paths, event          # fase 3: ya no está en git


def test_las_piezas_no_se_suben_sueltas():
    """.gitignore: el diario de una pieza a medio escribir y la marca de qué piezas dieron la base montada no
    van a git."""
    lineas = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "base/*.db-journal" in lineas and "/futbolbase.db.piezas" in lineas


# ---------------------------------------------------------------- tests.yml

def test_tests_yml_is_named_tests():
    """El modo estricto de test_build_crests.py (sus 8 pruebas @LIVE, que se saltan dentro de un bot)
    depende de que este workflow se llame exactamente «Tests»: ver _strict() en test_build_crests.py. Si
    cambiara aquí sin cambiar allí, esas pruebas se saltarían en el CI sin avisar."""
    assert _load("tests.yml").get("name") == "Tests"


def test_tests_yml_has_schedule_and_dispatch():
    trig = _triggers(_load("tests.yml"))
    assert "workflow_dispatch" in trig, "tests.yml needs workflow_dispatch"
    crons = [e.get("cron") for e in (trig.get("schedule") or [])]
    assert "30 5 * * *" in crons, "tests.yml needs the daily 05:30 UTC safety-net cron"


def test_tests_yml_node_job_uses_glob():
    runs = " ".join(_runs(_load("tests.yml"), "node-tests"))
    assert "node --test scripts/tests/test_*.mjs" in runs, (
        "node job must use the test_*.mjs glob (contract C5) so new suites "
        "like test_sp2_modules.mjs run without wiring"
    )


def test_tests_yml_paths_cover_known_gaps():
    trig = _triggers(_load("tests.yml"))
    for event in ("push", "pull_request"):
        paths = trig[event]["paths"]
        assert "scripts/**.json" in paths, f"{event} paths must include scripts/**.json"
        assert ".github/workflows/update.yml" in paths, (
            f"{event} paths must include .github/workflows/update.yml"
        )
        assert ".github/workflows/reloj.yml" in paths, f"{event} paths must include .github/workflows/reloj.yml"
        # La hoja es acta.css; un PR que
        # solo la toque debe correr las pruebas de contraste y de CSS.
        assert "acta.css" in paths, f"{event} paths must include acta.css"


def test_tests_yml_paths_cover_docs_and_pc():
    """El bot pasa todas las pruebas antes de publicar, y algunas leen el README, los documentos (las órdenes
    de gh, en test_identidad_v2.mjs), el diseño de v2 y pc/: un cambio que solo toque eso tiene que lanzar
    tests.yml, o el primer rojo sería el de la pasada siguiente del bot, que dejaría de publicar."""
    trig = _triggers(_load("tests.yml"))
    for event in ("push", "pull_request"):
        paths = trig[event]["paths"]
        for wanted in ("README.md", "docs/*.md", "docs/superpowers/specs/**", "pc/**"):
            assert wanted in paths, f"{event} paths must include {wanted}"


def test_tests_yml_runs_the_pc_tests():
    """Las pruebas de las herramientas del PC (pc/copia y pc/reloj) corren en CI, con -W error, cada una como
    dice su README: la de la copia desde su carpeta, que es la que hace importable su paquete (copia)."""
    steps = _steps(_load("tests.yml"), "pc-tests")
    runs = [(step.get("working-directory"), step.get("run") or "") for step in steps]
    assert "pip install -r scripts/requirements-tests.txt" in " ".join(run for _, run in runs)
    assert ("pc/copia", "python3 -m pytest tests -q -W error") in runs, runs
    assert (None, "python3 -m pytest pc/reloj/tests -q -W error") in runs, runs


def test_tests_yml_comprueba_la_reconstruccion():
    """La prueba lenta de scripts/reconstruir.py (RECONSTRUIR=1, minutos sobre la base de verdad) va en un paso
    propio del job de Python de tests.yml, después de la suite; la suite que pasa el bot en cada pasada la salta
    (ni update.yml ni activar.yml ponen RECONSTRUIR)."""
    steps = _steps(_load("tests.yml"), "pytest")
    pasos = [i for i, step in enumerate(steps) if "test_reconstruir.py" in (step.get("run") or "")]
    assert len(pasos) == 1, [step.get("name") for step in steps]
    paso = steps[pasos[0]]
    assert str((paso.get("env") or {}).get("RECONSTRUIR")) == "1", paso
    assert paso["run"].strip() == "python3 -m pytest scripts/tests/test_reconstruir.py -q", paso["run"]
    suite = next(i for i, step in enumerate(steps) if (step.get("run") or "").strip() == "python -m pytest scripts/tests/ -v")
    assert suite < pasos[0]
    assert not [step for step in steps if step is not paso and "RECONSTRUIR" in repr(step)]
    for name in ("update.yml", "activar.yml"):
        assert "RECONSTRUIR" not in (WF_DIR / name).read_text(encoding="utf-8"), name


def test_tests_yml_render_smoke_intact():
    runs = " ".join(_runs(_load("tests.yml"), "render-smoke"))
    assert "node scripts/tests/render-smoke.mjs" in runs


def test_tests_yml_frescura_smoke():
    """La frescura tras una subida de datos (frescura-smoke.mjs) corre en CI, en un job con
    Playwright; publica sobre una copia con python3 (generate_js y precache.py) y sin esbuild."""
    runs = _runs(_load("tests.yml"), "render-smoke")
    assert "npm install --no-save --package-lock=false playwright@1.58.0" in runs
    assert "node scripts/tests/frescura-smoke.mjs" in runs
    assert not any("empaquetar" in run for run in runs)


def test_tests_yml_aislamiento_smoke_job():
    """v1 y v2 en el mismo origen, con sus SW de verdad (aislamiento-smoke.mjs): su propio job, con
    Playwright y Chrome como los demás smokes de navegador."""
    runs = _runs(_load("tests.yml"), "aislamiento-smoke")
    assert "npm install --no-save --package-lock=false playwright@1.58.0" in runs
    assert "node scripts/tests/aislamiento-smoke.mjs" in runs


def test_tests_yml_instala_esbuild_antes_de_las_suites():
    """Las pruebas que empaquetan de verdad (test_empaquetar.py, test_publicar.py) se saltan sin esbuild:
    en tests.yml lo instala el lockfile de scripts/empaquetar antes de cada suite, para que corran; el bot
    (update.yml) y la activación (activar.yml) nunca empaquetan, y no lo instalan."""
    data = _load("tests.yml")
    for job, suite in (("pytest", "python -m pytest scripts/tests/"), ("node-tests", "node --test scripts/tests/test_*.mjs")):
        runs = _runs(data, job)
        install = next((i for i, run in enumerate(runs) if run.strip() == "npm ci --prefix scripts/empaquetar"), None)
        tests = next((i for i, run in enumerate(runs) if suite in run), None)
        assert install is not None and tests is not None and install < tests, (job, runs)
        assert any(step.get("uses") == "actions/setup-node@v5" for step in _steps(data, job)), job
    for name in ("update.yml", "activar.yml"):
        assert "empaquetar" not in (WF_DIR / name).read_text(encoding="utf-8"), name
    trig = _triggers(data)
    for event in ("push", "pull_request"):
        for wanted in ("scripts/empaquetar/**", "dist/**"):
            assert wanted in trig[event]["paths"], f"{event} paths must include {wanted}"


def test_tests_yml_pasa_las_pruebas_de_publicacion_sin_esbuild_como_el_bot():
    """El bot (update.yml, activar.yml) pasa pytest sin esbuild y tests.yml, con él: una prueba que solo falla
    sin esbuild pasaba en verde en CI y paraba al bot. Un paso, antes
    del npm ci de empaquetar, pasa sin esbuild las que dependen de si lo hay: las que importan codigo o
    publicar, y las del precache."""
    steps = _steps(_load("tests.yml"), "pytest")
    names = [step.get("name") for step in steps]
    assert "Pruebas de publicación sin esbuild (como el bot)" in names, names
    sin = names.index("Pruebas de publicación sin esbuild (como el bot)")
    install = next(i for i, step in enumerate(steps) if (step.get("run") or "").strip() == "npm ci --prefix scripts/empaquetar")
    assert sin < install, names
    pip = next(i for i, step in enumerate(steps) if "pip install -r scripts/requirements-tests.txt" in (step.get("run") or ""))
    assert pip < sin, names
    run = steps[sin]["run"]
    assert run.startswith("python3 -m pytest ") and "npm" not in run, run
    importan = sorted(path.name for path in (ROOT / "scripts" / "tests").glob("test_*.py")
                      if re.search(r"^\s*(?:import|from)\s+(?:codigo|publicar)\b", path.read_text(encoding="utf-8"), re.M))
    for name in sorted({*importan, "test_publicar.py", "test_empaquetar.py", "test_precache.py"}):
        assert f"scripts/tests/{name}" in run, name


def test_tests_yml_pytest_installs_pyyaml():
    runs = " ".join(_runs(_load("tests.yml"), "pytest"))
    assert "pip install -r scripts/requirements-tests.txt" in runs, runs
    assert "pyyaml" in _requisitos("requirements-tests.txt"), "test_workflows.py imports yaml"


def test_python_tests_run_without_playwright():
    """El job pytest de tests.yml no instala Playwright (update.yml sí): una prueba que lo importa
    tal cual tumba el job (test_bot_plazo). Las que necesitan navegador lo piden con
    pytest.importorskip, mejor dentro de la prueba o de un fixture, para no saltarse las demás."""
    runs = " ".join(_runs(_load("tests.yml"), "pytest"))
    assert "playwright" not in runs
    for path in sorted((ROOT / "scripts" / "tests").glob("test_*.py")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            assert not re.match(r"\s*(?:import|from)\s+playwright\b", line), f"{path.name}:{n}: {line.strip()}"


# Lo que se instala con pip va fijado en dos ficheros: con «lo último del día», una
# versión nueva de Playwright (y su Chromium) entraba en el bot sin que nadie la probara.
REQUISITOS = ROOT / "scripts"
PIP_DESDE_FICHERO = re.compile(r"pip3? install (?:--dry-run )?-r scripts/requirements-(?:tests|bot)\.txt")


def _requisitos(nombre):
    """{paquete: versión} de un fichero de requisitos, sin comentarios, líneas vacías ni `-r`."""
    fijados = {}
    for line in (REQUISITOS / nombre).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith(("#", "-r")):
            paquete, _, version = line.partition("==")
            fijados[paquete] = version
    return fijados


def test_requisitos_fijados():
    """Cada paquete con su versión exacta; solo lo que los workflows instalan por nombre (no es un fichero de
    bloqueo: las dependencias de cada uno las resuelve pip), y el del bot incluye el de las pruebas."""
    for nombre in ("requirements-tests.txt", "requirements-bot.txt"):
        for line in (REQUISITOS / nombre).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith(("#", "-r")):
                assert re.fullmatch(r"[a-z0-9_-]+==\d+(\.\d+)+", line), f"{nombre}: {line}"
    assert set(_requisitos("requirements-tests.txt")) == {"pytest", "pyyaml"}
    assert set(_requisitos("requirements-bot.txt")) == {"playwright"}
    bot = (REQUISITOS / "requirements-bot.txt").read_text(encoding="utf-8").splitlines()
    assert "-r requirements-tests.txt" in [line.strip() for line in bot]


def test_pip_solo_desde_los_ficheros():
    """Ningún workflow instala con pip un paquete por nombre: solo desde los ficheros de requisitos; y quien
    baja Chromium (playwright install) instala antes el Playwright fijado."""
    for name in sorted(WORKFLOWS):
        runs = _all_runs(name)
        for run in runs:
            for m in re.finditer(r"\bpip3?\s+install\b[^\n]*", run):
                assert PIP_DESDE_FICHERO.fullmatch(m.group(0).strip()), f"{name}: {m.group(0)}"
        texto = "\n".join(runs)
        if "playwright install" in texto:
            bot = texto.find("pip install -r scripts/requirements-bot.txt")
            assert 0 <= bot < texto.find("playwright install"), name


def test_ci_sin_playwright_de_python():
    """tests.yml instala las dependencias de las pruebas, no las del bot (sus pruebas corren sin Playwright de
    Python: test_python_tests_run_without_playwright); del fichero del bot solo comprueba que se resuelve."""
    data = _load("tests.yml")
    pytest_runs = _runs(data, "pytest")
    assert "pip install -r scripts/requirements-tests.txt" in pytest_runs
    assert "pip install -r scripts/requirements-tests.txt" in _runs(data, "pc-tests")
    for run in _all_runs("tests.yml"):
        for m in re.finditer(r"\bpip3?\s+install\b[^\n]*requirements-bot\.txt", run):
            assert "--dry-run" in m.group(0), m.group(0)
    steps = _steps(data, "pytest")
    names = [step.get("name") for step in steps]
    assert "Dependencias del bot instalables" in names, names
    paso = names.index("Dependencias del bot instalables")
    assert steps[paso]["run"].strip() == "pip install --dry-run -r scripts/requirements-bot.txt"
    instala = next(i for i, step in enumerate(steps) if "requirements-tests.txt" in (step.get("run") or ""))
    assert instala < paso, names
    trig = _triggers(data)
    for event in ("push", "pull_request"):
        assert "scripts/requirements-*.txt" in trig[event]["paths"], f"{event}: subir una versión corre las pruebas"


@pytest.mark.parametrize("name,job", [("update.yml", "update"), ("activar.yml", "activar")])
def test_node_fijado_en_el_bot(name, job):
    """El bot corre sus pruebas de Node con el Node 22 de setup-node, como tests.yml, y no con el que traiga
    la imagen del runner."""
    steps = _steps(_load(name), job)
    setup = [i for i, step in enumerate(steps) if str(step.get("uses", "")).startswith("actions/setup-node@")]
    assert len(setup) == 1, name
    assert steps[setup[0]]["with"]["node-version"] == "22", name
    node = next(i for i, step in enumerate(steps) if re.search(r"(?:^|\s)node\s", step.get("run") or ""))
    assert "node --test scripts/tests/test_*.mjs" in steps[node]["run"], (name, steps[node].get("name"))
    assert setup[0] < node, name


def test_tests_yml_paths_cover_fonts_icons_and_crests():
    """Un cambio que solo toque la fuente, los iconos o los escudos corre las
    pruebas que los miran (test_rediseno_assets, test_build_icons, test_build_crests y el precache de
    test_sw_fixes)."""
    trig = _triggers(_load("tests.yml"))
    for event in ("push", "pull_request"):
        paths = trig[event]["paths"]
        for wanted in ("fonts/**", "icons/**", "escudos/**"):
            assert wanted in paths, f"{event} paths must include {wanted}"


# La versión mayor más baja de cada acción que corre en Node 24, según sus notas de versión:
# checkout v5.0.0 («Update actions checkout to use node 24»), setup-python v6.0.0
# («Upgrade to node 24») y setup-node v5.0.0 («Upgrade action to use node24»). Otra acción, u otra
# versión, se comprueba antes en sus notas y se apunta aquí. Rige para los workflows de la lista de abajo
# (update.yml, el bot, empuja data-health.json varias veces al día y ejerce el cambio en horas).
NODE24 = {"actions/checkout": "v5", "actions/setup-python": "v6", "actions/setup-node": "v5"}


@pytest.mark.parametrize("name", ["tests.yml", "update.yml", "reloj.yml", "activar.yml", "discover-fiflp.yml",
                                  "fetch-fiflp-islas.yml", "historico.yml"])
def test_actions_run_on_node24(name):
    data = _load(name)
    uses = [step["uses"] for job in data["jobs"].values() for step in job["steps"] if "uses" in step]
    assert uses, f"{name} sin acciones"
    for ref in uses:
        action, _, version = ref.partition("@")
        assert NODE24.get(action) == version, f"{name}, {ref}: en Node 24 va {action}@{NODE24.get(action, '?')}"


# La imagen de los runners, fijada en todos los workflows: ubuntu-latest pasa a
# Ubuntu 26 el 19/10/2026, y el bot, con el Python 3.11 de setup-python, podría quedarse sin él. Una
# imagen nueva se prueba antes y se cambia aquí y en los workflows a la vez.
def test_every_workflow_pins_its_runner_image():
    """Un job que llama a otro workflow (uses: carril-mayores.yml) no tiene runner: corre en el del llamado."""
    workflows = sorted(WF_DIR.glob("*.yml"))
    wrong = {f"{path.name} {job}": spec.get("runs-on")
             for path in workflows for job, spec in _load(path.name)["jobs"].items()
             if spec.get("runs-on") != "ubuntu-24.04" and "uses" not in spec}
    assert workflows and wrong == {}, wrong


# ------------------------------------------------- update.yml (la subida)

def test_update_push_rebases_and_retries():
    """El bot tarda hasta ~30 min con las actas de la federación: un push ajeno a
    main en ese rato no debe tirar el trabajo («rejected»)."""
    runs = _runs(_load("update.yml"), "update")
    commit_run = next(r for r in runs if "Actualización automática" in r and "git commit" in r)
    assert "git pull --rebase --autostash origin main" in commit_run, "con cambios sin subir, git no rebasa"
    assert "git rebase --abort" in commit_run


# ----------------------------------------------- actas-federacion.yml
#
# Se queda hasta que el dueño decida (PENDIENTE_DEL_DUENO, abajo): hace dos cosas que el carril del histórico no
# cubre, --reindex y --refrescar.

def test_actas_federacion_chains_per_season_survives_a_timeout_and_stops_when_stuck():
    data = _load("actas-federacion.yml")
    assert "${{ inputs.temporada }}" in data["concurrency"]["group"], "una cadena por temporada"
    steps = data["jobs"]["scrape"]["steps"]
    scrape = next(s for s in steps if "fetch_fiflp_actas.py" in s.get("run", ""))
    assert scrape["env"].get("PYTHONUNBUFFERED") == "1", "sin búfer: el log no se pierde si se corta"
    nxt = next(s for s in steps if s.get("name") == "Siguiente tanda")
    assert nxt["if"] == "${{ !cancelled() }}"
    assert "fetched" in nxt["run"] and "unenumerated_comps" in nxt["run"]


def test_actas_federacion_no_cancela_una_tanda_en_marcha():
    """Una tanda lanzada mientras corre otra de su cadena espera: cancelarla tiraría horas de descarga."""
    assert _load("actas-federacion.yml")["concurrency"].get("cancel-in-progress") is False


def test_scrapes_launch_the_bot_to_import_what_they_uploaded():
    for name in ("actas-federacion.yml",):
        data = _load(name)
        assert data["permissions"].get("actions") == "write", name
        step = next(s for s in data["jobs"]["scrape"]["steps"] if s.get("name") == "Importar y publicar (bot)")
        assert "gh workflow run update.yml" in step["run"] and step["if"] == "${{ !cancelled() }}", name


def test_the_bot_works_on_the_current_main_not_on_the_dispatch_commit():
    """Un workflow_dispatch en cola usa el commit del momento en que se lanzó; el bot, que sube la
    base, tiene que partir del main de cuando arranca."""
    steps = _load("update.yml")["jobs"]["update"]["steps"]
    checkout = next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout"))
    assert checkout.get("with", {}).get("ref") == "main"


# ------------------------------------------------------------ historico.yml
#
# El carril del histórico (scripts/historico.py): un solo workflow, con un job para el encargo y otro para el
# carril, que no comparte grupo con el bot, sube solo lo suyo y no se relanza tras un runner rechazado.

HISTORICO = "historico.yml"
CONDICION_CARRIL = "${{ always() && needs.encargo.result != 'failure' && needs.encargo.result != 'cancelled' }}"
# actas-federacion.yml se queda hasta que el dueño decida: hace dos cosas que el carril no cubre (--reindex, volver
# a enumerar una competición ya enumerada, y --refrescar, releer actas sin todo el cuerpo técnico; 316 de 2025-26
# por releer el 25/11/2026). Cuando se quite, se quita de aquí y de WORKFLOWS.
PENDIENTE_DEL_DUENO = {"actas-federacion.yml"}


def _historico():
    data = _load(HISTORICO)
    assert set(data["jobs"]) == {"encargo", "carril"}
    return data


def _carril_step(name):
    return next(s for s in _steps(_historico(), "carril") if s.get("name") == name)


def test_historico_un_solo_carril():
    data = _historico()
    carril = data["jobs"]["carril"]
    assert carril["concurrency"] == {"group": "historico-federacion", "cancel-in-progress": False}
    assert carril["concurrency"]["group"] != "update-data" and "concurrency" not in data
    assert data["name"] == "Histórico de la federación (un solo carril)"
    for path in sorted(WF_DIR.glob("*.yml")):
        if path.name == HISTORICO:
            continue
        texto = path.read_text(encoding="utf-8")
        assert "fetch_fiflp_goleadores.py" not in texto and "fetch_fiflp_detalle.py" not in texto, path.name
        if "fetch_fiflp_actas.py" in texto:
            assert path.name in PENDIENTE_DEL_DUENO, path.name
    # El carril lo ejecuta todo por historico.py (la orden de cada descargador sale de historico.argumentos).
    assert "historico.py descargar" in _carril_step("Descargar")["run"]


def test_el_encargo_no_se_pierde_si_cancelan_el_carril():
    data = _historico()
    encargo, carril = data["jobs"]["encargo"], data["jobs"]["carril"]
    assert encargo["concurrency"] == {"group": "historico-encargo", "cancel-in-progress": False}
    assert encargo["if"] == "${{ github.event_name == 'workflow_dispatch' && inputs.accion != 'seguir' }}"
    adds = [p for step in encargo["steps"] for p in _git_add_paths(step.get("run") or "")]
    assert adds == ["scripts/historico/plan.json"], adds
    assert carril["needs"] == "encargo" and carril["if"] == CONDICION_CARRIL
    checkout = next(s for s in encargo["steps"] if str(s.get("uses", "")).startswith("actions/checkout"))
    assert checkout["with"]["ref"] == "main"
    paso = next(s for s in encargo["steps"] if "historico.py" in (s.get("run") or "") and "encargar" in s["run"])
    for entrada in ("ACCION", "TEMPORADAS", "CATEGORIAS", "TRABAJOS", "CALENDARIO"):
        assert f'"${entrada}"' in paso["run"], entrada


def test_historico_disparadores_y_entradas():
    """Solo workflow_dispatch: lo lanza el reloj (reloj.yml, cada hora y media), el propio carril (paso «Siguiente») o el dueño.
    Su cron ('47 */3 * * *') GitHub lo perdía (el 25/11/2026, el de las 18:47 y el de las 21:47 UTC)."""
    data = _historico()
    trig = _triggers(data)
    assert set(trig) == {"workflow_dispatch"} and "schedule" not in trig, "lo lanza el reloj (reloj.yml)"
    texto = (WF_DIR / HISTORICO).read_text(encoding="utf-8")
    cabecera = "\n".join(l for l in texto.split("\non:")[0].splitlines() if l.startswith("#"))
    assert "reloj.yml" in cabecera and "'47 */3 * * *'" in cabecera, "quién lo lanza y por qué ya no tiene cron"
    entradas = trig["workflow_dispatch"]["inputs"]
    assert entradas["accion"]["type"] == "choice"
    assert entradas["accion"]["options"] == ["seguir", "encargar", "parar", "reanudar", "reintentar"]
    assert entradas["accion"]["default"] == "seguir"
    assert {k: v.get("default") for k, v in entradas.items() if k != "accion"} == {
        "temporadas": "", "categorias": "alevin", "trabajos": "goleadores,actas,detalle,escudos", "calendario": ""}
    assert data["permissions"] == {"contents": "write", "actions": "write"}
    for run in _all_runs(HISTORICO):
        assert "${{ inputs." not in run and "${{" not in run, run
    # Las acciones del encargo son las órdenes de historico.py.
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import historico
    assert historico.TRABAJOS == ("goleadores", "actas", "detalle", "calendario", "escudos")
    assert set(entradas["trabajos"]["default"].split(",")) <= set(historico.TRABAJOS)


def test_historico_prueba_en_una_copia():
    for name in ("Importar sin red", "Base sana", "Tests Python", "Tests Node"):
        step = _carril_step(name)
        assert step["working-directory"] == "${{ runner.temp }}/prueba", name
        assert step.get("continue-on-error") is True, name
    assert _carril_step("Importar sin red")["if"] == "steps.toca.outputs.accion == 'probar'"
    assert _carril_step("Base sana")["if"] == "steps.importar.outcome == 'success'"
    assert _carril_step("Tests Python")["if"] == "steps.base.outcome == 'success'"
    assert _carril_step("Tests Node")["if"] == "steps.pytest.outcome == 'success'"
    assert "--salud" not in _carril_step("Base sana")["run"]
    preparar = _carril_step("Preparar la copia")["run"]
    assert 'git worktree add --detach "$RUNNER_TEMP/prueba" HEAD' in preparar
    assert 'cuarentena.py promover --raiz "$RUNNER_TEMP/prueba" --trabajos "$TRABAJOS"' in preparar
    veredicto = _carril_step("Veredicto")
    assert veredicto["if"] == "${{ !cancelled() && steps.toca.outputs.accion == 'probar' }}"
    for paso in ("importar", "base", "pytest", "node"):
        assert f"steps.{paso}.outcome" in str(veredicto["env"]), paso
    promover = _carril_step("Promover")
    assert promover["if"] == "steps.veredicto.outputs.verde == 'true'"
    assert "working-directory" not in promover and "--raiz" not in promover["run"]
    assert '--lista "$RUNNER_TEMP/promovidos.txt"' in promover["run"]
    steps = [s.get("name") for s in _steps(_historico(), "carril")]
    orden = ["Preparar la copia", "Importar sin red", "Base sana", "Tests Python", "Tests Node", "Veredicto",
             "Promover", "Registrar", "Subir"]
    assert [n for n in steps if n in orden] == orden


def _run_veredicto(tmp_path, outcomes):
    """El guion de «Veredicto» con un prueba_historico.py de mentira que apunta sus argumentos."""
    step = _carril_step("Veredicto")
    (tmp_path / "scripts").mkdir(parents=True)
    (tmp_path / "scripts" / "prueba_historico.py").write_text(
        "import sys\nopen(sys.argv[0] + '.args', 'w').write(' '.join(sys.argv[1:]))\n", encoding="utf-8")
    env = {**os.environ, "RUNNER_TEMP": str(tmp_path), **dict(zip(("IMPORTAR", "BASE", "PYTEST", "NODE"), outcomes))}
    subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, env=env, check=True, timeout=60)
    return (tmp_path / "scripts" / "prueba_historico.py.args").read_text(encoding="utf-8")


def test_el_veredicto_solo_es_success_con_los_cuatro(tmp_path):
    assert "--pruebas success" in _run_veredicto(tmp_path / "a", ["success"] * 4)
    assert "--pruebas failure" in _run_veredicto(tmp_path / "b", ["success", "success", "success", "skipped"])
    assert "--pruebas failure" in _run_veredicto(tmp_path / "c", ["failure", "skipped", "skipped", "skipped"])


def test_historico_sube_lo_bajado_aunque_se_corte():
    registrar, subir = _carril_step("Registrar"), _carril_step("Subir")
    assert registrar["if"].startswith("${{ always() && ") and subir["if"].startswith("${{ always() && ")
    assert registrar.get("id") == "registrar" and subir.get("id") == "subir"
    run = subir["run"]
    assert "for intento in 1 2 3" in run and "git pull --rebase --autostash origin main" in run
    assert "git rebase --abort" in run and "--force" not in run and "git stash" not in run
    adds = _git_add_paths(run)
    assert adds == ["scripts/historico", "$f"], adds
    assert not any(_publica(p) for p in adds)
    assert 'done < "$RUNNER_TEMP/promovidos.txt"' in run
    assert "historico.py estado --linea" in run and 'git commit -m "histórico: $MENSAJE"' in run
    # Ningún paso del carril (ni del encargo) sube la base, sus piezas ni lo publicado.
    for run in _all_runs(HISTORICO):
        assert not any(_publica(p) for p in _git_add_paths(run)), run


def _run_subir(tmp_path, promovidos):
    """El guion de «Subir» en un repositorio de mentira con su remoto: (lo que sube el último commit, su asunto)."""
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    git = lambda *a, cwd=work: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    git("init", "-q", "-b", "main", str(work), cwd=tmp_path)
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (work / "scripts" / "historico").mkdir(parents=True)
    for name, text in {"scripts/historico/fiflp_goleadores_2025-2026_raw.json": "viejo",
                       "scripts/fiflp_goleadores_2025-2026_raw.json": "publicado", "futbolbase.db": "base",
                       "data-x.js": "publicado", "scripts/historico.py": "print('sin ejecuciones.')\n"}.items():
        (work / name).write_text(text, encoding="utf-8")
    git("add", "-A")
    git("commit", "-q", "-m", "inicio")
    git("remote", "add", "origin", str(remote))
    git("push", "-q", "origin", "main")
    git("branch", "--set-upstream-to=origin/main")
    # La ejecución: la cuarentena cambia, lo promovido pasa a scripts/ y lo publicado también cambia en el árbol
    # (no lo sube: es del bot).
    (work / "scripts" / "historico" / "estado.json").write_text("{}", encoding="utf-8")
    (work / "futbolbase.db").write_text("otra", encoding="utf-8")
    (work / "data-x.js").write_text("otro", encoding="utf-8")
    temp = tmp_path / "temp"
    temp.mkdir()
    if promovidos:
        os.replace(work / "scripts" / "historico" / "fiflp_goleadores_2025-2026_raw.json",
                   work / "scripts" / "fiflp_goleadores_2025-2026_raw.json")
        (temp / "promovidos.txt").write_text("scripts/fiflp_goleadores_2025-2026_raw.json\n", encoding="utf-8")
    env = {**os.environ, "RUNNER_TEMP": str(temp), "ACCION": "probar"}
    subprocess.run(["bash", "-e", "-c", _carril_step("Subir")["run"]], cwd=work, env=env, check=True,
                   capture_output=True, text=True, timeout=60)
    return [line for line in git("show", "--name-status", "--format=%s", "origin/main").stdout.splitlines() if line]


def test_historico_sube_solo_lo_suyo(tmp_path):
    lineas = _run_subir(tmp_path / "a", promovidos=True)
    assert lineas[0] == "histórico: sin ejecuciones."
    assert sorted(lineas[1:]) == sorted(["M\tscripts/fiflp_goleadores_2025-2026_raw.json",
                                         "A\tscripts/historico/estado.json",
                                         "D\tscripts/historico/fiflp_goleadores_2025-2026_raw.json"]), lineas
    lineas = _run_subir(tmp_path / "b", promovidos=False)
    assert sorted(lineas[1:]) == ["A\tscripts/historico/estado.json"], lineas


def _run_siguiente(tmp_path, name):
    """El guion de un paso que lanza workflows, con un gh de mentira que apunta sus llamadas."""
    step = _carril_step(name)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "gh").write_text(f'#!/bin/sh\necho "gh $*" >> {tmp_path / "gh.txt"}\n', encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "GH_TOKEN": "x"}
    subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, env=env, check=True, timeout=60)
    return (tmp_path / "gh.txt").read_text(encoding="utf-8").splitlines(), step


def test_historico_si_github_no_deja_relanzar_no_es_un_fallo(tmp_path):
    """Un 500 de GitHub al crear el disparo (25/11/2026) no pone en rojo una ejecución que bajó bien: se intenta
    otra vez y, si tampoco, lo retoma el disparo siguiente del reloj (reloj.yml: historico.yml ya no tiene cron)."""
    step = _carril_step("Siguiente")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "gh").write_text(f'#!/bin/sh\necho "gh $*" >> {tmp_path / "gh.txt"}\nexit 1\n', encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    (bin_dir / "sleep").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")     # sin esperar los 20 s
    (bin_dir / "sleep").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "GH_TOKEN": "x"}
    done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp_path, env=env, capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == 0, done.stderr
    assert (tmp_path / "gh.txt").read_text(encoding="utf-8").splitlines() == ["gh workflow run historico.yml --ref main"] * 2
    assert "la retoma el disparo siguiente del reloj" in done.stdout


def test_historico_relanza_solo_cuando_toca(tmp_path):
    calls, step = _run_siguiente(tmp_path, "Siguiente")
    assert calls == ["gh workflow run historico.yml --ref main"], calls
    assert "steps.registrar.outputs.relanzar == 'true'" in step["if"] and "!cancelled()" in step["if"]
    assert step["env"]["GH_TOKEN"] == "${{ github.token }}"
    # Es el único paso que lanza el carril otra vez, y sin entradas (seguir): nada de -f.
    lanzan = [s for s in _steps(_historico(), "carril") if "historico.yml" in (s.get("run") or "")]
    assert lanzan == [step] and " -f " not in step["run"]
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import historico
    # El dueño decidió el 26/11/2026 relanzar tras un runner rechazado, hasta 3 veces seguidas: lo cuenta
    # historico.relanzar (test_historico.py) y este paso lo aplica sin más (relanzar == 'true').
    assert historico.RELANZAR_SI_RUNNER_RECHAZADO == 3, "tras un runner rechazado, hasta 3 relanzamientos seguidos"


def test_historico_lanza_el_bot_solo_tras_promover(tmp_path):
    calls, step = _run_siguiente(tmp_path, "Importar y publicar (bot)")
    assert calls == ["gh workflow run update.yml --ref main"], calls
    assert "steps.registrar.outputs.promovido == 'true'" in step["if"]
    lanzan = [s for s in _steps(_historico(), "carril") if "update.yml" in (s.get("run") or "")]
    assert lanzan == [step]
    assert "gh workflow run update.yml" not in " ".join(s.get("run") or "" for s in _steps(_historico(), "encargo"))


def test_historico_cabe():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import historico
    descargar = _carril_step("Descargar")
    job = _historico()["jobs"]["carril"]["timeout-minutes"]
    assert historico.MINUTOS_EJECUCION + 30 <= descargar["timeout-minutes"] == 335 <= job == 350
    assert descargar["continue-on-error"] is True and descargar["id"] == "descargar"
    assert descargar["env"]["PYTHONUNBUFFERED"] == "1"
    env = _historico()["jobs"]["carril"]["env"]
    assert env == {"HISTORICO_PAGINAS_DIA": "${{ vars.HISTORICO_PAGINAS_DIA }}",
                   "HISTORICO_ESPERAS": "${{ vars.HISTORICO_ESPERAS }}"}
    assert descargar["run"] == ('python3 scripts/historico.py descargar --accion "$RUNNER_TEMP/accion.json" '
                                '--resumen "$RUNNER_TEMP/resumen.json"')


def test_historico_dice_la_nube():
    step = _carril_step("IP pública del runner")
    assert step.get("continue-on-error") is True and step.get("timeout-minutes", 99) <= 1
    assert "/sys/class/dmi/id/sys_vendor" in step["run"] and "api.ipify.org" in step["run"]
    names = [s.get("name") for s in _steps(_historico(), "carril")]
    assert names.index("Instalar Playwright") < names.index("IP pública del runner") < names.index("Descargar")


def test_historico_en_rojo_solo_por_un_fallo(tmp_path):
    step = _carril_step("En rojo si falló")
    assert step["if"] == "${{ !cancelled() }}"

    def code(**env):
        return subprocess.run(["bash", "-c", step["run"]], env={**os.environ, **env}, capture_output=True,
                              timeout=60).returncode
    assert code(ACCION="descargar", DESCARGA="success") == 0           # una parada de la federación: verde
    assert code(ACCION="descargar", DESCARGA="failure") == 1
    assert code(ACCION="probar", VERDE="true", PROMOVIDO="true") == 0
    assert code(ACCION="probar", VERDE="false", PROMOVIDO="false") == 1
    assert code(ACCION="probar", VERDE="true", PROMOVIDO="false") == 1
    assert code(ACCION="nada") == 0


def test_como_lanzar_y_parar_el_historico_esta_escrito():
    """Las órdenes del carril, escritas donde se buscan (docs/federacion.md, «El carril del histórico») y la
    primera prueba pequeña (alevín de Gran Canaria 2025-26) en docs/alevin.md, con las entradas de verdad del
    workflow."""
    fed = (ROOT / "docs" / "federacion.md").read_text(encoding="utf-8")
    lanzar = f"gh workflow run historico.yml -R {V2_REPO} --ref main"
    for orden in (f"{lanzar} -f accion=encargar", "-f accion=parar", "-f accion=reanudar", "-f accion=reintentar",
                  "python3 scripts/historico.py estado", "gh workflow enable historico.yml",
                  "gh variable set HISTORICO_PAGINAS_DIA"):
        assert orden in fed, orden
    alevin = (ROOT / "docs" / "alevin.md").read_text(encoding="utf-8")
    primera = f"{lanzar} -f accion=encargar -f temporadas=21 -f categorias=alevin -f trabajos=goleadores,actas"
    assert primera in alevin
    # Con las entradas y los valores que admiten el workflow y historico.py.
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import historico
    entradas = _triggers(_historico())["workflow_dispatch"]["inputs"]
    for texto in (fed, alevin):
        for linea in (l for l in texto.splitlines() if l.startswith(lanzar)):
            valores = dict(re.findall(r"-f (\w+)=(\S*)", linea))
            assert set(valores) <= set(entradas), linea
            assert valores.get("accion", "seguir") in entradas["accion"]["options"], linea
            if valores.get("accion") == "encargar":
                historico.encargar(None, valores.get("temporadas", ""), valores.get("categorias", "alevin"),
                                   valores.get("trabajos", entradas["trabajos"]["default"]),
                                   valores.get("calendario", ""), historico.datetime.now(historico.timezone.utc))


# ------------------------------------------------------------ activar.yml
#
# activar.yml activa solo lo que el bot apuntó como nuevo (newCompetitions y newGroups
# de data-health.json): catálogo, descarga de lo pendiente, activar_auto.py, pruebas y subida. Lo lanza el bot
# (update.yml, «Lanzar la activación si hay algo nuevo», con source_health.py pendiente) o el dueño a mano;
# nunca se relanza a sí mismo: intentos cortos que se alternan con las pasadas. Los guiones
# de sus pasos se ejecutan con bash en repositorios de mentira con su remoto, con un gh de mentira que apunta
# lo que se le pide.

V2_REPO = "malolocabreralolo-tech/futbol-base-v2"
ACTIVAR_STEPS = ["Checkout", "Set up Python", "Set up Node", "Montar la base", "Qué hay pendiente",
                 "Instalar dependencias de test",
                 "Instalar Playwright (federación)", "Catálogo de la temporada", "Descargar lo pendiente",
                 "Subir lo descargado", "Activar", "Cambios en la web", "Base sana (bloquea el commit si falla)",
                 "Partir la base y comprobarla (bloquea el commit si falla)",
                 "Tests Python (bloquean el commit si fallan)",
                 "Tests Node (bloquean el commit si fallan)", "Subir la activación",
                 "Publicar el fallo si las pruebas fallan", "Poner al día la rama web", "Activación en rojo"]
PENDING = "steps.pendientes.outputs.ids != ''"


def _activar():
    data = _load("activar.yml")
    assert list(data["jobs"]) == ["activar"]
    return data, data["jobs"]["activar"]


def _activar_step(name):
    _, job = _activar()
    return next(s for s in job["steps"] if s.get("name") == name)


def test_activar_is_dispatched_by_the_bot_or_by_hand_and_never_relaunches_itself():
    """Solo workflow_dispatch sin entradas (lo lanzan el bot y el dueño a mano). Nunca se
    relanza a sí mismo (ni gh, ni actions: write): GitHub guarda una sola ejecución en espera por grupo de
    concurrencia y relanzarse cancelaría la pasada que espera; el intento siguiente lo lanza la pasada
    siguiente. Nada interpolado en los guiones."""
    data, job = _activar()
    trig = _triggers(data)
    assert set(trig) == {"workflow_dispatch"} and not trig["workflow_dispatch"], "sin entradas"
    text = (WF_DIR / "activar.yml").read_text(encoding="utf-8")
    runs = " ".join(step.get("run") or "" for step in job["steps"])
    assert "gh " not in runs and "GH_TOKEN" not in text and "inputs." not in text
    for step in job["steps"]:
        assert "${{" not in (step.get("run") or ""), step.get("name")


def test_activar_is_the_only_other_writer_of_the_db_and_works_on_main():
    """Un solo escritor de la base a la vez: el mismo grupo de concurrencia que update.yml, sin cancelar; parte
    del main de cuando arranca (en fila tras una pasada que acaba de subir la base); permiso para subir y
    nada más (no lanza workflows), solo en el workflow."""
    data, job = _activar()
    assert data["concurrency"] == {"group": "update-data", "cancel-in-progress": False}
    assert data["permissions"] == {"contents": "write"}
    assert "permissions" not in job
    checkout = next(s for s in job["steps"] if str(s.get("uses", "")).startswith("actions/checkout"))
    assert checkout["with"]["ref"] == "main"
    assert job["runs-on"] == "ubuntu-24.04"


def test_activar_steps_in_order():
    _, job = _activar()
    assert [s.get("name") for s in job["steps"]] == ACTIVAR_STEPS


def test_activar_does_nothing_when_nothing_is_pending():
    """Con SCRAPE_IDS vacío fetch_fiflp_islas.py lo bajaría TODO: sin pendientes no se instala, ni se descarga,
    ni se activa nada (y lo que viene después depende de que se activara) y el job acaba en verde."""
    _, job = _activar()
    by_name = {s["name"]: s for s in job["steps"]}
    for name in ACTIVAR_STEPS[5:11]:
        assert PENDING in by_name[name]["if"], name
    for name in ACTIVAR_STEPS[11:]:
        cond = by_name[name]["if"]
        assert ("steps.activar.outcome" in cond or "steps.cambios.outputs.datos" in cond or "steps.pytest.outcome" in cond
                or "steps.piezas.outcome" in cond), name


def test_activar_reads_what_is_pending_and_the_tanda_without_hardcoding_it(tmp_path):
    """El guion de verdad del primer paso, sobre el repositorio (solo lee): los ids de activar_auto.py
    --pendientes y el CodTemporada de la temporada en curso (activar_auto.py --temporada), a GITHUB_OUTPUT."""
    step = _activar_step("Qué hay pendiente")
    assert step.get("id") == "pendientes"
    assert "python3 scripts/activar_auto.py --pendientes" in step["run"]
    assert "python3 scripts/activar_auto.py --temporada" in step["run"]
    out = tmp_path / "salida"
    done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=ROOT, env={**os.environ, "GITHUB_OUTPUT": str(out)},
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    lines = out.read_text().splitlines()
    assert len(lines) == 2 and re.fullmatch(r"ids=[0-9,]*", lines[0]) and re.fullmatch(r"codigo=\d+", lines[1]), lines


def test_activar_refreshes_the_catalog_of_the_current_season_only():
    step = _activar_step("Catálogo de la temporada")
    assert step["run"].strip() == "python3 scripts/discover_fiflp_comps.py"
    assert step["env"]["DISCOVER_SEASONS"] == "${{ steps.pendientes.outputs.codigo }}"
    assert step.get("continue-on-error") is True, "sin catálogo nuevo se descarga con el que hay"
    assert step.get("timeout-minutes", 99) <= 15


def test_activar_downloads_its_tandas_in_short_attempts():
    """Una fase nueva son cientos de páginas y la federación frena: la descarga tiene plazo (ISLAS_HASTA,
    fetch_fiflp_islas.guardar_por_grupo guarda grupo a grupo y para al pasarlo) por debajo del timeout del
    paso, con margen para el último grupo, y nunca para el job (continue-on-error).
    Intentos cortos (20 min de descarga, 30 el paso, 75 el job): un intento ocupa update-data poco más que una
    pasada. Las tandas con algo pendiente (activar_auto.py --tandas: '22', '22al', '22inf', '22cad', '22juv'),
    todas con la misma lista: cada una filtra por su categoría. Ya no las dos de siempre a fuego."""
    _, job = _activar()
    step = _activar_step("Descargar lo pendiente")
    assert step.get("id") == "descarga" and step.get("continue-on-error") is True
    assert step["env"]["SCRAPE_IDS"] == "${{ steps.pendientes.outputs.ids }}"
    assert step["env"]["CODIGO"] == "${{ steps.pendientes.outputs.codigo }}"
    assert step["env"].get("PYTHONUNBUFFERED") == "1"
    run = step["run"]
    assert "for TANDA in $(python3 scripts/activar_auto.py --tandas); do" in run
    assert "${CODIGO}al" not in run and '"$CODIGO" ' not in run
    assert 'ISLAS_SEASON="$TANDA" python3 scripts/fetch_fiflp_islas.py' in run
    minutes = int(re.search(r"ISLAS_HASTA=\$\(\( \$\(date \+%s\) \+ (\d+) \* 60 \)\)", run).group(1))
    assert (minutes, step["timeout-minutes"], job["timeout-minutes"]) == (20, 30, 75)
    # El job: la descarga entera, más preparación, catálogo, activación, pruebas y subidas (~30 min).
    assert step["timeout-minutes"] + 30 <= job["timeout-minutes"]


def _repo(tmp_path, files):
    """Un clon de un repositorio de mentira con su remoto y `files` publicados. Devuelve (git, remoto, clon,
    entorno)."""
    tmp_path.mkdir(parents=True)
    env = {**os.environ, "GIT_CONFIG_GLOBAL": str(tmp_path / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
           "RUNNER_TEMP": str(tmp_path / "runner")}
    (tmp_path / "runner").mkdir()
    (tmp_path / "gitconfig").write_text("[init]\n\tdefaultBranch = main\n[user]\n\tname = t\n\temail = t@t\n")

    def git(*args, cwd):
        return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout

    remote, work = tmp_path / "remoto.git", tmp_path / "clon"
    git("init", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    git("clone", str(remote), str(work), cwd=tmp_path)
    for name, text in files.items():
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text(text, encoding="utf-8")
    git("add", ".", cwd=work)
    git("commit", "-m", "publicado", cwd=work)
    git("push", "origin", "main", cwd=work)
    return git, remote, work, env


# El catálogo del repositorio de mentira (nunca se lee el vivo: test_catalogo_congelado.py, que busca su nombre).
FAKE_CATALOG = "scripts/fiflp_comps" + "_catalog.json"
PUBLISHED = {"data-x.js": "publicado", "index.html": "i", "sw.js": "s", ".gitignore": "/futbolbase.db\n",
             "base/comun.db": "pieza", "data-health.json": '{"publicado": true}', FAKE_CATALOG: "{}",
             "scripts/fiflp_islas_22_raw.json": "[]", "docs/temporadas/2026-2027.json": "{}"}


def _activation_run(work):
    """Lo que deja una activación en el árbol: la base, lo generado, un data-*.js nuevo, su manifiesto y
    data-health.json con el resultado."""
    for name, text in (("futbolbase.db", "base activada"), ("base/comun.db", "pieza activada"),
                       ("base/actas-2026-2027.db", "pieza nueva"), ("data-x.js", "activado"), ("data-y.js", "nuevo"),
                       ("index.html", "i2"), ("sw.js", "s2"), ("docs/temporadas/2026-2027-auto-20261114.json", "{}"),
                       ("data-health.json", '{"de esta ejecucion": true}')):
        (work / name).write_text(text, encoding="utf-8")


def _last_commit(git, remote):
    return sorted(git("show", "--name-only", "--format=", "main", cwd=remote).split())


def test_activar_uploads_what_it_downloaded_first_and_only_that(tmp_path):
    """Lo descargado (catálogo, raw y lista de grupos de la federación) se sube siempre, también tras un corte,
    antes de activar: el intento siguiente reanuda desde ahí. Nada de la base ni de lo publicado."""
    step = _activar_step("Subir lo descargado")
    assert step["if"] == "${{ !cancelled() && " + PENDING + " }}"
    git, remote, work, env = _repo(tmp_path / "descarga", PUBLISHED)
    (work / "scripts" / "fiflp_islas_22_raw.json").write_text('[{"grupo": 1}]')
    (work / "scripts" / "fiflp_islas_22_grupos.json").write_text('{"1": {}}')
    (work / FAKE_CATALOG).write_text('{"nuevo": 1}')
    (work / "futbolbase.db").write_text("otros bytes")
    (work / "data-health.json").write_text('{"otro": 1}')
    done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=work, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stdout + done.stderr
    assert _last_commit(git, remote) == [FAKE_CATALOG, "scripts/fiflp_islas_22_grupos.json",
                                         "scripts/fiflp_islas_22_raw.json"]
    # Sin nada descargado (sin lista de grupos todavía, ni raw nuevo): nada que subir, y en verde.
    git2, remote2, work2, env2 = _repo(tmp_path / "nada", PUBLISHED)
    done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=work2, env=env2, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0 and _last_commit(git2, remote2) == sorted(PUBLISHED), done.stdout + done.stderr
    for line in re.findall(r"git add .*", step["run"]):
        assert not re.search(r"futbolbase\.db|data-\*\.js|data-health\.json", line), line
    assert "git pull --rebase --autostash origin main" in step["run"] and "git rebase --abort" in step["run"]


def test_activar_runs_activar_auto_without_stopping_the_job():
    step = _activar_step("Activar")
    assert step.get("id") == "activar" and step.get("continue-on-error") is True
    assert step["run"].strip() == "python3 scripts/activar_auto.py"
    assert step["if"] == "${{ !cancelled() && " + PENDING + " }}"


def test_activar_runs_the_suites_only_when_the_web_changed(tmp_path):
    """Las suites, solo si la activación cambió lo publicado (data-*.js, index.html, sw.js o su manifiesto: la
    base cambia de bytes aunque no cambie nada, update.yml); el guion de verdad del paso que lo mira."""
    step = _activar_step("Cambios en la web")
    assert step.get("id") == "cambios"
    for name, step_id in (("Tests Python (bloquean el commit si fallan)", "pytest"),
                          ("Tests Node (bloquean el commit si fallan)", "node")):
        suite = _activar_step(name)
        # Tras las piezas (fase 2), que solo se parten si la web cambió.
        assert suite.get("id") == step_id and suite["if"] == "steps.piezas.outcome == 'success'", name
        assert "steps.cambios.outputs.datos == 'true'" in _activar_step(PIEZAS)["if"]
        assert not suite.get("continue-on-error")
    assert re.search(r"python3 -m pytest scripts/tests/", _activar_step("Tests Python (bloquean el commit si fallan)")["run"])
    assert "node --test scripts/tests/test_*.mjs" in _activar_step("Tests Node (bloquean el commit si fallan)")["run"]
    for case, change, expected in (("solo-base", "futbolbase.db", "false"), ("datos", "data-x.js", "true"),
                                   ("nuevo", "data-y.js", "true"),
                                   ("manifiesto", "docs/temporadas/2026-2027-auto-20261114.json", "true")):
        _, _, work, env = _repo(tmp_path / case, PUBLISHED)
        (work / change).write_text("cambiado", encoding="utf-8")
        (work / "data-health.json").write_text("{}", encoding="utf-8")
        out = tmp_path / case / "salida"
        done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=work, env={**env, "GITHUB_OUTPUT": str(out)},
                              capture_output=True, text=True, timeout=60)
        assert done.returncode == 0 and out.read_text() == f"datos={expected}\n", (case, done.stdout + done.stderr)


def test_activar_comprueba_la_base():
    """La base activada se comprueba (base_sana.py) antes de las suites, cuando se va a subir (cambió lo
    publicado); si no pasa, ni suites ni subida (sin continue-on-error: success() falso) y el mismo camino que
    con las suites en rojo («Publicar el fallo si las pruebas fallan»: la base y lo generado vuelven a lo
    publicado)."""
    _, job = _activar()
    names = [s["name"] for s in job["steps"]]
    step = _activar_step(BASE_SANA)
    assert step.get("id") == "base"
    assert step["if"] == "steps.cambios.outputs.datos == 'true'"
    assert step["run"].strip() == "python3 scripts/base_sana.py"
    assert not step.get("continue-on-error")
    assert names.index("Cambios en la web") < names.index(BASE_SANA) \
        < names.index("Tests Python (bloquean el commit si fallan)") < names.index("Subir la activación") \
        < names.index("Publicar el fallo si las pruebas fallan")
    assert "steps.base.outcome == 'failure'" in _activar_step("Publicar el fallo si las pruebas fallan")["if"]
    assert _activar_step("Subir la activación")["if"].startswith("${{ success() && ")


def test_activar_commits_the_data_only_with_green_suites(tmp_path):
    """El commit de datos va después de las suites y solo con todo en verde (success(): una suite en rojo deja
    el job en rojo y el paso no corre). Con datos, la base, lo generado, el manifiesto y data-health.json; sin
    ellos (nada activado: todo falló), solo data-health.json (lo intentado y por qué: «Datos y fuentes» y el
    freno de 6 h), aunque la base haya cambiado de bytes."""
    _, job = _activar()
    names = [s["name"] for s in job["steps"]]
    step = _activar_step("Subir la activación")
    assert step["if"] == "${{ success() && steps.activar.outcome != 'skipped' }}"
    assert names.index("Tests Node (bloquean el commit si fallan)") < names.index("Subir la activación")
    assert step["env"]["DATOS"] == "${{ steps.cambios.outputs.datos }}"
    for datos, expected in (("true", ["base/actas-2026-2027.db", "base/comun.db", "data-health.json", "data-x.js",
                                      "data-y.js", "docs/temporadas/2026-2027-auto-20261114.json",
                                      "index.html", "sw.js"]),
                            ("false", ["data-health.json"])):
        git, remote, work, env = _repo(tmp_path / datos, PUBLISHED)
        _activation_run(work)
        done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=work, env={**env, "DATOS": datos},
                              capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stdout + done.stderr
        assert _last_commit(git, remote) == expected, datos
    assert "for vez in 1 2 3" in step["run"] and "git pull --rebase --autostash origin main" in step["run"]
    assert "git rebase --abort" in step["run"]


FAKE_PRUEBAS = (
    "import json, sys\n"
    "assert sys.argv[1] == '--pruebas-fallaron'\n"
    "ejecucion = json.load(open(sys.argv[2]))\n"
    "d = json.load(open('data-health.json'))\n"
    "d['activation'] = {'failed': [{'reason': 'las pruebas fallaron tras activar'}], 'de': ejecucion}\n"
    "json.dump(d, open('data-health.json', 'w'))\n")


# Desde la parte D, fase 3: montar, de mentira (la base, de su pieza común), y --pruebas-fallaron, que la abre, sobre
# la base montada otra vez de las piezas de main (no la de la activación).
FAKE_MONTAR = (
    "import pathlib, sys\n"
    "assert sys.argv[1:] == ['montar'], sys.argv\n"
    "assert not pathlib.Path('futbolbase.db-wal').exists(), 'un -wal viejo no dejaría montar'\n"
    "pathlib.Path('futbolbase.db').write_text('montada de ' + pathlib.Path('base/comun.db').read_text())\n")
FAKE_PRUEBAS_MONTADA = (
    "import pathlib\n"
    "assert pathlib.Path('futbolbase.db').read_text() == 'montada de pieza', 'la base de main, montada'\n"
    + FAKE_PRUEBAS)


def test_when_the_suites_fail_after_activating_only_the_published_report_goes_up_in_red(tmp_path):
    """Las suites en rojo tras activar: las piezas de la base y lo generado vuelven a lo publicado (también los
    nuevos fuera), la base se vuelve a montar de ellas (sin la de la activación ni su -wal), y se sube solo
    data-health.json, el publicado, con lo intentado como fallido por las pruebas (activar_auto.py
    --pruebas-fallaron, con el informe de esta ejecución). El job, en rojo."""
    step = _activar_step("Publicar el fallo si las pruebas fallan")
    assert step["if"] == ("${{ !cancelled() && (steps.pytest.outcome == 'failure' || steps.node.outcome == 'failure' || "
                          "steps.base.outcome == 'failure' || steps.piezas.outcome == 'failure') }}")
    git, remote, work, env = _repo(tmp_path / "pruebas", PUBLISHED)
    (work / "scripts" / "activar_auto.py").write_text(FAKE_PRUEBAS_MONTADA, encoding="utf-8")
    (work / "scripts" / "piezas.py").write_text(FAKE_MONTAR, encoding="utf-8")
    git("add", ".", cwd=work)
    git("commit", "-m", "el guion", cwd=work)
    git("push", "origin", "main", cwd=work)
    _activation_run(work)
    (work / "futbolbase.db-wal").write_text("lo que dejó la activación", encoding="utf-8")
    done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=work, env=env, capture_output=True, text=True, timeout=60)
    log = done.stdout + done.stderr
    assert done.returncode == 1, log
    assert _last_commit(git, remote) == ["data-health.json"], log
    published = json.loads(git("show", "main:data-health.json", cwd=remote))
    assert published == {"publicado": True, "activation": {
        "failed": [{"reason": "las pruebas fallaron tras activar"}], "de": {"de esta ejecucion": True}}}, log
    for name in ("data-x.js", "index.html", "sw.js", "base/comun.db"):
        assert (work / name).read_text() == PUBLISHED[name], name
    assert (work / "futbolbase.db").read_text() == "montada de pieza", "la base, montada otra vez de las de main"
    assert "git checkout HEAD -- futbolbase.db" not in step["run"]
    assert not (work / "data-y.js").exists() and not (work / "docs/temporadas/2026-2027-auto-20261114.json").exists()
    assert not (work / "base/actas-2026-2027.db").exists(), "las piezas, también como en main"
    assert [l.strip() for l in step["run"].strip().splitlines()][-1] == "exit 1"
    assert re.findall(r"git add .*", step["run"]) == ["git add data-health.json"]


def test_activar_ends_in_red_when_something_could_not_be_activated():
    """Rojo al final si algo no se activó (activar_auto.py salió con 1), después de subir el resultado: lo que
    sí se activó ya está publicado."""
    _, job = _activar()
    step = job["steps"][-1]
    assert step["name"] == "Activación en rojo"
    assert step["if"] == "${{ !cancelled() && steps.activar.outcome == 'failure' }}"
    assert [l.strip() for l in step["run"].strip().splitlines()][-1] == "exit 1"


# ------------------------------------------ update.yml lanza activar.yml

LANZAR = "Lanzar la activación si hay algo nuevo"


def test_update_launches_activar_when_something_new_is_pending():
    """Al acabar una pasada sana, si hay competiciones o grupos nuevos y toca (source_health.py pendiente), lanza
    activar.yml sobre main (queda en fila: concurrency update-data); así pasadas e intentos se alternan. Un fallo
    al lanzarlo no pone la pasada en rojo: la pasada siguiente lo vuelve a mirar."""
    steps, step = _update_step(LANZAR)
    names = [s.get("name") for s in steps]
    assert names.index("Commit y push si hay cambios") < names.index(DIAGNOSTICO) < names.index(LANZAR) \
        < names.index("Pasada en rojo")
    # Solo el carril principal (sin cats): el de las mayores no busca competiciones nuevas (sus extras son solo
    # el directorio) y una activación lanzada desde él haría cola en update-data sin nada suyo que activar.
    assert step["if"] == "success() && inputs.cats == ''" and step.get("continue-on-error") is True
    assert step["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert "python3 scripts/source_health.py pendiente" in step["run"]
    assert f"gh workflow run activar.yml -R {V2_REPO} --ref main" in step["run"]
    assert "${{" not in step["run"]


def _run_launch(tmp_path, report, gh_exit=0):
    """El guion de verdad del paso que lanza, con el source_health.py de verdad (copiado con lo que importa:
    lee el data-health.json de la copia) y un gh de mentira. (código de salida, órdenes de gh, salida)."""
    import shutil
    _, step = _update_step(LANZAR)
    work = tmp_path / "arbol"
    (work / "scripts").mkdir(parents=True)
    for name in ("source_health.py", "portal_config.py", "escritura.py", "categorias.py"):
        shutil.copy2(ROOT / "scripts" / name, work / "scripts" / name)
    (work / "data-health.json").write_text(json.dumps(report), encoding="utf-8")
    bin_dir, calls = tmp_path / "bin", tmp_path / "gh-llamadas"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(f'#!/bin/bash\necho "$*" >> "{calls}"\nexit {gh_exit}\n', encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}", "GH_TOKEN": "x"}
    done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=work, env=env, capture_output=True, text=True, timeout=60)
    return done.returncode, (calls.read_text().splitlines() if calls.exists() else []), done.stdout + done.stderr


def test_update_launch_step_runs_for_real(tmp_path):
    new = {"newCompetitions": [{"id": "55400001", "name": "LIGA X", "firstSeen": "2026-11-14"}]}
    code, calls, log = _run_launch(tmp_path / "nuevo", new)
    assert code == 0 and calls == [f"workflow run activar.yml -R {V2_REPO} --ref main"], log
    code, calls, log = _run_launch(tmp_path / "nada", {"groups": {}})
    assert code == 0 and calls == [], log
    from datetime import datetime, timezone
    def tried(reason, attempts):
        return {**new, "activation": {"at": datetime.now(timezone.utc).isoformat(), "tried": ["55400001"],
                                      "activated": [], "attempts": attempts,
                                      "failed": [{"competition": "55400001", "name": "LIGA X", "reason": reason}]}}
    # El intento siguiente de una descarga a medias, en esta misma pasada (hasta el 8.º); lo demás, a las 24 h.
    code, calls, log = _run_launch(tmp_path / "descarga-7", tried("la descarga no está completa: faltan 9 grupos", 7))
    assert code == 0 and calls == [f"workflow run activar.yml -R {V2_REPO} --ref main"], log
    code, calls, log = _run_launch(tmp_path / "descarga-8", tried("la descarga no está completa: faltan 9 grupos", 8))
    assert code == 0 and calls == [], log
    code, calls, log = _run_launch(tmp_path / "convenio", tried("sin convenio de código: LIGA X", 1))
    assert code == 0 and calls == [], log
    code, calls, log = _run_launch(tmp_path / "gh-falla", new, gh_exit=1)
    assert code != 0 and len(calls) == 1, log                 # en rojo el paso, no la pasada (continue-on-error)


# ------------------------------------------ update.yml se relanza tras un runner rechazado
#
# Decisión del dueño del 26/11/2026: una pasada que cae en un runner que la federación no sirve (AWS) lanza otra en
# seguida, con tope (3 seguidas). El contador viaja en la entrada reintento (texto, '0' por defecto: el reloj lanza sin
# entradas); la pasada del carril de las mayores relanza carril-mayores.yml, que se la pasa a update.yml.

RELANZAR = "Relanzar si el runner fue rechazado"
# La misma entrada en los tres sitios (update.yml, workflow_dispatch y workflow_call; carril-mayores.yml): texto, y no
# number (GitHub comprueba el tipo de lo que se pasa a workflow_call: un número que llegara como texto tumbaría la
# pasada del carril entera); el guion la comprueba.
ENTRADA_REINTENTO = {"description": "Relanzamientos seguidos tras un runner rechazado (lo pone la propia pasada; a mano, 0)",
                     "required": False, "default": "0", "type": "string"}
# Los pasos de update.yml de antes del relanzamiento y su job (sin los pasos), tal cual estaban en 1b4c9246: la huella
# de su YAML (json.dumps(…, sort_keys=True, ensure_ascii=False), sha256), como PASOS_DEL_RELOJ. Y activar.yml entero,
# que el relanzamiento no toca. Un cambio en ellos se hace a propósito, y entonces se cambia aquí: la parte D, fase 2
# (docs/almacenamiento.md), «Montar la base» y el paso de las piezas que bloquea; la tarea 5, «Base completa del día»;
# la 6, «Poner al día la rama web»; la fase 3, montar sin --contra y la base solo en sus piezas; el job, su
# timeout-minutes de 40 a 49 (1/12/2026, informe F).
HUELLA_PASOS_DEL_BOT = "2719374c08e1048dec815913eb99349bfd26d094e543adddb9e04481a627855b"
HUELLA_JOB_DEL_BOT = "d3edf57c43e1985641fa7f75dd82e859411dcf92dfe4cb88651b666812e7dc71"
HUELLA_ACTIVAR = "9734de402ecc455079e85caaaccb04eb4bbc41c4a1b706039d8c3c9b346dc8ae"


def _huella(cosa):
    import hashlib
    return hashlib.sha256(json.dumps(cosa, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def test_el_relanzamiento_va_el_ultimo_y_no_toca_lo_demas():
    """El paso nuevo, el último, con !cancelled() y continue-on-error: un fallo suyo no pone la pasada en rojo ni la
    deja sin publicar (todo lo demás ya ha corrido). Los demás pasos y el job, como estaban; activar.yml, también."""
    data = _load("update.yml")
    job = data["jobs"]["update"]
    steps = job["steps"]
    step = steps[-1]
    assert step["name"] == RELANZAR
    assert step["if"] == "${{ !cancelled() }}" and step.get("continue-on-error") is True
    assert "id" not in step and "timeout-minutes" in step and step["timeout-minutes"] <= 5
    assert _huella(steps[:-1]) == HUELLA_PASOS_DEL_BOT, "los pasos de la pasada han cambiado"
    assert _huella({k: v for k, v in job.items() if k != "steps"}) == HUELLA_JOB_DEL_BOT
    assert _huella({str(k): v for k, v in _load("activar.yml").items()}) == HUELLA_ACTIVAR
    # La entrada, en los dos disparadores, y por env (nunca interpolada en el guion).
    trig = _triggers(data)
    for event in ("workflow_dispatch", "workflow_call"):
        assert trig[event]["inputs"]["reintento"] == ENTRADA_REINTENTO, event
    assert step["env"] == {"GH_TOKEN": "${{ github.token }}", "REINTENTO": "${{ inputs.reintento }}",
                           "PASADA": "${{ job.status }}"}
    run = step["run"]
    assert "${{" not in run
    assert 'python3 scripts/source_health.py rechazado "$GITHUB_RUN_NUMBER"' in run
    assert "TOPE=3" in run
    for wf in ("update.yml", "carril-mayores.yml"):
        assert f'gh workflow run {wf} -R {V2_REPO} --ref main -f reintento="$SIGUIENTE"' in run, wf


def _run_relanzar(tmp_path, report, number=201, reintento="0", pasada="success", cats=None, gh_exit=0):
    """El guion de verdad del relanzamiento, con el source_health.py de verdad (copiado con lo que importa: lee el
    data-health.json de la copia) y un gh y un sleep de mentira. `reintento`, lo que GitHub pone en REINTENTO (None:
    la entrada vacía); `pasada`, job.status; `cats`, FIFLP_CATS del job. (código, órdenes de gh, salida)."""
    import shutil
    steps, step = _update_step(RELANZAR)
    work = tmp_path / "arbol"
    (work / "scripts").mkdir(parents=True)
    for name in ("source_health.py", "portal_config.py", "escritura.py", "categorias.py"):
        shutil.copy2(ROOT / "scripts" / name, work / "scripts" / name)
    (work / "data-health.json").write_text(json.dumps(report), encoding="utf-8")
    bin_dir, calls = tmp_path / "bin", tmp_path / "gh-llamadas"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(f'#!/bin/bash\necho "$*" >> "{calls}"\nexit {gh_exit}\n', encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    (bin_dir / "sleep").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")       # sin esperar
    (bin_dir / "sleep").chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k not in ("FIFLP_CATS", "GITHUB_RUN_NUMBER")}
    env.update({"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}", "GH_TOKEN": "x",
                "GITHUB_RUN_NUMBER": str(number), "REINTENTO": reintento or "", "PASADA": pasada})
    if cats is not None:
        env["FIFLP_CATS"] = cats                                              # la del env del job
    done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=work, env=env, capture_output=True, text=True,
                          timeout=60)
    return done.returncode, (calls.read_text().splitlines() if calls.exists() else []), done.stdout + done.stderr


RECHAZADA = {"pass": 201, "groups": 107, "refreshed": 0, "seconds": 9, "pages": 2, "blocked": True, "cloud": "aws",
             "refusedRunner": True}


def test_una_pasada_rechazada_se_relanza_hasta_tres_veces(tmp_path):
    """Con la pasada rechazada y reintento 0, 1 y 2, lanza update.yml con 1, 2 y 3; con 3, no (la retoma el reloj).
    Sin la entrada (vacía), como 0; con algo que no es un número, no se relanza."""
    report = {"season": "2026-2027", "groups": {}, "run": RECHAZADA, "runHealth": {"ok": True, "drySince": "x"}}
    for reintento, siguiente in (("0", 1), ("1", 2), ("2", 3), (None, 1)):
        code, calls, log = _run_relanzar(tmp_path / f"r{reintento}", report, reintento=reintento)
        assert code == 0 and calls == [f"workflow run update.yml -R {V2_REPO} --ref main -f reintento={siguiente}"], log
    for reintento in ("3", "4", "x", "-1"):
        code, calls, log = _run_relanzar(tmp_path / f"no{reintento}", report, reintento=reintento)
        assert code == 0 and calls == [], (reintento, log)
    assert "la retoma el reloj" in _run_relanzar(tmp_path / "tope", report, reintento="3")[2]


def test_una_pasada_que_no_fue_rechazada_no_se_relanza(tmp_path):
    """Leyó, frenó de verdad en Azure, falló por otra cosa (el job, en rojo) o la nota es de otra pasada (el informe
    no se reescribió: no se sabe): no se relanza."""
    leyo = {**{k: v for k, v in RECHAZADA.items() if k != "refusedRunner"}, "refreshed": 30, "cloud": "azure"}
    frenada = {"pass": 201, "refreshed": 0, "cloud": "azure", "pauses": 1, "brakeAfter": [0], "blocked": True}
    for caso, report, number, pasada in (
            ("leyo", {"run": leyo}, 201, "success"),
            ("freno", {"run": frenada}, 201, "success"),
            ("otra-pasada", {"run": RECHAZADA}, 202, "success"),
            ("sin-nota", {"groups": {}}, 201, "success"),
            ("job-en-rojo", {"run": RECHAZADA}, 201, "failure")):
        code, calls, log = _run_relanzar(tmp_path / caso, report, number=number, pasada=pasada)
        assert code == 0 and calls == [], (caso, log)


def test_el_carril_de_las_mayores_relanza_su_workflow(tmp_path):
    """En una pasada del carril de las mayores (FIFLP_CATS), la nota es la suya (carriles.mayores.run, con el número
    de carril-mayores.yml) y lo que se relanza es carril-mayores.yml, nunca update.yml (gastaría un número del bot y
    leería el carril principal). Una pasada a mano del carril principal con cats (unas categorías suyas) no se
    relanza: sería otra pasada que la que se pidió."""
    report = {"run": {**RECHAZADA, "pass": 900}, "carriles": {"mayores": {"run": {**RECHAZADA, "pass": 12}}}}
    code, calls, log = _run_relanzar(tmp_path / "mayores", report, number=12, reintento="1", cats=CATS_MAYORES)
    assert code == 0 and calls == [f"workflow run carril-mayores.yml -R {V2_REPO} --ref main -f reintento=2"], log
    code, calls, log = _run_relanzar(tmp_path / "mayores-tope", report, number=12, reintento="3", cats=CATS_MAYORES)
    assert code == 0 and calls == [], log
    code, calls, log = _run_relanzar(tmp_path / "mayores-otra", report, number=900, cats=CATS_MAYORES)
    assert code == 0 and calls == [], log
    code, calls, log = _run_relanzar(tmp_path / "principal-con-cats", {"run": RECHAZADA}, cats="prebenjamin")
    assert code == 0 and calls == [], log


def test_una_pasada_rechazada_que_lanzo_la_activacion_no_se_relanza(tmp_path):
    """GitHub guarda UNA ejecución en espera por grupo de concurrencia (update-data): si la pasada rechazada lanzó
    activar.yml («Lanzar la activación si hay algo nuevo»: puede, con algo pendiente del informe de antes), la relanzada
    la cancelaría en la cola (o al revés). Se queda la activación, como hasta ahora, y la pasada la retoma el reloj. En
    el carril de las mayores no se lanza la activación: relanza igual."""
    nuevo = [{"id": "55400001", "name": "LIGA X", "firstSeen": "2026-11-14"}]
    code, calls, log = _run_relanzar(tmp_path / "activacion", {"run": RECHAZADA, "newCompetitions": nuevo})
    assert code == 0 and calls == [], log
    assert "activación" in log, log
    report = {"newCompetitions": nuevo, "carriles": {"mayores": {"run": {**RECHAZADA, "pass": 12}}}}
    code, calls, log = _run_relanzar(tmp_path / "mayores", report, number=12, cats=CATS_MAYORES)
    assert code == 0 and calls == [f"workflow run carril-mayores.yml -R {V2_REPO} --ref main -f reintento=1"], log
    # La condición de la activación es la de siempre: solo en el carril principal y con todo en verde.
    _, lanzar = _update_step(LANZAR)
    assert lanzar["if"] == "success() && inputs.cats == ''"


def test_si_github_no_deja_relanzar_falla_el_paso_y_no_la_pasada(tmp_path):
    """Un gh que falla dos veces (a los 20 s, otra): el paso, en rojo; la pasada no (continue-on-error: forma del
    YAML, test_el_relanzamiento_va_el_ultimo_y_no_toca_lo_demas)."""
    code, calls, log = _run_relanzar(tmp_path, {"run": RECHAZADA}, gh_exit=1)
    assert code != 0 and calls == [f"workflow run update.yml -R {V2_REPO} --ref main -f reintento=1"] * 2, log


def test_el_reloj_y_el_relanzamiento_estan_escritos():
    """Lo que el relanzamiento supone para el reloj (la relanzada en cola o en marcha para al reloj, y cuenta como la
    última pasada para su cadencia) y para el número de pasada, escrito en update.yml y en docs/federacion.md."""
    texto = (WF_DIR / "update.yml").read_text(encoding="utf-8")
    comentarios = "\n".join(l for l in texto.splitlines() if l.lstrip().startswith("#"))
    assert "GITHUB_RUN_NUMBER" in comentarios and "reloj_pasadas" in comentarios
    fed = (ROOT / "docs" / "federacion.md").read_text(encoding="utf-8")
    assert "Relanzar si el runner fue rechazado" in fed and "-f reintento=" in fed


def test_tests_yml_paths_cover_activar():
    trig = _triggers(_load("tests.yml"))
    for event in ("push", "pull_request"):
        assert ".github/workflows/activar.yml" in trig[event]["paths"], event


def test_how_to_stop_and_launch_activar_is_written_down():
    """docs/federacion.md dice cómo parar la activación automática (desactivar activar.yml) y cómo lanzarla a
    mano; y el arranque de temporada, que el camino manual sigue valiendo (parando también activar.yml)."""
    fed = (ROOT / "docs" / "federacion.md").read_text(encoding="utf-8")
    for order in (f"gh workflow disable activar.yml -R {V2_REPO}", f"gh workflow enable activar.yml -R {V2_REPO}",
                  f"gh workflow run activar.yml -R {V2_REPO}"):
        assert order in fed, order
    nueva = (ROOT / "docs" / "temporada-nueva.md").read_text(encoding="utf-8")
    assert f"gh workflow disable activar.yml -R {V2_REPO}" in nueva
    assert f"gh workflow enable activar.yml -R {V2_REPO}" in nueva


# ------------------------------------------- el carril de las categorías mayores
#
# carril-mayores.yml llama a update.yml (workflow_call) con cats: infantil,cadete,juvenil, y lo lanza el reloj entre
# dos pasadas del bot, solo con la variable del repositorio CARRIL_MAYORES a 1 (reloj_pasadas.due_carril, probada en
# test_reloj_pasadas.py). Aquí, la forma: lo que solo se ve en GitHub está en docs/categorias-mayores.md (paso D2).

CARRIL = "carril-mayores.yml"
LANZAR_CARRIL = "Lanzar el carril"
CATS_MAYORES = "infantil,cadete,juvenil"


def _lanzar_carril(steps):
    return next(st for st in steps if "gh workflow run carril-mayores.yml" in (st.get("run") or ""))


def test_carril_mayores_llama_al_bot_con_sus_categorias():
    """Solo a mano, desde el reloj o desde su propia pasada tras un runner rechazado (workflow_dispatch con una sola
    entrada, reintento, que pasa tal cual a update.yml; su único número de pasada es el suyo); un solo
    job que llama a update.yml con las categorías del carril de las mayores, sin concurrencia propia (la del job de
    update.yml; las dos iguales serían un bloqueo mutuo), sin runner ni pasos ni secretos (update.yml solo usa el
    GITHUB_TOKEN), y con los mismos permisos que update.yml: el llamado no puede tener más que el llamante."""
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import categorias
    data = _load(CARRIL)
    assert data["name"] == "Pasadas de infantil, cadete y juvenil"
    trig = _triggers(data)
    assert set(trig) == {"workflow_dispatch"}, "ningún otro disparador"
    assert trig["workflow_dispatch"] == {"inputs": {"reintento": ENTRADA_REINTENTO}}
    assert data["permissions"] == {"contents": "write", "actions": "write"}
    assert data["permissions"] == _load("update.yml")["permissions"]
    assert "concurrency" not in data and list(data["jobs"]) == ["pasada"]
    assert data["jobs"]["pasada"] == {"uses": "./.github/workflows/update.yml",
                                      "with": {"cats": CATS_MAYORES, "reintento": "${{ inputs.reintento }}"}}
    cats = categorias.parse_categories(CATS_MAYORES)
    assert categorias.carril_de(cats) == "mayores" and set(cats) == set(categorias.CARRILES["mayores"])
    texto = (WF_DIR / CARRIL).read_text(encoding="utf-8")
    assert "docs/categorias-mayores.md" in texto and "GITHUB_RUN_NUMBER" in texto


def test_update_sirve_igual_lanzado_y_llamado():
    """Llamado desde carril-mayores.yml, `github` es el del llamante (su evento, su número de pasada): update.yml no
    mira github.event (las entradas, solo por `inputs`, que existe con los dos disparadores; con el del reloj,
    vacía) ni github.workflow."""
    texto = (WF_DIR / "update.yml").read_text(encoding="utf-8")
    assert "github.event" not in texto and "github.workflow" not in texto
    assert texto.count("inputs.") == 3, "FIFLP_CATS del job, la condición de la activación y el reintento"


def test_el_asunto_del_commit_dice_el_carril(tmp_path):
    """El commit de datos del bot de siempre, como siempre; el del carril de las mayores dice sus categorías (así se
    distinguen en git log). FIFLP_CATS llega del env del job."""
    fecha = r"\d\d/\d\d/\d{4} \d\d:\d\d UTC"
    for i, (cats, asunto) in enumerate(((None, rf"Actualización automática {fecha}"),
                                        ("", rf"Actualización automática {fecha}"),
                                        (CATS_MAYORES, rf"Actualización automática \({CATS_MAYORES}\) {fecha}"))):
        code, files, log = _run_commit_step(tmp_path / f"c{i}", data_changed=True, cats=cats)
        assert code == 0 and "data-x.js" in files, log
        subject = subprocess.run(["git", "log", "-1", "--format=%s", "main"], cwd=tmp_path / f"c{i}" / "remoto.git",
                                 capture_output=True, text=True, check=True).stdout.strip()
        assert re.fullmatch(asunto, subject), subject


def test_the_clock_launches_the_lane_only_when_due_and_switched_on():
    """El paso que decide lee la variable CARRIL_MAYORES por env (nunca interpolada en el guion) y solo con ella a 1
    lista también carril-mayores.yml, activar.yml e historico.yml y pasa --carril y --activar; el que lanza el
    carril, solo con due_carril, sobre main, y espera a verlo como el de la pasada. Nada más lanza carril-mayores.yml."""
    _, job = _reloj_job()
    steps = job["steps"]
    decide = next(st for st in steps if "reloj_pasadas.py" in (st.get("run") or ""))
    lane = _lanzar_carril(steps)
    assert lane["name"] == LANZAR_CARRIL
    assert steps.index(decide) < steps.index(lane)
    assert decide["env"] == {"GH_TOKEN": "${{ github.token }}", "CARRIL_MAYORES": "${{ vars.CARRIL_MAYORES }}"}
    run = decide["run"]
    switch = run.index('if [ "${CARRIL_MAYORES:-}" = 1 ]; then')
    other = run.index("else", switch)
    assert re.search(r"for wf in carril-mayores activar historico; do", run)       # los tres, solo aquí
    listing = re.search(r'gh run list --repo "\$GITHUB_REPOSITORY" --workflow "\$wf\.yml" --limit 20 \\\n\s+'
                        r'--json (\S+) > "\$RUNNER_TEMP/\$wf\.json"', run)
    assert listing and switch < listing.start() < other, run
    assert set(listing.group(1).split(",")) >= {"status", "createdAt", "startedAt"}
    lane_call = run.index("--carril")
    assert switch < lane_call < other and run.count("--carril") == 1 and run.count("--activar") == 2
    assert '--activar "$RUNNER_TEMP/activar.json" --activar "$RUNNER_TEMP/historico.json"' in run
    assert lane["if"] == f"steps.{decide['id']}.outputs.due_carril == 'true'"
    assert lane["env"] == {"GH_TOKEN": "${{ github.token }}"} and not lane.get("continue-on-error")
    assert "set -euo pipefail" in lane["run"]
    assert 'gh workflow run carril-mayores.yml --ref main --repo "$GITHUB_REPOSITORY"' in lane["run"]
    assert re.search(r"gh run list [^\n]*--workflow carril-mayores\.yml", lane["run"]) and "update.yml" not in lane["run"]
    launchers = sorted(f.name for f in WF_DIR.glob("*.yml") if "carril-mayores.yml" in "\n".join(
        (s.get("run") or "") for j in _load(f.name)["jobs"].values() for s in j.get("steps", [])))
    assert launchers == ["reloj.yml", "update.yml"], launchers
    relanza = [s for s in _steps(_load("update.yml"), "update") if "carril-mayores.yml" in (s.get("run") or "")]
    assert [s.get("name") for s in relanza] == [RELANZAR], "en update.yml, solo el relanzamiento"


def _gh_por_workflow(tmp_path, listas):
    """Un gh de mentira que apunta cada llamada en tmp_path/llamadas y responde a `gh run list --workflow X` con
    listas[X] (un texto; sin él, un fallo)."""
    (tmp_path / "listas").mkdir(parents=True)
    for name, text in listas.items():
        (tmp_path / "listas" / f"{name}.json").write_text(text, encoding="utf-8")
    calls = tmp_path / "llamadas"
    return (f'echo "$*" >> "{calls}"\n'
            'wf=""; prev=""; for a in "$@"; do [ "$prev" = --workflow ] && wf="$a"; prev="$a"; done\n'
            f'f="{tmp_path}/listas/$wf.json"\n'
            '[ -f "$f" ] || { echo "HTTP 502: Bad Gateway" >&2; exit 1; }\n'
            'cat "$f"'), calls


def test_the_decide_step_runs_for_real_with_and_without_the_lane(tmp_path):
    """El guion de verdad del paso que decide, con un gh de mentira. Sin la variable (o con otra cosa que 1): solo
    lista update.yml, como siempre, y due_carril=false. Con ella a 1: lista también el carril, la activación y el
    histórico; un fallo de cualquiera de las cuatro listas lo deja en rojo y sin escribir nada (ni due: no se sabe
    si el carril está en marcha)."""
    busy = json.dumps([{"number": 9, "event": "workflow_dispatch", "status": "in_progress", "conclusion": "",
                        "createdAt": "2026-12-01T10:00:00Z", "startedAt": "2026-12-01T10:00:00Z"}])
    for i, value in enumerate((None, "", "0", "true")):
        body, calls = _gh_por_workflow(tmp_path / f"off{i}", {"update.yml": "[]"})
        code, out, log = _run_decide_step(tmp_path / f"off{i}", body, {} if value is None else {"CARRIL_MAYORES": value})
        assert code == 0 and out == "due=true\ndue_carril=false\n", (value, code, out, log)
        assert [l.split("--workflow ")[1].split()[0] for l in calls.read_text().splitlines()] == ["update.yml"], value
    todas = {"update.yml": busy, "carril-mayores.yml": "[]", "activar.yml": "[]", "historico.yml": "[]"}
    body, calls = _gh_por_workflow(tmp_path / "on", todas)
    code, out, log = _run_decide_step(tmp_path / "on", body, {"CARRIL_MAYORES": "1"})
    assert code == 0 and out == "due=false\ndue_carril=false\n", (code, out, log)
    listed = [l.split("--workflow ")[1].split()[0] for l in calls.read_text().splitlines()]
    assert listed == ["update.yml", "carril-mayores.yml", "activar.yml", "historico.yml"], listed
    assert "Carril de las categorías mayores: no toca" in log, log
    for missing in ("carril-mayores.yml", "activar.yml", "historico.yml"):
        body, _ = _gh_por_workflow(tmp_path / f"falla-{missing}", {k: v for k, v in todas.items() if k != missing})
        code, out, log = _run_decide_step(tmp_path / f"falla-{missing}", body, {"CARRIL_MAYORES": "1"})
        assert code != 0 and out is None, (missing, code, out, log)
    body, _ = _gh_por_workflow(tmp_path / "basura", {**todas, "historico.yml": "<html>no es la lista</html>"})
    code, out, log = _run_decide_step(tmp_path / "basura", body, {"CARRIL_MAYORES": "1"})
    assert code != 0 and out is None, (code, out, log)


def test_el_carril_esta_nombrado_donde_el_bot():
    """Para parar las pasadas hay que saber quién lanza o llama a update.yml: los comentarios de update.yml y de
    reloj.yml nombran el carril (con su número de pasada propio y por qué el reloj no lo cuenta como del bot)."""
    for name in ("update.yml", "reloj.yml"):
        head = "\n".join(line for line in (WF_DIR / name).read_text(encoding="utf-8").splitlines()
                         if line.lstrip().startswith("#"))
        assert "carril-mayores.yml" in head and "CARRIL_MAYORES" in head, name


def test_tests_yml_paths_cover_the_lane():
    trig = _triggers(_load("tests.yml"))
    for event in ("push", "pull_request"):
        assert ".github/workflows/carril-mayores.yml" in trig[event]["paths"], event


def test_las_pruebas_no_dependen_del_carril_del_job():
    """En una pasada del carril, FIFLP_CATS (del env del job) llega también a las pruebas de la puerta: conftest
    la quita, y las que la miran la ponen ellas (monkeypatch)."""
    assert "FIFLP_CATS" not in os.environ


# ------------------------------------------- el reloj lanza el carril del histórico
#
# Desde el 25/11/2026 historico.yml no tiene cron (GitHub lo perdía: ese día, el de las 18:47 y el de las 21:47 UTC):
# lo lanza el reloj, cada hora y media (reloj_pasadas.due_historico, probada en test_reloj_pasadas.py), en dos pasos al final
# del job, con continue-on-error: un fallo suyo no tumba el reloj ni le quita una pasada al bot.

TOCA_HISTORICO = "¿Toca el histórico?"
LANZAR_HISTORICO = "Lanzar el histórico"
# Los pasos de antes del histórico (el checkout, «¿Toca una pasada?», «Lanzar la pasada» y «Lanzar el carril»), tal
# cual estaban en b671477a: la huella de su YAML (json.dumps(pasos, sort_keys=True, ensure_ascii=False), sha256).
# Un cambio en ellos se hace a propósito, y entonces se cambia aquí.
PASOS_DEL_RELOJ = ["Checkout (solo el reloj)", "¿Toca una pasada?", "Lanzar la pasada", "Lanzar el carril"]
HUELLA_PASOS_DEL_RELOJ = "9397d539ee10a6b9cf260993ac3489e27d7e0e8d382e9b561641dcee673dcc88"
LISTA_RUNS = "number,event,status,conclusion,createdAt,startedAt"


def _reloj_step(name):
    _, job = _reloj_job()
    return next(st for st in job["steps"] if st.get("name") == name)


def test_los_pasos_del_reloj_de_antes_no_cambian():
    """Lo del histórico va detrás y aparte: los pasos que lanzan las pasadas del bot y del carril no se tocan."""
    import hashlib
    _, job = _reloj_job()
    steps = job["steps"]
    assert [st.get("name") for st in steps] == PASOS_DEL_RELOJ + [TOCA_HISTORICO, LANZAR_HISTORICO]
    huella = hashlib.sha256(json.dumps(steps[:4], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    assert huella == HUELLA_PASOS_DEL_RELOJ, "los pasos del bot y del carril han cambiado"
    assert "continue-on-error" not in job, "un fallo de lo del bot sigue dejando el job en rojo"
    assert not any(st.get("continue-on-error") for st in steps[:4])


def test_the_clock_launches_the_historico_last_and_apart():
    """«¿Toca el histórico?» corre solo si en este tick no se lanza ni la pasada del bot ni la del carril, siempre (con o
    sin CARRIL_MAYORES), lista el histórico, el carril y la activación en ficheros suyos y llama a reloj_pasadas.py
    con --historico y tres --otros (la lista del bot, la del primer paso); «Lanzar el histórico», solo con
    due_historico, sobre main, y espera a verlo como los otros dos. Los dos, con continue-on-error: el job sigue en
    verde aunque fallen (un fallo del histórico no deja al bot sin pasadas: el reloj en rojo cada 15 min se miraría
    como si fuera del bot)."""
    _, job = _reloj_job()
    decide, toca, lanza = _reloj_step("¿Toca una pasada?"), _reloj_step(TOCA_HISTORICO), _reloj_step(LANZAR_HISTORICO)
    assert toca["id"] == "historico" and toca.get("continue-on-error") is True and lanza.get("continue-on-error") is True
    assert toca["if"] == (f"steps.{decide['id']}.outputs.due != 'true' && "
                          f"steps.{decide['id']}.outputs.due_carril != 'true'")
    assert toca["env"] == {"GH_TOKEN": "${{ github.token }}"}, "sin CARRIL_MAYORES: siempre"
    run = toca["run"]
    assert run.startswith("set -euo pipefail\n") and "||" not in run and "CARRIL_MAYORES" not in run
    assert re.search(r"for wf in historico carril-mayores activar; do", run)
    listing = re.search(r'gh run list --repo "\$GITHUB_REPOSITORY" --workflow "\$wf\.yml" --limit 20 \\\n\s+'
                        r'--json (\S+) > "(\$RUNNER_TEMP/historico/\$wf\.json)"', run)
    assert listing and listing.group(1) == LISTA_RUNS, run
    # Sus ficheros no pisan los del primer paso ($RUNNER_TEMP/pasadas.json y $RUNNER_TEMP/$wf.json).
    primeros = set(re.findall(r'> "([^"]+)"', decide["run"]))
    assert primeros == {"$RUNNER_TEMP/pasadas.json", "$RUNNER_TEMP/$wf.json"}, primeros
    assert not primeros & set(re.findall(r'> "([^"]+)"', run))
    llamada = run[run.index("python3 scripts/reloj_pasadas.py"):]
    args = re.findall(r'--(historico|otros) "([^"]+)"', llamada)
    assert args == [("historico", "$RUNNER_TEMP/historico/historico.json"), ("otros", "$RUNNER_TEMP/pasadas.json"),
                    ("otros", "$RUNNER_TEMP/historico/carril-mayores.json"),
                    ("otros", "$RUNNER_TEMP/historico/activar.json")], args
    assert "<" not in llamada, "el modo del histórico no lee la entrada estándar"
    assert lanza["if"] == "steps.historico.outputs.due_historico == 'true'"
    assert lanza["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert "set -euo pipefail" in lanza["run"]
    assert 'gh workflow run historico.yml --ref main --repo "$GITHUB_REPOSITORY"' in lanza["run"]
    assert " -f " not in lanza["run"], "sin entradas: accion=seguir"
    assert re.search(r"gh run list [^\n]*--workflow historico\.yml", lanza["run"])
    assert "update.yml" not in lanza["run"] and "carril-mayores.yml" not in lanza["run"]
    # La misma espera que los otros dos pasos que lanzan.
    espera = lanza["run"].split("\n", 2)[2]
    assert espera.replace("historico.yml", "carril-mayores.yml").replace("Histórico lanzado", "Carril lanzado") \
        .replace("El histórico está lanzado", "El carril está lanzado") \
        == _lanzar_carril(job["steps"])["run"].split("\n", 2)[2]


def test_solo_el_reloj_y_el_propio_carril_lanzan_el_historico():
    """historico.yml sin cron: lo lanzan el reloj y su paso «Siguiente» (y el dueño, a mano). Y los workflows con cron
    son los que son: GitHub los desactiva tras 60 días sin actividad (reloj.yml: test_how_to_wake_the_clock_…).
    web.yml (parte D, la rama web) lleva uno cada 6 h solo de reserva: la rama la ponen al día el bot y la activación
    en cada subida, y si su cron no llega no se pierde nada."""
    launchers = sorted(f.name for f in WF_DIR.glob("*.yml") if "gh workflow run historico.yml" in "\n".join(
        (s.get("run") or "") for j in _load(f.name)["jobs"].values() for s in j.get("steps", [])))
    assert launchers == ["historico.yml", "reloj.yml"], launchers
    con_cron = sorted(f.name for f in WF_DIR.glob("*.yml") if "schedule" in _triggers(_load(f.name)))
    assert con_cron == ["mygol.yml", "reloj.yml", "tests.yml", "web.yml"], con_cron


# La hora de los pasos del reloj en estas pruebas: un martes a media mañana, fuera de las ventanas de partidos y a más
# de una hora de la siguiente (5 min después de las ejecuciones «en marcha» de abajo).
AHORA_DEL_RELOJ = "2026-12-01T10:05:00Z"
EN_LA_VENTANA = "2026-12-04T18:30:00Z"      # un viernes a las 18:30 de Canarias


def _run_reloj_step(tmp_path, name, gh_script, pasadas="[]", now=AHORA_DEL_RELOJ):
    """El guion de un paso de reloj.yml, con bash y un gh de mentira (`gh_script`), desde la raíz del repositorio, con
    la lista del bot que dejó el primer paso ($RUNNER_TEMP/pasadas.json): (código, $GITHUB_OUTPUT o None, la salida).
    La hora del paso es `now` y no la de la máquina: un python3 de mentira le pasa --now a reloj_pasadas.py. Con la
    de la máquina, el paso contesta «ventana de partidos» antes de mirar nada más, y la prueba salía en rojo en las
    ventanas (viernes 27/11/2026 a las 18:03: la pasada del bot no publicó sus datos)."""
    import sys
    step = _reloj_step(name)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "gh").write_text("#!/bin/bash\n" + gh_script + "\n", encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    (bin_dir / "sleep").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")       # sin esperar
    (bin_dir / "sleep").chmod(0o755)
    (bin_dir / "python3").write_text(
        "#!/bin/bash\n"
        f'[ "$1" = scripts/reloj_pasadas.py ] && exec "{sys.executable}" "$@" --now "{now}"\n'
        f'exec "{sys.executable}" "$@"\n', encoding="utf-8")
    (bin_dir / "python3").chmod(0o755)
    (tmp_path / "pasadas.json").write_text(pasadas, encoding="utf-8")
    out = tmp_path / "salida"
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}", "RUNNER_TEMP": str(tmp_path),
           "GITHUB_OUTPUT": str(out), "GITHUB_REPOSITORY": "dueño/futbol-base", "GH_TOKEN": "x"}
    done = subprocess.run(["bash", "-c", step["run"]], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    return done.returncode, (out.read_text() if out.exists() else None), done.stdout + done.stderr


def test_the_historico_step_runs_for_real(tmp_path):
    """El guion de verdad de «¿Toca el histórico?», con un gh de mentira: lista los tres workflows (y no update.yml: su
    lista es la del primer paso) y escribe due_historico, y solo eso. Con un gh que falla en cualquiera de las tres
    listas, o que responde otra cosa: en rojo, sin due_historico (el paso que lanza no corre) y sin lanzar nada."""
    busy = json.dumps([{"number": 9, "event": "workflow_dispatch", "status": "in_progress", "conclusion": "",
                        "createdAt": "2026-12-01T10:00:00Z", "startedAt": "2026-12-01T10:00:00Z"}])
    todas = {"historico.yml": busy, "carril-mayores.yml": "[]", "activar.yml": "[]"}
    body, calls = _gh_por_workflow(tmp_path / "bien", todas)
    code, out, log = _run_reloj_step(tmp_path / "bien", TOCA_HISTORICO, body)
    assert code == 0 and out == "due_historico=false\n", (code, out, log)
    assert "Carril del histórico: no toca: la 9 de historico.yml está in_progress." in log, log
    listed = [l.split("--workflow ")[1].split()[0] for l in calls.read_text().splitlines()]
    assert listed == ["historico.yml", "carril-mayores.yml", "activar.yml"], listed
    # La lista del bot es la del primer paso: una pasada en marcha también lo para.
    body, _ = _gh_por_workflow(tmp_path / "bot", {**todas, "historico.yml": "[]"})
    code, out, log = _run_reloj_step(tmp_path / "bot", TOCA_HISTORICO, body, pasadas=busy)
    assert code == 0 and out == "due_historico=false\n" and "update.yml, carril-mayores.yml o activar.yml" in log, log
    # Sin nada en marcha, toca; y a la misma hora de un día de partidos, no: en las ventanas el carril no lee.
    libres = {k: "[]" for k in todas}
    code, out, log = _run_reloj_step(tmp_path / "libre", TOCA_HISTORICO, _gh_por_workflow(tmp_path / "libre", libres)[0])
    assert code == 0 and out == "due_historico=true\n", (code, out, log)
    code, out, log = _run_reloj_step(tmp_path / "ventana", TOCA_HISTORICO,
                                     _gh_por_workflow(tmp_path / "ventana", libres)[0], now=EN_LA_VENTANA)
    assert code == 0 and out == "due_historico=false\n", (code, out, log)
    assert "Carril del histórico: no toca: ventana de partidos (viernes de 18:00 a 24:00)" in log, log
    for missing in todas:
        body, calls = _gh_por_workflow(tmp_path / f"falla-{missing}", {k: v for k, v in todas.items() if k != missing})
        code, out, log = _run_reloj_step(tmp_path / f"falla-{missing}", TOCA_HISTORICO, body)
        assert code != 0 and out is None, (missing, code, out, log)
        assert not any("workflow run" in l for l in calls.read_text().splitlines()), missing
    body, _ = _gh_por_workflow(tmp_path / "basura", {**todas, "activar.yml": "<html>no es la lista</html>"})
    code, out, log = _run_reloj_step(tmp_path / "basura", TOCA_HISTORICO, body)
    assert code != 0 and out is None, (code, out, log)
    code, out, log = _run_reloj_step(tmp_path / "sin-pasadas", TOCA_HISTORICO, _gh_por_workflow(
        tmp_path / "sin-pasadas", {k: "[]" for k in todas})[0], pasadas="no es json")
    assert code != 0 and out is None, (code, out, log)


def test_the_historico_launch_step_runs_for_real(tmp_path):
    """«Lanzar el histórico» lanza historico.yml sobre main, sin entradas, y espera a que GitHub lo enseñe."""
    calls = tmp_path / "llamadas"
    body = (f'echo "$*" >> "{calls}"\n'
            'case "$1 $2" in "run list") echo 1 ;; esac')
    code, out, log = _run_reloj_step(tmp_path, LANZAR_HISTORICO, body)
    assert code == 0 and "Histórico lanzado: 1 sin acabar." in log, log
    lines = calls.read_text().splitlines()
    assert lines[0] == "workflow run historico.yml --ref main --repo dueño/futbol-base", lines
    assert len(lines) == 2 and "--workflow historico.yml" in lines[1], lines


# ------------------------------------------------- la base completa para descargar (parte D, tarea 5)

DESCARGA = "Base completa del día"


def test_la_descarga_va_antes_del_commit_y_no_para_la_pasada():
    """El ZIP del día va tras las suites y antes del commit (data-health.json, con su `descarga`, sube en él), solo
    en una pasada sana, con plazo propio y sin poder parar la pasada: sin la release, con gh en rojo o colgado, la
    pasada publica igual. Sube a la release fija base-completa del repositorio escrito entero (--clobber: el ZIP de
    ayer se sustituye) con el GITHUB_TOKEN del job."""
    steps, step = _update_step(DESCARGA)
    names = [s.get("name") for s in steps]
    assert names.index("Tests Node (bloquean el commit si fallan)") + 1 == names.index(DESCARGA) \
        == names.index("Commit y push si hay cambios") - 1
    assert step.get("id") == "descarga"
    assert step["if"] == "success() && steps.scrape.outcome == 'success'"
    assert step.get("continue-on-error") is True
    assert 0 < step.get("timeout-minutes", 0) <= 10
    assert step["env"] == {"GH_TOKEN": "${{ github.token }}"}
    run = step["run"]
    assert "python3 scripts/descarga.py toca" in run
    assert 'python3 scripts/descarga.py preparar "$RUNNER_TEMP/futbolbase.zip"' in run
    assert f'gh release upload base-completa "$RUNNER_TEMP/futbolbase.zip" --clobber -R {V2_REPO}' in run
    assert 'python3 scripts/descarga.py apuntar "$RUNNER_TEMP/futbolbase.zip"' in run
    assert run.index("preparar") < run.index("gh release upload") < run.index("apuntar")
    assert "git " not in run and "${{" not in run
    # Ni la descarga ni nada después del commit cambian lo que decide el commit: solo él sube.
    commit = _update_step("Commit y push si hay cambios")[1]
    assert commit["if"] == "success() && steps.scrape.outcome == 'success'"


def _run_descarga(tmp_path, report, gh_exit=0):
    """El guion de verdad del paso, con descarga.py de verdad (copiado con lo que importa, sobre una base de
    mentira) y un gh de mentira. (código de salida, órdenes de gh, data-health.json tras el paso, salida)."""
    import shutil
    import sqlite3
    _, step = _update_step(DESCARGA)
    work = tmp_path / "arbol"
    (work / "scripts").mkdir(parents=True)
    for name in ("descarga.py", "source_health.py", "portal_config.py", "escritura.py", "categorias.py"):
        shutil.copy2(ROOT / "scripts" / name, work / "scripts" / name)
    con = sqlite3.connect(work / "futbolbase.db")
    con.execute("CREATE TABLE t(x)")
    con.execute("INSERT INTO t VALUES (1)")
    con.commit()
    con.close()
    (work / "data-health.json").write_text(json.dumps(report), encoding="utf-8")
    runner = tmp_path / "runner"
    runner.mkdir()
    bin_dir, calls = tmp_path / "bin", tmp_path / "gh-llamadas"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(f'#!/bin/bash\necho "$*" >> "{calls}"\nexit {gh_exit}\n', encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}", "GH_TOKEN": "x",
           "RUNNER_TEMP": str(runner)}
    done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=work, env=env, capture_output=True, text=True,
                          timeout=60)
    return (done.returncode, (calls.read_text().splitlines() if calls.exists() else []),
            json.loads((work / "data-health.json").read_text()), done.stdout + done.stderr)


def test_la_descarga_de_verdad(tmp_path):
    """La primera pasada del día sube el ZIP y lo apunta; la siguiente no hace nada; con gh en rojo (la release no
    existe) el paso sale en rojo y data-health.json no cambia: no apunta un ZIP que no se ha subido."""
    from datetime import datetime, timezone
    hoy = datetime.now(timezone.utc).date().isoformat()
    sube = f"release upload base-completa {tmp_path / 'primera' / 'runner' / 'futbolbase.zip'} --clobber -R {V2_REPO}"
    code, calls, report, log = _run_descarga(tmp_path / "primera", {"groups": {}})
    assert code == 0 and calls == [sube], log
    assert report["descarga"]["fecha"] == hoy and report["descarga"]["bytes"] > 0
    assert report["descarga"]["url"].endswith("/releases/download/base-completa/futbolbase.zip")
    code, calls, report2, log = _run_descarga(tmp_path / "segunda", report)
    assert code == 0 and calls == [] and report2 == report and "ya está subida" in log, log
    ayer = {"groups": {}, "descarga": {**report["descarga"], "fecha": "2020-01-01"}}
    code, calls, report3, log = _run_descarga(tmp_path / "gh-falla", ayer, gh_exit=1)
    assert code != 0 and len(calls) == 1 and report3 == ayer, log


# ------------------------------------------------- la rama web (parte D, tarea 6)

WEB = "Poner al día la rama web"


def test_web_yml():
    """web.yml pone al día la rama web (la que publica Pages) tras un push a main a mano, a mano y cada 6 h por si
    el bot o la activación no pudieron. Solo contents: write, uno a la vez sin cancelar al que corre, sobre el main
    de ahora."""
    data = _load("web.yml")
    trig = _triggers(data)
    assert trig["push"] == {"branches": ["main"]}
    assert "workflow_dispatch" in trig
    assert trig["schedule"] == [{"cron": "41 */6 * * *"}]
    assert set(trig) == {"push", "workflow_dispatch", "schedule"}
    assert data["permissions"] == {"contents": "write"}
    assert data["concurrency"] == {"group": "rama-web", "cancel-in-progress": False}
    assert list(data["jobs"]) == ["web"]
    job = data["jobs"]["web"]
    assert job["runs-on"] == "ubuntu-24.04" and job["timeout-minutes"] == 10
    assert "permissions" not in job
    pasos = job["steps"]
    assert pasos[0]["uses"] == "actions/checkout@v5" and pasos[0]["with"] == {"ref": "main"}
    assert pasos[-1]["name"] == WEB and pasos[-1]["run"].strip() == "python3 scripts/rama_web.py publicar"
    assert len(pasos) == 2
    texto = (WF_DIR / "web.yml").read_text(encoding="utf-8")
    assert "--force" not in texto and "git push" not in texto


def test_el_bot_y_la_activacion_ponen_al_dia_la_web():
    """El bot, tras sus subidas (la de datos y la del diagnóstico: data-health.json también es de la web) y antes de
    lanzar la activación; la activación, tras las suyas. Siempre que no se haya cancelado, también con algo en rojo,
    y sin poder parar nada (continue-on-error, con plazo): un fallo lo arregla la vez siguiente o web.yml."""
    steps, step = _update_step(WEB)
    names = [s.get("name") for s in steps]
    assert names.index(DIAGNOSTICO) + 1 == names.index(WEB) == names.index(LANZAR) - 1
    assert names.index("Commit y push si hay cambios") < names.index(WEB)
    assert step["if"] == "${{ !cancelled() }}"
    assert step.get("continue-on-error") is True
    assert 0 < step.get("timeout-minutes", 0) <= 10
    assert step["run"].strip() == "python3 scripts/rama_web.py publicar"
    assert "env" not in step
    act = _activar_step(WEB)
    _, job = _activar()
    nombres = [s.get("name") for s in job["steps"]]
    assert nombres.index("Publicar el fallo si las pruebas fallan") + 1 == nombres.index(WEB) \
        == nombres.index("Activación en rojo") - 1
    assert act["if"] == "${{ !cancelled() && steps.activar.outcome != 'skipped' }}"
    assert act.get("continue-on-error") is True
    assert 0 < act.get("timeout-minutes", 0) <= 10
    assert act["run"].strip() == "python3 scripts/rama_web.py publicar"
    # Los permisos de la activación no cambian (sin gh workflow run).
    assert _load("activar.yml")["permissions"] == {"contents": "write"}
    for name in ("update.yml", "activar.yml", "web.yml"):
        assert "--force" not in (WF_DIR / name).read_text(encoding="utf-8"), name


def test_tests_yml_paths_cover_web_yml():
    trig = _triggers(_load("tests.yml"))
    for event in ("push", "pull_request"):
        assert ".github/workflows/web.yml" in trig[event]["paths"], event
