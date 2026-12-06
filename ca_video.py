#!/usr/bin/env python3
"""Reel de noticia de Código Actual TV (1080x1920, estilo noticiero).

- Arriba: la foto de la noticia con un zoom lento.
- Logo de Código Actual TV arriba a la derecha.
- Subtítulos de la narración sobre la parte baja de la foto.
- Franja azul con la pestaña de categoría y el título (blanco + amarillo).
- Voz: es-MX-JorgeNeural (Microsoft, español latino neutro). Si falla, voz de Gemini.
  Si fallan las dos, el video sale sin voz y con subtítulos a ritmo de lectura.

Los textos importantes quedan dentro de la zona segura de Reels (lejos de los botones de la
derecha y del texto de abajo).
"""
import asyncio
import base64
import os
import re
import subprocess
import tempfile
import wave

import requests
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

import ca_render as R

W, H = 1080, 1920
FPS = 30
FOTO_H = 1150             # alto de la zona de la foto
MARGEN_DER = 170          # zona de los botones de Reels a la derecha
VOZ = os.getenv("VOZ", "").strip() or "es-MX-JorgeNeural"
VOCES_GEMINI = ["gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts"]
MAX_SEG = 31.0


def log(*a):
    print(*a, flush=True)


def duracion(ruta):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", ruta], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


# ----------------------------------------------------------------------------- voz

async def _edge(texto, ruta, velocidad):
    import edge_tts
    try:
        com = edge_tts.Communicate(texto, VOZ, rate=velocidad, boundary="WordBoundary")
    except TypeError:  # versiones viejas de edge-tts
        com = edge_tts.Communicate(texto, VOZ, rate=velocidad)
    palabras = []
    with open(ruta, "wb") as f:
        async for ch in com.stream():
            if ch["type"] == "audio":
                f.write(ch["data"])
            elif ch["type"] == "WordBoundary":
                ini = ch["offset"] / 1e7
                palabras.append((ch["text"], ini, ini + ch["duration"] / 1e7))
    return palabras


def voz_emilio(texto, ruta):
    """Devuelve la lista de palabras con sus tiempos (puede venir vacía)."""
    palabras = asyncio.run(_edge(texto, ruta, "+6%"))
    if duracion(ruta) > MAX_SEG:  # muy largo: se lee un poco más rápido
        palabras = asyncio.run(_edge(texto, ruta, "+18%"))
    if os.path.getsize(ruta) < 2000:
        raise RuntimeError("la voz de Microsoft no devolvió audio")
    return palabras


