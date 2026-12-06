"""Reels del noticiero de Código Actual TV con Remotion (carpeta reel/).

Estilo «noticiero urgente»: gancho en el primer segundo, un cambio de imagen cada ~2 segundos,
subtítulos palabra por palabra, la cifra clave en grande y un cierre que empalma con el inicio.
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata

from PIL import Image, ImageEnhance, ImageFilter

import ca_video

AQUI = os.path.dirname(os.path.abspath(__file__))
CARPETA = os.path.join(AQUI, "reel")
MAX_SEG = 20.0          # el reel debe quedar entre 15 y 20 segundos
VELOCIDAD = "+25%"      # locutor más rápido que en el reel viejo
VELOCIDAD_MAX = "+35%"  # si aun así pasa de 20 segundos
PORTADA_SEG = 0.8       # segundo del reel en que el gancho ya está quieto en pantalla: sirve de portada


def log(*a):
    print(*a, flush=True)


def ruta_portada(ruta_video):
    """Saca del reel el cuadro del gancho (PORTADA_SEG) como portada JPG.
    Devuelve la ruta, o None si no se pudo: el reel se publica igual, sin portada propia."""
    if not ruta_video or not os.path.exists(ruta_video):
        return None
    salida = os.path.splitext(ruta_video)[0] + "_portada.jpg"
    try:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(PORTADA_SEG), "-i", ruta_video,
                        "-frames:v", "1", "-q:v", "2", salida], check=True, timeout=60)
    except (subprocess.SubprocessError, OSError) as e:
        log(f"    no se pudo sacar la portada del reel ({e})")
        return None
    return salida if os.path.exists(salida) else None


def disponible():
    """¿Se puede armar el reel? (hay Node en la máquina)"""
    return bool(shutil.which("npx")) and bool(shutil.which("ffmpeg"))


SONIDOS = {
    # golpe del gancho, barrido de cada corte, campanita de la cifra y pulso de fondo (hechos con ffmpeg)
    "impacto.wav": ("aevalsrc='0.9*sin(2*PI*(42+70*exp(-9*t))*t)*exp(-3.5*t)+0.35*(random(0)*2-1)*exp(-28*t)'"
                    ":s=48000:d=1.3", "lowpass=f=4000,alimiter=limit=0.95"),
    "whoosh.wav": ("anoisesrc=d=0.55:c=pink:r=48000:a=0.9",
                   "bandpass=f=1500:width_type=o:w=2.5,afade=t=in:d=0.3:curve=exp,afade=t=out:st=0.3:d=0.25,"
                   "volume=2.2,alimiter=limit=0.9"),
    "ding.wav": ("aevalsrc='0.55*sin(2*PI*1320*t)*exp(-8*t)+0.25*sin(2*PI*1980*t)*exp(-11*t)"
                 "+0.2*sin(2*PI*660*t)*exp(-6*t)':s=48000:d=0.8", "anull"),
    "pulso.wav": ("aevalsrc='0.55*sin(2*PI*(48+110*exp(-30*mod(t,0.5)))*mod(t,0.5))*exp(-10*mod(t,0.5))"
                  "+0.07*(random(0)*2-1)*exp(-70*mod(t+0.25,0.5))+0.05*sin(2*PI*110*t)*(0.6+0.4*sin(2*PI*0.25*t))'"
                  ":s=48000:d=8", "lowpass=f=6000,alimiter=limit=0.9"),
}


def preparar_carpeta():
    """Arma la carpeta reel/ (el proyecto de Remotion) con lo que trae este archivo, el logo y la letra."""
    for ruta, contenido in ARCHIVOS.items():
        destino = os.path.join(CARPETA, ruta)
        os.makedirs(os.path.dirname(destino), exist_ok=True)
        if not os.path.exists(destino) or open(destino, encoding="utf-8").read() != contenido:
            with open(destino, "w", encoding="utf-8") as f:
                f.write(contenido)
    publico = os.path.join(CARPETA, "public")
    os.makedirs(os.path.join(publico, "fonts"), exist_ok=True)
    os.makedirs(os.path.join(publico, "sfx"), exist_ok=True)
    for origen, destino in [("logo_ca.png", "logo_c18.png"), ("ca_fonts/Montserrat.ttf", "fonts/Montserrat.ttf")]:
        if not os.path.exists(os.path.join(publico, destino)):
            shutil.copy(os.path.join(AQUI, origen), os.path.join(publico, destino))
    for nombre, (fuente, filtro) in SONIDOS.items():
        destino = os.path.join(publico, "sfx", nombre)
        if not os.path.exists(destino):
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", fuente, "-af", filtro,
                            "-ac", "2", destino], check=True, timeout=60)


_LISTO = []


def asegurar():
    """Instala Remotion y su navegador la primera vez que hace falta en la ronda."""
    if _LISTO:
        return
    preparar_carpeta()
    if not os.path.isdir(os.path.join(CARPETA, "node_modules", "remotion")):
        log("    instalando Remotion (solo en las rondas con reel)…")
        orden = ["npm", "ci"] if os.path.isfile(os.path.join(CARPETA, "package-lock.json")) else ["npm", "install"]
        r = subprocess.run(orden + ["--no-audit", "--no-fund"], cwd=CARPETA, capture_output=True, text=True,
                           timeout=400)
        if r.returncode != 0:
            raise RuntimeError("no se pudo instalar Remotion: " + (r.stderr or r.stdout)[-400:])
    if not os.getenv("REMOTION_BROWSER") and not shutil.which("google-chrome") and shutil.which("sudo"):
        # librerías que pide el navegador de Remotion en Ubuntu (si la máquina no trae Chrome)
        subprocess.run("sudo apt-get update -qq && sudo apt-get install -y -qq libnss3 libdbus-1-3 libatk1.0-0 libgbm-dev libxrandr2 "
                       "libxkbcommon-dev libxfixes3 libxcomposite1 libxdamage1 libpango-1.0-0 libcairo2 libcups2 "
                       "libatk-bridge2.0-0 && (sudo apt-get install -y -qq libasound2t64 || "
                       "sudo apt-get install -y -qq libasound2)", shell=True, capture_output=True, timeout=300)
    if not os.getenv("REMOTION_BROWSER"):
        r = subprocess.run(["npx", "remotion", "browser", "ensure"], cwd=CARPETA, capture_output=True, text=True,
                           timeout=300)
        if r.returncode != 0:
            raise RuntimeError("no se pudo bajar el navegador de Remotion: " + (r.stderr or r.stdout)[-400:])
    _LISTO.append(True)


# ----------------------------------------------------------------------------- voz

def _norm(t):
    t = unicodedata.normalize("NFD", t.lower())
    return re.sub(r"[^a-z0-9]", "", "".join(c for c in t if unicodedata.category(c) != "Mn"))


def alinear(guion, limites):
    """Pone a cada palabra del guion (con sus puntos y comas) el tiempo que dio la voz."""
    fichas = guion.split()
    tiempos = [None] * len(fichas)
    j, ultimo = 0, None
    for texto, ini, fin in limites:
        n = _norm(texto)
        if not n:
            continue
        hallado = None
        for k in range(j, min(j + 4, len(fichas))):
            f = _norm(fichas[k])
            if f and (f == n or f.startswith(n) or n.startswith(f)):
                hallado = k
                break
        if hallado is None:
            if ultimo is not None:  # la voz partió una palabra en dos (por ejemplo «4.00»)
                tiempos[ultimo][1] = fin
            continue
        tiempos[hallado] = [ini, fin]
        ultimo, j = hallado, hallado + 1
    # las palabras que la voz no marcó se reparten entre sus vecinas
    for k in range(len(fichas)):
        if tiempos[k] is None:
            a = next((tiempos[x][1] for x in range(k - 1, -1, -1) if tiempos[x]), 0.1)
            m = next((x for x in range(k + 1, len(fichas)) if tiempos[x]), None)
            b = tiempos[m][0] if m is not None else a + 0.3 * (len(fichas) - k)
            huecos = (m if m is not None else len(fichas)) - k
            paso = max(0.08, (b - a) / max(1, huecos))
            tiempos[k] = [a, a + paso]
    return [{"t": f, "ini": round(t[0], 3), "fin": round(t[1], 3)} for f, t in zip(fichas, tiempos)]


def preparar_voz(guion, carpeta):
    """Devuelve (archivo de audio, palabras con tiempos, duración de la voz) o lanza error si no hay voz."""
    mp3 = os.path.join(carpeta, "voz.mp3")
    try:
        limites = asyncio.run(ca_video._edge(guion, mp3, VELOCIDAD))
        dur = ca_video.duracion(mp3)
        if dur > MAX_SEG:
            limites = asyncio.run(ca_video._edge(guion, mp3, VELOCIDAD_MAX))
            dur = ca_video.duracion(mp3)
        if os.path.getsize(mp3) < 2000:
            raise RuntimeError("la voz de Microsoft no devolvió audio")
        palabras = alinear(guion, limites) if len(limites) >= len(guion.split()) * 0.6 else []
        if not palabras:
            palabras = [{"t": t, "ini": round(a, 3), "fin": round(b, 3)}
                        for t, a, b in ca_video.tiempos_aproximados(guion, dur)]
        log(f"    voz: {ca_video.VOZ} ({dur:.1f} s)")
        return mp3, palabras, dur
    except Exception as e:  # noqa: BLE001
        log(f"    voz de Microsoft falló: {e}")
    wav = os.path.join(carpeta, "voz.wav")
    ca_video.voz_gemini(guion, wav)  # si también falla, no se hace el reel
    dur = ca_video.duracion(wav)
    log(f"    voz: Gemini ({dur:.1f} s)")
    return wav, [{"t": t, "ini": round(a, 3), "fin": round(b, 3)}
                 for t, a, b in ca_video.tiempos_aproximados(guion, dur)], dur


# ----------------------------------------------------------------------------- fotos

def preparar_foto(img, carpeta, n, fx=0.5, fy=0.4):
    """Guarda la foto (máx. 1600 px) y su fondo borroso ya hecho, que es mucho más rápido de animar."""
    img = img.convert("RGB")
    img.thumbnail((1600, 1600))
    nombre, fondo = f"foto{n}.jpg", f"foto{n}_fondo.jpg"
    img.save(os.path.join(carpeta, nombre), "JPEG", quality=90)
    w, h = img.size
    W, H = 360, 640
    esc = max(W / w, H / h)
    chica = img.resize((int(w * esc) + 1, int(h * esc) + 1))
    x = min(max(int(fx * chica.width - W / 2), 0), chica.width - W)
    y = min(max(int(fy * chica.height - H / 2), 0), chica.height - H)
    chica = chica.crop((x, y, x + W, y + H)).filter(ImageFilter.GaussianBlur(14))
    chica = ImageEnhance.Color(ImageEnhance.Brightness(chica).enhance(0.45)).enhance(1.2)
    chica.save(os.path.join(carpeta, fondo), "JPEG", quality=80)
    return nombre, fondo


# ----------------------------------------------------------------------------- cifra

def momento_cifra(cifra, palabras, dur):
    """Segundo en que el locutor dice la cifra (para que el cartel salga justo ahí)."""
    digitos = re.sub(r"\D", "", cifra.get("valor", ""))
    if digitos:
        for p in palabras:
            d = re.sub(r"\D", "", p["t"])
            if d and (d == digitos or digitos.startswith(d) or d.startswith(digitos)):
                return p["ini"]
    return dur * 0.35


# ----------------------------------------------------------------------------- render

def render(fotos, nota, salida):
    """fotos: lista de (imagen PIL, foco_x, foco_y), la principal primero.
    nota: dict con guion, gancho, categoria, alerta, cifra, claves.
    Devuelve (ruta del video, duración en segundos)."""
    if not disponible():
        raise RuntimeError("falta Node o ffmpeg en la máquina")
    asegurar()
    run = tempfile.mkdtemp(prefix="run_", dir=os.path.join(CARPETA, "public"))
    rel = os.path.basename(run)
    try:
        audio, palabras, dur_voz = preparar_voz(nota["guion"], run)
        lista = []
        for n, (img, fx, fy) in enumerate(fotos[:3], 1):
            nombre, fondo = preparar_foto(img, run, n, fx, fy)
            lista.append({"src": f"{rel}/{nombre}", "fondo": f"{rel}/{fondo}", "fx": fx, "fy": fy})
        cifra = nota.get("cifra")
        if cifra:
            cifra = {"valor": cifra["valor"], "texto": cifra.get("texto", ""),
                     "ini": momento_cifra(cifra, palabras, dur_voz)}
        props = {
            "voz": f"{rel}/{os.path.basename(audio)}",
            "fotos": lista,
            "palabras": palabras,
            "gancho": nota.get("gancho", ""),
            "categoria": nota["categoria"],
            "alerta": bool(nota.get("alerta")),
            "cifra": cifra,
            "claves": nota.get("claves", []),
            "musica": os.getenv("REEL_MUSICA", "si").strip().lower() not in ("no", "0", "false"),
            "duracion": round(dur_voz + 1.0, 2),
        }
        ruta_props = os.path.join(run, "props.json")
        with open(ruta_props, "w", encoding="utf-8") as f:
            json.dump(props, f, ensure_ascii=False)
        cmd = ["npx", "remotion", "render", "src/index.ts", "Reel", os.path.abspath(salida),
               f"--props={ruta_props}", f"--concurrency={os.cpu_count() or 2}", "--crf=23",
               "--x264-preset=veryfast", "--log=error"]
        navegador = os.getenv("REMOTION_BROWSER", "").strip()
        if navegador:
            cmd.append(f"--browser-executable={navegador}")
        log(f"    armando el reel ({len(lista)} foto(s), {dur_voz:.1f} s de voz)…")
        r = subprocess.run(cmd, cwd=CARPETA, capture_output=True, text=True, timeout=900)
        if r.returncode != 0 or not os.path.exists(salida):
            raise RuntimeError(("Remotion: " + (r.stderr or r.stdout)[-600:]).strip())
    finally:
        shutil.rmtree(run, ignore_errors=True)
    if os.path.getsize(salida) > 18_000_000:  # Telegram deja bajar hasta 20 MB
        menor = salida.replace(".mp4", "_c.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", salida, "-c:v", "libx264", "-preset",
                        "veryfast", "-crf", "28", "-c:a", "copy", "-movflags", "+faststart", menor], check=True)
        os.replace(menor, salida)
    return salida, ca_video.duracion(salida)


# ----------------------------------------------------------------------------- proyecto Remotion (no editar a mano)
ARCHIVOS = {
    'package.json': '{\n  "name": "codigoactual-reel",\n  "private": true,\n  "version": "1.0.0",\n  "description": "Reels del noticiero de Código Actual TV (Remotion)",\n  "scripts": {\n    "render": "remotion render src/index.ts Reel"\n  },\n  "dependencies": {\n    "@remotion/cli": "4.0.547",\n    "@remotion/fonts": "4.0.547",\n    "@remotion/media": "4.0.547",\n    "react": "19.2.0",\n    "react-dom": "19.2.0",\n    "remotion": "4.0.547"\n  }\n}\n',
    'src/index.ts': 'import { registerRoot } from "remotion";\nimport { RemotionRoot } from "./Root";\n\nregisterRoot(RemotionRoot);\n',
    'src/Root.tsx': 'import React from "react";\nimport { CalculateMetadataFunction, Composition } from "remotion";\nimport { Reel, ReelProps } from "./Reel";\n\nconst FPS = 30;\n\n// Datos de ejemplo para abrir el proyecto en Remotion Studio; el bot manda los reales con --props\nconst ejemplo: ReelProps = {\n  voz: null,\n  fotos: [],\n  palabras: [],\n  gancho: "¡SUBE LA GASOLINA!",\n  categoria: "NACIONALES",\n  alerta: true,\n  cifra: null,\n  claves: [],\n  musica: true,\n  duracion: 6,\n};\n\nconst calcular: CalculateMetadataFunction<ReelProps> = ({ props }) => {\n  const ultima = props.palabras.length ? props.palabras[props.palabras.length - 1].fin : 0;\n  const segundos = Math.max(props.duracion || 0, ultima + 1.2, 4);\n  return { durationInFrames: Math.ceil(segundos * FPS) };\n};\n\nexport const RemotionRoot: React.FC = () => (\n  <Composition\n    id="Reel"\n    component={Reel}\n    durationInFrames={FPS * 18}\n    fps={FPS}\n    width={1080}\n    height={1920}\n    defaultProps={ejemplo}\n    calculateMetadata={calcular}\n  />\n);\n',
    'src/Reel.tsx': 'import React from "react";\nimport { loadFont } from "@remotion/fonts";\nimport { Audio } from "@remotion/media";\nimport {\n  AbsoluteFill,\n  Easing,\n  Img,\n  interpolate,\n  random,\n  Sequence,\n  spring,\n  staticFile,\n  useCurrentFrame,\n  useVideoConfig,\n} from "remotion";\n\nloadFont({ family: "Montserrat", url: staticFile("fonts/Montserrat.ttf"), weight: "100 900" });\n\n// Colores de Código Actual TV\nconst NAVY = "rgb(12, 12, 14)";\nconst NAVY_2 = "rgb(34, 34, 38)";\nconst ROJO = "rgb(226, 38, 28)";\nconst AMARILLO = "rgb(255, 132, 26)";\nconst BLANCO = "#ffffff";\nconst FUENTE = "Montserrat, sans-serif";\n\nconst FOTO_ALTO = 1500; // zona de la foto nítida, arriba\nconst SEGMENTO = 2.1; // un cambio de imagen cada ~2 segundos\nconst GANCHO_SEG = 1.7; // lo que dura el gancho en pantalla\n\nexport type Foto = { src: string; fx: number; fy: number; fondo?: string };\nexport type Palabra = { t: string; ini: number; fin: number };\nexport type ReelProps = {\n  voz: string | null;\n  fotos: Foto[];\n  palabras: Palabra[];\n  gancho: string;\n  categoria: string;\n  alerta: boolean;\n  cifra: { valor: string; texto: string; ini: number } | null;\n  claves: string[];\n  musica: boolean;\n  duracion: number;\n};\n\nconst clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;\n\n// ------------------------------------------------------------------ cortes de imagen\n\ntype Corte = { ini: number; fin: number; foto: number; modo: number };\n\nfunction cortes(palabras: Palabra[], total: number, nFotos: number): Corte[] {\n  const marcas = [0];\n  let objetivo = SEGMENTO;\n  for (const p of palabras) {\n    if (p.ini >= objetivo - 0.25 && p.ini - marcas[marcas.length - 1] >= 1.4) {\n      marcas.push(p.ini);\n      objetivo = p.ini + SEGMENTO;\n    }\n  }\n  while (marcas.length > 1 && total - marcas[marcas.length - 1] < 1.3) marcas.pop();\n  if (total - marcas[marcas.length - 1] > SEGMENTO * 1.6) {\n    for (let t = marcas[marcas.length - 1] + SEGMENTO; t < total - 1.3; t += SEGMENTO) marcas.push(t);\n  }\n  return marcas.map((ini, i) => {\n    const fin = i + 1 < marcas.length ? marcas[i + 1] : total;\n    const ultimo = i === marcas.length - 1 && i > 0;\n    return { ini, fin, foto: ultimo ? 0 : i % nFotos, modo: ultimo ? -1 : i % 5 };\n  });\n}\n\nconst FotoMovida: React.FC<{ foto: Foto; corte: Corte; apretada: boolean; borrosa?: boolean }> = ({\n  foto,\n  corte,\n  apretada,\n  borrosa,\n}) => {\n  const frame = useCurrentFrame();\n  const { fps } = useVideoConfig();\n  const largo = Math.max(1, (corte.fin - corte.ini) * fps);\n  const p = interpolate(frame, [0, largo], [0, 1], clamp);\n  const base = apretada ? 1.38 : 1.12;\n  let escala = base;\n  let dx = 0;\n  let dy = 0;\n  switch (corte.modo) {\n    case -1: // cierre: vuelve al encuadre del inicio para que el video empalme al repetirse\n      escala = interpolate(p, [0, 1], [1.12, 1.3]);\n      break;\n    case 0:\n      escala = interpolate(p, [0, 1], [base, base + 0.14]);\n      break;\n    case 1:\n      escala = interpolate(p, [0, 1], [base + 0.15, base]);\n      break;\n    case 2:\n      escala = base + 0.1;\n      dx = interpolate(p, [0, 1], [4, -4]);\n      break;\n    case 3:\n      escala = base + 0.1;\n      dx = interpolate(p, [0, 1], [-4, 4]);\n      break;\n    default:\n      escala = base + 0.1;\n      dy = interpolate(p, [0, 1], [3, -3]);\n  }\n  // golpe de zoom al entrar cada imagen\n  const golpe = corte.ini === 0 ? 0.18 : 0.07;\n  escala += interpolate(frame, [0, 7], [golpe, 0], { ...clamp, easing: Easing.out(Easing.cubic) });\n  const pos = `${(foto.fx * 100).toFixed(1)}% ${(foto.fy * 100).toFixed(1)}%`;\n  const listo = borrosa && foto.fondo;\n  return (\n    <Img\n      src={staticFile(listo ? (foto.fondo as string) : foto.src)}\n      style={{\n        position: "absolute",\n        width: "100%",\n        height: "100%",\n        objectFit: "cover",\n        objectPosition: pos,\n        transformOrigin: pos,\n        scale: String(escala),\n        translate: `${dx}% ${dy}%`,\n        filter: listo ? undefined : borrosa ? "blur(38px) brightness(0.45) saturate(1.2)" : "contrast(1.06) saturate(1.12)",\n      }}\n    />\n  );\n};\n\nconst Fondo: React.FC<{ lista: Corte[]; fotos: Foto[]; unaSola: boolean }> = ({ lista, fotos, unaSola }) => {\n  const { fps } = useVideoConfig();\n  return (\n    <>\n      {/* fondo borroso de toda la pantalla */}\n      <AbsoluteFill>\n        {lista.map((c, i) => (\n          <Sequence key={`b${i}`} from={Math.round(c.ini * fps)} durationInFrames={Math.max(1, Math.round((c.fin - c.ini) * fps))}>\n            <FotoMovida foto={fotos[c.foto]} corte={c} apretada={false} borrosa />\n          </Sequence>\n        ))}\n      </AbsoluteFill>\n      {/* foto nítida arriba, que se funde con el fondo */}\n      <div\n        style={{\n          position: "absolute",\n          left: 0,\n          top: 0,\n          width: 1080,\n          height: FOTO_ALTO,\n          overflow: "hidden",\n          maskImage: "linear-gradient(to bottom, black 74%, transparent 100%)",\n          WebkitMaskImage: "linear-gradient(to bottom, black 74%, transparent 100%)",\n        }}\n      >\n        {lista.map((c, i) => (\n          <Sequence key={`f${i}`} from={Math.round(c.ini * fps)} durationInFrames={Math.max(1, Math.round((c.fin - c.ini) * fps))}>\n            <FotoMovida foto={fotos[c.foto]} corte={c} apretada={unaSola && i % 2 === 1} />\n          </Sequence>\n        ))}\n      </div>\n      {/* oscurecido arriba y abajo para que se lea el texto */}\n      <AbsoluteFill\n        style={{\n          background:\n            "linear-gradient(to bottom, rgba(8,8,10,0.7) 0%, rgba(8,8,10,0) 17%, rgba(8,8,10,0) 48%, rgba(8,8,10,0.6) 64%, rgba(8,8,10,0.9) 82%, rgba(8,8,10,0.95) 100%)",\n        }}\n      />\n    </>\n  );\n};\n\n// Destello blanco en cada corte\nconst Destellos: React.FC<{ lista: Corte[] }> = ({ lista }) => {\n  const frame = useCurrentFrame();\n  const { fps } = useVideoConfig();\n  let opacidad = 0;\n  for (const c of lista) {\n    const f0 = Math.round(c.ini * fps);\n    const fuerza = c.ini === 0 ? 1 : 0.55;\n    opacidad = Math.max(opacidad, interpolate(frame, [f0, f0 + 5], [fuerza, 0], clamp) * (frame >= f0 ? 1 : 0));\n  }\n  return <AbsoluteFill style={{ backgroundColor: BLANCO, opacity: opacidad }} />;\n};\n\n// ------------------------------------------------------------------ elementos fijos\n\nconst Barra: React.FC = () => {\n  const frame = useCurrentFrame();\n  const { durationInFrames } = useVideoConfig();\n  return (\n    <div style={{ position: "absolute", left: 0, top: 0, width: 1080, height: 14, backgroundColor: "rgba(0,0,0,0.45)" }}>\n      <div\n        style={{\n          height: "100%",\n          width: `${interpolate(frame, [0, durationInFrames - 1], [0, 100], clamp)}%`,\n          backgroundColor: AMARILLO,\n          boxShadow: `0 0 18px ${AMARILLO}`,\n        }}\n      />\n    </div>\n  );\n};\n\nconst Cabecera: React.FC<{ categoria: string; alerta: boolean }> = ({ categoria, alerta }) => {\n  const frame = useCurrentFrame();\n  const { fps } = useVideoConfig();\n  const entra = spring({ frame: frame - 2, fps, config: { damping: 14, stiffness: 160 } });\n  const pulso = 0.55 + 0.45 * Math.abs(Math.sin((frame / fps) * Math.PI * 1.6));\n  return (\n    <div\n      style={{\n        position: "absolute",\n        left: 44,\n        top: 140,\n        display: "flex",\n        alignItems: "center",\n        gap: 18,\n        translate: `${interpolate(entra, [0, 1], [-420, 0])}px 0px`,\n      }}\n    >\n      <div\n        style={{\n          width: 150,\n          height: 150,\n          borderRadius: 26,\n          backgroundColor: BLANCO,\n          display: "flex",\n          alignItems: "center",\n          justifyContent: "center",\n          boxShadow: "0 8px 22px rgba(0,0,0,0.5)",\n        }}\n      >\n        <Img src={staticFile("logo_c18.png")} style={{ width: 128, height: 134 }} />\n      </div>\n      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>\n        {alerta ? (\n          <div\n            style={{\n              display: "flex",\n              alignItems: "center",\n              gap: 12,\n              backgroundColor: ROJO,\n              color: BLANCO,\n              fontFamily: FUENTE,\n              fontWeight: 900,\n              fontSize: 40,\n              letterSpacing: 2,\n              padding: "8px 22px",\n              borderRadius: 8,\n              boxShadow: "0 6px 18px rgba(0,0,0,0.45)",\n            }}\n          >\n            <div style={{ width: 18, height: 18, borderRadius: 9, backgroundColor: BLANCO, opacity: pulso }} />\n            ÚLTIMA HORA\n          </div>\n        ) : null}\n        <div\n          style={{\n            alignSelf: "flex-start",\n            backgroundColor: BLANCO,\n            color: alerta ? NAVY : ROJO,\n            fontFamily: FUENTE,\n            fontWeight: 900,\n            fontSize: 34,\n            letterSpacing: 2.5,\n            padding: "6px 20px",\n            borderRadius: 8,\n          }}\n        >\n          {categoria}\n        </div>\n      </div>\n    </div>\n  );\n};\n\n// ------------------------------------------------------------------ gancho\n\nconst Gancho: React.FC<{ texto: string; fin: number }> = ({ texto, fin }) => {\n  const frame = useCurrentFrame();\n  const { fps } = useVideoConfig();\n  const ff = Math.round(fin * fps);\n  const entra = spring({ frame, fps, config: { damping: 11, stiffness: 220, mass: 0.7 } });\n  const sale = interpolate(frame, [ff - 5, ff], [1, 0], clamp);\n  const temblor = frame >= 2 && frame < 14 ? (14 - frame) / 12 : 0;\n  const tx = (random(`x${frame}`) - 0.5) * 26 * temblor;\n  const ty = (random(`y${frame}`) - 0.5) * 26 * temblor;\n  const limpio = texto.toUpperCase().trim();\n  const tam = limpio.length <= 12 ? 150 : limpio.length <= 20 ? 124 : 104;\n  const lineas = partir(limpio, limpio.length <= 12 ? 12 : 14);\n  if (frame > ff) return null;\n  return (\n    <AbsoluteFill style={{ justifyContent: "center", alignItems: "center", paddingBottom: 300 }}>\n      <div\n        style={{\n          display: "flex",\n          flexDirection: "column",\n          alignItems: "center",\n          gap: 14,\n          scale: String(interpolate(entra, [0, 1], [2.6, 1]) * interpolate(sale, [0, 1], [0.7, 1])),\n          rotate: "-3deg",\n          translate: `${tx}px ${ty}px`,\n          opacity: Math.min(interpolate(frame, [0, 2], [0, 1], clamp), sale),\n        }}\n      >\n        {lineas.map((l, i) => (\n          <div\n            key={i}\n            style={{\n              backgroundColor: i % 2 === 0 ? AMARILLO : BLANCO,\n              color: NAVY,\n              fontFamily: FUENTE,\n              fontWeight: 900,\n              fontSize: tam,\n              lineHeight: 1.02,\n              letterSpacing: -2,\n              padding: "6px 30px 12px",\n              borderRadius: 10,\n              boxShadow: "0 14px 40px rgba(0,0,0,0.55)",\n              whiteSpace: "nowrap",\n            }}\n          >\n            {l}\n          </div>\n        ))}\n      </div>\n    </AbsoluteFill>\n  );\n};\n\nfunction partir(texto: string, maximo: number): string[] {\n  const out: string[] = [];\n  let actual = "";\n  for (const w of texto.split(/\\s+/)) {\n    if (actual && (actual + " " + w).length > maximo) {\n      out.push(actual);\n      actual = w;\n    } else {\n      actual = actual ? actual + " " + w : w;\n    }\n  }\n  if (actual) out.push(actual);\n  return out.slice(0, 3);\n}\n\n// ------------------------------------------------------------------ subtítulos palabra por palabra\n\ntype Grupo = { palabras: Palabra[]; ini: number; fin: number };\n\nfunction agrupar(palabras: Palabra[], desde: number): Grupo[] {\n  const grupos: Grupo[] = [];\n  let actual: Palabra[] = [];\n  const cerrar = () => {\n    if (actual.length) grupos.push({ palabras: actual, ini: actual[0].ini, fin: actual[actual.length - 1].fin });\n    actual = [];\n  };\n  for (const p of palabras) {\n    if (p.fin <= desde) continue;\n    const letras = actual.map((x) => x.t).join(" ").length + p.t.length;\n    if (actual.length >= 3 || (actual.length && letras > 17)) cerrar();\n    actual.push(p);\n    if (/[.,;:!?]$/.test(p.t)) cerrar();\n  }\n  cerrar();\n  for (let i = 0; i < grupos.length; i++) {\n    const sig = grupos[i + 1];\n    grupos[i].fin = sig ? sig.ini : grupos[i].fin + 0.35;\n  }\n  return grupos;\n}\n\nconst esClave = (t: string, claves: string[]) => {\n  const n = t.toLowerCase().replace(/[^\\p{L}\\p{N}]/gu, "");\n  return /\\d/.test(n) || claves.some((c) => c && n === c.toLowerCase().replace(/[^\\p{L}\\p{N}]/gu, ""));\n};\n\nconst Subtitulos: React.FC<{ grupos: Grupo[]; claves: string[] }> = ({ grupos, claves }) => {\n  const frame = useCurrentFrame();\n  const { fps } = useVideoConfig();\n  const t = frame / fps;\n  const g = grupos.find((x) => t >= x.ini && t < x.fin);\n  if (!g) return null;\n  const f0 = Math.round(g.ini * fps);\n  const pop = spring({ frame: frame - f0, fps, config: { damping: 12, stiffness: 260, mass: 0.6 } });\n  return (\n    <div\n      style={{\n        position: "absolute",\n        left: 60,\n        right: 150,\n        top: 1215,\n        display: "flex",\n        flexWrap: "wrap",\n        justifyContent: "center",\n        gap: "4px 22px",\n        scale: String(interpolate(pop, [0, 1], [0.72, 1])),\n        translate: `0px ${interpolate(pop, [0, 1], [26, 0])}px`,\n      }}\n    >\n      {g.palabras.map((p, i) => {\n        const sig = g.palabras[i + 1];\n        const activa = t >= p.ini - 0.03 && (!sig || t < sig.ini - 0.03);\n        const clave = esClave(p.t, claves);\n        return (\n          <span\n            key={i}\n            style={{\n              fontFamily: FUENTE,\n              fontWeight: 900,\n              fontSize: 96,\n              lineHeight: 1.12,\n              textTransform: "uppercase",\n              color: clave ? NAVY : activa ? AMARILLO : BLANCO,\n              backgroundColor: clave ? AMARILLO : "transparent",\n              borderRadius: 12,\n              padding: clave ? "0 16px" : 0,\n              WebkitTextStroke: clave ? "0px" : "9px #000",\n              paintOrder: "stroke fill",\n              textShadow: clave ? "none" : "0 8px 22px rgba(0,0,0,0.75)",\n            }}\n          >\n            {p.t.replace(/[.,;:]+$/, "")}\n          </span>\n        );\n      })}\n    </div>\n  );\n};\n\n// ------------------------------------------------------------------ cifra grande\n\nconst Cifra: React.FC<{ valor: string; texto: string; largo: number }> = ({ valor, texto, largo }) => {\n  const frame = useCurrentFrame();\n  const { fps } = useVideoConfig();\n  const entra = spring({ frame, fps, config: { damping: 13, stiffness: 170 } });\n  const sale = interpolate(frame, [largo - 6, largo], [0, 1], { ...clamp, easing: Easing.in(Easing.cubic) });\n  return (\n    <AbsoluteFill style={{ alignItems: "center", top: 450 }}>\n      <div\n        style={{\n          translate: `${interpolate(entra, [0, 1], [1150, 0]) - sale * 1150}px 0px`,\n          rotate: "-2deg",\n          backgroundColor: NAVY,\n          border: `6px solid ${AMARILLO}`,\n          borderRadius: 26,\n          padding: "18px 56px 26px",\n          display: "flex",\n          flexDirection: "column",\n          alignItems: "center",\n          boxShadow: "0 24px 60px rgba(0,0,0,0.6)",\n          maxWidth: 900,\n        }}\n      >\n        <div style={{ fontFamily: FUENTE, fontWeight: 900, fontSize: valor.length > 8 ? 130 : 190, color: AMARILLO, lineHeight: 1.05, letterSpacing: -4 }}>\n          {valor}\n        </div>\n        <div\n          style={{\n            fontFamily: FUENTE,\n            fontWeight: 800,\n            fontSize: 48,\n            color: BLANCO,\n            textTransform: "uppercase",\n            textAlign: "center",\n            letterSpacing: 1,\n          }}\n        >\n          {texto}\n        </div>\n      </div>\n    </AbsoluteFill>\n  );\n};\n\n// ------------------------------------------------------------------ cierre\n\nconst Siguenos: React.FC = () => {\n  const frame = useCurrentFrame();\n  const { fps } = useVideoConfig();\n  const entra = spring({ frame, fps, config: { damping: 12, stiffness: 200 } });\n  return (\n    <AbsoluteFill style={{ alignItems: "center", top: 1225 }}>\n      <div\n        style={{\n          display: "flex",\n          alignItems: "center",\n          gap: 22,\n          backgroundColor: AMARILLO,\n          padding: "14px 40px 14px 18px",\n          borderRadius: 80,\n          scale: String(entra),\n          boxShadow: "0 16px 40px rgba(0,0,0,0.55)",\n        }}\n      >\n        <Img src={staticFile("logo_c18.png")} style={{ width: 92, height: 96 }} />\n        <div style={{ fontFamily: FUENTE, fontWeight: 900, fontSize: 52, color: NAVY, letterSpacing: 1 }}>SÍGUENOS</div>\n      </div>\n    </AbsoluteFill>\n  );\n};\n\n// ------------------------------------------------------------------ video completo\n\nexport const Reel: React.FC<ReelProps> = (props) => {\n  const { fps, durationInFrames } = useVideoConfig();\n  const total = durationInFrames / fps;\n  const fotos = props.fotos.length ? props.fotos : [{ src: "logo_c18.png", fx: 0.5, fy: 0.5 }];\n  const lista = cortes(props.palabras, total, fotos.length);\n  const ganchoFin = props.gancho ? GANCHO_SEG : 0;\n  const grupos = agrupar(props.palabras, ganchoFin);\n  const ultima = props.palabras.length ? props.palabras[props.palabras.length - 1].fin : total - 1.2;\n  const cierreIni = Math.min(ultima + 0.15, total - 0.9);\n  const cifraIni = props.cifra ? Math.min(Math.max(props.cifra.ini, ganchoFin + 0.3), cierreIni - 2.4) : 0;\n  const cifraLargo = Math.round(2.3 * fps);\n\n  return (\n    <AbsoluteFill style={{ backgroundColor: NAVY_2 }}>\n      <Fondo lista={lista} fotos={fotos} unaSola={fotos.length === 1} />\n      <Destellos lista={lista} />\n      <Cabecera categoria={props.categoria} alerta={props.alerta} />\n      {props.cifra && cifraIni > 0 ? (\n        <Sequence from={Math.round(cifraIni * fps)} durationInFrames={cifraLargo}>\n          <Cifra valor={props.cifra.valor} texto={props.cifra.texto} largo={cifraLargo} />\n        </Sequence>\n      ) : null}\n      <Sequence durationInFrames={Math.round(cierreIni * fps)}>\n        <Subtitulos grupos={grupos} claves={props.claves} />\n      </Sequence>\n      <Sequence from={Math.round(cierreIni * fps)}>\n        <Siguenos />\n      </Sequence>\n      {props.gancho ? <Gancho texto={props.gancho} fin={ganchoFin} /> : null}\n      <Barra />\n\n      {/* sonido */}\n      {props.voz ? <Audio src={staticFile(props.voz)} /> : null}\n      {props.musica ? (\n        <Audio\n          src={staticFile("sfx/pulso.wav")}\n          loop\n          volume={(f) => 0.11 * interpolate(f, [durationInFrames - 15, durationInFrames - 1], [1, 0], clamp)}\n        />\n      ) : null}\n      <Audio src={staticFile("sfx/impacto.wav")} volume={0.9} />\n      {lista.slice(1).map((c, i) => (\n        <Sequence key={`w${i}`} from={Math.max(0, Math.round(c.ini * fps) - 4)} durationInFrames={18}>\n          <Audio src={staticFile("sfx/whoosh.wav")} volume={0.45} />\n        </Sequence>\n      ))}\n      {props.cifra && cifraIni > 0 ? (\n        <Sequence from={Math.round(cifraIni * fps)} durationInFrames={24}>\n          <Audio src={staticFile("sfx/ding.wav")} volume={0.55} />\n        </Sequence>\n      ) : null}\n    </AbsoluteFill>\n  );\n};\n',
}
