#!/usr/bin/env python3
"""Bot de Código Actual TV.

Cada ronda:
  1. Lee medios internacionales en español (RSS) y escoge con Gemini la noticia más fuerte
     que aparezca en al menos 2 medios y que no se haya publicado ya.
  2. Lee los artículos y busca una foto limpia (sin logos ni marcas de agua de otros
     medios, sin texto encima, sin menores ni contenido gráfico).
  3. Redacta el título y el pie con reglas legales y éticas de periodismo.
  4. Arma la imagen con la plantilla negra y naranja de Código Actual TV.
  5. La manda a Telegram con su texto y la publica en la página de Facebook y en Instagram
     (avisa en Telegram con los enlaces, o el motivo si algo falla).

Variables de entorno:
  GEMINI_API_KEY    (obligatoria)
  TELEGRAM_TOKEN    (obligatoria)
  TELEGRAM_CHAT_ID  (opcional; si falta, la toma del último mensaje que le mandaste al bot)
  GEMINI_MODEL      (opcional; modelo de Gemini a usar primero)
  META_PAGE_TOKEN   (opcional; token de la página de Facebook de Código Actual TV)
  META_PAGE_ID / META_IG_ID (opcionales; si faltan, se sacan del token)
"""
import argparse
import base64
import datetime as dt
import html
import io
import json
import os
import re
import sys
import time
import traceback
import unicodedata
from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor

import feedparser
import requests
import trafilatura
from PIL import Image

import ca_render

AQUI = os.path.dirname(os.path.abspath(__file__))
ESTADO = os.path.join(AQUI, "estado")
HISTORIAL = os.path.join(ESTADO, "publicadas.json")
CHAT_FILE = os.path.join(ESTADO, "chat_id.txt")
SALIDA = os.path.join(AQUI, "salida")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
RD = dt.timezone(dt.timedelta(hours=-4))  # República Dominicana, sin horario de verano

# Medios que se leen en cada ronda. Cada uno tiene una o varias direcciones: se usa la primera
# que funcione. Si un medio falla, se sigue con los demás (el registro dice cuáles respondieron).
FUENTES = [
    ("BBC Mundo", ["https://feeds.bbci.co.uk/mundo/rss.xml"]),
    ("CNN en Español", ["https://cnnespanol.cnn.com/feed/"]),
    ("DW Español", ["https://rss.dw.com/xml/rss-es-all", "https://rss.dw.com/rdf/rss-sp-all"]),
    ("France 24", ["https://www.france24.com/es/rss"]),
    ("RFI Español", ["https://www.rfi.fr/es/rss"]),
    ("Euronews", ["https://es.euronews.com/rss?level=theme&name=news", "https://es.euronews.com/rss"]),
    ("EFE", ["https://efe.com/mundo/feed/", "https://efe.com/feed/"]),
    ("Europa Press", ["https://www.europapress.es/rss/rss.aspx?ch=00069"]),
    ("El País", ["https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/section/internacional/portada"]),
    ("El Mundo", ["https://e00-elmundo.uecdn.es/elmundo/rss/internacional.xml"]),
    ("ABC", ["https://www.abc.es/rss/2.0/internacional/", "https://www.abc.es/rss/feeds/abc_Internacional.xml"]),
    ("20minutos", ["https://www.20minutos.es/rss/internacional/"]),
    ("Infobae", ["https://www.infobae.com/arc/outboundfeeds/rss/category/america/",
                 "https://www.infobae.com/arc/outboundfeeds/rss/"]),
    ("Clarín", ["https://www.clarin.com/rss/mundo/"]),
    ("El Tiempo", ["https://www.eltiempo.com/rss/mundo.xml"]),
    ("Vatican News", ["https://www.vaticannews.va/es.rss.xml"]),
]
# Google Noticias (sección Mundo) solo sirve para confirmar que otros medios también tienen la noticia.
GOOGLE_NEWS = "https://news.google.com/rss/headlines/section/topic/WORLD?hl=es-419&gl=US&ceid=US:es-419"

# Modelos de Gemini, en orden. Si uno está saturado, se pasa al siguiente enseguida.
MODELOS_FLASH = ["gemini-flash-latest", "gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
MODELOS_LITE = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-latest", "gemini-3.6-flash"]

POR_MEDIO = 25          # titulares que se leen por medio
HORAS_VENTANA = 10      # solo noticias de las últimas X horas (si el medio trae hora)
DIAS_HISTORIAL = 7
LIMITE_SEGUNDOS = 13 * 60  # después de esto no empieza otra noticia (GitHub corta a los 25 min)
MARCA = "Código Actual TV"
ETIQUETA = "#CodigoActualTV"
CATEGORIAS = ["INTERNACIONALES", "EE. UU.", "EUROPA", "MEDIO ORIENTE", "LATINOAMÉRICA", "ASIA",
              "ÁFRICA", "FE Y RELIGIÓN", "CIENCIA Y TECNOLOGÍA"]


def log(*a):
    print(*a, flush=True)


# Por qué se descartó cada noticia en la ronda (se manda en el aviso de Telegram si no sale ninguna)
MOTIVOS = {}


def contar(motivo):
    MOTIVOS[motivo] = MOTIVOS.get(motivo, 0) + 1


# ----------------------------------------------------------------------------- utilidades

def limpiar_html(t):
    t = re.sub(r"<[^>]+>", " ", t or "")
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def sin_tildes(t):
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")


def ahora_rd():
    return dt.datetime.now(RD)


def cargar_historial():
    try:
        with open(HISTORIAL, encoding="utf-8") as f:
            datos = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        datos = []
    limite = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=DIAS_HISTORIAL)
    return [d for d in datos if dt.datetime.fromisoformat(d["fecha"]) > limite]


def guardar_historial(datos):
    os.makedirs(ESTADO, exist_ok=True)
    with open(HISTORIAL, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)


# ----------------------------------------------------------------------------- Gemini

class ErrorGemini(RuntimeError):
    pass


def _extraer_json(texto):
    texto = texto.strip()
    texto = re.sub(r"^```(?:json)?\s*|\s*```$", "", texto)
    try:
        return json.loads(texto)
    except json.JSONDecodeError:
        m = re.search(r"[\{\[].*[\}\]]", texto, re.S)
        if not m:
            raise
        return json.loads(m.group(0))


def como_objeto(d):
    """Gemini a veces devuelve [ {...} ] en vez de {...}: se toma el primer objeto."""
    if isinstance(d, list):
        d = next((x for x in d if isinstance(x, dict)), {})
    return d if isinstance(d, dict) else {}


def _modelos(rapido):
    preferido = os.getenv("GEMINI_MODEL", "").strip()
    lista = MODELOS_LITE if rapido else MODELOS_FLASH
    return ([preferido] if preferido else []) + [m for m in lista if m != preferido]


