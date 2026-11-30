#!/usr/bin/env python3
"""Descarga licitaciones de PLACSP para una fecha de publicación y las escribe
como CSV planos (una fila por licitación) listos para pandas.

Fuente: feed ATOM CODICE de contrataciondelestado.es (sindicacion_643).
Cada página del feed cubre ~24h de actualizaciones; se pagina hacia atrás
siguiendo rel="next" hasta pasar la fecha objetivo.

Salida en --out (por defecto ./data):
  licitaciones.csv  una fila por expediente
  baremos.csv       formato largo: expediente, criterio, tipo, puntos, descripcion
  documentos.csv    PCAP/PPT/anexos con su URL
"""
import argparse
import csv
import os
import re
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime

import requests

FEED = ("https://contrataciondelestado.es/sindicacion/sindicacion_643/"
        "licitacionesPerfilesContratanteCompleto3.atom")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

A = "{http://www.w3.org/2005/Atom}"
CBC = "{urn:dgpe:names:draft:codice:schema:xsd:CommonBasicComponents-2}"
CAC = "{urn:dgpe:names:draft:codice:schema:xsd:CommonAggregateComponents-2}"
PE = "{urn:dgpe:names:draft:codice-place-ext:schema:xsd:CommonAggregateComponents-2}"
PEB = "{urn:dgpe:names:draft:codice-place-ext:schema:xsd:CommonBasicComponents-2}"
CF = PE + "ContractFolderStatus"

CCAA = {
    "ES11": "Galicia", "ES12": "Principado de Asturias", "ES13": "Cantabria",
    "ES21": "País Vasco", "ES22": "Navarra", "ES23": "La Rioja", "ES24": "Aragón",
    "ES30": "Madrid", "ES41": "Castilla y León", "ES42": "Castilla-La Mancha",
    "ES43": "Extremadura", "ES51": "Cataluña", "ES52": "C. Valenciana",
    "ES53": "Illes Balears", "ES61": "Andalucía", "ES62": "Murcia",
    "ES63": "Ceuta", "ES64": "Melilla", "ES70": "Canarias",
}

# CPV que apuntan a desarrollo web / software / IA, y palabras clave de respaldo.
CPV_TIC = ("48000000", "722", "723", "724", "725", "726", "727", "488", "302")
KW_TIC = ("desarrollo web", "página web", "pagina web", "portal web", "aplicación web",
          "aplicacion web", "software", "inteligencia artificial", "machine learning",
          "sistema de información", "sistema de informacion", "app móvil", "app movil",
          "digitalización", "digitalizacion", "chatbot", "ciberseguridad", "datos abiertos")


TIPO = {"1": "Obras", "2": "Servicios", "3": "Suministros",
        "21": "Servicios", "31": "Suministros", "40": "Concesión"}

COLS = ["expediente", "titulo", "organo_contratacion", "nif_organo", "enlace",
        "ccaa", "nuts", "cpv", "tipo_contrato", "es_tic",
        "importe_sin_iva", "importe_con_iva", "valor_estimado",
        "inicio_ejecucion", "fin_ejecucion", "garantia_tipo", "garantia_pct", "solvencia",
        "fecha_cierre", "hora_cierre", "forma_presentacion", "lugar_presentacion",
        "estado", "fecha_anuncio", "fecha_publicacion", "fecha_actualizacion", "anuncios",
        "id_placsp", "updated"]


