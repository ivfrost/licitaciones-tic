# Licitaciones TIC de la Plataforma de Contratación del Sector Público

Descarga las licitaciones publicadas un día en `contrataciondelestado.es`, se queda
con las de desarrollo web, software e inteligencia artificial por debajo de
70.000 €, y genera un informe con los datos que solo están en los pliegos.

Sustituye la revisión manual de la publicación diaria por un fichero que se puede
filtrar y comparar.

Ejemplo de salida: [`informe_2026-11-24.md`](informe_2026-11-24.md), con 5 licitaciones, cada
una con datos básicos, objeto y trabajos, importes y plazos, baremo con la fórmula
del precio y el criterio de baja temeraria, y fecha y lugar de presentación.

![Una licitación del informe](output.png)

## Cómo funciona

| paso | fichero | qué hace |
|---|---|---|
| 1 | `pull.py` | descarga el feed del día, lo normaliza y lo guarda en SQLite |
| 2 | `pliego.py` | descarga los PCAP/PPT y deja un extracto de las páginas relevantes en `fichas/` |
| 3 | Hermes | lee las fichas y devuelve JSON con cada campo y la cita literal de donde sale |
| 4 | `informe.py` | genera el markdown a partir de SQLite y del JSON de extracción |

## Instalación

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

El PDF se lee con PyMuPDF, incluido en `requirements.txt`.

## Uso

```bash
.venv/bin/python pull.py    --date 2026-11-24
.venv/bin/python pliego.py  --date 2026-11-24
.venv/bin/python informe.py --date 2026-11-24
```

El paso 3 lo ejecuta el agente. Para los pasos 1 y 2 de una sola vez:

```bash
PROYECTO=$PWD ./prep.sh 2026-11-24
```

## Puesta en marcha del agente

`prep.sh` es el script que el agente ejecuta antes de razonar: descarga el día,
prepara las fichas y escribe por pantalla el contexto que recibe el modelo.

1. Copia el script donde Hermes busca los suyos:

   ```bash
   cp prep.sh ~/.hermes/scripts/licitaciones_prep.sh
   ```

2. Crea el job. El prompt es la sección **Prompt** de
   [`hermes_prompt.md`](hermes_prompt.md), copiada tal cual:

   ```bash
   hermes cron create "10 21 * * *" "<prompt>" \
     --name licitaciones \
     --script licitaciones_prep.sh \
     --workdir "$PWD" \
     --timezone Europe/Madrid \
     --deliver local
   ```

3. Comprueba que está programado:

   ```bash
   hermes cron list
   ```

Si el proyecto no está en `~/licitaciones`, exporta `PROYECTO` con su ruta antes
de crear el job.

## Reglas de filtrado

Son la parte del proyecto que más afecta al resultado:

- **Solo anuncios de licitación.** Las adjudicaciones, cancelaciones y desistimientos
  también traen fecha de publicación. Sin filtrar por tipo de anuncio (`DOC_CN`), el
  24/11/2026 salían 701 registros en lugar de 389.
- **Presupuesto base publicado y mayor que cero.** Cuando el órgano deja el importe a
  cero, el dato no es comparable con un umbral. Esos registros van a una lista aparte
  y no a la principal.
- **Desistidas y anuladas fuera.** No son licitaciones vivas.

Las tres reglas viven en las vistas `oportunidades` y `revisar` de SQLite, para que
`pull.py`, `pliego.py`, `informe.py` y el cron usen el mismo criterio.

## Automatización diaria

Un job de Hermes Gateway, todos los días a las 21:10 (Europe/Madrid):

```bash
hermes cron list
```

La hora es 21:10 porque el feed se reconstruye hacia las 20:02 y antes no hay datos
del día. El job lanza un script que ejecuta los pasos 1 y 2, y su
salida se inyecta como contexto del agente.

## Limitaciones

- Los importes se muestran sin IVA. Cuando el órgano publica 0 o un importe
  incoherente, se indica en el informe en lugar de corregirlo.
- En PDF escaneados solo se procesan las cinco primeras páginas.
- La marca «TIC» se calcula por CPV y palabras clave: es una heurística, no una
  clasificación oficial.
- Los datos de importe, fechas y órgano vienen del feed y no se corrigen aunque el
  pliego diga otra cosa; las discrepancias se anotan en `avisos`.