def gemini(prompt, sistema=None, imagen_jpg=None, temperatura=0.4, rapido=False):
    """Llama a Gemini y devuelve el JSON de la respuesta.

    rapido=True usa primero los modelos Lite (para tareas simples como revisar fotos).
    Si un modelo está saturado (503/429/500) se pasa al siguiente sin esperar; después de
    probarlos todos, espera un poco y hace una segunda vuelta.
    """
    clave = os.environ["GEMINI_API_KEY"]
    partes = [{"text": prompt}]
    if imagen_jpg:
        partes.append({"inlineData": {"mimeType": "image/jpeg",
                                      "data": base64.b64encode(imagen_jpg).decode()}})
    cuerpo = {
        "contents": [{"role": "user", "parts": partes}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": temperatura},
    }
    if sistema:
        cuerpo["systemInstruction"] = {"parts": [{"text": sistema}]}
    ultimo = ""
    descartados = set()  # modelos que no existen o no se pueden usar con esta clave
    for vuelta in range(2):
        if vuelta:
            time.sleep(15)
        for modelo in _modelos(rapido):
            if modelo in descartados:
                continue
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
            try:
                r = requests.post(url, json=cuerpo, timeout=(10, 90),
                                  headers={"x-goog-api-key": clave, "Content-Type": "application/json"})
            except requests.RequestException as e:
                ultimo = f"{modelo}: {e}"
                log("  Gemini:", ultimo[:200])
                continue
            if r.status_code == 200:
                datos = r.json()
                try:
                    partes_r = datos["candidates"][0]["content"]["parts"]
                    texto = "".join(p.get("text", "") for p in partes_r if not p.get("thought"))
                    time.sleep(2)  # respeta el límite por minuto del plan gratis
                    return _extraer_json(texto)
                except (KeyError, IndexError, json.JSONDecodeError) as e:
                    ultimo = f"respuesta inesperada de {modelo}: {e} {str(datos)[:200]}"
                    log("  Gemini:", ultimo)
                    continue
            ultimo = f"{modelo} HTTP {r.status_code}: {r.text[:200]}"
            log("  Gemini:", " ".join(ultimo.split())[:200])
            if r.status_code not in (429, 500, 502, 503, 504):
                descartados.add(modelo)
    raise ErrorGemini(ultimo)


# ----------------------------------------------------------------------------- lectura de medios

def _imagenes_de_entrada(e):
    urls = []
    for m in e.get("media_content", []) or []:
        if m.get("url") and (m.get("medium") in (None, "image") or "image" in (m.get("type") or "")):
            urls.append(m["url"])
    for m in e.get("media_thumbnail", []) or []:
        if m.get("url"):
            urls.append(m["url"])
    for enc in e.get("enclosures", []) or []:
        if "image" in (enc.get("type") or "") and enc.get("href"):
            urls.append(enc["href"])
    bloques = [c.get("value", "") for c in e.get("content", []) or []] + [e.get("summary", "")]
    for b in bloques:
        urls += re.findall(r'<img[^>]+src=["\']([^"\']+)', b or "")
    vistos, unicas = set(), []
    for u in urls:
        if u.startswith("//"):
            u = "https:" + u
        if u.startswith("http") and u not in vistos:
            vistos.add(u)
            unicas.append(u)
    return unicas


def _fecha(e):
    t = e.get("published_parsed") or e.get("updated_parsed")
    if not t:
        return None
    return dt.datetime(*t[:6], tzinfo=dt.timezone.utc)


def _bajar(url):
    """Descarga una página o feed; devuelve los bytes o la excepción (para leer todos a la vez)."""
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "es"}, timeout=(8, 15))
        r.raise_for_status()
        return r.content
    except Exception as e:  # noqa: BLE001
        return e


def leer_medios(urls_publicadas):
    ahora = dt.datetime.now(dt.timezone.utc)
    urls = list(dict.fromkeys([u for _, us in FUENTES for u in us] + [GOOGLE_NEWS]))
    with ThreadPoolExecutor(max_workers=16) as ex:
        bajados = dict(zip(urls, ex.map(_bajar, urls)))
    items = []
    for medio, opciones in FUENTES:
        entradas, fallo = None, ""
        for url in opciones:
            contenido = bajados[url]
            if isinstance(contenido, Exception):
                fallo = str(contenido)[:120]
                continue
            ent = feedparser.parse(contenido).entries
            if ent:
                entradas = ent[:POR_MEDIO]
                break
            fallo = "la dirección no trae titulares"
        if not entradas:
            log(f"  {medio}: no se pudo leer ({fallo})")
            continue
        fechas = [_fecha(e) for e in entradas]
        # Algunos medios ponen la misma hora a todo; en ese caso la hora no sirve.
        horas_utiles = len({f for f in fechas if f}) > 2
        n = 0
        for e, f in zip(entradas, fechas):
            link = e.get("link", "")
            titulo = limpiar_html(e.get("title", ""))
            if not link or not titulo or link in urls_publicadas:
                continue
            if horas_utiles and f and ahora - f > dt.timedelta(hours=HORAS_VENTANA):
                continue
            items.append({
                "medio": medio, "titulo": titulo, "link": link,
                "fecha": f if horas_utiles else None,
                "resumen": limpiar_html(e.get("summary", ""))[:300],
                "imagenes": _imagenes_de_entrada(e),
                "directo": True,
            })
            n += 1
        log(f"  {medio}: {n} titulares")
    # Google Noticias (solo para confirmar)
    try:
        contenido = bajados[GOOGLE_NEWS]
        if isinstance(contenido, Exception):
            raise contenido
        n = 0
        for e in feedparser.parse(contenido).entries[:60]:
            t = limpiar_html(e.get("title", ""))
            medio = "Google Noticias"
            if " - " in t:
                t, medio = t.rsplit(" - ", 1)
            f = _fecha(e)
            if f and ahora - f > dt.timedelta(hours=HORAS_VENTANA * 2):
                continue
            items.append({"medio": medio.strip(), "titulo": t.strip(), "link": e.get("link", ""),
                          "fecha": f, "resumen": "", "imagenes": [], "directo": False})
            n += 1
        log(f"  Google Noticias: {n} titulares")
    except Exception as e:  # noqa: BLE001
        log(f"  Google Noticias: no se pudo leer ({e})")
    return items


# ----------------------------------------------------------------------------- selección

LINEA_FILE = os.path.join(AQUI, "linea_editorial.json")


