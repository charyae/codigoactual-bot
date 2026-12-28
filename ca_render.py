#!/usr/bin/env python3
"""Generador de imágenes de noticias — plantilla Código Actual TV (1080x1350, 4:5).

Título: va en blanco; usa <a>palabras</a> para resaltar en naranja.
Modo foto:    --foto foto.jpg
Modo tarjeta: sin --foto; usa --dato "RD$4.00" --dato-sub "MÁS POR GALÓN" (opcional)
"""
import argparse, os, re, subprocess
from PIL import Image, ImageDraw, ImageFont, ImageFilter

W, H = 1080, 1350
NEGRO_L, NEGRO_R = (12, 12, 14), (34, 34, 38)          # banda negra con degradado
ROJO, NARANJA, BLANCO = (226, 38, 28), (255, 132, 26), (255, 255, 255)
NAVY_L = NEGRO_L
AQUI = os.path.dirname(os.path.abspath(__file__))
FD = os.path.join(AQUI, "ca_fonts")
FUENTES = {
    "Montserrat.ttf": "https://raw.githubusercontent.com/google/fonts/main/ofl/montserrat/Montserrat%5Bwght%5D.ttf",
    "Cinzel.ttf": "https://raw.githubusercontent.com/google/fonts/main/ofl/cinzel/Cinzel%5Bwght%5D.ttf",
    "sirena.png": "https://raw.githubusercontent.com/jdecked/twemoji/main/assets/72x72/1f6a8.png",
}


def _sirve(ruta, nombre):
    """¿El archivo está y se puede abrir?"""
    try:
        if nombre.endswith(".png"):
            with Image.open(ruta) as im:
                im.load()
        else:
            ImageFont.truetype(ruta, 20)
        return True
    except Exception:  # noqa: BLE001  (no está, está a medias o no es lo que dice ser)
        return False


def asegurar_fuentes():
    """Baja las letras y la sirena solo si faltan o están dañadas.
    Antes se miraba solo el tamaño (menos de 1000 bytes = volver a bajar) y la sirena pesa 940: se bajaba de
    internet en cada imagen. El 28/12/2026 GitHub contestó otra cosa, eso reemplazó a la sirena buena y la
    ronda se cayó. Ahora lo que se baja se revisa antes de ponerlo en su sitio."""
    os.makedirs(FD, exist_ok=True)
    for n, url in FUENTES.items():
        p = os.path.join(FD, n)
        if _sirve(p, n):
            continue
        nuevo = p + ".nuevo"
        subprocess.run(["curl", "-fsSL", "--retry", "3", "-m", "60", "-o", nuevo, url], check=False)
        if _sirve(nuevo, n):
            os.replace(nuevo, p)
        elif os.path.exists(nuevo):
            os.remove(nuevo)


def abrir_sirena():
    """La sirena de las alertas, o None si no se pudo abrir (la imagen sale igual, sin ella)."""
    ruta = os.path.join(FD, "sirena.png")
    return Image.open(ruta).convert("RGBA") if _sirve(ruta, "sirena.png") else None


def fuente(nombre, tam, peso):
    f = ImageFont.truetype(os.path.join(FD, nombre), tam)
    try:
        f.set_variation_by_axes([peso])
    except Exception:
        pass
    return f


def ancho_txt(f, t, trk):
    return sum(f.getlength(c) for c in t) + trk * max(0, len(t) - 1)


def dibujar_txt(d, x, y, t, f, color, trk, sombra=False):
    for c in t:
        if sombra:
            d.text((x + 2, y + 3), c, font=f, fill=(0, 0, 0, 140))
        d.text((x, y), c, font=f, fill=color)
        x += f.getlength(c) + trk
    return x


def tokens(titulo):
    """Devuelve [(palabra, color)] respetando <r> y <a>."""
    out, color, prev = [], BLANCO, " "
    for parte in re.split(r"(</?[raRA]>)", titulo):
        p = parte.lower()
        if p in ("<r>", "<a>"):
            color = NARANJA  # el título solo lleva blanco y naranja
        elif p in ("</r>", "</a>"):
            color = BLANCO
        else:
            for k, w in enumerate(parte.split()):
                pegado = k == 0 and bool(out) and not parte[:1].isspace() and not prev[-1:].isspace()
                out.append((w.upper(), color, pegado))
            if parte:
                prev = parte
    return out


