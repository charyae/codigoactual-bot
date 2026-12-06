"""Saca las estadísticas de Código Actual TV (Facebook e Instagram) con el token del bot y las guarda en
estado/estadisticas.json, para analizar el público (países, ciudades, edades) y qué temas funcionan.

Prueba cada métrica por separado: Meta cambia o retira métricas seguido, y si una falla se anota el
error en vez de parar todo.
"""
import datetime as dt
import json
import os
import time

import requests

GRAPH = "https://graph.facebook.com/v27.0"
TOKEN = os.environ["META_PAGE_TOKEN"].strip()
PAGE = os.getenv("META_PAGE_ID", "").strip()  # si falta, se saca del token de la página
IG = os.getenv("META_IG_ID", "").strip()
TOKEN_PAGINA = os.getenv("META_TOKEN_PAGINA", "").strip() or TOKEN
DIAS = int(os.getenv("DIAS", "90") or 90)
SALIDA = os.path.join("estado", "estadisticas.json")
errores = []


def g(ruta, **params):
    params["access_token"] = TOKEN
    url = ruta if ruta.startswith("http") else f"{GRAPH}/{ruta}"
    for intento in range(3):
        r = requests.get(url, params=params if not ruta.startswith("http") else None, timeout=60)
        try:
            d = r.json()
        except ValueError:
            d = {"error": {"message": f"HTTP {r.status_code}"}}
        if "error" in d:
            e = d["error"]
            if e.get("code") in (4, 17, 32, 613) and intento < 2:  # límite de llamadas: esperar
                time.sleep(30)
                continue
            raise RuntimeError(f"{e.get('message')} (código {e.get('code')})")
        return d
    return {}


def probar(nombre, ruta, **params):
    try:
        return g(ruta, **params)
    except Exception as e:  # noqa: BLE001
        errores.append({"que": nombre, "error": str(e)[:300]})
        return None


def paginar(ruta, tope, **params):
    datos, d = [], probar(ruta, ruta, **params)
    while d:
        datos += d.get("data", [])
        sig = (d.get("paging") or {}).get("next")
        if not sig or len(datos) >= tope:
            break
        d = probar(ruta + " (página)", sig)
    return datos


try:
    yo = g("me", fields="id,name")
    print(f"el token es de: {yo.get('name')} ({yo.get('id')})", flush=True)
    permisos = g("me/permissions").get("data", [])
    print("permisos:", ", ".join(p["permission"] for p in permisos if p.get("status") == "granted"), flush=True)
except Exception as e:  # noqa: BLE001
    print(f"me: {e}", flush=True)

# Si el token guardado es de USUARIO, se saca de él el token de la PÁGINA (Facebook pide token de página
# para sus estadísticas; Instagram acepta los dos).
try:
    for cuenta in g("me/accounts", fields="id,access_token").get("data", []):
        if cuenta.get("id") == PAGE and cuenta.get("access_token"):
            TOKEN = cuenta["access_token"]
            print("usando el token de la página", flush=True)
            break
except Exception as e:  # noqa: BLE001  (ya era token de página)
    print(f"me/accounts: {e}", flush=True)

if not PAGE or not IG:
    try:
        _t, TOKEN = TOKEN, TOKEN_PAGINA
        PAGE = PAGE or g("me", fields="id")["id"]
        IG = IG or (g(PAGE, fields="instagram_business_account").get("instagram_business_account") or {}).get("id", "")
        TOKEN = _t
        print(f"página {PAGE} · instagram {IG}", flush=True)
    except Exception as e:  # noqa: BLE001
        raise SystemExit(f"no se pudo saber de qué página es el token: {e}")
    # con la página ya sabida, se busca su token dentro del token de usuario (si lo es)
    try:
        for cuenta in g("me/accounts", fields="id,access_token").get("data", []):
            if cuenta.get("id") == PAGE and cuenta.get("access_token"):
                TOKEN = cuenta["access_token"]
                print("usando el token de la página", flush=True)
                break
    except Exception:  # noqa: BLE001
        pass

hasta = dt.datetime.now(dt.timezone.utc)
desde = hasta - dt.timedelta(days=DIAS)
r = {"generado": hasta.isoformat(timespec="seconds"), "dias": DIAS, "facebook": {}, "instagram": {}}

# ------------------------------------------------------------------ Facebook: página
fb = r["facebook"]
fb["pagina"] = probar("página", PAGE, fields="name,followers_count,fan_count,category,country_page_likes")
fb["insights"] = {}
hace28 = int((hasta - dt.timedelta(days=28)).timestamp())
for m, periodo in [("page_fans_country", "lifetime"), ("page_fans_city", "lifetime"),
                   ("page_fans_gender_age", "lifetime"), ("page_follows", "day"),
                   ("page_daily_follows_unique", "day"), ("page_daily_unfollows_unique", "day"),
                   ("page_media_view", "day"), ("page_total_media_view_unique", "day"),
                   ("page_impressions_unique", "day"), ("page_post_engagements", "day"),
                   ("page_video_views", "day"), ("page_views_total", "day")]:
    d = probar(f"fb {m}", f"{PAGE}/insights", metric=m, period=periodo,
               since=hace28, until=int(hasta.timestamp()))
    if d:
        fb["insights"][m] = d.get("data", [])

