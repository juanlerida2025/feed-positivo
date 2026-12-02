"""Curador del Feed Positivo.

Corre en GitHub Actions cada pocas horas:
1. Lee tu feedback (likes, dislikes, comentarios, guardados) desde el canal ntfy.
2. Actualiza reglas y canales según ese feedback.
3. Busca contenido nuevo (YouTube, noticias, Wikipedia).
4. Lo filtra con IA (GitHub Models, gratis con el token de Actions).
5. Escribe docs/feed.json, que es lo que lee la app.
"""
import json
import os
import random
import re
import sys
import time
import hashlib
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote_plus

import feedparser
import requests

RAIZ = Path(__file__).resolve().parent.parent
CONFIG = RAIZ / "config"
DATA = RAIZ / "data"
DOCS = RAIZ / "docs"

GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
MAX_LLM_CALLS = int(os.environ.get("MAX_LLM_CALLS", "30"))
# Proveedores de IA en orden de preferencia: Gemini (si hay clave) y Pollinations (gratis, sin clave)
PROVEEDORES = ([{"nombre": "gemini", "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
                 "modelo": os.environ.get("GEMINI_MODEL", "gemini-flash-latest"), "clave": GEMINI_KEY, "pausa": 4}]
               if GEMINI_KEY else []) + [
    {"nombre": "pollinations", "url": "https://text.pollinations.ai/openai", "modelo": "openai", "clave": "", "pausa": 47},
]
UA = {"User-Agent": "Mozilla/5.0 (feed-positivo personal curator)"}
AHORA = datetime.now(timezone.utc)

llm_calls = 0


def log(*a):
    print(*a, flush=True)


def leer(path, defecto):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return defecto


