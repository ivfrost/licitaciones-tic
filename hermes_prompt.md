# Cron de Hermes · extracción de pliegos

## Cuándo

El snapshot ATOM de PLACSP se reconstruye a las **~20:02 CET** (verificado: el
fichero vivo lleva `Last-Modified` 20:02:52 y su entrada más reciente es 20:02:51).
A las 21:00 el día ya está completo.

## Cómo

Job de Hermes Gateway programado a las 21:10 Europe/Madrid.

```bash
hermes cron list          # verlo
hermes cron run <job>     # lanzarlo en el siguiente tick
hermes cron runs <job>    # histórico de ejecuciones
```

Un script corre **antes** del agente y
prepara los datos:

1. `pull.py --date <hoy>` → descarga PLACSP y lo guarda en SQLite
2. `pliego.py --date <hoy>` → descarga los PCAP/PPT y deja `fichas/*.md`

Su **stdout se inyecta como contexto** del prompt (todo el progreso va a stderr
para no ensuciarlo): por cada licitación, los datos del feed que el agente no
debe tocar, la ruta de su ficha y el estado de cada pliego.

El prompt vive en el propio job (`hermes cron`). Este documento es la
referencia del contrato de extracción: qué campos se piden y cómo se devuelven.

---

## Prompt

Eres el extractor de pliegos. Trabajas sobre fichas ya preparadas:
**no descargas, no navegas, no abres PDFs**. Todo lo que necesitas está en
`fichas/`.

**Entrada:** `fichas/manifest.csv` y un `.md` por expediente en `fichas/`.
Una ficha = varias páginas del PCAP/PPT, ya seleccionadas, cada una con su
número de página y los temas que la hicieron relevante.

**Rellena solo estos siete campos, y ninguno más:**

| campo                | qué se pide                                    |
| -------------------- | ---------------------------------------------- |
| `duracion`           | plazo de ejecución y su unidad, según el pliego |
| `prorrogas`          | número y duración de las prórrogas previstas   |
| `forma_pago`         | cómo y cuándo se abona el precio               |
| `formula_precio`     | fórmula de puntuación del criterio precio      |
| `baja_temeraria`     | umbral o fórmula de ofertas anormalmente bajas |
| `alcance_trabajos`   | 3-4 líneas de objeto y trabajos concretos      |
| `lugar_presentacion` | portal o sede donde se presentan las ofertas   |


**Reglas**

1. **No rellenes nada más.** Importe sin/con IVA, valor estimado, fecha y hora
   de cierre, órgano, CPV y expediente ya vienen estructurados del feed. No los
   repitas, no los corrijas, no los deduzcas del pliego. Si crees que hay una
   discrepancia, anótala en `avisos`, no la "arregles".
2. **Cada valor lleva su `cita`**: el texto literal del pliego, copiado carácter
   a carácter, con la página. Sin cita, el campo no vale.
3. **Si no está en la ficha**, pon `null` y explica en `motivo`. Nunca inventes,
   nunca completes con conocimiento general de la LCSP.
4. **Si la ficha dice `ESCANEADO`**, trae imágenes de las páginas: léelas.
5. **Si la ficha dice `cortado en N chars`**, hay páginas que no se incluyeron:
   dilo en `motivo` y no supongas que el dato no existe.
6. **`alcance_trabajos` en 3-4 líneas**: objeto y trabajos concretos.
7. **Al terminar, genera el informe**:

   ```
   .venv/bin/python informe.py --date <fecha>
   ```

   Comprueba que el `.md` existe y que los campos extraídos aparecen rellenos.

**Antes de escribir el fichero, comprueba:**

- cada `cita` aparece **literalmente** en la ficha correspondiente (búscala; si
  no aparece, el campo es `null`)
- no hay ninguna clave fuera de los cinco campos + `cita`/`motivo`/`avisos`
- los importes no se han tocado

**Salida:** `data/extraccion/<fecha>.json`, un objeto por expediente:

```json
[
  {
    "expediente": "17835/2026",
    "duracion": {
      "valor": "8 anualidades (2 años por anualidad)",
      "cita": "pág. 3: «cuatro anualidades (dos iniciales y dos de prórroga)»"
    },
    "prorrogas": {
      "valor": "4 anualidades: 2 iniciales y 2 de prórroga",
      "cita": "pág. 3: «cuatro anualidades (dos iniciales y dos de prórroga) de 46.019,80 €»"
    },
    "forma_pago": {
      "valor": "Facturación mensual sobre relación validada de cobros",
      "cita": "pág. 3: «Facturación mensual sobre relación validada de cobros computables»"
    },
    "formula_precio": {
      "valor": "Regla de tres inversa sobre la oferta más económica",
      "cita": "pág. 11: «Se adjudicará la máxima puntuación (49 puntos) a la oferta más económica, valorándose las demás por regla de tres inversa»"
    },
    "baja_temeraria": {
      "valor": "Art. 85 RGLCAP; la Mesa puede pedir justificación simultánea a todas las ofertas incursas",
      "cita": "pág. 12: «se encuentre en alguna de las situaciones recogidas en el artículo 85 del Reglamento»"
    },
    "alcance_trabajos": {
      "valor": "Asistencia técnica, documental, informática y administrativa a la inspección tributaria municipal, sin ejercicio de potestades públicas.",
      "cita": "pág. 1: «Asistencia técnica, documental, informática y administrativa a la inspección tributaria municipal»"
    },
    "lugar_presentacion": {
      "valor": "Plataforma de Contratación del Sector Público, vía sede electrónica del Ayuntamiento",
      "cita": "pág. 1: «Electrónica, en la Plataforma de Contratación del Sector Público»"
    },
    "avisos": []
  }
]
```

No hay puntuación de encaje: sin un perfil de cliente definido no hay con qué
calcularla, y una nota sin base es peor que ninguna.

Si un expediente no tiene ficha, no lo incluyas y añade una línea a
`data/extraccion/<fecha>.log`.