# publicaciones (imágenes, álbumes, videos) con reacciones, comentarios y compartidos
posts = paginar(f"{PAGE}/posts", 600, limit=100, since=int(desde.timestamp()),
                fields="id,message,created_time,permalink_url,status_type,shares,"
                       "reactions.summary(total_count).limit(0),comments.summary(total_count).limit(0)")
def metricas_validas(ruta_de, candidatas, muestra):
    """Meta cambia los nombres de las métricas seguido y, si una no existe, rechaza el pedido completo: se
    prueba cada una con una publicación y se usan solo las que acepta."""
    validas = []
    for m in candidatas:
        for obj in muestra[:2]:
            try:
                g(ruta_de(obj), metric=m)
                validas.append(m)
                break
            except Exception:  # noqa: BLE001
                continue
    print(f"  métricas que acepta Meta: {', '.join(validas) or 'ninguna'}", flush=True)
    return validas


def con_insights(items, ruta_de, metricas, nombre):
    if not metricas or not items:
        return
    for x in items:
        d = probar(nombre, ruta_de(x), metric=",".join(metricas))
        if d:
            x["insights"] = {m["name"]: (m.get("values") or [{}])[0].get("value") for m in d.get("data", [])}


M_POST = ["post_media_view", "post_total_media_view_unique", "post_impressions_unique",
          "post_impressions_organic_unique", "post_clicks", "post_reactions_by_type_total"]
validas_post = metricas_validas(lambda p: f"{p['id']}/insights", M_POST, posts)
con_insights(posts, lambda p: f"{p['id']}/insights", validas_post, "fb post insights")
fb["posts"] = posts

# reels de Facebook
reels = paginar(f"{PAGE}/video_reels", 400, limit=100,
                fields="id,description,created_time,permalink_url,length")
reels = [x for x in reels if x.get("created_time", "") >= desde.strftime("%Y-%m-%d")]
M_REEL = ["blue_reels_play_count", "fb_reels_total_plays", "fb_reels_replay_count", "post_video_followers",
          "post_video_avg_time_watched", "post_video_view_time", "post_impressions_unique", "post_media_view",
          "post_video_social_actions", "post_video_likes_by_reaction_type"]
validas_reel = metricas_validas(lambda v: f"{v['id']}/video_insights", M_REEL, reels)
con_insights(reels, lambda v: f"{v['id']}/video_insights", validas_reel, "fb reel insights")
fb["reels"] = reels

# ------------------------------------------------------------------ Instagram
ig = r["instagram"]
ig["cuenta"] = probar("ig cuenta", IG, fields="username,followers_count,follows_count,media_count")
ig["publico"] = {}
for m in ("follower_demographics", "engaged_audience_demographics", "reached_audience_demographics"):
    for corte in ("country", "city", "age", "gender"):
        extra = {} if m == "follower_demographics" else {"timeframe": "this_month"}
        d = probar(f"ig {m} {corte}", f"{IG}/insights", metric=m, period="lifetime",
                   metric_type="total_value", breakdown=corte, **extra)
        if d:
            ig["publico"][f"{m}_{corte}"] = d.get("data", [])
d = probar("ig alcance", f"{IG}/insights", metric="reach,views,accounts_engaged,follows_and_unfollows",
           period="day", metric_type="total_value",
           since=hace28, until=int(hasta.timestamp()))
if d:
    ig["cuenta_28_dias"] = d.get("data", [])

media = paginar(f"{IG}/media", 500, limit=100,
                fields="id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count")
media = [x for x in media if x.get("timestamp", "") >= desde.strftime("%Y-%m-%d")]
for x in media:
    metr = "reach,views,shares,saved,total_interactions"
    if x.get("media_product_type") == "REELS":
        metr += ",ig_reels_avg_watch_time"
    d = probar("ig media insights", f"{x['id']}/insights", metric=metr)
    if d is None:  # una métrica rara puede tumbar todo: se reintenta con lo básico
        d = probar("ig media insights (básico)", f"{x['id']}/insights", metric="reach,shares,saved")
    if d:
        x["insights"] = {m["name"]: (m.get("values") or [{}])[0].get("value") for m in d.get("data", [])}
ig["media"] = media

# errores resumidos (sin repetir el mismo mil veces)
vistos = {}
for e in errores:
    k = (e["que"], e["error"][:120])
    vistos[k] = vistos.get(k, 0) + 1
r["errores"] = [{"que": k[0], "error": k[1], "veces": n} for k, n in vistos.items()]

os.makedirs("estado", exist_ok=True)
with open(SALIDA, "w", encoding="utf-8") as f:
    json.dump(r, f, ensure_ascii=False, indent=1)
print(f"FB: {len(posts)} posts, {len(reels)} reels · IG: {len(media)} publicaciones · "
      f"{len(r['errores'])} tipos de error")