def escribir(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- IA

def extraer_json(texto):
    texto = re.sub(r"^```(json)?|```$", "", (texto or "").strip()).strip()
    i = texto.find("{")
    if i < 0:
        raise ValueError("sin JSON")
    return json.JSONDecoder().raw_decode(texto[i:])[0]


_ultima = {}


def llm(sistema, usuario, temperatura=0.2):
    """Llama a la IA y devuelve un dict (respuesta JSON). Prueba cada proveedor en orden."""
    global llm_calls
    ultimo_error = None
    for prov in PROVEEDORES:
        for intento in range(3):
            if llm_calls >= MAX_LLM_CALLS:
                raise RuntimeError("Límite de llamadas a la IA en esta corrida")
            espera = prov["pausa"] - (time.time() - _ultima.get(prov["nombre"], 0))
            if espera > 0:
                time.sleep(espera)
            llm_calls += 1
            _ultima[prov["nombre"]] = time.time()
            headers = {"Content-Type": "application/json"}
            if prov["clave"]:
                headers["Authorization"] = f"Bearer {prov['clave']}"
            cuerpo = {"model": prov["modelo"], "messages": [
                {"role": "system", "content": sistema + " Respondé únicamente con un objeto JSON válido, sin texto extra."},
                {"role": "user", "content": usuario}]}
            if prov["nombre"] == "gemini":
                cuerpo.update({"temperature": temperatura, "response_format": {"type": "json_object"}})
            try:
                r = requests.post(prov["url"], headers=headers, json=cuerpo, timeout=180)
                if r.status_code in (402, 429) and "FREE_LIMIT" in r.text or r.status_code == 429:
                    ultimo_error = f"429 {r.text[:200]}"
                    log(f"  IA {prov['nombre']}: límite de uso, espero")
                    time.sleep(prov["pausa"])
                    continue
                if r.status_code >= 400:
                    ultimo_error = f"{r.status_code} {r.text[:300]}"
                    log(f"  IA {prov['nombre']} error: {ultimo_error}")
                    if r.status_code in (401, 403):
                        break
                    time.sleep(10)
                    continue
                return extraer_json(r.json()["choices"][0]["message"]["content"])
            except (requests.RequestException, ValueError, KeyError, TypeError) as e:
                ultimo_error = str(e)[:300]
                log(f"  IA {prov['nombre']} fallo: {ultimo_error}")
                time.sleep(8)
    raise RuntimeError(f"IA no disponible: {ultimo_error}")


# ---------------------------------------------------------------- feedback

def leer_feedback(topic):
    """Trae los mensajes del canal ntfy (guarda 12 h) y los acumula en data/feedback.jsonl."""
    archivo = DATA / "feedback.jsonl"
    previos = []
    if archivo.exists():
        for linea in archivo.read_text(encoding="utf-8").splitlines():
            try:
                previos.append(json.loads(linea))
            except ValueError:
                pass
    vistos = {f.get("fid") for f in previos}
    nuevos = []
    if topic:
        try:
            r = requests.get(f"https://ntfy.sh/{topic}/json?poll=1&since=all", timeout=30, headers=UA)
            for linea in r.text.splitlines():
                try:
                    ev = json.loads(linea)
                    if ev.get("event") != "message":
                        continue
                    msg = json.loads(ev.get("message", "{}"))
                except ValueError:
                    continue
                if msg.get("tipo") == "cambio":
                    continue  # los pedidos de cambio los procesa el agente (pedidos.py)
                fid = msg.get("fid") or ev.get("id")
                if fid in vistos:
                    continue
                msg["fid"] = fid
                vistos.add(fid)
                nuevos.append(msg)
        except requests.RequestException as e:
            log("No pude leer feedback:", e)
    if nuevos:
        with archivo.open("a", encoding="utf-8") as f:
            for m in nuevos:
                f.write(json.dumps(m, ensure_ascii=False) + "\n")
    log(f"Feedback: {len(nuevos)} nuevos, {len(previos)} previos")
    return previos + nuevos, nuevos


def aplicar_feedback(todos, nuevos, perfil):
    canales = leer(DATA / "canales.json", {})
    reglas = leer(DATA / "reglas.json", {"reglas": []})
    guardados = leer(DATA / "guardados.json", [])
    gids = {g.get("fid") for g in guardados}

    for m in nuevos:
        item = m.get("item") or {}
        cid = item.get("canal_id")
        if cid and m.get("tipo") in ("like", "dislike"):
            c = canales.setdefault(cid, {"nombre": item.get("canal", ""), "likes": 0, "dislikes": 0})
            c["likes" if m["tipo"] == "like" else "dislikes"] += 1
            c["bloqueado"] = c["dislikes"] >= 2 and c["dislikes"] > c["likes"]
            c["seguido"] = c["likes"] >= 1 and not c["bloqueado"]
        if m.get("tipo") == "guardar" and m.get("fid") not in gids:
            guardados.append({"fid": m.get("fid"), "ts": m.get("ts"), "nota": m.get("texto", ""), **item})

    comentarios = [m for m in nuevos if m.get("tipo") == "comentario" and (m.get("texto") or "").strip()]
    if comentarios:
        try:
            r = llm(
                "Sos el curador de un feed personal. Convertís los comentarios del dueño en reglas cortas y concretas "
                "para filtrar y priorizar contenido. Respondé solo JSON: {\"reglas\": [\"...\"]}. Máximo 40 reglas, "
                "fusioná duplicadas, la más nueva gana si contradice a una vieja. Escribí en español.",
                json.dumps({
                    "reglas_actuales": reglas.get("reglas", []),
                    "comentarios_nuevos": [
                        {"texto": c["texto"], "sobre": (c.get("item") or {}).get("titulo")} for c in comentarios
                    ],
                }, ensure_ascii=False),
            )
            if isinstance(r.get("reglas"), list):
                reglas["reglas"] = [str(x) for x in r["reglas"]][:40]
                log("Reglas actualizadas:", reglas["reglas"])
        except Exception as e:
            log("No pude procesar comentarios (se reintentan después):", e)
            pend = leer(DATA / "comentarios_pendientes.json", [])
            pend.extend(comentarios)
            escribir(DATA / "comentarios_pendientes.json", pend)

    escribir(DATA / "canales.json", canales)
    escribir(DATA / "reglas.json", reglas)
    escribir(DATA / "guardados.json", guardados)

    likes = [(m.get("item") or {}).get("titulo") for m in todos if m.get("tipo") == "like"][-25:]
    dislikes = [(m.get("item") or {}).get("titulo") for m in todos if m.get("tipo") == "dislike"][-25:]
    return canales, reglas, guardados, [x for x in likes if x], [x for x in dislikes if x]


def reintentar_pendientes():
    pend = leer(DATA / "comentarios_pendientes.json", [])
    if pend:
        escribir(DATA / "comentarios_pendientes.json", [])
    return pend


# ---------------------------------------------------------------- fuentes

CONSULTAS_BASE = {
    "ia": ["novedades inteligencia artificial esta semana", "AI news this week explained", "agentes de IA tutorial",
           "Claude AI new features", "automatizar negocio con IA", "AI tools for business"],
    "historia": ["documental historia antigua", "history documentary ancient Rome", "historia del imperio romano",
                 "the fall of empires documentary", "curiosidades de la historia", "medieval history explained"],
    "negocios": ["estrategia de marketing digital", "cómo vender por instagram", "business case study how they grew",
                 "lecciones de emprendimiento", "Alex Hormozi sales", "marketing psychology"],
    "ciencia": ["divulgación científica universo", "psicología de los hábitos", "stoicism explained",
                "how the brain works", "filosofía estoica", "kurzgesagt"],
    "entretenimiento": ["ingeniería increíble", "naturaleza documental", "amazing engineering", "wildlife short",
                        "lugares increíbles del mundo"],
    "meditacion": ["meditación guiada 10 minutos", "guided meditation 10 minutes"],
    "shorts": ["historia curiosa #shorts", "AI tip #shorts", "dato científico #shorts", "history facts #shorts",
               "marketing tip #shorts", "amazing nature #shorts", "psychology fact #shorts"],
}

NOTICIAS_BASE = [
    ("inteligencia artificial lanzamiento", "es"), ("OpenAI OR Anthropic OR Google Gemini new model", "en"),
    ("herramientas de IA para negocios", "es"), ("AI agents startup launch", "en"),
    ("descubrimiento científico", "es"), ("arqueología descubrimiento", "es"),
]


def generar_consultas(perfil, reglas, likes):
    base = []
    for tema, qs in CONSULTAS_BASE.items():
        n = 1 if tema == "meditacion" else 3 if tema == "shorts" else 2
        base += [(q, "" if tema == "shorts" else tema) for q in random.sample(qs, min(n, len(qs)))]
    try:
        r = llm(
            "Generás búsquedas para YouTube y Google News para un feed personal positivo. Respondé solo JSON: "
            "{\"youtube\": [{\"q\": \"...\", \"tema\": \"id_tema\"}], \"noticias\": [{\"q\": \"...\", \"idioma\": \"es|en\"}]}. "
            "Dá 14 búsquedas de YouTube variadas (mitad español, mitad inglés; incluí solo 1 de meditación guiada y 5 que "
            "terminen en #shorts) y 5 de noticias, enfocadas en novedades positivas o útiles (IA, ciencia, negocios). "
            "Variá subtemas para que el feed no se repita.",
            json.dumps({"temas": perfil["temas"], "reglas_del_dueño": reglas.get("reglas", []),
                        "le_gustaron": likes[-15:], "semilla": random.randint(1, 10_000)}, ensure_ascii=False),
            temperatura=0.9,
        )
        yt = [(c["q"], c.get("tema", "")) for c in r.get("youtube", []) if c.get("q")]
        nt = [(c["q"], c.get("idioma", "es")) for c in r.get("noticias", []) if c.get("q")]
        log(f"Consultas IA: {len(yt)} YouTube, {len(nt)} noticias")
        return yt + random.sample(base, 6), nt + random.sample(NOTICIAS_BASE, 2)
    except Exception as e:
        log("Consultas por defecto:", e)
        return base, NOTICIAS_BASE


def tipo_por_duracion(d, url=""):
    if "/shorts/" in (url or ""):
        return "short"
    if d is None:
        return "video"
    if d <= 90:
        return "short"
    if d >= 20 * 60:
        return "largo"
    return "video"


def buscar_youtube(consultas, por_consulta=8):
    try:
        import yt_dlp
    except ImportError:
        log("yt-dlp no instalado")
        return []
    items = []
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True, "ignoreerrors": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        for q, tema in consultas:
            try:
                info = ydl.extract_info(f"ytsearch{por_consulta}:{q}", download=False) or {}
            except Exception as e:
                log("  yt error", q, e)
                continue
            n = 0
            for e in info.get("entries") or []:
                if not e or not e.get("id") or len(e["id"]) != 11:
                    continue
                d = e.get("duration")
                if d and d > 3 * 3600:
                    continue  # transmisiones eternas
                if e.get("live_status") in ("is_live", "is_upcoming"):
                    continue
                url = e.get("url") or f"https://www.youtube.com/watch?v={e['id']}"
                items.append({
                    "id": f"yt:{e['id']}", "fuente": "youtube", "yt": e["id"],
                    "tipo": tipo_por_duracion(d, url), "duracion": d,
                    "titulo": e.get("title") or "", "canal": e.get("channel") or e.get("uploader") or "",
                    "canal_id": e.get("channel_id") or "", "vistas": e.get("view_count"),
                    "descripcion": (e.get("description") or "")[:300],
                    "url": f"https://www.youtube.com/watch?v={e['id']}",
                    "imagen": f"https://i.ytimg.com/vi/{e['id']}/hqdefault.jpg",
                    "tema_sugerido": tema,
                })
                n += 1
            log(f"  YouTube '{q}': {n}")
            time.sleep(1)
    return items


def es_short(vid):
    try:
        r = requests.head(f"https://www.youtube.com/shorts/{vid}", allow_redirects=False, timeout=10, headers=UA)
        return r.status_code == 200
    except requests.RequestException:
        return False


def canales_seguidos(canales, max_por_canal=4):
    items = []
    for cid, c in canales.items():
        if not c.get("seguido") or c.get("bloqueado"):
            continue
        f = feedparser.parse(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}", agent=UA["User-Agent"])
        for e in f.entries[:max_por_canal]:
            vid = e.get("yt_videoid")
            if not vid:
                continue
            items.append({
                "id": f"yt:{vid}", "fuente": "youtube", "yt": vid, "tipo": "short" if es_short(vid) else "video",
                "duracion": None, "titulo": e.get("title", ""), "canal": c.get("nombre") or e.get("author", ""),
                "canal_id": cid, "descripcion": (e.get("summary") or "")[:300],
                "url": f"https://www.youtube.com/watch?v={vid}", "imagen": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                "fecha": e.get("published"),
            })
    log(f"Canales seguidos: {len(items)} videos")
    return items


def buscar_noticias(consultas, por_consulta=6):
    items = []
    for q, idioma in consultas:
        if idioma == "en":
            url = f"https://news.google.com/rss/search?q={quote_plus(q + ' when:7d')}&hl=en-US&gl=US&ceid=US:en"
        else:
            url = f"https://news.google.com/rss/search?q={quote_plus(q + ' when:7d')}&hl=es-419&gl=AR&ceid=AR:es-419"
        f = feedparser.parse(url, agent=UA["User-Agent"])
        for e in f.entries[:por_consulta]:
            titulo = re.sub(r"\s+-\s+[^-]+$", "", e.get("title", ""))
            fuente = (e.get("source") or {}).get("title", "")
            items.append({
                "id": "nt:" + hashlib.sha1(titulo.lower().encode()).hexdigest()[:16], "fuente": "noticias",
                "tipo": "nota", "titulo": titulo, "canal": fuente, "canal_id": "medio:" + fuente,
                "url": e.get("link"), "fecha": e.get("published"),
                "descripcion": re.sub("<[^>]+>", " ", e.get("summary", ""))[:300],
            })
        log(f"  Noticias '{q}': {min(len(f.entries), por_consulta)}")
    return items


def efemerides():
    hoy = AHORA
    url = f"https://api.wikimedia.org/feed/v1/wikipedia/es/onthisday/selected/{hoy.month:02d}/{hoy.day:02d}"
    try:
        data = requests.get(url, timeout=20, headers=UA).json()
    except Exception as e:
        log("Efemérides:", e)
        return []
    items = []
    for ev in (data.get("selected") or [])[:12]:
        pag = (ev.get("pages") or [{}])[0]
        texto = ev.get("text", "")
        items.append({
            "id": "wk:" + hashlib.sha1(f"{hoy:%m%d}{texto}".encode()).hexdigest()[:16], "fuente": "wikipedia",
            "tipo": "historia", "titulo": f"Un día como hoy, {ev.get('year')}: {texto}",
            "canal": "Wikipedia", "canal_id": "wikipedia",
            "descripcion": (pag.get("extract") or "")[:400],
            "imagen": (pag.get("thumbnail") or {}).get("source"),
            "url": ((pag.get("content_urls") or {}).get("mobile") or {}).get("page"),
            "fecha": hoy.isoformat(),
        })
    log(f"Efemérides: {len(items)}")
    return items


# ---------------------------------------------------------------- filtro

def filtrar(candidatos, perfil, reglas, likes, dislikes, lote=15):
    sistema = (
        "Sos el curador estricto de un feed personal positivo. Recibís candidatos (título, canal, descripción) y "
        "decidís cuáles entran. Ante la duda, rechazá: es preferible perder algo bueno que dejar pasar basura. "
        "Rechazá todo lo que caiga en la lista 'bloquear' del perfil o contradiga las reglas del dueño. "
        "Aprobá solo lo que enseña algo valioso, inspira o entretiene con calidad sobre los temas del perfil. "
        "Para cada candidato aprobado escribí un título en español (traducí si está en inglés, sin clickbait) y un "
        "resumen de 1 o 2 oraciones en español rioplatense neutro que diga qué vas a aprender o ver. "
        "Respondé solo JSON: {\"items\": [{\"id\": \"...\", \"ok\": true|false, \"score\": 1-10, \"tema\": "
        "\"id_de_tema\", \"titulo_es\": \"...\", \"resumen_es\": \"...\", \"idioma\": \"es|en\"}]} con TODOS los ids."
    )
    contexto = {"perfil": perfil, "reglas_del_dueño": reglas.get("reglas", []),
                "ejemplos_que_le_gustaron": likes, "ejemplos_que_NO_le_gustaron": dislikes}
    aprobados, evaluados, fallos = [], set(), 0
    for i in range(0, len(candidatos), lote):
        grupo = candidatos[i:i + lote]
        payload = [{"id": c["id"], "titulo": c["titulo"], "canal": c.get("canal"), "tipo": c["tipo"],
                    "descripcion": c.get("descripcion", "")[:250]} for c in grupo]
        try:
            r = llm(sistema, json.dumps({**contexto, "candidatos": payload}, ensure_ascii=False))
            fallos = 0
        except Exception as e:
            fallos += 1
            log("Lote salteado:", e)
            if fallos >= 2 or "Límite" in str(e):
                break
            continue
        por_id = {c["id"]: c for c in grupo}
        for v in r.get("items", []):
            c = por_id.get(v.get("id"))
            if not c:
                continue
            evaluados.add(c["id"])
            try:
                score = float(v.get("score") or 0)
            except (TypeError, ValueError):
                score = 0
            if v.get("ok") and score >= 6:
                c.update({"titulo_es": v.get("titulo_es") or c["titulo"], "resumen_es": v.get("resumen_es", ""),
                          "tema": v.get("tema") or c.get("tema_sugerido") or "", "score": score,
                          "idioma": v.get("idioma", "")})
                aprobados.append(c)
        log(f"  Lote {i // lote + 1}: {len([x for x in grupo if x['id'] in evaluados])} evaluados, "
            f"{len(aprobados)} aprobados acumulados")
    return aprobados, evaluados


def enriquecer(items):
    """Para los videos aprobados: nombre del canal (oEmbed) y si es un short vertical."""
    for it in items:
        if it.get("fuente") != "youtube":
            continue
        if not it.get("canal") or not it.get("canal_id"):
            try:
                o = requests.get("https://www.youtube.com/oembed", params={"url": it["url"], "format": "json"},
                                 timeout=10, headers=UA).json()
                it["canal"] = it.get("canal") or o.get("author_name", "")
                it["canal_id"] = it.get("canal_id") or o.get("author_url", "")
            except Exception:
                pass
        d = it.get("duracion")
        if it["tipo"] != "short" and (d is None or d <= 180) and es_short(it["yt"]):
            it["tipo"] = "short"


def balancear(aprobados, max_meditaciones=3):
    salida, med = [], 0
    for a in sorted(aprobados, key=lambda x: -x.get("score", 0)):
        if a.get("tema") == "meditacion":
            med += 1
            if med > max_meditaciones:
                continue
        salida.append(a)
    return salida


# ---------------------------------------------------------------- main

def main():
    perfil = leer(CONFIG / "perfil.json", {})
    app_cfg = leer(DOCS / "config.json", {})
    feed = leer(DOCS / "feed.json", {"items": []})
    evaluados_prev = set(leer(DATA / "evaluados.json", []))

    todos, nuevos = leer_feedback(app_cfg.get("ntfy_topic"))
    nuevos = reintentar_pendientes() + nuevos
    canales, reglas, guardados, likes, dislikes = aplicar_feedback(todos, nuevos, perfil)

    bloqueados = {cid for cid, c in canales.items() if c.get("bloqueado")}
    no_quiero = {(m.get("item") or {}).get("id") for m in todos if m.get("tipo") == "dislike"}

    consultas_yt, consultas_nt = generar_consultas(perfil, reglas, likes)
    candidatos = buscar_youtube(consultas_yt) + canales_seguidos(canales) + buscar_noticias(consultas_nt) + efemerides()

    en_feed = {it["id"] for it in feed.get("items", [])}
    vistos, unicos = set(), []
    for c in candidatos:
        if c["id"] in vistos or c["id"] in en_feed or c["id"] in evaluados_prev:
            continue
        if c.get("canal_id") in bloqueados or c["id"] in no_quiero:
            continue
        vistos.add(c["id"])
        unicos.append(c)
    random.shuffle(unicos)
    log(f"Candidatos nuevos para evaluar: {len(unicos)}")

    aprobados, evaluados = filtrar(unicos, perfil, reglas, likes, dislikes)
    aprobados = balancear(aprobados)
    enriquecer(aprobados)
    for a in aprobados:
        a["agregado"] = AHORA.isoformat()
        a.pop("tema_sugerido", None)
        a.pop("descripcion", None)

    # Mezcla y limpieza del pool
    items = [it for it in feed.get("items", []) if it.get("canal_id") not in bloqueados and it["id"] not in no_quiero]
    enriquecer([it for it in items if it.get("fuente") == "youtube" and not it.get("canal_id")])
    items = aprobados + items
    limite_nota = (AHORA - timedelta(days=10)).isoformat()
    limite_otro = (AHORA - timedelta(days=150)).isoformat()
    items = [it for it in items if (it.get("agregado") or "") >= (limite_nota if it["tipo"] == "nota" else limite_otro)]
    items = items[:3000]

    escribir(DATA / "evaluados.json", list(evaluados_prev | evaluados)[-30000:])
    escribir(DOCS / "feed.json", {
        "generado": AHORA.isoformat(),
        "feedback_recibido": [m.get("fid") for m in todos][-500:],
        "guardados": guardados[-300:],
        "reglas": reglas.get("reglas", []),
        "items": items,
    })
    log(f"Listo: +{len(aprobados)} nuevos, {len(items)} en el feed, {llm_calls} llamadas a la IA")


if __name__ == "__main__":
    sys.exit(main())
