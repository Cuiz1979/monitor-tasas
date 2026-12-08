# Monitor tasa fija vs CER vs TAMAR (versión web)

Página que se actualiza sola cada 10 minutos durante la rueda (lunes a viernes, 10 a 19 h)
y una vez por noche. Se abre desde cualquier navegador con el link de GitHub Pages.

- **Precios:** data912.com (con demora). Si cargás las claves de la API de 1816 como Secrets, usa 1816.
- **CER, UVA, TAMAR, plazo fijo e IPC:** API pública del BCRA.
- **REM, calendario, pagos finales, márgenes TAMAR y feriados:** `instrumentos.json`.

## Cómo está armado
- `monitor.py`: baja precios y datos del BCRA, calcula y escribe `site/data.json`.
- `site/index.html`: la página. Lee `data.json` y se refresca cada 2 minutos.
- `.github/workflows/actualizar.yml`: la tarea automática que corre `monitor.py` y publica la página.
- `historia.py`: guarda el cierre de cada día en `data/historico.csv` y calcula media, desvío y z-score (`site/historico.json`). La primera vez reconstruye desde el 1/6/2026 con cierres de BYMA y el CER del BCRA.

## Tareas de mantenimiento
- **Actualizar el REM, una LECAP nueva o un feriado:** editá `instrumentos.json` desde la web de GitHub
  (ícono del lápiz, después "Commit changes"). La página se republica sola en 1 o 2 minutos.
- **Forzar una actualización:** pestaña Actions > "Actualizar monitor" > "Run workflow".

## Claves de 1816 (opcional)
Nunca las pegues en un archivo ni en un chat. En el repo: Settings > Secrets and variables > Actions >
New repository secret, y creá `MONITOR_API_URL`, `MONITOR_API_USUARIO` y `MONITOR_API_CLAVE`.

## Usarlo en tu PC sin internet
`python3 monitor.py --offline` levanta el monitor local en http://localhost:8050 con precios de referencia.

