# Feed Positivo

Un feed personal tipo reels, sin basura. Un curador con IA busca contenido cada 4 horas (YouTube, noticias de IA, efemérides de historia), descarta lo que no querés ver y deja lo bueno en la app.

## Cómo funciona
- **Curador** (`curator/curar.py`): corre gratis en GitHub Actions (`.github/workflows/curar.yml`). Usa GitHub Models como IA (sin clave, con el token de Actions).
- **Gustos y filtros**: `config/perfil.json` (temas y bloqueos) + `data/reglas.json` (reglas que salen de tus comentarios al curador).
- **App**: `docs/` (se publica con GitHub Pages). Se instala en el celular con "Agregar a pantalla de inicio".
- **Feedback**: likes, "no", comentarios y guardados viajan por ntfy.sh (gratis, sin cuenta) y el curador los lee en la siguiente corrida.

## Correr el curador a mano
Pestaña **Actions** → "Curar feed" → **Run workflow**.