def maquetar(toks, f, trk, ancho, primero_extra):
    lineas, act, w_act = [], [], primero_extra
    esp = f.getlength(" ") + trk
    for w, c, pg in toks:
        ww = ancho_txt(f, w, trk)
        sep = 0 if pg else esp
        if act and not pg and w_act + sep + ww > ancho:
            lineas.append(act)
            act, w_act = [], 0
            sep = 0
        w_act += (sep if act else 0) + ww
        act.append((w, c, pg))
    if act:
        lineas.append(act)
    return lineas


def cubrir(img, w, h, foco=0.35):
    iw, ih = img.size
    e = max(w / iw, h / ih)
    img = img.resize((max(w, round(iw * e)), max(h, round(ih * e))), Image.LANCZOS)
    x = (img.width - w) // 2
    y = int((img.height - h) * foco)
    return img.crop((x, y, x + w, y + h))


def fondo_tarjeta(alto, dato, dato_sub):
    bg = Image.new("RGB", (W, alto))
    d = ImageDraw.Draw(bg)
    for y in range(alto):  # degradado vertical
        t = y / alto
        d.line([(0, y), (W, y)], fill=(int(10 + 20 * t), int(10 + 16 * t), int(12 + 14 * t)))
    # rejilla tipo coordenadas
    capa = Image.new("RGBA", (W, alto), (0, 0, 0, 0))
    dc = ImageDraw.Draw(capa)
    for x in range(0, W, 90):
        dc.line([(x, 0), (x, alto)], fill=(255, 255, 255, 14), width=1)
    for y in range(0, alto, 90):
        dc.line([(0, y), (W, y)], fill=(255, 255, 255, 14), width=1)
    dc.ellipse([W / 2 - 330, alto / 2 - 330, W / 2 + 330, alto / 2 + 330], outline=(255, 255, 255, 22), width=3)
    dc.ellipse([W / 2 - 230, alto / 2 - 230, W / 2 + 230, alto / 2 + 230], outline=(255, 132, 26, 40), width=3)
    bg = Image.alpha_composite(bg.convert("RGBA"), capa)
    d = ImageDraw.Draw(bg)
    if dato:
        tam = 230
        f = fuente("Montserrat.ttf", tam, 900)
        while ancho_txt(f, dato, 0) > W - 140 and tam > 80:
            tam -= 10
            f = fuente("Montserrat.ttf", tam, 900)
        x = (W - ancho_txt(f, dato, 0)) / 2
        cy = alto / 2 - (40 if dato_sub else 0)
        dibujar_txt(d, x, cy - tam * 0.62, dato, f, NARANJA, 0, sombra=True)
        if dato_sub:
            t, ts = dato_sub.upper(), 52
            fs = fuente("Montserrat.ttf", ts, 800)
            while ancho_txt(fs, t, 6) > W - 160 and ts > 26:
                ts -= 2
                fs = fuente("Montserrat.ttf", ts, 800)
            dibujar_txt(d, (W - ancho_txt(fs, t, 6)) / 2, cy + tam * 0.45, t, fs, BLANCO, 6)
    return bg.convert("RGB")


