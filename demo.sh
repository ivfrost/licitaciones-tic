#!/usr/bin/env bash
# Guion para grabar el vídeo sin voz: cada paso se explica en pantalla.
# Uso:  ./demo.sh          (ritmo normal, ~3 min)
#       PAUSA=0 ./demo.sh  (sin esperas, para probar)
cd "$(dirname "$0")" || exit 1
P="${PAUSA:-12}"  # segundos entre pasos; 12 deja el vídeo en ~2:30

paso() { printf '\n\033[1;36m%s\033[0m\n' "$1"; printf '\033[2m%s\033[0m\n\n' "$2"; sleep 2; }
pausa() { sleep "$P"; }

clear
printf '\033[1mLicitaciones publicadas el 24 de noviembre de 2026\033[0m\n'
printf 'España · desarrollo web, software e inteligencia artificial · menos de 70.000 €\n'
sleep 3

paso "0/6  HERRAMIENTAS" \
"Construido con Claude Code en la terminal, modo plan.
Cada día lo ejecuta Hermes, programado.
Python y SQLite guardan y filtran los datos."
pausa

paso "1/6  FUENTE" \
"Los datos salen del portal público de contratación del Estado.
Cada día publica un fichero con las novedades del día."
echo '$ ls data/pages/ | wc -l'
ls data/pages/*.atom | wc -l
pausa
echo
echo '$ ls -lh data/pages/ | head -4'
ls -lh data/pages/*.atom | head -4
pausa

paso "2/6  FILTROS" \
"De todo lo publicado ese día, cuánto cumple cada condición."
echo '$ .venv/bin/python -c "..."'
.venv/bin/python - <<'PY'
import sqlite3
c = sqlite3.connect("data/placsp.db")
d = "fecha_anuncio='2026-11-24'"
filas = [
    ("publicadas ese día (anuncio de licitación)", f"{d}"),
    ("relacionadas con software, web o IA",        f"{d} and es_tic=1"),
    ("y con importe por debajo de 70.000 €",       f"{d} and es_tic=1 and importe_sin_iva>0 and importe_sin_iva<70000"),
]
for etiqueta, cond in filas:
    n = c.execute(f"select count(*) from licitaciones where {cond}").fetchone()[0]
    print(f"   {n:>4}   {etiqueta}")
PY
pausa
echo
printf '\033[2mLas adjudicaciones y los desistimientos también llevan fecha.\n'
printf 'Sin filtrar por tipo de anuncio se cuelan como licitaciones nuevas.\033[0m\n'
pausa

paso "3/6  PLIEGOS" \
"Los documentos de cada licitación los da el propio portal.
Solo se descargan los de las licitaciones que han pasado el filtro."
echo '$ ls data/pliegos/ | head -6'
ls data/pliegos/ | head -6
pausa

paso "4/6  LECTURA DE LOS PLIEGOS" \
"El pliego completo son 60 páginas. No se lee entero:
se extraen las páginas que contienen criterios, plazos y pagos."
echo '$ ls fichas/'
ls fichas/
pausa
echo
echo '$ head -22 fichas/S-04790-2026.md'
head -22 fichas/S-04790-2026.md
pausa

paso "5/6  RESULTADO" \
"Cada dato sacado del pliego guarda la cita y la página de donde sale."
echo '$ .venv/bin/python -c "..."'
.venv/bin/python - <<'PY'
import json
d = json.load(open("data/extraccion/2026-11-24.json"))
e = d[0]
print("   expediente:", e["expediente"])
for k in ("duracion", "forma_pago", "formula_precio"):
    v = e.get(k) or {}
    print(f"   {k}: {str(v.get('valor'))[:60]}")
    print(f"      cita: {str(v.get('cita'))[:70]}")
PY
pausa
echo
echo '$ head -26 informe_2026-11-24.md'
head -26 informe_2026-11-24.md
pausa

paso "6/6  CADA DÍA, SOLO" \
"El proceso está programado y se ejecuta sin intervención."
echo '$ hermes cron list'
hermes cron list 2>/dev/null | sed -n '1,12p'
pausa

printf '\n\033[1mFin.\033[0m\n'