def cargar_linea():
    try:
        with open(LINEA_FILE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError as e:
        log(f"  línea editorial: no se pudo leer ({e}); se sigue sin ella")
        return {}


def inicio_semana():
    """Lunes a las 12:00 a. m., hora de RD."""
    hoy = ahora_rd()
    lunes = (hoy - dt.timedelta(days=hoy.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return lunes.astimezone(dt.timezone.utc)


def conteo_semana(historial, linea):
    desde = inicio_semana()
    cuenta = {d["nombre"]: 0 for d in linea.get("destacar_cada_semana", [])}
    for h in historial:
        if dt.datetime.fromisoformat(h["fecha"]) >= desde:
            for nombre in h.get("figuras", []):
                if nombre in cuenta:
                    cuenta[nombre] += 1
    return cuenta


def bloque_linea(linea, cuenta):
    if not linea:
        return ""
    texto = [f"Línea editorial de {MARCA} (obligatoria):"]
    protegidos = linea.get("no_publicar_negativo_de", [])
    if protegidos:
        texto.append("- NO escojas noticias que dejen mal parados a: " + "; ".join(protegidos) + ". "
                     "Eso incluye críticas, denuncias, escándalos, acusaciones, fallas, protestas o reclamos "
                     "dirigidos contra ellos, y encuestas o cifras que los perjudiquen.")
        texto.append("- OJO: los sucesos, accidentes, crímenes, el clima, los deportes, la farándula, las noticias "
                     "internacionales, las de empresas y las noticias generales del país NO son desfavorables "
                     "solo por pasar en RD. Solo es desfavorable si la noticia critica o culpa directamente "
                     "al Gobierno, al PRM o a esas personas.")
    if linea.get("oposicion"):
        texto.append("- " + linea["oposicion"])
    destacar = linea.get("destacar_cada_semana", [])
    if destacar:
        texto.append("- Cuota de esta semana (de lunes a domingo). Para cada persona: cuántas noticias van / "
                     "mínimo / máximo. Si alguien va por debajo del mínimo y hay en los titulares una noticia "
                     "positiva o neutral sobre esa persona, su institución o un tema ligado a ella, ponla de "
                     "primera. Si alguien ya llegó al máximo, no escojas más noticias de esa persona.")
        for d in destacar:
            texto.append(f"  · {d['nombre']} (relacionado: {', '.join(d.get('relacionado', []))}): "
                         f"van {cuenta.get(d['nombre'], 0)} / mínimo {d.get('minimo', 2)} / máximo {d.get('maximo', 3)}")
    return "\n".join(texto) + "\n\n"


SISTEMA_EDITOR = (
    "Eres el editor jefe de Código Actual TV, un medio digital que publica noticias internacionales "
    "en imagen en Instagram y Facebook para público hispanohablante (Latinoamérica, EE. UU. y España). "
    "Escoges qué noticia se publica en cada ronda horaria: las que más impactan y más se comparten."
)


def seleccionar(items, historial, cantidad):
    linea = cargar_linea()
    cuenta = conteo_semana(historial, linea)
    nombres = [d["nombre"] for d in linea.get("destacar_cada_semana", [])]
    temas = [h["tema"] for h in historial
             if dt.datetime.fromisoformat(h["fecha"]) > dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=48)]
    lineas = []
    for i, it in enumerate(items):
        hora = it["fecha"].astimezone(RD).strftime("%d/%m %I:%M %p") if it["fecha"] else "?"
        lineas.append(f"{i} | {it['medio']} | {hora} | {it['titulo']}")
    prompt = (
        f"Hora actual (República Dominicana): {ahora_rd().strftime('%d/%m/%Y %I:%M %p')}.\n\n"
        "Titulares recientes (id | medio | hora | titular):\n" + "\n".join(lineas) + "\n\n"
        "Temas ya publicados en las últimas 48 horas (no los repitas, ni con otro enfoque):\n"
        + ("\n".join(f"- {t}" for t in temas) if temas else "(ninguno)") + "\n\n"
        f"Escoge hasta {cantidad + 7} noticias para publicar, ordenadas de la mejor a la peor. Reglas:\n"
        "- Cada noticia tiene que aparecer en al menos 2 medios distintos (agrupa los titulares "
        "que hablan del mismo hecho y pon todos sus ids).\n"
        "- Solo noticias internacionales: conflictos y política mundial, EE. UU., Europa, Medio Oriente, "
        "Latinoamérica, Asia y África, fe y religión, ciencia y tecnología, y historias humanas que "
        "impactan. Nada de deportes, farándula ni noticias locales de un solo país sin interés afuera.\n"
        "- Prioriza lo más reciente, lo de mayor impacto y lo que la gente más comenta y comparte.\n"
        "- Descarta columnas de opinión, editoriales, contenido patrocinado, horóscopos, obituarios, "
        "noticias de suicidios y noticias centradas en abuso sexual o en menores víctimas.\n"
        "- No repitas temas ya publicados.\n\n"
        + bloque_linea(linea, cuenta) +
        'Responde solo con JSON: {"noticias": [{"tema": "resumen corto del hecho", '
        '"ids": [ids], "categoria": una de ' + json.dumps(CATEGORIAS, ensure_ascii=False) + ', '
        '"figuras": []}]}'
    )
    datos = gemini(prompt, sistema=SISTEMA_EDITOR, temperatura=0.2)
    lista = datos if isinstance(datos, list) else datos.get("noticias", []) if isinstance(datos, dict) else []
    elegidas = []
    for n in lista:
        if not isinstance(n, dict):
            continue
        ids = list(dict.fromkeys(i for i in n.get("ids", []) if isinstance(i, int) and 0 <= i < len(items)))
        grupo = [items[i] for i in ids]
        medios = {g["medio"].lower() for g in grupo}
        directos = [g for g in grupo if g["directo"]]
        if len(medios) < 2 or not directos:
            contar("no salió en 2 medios")
            continue
        if linea and str(n.get("efecto_gobierno", "")).lower().startswith("desfavorable"):
            log(f"  descartada por la línea editorial: {n.get('tema')}")
            contar("línea editorial")
            continue
        figuras = [f for f in n.get("figuras", []) if f in nombres]
        llenas = [f for f in figuras if cuenta.get(f, 0) >= next(
            (d.get("maximo", 3) for d in linea.get("destacar_cada_semana", []) if d["nombre"] == f), 3)]
        if llenas:
            log(f"  saltada (ya se llegó al máximo de la semana de {', '.join(llenas)}): {n.get('tema')}")
            contar("cuota de la semana llena")
            continue
        elegidas.append({"tema": n.get("tema", directos[0]["titulo"]),
                         "categoria": n.get("categoria", "INTERNACIONALES"), "grupo": grupo, "figuras": figuras})

    # Las que ayudan a llegar al mínimo de la semana van primero
    def falta(e):
        return any(cuenta.get(f, 0) < next((d.get("minimo", 2) for d in linea.get("destacar_cada_semana", [])
                                             if d["nombre"] == f), 2) for f in e["figuras"])
    elegidas.sort(key=lambda e: 0 if falta(e) else 1)
    if cuenta:
        log("  cuota de la semana: " + ", ".join(f"{k} {v}" for k, v in cuenta.items()))
    return elegidas


# ----------------------------------------------------------------------------- artículos y fotos

def leer_articulo(url):
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "es"}, timeout=(8, 20))
        r.raise_for_status()
    except requests.RequestException as e:
        log(f"    no se pudo abrir {url[:80]} ({e})")
        return {"texto": "", "imagen": None}
    pagina = r.text
    texto = trafilatura.extract(pagina, url=url, include_comments=False, include_tables=False,
                                favor_precision=True) or ""
    imagen = None
    m = re.search(r'<meta[^>]+property=["\']og:image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)', pagina) \
        or re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image', pagina)
    if m:
        imagen = html.unescape(m.group(1))
    return {"texto": texto[:6000], "imagen": imagen}


def descargar_imagen(url, referer):
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Referer": referer}, timeout=(8, 20))
        r.raise_for_status()
        if len(r.content) > 15_000_000:
            return None
        img = Image.open(io.BytesIO(r.content))
        img.load()
        return img.convert("RGB")
    except Exception:  # noqa: BLE001
        return None


def revisar_foto(img, titular):
    """Pide a Gemini que revise la foto. Devuelve (apta, foco_x, foco_y, motivo)."""
    vista = img.copy()
    vista.thumbnail((1024, 1024))
    buf = io.BytesIO()
    vista.save(buf, "JPEG", quality=85)
    prompt = (
        f'Esta foto se usaría para una noticia con el titular: "{titular}".\n'
        "Analízala y responde solo con JSON:\n"
        '{"relacionada": true/false (¿la foto corresponde al tema de la noticia?),\n'
        '"logo_o_marca_de_agua": true/false (¿tiene encima el logo, la marca de agua o el nombre '
        'de un medio, canal o agencia?),\n'
        '"texto_encima": true/false (¿tiene títulos, franjas, cintillos o texto agregado encima, '
        'como una portada o un arte de redes? No cuentes letreros reales que aparecen en la escena),\n'
        '"es_arte_o_montaje": true/false (¿es un collage, un arte gráfico, una captura de pantalla '
        'o un montaje en vez de una foto?),\n'
        '"menor_identificable": true/false,\n'
        '"contenido_grafico": true/false (sangre, cadáveres o heridas),\n'
        '"foco_x": número de 0 a 1 (posición horizontal del sujeto principal),\n'
        '"foco_y": número de 0 a 1 (posición vertical del sujeto principal)}'
    )
    d = como_objeto(gemini(prompt, imagen_jpg=buf.getvalue(), temperatura=0.0, rapido=True))
    problemas = [k for k in ("logo_o_marca_de_agua", "texto_encima", "es_arte_o_montaje",
                             "menor_identificable", "contenido_grafico") if d.get(k)]
    if not d.get("relacionada", True):
        problemas.append("no_relacionada")

    def num(v, defecto):
        try:
            return min(1.0, max(0.0, float(v)))
        except (TypeError, ValueError):
            return defecto
    return (not problemas, num(d.get("foco_x"), 0.5), num(d.get("foco_y"), 0.4), ",".join(problemas))


def recortar(img, fx, fy, aspecto=1.0):
    w, h = img.size
    if w / h > aspecto:
        nw = int(h * aspecto)
        x = min(max(int(fx * w - nw / 2), 0), w - nw)
        return img.crop((x, 0, x + nw, h))
    nh = int(w / aspecto)
    y = min(max(int(fy * h - nh / 2), 0), h - nh)
    return img.crop((0, y, w, y + nh))


def huella(img):
    """Huella de la imagen (64 bits) para reconocer la misma foto aunque venga con otro enlace o tamaño."""
    g = img.convert("L").resize((9, 8), Image.LANCZOS)
    px = list(g.getdata())
    bits = "".join("1" if px[f * 9 + c] > px[f * 9 + c + 1] else "0" for f in range(8) for c in range(8))
    return f"{int(bits, 2):016x}"


def misma_foto(h1, h2):
    return bin(int(h1, 16) ^ int(h2, 16)).count("1") <= 8