def render(a):
    asegurar_fuentes()
    toks = tokens(a.titulo)
    margen_x, ancho = 66, W - 66 - 44
    sirena = abrir_sirena() if a.alerta else None

    # tamaño del título: lo más grande posible hasta 4 líneas
    for tam in range(52, 30, -2):
        f = fuente("Montserrat.ttf", tam, 720)
        trk = tam * 0.085
        em = int(tam * 1.05) if sirena else 0
        lineas = maquetar(toks, f, trk, ancho, em + (tam * 0.45 if sirena else 0))
        if len(lineas) <= (3 if tam > 44 else 4):
            break
    alto_linea = int(tam * 1.38)
    banda_alto = 48 + alto_linea * len(lineas) + 34
    banda_y = H - banda_alto

    # foto o tarjeta
    if a.foto:
        base = cubrir(Image.open(a.foto).convert("RGB"), W, banda_y + 20, a.foco)
    else:
        base = fondo_tarjeta(banda_y + 20, a.dato, a.dato_sub)
    lienzo = Image.new("RGB", (W, H), NAVY_L)
    lienzo.paste(base, (0, 0))
    lienzo = lienzo.convert("RGBA")
    d = ImageDraw.Draw(lienzo)

    # crédito de la foto
    nota = a.credito or ""
    if nota:
        fn = fuente("Montserrat.ttf", 20, 600)
        y_n = banda_y - (150 if a.urgente else 0) - 40
        dibujar_txt(d, W - 44 - ancho_txt(fn, nota.upper(), 1.5), y_n, nota.upper(), fn, (255, 255, 255, 230), 1.5, sombra=True)

    # ÚLTIMO MINUTO
    if a.urgente:
        fu = fuente("Cinzel.ttf", 64, 700)
        t = "ÚLTIMO MINUTO"
        wt = ancho_txt(fu, t, 5)
        bw, bh = wt + 120, 92
        bx, by = (W - bw) / 2, banda_y - 44 - bh
        sk = 22
        sombra = Image.new("RGBA", lienzo.size, (0, 0, 0, 0))
        ImageDraw.Draw(sombra).polygon([(bx + sk, by + 6), (bx + bw + sk, by + 6), (bx + bw - sk, by + bh + 6), (bx - sk, by + bh + 6)], fill=(0, 0, 0, 110))
        lienzo = Image.alpha_composite(lienzo, sombra.filter(ImageFilter.GaussianBlur(8)))
        d = ImageDraw.Draw(lienzo)
        d.polygon([(bx + sk, by), (bx + bw + sk, by), (bx + bw - sk, by + bh), (bx - sk, by + bh)], fill=ROJO)
        dibujar_txt(d, (W - wt) / 2, by + 6, t, fu, BLANCO, 5)

    # banda negra con degradado + franja rojo-naranja arriba (los colores de Código Actual)
    banda = Image.new("RGBA", (W, banda_alto))
    db = ImageDraw.Draw(banda)
    for x in range(W):
        t = x / W
        db.line([(x, 0), (x, banda_alto)], fill=tuple(int(NEGRO_L[i] * (1 - t) + NEGRO_R[i] * t) for i in range(3)) + (255,))
        db.line([(x, 0), (x, 9)], fill=tuple(int(ROJO[i] * (1 - t) + NARANJA[i] * t) for i in range(3)) + (255,))
    lienzo.alpha_composite(banda, (0, banda_y))
    d = ImageDraw.Draw(lienzo)

    # pestaña de categoría
    fc = fuente("Montserrat.ttf", 24, 800)
    cat = a.categoria.upper()
    wc = ancho_txt(fc, cat, 2.2)
    tx0, ty0, th, sk = 66, banda_y - 20, 40, 14
    tx1 = tx0 + wc + 70
    pest = Image.new("RGBA", (int(tx1 - tx0 + sk + 2), th))
    dp = ImageDraw.Draw(pest)
    for x in range(pest.width):
        t = x / max(1, pest.width - 1)
        dp.line([(x, 0), (x, th)], fill=tuple(int(ROJO[i] * (1 - t) + NARANJA[i] * t) for i in range(3)) + (255,))
    forma = Image.new("L", pest.size, 0)
    ImageDraw.Draw(forma).polygon([(sk, 0), (pest.width - 1, 0), (pest.width - 1 - sk, th), (0, th)], fill=255)
    lienzo.paste(pest, (int(tx0), int(ty0)), forma)
    d = ImageDraw.Draw(lienzo)
    dibujar_txt(d, tx0 + 35 + sk / 2, ty0 + 6, cat, fc, BLANCO, 2.2)

    # título
    y = banda_y + 44
    asc = f.getbbox("H")
    for i, linea in enumerate(lineas):
        x = margen_x
        if i == 0 and sirena:
            s = sirena.resize((em, em), Image.LANCZOS)
            lienzo.alpha_composite(s, (int(x), int(y + asc[1] + (asc[3] - asc[1]) / 2 - em / 2)))
            d = ImageDraw.Draw(lienzo)
            x += em + tam * 0.45
        for j, (w, c, pg) in enumerate(linea):
            if j > 0:
                x += trk if pg else f.getlength(" ") + 2 * trk
            x = dibujar_txt(d, x, y, w, f, c, trk) - trk
        y += alto_linea

    # logo (por defecto logo_ca.png junto al script o en la carpeta actual)
    ruta_logo = a.logo
    if not ruta_logo and not a.sin_logo:
        for cand in (os.path.join(AQUI, "logo_ca.png"), "logo_ca.png"):
            if os.path.exists(cand):
                ruta_logo = cand
                break
    if ruta_logo and not a.sin_logo and os.path.exists(ruta_logo):
        lg = Image.open(ruta_logo).convert("RGBA")
        lg.thumbnail((150, 190), Image.LANCZOS)
        pos = (52, 52)
        alfa = lg.split()[3]
        sombra = Image.new("RGBA", lienzo.size, (0, 0, 0, 0))
        sombra.paste(Image.new("RGBA", lg.size, (0, 0, 0, 140)), (pos[0] + 3, pos[1] + 6), alfa)
        lienzo = Image.alpha_composite(lienzo, sombra.filter(ImageFilter.GaussianBlur(7)))
        lienzo.alpha_composite(lg, pos)

    lienzo.convert("RGB").save(a.salida, quality=95)
    return a.salida


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--titulo", required=True)
    p.add_argument("--categoria", default="INTERNACIONALES")
    p.add_argument("--foto")
    p.add_argument("--foco", type=float, default=0.35, help="0=arriba, 1=abajo")
    p.add_argument("--logo", help="por defecto usa logo_ca.png si existe")
    p.add_argument("--sin-logo", dest="sin_logo", action="store_true")
    p.add_argument("--alerta", action="store_true", help="pone 🚨 al inicio del título")
    p.add_argument("--urgente", action="store_true", help="banda ÚLTIMO MINUTO")
    p.add_argument("--credito", help='ej. "Foto: EFE"')
    p.add_argument("--dato")
    p.add_argument("--dato-sub", dest="dato_sub")
    p.add_argument("--salida", default="noticia.png")
    print(render(p.parse_args()))


