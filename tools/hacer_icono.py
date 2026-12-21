"""Dibuja el icono de Halo Stack: "HS" blanco y grande sobre un circulo negro (se distingue en cualquier fondo).
Genera los PNG de Android (normal, redondo, adaptable y monocromo para los iconos con tema) y de la web.
Uso: python3 tools/hacer_icono.py  (los PNG quedan en tools/icono/ y se suben al repo; el CI solo los copia)."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FUENTE = "/usr/share/fonts/opentype/inter/InterDisplay-Bold.otf"  # Inter (licencia OFL)
FONDO = (12, 12, 14, 255)
LETRAS = (255, 255, 255, 255)
SALIDA = Path(__file__).parent / "icono"
GRANDE = 2048


def letras(lienzo: int, alto_rel: float) -> Image.Image:
    """'HS' centrado, alto de las mayusculas = alto_rel del lienzo, sobre transparente."""
    img = Image.new("RGBA", (lienzo, lienzo), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # se busca el tamano de letra que da ese alto de mayusculas
    tam = int(lienzo * alto_rel * 1.4)
    for _ in range(30):
        f = ImageFont.truetype(FUENTE, tam)
        x0, y0, x1, y1 = d.textbbox((0, 0), "HS", font=f)
        if abs((y1 - y0) - lienzo * alto_rel) < 2:
            break
        tam = int(tam * (lienzo * alto_rel) / max(1, y1 - y0))
    f = ImageFont.truetype(FUENTE, tam)
    x0, y0, x1, y1 = d.textbbox((0, 0), "HS", font=f)
    d.text(((lienzo - (x1 - x0)) / 2 - x0, (lienzo - (y1 - y0)) / 2 - y0), "HS", font=f, fill=LETRAS)
    return img


def circulo(lienzo: int) -> Image.Image:
    img = Image.new("RGBA", (lienzo, lienzo), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((0, 0, lienzo - 1, lienzo - 1), fill=FONDO)
    return img


def guardar(img: Image.Image, nombre: str, lado: int):
    ruta = SALIDA / nombre
    ruta.parent.mkdir(parents=True, exist_ok=True)
    img.resize((lado, lado), Image.LANCZOS).save(ruta)


def main():
    # icono clasico (redondo): circulo negro con HS ocupando ~36% de alto
    clasico = circulo(GRANDE)
    clasico.alpha_composite(letras(GRANDE, 0.36))
    # adaptable (Android 8+): fondo de color + letras dentro de la zona segura (66 de 108 dp)
    frente = letras(GRANDE, 0.36 * 66 / 108 * 1.05)
    # cuadrado lleno (web "maskable" y tienda): el sistema lo recorta en circulo
    lleno = Image.new("RGBA", (GRANDE, GRANDE), FONDO)
    lleno.alpha_composite(letras(GRANDE, 0.30))
    for carpeta, px, px_adapt in [("mdpi", 48, 108), ("hdpi", 72, 162), ("xhdpi", 96, 216),
                                  ("xxhdpi", 144, 324), ("xxxhdpi", 192, 432)]:
        guardar(clasico, f"android/mipmap-{carpeta}/ic_launcher.png", px)
        guardar(clasico, f"android/mipmap-{carpeta}/ic_launcher_round.png", px)
        guardar(frente, f"android/mipmap-{carpeta}/ic_launcher_foreground.png", px_adapt)
        guardar(frente, f"android/mipmap-{carpeta}/ic_launcher_monochrome.png", px_adapt)
    for nombre, lado, img in [("web/icons/Icon-192.png", 192, clasico), ("web/icons/Icon-512.png", 512, clasico),
                              ("web/icons/Icon-maskable-192.png", 192, lleno),
                              ("web/icons/Icon-maskable-512.png", 512, lleno), ("web/favicon.png", 32, clasico)]:
        guardar(img, nombre, lado)
    guardar(clasico, "vista.png", 512)


if __name__ == "__main__":
    main()