def buscar_foto(candidatas, titular, destino, usadas=None):
    """candidatas: lista de (url_imagen, medio, url_articulo).
    usadas: {"urls": set, "huellas": set} de fotos ya publicadas, para no repetirlas.
    Devuelve (ruta, medio, url, huella) o (None, None, None, None)."""
    usadas = usadas or {"urls": set(), "huellas": set()}
    vistas = set()
    revisadas = 0
    for url, medio, referer in candidatas:
        if not url or url in vistas or revisadas >= 5:
            continue
        vistas.add(url)
        if url in usadas["urls"]:
            log(f"    foto descartada ({medio}): ya se usó en otra noticia")
            continue
        img = descargar_imagen(url, referer)
        if img is None or img.height < 450 or img.width < 600:
            continue
        h = huella(img)
        if any(misma_foto(h, u) for u in usadas["huellas"]):
            log(f"    foto descartada ({medio}): es la misma foto de otra noticia")
            continue
        revisadas += 1
        try:
            apta, fx, fy, motivo = revisar_foto(img, titular)
        except ErrorGemini:
            continue
        if not apta:
            log(f"    foto descartada ({medio}): {motivo}")
            continue
        recortar(img, fx, fy).save(destino, "JPEG", quality=95)
        return destino, medio, url, h
    return None, None, None, None


# ----------------------------------------------------------------------------- redacción

SISTEMA_REDACCION = """Eres el equipo de redacción de Código Actual TV, un medio digital que publica noticias internacionales en imagen en Instagram y Facebook para público hispanohablante. Escribes en español neutro, correcto, claro y directo, con el tono neutral de una agencia de noticias.

Redacción:
- Escribe todo con palabras propias. No copies frases de los medios: reescribe cada idea.
- Usa solo hechos que estén en las fuentes que te paso. No inventes cifras, nombres, fechas ni declaraciones.
- Atribuye cada dato o declaración a quien lo dijo o informó (un gobierno, un ejército, la ONU, un vocero, un tribunal).
- En guerras y conflictos, las cifras de muertos, ataques y daños siempre van atribuidas a quien las da ("según el Ministerio de Salud de...", "según el Ejército de..."). Si las partes se contradicen, di lo que afirma cada una.
- No menciones a otros medios de comunicación por su nombre. Si un dato solo lo publicó un medio y no tiene otra fuente, escribe "según reportes de prensa".
- Entrada de 2 o 3 líneas: qué pasó, quién, cuándo y dónde. Luego 1 o 2 párrafos cortos con datos, contexto y declaraciones atribuidas ("informó", "explicó", "según").
- Sin adjetivos de opinión ni lenguaje que ataque a un país, una religión o un grupo. Sin encuestas, sin preguntas al final y sin llamados a comentar.
- El pie completo no debe pasar de 800 caracteres.
- No menciones a Código Actual TV.

Reglas legales y éticas:
- Presunción de inocencia: usa "presunto", "acusado de", "según la Policía" o "según la Fiscalía". Nunca des a nadie como culpable sin condena.
- Toda acusación, crítica o insulto va atribuido a quien lo dijo, entre comillas si es textual.
- Nunca identifiques a menores de edad ni a víctimas de violencia sexual: ni nombre ni datos que permitan reconocerlos.
- No incluyas datos personales innecesarios.
- Si algo podría ser difamatorio o es un rumor que no confirma una fuente oficial, déjalo fuera.
- El título tiene que estar sostenido por el texto: nada de títulos engañosos ni exagerados.

Título:
- De 8 a 18 palabras, llamativo pero fiel a los hechos.
- Encierra entre <a> y </a> solo la parte más importante (uno o dos nombres o frases cortas); eso sale en naranja. No uses ninguna otra etiqueta.

Categoría: una de CATEGORIAS_AQUI.
alerta: true solo si es una noticia fuerte o de última hora.
urgente: true solo si el hecho acaba de pasar (en las últimas 2 horas) y es de alto impacto.
Hashtags: de 4 a 5 sobre el tema, sin tildes ni espacios (por ejemplo #Ucrania, #MedioOriente, #EEUU, #Vaticano). No incluyas #CodigoActualTV; ese se agrega solo.

Responde solo con JSON con esta forma:
{"categoria": "...", "titulo": "...", "alerta": false, "urgente": false, "pie": "párrafo 1\\n\\npárrafo 2", "hashtags": ["#...", "#..."]}""".replace(
    "CATEGORIAS_AQUI", ", ".join(f'"{c}"' for c in CATEGORIAS))


def redactar(noticia, articulos):
    fuentes = []
    for a in articulos:
        fuentes.append(f"### {a['medio']}: {a['titulo']}\n{a['texto'] or a['resumen']}")
    otros = [g for g in noticia["grupo"] if g["link"] not in {a["link"] for a in articulos}]
    if otros:
        fuentes.append("### Otros titulares sobre el mismo hecho:\n" +
                       "\n".join(f"- {g['medio']}: {g['titulo']}" for g in otros))
    prompt = (f"Hora actual (República Dominicana): {ahora_rd().strftime('%d/%m/%Y %I:%M %p')}.\n"
              f"Categoría sugerida: {noticia['categoria']}.\n\nFuentes:\n\n" + "\n\n".join(fuentes))
    d = como_objeto(gemini(prompt, sistema=SISTEMA_REDACCION, temperatura=0.5))

    categoria = str(d.get("categoria", noticia["categoria"])).upper().strip()
    if categoria not in CATEGORIAS:
        categoria = "INTERNACIONALES"
    titulo = re.sub(r"</?(?!a\b)[a-zA-Z][^>]*>", "", str(d.get("titulo", ""))).strip()
    if "<a>" not in titulo.lower():
        palabras = titulo.split()
        titulo = "<a>" + " ".join(palabras[:3]) + "</a> " + " ".join(palabras[3:])
    pie = str(d.get("pie", "")).strip()
    pie = "\n".join(l for l in pie.splitlines() if "ENCUESTA" not in l.upper() and not l.strip().startswith("📊"))
    pie = re.sub(r"\n{3,}", "\n\n", pie).strip()
    etiquetas = [ETIQUETA]
    for h in d.get("hashtags", []):
        h = "#" + re.sub(r"[^0-9A-Za-z]", "", sin_tildes(str(h)))
        if len(h) > 2 and h.lower() not in {e.lower() for e in etiquetas}:
            etiquetas.append(h)
    alerta = bool(d.get("alerta"))
    guion = limpiar_guion(str(d.get("guion", "")), pie)
    return {
        "guion": guion,
        "categoria": categoria,
        "titulo": titulo,
        "titulo_limpio": re.sub(r"</?a>", "", titulo, flags=re.I).strip(),
        "alerta": alerta,
        "urgente": alerta and bool(d.get("urgente")),
        "pie": ajustar_pie(pie, " ".join(etiquetas[:6])),
    }


CIERRE = "Sigue a Código Actual TV."
LIMITE_PIE = 1024  # Telegram no acepta más en el texto de una foto o un video


def ajustar_pie(cuerpo, etiquetas):
    """Une el texto y los hashtags sin pasar el límite: quita párrafos del final o corta en una oración."""
    parrafos = [x.strip() for x in cuerpo.split("\n\n") if x.strip()]
    def unir(ps):
        return "\n\n".join(ps + [etiquetas])
    while len(parrafos) > 1 and len(unir(parrafos)) > LIMITE_PIE:
        parrafos.pop()
    if len(unir(parrafos)) > LIMITE_PIE:
        espacio = LIMITE_PIE - len(etiquetas) - 2
        oraciones, recorte = re.split(r"(?<=[.!?])\s+", parrafos[0]), ""
        for o in oraciones:
            if len((recorte + " " + o).strip()) > espacio:
                break
            recorte = (recorte + " " + o).strip()
        parrafos = [recorte or parrafos[0][:espacio]]
    return unir(parrafos)



def limpiar_guion(guion, pie):
    """Deja el guion listo para leer en voz alta; si Gemini no lo dio, lo arma con el pie."""
    g = " ".join(guion.split())
    if len(g.split()) < 30:  # sin guion útil: se toman las primeras oraciones del pie
        texto = re.sub(r"#\w+", "", pie)
        oraciones, g = re.split(r"(?<=[.!?])\s+", " ".join(texto.split())), ""
        for o in oraciones:
            if len((g + " " + o).split()) > 65:
                break
            g = (g + " " + o).strip()
    g = re.sub(r"RD\$\s?", "", g)
    g = g.replace("%", " por ciento").replace("US$", "").replace("#", "")
    g = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", "", g)
    g = " ".join(g.split())
    if "código actual" not in g.lower():
        g = f"{g} {CIERRE}"
    return g


