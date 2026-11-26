# Kimün Noticias Chile

Portal personal de noticias de Chile, sin publicidad ni rastreo.

Reúne cada 2 horas las noticias de 20 medios chilenos, agrupa la misma noticia publicada por varios medios, la clasifica por sección y genera `site/index.html`.

- **Portal publicado:** GitHub Pages, actualizado cada 2 horas por `.github/workflows/update.yml` (cada ejecución espera 2 h y lanza la siguiente; un cron cada 6 h revive la cadena si se corta).
  - Forzar una actualización: pestaña **Actions → Actualizar noticias → Run workflow**, o `gh workflow run update.yml`.
- **Ver en local:** abrir `site/index.html` en el navegador (se recarga solo cada 30 min).
- **Actualizar a mano:** `python3 aggregator.py`
- **Medios:** editar `sources.json` (con `url` de un RSS, o `google_site` para medios sin RSS).
- **Programación local opcional (macOS):** `cl.news.portal.plist` → copiar a `~/Library/LaunchAgents/` y `launchctl load` ese archivo.
- Se guardan las noticias de las últimas 48 h en `data/news.json`.