def voz_gemini(texto, ruta_wav):
    clave = os.environ["GEMINI_API_KEY"]
    ultimo = ""
    for modelo in VOCES_GEMINI:
        cuerpo = {
            "contents": [{"parts": [{"text": "Lee esta noticia como un presentador de noticiero "
                                             "internacional en español latino neutro, con ritmo ágil y tono serio:\n\n" + texto}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": "Charon"}}},
            },
        }
        r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent",
                          json=cuerpo, timeout=(10, 120),
                          headers={"x-goog-api-key": clave, "Content-Type": "application/json"})
        if r.status_code != 200:
            ultimo = f"{modelo} HTTP {r.status_code}: {r.text[:150]}"
            continue
        try:
            datos = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]["data"]
        except (KeyError, IndexError, ValueError):
            ultimo = f"{modelo}: respuesta sin audio"
            continue
        with wave.open(ruta_wav, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(base64.b64decode(datos))
        return
    raise RuntimeError(f"voz de Gemini: {ultimo}")


def tiempos_aproximados(texto, total, inicio=0.15):
    """Reparte las palabras en el tiempo según su largo (cuando no hay tiempos exactos)."""
    palabras = texto.split()
    pesos = [len(p) + 2 for p in palabras]
    escala = (total - inicio - 0.2) / max(1, sum(pesos))
    t, out = inicio, []
    for p, w in zip(palabras, pesos):
        out.append((p, t, t + w * escala))
        t += w * escala
    return out


def preparar_voz(texto, carpeta):
    """Devuelve (ruta_audio o None, palabras con tiempos, duración del video)."""
    mp3 = os.path.join(carpeta, "voz.mp3")
    try:
        palabras = voz_emilio(texto, mp3)
        dur = duracion(mp3)
        if not palabras:
            palabras = tiempos_aproximados(texto, dur)
        log(f"    voz: {VOZ} ({dur:.1f} s)")
        return mp3, palabras, dur + 0.8
    except Exception as e:  # noqa: BLE001
        log(f"    voz de Microsoft falló: {e}")
    wav = os.path.join(carpeta, "voz.wav")
    try:
        voz_gemini(texto, wav)
        dur = duracion(wav)
        log(f"    voz: Gemini ({dur:.1f} s)")
        return wav, tiempos_aproximados(texto, dur), dur + 0.8
    except Exception as e:  # noqa: BLE001
        log(f"    voz de Gemini falló: {e}")
    dur = min(30.0, max(15.0, len(texto.split()) / 2.6))
    log("    sin voz: subtítulos a ritmo de lectura")
    return None, tiempos_aproximados(texto, dur), dur


# ----------------------------------------------------------------------------- capas

def _cubrir(img, w, h, fx=0.5, fy=0.4):
    iw, ih = img.size
    e = max(w / iw, h / ih)
    img = img.resize((max(w, round(iw * e)), max(h, round(ih * e))), Image.LANCZOS)
    x = int((img.width - w) * fx)
    y = int((img.height - h) * fy)
    return img.crop((x, y, x + w, y + h))


def capa_fondo(foto):
    fondo = _cubrir(foto, W, H).filter(ImageFilter.GaussianBlur(40))
    return ImageEnhance.Brightness(fondo).enhance(0.35)


def capa_franja(titulo, categoria, alerta):
    """Franja negra con categoría y título + logo. Devuelve (RGBA del cuadro completo, alto de la franja)."""
    R.asegurar_fuentes()
    capa = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    toks = R.tokens(titulo)
    margen_x = 66
    ancho = W - margen_x - MARGEN_DER
    sirena = Image.open(os.path.join(R.FD, "sirena.png")).convert("RGBA") if alerta else None
    for tam in range(56, 30, -2):
        f = R.fuente("Montserrat.ttf", tam, 720)
        trk = tam * 0.085
        em = int(tam * 1.05) if sirena else 0
        lineas = R.maquetar(toks, f, trk, ancho, em + (tam * 0.45 if sirena else 0))
        if len(lineas) <= (3 if tam > 46 else 4):
            break
    alto_linea = int(tam * 1.38)
    banda_alto = 52 + alto_linea * len(lineas) + 40
    y0 = FOTO_H

    capa.alpha_composite(R.banda_reel(W, banda_alto), (0, y0))

    # pestaña de categoría
    fc = R.fuente("Montserrat.ttf", 26, 800)
    d = R.pestana_reel(capa, margen_x, y0 - 22, categoria.upper(), fc, 44, 14, 37)

    # título
    y = y0 + 50
    asc = f.getbbox("H")
    for i, linea in enumerate(lineas):
        x = margen_x
        if i == 0 and sirena:
            s = sirena.resize((em, em), Image.LANCZOS)
            capa.alpha_composite(s, (int(x), int(y + asc[1] + (asc[3] - asc[1]) / 2 - em / 2)))
            d = ImageDraw.Draw(capa)
            x += em + tam * 0.45
        for j, (w, c, pg) in enumerate(linea):
            if j > 0:
                x += trk if pg else f.getlength(" ") + 2 * trk
            x = R.dibujar_txt(d, x, y, w, f, c, trk) - trk
        y += alto_linea

    # logo arriba a la derecha (debajo de la barra de Reels)
    ruta_logo = os.path.join(R.AQUI, "logo_ca.png")
    if os.path.exists(ruta_logo):
        lg = Image.open(ruta_logo).convert("RGBA")
        lg.thumbnail((190, 190), Image.LANCZOS)
        marco = Image.new("RGBA", (lg.width + 16, lg.height + 16), (0, 0, 0, 0))
        marco.alpha_composite(lg, (8, 8))
        alfa = marco.split()[3].filter(ImageFilter.MaxFilter(7))
        borde = Image.new("RGBA", marco.size, (255, 255, 255, 0))
        borde.putalpha(alfa)
        pos = (W - 60 - marco.width, 150)
        sombra = Image.new("RGBA", capa.size, (0, 0, 0, 0))
        sombra.paste(Image.new("RGBA", marco.size, (0, 0, 0, 150)), (pos[0] + 3, pos[1] + 5), alfa)
        capa = Image.alpha_composite(capa, sombra.filter(ImageFilter.GaussianBlur(6)))
        capa.alpha_composite(borde, pos)
        capa.alpha_composite(marco, pos)
    return capa, banda_alto


def grupos_subtitulos(palabras, max_palabras=5, max_letras=30):
    grupos, act = [], []
    for p in palabras:
        texto_act = " ".join(x[0] for x in act + [p])
        if act and (len(act) >= max_palabras or len(texto_act) > max_letras):
            grupos.append(act)
            act = []
        act.append(p)
        if p[0].endswith((".", "?", "!", ":")):
            grupos.append(act)
            act = []
    if act:
        grupos.append(act)
    out = []
    for i, g in enumerate(grupos):
        ini = g[0][1]
        fin = grupos[i + 1][0][1] if i + 1 < len(grupos) else g[-1][2] + 0.4
        out.append((" ".join(x[0] for x in g), ini, max(fin, ini + 0.3)))
    return out


def capa_subtitulo(texto):
    """Subtítulo pequeño con caja oscura semitransparente. Devuelve RGBA recortado."""
    f = R.fuente("Montserrat.ttf", 46, 700)
    ancho_max = W - 2 * 110
    palabras, lineas, act = texto.split(), [], ""
    for p in palabras:
        prueba = (act + " " + p).strip()
        if act and f.getlength(prueba) > ancho_max:
            lineas.append(act)
            act = p
        else:
            act = prueba
    if act:
        lineas.append(act)
    alto_l = 60
    w_txt = max(f.getlength(l) for l in lineas)
    cw, ch = int(w_txt + 56), int(alto_l * len(lineas) + 28)
    img = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, cw - 1, ch - 1], radius=18, fill=(0, 0, 0, 165))
    for i, l in enumerate(lineas):
        d.text(((cw - f.getlength(l)) / 2, 12 + i * alto_l), l, font=f, fill=(255, 255, 255, 255))
    return img


