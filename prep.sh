#!/usr/bin/env bash
# Preparación previa al agente: descarga del día y fichas de pliegos.
# Descarga PLACSP del día, lo guarda en SQLite y deja las fichas de los pliegos.
# stdout = lo que Hermes recibe como contexto (todo el progreso va a stderr).
set -euo pipefail

PROY="${PROYECTO:-$HOME/licitaciones}"
PY="$PROY/.venv/bin/python"
FECHA="${1:-$(date +%F)}"   # opcional: ./licitaciones_prep.sh 2026-11-24

cd "$PROY"

echo "[licitaciones] pull PLACSP $FECHA" >&2
"$PY" pull.py --date "$FECHA" >&2

echo "[licitaciones] fichas de pliegos" >&2
"$PY" pliego.py --date "$FECHA" >&2

"$PY" - "$FECHA" <<'PY'
import csv
import os
import sqlite3
import sys

import pliego  # solo por slug(), el mismo que usa pliego.py

fecha = sys.argv[1]
con = sqlite3.connect("data/placsp.db")
filas = con.execute("""
    SELECT expediente, titulo, organo_contratacion, importe_sin_iva, importe_con_iva,
           valor_estimado, fecha_cierre, hora_cierre, cpv, enlace
    FROM oportunidades
    WHERE COALESCE(NULLIF(fecha_anuncio, ''), fecha_publicacion) = ?
      AND importe_sin_iva < 70000
    ORDER BY importe_sin_iva
""", (fecha,)).fetchall()

pliegos = {}
if os.path.exists("fichas/manifest.csv"):
    with open("fichas/manifest.csv", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            pliegos.setdefault(r["expediente"], []).append(r)

print(f"FECHA: {fecha}")
print(f"LICITACIONES TIC < 70.000 EUR SIN IVA PUBLICADAS ESE DÍA: {len(filas)}")
if not filas:
    print("\nNo hay nada que extraer hoy. No inventes filas: informa de que el "
          "día quedó vacío y termina.")
    sys.exit(0)

for (exp, titulo, organo, sin_iva, con_iva, est, cierre, hora, cpv, enlace) in filas:
    ficha = os.path.join("fichas", pliego.slug(exp) + ".md")
    print(f"\n## {exp} — {titulo}")
    print(f"- Órgano: {organo}")
    print(f"- Importe sin IVA: {sin_iva} | con IVA: {con_iva} | valor estimado: {est}")
    print(f"- Cierre: {cierre} {str(hora)[:5]}")
    print(f"- CPV: {cpv}")
    print(f"- Enlace: {enlace}")
    print(f"- Ficha: {ficha if os.path.exists(ficha) else 'NO GENERADA'}")
    for p in pliegos.get(exp, []):
        tipo = "ESCANEADO" if p["escaneado"] == "1" else "texto"
        print(f"  - {p['documento']}: {p['paginas']} págs, {tipo}, "
              f"{p['paginas_incluidas']} págs en la ficha")
PY
