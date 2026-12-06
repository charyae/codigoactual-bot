"""Olfato viral de Código Actual TV: qué noticias internacionales dan de qué hablar.

Código Actual publica noticias internacionales para público hispanohablante (Latinoamérica, EE. UU. y
España) en Facebook, Instagram y TikTok. Todo va a las tres redes (un solo carril).

Los ejemplos salen de lo que de verdad funcionó y fracasó en la página (estado/estadisticas.json, que se
actualiza solo cada lunes). Mientras no haya datos suficientes, se usan como guía los videos que más
seguidores le dieron a una página hermana con público internacional (Coordenada 18, análisis del 6/12/2026).
"""
import datetime as dt
import html
import json
import os
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

import requests

AQUI = os.path.dirname(os.path.abspath(__file__))
ESTADISTICAS = os.path.join(AQUI, "estado", "estadisticas.json")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

OLFATO = """Olfato viral (lo más importante al escoger):
Escoge lo que la gente va a comentar, compartir y discutir, no lo que "es importante" para un gobierno.
Da de qué hablar:
- Video impactante: hay un video del hecho (captado por cámaras, grabado por testigos, operativos,
  enfrentamientos, ataques, rescates).
- Seguridad y operativos en tiempo real: pandillas, carteles, capturas, cárceles (Bukele, El Salvador y Haití
  le funcionan muchísimo al público internacional en español).
- Guerras y conflictos cuando hay un giro fuerte: un ataque, una amenaza, un líder que dice algo duro.
- Desastres y emergencias: temblores, huracanes, volcanes, inundaciones, y lo que afecta a mucha gente a la vez
  (cancelaciones de vuelos, apagones, cierres de fronteras, cambios de visas y deportaciones).
- EE. UU. y migración: lo que les cambia la vida a los latinos (deportaciones, ICE, visas, remesas).
- Polémica y choque: un presidente o una figura pública dice o hace algo que divide opiniones.
- Drama humano: una persona común en una situación fuerte (un rescate, una víctima que habla, un gesto heroico).
- Indignación: abusos, privilegios, injusticias.
- Lo insólito: algo raro, llamativo o difícil de creer.
- Fe y religión con impacto: el papa, milagros, persecución a cristianos, decisiones de la Iglesia.
- Dinero y lujo: fortunas, estilos de vida, cifras que sorprenden.
NO da de qué hablar (casi nunca sirve para reel, solo como imagen):
- Cumbres, reuniones, firmas de acuerdos, comunicados, nombramientos y anuncios sin conflicto.
- Cifras oficiales sin un caso humano detrás.
- Política interna de un país que no se entiende fuera de ese país.
"""

# Guía mientras la página no tenga estadísticas propias: lo que más seguidores le dio a una página hermana
# con público internacional en español (Coordenada 18, Asistente de Meta, 6/12/2026)
SEMILLA = {
    "fb_seguidores": [
        "El Gobierno de El Salvador confirmó… (916 seguidores)",
        "En redes sociales circula una grabación… (910 seguidores)",
        "Temblor de tierra sacudió este viernes… (280 seguidores)",
        "Nayib Bukele informó asalto marítimo… (249 seguidores)",
        "Retrasos y cancelaciones en aeropuertos de EE. UU. (211 seguidores)",
        "Miles de haitianos agradecen a Bukele… (194 seguidores)",
        "Militares haitianos se suman a El Salvador… (146 seguidores)",
        "Bukele publica video de operativo contra vivienda… (135 seguidores)",
    ],
}


def _corto(t, n=110):
    t = " ".join(str(t or "").split())
    return t[:n] + ("…" if len(t) > n else "")


def _aprendido():
    """Lo mejor y lo peor de cada red, según las estadísticas reales de la página. None si no hay archivo."""
    try:
        with open(ESTADISTICAS, encoding="utf-8") as f:
            r = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return None
    hace2 = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)).strftime("%Y-%m-%d")
    hace75 = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=75)).strftime("%Y-%m-%d")
    out = {}

    ig = [m for m in (r.get("instagram") or {}).get("media", [])
          if m.get("media_product_type") == "REELS" and hace75 <= m.get("timestamp", "")[:10] <= hace2]
    ig.sort(key=lambda m: -((m.get("like_count") or 0) + (m.get("comments_count") or 0)))
    if len(ig) >= 8:
        out["ig_bien"] = [f"{_corto(m.get('caption'))} ({m.get('like_count') or 0} likes)" for m in ig[:8]]
        out["ig_mal"] = [f"{_corto(m.get('caption'))} ({m.get('like_count') or 0} likes)" for m in ig[-6:]]

    # Facebook: lo mejor es lo que trajo SEGUIDORES (post_video_followers de cada reel), no solo likes
    reels = [v for v in (r.get("facebook") or {}).get("reels", [])
             if (v.get("insights") or {}).get("post_video_followers") is not None
             and hace75 <= v.get("created_time", "")[:10] <= hace2]
    reels.sort(key=lambda v: -(v["insights"].get("post_video_followers") or 0))
    if len(reels) >= 8:
        out["fb_seguidores"] = [f"{_corto(v.get('description'))} ({v['insights']['post_video_followers']} seguidores)"
                                for v in reels[:10]]
        if len(reels) >= 10:
            out["fb_mal"] = [f"{_corto(v.get('description'))} ({v['insights']['post_video_followers']} seguidores)"
                             for v in reels[-5:]]

    def total(p):
        return ((p.get("reactions") or {}).get("summary", {}).get("total_count", 0)
                + (p.get("comments") or {}).get("summary", {}).get("total_count", 0)
                + (p.get("shares") or {}).get("count", 0))
    fb = [p for p in (r.get("facebook") or {}).get("posts", [])
          if hace75 <= p.get("created_time", "")[:10] <= hace2]
    fb.sort(key=lambda p: -total(p))
    if len(fb) >= 8:
        out["fb_bien"] = [f"{_corto(p.get('message'))} ({total(p)} interacciones)" for p in fb[:8]]
        if len(fb) >= 10 and "fb_mal" not in out:
            out["fb_mal"] = [f"{_corto(p.get('message'))} ({total(p)} interacciones)" for p in fb[-5:]]
    return out or None