SCHEMA = """
CREATE TABLE IF NOT EXISTS licitaciones (
  expediente TEXT PRIMARY KEY, titulo TEXT, organo_contratacion TEXT, nif_organo TEXT,
  enlace TEXT, ccaa TEXT, nuts TEXT, cpv TEXT, tipo_contrato TEXT, es_tic INTEGER,
  importe_sin_iva REAL, importe_con_iva REAL, valor_estimado REAL,
  inicio_ejecucion TEXT, fin_ejecucion TEXT, garantia_tipo TEXT, garantia_pct TEXT,
  solvencia TEXT, fecha_cierre TEXT, hora_cierre TEXT, forma_presentacion TEXT,
  lugar_presentacion TEXT, estado TEXT, fecha_anuncio TEXT, fecha_publicacion TEXT, fecha_actualizacion TEXT,
  anuncios TEXT, id_placsp TEXT, updated TEXT, first_seen TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS baremos (
  expediente TEXT, tipo TEXT, criterio TEXT, puntos REAL);
CREATE TABLE IF NOT EXISTS documentos (
  expediente TEXT, tipo TEXT, nombre TEXT, url TEXT, hash TEXT);
-- Dos vistas para que pull.py, pliego.py, informe.py y el cron usen el mismo
-- criterio. Con presupuesto base 0 el importe no es comparable y va a "revisar".
-- Desistidas y anuladas no son licitaciones: no salen en ninguna.
-- Se recrean en cada carga porque SQLite no tiene CREATE OR REPLACE VIEW.
DROP VIEW IF EXISTS oportunidades;
DROP VIEW IF EXISTS revisar;
CREATE VIEW IF NOT EXISTS oportunidades AS
SELECT * FROM licitaciones
WHERE es_tic = 1 AND importe_sin_iva > 0
  AND estado <> 'ANUL' AND anuncios NOT LIKE '%DESISTIMIENTO%'
  AND anuncios NOT LIKE '%ANUL%';
-- Desistidas y anuladas no salen en ninguna de las dos: no son licitaciones.
CREATE VIEW IF NOT EXISTS revisar AS
SELECT * FROM licitaciones
WHERE es_tic = 1
  AND (importe_sin_iva IS NULL OR importe_sin_iva <= 0)
  AND estado <> 'ANUL' AND anuncios NOT LIKE '%DESISTIMIENTO%'
  AND anuncios NOT LIKE '%ANUL%';
CREATE INDEX IF NOT EXISTS ix_cierre ON licitaciones(fecha_cierre);
CREATE INDEX IF NOT EXISTS ix_baremos ON baremos(expediente);
CREATE INDEX IF NOT EXISTS ix_documentos ON documentos(expediente);
CREATE INDEX IF NOT EXISTS ix_publicacion ON licitaciones(fecha_publicacion);
"""

# Solo sobrescribe si la versión que llega es más reciente: el cron puede
# repetirse sin duplicar ni retroceder datos. first_seen no entra en el SET.
UPSERT = f"""INSERT INTO licitaciones ({', '.join(COLS)}, first_seen, last_seen)
VALUES ({', '.join('?' * len(COLS))}, ?, ?)
ON CONFLICT(expediente) DO UPDATE SET
  {', '.join(f'{c}=excluded.{c}' for c in COLS if c != 'expediente')},
  last_seen=excluded.last_seen
WHERE excluded.updated > licitaciones.updated"""

DINERO = ("importe_sin_iva", "importe_con_iva", "valor_estimado")


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def save_db(path, rows, baremos, docs):
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    if "fecha_anuncio" not in {r[1] for r in con.execute("PRAGMA table_info(licitaciones)")}:
        con.execute("ALTER TABLE licitaciones ADD COLUMN fecha_anuncio TEXT")
    ahora = datetime.now().isoformat(timespec="seconds")

    def val(r, c):
        return num(r[c]) if c in DINERO else (int(r[c] or 0) if c == "es_tic" else r[c] or "")

    with con:
        for r in rows:
            con.execute(UPSERT, [val(r, c) for c in COLS] + [ahora, ahora])
            con.execute("DELETE FROM baremos WHERE expediente = ?", (r["expediente"],))
            con.execute("DELETE FROM documentos WHERE expediente = ?", (r["expediente"],))
        con.executemany("INSERT INTO baremos VALUES (?, ?, ?, ?)",
                        [(b["expediente"], b["tipo"], b["criterio"], num(b["puntos"]))
                         for b in baremos])
        con.executemany("INSERT INTO documentos VALUES (?, ?, ?, ?, ?)",
                        [(d["expediente"], d["tipo"], d["nombre"], d["url"],
                          d.get("hash", "")) for d in docs])
        # last_seen = "visto en esta pasada", aunque no haya cambiado nada
        con.executemany("UPDATE licitaciones SET last_seen = ? WHERE expediente = ?",
                        [(ahora, r["expediente"]) for r in rows])
    con.close()


def txt(node, path):
    if node is None:
        return ""
    el = node.find(path)
    return (el.text or "").strip() if el is not None and el.text else ""