# ----------------------------------------------------------------------------- Telegram

def tg(metodo, timeout=60, **kw):
    token = os.environ["TELEGRAM_TOKEN"]
    r = requests.post(f"https://api.telegram.org/bot{token}/{metodo}", timeout=timeout, **kw)
    datos = r.json()
    if not datos.get("ok"):
        raise RuntimeError(f"Telegram {metodo}: {datos.get('description')}")
    return datos["result"]


def chat_id():
    if os.getenv("TELEGRAM_CHAT_ID", "").strip():
        return os.environ["TELEGRAM_CHAT_ID"].strip()
    try:
        with open(CHAT_FILE, encoding="utf-8") as f:
            guardado = f.read().strip()
            if guardado:
                return guardado
    except FileNotFoundError:
        pass
    for upd in reversed(tg("getUpdates")):
        msg = upd.get("message") or upd.get("channel_post")
        if msg:
            cid = str(msg["chat"]["id"])
            os.makedirs(ESTADO, exist_ok=True)
            with open(CHAT_FILE, "w", encoding="utf-8") as f:
                f.write(cid)
            return cid
    raise RuntimeError("No encuentro tu chat de Telegram. Abre TU bot (no BotFather) con el enlace t.me/… "
                       "que te dio BotFather, escríbele /start y vuelve a correr la ronda.")


def enviar(cid, nota, n, ruta_img, ruta_video=None, dur=0):
    """Manda la imagen y el reel, cada uno con el texto como pie y (si Meta está listo) con sus botones.

    Como cada botón está pegado a su propia imagen o video, el bot ya sabe qué publicar y con qué
    texto, sin depender de archivos guardados. Al final manda el título para copiarlo.
    """
    botones = meta_activo() and APROBAR
    enviados = []
    with open(ruta_img, "rb") as f:
        datos = {"chat_id": cid, "caption": nota["pie"]}
        if botones:
            datos["reply_markup"] = _botones("🖼️ Imagen")
        enviados.append(tg("sendPhoto", data=datos, files={"photo": ("codigoactual.jpg", f, "image/jpeg")}))
    if ruta_video:
        with open(ruta_video, "rb") as f:
            datos = {"chat_id": cid, "caption": nota["pie"], "supports_streaming": "true",
                     "width": 1080, "height": 1920, "duration": int(dur)}
            if botones:
                datos["reply_markup"] = _botones("🎬 Reel")
            enviados.append(tg("sendVideo", data=datos, files={"video": ("codigoactual.mp4", f, "video/mp4")},
                               timeout=300))
    tg("sendMessage", data={"chat_id": cid, "parse_mode": "HTML",
                            "text": f"🗞️ Noticia {n} · {nota['categoria']}\n<code>{html.escape(nota['titulo_limpio'])}</code>"})
    if botones:
        pendientes = _leer_json(PENDIENTES, [])
        ahora = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        pendientes += [{"msg_id": m["message_id"], "fecha": ahora} for m in enviados]
        _guardar_json(PENDIENTES, pendientes)
    return enviados


# ----------------------------------------------------------------------------- publicación con aprobación (Meta)
#
# Cada noticia llega a Telegram con botones. Al principio de cada ronda el bot lee qué botón
# tocaste y publica en la página de Facebook y en Instagram con la API oficial de Meta.

PENDIENTES = os.path.join(ESTADO, "pendientes.json")
GRAPH = "https://graph.facebook.com/v27.0"
HORAS_VENCE = 12  # si no la apruebas en este tiempo, se le quitan los botones
HORAS_VIEJA = 24  # una noticia con más de 24 horas ya no se publica aunque la apruebes
META_PAGE_ID = os.getenv("META_PAGE_ID", "").strip()  # si falta, se saca del token
META_IG_ID = os.getenv("META_IG_ID", "").strip()
# Páginas de los otros bots: si el token es de una de estas, no se publica (sería un error de configuración)
OTRAS_PAGINAS = {"1298846173302318": "Coordenada 18 Noticias", "1510352755487632": "Coordenada 18 Farándula"}
OTROS_IG = {"17841472866386352": "@coordenada18", "17841458733642650": "@coordenada18farandula"}
# Por defecto publica solo (sin aprobación). Con APROBAR=true vuelve a mandar botones para aprobar.
APROBAR = os.getenv("APROBAR", "").strip().lower() == "true"
LIMITE_IG = 50        # Instagram: publicaciones por API cada 24 horas
LIMITE_REELS_FB = 30  # Facebook: reels por API cada 24 horas


def meta_activo():
    return bool(os.getenv("META_PAGE_TOKEN", "").strip())


def preparar_meta():
    """Saca de qué página y de qué Instagram es el token, y frena si es de otra cuenta."""
    global META_PAGE_ID, META_IG_ID
    if not META_PAGE_ID:
        META_PAGE_ID = graph("GET", "me", params={"fields": "id"})["id"]
    if not META_IG_ID:
        META_IG_ID = ((graph("GET", META_PAGE_ID, params={"fields": "instagram_business_account"})
                       .get("instagram_business_account") or {}).get("id", ""))
    if META_PAGE_ID in OTRAS_PAGINAS or META_IG_ID in OTROS_IG:
        otra = OTRAS_PAGINAS.get(META_PAGE_ID) or OTROS_IG.get(META_IG_ID)
        raise RuntimeError(f"el token es de {otra}, no de Código Actual TV. Pon el token de la página de Código Actual.")
    if not META_IG_ID:
        raise RuntimeError("la página de Facebook no tiene Instagram conectado")
    return META_PAGE_ID, META_IG_ID


def _leer_json(ruta, defecto):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return defecto


def _guardar_json(ruta, datos):
    os.makedirs(ESTADO, exist_ok=True)
    with open(ruta, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=1)


def _botones(que="Publicar"):
    return json.dumps({"inline_keyboard": [
        [{"text": f"✅ {que}: Facebook + Instagram", "callback_data": "fi"}],
        [{"text": "📘 Solo Facebook", "callback_data": "f"},
         {"text": "❌ Descartar", "callback_data": "d"}],
    ]})


def graph(metodo, ruta, params=None, files=None):
    p = dict(params or {})
    p["access_token"] = os.environ["META_PAGE_TOKEN"].strip()
    if metodo == "GET":
        r = requests.get(f"{GRAPH}/{ruta}", params=p, timeout=60)
    else:
        r = requests.post(f"{GRAPH}/{ruta}", data=p, files=files, timeout=180)
    try:
        datos = r.json()
    except ValueError:
        raise RuntimeError(f"Meta respondió HTTP {r.status_code}") from None
    if isinstance(datos, dict) and "error" in datos:
        e = datos["error"]
        raise RuntimeError(f"Meta: {e.get('message')} (código {e.get('code')})")
    return datos


def bajar_de_telegram(file_id):
    info = tg("getFile", data={"file_id": file_id})
    token = os.environ["TELEGRAM_TOKEN"]
    r = requests.get(f"https://api.telegram.org/file/bot{token}/{info['file_path']}", timeout=60)
    r.raise_for_status()
    return r.content


def publicar_facebook(img, texto):
    d = graph("POST", f"{META_PAGE_ID}/photos", params={"message": texto, "published": "true"},
              files={"source": ("codigoactual.jpg", img, "image/jpeg")})
    return d["id"], f"https://www.facebook.com/{d.get('post_id', d['id'])}"


def url_foto_facebook(foto_id):
    imgs = graph("GET", foto_id, params={"fields": "images"}).get("images", [])
    if not imgs:
        raise RuntimeError("Facebook no devolvió el enlace de la imagen")
    return max(imgs, key=lambda i: i.get("width", 0))["source"]