def bloque_ejemplos():
    """Texto con ejemplos reales de lo que funcionó y fracasó, para el editor."""
    propios = _aprendido() or {}
    datos = dict(propios) if propios.get("fb_seguidores") else {**SEMILLA, **propios}
    partes = []
    titulos = {"fb_seguidores": ("Facebook — los videos que MÁS SEGUIDORES dieron (lo que hay que buscar)"
                                 if propios.get("fb_seguidores") else
                                 "Guía (página hermana con público internacional en español) — los videos que MÁS "
                                 "SEGUIDORES dieron"),
               "fb_bien": "Facebook — publicaciones que MÁS funcionaron",
               "fb_mal": "Facebook — lo que FRACASÓ (evita noticias así)",
               "ig_bien": "Instagram — reels que MÁS funcionaron",
               "ig_mal": "Instagram — reels que FRACASARON (evita noticias así para reel)"}
    for k, t in titulos.items():
        if datos.get(k):
            partes.append(t + ":\n" + "\n".join(f"- {x}" for x in datos[k]))
    return "Ejemplos reales:\n" + "\n\n".join(partes) + "\n\n" if partes else ""


# Lo que la gente busca AHORA en los países de habla hispana (Google Trends, en vivo en cada ronda)
PAISES = [("MX", "México"), ("US", "EE. UU."), ("CO", "Colombia"), ("AR", "Argentina"), ("ES", "España"),
          ("PE", "Perú"), ("CL", "Chile"), ("VE", "Venezuela")]
HT = "{https://trends.google.com/trending/rss}"
MINIMO = int(os.getenv("TENDENCIA_MIN", "") or 5000)


def _trafico(t):
    """'2,000+' / '20K+' / '1M+' → número."""
    t = (t or "").replace(",", "").replace("+", "").strip().upper()
    m = re.match(r"([\d.]+)\s*([KM]?)", t)
    if not m:
        return 0
    return int(float(m.group(1)) * {"K": 1000, "M": 1000000}.get(m.group(2), 1))


def _tendencias_pais(geo):
    try:
        r = requests.get(f"https://trends.google.com/trending/rss?geo={geo}", headers={"User-Agent": UA}, timeout=15)
        r.raise_for_status()
        out = []
        for item in ET.fromstring(r.content).iter("item"):
            tema = (item.findtext("title") or "").strip()
            noticia = item.find(f"{HT}news_item")
            titular = html.unescape((noticia.findtext(f"{HT}news_item_title") or "").strip()) if noticia is not None else ""
            if tema:
                out.append({"tema": tema, "busquedas": _trafico(item.findtext(f"{HT}approx_traffic")),
                            "noticia": titular})
        return out
    except Exception:  # noqa: BLE001  (sin tendencias de un país, se sigue con los demás)
        return []


def tendencias():
    """Lista de tendencias fuertes: [{tema, busquedas, paises, noticia}], las que están en más países primero."""
    with ThreadPoolExecutor(max_workers=len(PAISES)) as ex:
        por_pais = list(ex.map(lambda p: (p[1], _tendencias_pais(p[0])), PAISES))
    juntas = {}
    for pais, lista in por_pais:
        for t in lista:
            if t["busquedas"] < MINIMO:
                continue
            k = t["tema"].lower()
            j = juntas.setdefault(k, {"tema": t["tema"], "busquedas": 0, "paises": [], "noticia": t["noticia"]})
            j["busquedas"] += t["busquedas"]
            j["paises"].append(pais)
    return sorted(juntas.values(), key=lambda t: (-len(t["paises"]), -t["busquedas"]))[:15]


def bloque_tendencias():
    actuales = tendencias()
    if not actuales:
        return ""
    lineas = [f"- {t['tema']} ({', '.join(t['paises'])}; {t['busquedas']:,}+ búsquedas)"
              + (f": {t['noticia']}" if t.get("noticia") else "") for t in actuales]
    return ("LO QUE LA GENTE ESTÁ BUSCANDO AHORA MISMO EN LOS PAÍSES DE HABLA HISPANA (Google). Si algún titular "
            "trata de uno de estos temas, súbele el potencial viral (8 o más) y ponlo de los primeros: llegar "
            "antes que los demás es lo que más seguidores da (más aún si es tendencia en varios países). "
            "EXCEPCIÓN: los resultados de partidos, juegos, loterías y programas de televisión son tendencia solo "
            "porque la gente busca el resultado: a esos NO les subas la nota por ser tendencia.\n"
            + "\n".join(lineas) + "\n\n")


def instrucciones_editor():
    return OLFATO + "\n" + bloque_tendencias() + bloque_ejemplos()


if __name__ == "__main__":
    print(instrucciones_editor())