def total_bytes(r):
    """Tamaño esperado. PLACSP responde chunked (sin Content-Length), así que
    como respaldo se usa el tamaño en hex que Apache pone en el ETag."""
    cl = r.headers.get("Content-Length", "")
    if cl.isdigit():
        return int(cl)
    etag = r.headers.get("ETag", "").strip('"')
    if "-" in etag:
        try:
            return int(etag.split("-")[0], 16)
        except ValueError:
            pass
    return 0


def page_end(url):
    """Cada snapshot diario se parte en páginas de ~500 entradas:
    ..._AAAAMMDD_HHMMSS.atom, ..._AAAAMMDD_HHMMSS_1.atom, _2, ...
    Todas comparten la marca del snapshot; la página viva no lleva fecha."""
    m = re.search(r"_(\d{8})_(\d{6})(?:_\d+)?\.atom$", url or "")
    return datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").date() if m else None


def fetch(url, dest, cache=True):
    """Descarga con progreso y reintentos. Las páginas históricas son inmutables
    y se cachean; la página viva cambia a diario y hay que volver a pedirla."""
    if cache and os.path.exists(dest) and os.path.getsize(dest) > 0:
        return
    last = None
    for attempt in range(4):
        try:
            with requests.get(url, headers={"User-Agent": UA,
                                            "Accept": "application/atom+xml,application/xml,*/*"},
                              stream=True, timeout=(15, 900)) as r:
                r.raise_for_status()
                total, got, t0, mark = total_bytes(r), 0, time.time(), 0.0
                print(f"     {total / 1e6:.1f} MB" if total else "     tamaño desconocido",
                      flush=True)
                tmp = dest + ".part"
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1 << 16):
                        f.write(chunk)
                        got += len(chunk)
                        if time.time() - mark >= 3:
                            mark = time.time()
                            pct = f"{100 * got / total:3.0f}%" if total else "  ?"
                            print(f"     {pct} {got / 1e6:5.1f} MB"
                                  f"  {got / max(time.time() - t0, 1) / 1024:4.0f} KB/s",
                                  flush=True)
                os.replace(tmp, dest)
            return
        except Exception as exc:  # servidor lento: 504 y cortes son normales
            last = exc
            print(f"  reintento {attempt + 1}/4: {exc}", file=sys.stderr)
            time.sleep(5 * (attempt + 1))
    raise last


def parse_page(path):
    root = ET.parse(path).getroot()
    entries = root.findall(A + "entry")
    nxt = None
    for link in root.findall(A + "link"):
        if link.get("rel") == "next":
            nxt = link.get("href")
    return entries, nxt