# ----------------------------------------------------------------------------- video

def render_reel(foto_path, titulo, categoria, alerta, guion, salida, foco=(0.5, 0.4)):
    """Arma el reel. Devuelve (ruta, duración en segundos)."""
    foto = Image.open(foto_path).convert("RGB")
    with tempfile.TemporaryDirectory() as tmp:
        audio, palabras, dur = preparar_voz(guion, tmp)
        n_frames = int(dur * FPS)

        fondo = capa_fondo(foto)
        franja, _ = capa_franja(titulo, categoria, alerta)
        franja_rgb, franja_alfa = franja.convert("RGB"), franja.split()[3]
        # foto grande para el zoom suave (sin saltos)
        grande = _cubrir(foto, int(W * 1.2), int(FOTO_H * 1.2), *foco)
        subs = [(capa_subtitulo(t), ini, fin) for t, ini, fin in grupos_subtitulos(palabras)]

        cmd = ["ffmpeg", "-y", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-"]
        if audio:
            cmd += ["-i", audio]
        else:
            cmd += ["-f", "lavfi", "-t", f"{dur:.2f}", "-i", "anullsrc=r=48000:cl=stereo"]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-g", str(FPS * 2), "-keyint_min", str(FPS * 2), "-sc_threshold", "0",
                "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                "-t", f"{dur:.2f}", "-movflags", "+faststart", salida]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

        gw, gh = grande.size
        for i in range(n_frames):
            t = i / FPS
            z = 1.0 + 0.12 * (i / max(1, n_frames - 1))    # zoom de 1.00 a 1.12
            vw, vh = gw / 1.2 * (1.2 / z), gh / 1.2 * (1.2 / z)
            x0 = (gw - vw) / 2
            y0 = (gh - vh) / 2
            frame = fondo.copy()
            frame.paste(grande.resize((W, FOTO_H), Image.BILINEAR, box=(x0, y0, x0 + vw, y0 + vh)), (0, 0))
            frame.paste(franja_rgb, (0, 0), franja_alfa)
            for img, ini, fin in subs:
                if ini <= t < fin:
                    frame.paste(img, ((W - img.width) // 2, FOTO_H - 60 - img.height), img)
                    break
            proc.stdin.write(frame.tobytes())
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("ffmpeg no pudo armar el video")

    # Telegram solo deja bajar archivos de hasta 20 MB
    if os.path.getsize(salida) > 18_000_000:
        tmp_out = salida + ".tmp.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", salida, "-c:v", "libx264", "-preset",
                        "veryfast", "-crf", "28", "-g", str(FPS * 2), "-c:a", "copy",
                        "-movflags", "+faststart", tmp_out], check=True)
        os.replace(tmp_out, salida)
    return salida, dur


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--foto", required=True)
    p.add_argument("--titulo", required=True)
    p.add_argument("--categoria", default="NACIONALES")
    p.add_argument("--alerta", action="store_true")
    p.add_argument("--guion", required=True)
    p.add_argument("--salida", default="reel.mp4")
    a = p.parse_args()
    print(render_reel(a.foto, a.titulo, a.categoria, a.alerta, a.guion, a.salida))
