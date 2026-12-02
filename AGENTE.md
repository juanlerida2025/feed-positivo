# Cómo está armado Feed Positivo (guía para el agente)

- `config/perfil.json`: temas (con peso), lista "bloquear" y criterios. Lo lee el curador en cada corrida.
- `data/reglas.json`: reglas cortas que salen de los comentarios del dueño ("más de Roma", etc.).
- `curator/curar.py`: el curador. Corre cada 4 h en `.github/workflows/curar.yml`. Busca en YouTube (yt-dlp),
  Google News RSS y Wikipedia (efemérides), filtra con IA (Pollinations gratis, o Gemini si hay clave) y escribe
  `docs/feed.json`. Consultas base en `CONSULTAS_BASE` / `NOTICIAS_BASE`; tope de meditaciones en `balancear()`.
- `docs/`: la app (GitHub Pages). `index.html`, `style.css`, `app.js` (scroll tipo reels, ranking local por
  likes, mezcla de formatos en `patron` dentro de `armarCola()`), `sw.js` (cache: subir versión al cambiar la app).
- Feedback de la app → ntfy.sh (topic en `docs/config.json`) → lo lee el curador.
- Pedidos de cambio (pestaña "Cambios") → `docs/pedidos.json` → los resolvés vos (`.github/workflows/cambios.yml`).
- La app es para un usuario no técnico, en iPhone, en español rioplatense. Nada de emojis en la interfaz.
