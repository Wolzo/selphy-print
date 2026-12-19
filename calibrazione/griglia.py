"""Genera griglia_selphy.jpg: tacche a 1..12 mm dal bordo del file, su tutti e quattro i lati.

Stampala senza bordi, stacca le linguette e leggi su ogni lato fin dove arrivano le tacche
visibili (vedi CALIBRAZIONE.md)."""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1748, 1181
K = 300 / 25.4              # pixel per mm nel file
N = 12
COLORS = ["#000000", "#c00000", "#0050c0", "#007a30"]


def font(size):
    for name in ("DejaVuSans.ttf", "arial.ttf", "Arial.ttf", "LiberationSans-Regular.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def main():
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    for n in range(1, N + 1):
        p = round(n * K)
        c = COLORS[n % 4]
        for far in (False, True):
            # lati sinistro/destro: tacche verticali in colonna
            start = H / 2 - N * 62 / 2 + (n - 1) * 62
            x = W - 1 - p if far else p
            d.line([(x, start), (x, start + 56)], fill=c, width=3)
            d.text((W - 175 if far else 175, start + 28), str(n), fill=c, font=font(34), anchor="mm")
            # lati su/giu': tacche orizzontali in riga
            start = W / 2 - N * 62 / 2 + (n - 1) * 62
            y = H - 1 - p if far else p
            d.line([(start, y), (start + 56, y)], fill=c, width=3)
            d.text((start + 28, H - 175 if far else 175), str(n), fill=c, font=font(34), anchor="mm")
    for t, x, y in (("SINISTRA", 300, H / 2), ("DESTRA", W - 300, H / 2), ("SU", W / 2, 250), ("GIU", W / 2, H - 250)):
        d.text((x, y), t, fill="black", font=font(38), anchor="mm")
    d.multiline_text((W / 2, H / 2), "Griglia SELPHY CP1500: tacche in mm dal bordo del file\n"
                     "Stacca le linguette. Per ogni lato annota\n"
                     "fin dove arrivano le tacche visibili.",
                     fill="black", font=font(27), anchor="mm", align="center", spacing=14)
    out = Path(__file__).with_name("griglia_selphy.jpg")
    im.save(out, quality=98, subsampling=0, dpi=(300, 300))
    print(out)


if __name__ == "__main__":
    main()
