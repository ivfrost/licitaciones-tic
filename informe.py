#!/usr/bin/env python3
"""Informe markdown para la demo: licitaciones TIC < 70.000 € de una fecha.

Lee la BD SQLite que escribe pull.py; no descarga nada. Va separado del cron a
propósito: el cron acumula datos, esto es la capa de presentación.

    .venv/bin/python informe.py --date 2026-11-24
"""
import argparse
import json
import os
import sqlite3
import sys

import pandas as pd

UMBRAL = 70_000


def eur(x):
    x = pd.to_numeric(x, errors="coerce")
    if pd.isna(x):
        return "—"
    return f"{x:,.2f} €".replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def hay(v):
    """True solo si el valor existe y no está vacío: filtra filas sin dato."""
    if v is None:
        return False
    return not (isinstance(v, str) and not v.strip()) and not pd.isna(v)


def tabla(headers, filas):
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join("---" for _ in headers) + "|"]
    for f in filas:
        out.append("| " + " | ".join(str(c).replace("|", "\\|") for c in f) + " |")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="YYYY-MM-DD, la fecha descargada")
    ap.add_argument("--db", default=os.path.join("data", "placsp.db"))
    ap.add_argument("--extraccion", default=None,
                    help="JSON de Hermes (por defecto data/extraccion/<fecha>.json)")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    args.extraccion = args.extraccion or os.path.join(
        "data", "extraccion", f"{args.date}.json")

    if not os.path.exists(args.db):
        sys.exit(f"No existe {args.db}: todavía no se ha ejecutado la descarga.\n"
                 f"El informe solo lee la BD, no descarga nada. Ejecuta antes:\n"
                 f"  .venv/bin/python pull.py --date {args.date}")

    exc = {}
    if os.path.exists(args.extraccion):
        with open(args.extraccion, encoding="utf-8") as f:
            exc = {e["expediente"]: e for e in json.load(f)}

    con = sqlite3.connect(args.db)
    lic = pd.read_sql("SELECT * FROM licitaciones", con).fillna("")
    ok = pd.read_sql("SELECT * FROM oportunidades", con).fillna("")
    rev = pd.read_sql("SELECT * FROM revisar", con).fillna("")
    bar = pd.read_sql("SELECT * FROM baremos", con).fillna("")
    con.close()

    # día del anuncio de licitación (DOC_CN); si no lo hay, la publicación
    for df in (lic, ok, rev):
        df["dia"] = df.fecha_anuncio.where(df.fecha_anuncio != "", df.fecha_publicacion)
        for c in ("importe_sin_iva", "importe_con_iva", "valor_estimado"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
    lic["es_tic"] = pd.to_numeric(lic.es_tic, errors="coerce")
    bar["puntos"] = pd.to_numeric(bar.puntos, errors="coerce")

    fechas = sorted(set(lic.dia))
    if args.date not in fechas:
        sys.exit(f"La BD no tiene licitaciones publicadas el {args.date} "
                 f"(tiene: {fechas}).\nEjecuta pull.py para esa fecha primero.")

    sel = ok[(ok.dia == args.date) & (ok.importe_sin_iva < UMBRAL)]
    duda = rev[rev.dia == args.date]
    sel = sel.sort_values("importe_sin_iva")

    L = [f"# Licitaciones publicadas el {args.date}\n"]

    for i, r in enumerate(sel.itertuples(), 1):
        x = exc.get(r.expediente, {})

        if i > 1:
            L.append("\n---\n")
        L.append(f"## {i}. {r.titulo}\n")
        L.append(f"**Expediente:** `{r.expediente}`  ")
        L.append(f"**Órgano:** {r.organo_contratacion}  ")
        L.append(f"**Enlace:** <{r.enlace}>\n")

        L.append("### Qué piden\n")
        alcance = (x.get("alcance_trabajos") or {}).get("valor")
        L.append(f"{alcance or r.titulo}\n")

        L.append("### Cuánto pagan\n")
        pagos = [("Importe sin IVA", eur(r.importe_sin_iva))]
        if hay(r.importe_con_iva):
            pagos.append(("Importe con IVA", eur(r.importe_con_iva)))
        # el pliego manda; el feed solo trae el periodo planificado a veces
        dur = ((x.get("duracion") or {}).get("valor")
               or " → ".join(str(v) for v in (r.inicio_ejecucion, r.fin_ejecucion) if hay(v)))
        if hay(dur):
            pagos.append(("Duración", dur))
        for clave, etiqueta in (("prorrogas", "Prórrogas"), ("forma_pago", "Forma de pago")):
            v = (x.get(clave) or {}).get("valor")
            if hay(v):
                pagos.append((etiqueta, v))
        L.append(tabla(["Concepto", "Valor"], pagos))

        b = bar[bar.expediente == r.expediente]
        fp = (x.get("formula_precio") or {}).get("valor", "")
        bt = (x.get("baja_temeraria") or {}).get("valor", "")
        # el criterio económico no siempre se llama "precio"
        es_precio = lambda c: any(k in str(c).lower() for k in ("precio", "económic", "economic"))
        filas = [(y.criterio,
                  f"{y.puntos:g}" if not pd.isna(y.puntos) else "",
                  fp if (fp and es_precio(y.criterio)) else "")
                 for y in b.itertuples()]
        if fp and not any(es_precio(y.criterio) for y in b.itertuples()):
            filas.append(("Precio", "", fp))
        if hay(bt):
            filas.append(("Anormalidad / baja temeraria", "", bt))

        # columnas sin ningún dato fuera: una columna de celdas vacías es ruido
        cols = ["Criterio", "Puntos", "Cómo se calcula"]
        filas = [list(f) for f in filas]
        for idx in (2, 1):
            if not any(f[idx] for f in filas):
                for f in filas:
                    del f[idx]
                del cols[idx]

        L.append("\n### Baremo\n")
        L.append(tabla(cols, filas) if filas else "_Sin criterios publicados._")

        L.append("\n### Cierre\n")
        cierre = []
        if hay(r.fecha_cierre):
            cierre.append(("Fecha y hora límite",
                           f"{r.fecha_cierre} {str(r.hora_cierre)[:5]}".strip()))
        lugar = (x.get("lugar_presentacion") or {}).get("valor") or r.lugar_presentacion
        if hay(lugar):
            cierre.append(("Dónde se presenta",
                           f"<{lugar}>" if str(lugar).startswith("http") else lugar))
        if cierre:
            L.append(tabla(["Concepto", "Valor"], cierre))

    if len(duda):
        L.append("\n---\n\n## Sin presupuesto base publicado\n")
        L.append(tabla(["Expediente", "Órgano", "Valor estimado", "Cierre"],
                       [(r.expediente, r.organo_contratacion, eur(r.valor_estimado),
                         f"{r.fecha_cierre} {str(r.hora_cierre)[:5]}".strip())
                        for r in duda.itertuples()]))

    out = args.out or f"informe_{args.date}.md"
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")

    dia = lic[lic.dia == args.date]
    miles = f"{UMBRAL:,}".replace(",", ".")
    print(f"{len(dia)} publicadas · {int((dia.es_tic == 1).sum())} TIC · "
          f"{len(sel)} bajo {miles} €")
    print(f"-> {out}")


if __name__ == "__main__":
    main()
