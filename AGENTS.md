# Para el agente que abra este repositorio

Esto es la v2 de la web «Fútbol Base Las Palmas». **Antes de tocar nada, lee [docs/relevo.md](docs/relevo.md)**:
qué es, cómo funciona, en qué punto está, qué queda y qué hacer en cada caso.

Lo que no se discute (el detalle y el porqué, en ese documento):

1. La v1 (otro repositorio y la carpeta `~/claude/futbol-base` del PC) no se toca de ninguna manera.
2. Los datos de los niños no se ocultan, ni se recortan, ni se anonimizan. En documentos, pruebas, mensajes de commit e
   informes no se escriben nombres reales de niños (iniciales o el id de la ficha).
3. A la federación (fiflp.com) solo se le pide desde GitHub Actions, respetando su freno: ni runners en paralelo, ni
   proxies, ni relanzar para esquivarlo.
4. Nunca se sube a `main` con un workflow en marcha ni con las pruebas en rojo: el bot deja de publicar.
5. `futbolbase.db` no va en git: tras cada `git pull` o cambio de rama, `python3 scripts/piezas.py montar`.
6. Con el dueño: español, corto y llano; verificar antes de dar algo por hecho; lo opcional queda en «no».