# ----------------------------------------------------------------------------- piezas para los reels
NAVY_R = NEGRO_R  # los módulos de reels (los mismos de Coordenada 18) piden NAVY_L / NAVY_R


def banda_reel(ancho, alto):
    """Banda negra con degradado y la franja rojo-naranja arriba (como en la imagen)."""
    banda = Image.new("RGBA", (ancho, alto))
    db = ImageDraw.Draw(banda)
    for x in range(ancho):
        t = x / ancho
        db.line([(x, 0), (x, alto)], fill=tuple(int(NEGRO_L[i] * (1 - t) + NEGRO_R[i] * t) for i in range(3)) + (255,))
        db.line([(x, 0), (x, 9)], fill=tuple(int(ROJO[i] * (1 - t) + NARANJA[i] * t) for i in range(3)) + (255,))
    return banda


def pestana_reel(lienzo, tx0, ty0, cat, fc, th, sk, relleno):
    """Pestaña de categoría con degradado rojo-naranja y letra blanca (como en la imagen)."""
    wc = ancho_txt(fc, cat, 2.2)
    tx1 = tx0 + wc + 2 * relleno
    pest = Image.new("RGBA", (int(tx1 - tx0 + sk + 2), th))
    dp = ImageDraw.Draw(pest)
    for x in range(pest.width):
        t = x / max(1, pest.width - 1)
        dp.line([(x, 0), (x, th)], fill=tuple(int(ROJO[i] * (1 - t) + NARANJA[i] * t) for i in range(3)) + (255,))
    forma = Image.new("L", pest.size, 0)
    ImageDraw.Draw(forma).polygon([(sk, 0), (pest.width - 1, 0), (pest.width - 1 - sk, th), (0, th)], fill=255)
    lienzo.paste(pest, (int(tx0), int(ty0)), forma)
    d = ImageDraw.Draw(lienzo)
    dibujar_txt(d, tx0 + relleno + sk / 2, ty0 + (th - fc.size) / 2 - 2, cat, fc, BLANCO, 2.2)
    return d