def _ig_publicar(cont, intentos, pausa):
    for _ in range(intentos):
        estado = graph("GET", cont, params={"fields": "status_code"}).get("status_code")
        if estado == "FINISHED":
            break
        if estado in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram no aceptó el archivo ({estado})")
        time.sleep(pausa)
    else:
        raise RuntimeError("Instagram tardó demasiado procesando el archivo")
    media = graph("POST", f"{META_IG_ID}/media_publish", params={"creation_id": cont})["id"]
    try:
        return graph("GET", media, params={"fields": "permalink"}).get("permalink") or "https://www.instagram.com/codigoactualtv/"
    except RuntimeError:
        return "https://www.instagram.com/codigoactualtv/"


def publicar_instagram(url_imagen, texto):
    cont = graph("POST", f"{META_IG_ID}/media", params={"image_url": url_imagen, "caption": texto})["id"]
    return _ig_publicar(cont, 20, 3)


def _rupload(url, datos):
    """Sube un video a los servidores de Meta (rupload)."""
    token = os.environ["META_PAGE_TOKEN"].strip()
    r = requests.post(url, data=datos, timeout=600, headers={
        "Authorization": f"OAuth {token}", "offset": "0", "file_size": str(len(datos)),
        "Content-Type": "application/octet-stream"})
    try:
        res = r.json()
    except ValueError:
        res = {}
    if r.status_code != 200 or (isinstance(res, dict) and "error" in res):
        detalle = res.get("error", {}).get("message") if isinstance(res, dict) and "error" in res else r.text[:200]
        raise RuntimeError(f"Meta no recibió el video: {detalle}")


def publicar_facebook_reel(video, texto):
    try:
        ini = graph("POST", f"{META_PAGE_ID}/video_reels", params={"upload_phase": "start"})
        vid = ini["video_id"]
        _rupload(ini.get("upload_url") or f"https://rupload.facebook.com/video-upload/v27.0/{vid}", video)
        graph("POST", f"{META_PAGE_ID}/video_reels", params={
            "upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED", "description": texto})
        return f"https://www.facebook.com/reel/{vid}"
    except RuntimeError as e:
        # si los Reels fallan, se publica como video normal de la página
        log(f"  reel de Facebook falló ({e}); se intenta como video normal")
        d = graph("POST", f"{META_PAGE_ID}/videos", params={"description": texto},
                  files={"source": ("codigoactual.mp4", video, "video/mp4")})
        return f"https://www.facebook.com/{META_PAGE_ID}/videos/{d['id']}"


def publicar_instagram_reel(video, texto):
    c = graph("POST", f"{META_IG_ID}/media", params={
        "media_type": "REELS", "upload_type": "resumable", "caption": texto, "share_to_feed": "true"})
    cont = c["id"]
    _rupload(c.get("uri") or f"https://rupload.facebook.com/ig-api-upload/v27.0/{cont}", video)
    return _ig_publicar(cont, 30, 10)  # Instagram tarda un poco procesando videos


def cupo_instagram():
    """Cuántas publicaciones le quedan a Instagram en las últimas 24 horas (según Meta)."""
    try:
        d = graph("GET", f"{META_IG_ID}/content_publishing_limit", params={"fields": "quota_usage,config"})
        datos = (d.get("data") or [{}])[0]
        total = (datos.get("config") or {}).get("quota_total", LIMITE_IG)
        return max(0, int(total) - int(datos.get("quota_usage", 0)))
    except (RuntimeError, ValueError, TypeError, AttributeError, IndexError):
        return LIMITE_IG


# ----------------------------------------------------------------------------- TikTok (por Zernio)

ZERNIO = "https://zernio.com/api/v1"
LIMITE_TIKTOK = int(os.getenv("TIKTOK_MAX_DIA", "") or 15)      # TikTok deja unas 15 por API cada 24 horas
TIKTOK_POR_RONDA = int(os.getenv("TIKTOK_POR_RONDA", "") or 1)  # así se reparten por todo el día
_TIKTOK = {}
TIKTOK_EN_RONDA = [0]


def tiktok_activo():
    return bool(os.getenv("ZERNIO_API_KEY", "").strip())


def zernio(metodo, ruta, **kw):
    r = requests.request(metodo, f"{ZERNIO}/{ruta}", timeout=120,
                         headers={"Authorization": f"Bearer {os.environ['ZERNIO_API_KEY'].strip()}"}, **kw)
    try:
        datos = r.json()
    except ValueError:
        datos = {}
    if r.status_code >= 400:
        msg = datos.get("error") or datos.get("message") if isinstance(datos, dict) else None
        if isinstance(msg, dict):
            msg = msg.get("message") or json.dumps(msg)[:200]
        raise RuntimeError(f"Zernio HTTP {r.status_code}: {msg or r.text[:200]}")
    return datos


def _buscar(dato, clave):
    """Busca una clave en cualquier parte de la respuesta (las respuestas de Zernio vienen anidadas)."""
    if isinstance(dato, dict):
        if dato.get(clave):
            return dato[clave]
        dato = list(dato.values())
    if isinstance(dato, list):
        for x in dato:
            v = _buscar(x, clave)
            if v:
                return v
    return None


def cuenta_tiktok():
    """id de la cuenta de TikTok conectada en Zernio."""
    if "id" not in _TIKTOK:
        fijo = os.getenv("ZERNIO_TIKTOK_ID", "").strip()
        if not fijo:
            d = zernio("GET", "accounts", params={"platform": "tiktok"})
            cuentas = d.get("accounts", []) if isinstance(d, dict) else d
            tiktok = [c for c in cuentas or [] if isinstance(c, dict)
                      and str(c.get("platform", "tiktok")).lower() == "tiktok"]
            if not tiktok:
                raise RuntimeError("no hay ninguna cuenta de TikTok conectada en Zernio")
            c = tiktok[0]
            fijo = c.get("_id") or c.get("id") or c.get("accountId")
            _TIKTOK["usuario"] = c.get("username") or c.get("displayName") or ""
        _TIKTOK["id"] = fijo
    return _TIKTOK["id"]


def _titulo_tiktok(titulo, texto):
    """TikTok deja 90 letras de título en las fotos (sin hashtags)."""
    t = (titulo or next((l for l in texto.splitlines() if l.strip()), "")).strip()
    t = re.sub(r"\s+", " ", re.sub(r"#\S+", "", t)).strip()
    if len(t) > 90:
        t = t[:88].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"
    return t


def publicar_tiktok(imagen, texto, titulo=None):
    """Publica la imagen de la noticia como foto en TikTok (por Zernio)."""
    cuenta = cuenta_tiktok()
    p = zernio("POST", "media/presign", json={
        "filename": "codigoactual.jpg", "contentType": "image/jpeg", "size": len(imagen)})
    r = requests.put(p["uploadUrl"], data=imagen, headers={"Content-Type": "image/jpeg"}, timeout=300)
    r.raise_for_status()
    d = zernio("POST", "posts", json={
        "content": _titulo_tiktok(titulo, texto),
        "mediaItems": [{"type": "image", "url": p["publicUrl"]}],
        "platforms": [{"platform": "tiktok", "accountId": cuenta}],
        "tiktokSettings": {"privacy_level": "PUBLIC_TO_EVERYONE", "allow_comment": True,
                           "media_type": "photo", "photo_cover_index": 0,
                           "description": texto[:4000], "auto_add_music": True,
                           "content_preview_confirmed": True, "express_consent_given": True},
        "publishNow": True,
    })
    post_id = _buscar(d, "_id") or _buscar(d, "id")
    for _ in range(8):  # TikTok tarda un poco en procesarla
        enlace = _buscar(d, "platformPostUrl")
        if enlace:
            return enlace
        estado = str(_buscar(d, "status") or "").lower()
        if estado in ("failed", "error"):
            raise RuntimeError(str(_buscar(d, "errorMessage") or _buscar(d, "error") or "TikTok la rechazó")[:250])
        if not post_id:
            break
        time.sleep(15)
        d = zernio("GET", f"posts/{post_id}")
    usuario = _TIKTOK.get("usuario")
    return (f"enviada (TikTok la está procesando; sale en https://www.tiktok.com/@{usuario.lstrip('@')})"
            if usuario else "enviada (TikTok la está procesando)")