def extract(entry):
    cf = entry.find(CF)
    if cf is None:
        return None, [], []

    def q(p):
        return txt(cf, p)

    pp = cf.find(CAC + "ProcurementProject")
    amount = pp.find(CAC + "BudgetAmount") if pp is not None else None
    period = pp.find(CAC + "PlannedPeriod") if pp is not None else None
    loc = pp.find(CAC + "RealizedLocation") if pp is not None else None
    nuts = txt(loc, CBC + "CountrySubentityCode") if loc is not None else ""

    lc = cf.find(PE + "LocatedContractingParty")
    party = lc.find(CAC + "Party") if lc is not None else None
    organo = txt(party, CAC + "PartyName/" + CBC + "Name") if party is not None else ""
    nif = ""
    if party is not None:
        for pid in party.findall(CAC + "PartyIdentification"):
            if pid.find(CBC + "ID") is not None and pid.find(CBC + "ID").get("schemeName") == "NIF":
                nif = txt(pid, CBC + "ID")

    cpvs = [e.text.strip() for e in pp.findall(CAC + "RequiredCommodityClassification/"
                                               + CBC + "ItemClassificationCode")
            if e.text] if pp is not None else []

    tp = cf.find(CAC + "TenderingProcess")
    dl = tp.find(CAC + "TenderSubmissionDeadlinePeriod") if tp is not None else None
    recip = tp.find(CAC + "TenderRecipientParty") if tp is not None else None

    tt = cf.find(CAC + "TenderingTerms")
    guar = tt.find(CAC + "RequiredFinancialGuarantee") if tt is not None else None
    quals = []
    if tt is not None:
        for req in tt.findall(CAC + "TendererQualificationRequest/"
                              + CAC + "SpecificTendererRequirement"):
            d = txt(req, CBC + "Description")
            if d:
                quals.append(d)

    # Baremo: criterios de adjudicación
    baremo = []
    if tt is not None:
        for ac in tt.findall(CAC + "AwardingTerms/" + CAC + "AwardingCriteria"):
            baremo.append({
                "tipo": txt(ac, CBC + "AwardingCriteriaTypeCode"),
                "criterio": txt(ac, CBC + "Description"),
                "puntos": txt(ac, CBC + "WeightNumeric"),
            })

    # Fechas de publicación (varios anuncios válidos por expediente)
    # DOC_CN es el anuncio de licitación: solo esas entradas "se publican" ese
    # día. Adjudicaciones y cancelaciones (DOC_CAN_ADJ, DESISTIMIENTO) también
    # llevan IssueDate y sin este filtro se cuelan como licitaciones nuevas.
    notices, issue_dates, cn_dates = [], [], []
    for vn in cf.findall(PE + "ValidNoticeInfo"):
        code = txt(vn, PEB + "NoticeTypeCode")
        d = txt(vn, PE + "AdditionalPublicationStatus/"
                    + PE + "AdditionalPublicationDocumentReference/" + CBC + "IssueDate")
        if d:
            issue_dates.append(d)
            notices.append(f"{code}:{d}")
            if code.split("_")[-1] == "CN":
                cn_dates.append(d)

    # Documentos: PCAP (Legal), PPT (Technical), anexos
    docs = []
    for kind, path in (("PCAP", CAC + "LegalDocumentReference"),
                       ("PPT", CAC + "TechnicalDocumentReference"),
                       ("ANEXO", CAC + "AdditionalDocumentReference")):
        for ref in cf.findall(path):
            uri = txt(ref, CAC + "Attachment/" + CAC + "ExternalReference/" + CBC + "URI")
            if uri:
                # hash del PDF: permite no volver a leer un pliego que no ha cambiado
                docs.append({"tipo": kind, "nombre": txt(ref, CBC + "ID"), "url": uri,
                             "hash": txt(ref, CAC + "Attachment/" + CAC +
                                         "ExternalReference/" + CBC + "DocumentHash")})

    updated = txt(entry, A + "updated")
    titulo = (pp is not None and txt(pp, CBC + "Name")) or txt(entry, A + "title")

    row = {
        "id_placsp": txt(entry, A + "id").rsplit("/", 1)[-1],
        "expediente": q(CBC + "ContractFolderID"),
        "estado": q(PEB + "ContractFolderStatusCode"),
        "titulo": titulo,
        "organo_contratacion": organo,
        "nif_organo": nif,
        "enlace": (entry.find(A + "link").get("href") if entry.find(A + "link") is not None else ""),
        "ccaa": CCAA.get(nuts[:4], ""),
        "nuts": nuts,
        "cpv": " ".join(cpvs),
        "tipo_contrato": TIPO.get(txt(pp, CBC + "TypeCode") if pp is not None else "",
                                  txt(pp, CBC + "TypeCode") if pp is not None else ""),
        "importe_sin_iva": txt(amount, CBC + "TaxExclusiveAmount") if amount is not None else "",
        "importe_con_iva": txt(amount, CBC + "TotalAmount") if amount is not None else "",
        "valor_estimado": txt(amount, CBC + "EstimatedOverallContractAmount") if amount is not None else "",
        "inicio_ejecucion": txt(period, CBC + "StartDate") if period is not None else "",
        "fin_ejecucion": txt(period, CBC + "EndDate") if period is not None else "",
        "garantia_tipo": txt(guar, CBC + "GuaranteeTypeCode") if guar is not None else "",
        "garantia_pct": txt(guar, CBC + "AmountRate") if guar is not None else "",
        "solvencia": " | ".join(quals),
        "fecha_cierre": txt(dl, CBC + "EndDate") if dl is not None else "",
        "hora_cierre": txt(dl, CBC + "EndTime") if dl is not None else "",
        "forma_presentacion": txt(tp, CBC + "SubmissionMethodCode") if tp is not None else "",
        "lugar_presentacion": txt(recip, CBC + "EndpointID") if recip is not None else "",
        "fecha_anuncio": min(cn_dates) if cn_dates else "",
        "fecha_publicacion": min(issue_dates) if issue_dates else updated[:10],
        "fecha_actualizacion": max(issue_dates) if issue_dates else updated[:10],
        "anuncios": " ".join(notices),
        "updated": updated,
    }
    # marca de relevancia TIC para filtrar luego en pandas
    blob = (row["titulo"] + " " + row["cpv"]).lower()
    row["es_tic"] = int(any(k in blob for k in KW_TIC)
                        or any(row["cpv"].startswith(p) for p in CPV_TIC))

    for b in baremo:
        b["expediente"] = row["expediente"]
    for d in docs:
        d["expediente"] = row["expediente"]
    return row, baremo, docs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="fecha de publicación YYYY-MM-DD")
    ap.add_argument("--out", default="data")
    ap.add_argument("--db", default=None, help="SQLite acumulativo (por defecto <out>/placsp.db)")
    ap.add_argument("--max-pages", type=int, default=40,
                    help="tope de seguridad. El stop real es la fecha: un día ocupa "
                         "varias páginas de 500 entradas (hasta 16 en un día cargado)")
    args = ap.parse_args()

    target = date.fromisoformat(args.date)
    os.makedirs(os.path.join(args.out, "pages"), exist_ok=True)

    url, page, seen, rows, baremos, docs_all = FEED, 0, {}, [], [], []
    while url and page < args.max_pages:
        end = page_end(url)
        if end and end < target:
            print(f"     fin: la siguiente página termina el {end}", flush=True)
            break

        page += 1
        dest = os.path.join(args.out, "pages", url.rsplit("/", 1)[-1])
        print(f"[{page}] {url}\n     -> {dest}", flush=True)
        fetch(url, dest, cache=end is not None)
        entries, url = parse_page(dest)

        for e in entries:
            row, baremo, docs = extract(e)
            if row is None:
                continue
            key = row["expediente"] or row["id_placsp"]
            if key not in seen or row["updated"] > seen[key]["updated"]:
                seen[key] = row
                rows = [r for r in rows if (r["expediente"] or r["id_placsp"]) != key]
                rows.append(row)
                baremos = [b for b in baremos if b["expediente"] != key] + baremo
                docs_all = [d for d in docs_all if d["expediente"] != key] + docs
        print(f"     {len(entries)} entradas, {len(rows)} expedientes únicos", flush=True)

    picked = [r for r in rows if r["fecha_anuncio"] == target.isoformat()]
    if not picked:
        print("  aviso: ninguna entrada trae DOC_CN para esa fecha; "
              "se filtra por fecha de publicación", file=sys.stderr)
        picked = [r for r in rows if r["fecha_publicacion"] == target.isoformat()]
    picked.sort(key=lambda r: (r["es_tic"], float(r["importe_sin_iva"] or 0)), reverse=True)
    keep = {r["expediente"] for r in picked}
    baremos = [b for b in baremos if b["expediente"] in keep]
    docs_all = [d for d in docs_all if d["expediente"] in keep]

    def dump(name, data, cols):
        path = os.path.join(args.out, name)
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(data)
        print(f"{len(data):5d} filas -> {path}")

    dump("licitaciones.csv", picked, COLS)
    dump("baremos.csv", baremos, ["expediente", "tipo", "criterio", "puntos"])
    dump("documentos.csv", docs_all, ["expediente", "tipo", "nombre", "url", "hash"])

    db = args.db or os.path.join(args.out, "placsp.db")
    save_db(db, picked, baremos, docs_all)
    print(f"  BD -> {db}")

    # el recuento sale de la vista, no del CSV: así coincide con el informe
    con = sqlite3.connect(db)
    under = con.execute(
        "SELECT count(*) FROM oportunidades WHERE "
        "COALESCE(NULLIF(fecha_anuncio, ''), fecha_publicacion) = ? "
        "AND importe_sin_iva < 70000", (target.isoformat(),)).fetchone()[0]
    con.close()
    tic = [r for r in picked if r["es_tic"]]
    print(f"\nPublicadas el {target}: {len(picked)} licitaciones")
    print(f"  TIC: {len(tic)}   TIC < 70.000€ con presupuesto fiable: {under}   "
          f"sin fecha: {sum(1 for r in picked if not r['fecha_publicacion'])}")


if __name__ == "__main__":
    main()
