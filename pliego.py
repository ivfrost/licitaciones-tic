#!/usr/bin/env python3
"""Convierte los PCAP/PPT en fichas cortas para que Hermes no lea 100 páginas.

Capa determinista: selecciona, no interpreta. Decide qué páginas importan y las
deja en texto plano; los valores los extrae Hermes, citando el párrafo.
Todo el PDF se maneja con PyMuPDF, sin depender de poppler ni de binarios del SO.

    .venv/bin/python pliego.py --date 2026-11-24

Salida: fichas/<expediente>.md  +  fichas/manifest.csv
"""
import argparse
import csv
import os
import re
import sqlite3
import sys
import unicodedata

import pymupdf
import requests

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

TEMAS = {
    "resumen":  ["cuadro resumen", "resumen de caracteristicas", "caracteristicas del contrato"],
    "duracion": ["duracion del contrato", "plazo de ejecucion", "anualidades", "prorroga"],
    "pago":     ["forma de pago", "regimen de pago", "facturacion", "revision de precios",
                 "abono", "abonar"],
    "baremo":   ["criterios de adjudicacion", "valoracion de las ofertas", "baremo",
                 "juicio de valor", "ponderacion"],
    "bajas":    ["anormal", "desproporcionad", "temerar"],
}

MAX_CHARS = 150_000     # tope por pliego tras limpiar espacios
MIN_CHARS_PAGINA = 200  # por debajo de esto el PDF no tiene capa de texto
MAX_ESCANEO = 5         # páginas de un escaneo que se renderizan


def slug(s):
    return re.sub(r"[^\w.-]", "_", s)


def norm(s):
    s = unicodedata.normalize("NFKD", s.lower())
    return re.sub(r"\s+", " ", "".join(c for c in s if not unicodedata.combining(c)))


def limpiar(pag):
    """Quita el relleno de columnas y las líneas vacías: es ruido para el LLM."""
    lineas = (re.sub(r"[ \t]+", " ", l).strip() for l in pag.splitlines())
    return "\n".join(l for l in lineas if l)


def contiene(texto_norm, clave):
    """El texto de algunos PDF viene con el kerning roto ('CO NTRATO')."""
    if clave in texto_norm:
        return True
    return len(clave) > 6 and clave.replace(" ", "") in texto_norm.replace(" ", "")


def renderizar(doc, paginas, destino):
    """PNG a 150 dpi de las páginas indicadas (1-based)."""
    os.makedirs(destino, exist_ok=True)
    salida = []
    for p in paginas:
        if not 1 <= p <= doc.page_count:
            continue
        ruta = os.path.join(destino, f"p{p:03d}.png")
        doc[p - 1].get_pixmap(dpi=150).save(ruta)
        salida.append(ruta)
    return salida


def ficha(path, expediente, tipo, destino):
    """Devuelve (markdown, meta) de un pliego."""
    with pymupdf.open(path) as doc:
        n_pag = doc.page_count
        paginas_txt = [limpiar(p.get_text("text", sort=True)) for p in doc]
    texto = "\f".join(paginas_txt)
    densidad = len(texto) / max(n_pag, 1)
    meta = {"paginas": n_pag, "chars": len(texto), "escaneado": densidad < MIN_CHARS_PAGINA,
            "paginas_relevantes": 0, "imagenes": 0}

    if meta["escaneado"]:
        # shortcut: escaneos solo desde la pág. 1; el cuadro resumen va ahí.
        # Si no aparece, hay que revisar el pliego a mano.
        with pymupdf.open(path) as doc:
            imgs = renderizar(doc, range(1, min(n_pag, MAX_ESCANEO) + 1),
                              os.path.join(destino, slug(expediente)))
        meta["imagenes"] = len(imgs)
        cuerpo = ("_PDF sin capa de texto (escaneado). Se adjuntan las primeras "
                  f"{len(imgs)} páginas como imagen; ahí va el cuadro resumen._\n\n"
                  + "\n".join(f"- ![{os.path.basename(i)}]({i})" for i in imgs))
    else:
        if len(texto) <= MAX_CHARS:
            # el pliego cabe entero: seleccionar páginas solo perdería datos
            elegidas = [(i, ["completo"], p.strip())
                        for i, p in enumerate(paginas_txt, 1) if p.strip()]
        else:
            elegidas = []
            for i, pag in enumerate(paginas_txt, 1):
                n = norm(pag)
                temas = [t for t, kws in TEMAS.items() if any(contiene(n, k) for k in kws)]
                if temas:
                    elegidas.append((i, temas, pag.strip()))
            if not elegidas and paginas_txt:
                elegidas = [(1, ["sin coincidencias"], paginas_txt[0].strip())]

        trozos, total = [], 0
        for n, (i, temas, pag) in enumerate(elegidas):
            if total + len(pag) > MAX_CHARS:
                trozos.append(f"_cortado en {total} chars; quedan "
                              f"{len(elegidas) - n} páginas relevantes sin incluir._\n")
                break
            trozos.append(f"### pág. {i} · {', '.join(temas)}\n\n```\n{pag}\n```\n")
            total += len(pag)
        meta["paginas_relevantes"] = sum(1 for t in trozos if t.startswith("### "))
        cuerpo = "\n".join(trozos)

    md = (f"# Ficha · {expediente} · {tipo}\n\n"
          f"- Páginas: {n_pag} · chars: {len(texto)} · "
          f"{'ESCANEADO' if meta['escaneado'] else 'texto'}\n\n{cuerpo}\n")
    return md, meta