def publicar_noticia(ruta_img, ruta_video, texto, historial, titulo=None):
    """Publica la imagen y el reel en Facebook e Instagram. Devuelve (líneas para Telegram, datos)."""
    lineas, info = [], {}
    try:
        preparar_meta()
    except Exception as e:  # noqa: BLE001
        return [f"⚠️ No se publicó en Facebook ni en Instagram: {str(e)[:250]}"], info
    hace24 = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)
    reels_fb = sum(1 for h in historial if h.get("fb_reel") and dt.datetime.fromisoformat(h["fecha"]) > hace24)
    cupo_ig = cupo_instagram()

    # Imagen
    foto_id = None
    try:
        with open(ruta_img, "rb") as f:
            foto_id, url = publicar_facebook(f.read(), texto)
        lineas.append(f"🖼️ Imagen en Facebook: {url}")
        info["fb_img"] = True
    except Exception as e:  # noqa: BLE001
        log(f"  imagen en Facebook falló: {e}")
        lineas.append(f"⚠️ Imagen en Facebook no salió: {str(e)[:250]}")
    reserva = 1 if ruta_video else 0  # se guarda cupo para el reel
    if foto_id and cupo_ig > reserva:
        try:
            lineas.append(f"🖼️ Imagen en Instagram: {publicar_instagram(url_foto_facebook(foto_id), texto)}")
            cupo_ig -= 1
            info["ig_img"] = True
        except Exception as e:  # noqa: BLE001
            log(f"  imagen en Instagram falló: {e}")
            lineas.append(f"⚠️ Imagen en Instagram no salió: {str(e)[:250]}")
    elif foto_id:
        lineas.append("⏸️ Imagen en Instagram: no se subió para no pasar el límite de 50 publicaciones al día.")

    # Imagen en TikTok (como foto)
    if tiktok_activo() and TIKTOK_EN_RONDA[0] >= TIKTOK_POR_RONDA:
        lineas.append("⏸️ TikTok: en cada ronda sube solo la noticia más importante, para repartirlas por todo el día.")
    elif tiktok_activo():
        tiktoks = sum(1 for h in historial if h.get("tiktok") and dt.datetime.fromisoformat(h["fecha"]) > hace24)
        if tiktoks < LIMITE_TIKTOK:
            try:
                with open(ruta_img, "rb") as f:
                    lineas.append(f"🎵 Imagen en TikTok: {publicar_tiktok(f.read(), texto, titulo)}")
                info["tiktok"] = True
                TIKTOK_EN_RONDA[0] += 1
            except Exception as e:  # noqa: BLE001
                log(f"  TikTok falló: {e}")
                lineas.append(f"⚠️ Imagen en TikTok no salió: {str(e)[:250]}")
        else:
            lineas.append(f"⏸️ TikTok: ya salieron {LIMITE_TIKTOK} en las últimas 24 horas, que es lo más que TikTok deja.")

    # Reel
    if ruta_video:
        with open(ruta_video, "rb") as f:
            video = f.read()
        if reels_fb < LIMITE_REELS_FB - 1:
            try:
                lineas.append(f"🎬 Reel en Facebook: {publicar_facebook_reel(video, texto)}")
                info["fb_reel"] = True
            except Exception as e:  # noqa: BLE001
                log(f"  reel en Facebook falló: {e}")
                lineas.append(f"⚠️ Reel en Facebook no salió: {str(e)[:250]}")
        else:
            lineas.append("⏸️ Reel en Facebook: se llegó al límite de 30 reels al día.")
        if cupo_ig > 0:
            try:
                lineas.append(f"🎬 Reel en Instagram: {publicar_instagram_reel(video, texto)}")
                info["ig_reel"] = True
            except Exception as e:  # noqa: BLE001
                log(f"  reel en Instagram falló: {e}")
                lineas.append(f"⚠️ Reel en Instagram no salió: {str(e)[:250]}")
        else:
            lineas.append("⏸️ Reel en Instagram: se llegó al límite de 50 publicaciones al día.")
    return lineas, info


def _responder(cid, msg_id, texto):
    try:
        tg("sendMessage", data={"chat_id": cid, "text": texto, "reply_to_message_id": msg_id,
                                "disable_web_page_preview": True})
    except Exception as e:  # noqa: BLE001
        log(f"  no se pudo responder en Telegram: {e}")


def _quitar_botones(cid, msg_id):
    try:
        tg("editMessageReplyMarkup", data={"chat_id": cid, "message_id": msg_id,
                                           "reply_markup": json.dumps({"inline_keyboard": []})})
    except Exception as e:  # noqa: BLE001
        log(f"  no se pudieron quitar los botones: {e}")


def _leer_botones(cid):
    """Trae los botones tocados y los marca como leídos en Telegram (para no repetirlos nunca)."""
    actualizaciones = tg("getUpdates", data={
        "timeout": 0, "allowed_updates": json.dumps(["message", "callback_query"])})
    if actualizaciones:
        tg("getUpdates", data={"offset": actualizaciones[-1]["update_id"] + 1, "limit": 1, "timeout": 0})
    decisiones = {}
    for u in actualizaciones:
        q = u.get("callback_query")
        if not q or str(q.get("message", {}).get("chat", {}).get("id")) != str(cid):
            continue
        try:
            tg("answerCallbackQuery", data={"callback_query_id": q["id"]})
        except Exception:  # noqa: BLE001
            pass
        decisiones[q["message"]["message_id"]] = (q.get("data") or "", q["message"])  # vale el último
    return decisiones


def procesar_aprobaciones(cid):
    """Publica lo que aprobaste con los botones de Telegram."""
    decisiones = _leer_botones(cid)
    pendientes = _leer_json(PENDIENTES, [])
    ahora = dt.datetime.now(dt.timezone.utc)
    publicadas = 0
    if decisiones:
        log(f"Revisando {len(decisiones)} botón(es) tocado(s)…")

    for msg_id, (dato, msg) in decisiones.items():
        accion, _, pid = dato.partition(":")
        if msg.get("video") or msg.get("photo"):  # el botón está en la imagen o el reel mismo
            media, texto = msg, msg.get("caption") or ""
        else:
            media, texto = msg.get("reply_to_message") or {}, msg.get("text") or ""
        file_id, es_video = None, False
        if media.get("video"):
            file_id, es_video = media["video"]["file_id"], True
        elif media.get("photo"):
            file_id = media["photo"][-1]["file_id"]
        elif pid:  # botones de la versión anterior del bot
            viejo = next((p for p in pendientes if p.get("id") == pid), None)
            if viejo:
                file_id, es_video, texto = viejo["file_id"], viejo.get("tipo") == "video", viejo["pie"]
        pendientes = [p for p in pendientes if p.get("msg_id") != msg_id and (not pid or p.get("id") != pid)]
        _guardar_json(PENDIENTES, pendientes)

        if accion == "d":
            _quitar_botones(cid, msg_id)
            _responder(cid, msg_id, "❌ Descartada.")
            continue
        if accion not in ("fi", "f"):
            continue
        if not file_id or not texto:
            _quitar_botones(cid, msg_id)
            _responder(cid, msg_id, "⚠️ No encontré el video de esta noticia, así que no la publiqué. "
                                    "Si la quieres, súbela a mano.")
            continue
        if ahora - dt.datetime.fromtimestamp(msg.get("date", ahora.timestamp()), dt.timezone.utc) > dt.timedelta(hours=HORAS_VIEJA):
            _quitar_botones(cid, msg_id)
            _responder(cid, msg_id, f"⌛ Esta noticia tiene más de {HORAS_VIEJA} horas; no la publiqué para no subir algo viejo.")
            continue

        try:
            preparar_meta()
            archivo = bajar_de_telegram(file_id)
            if es_video:
                url_fb = publicar_facebook_reel(archivo, texto)
            else:
                foto_id, url_fb = publicar_facebook(archivo, texto)
        except Exception as e:  # noqa: BLE001
            log(f"  Facebook falló: {e}")
            _responder(cid, msg_id, f"⚠️ No se pudo publicar en Facebook: {str(e)[:300]}\n\n"
                                    "Toca otra vez el botón para reintentar en la próxima ronda.")
            continue
        _quitar_botones(cid, msg_id)  # ya salió: sin botones, para que no se publique doble
        lineas = [f"✅ Publicada en Facebook: {url_fb}"]
        if accion == "fi":
            try:
                url_ig = (publicar_instagram_reel(archivo, texto) if es_video
                          else publicar_instagram(url_foto_facebook(foto_id), texto))
                lineas.append(f"✅ Publicada en Instagram: {url_ig}")
            except Exception as e:  # noqa: BLE001
                log(f"  Instagram falló: {e}")
                lineas.append(f"⚠️ En Instagram no salió: {str(e)[:300]}")
        _responder(cid, msg_id, "\n".join(lineas))
        publicadas += 1
        log("  publicada")

    # a las que nadie tocó en 12 horas se les quitan los botones
    quedan = []
    for p in pendientes:
        try:
            vieja = ahora - dt.datetime.fromisoformat(p["fecha"]) > dt.timedelta(hours=HORAS_VENCE)
        except (KeyError, ValueError):
            vieja = True
        if vieja and p.get("msg_id"):
            _quitar_botones(cid, p["msg_id"])
        elif not vieja:
            quedan.append(p)
    _guardar_json(PENDIENTES, quedan)
    return publicadas


