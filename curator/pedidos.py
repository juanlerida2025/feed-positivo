"""Junta los pedidos de cambio que mandás desde la app (botón "Cambios").

Uso:
  python curator/pedidos.py recolectar   -> trae pedidos nuevos de ntfy a docs/pedidos.json
                                            e imprime hay=true/false (para GitHub Actions)
  python curator/pedidos.py cerrar        -> marca como "error" lo que quedó en "procesando"
"""
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

RAIZ = Path(__file__).resolve().parent.parent
ARCHIVO = RAIZ / "docs" / "pedidos.json"
CONFIG = json.loads((RAIZ / "docs" / "config.json").read_text(encoding="utf-8"))


def leer():
    try:
        return json.loads(ARCHIVO.read_text(encoding="utf-8"))
    except Exception:
        return {"pedidos": []}


def escribir(d):
    ARCHIVO.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def clave_valida(clave):
    return hashlib.sha256((clave or "").strip().lower().encode()).hexdigest() == CONFIG.get("clave_cambios_sha256")


def recolectar():
    d = leer()
    conocidos = {p["fid"] for p in d["pedidos"]}
    nuevos = 0
    r = requests.get(f"https://ntfy.sh/{CONFIG['ntfy_topic']}/json?poll=1&since=all", timeout=30)
    for linea in r.text.splitlines():
        try:
            ev = json.loads(linea)
            if ev.get("event") != "message":
                continue
            m = json.loads(ev.get("message", "{}"))
        except ValueError:
            continue
        if m.get("tipo") != "cambio" or not m.get("fid") or m["fid"] in conocidos:
            continue
        conocidos.add(m["fid"])
        if not clave_valida(m.get("clave")):
            print("Pedido ignorado: clave incorrecta", file=sys.stderr)
            continue
        d["pedidos"].append({"fid": m["fid"], "ts": m.get("ts"), "texto": (m.get("texto") or "")[:4000],
                             "estado": "pendiente", "respuesta": ""})
        nuevos += 1
    escribir(d)
    pendientes = [p for p in d["pedidos"] if p["estado"] in ("pendiente", "procesando")]
    print(f"Pedidos nuevos: {nuevos}, pendientes: {len(pendientes)}", file=sys.stderr)
    hay = bool(pendientes) and bool(os.environ.get("TIENE_AGENTE"))
    if pendientes and not hay:
        for p in pendientes:
            p["respuesta"] = "En cola: el agente lo toma en su próxima pasada (una vez por día, a las 19:47)."
        escribir(d)
    for p in pendientes:
        if hay:
            p["estado"] = "procesando"
    escribir(d)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"hay={'true' if hay else 'false'}\n")


def cerrar():
    d = leer()
    for p in d["pedidos"]:
        if p["estado"] == "procesando":
            p["estado"] = "error"
            p["respuesta"] = p.get("respuesta") or "No pude terminar este pedido. Probá escribirlo de nuevo con más detalle."
        p.setdefault("hecho", datetime.now(timezone.utc).isoformat())
    d["pedidos"] = d["pedidos"][-100:]
    escribir(d)


if __name__ == "__main__":
    {"recolectar": recolectar, "cerrar": cerrar}[sys.argv[1]]()