def descargar(url, dest):
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return
    with requests.get(url, headers={"User-Agent": UA}, stream=True,
                      timeout=(15, 600)) as r:
        r.raise_for_status()
        tmp = dest + ".part"
        with open(tmp, "wb") as f:
            for c in r.iter_content(1 << 16):
                f.write(c)
    os.replace(tmp, dest)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    ap.add_argument("--db", default=os.path.join("data", "placsp.db"))
    ap.add_argument("--out", default="fichas")
    ap.add_argument("--pdfs", default=os.path.join("data", "pliegos"))
    ap.add_argument("--max-importe", type=float, default=70000)
    ap.add_argument("--all", action="store_true",
                    help="todas las del día, no solo TIC bajo el umbral")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        sys.exit(f"No existe {args.db}. Ejecuta pull.py primero.")

    con = sqlite3.connect(args.db)
    # misma vista que el informe: solo oportunidades con presupuesto fiable
    filtro = "" if args.all else " AND importe_sin_iva < ?"
    params = [args.date] + ([] if args.all else [args.max_importe])
    exp = [r[0] for r in con.execute(
        "SELECT expediente FROM oportunidades WHERE "
        "COALESCE(NULLIF(fecha_anuncio, ''), fecha_publicacion) = ?" + filtro, params)]
    if not exp:
        # día vacío no es un fallo: el cron debe seguir y decirlo, no romperse
        print(f"Sin licitaciones TIC bajo el umbral para {args.date}.", file=sys.stderr)
        return

    os.makedirs(args.out, exist_ok=True)
    os.makedirs(args.pdfs, exist_ok=True)
    manifiesto = []
    for expediente in exp:
        pedazos = []
        for nombre, url in con.execute(
                "SELECT nombre, url FROM documentos WHERE expediente = ? AND ("
                "tipo IN ('PCAP','PPT') OR (tipo = 'ANEXO' AND lower(nombre) LIKE '%.pdf'))"
                " ORDER BY tipo", (expediente,)):
            dest = os.path.join(args.pdfs, slug(f"{expediente}_{nombre}"))
            print(f"  {expediente[:28]:28} {nombre[:40]}", flush=True)
            try:
                descargar(url, dest)
                md, meta = ficha(dest, expediente, nombre, os.path.join(args.out, "_img"))
            except Exception as exc:
                print(f"    fallo: {exc}", file=sys.stderr)
                continue
            pedazos.append(md)
            manifiesto.append({"expediente": expediente, "documento": nombre,
                               "paginas": meta["paginas"], "chars": meta["chars"],
                               "escaneado": int(meta["escaneado"]),
                               "paginas_incluidas": meta["paginas_relevantes"],
                               "imagenes": meta["imagenes"]})
        if pedazos:
            with open(os.path.join(args.out, slug(expediente) + ".md"),
                      "w", encoding="utf-8") as f:
                f.write("\n\n".join(pedazos))

    ruta = os.path.join(args.out, "manifest.csv")
    with open(ruta, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(manifiesto[0].keys()) if manifiesto else
                           ["expediente", "documento", "paginas", "chars",
                            "escaneado", "paginas_incluidas", "imagenes"])
        w.writeheader()
        w.writerows(manifiesto)

    esc = sum(m["escaneado"] for m in manifiesto)
    print(f"\n{len(exp)} licitaciones · {len(manifiesto)} pliegos · {esc} escaneados")
    print(f"fichas -> {args.out}/  (manifiesto: {ruta})")


if __name__ == "__main__":
    main()