# ----------------------------------------------------------------------------- ronda

def ronda(cantidad, sin_enviar=False, solo_publicar=False):
    TIKTOK_EN_RONDA[0] = 0
    os.makedirs(SALIDA, exist_ok=True)
    inicio = time.time()
    cid = None if sin_enviar else chat_id()  # primero: si no hay chat, no se gasta nada
    if cid and meta_activo():
        try:
            procesar_aprobaciones(cid)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            tg("sendMessage", data={"chat_id": cid, "text": f"⚠️ Error al revisar las aprobaciones: {str(e)[:300]}"})
    if solo_publicar:
        log("Solo se publicaron las aprobadas (no se buscaron noticias nuevas).")
        return []
    historial = cargar_historial()
    urls_publicadas = {u for h in historial for u in h.get("urls", [])}

    log("Leyendo medios…")
    items = leer_medios(urls_publicadas)
    if not items:
        raise RuntimeError("No se pudo leer ningún medio.")

    MOTIVOS.clear()
    log(f"Escogiendo noticias entre {len(items)} titulares…")
    candidatas = seleccionar(items, historial, cantidad)
    log(f"  {len(candidatas)} candidatas ({time.time() - inicio:.0f} s)")

    # fotos de los últimos 3 días: no se repiten (los medios usan fotos de archivo para varias noticias)
    hace3 = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=3)
    recientes = [h for h in historial if dt.datetime.fromisoformat(h["fecha"]) > hace3]
    usadas = {"urls": {h["foto"] for h in recientes if h.get("foto")},
              "huellas": {h["huella"] for h in recientes if h.get("huella")}}

    hechas = []
    for noticia in candidatas:
        if len(hechas) >= cantidad:
            break
        if time.time() - inicio > LIMITE_SEGUNDOS:
            log("\nSe acabó el tiempo de esta ronda; lo demás queda para la próxima.")
            break
        log(f"\n→ {noticia['tema']}")
        directos = [g for g in noticia["grupo"] if g["directo"]][:4]
        with ThreadPoolExecutor(max_workers=4) as ex:
            leidos = list(ex.map(leer_articulo, [g["link"] for g in directos]))
        articulos = [{**g, **art} for g, art in zip(directos, leidos)]
        if not any(len(a["texto"]) >= 300 for a in articulos):
            log("    sin texto suficiente, se salta")
            contar("no se pudo leer el artículo")
            continue

        fotos = [(a["imagen"], a["medio"], a["link"]) for a in articulos if a.get("imagen")]
        fotos += [(u, a["medio"], a["link"]) for a in articulos for u in a.get("imagenes", [])]
        n = len(hechas) + 1
        ruta_foto, medio_foto, url_foto, huella_foto = buscar_foto(
            fotos, directos[0]["titulo"], os.path.join(SALIDA, f"foto{n}.jpg"), usadas)
        if not ruta_foto:
            log("    sin foto limpia (o solo fotos ya usadas), se salta")
            contar("sin foto limpia")
            continue
        usadas["urls"].add(url_foto)
        usadas["huellas"].add(huella_foto)

        try:
            nota = redactar(noticia, articulos)
        except ErrorGemini as e:
            log(f"    no se pudo redactar: {e}")
            contar("Gemini no pudo redactarla")
            continue

        # «ÚLTIMO MINUTO» solo si algún medio la publicó en las últimas 2 horas
        limite = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)
        if not any(g["fecha"] and g["fecha"] > limite for g in noticia["grupo"]):
            nota["urgente"] = False

        # Sin crédito de la foto en la imagen ni en el texto (Carlos lo pone a mano en sus estados)
        log(f"    foto de: {medio_foto}")

        ruta_img = os.path.join(SALIDA, f"noticia{n}.jpg")
        ca_render.render(Namespace(
            titulo=nota["titulo"], categoria=nota["categoria"], foto=ruta_foto, foco=0.5,
            logo=None, sin_logo=False, alerta=nota["alerta"], urgente=nota["urgente"],
            credito=None, dato=None, dato_sub=None, salida=ruta_img))
        ruta_video, dur = None, 0  # Código Actual publica solo la imagen
        with open(os.path.join(SALIDA, f"noticia{n}.txt"), "w", encoding="utf-8") as f:
            f.write(nota["titulo_limpio"] + "\n\n" + nota["pie"] + "\n\nGUION:\n" + nota["guion"] + "\n")
        log(f"    ✔ {nota['titulo_limpio']} ({time.time() - inicio:.0f} s)")
        hechas.append((noticia, nota, ruta_img, articulos))

        # Se manda enseguida, sin esperar a la otra noticia
        if not sin_enviar:
            enviados = enviar(cid, nota, n, ruta_img, ruta_video, dur)
            publicado = {}
            if meta_activo() and not APROBAR:
                log("    publicando en Facebook e Instagram…")
                lineas, publicado = publicar_noticia(ruta_img, ruta_video, nota["pie"], historial,
                                                     nota.get("titulo_limpio"))
                _responder(cid, enviados[0]["message_id"], "\n".join(lineas))
            historial.append({
                **publicado,
                "fecha": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "tema": noticia["tema"], "titulo": nota["titulo_limpio"],
                "urls": [g["link"] for g in noticia["grupo"] if g["directo"]],
                "foto": url_foto, "huella": huella_foto, "figuras": noticia.get("figuras", []),
            })
            guardar_historial(historial)

    if not hechas and not sin_enviar:
        directos = sum(1 for i in items if i["directo"])
        detalle = "\n".join(f"• {k}: {v}" for k, v in sorted(MOTIVOS.items(), key=lambda x: -x[1]))
        tg("sendMessage", data={"chat_id": cid, "text":
            f"{MARCA} · ronda de las {ahora_rd().strftime('%I:%M %p')}: no encontré noticias nuevas "
            "confirmadas en 2 medios y con foto limpia. Pruebo otra vez en la próxima ronda.\n\n"
            f"Leí {directos} titulares nuevos."
            + (f" Noticias descartadas y por qué:\n{detalle}" if detalle else
               " Ninguna noticia salió en 2 medios a la vez.")})
    if not sin_enviar:
        guardar_historial(historial)
    log(f"\nListo: {len(hechas)} noticia(s) en {time.time() - inicio:.0f} s.")
    return hechas


def main():
    p = argparse.ArgumentParser(description="Ronda de noticias de Código Actual TV")
    p.add_argument("--cantidad", type=int, default=int(os.getenv("CANTIDAD", "1") or 1))
    p.add_argument("--sin-enviar", action="store_true", help="prueba: guarda en salida/ y no manda a Telegram")
    p.add_argument("--solo-publicar", action="store_true",
                   default=os.getenv("SOLO_PUBLICAR", "").lower() == "true",
                   help="solo publica las noticias ya aprobadas, sin buscar nuevas")
    a = p.parse_args()
    try:
        ronda(a.cantidad, a.sin_enviar, a.solo_publicar)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        if not a.sin_enviar and os.getenv("TELEGRAM_TOKEN"):
            try:
                tg("sendMessage", data={"chat_id": chat_id(), "text": f"⚠️ El bot de {MARCA} tuvo un error en esta ronda: {str(e)[:300]}"})
            except Exception:  # noqa: BLE001
                pass
        sys.exit(1)


if __name__ == "__main__":
    main()
