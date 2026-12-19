"""Preparazione delle foto per la Canon SELPHY CP1500 (cartolina 100x148 mm, 300 dpi).

Tutta la logica senza interfaccia: impaginazione, correzione colore, soft proof, export.
Coordinate in pixel del file della stampante (1748x1181), sempre in orizzontale.
"""
from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass, asdict, replace
from math import ceil, floor
from pathlib import Path

import numpy as np
import piexif
from PIL import Image, ImageCms, ImageDraw, ImageOps

SHEET_W, SHEET_H = 1748, 1181
PX_PER_MM = 300 / 25.4
EXTENSIONS = {".jpg", ".jpeg", ".tif", ".tiff", ".png"}


@dataclass
class Calibration:
    """Area che resta visibile dopo aver staccato le linguette, misurata con la griglia.

    I tagli sono in pixel del file, la scala e' l'ingrandimento della stampante.
    Valori misurati il 19/12/2026 su una stampa senza bordi da scheda SD.
    """
    cut_left: float = 52
    cut_top: float = 40
    cut_right: float = 62
    cut_bottom: float = 32
    scale_x: float = 1.0711
    scale_y: float = 1.0670
    bleed_mm: float = 1.0        # sbordo oltre l'area visibile, senza bordo (mm sulla carta)

    def visible(self) -> tuple[float, float, float, float]:
        return (self.cut_left, self.cut_top,
                SHEET_W - self.cut_right, SHEET_H - self.cut_bottom)

    def mm_to_px_x(self, mm: float) -> float:
        return mm / self.scale_x * PX_PER_MM

    def mm_to_px_y(self, mm: float) -> float:
        return mm / self.scale_y * PX_PER_MM


@dataclass
class PhotoSettings:
    export: bool = True
    border_mm: float = 0.0       # 0 = senza bordo; altrimenti bianco visibile sulla carta
    offset_x: float = 0.0        # posizione del ritaglio, -1..1, nella foto dritta
    offset_y: float = 0.0
    zoom: float = 1.0            # dimensione del ritaglio rispetto al massimo possibile
    brightness: int = 0          # ritocchi per la stampa, -50..50
    contrast: int = 0
    shadows: int = 0
    saturation: int = 0
    temperature: int = 0         # -50 piu' fredda .. +50 piu' calda
    corner_mm: float = 0.0       # raggio degli angoli arrotondati (solo con il bordo)

    def adjustments(self) -> tuple[int, ...]:
        return (self.brightness, self.contrast, self.shadows, self.saturation, self.temperature)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "PhotoSettings":
        ok = {k: d[k] for k in cls.__dataclass_fields__ if k in d}
        return cls(**ok)


@dataclass
class Layout:
    portrait: bool
    comp: tuple[int, int, int, int]        # area composta (visibile o interna al bordo)
    out: tuple[int, int, int, int]         # area stampata (comp + sbordo, senza bordo)
    crop: tuple[float, float, float, float]  # ritaglio nella foto in orizzontale
    crop_upright: tuple[float, float, float, float]  # lo stesso nella foto dritta
    free_x: bool                           # la foto dritta si sposta in orizzontale
    free_y: bool


# ---------------------------------------------------------------- caricamento

def load_photo(path: str | Path, max_side: int | None = None) -> tuple[Image.Image, bytes | None]:
    """Apre la foto dritta (EXIF applicato). Restituisce immagine RGB e profilo incorporato."""
    im = Image.open(path)
    icc = im.info.get("icc_profile") or None
    if max_side and im.format == "JPEG":
        im.draft("RGB", (max_side, max_side))
    im = ImageOps.exif_transpose(im)
    if im.mode != "RGB":
        im = im.convert("RGB")
    if max_side and max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.LANCZOS)
    return im, icc


def upright_size(path: str | Path) -> tuple[int, int]:
    with Image.open(path) as im:
        w, h = im.size
        if im.getexif().get(0x0112, 1) in (5, 6, 7, 8):
            w, h = h, w
    return w, h


# --------------------------------------------------------------- impaginazione

MIN_ZOOM = 0.15


def _crop_box(w: float, h: float, ratio: float, ox: float, oy: float, zoom: float = 1.0):
    if w / h > ratio:
        cw, ch = h * ratio, h
    else:
        cw, ch = w, w / ratio
    z = max(MIN_ZOOM, min(1.0, zoom))
    cw, ch = cw * z, ch * z
    l = (w - cw) / 2 * (1 + max(-1.0, min(1.0, ox)))
    t = (h - ch) / 2 * (1 + max(-1.0, min(1.0, oy)))
    return (l, t, l + cw, t + ch)


def layout(src_w: int, src_h: int, cal: Calibration, ps: PhotoSettings) -> Layout:
    """Calcola dove va la foto sul foglio e quale parte della foto si usa."""
    portrait = src_h > src_w
    vx0, vy0, vx1, vy1 = cal.visible()
    if ps.border_mm > 0:
        bx, by = cal.mm_to_px_x(ps.border_mm), cal.mm_to_px_y(ps.border_mm)
        comp = (round(vx0 + bx), round(vy0 + by), round(vx1 - bx), round(vy1 - by))
        if comp[2] - comp[0] < 100 or comp[3] - comp[1] < 100:
            raise ValueError("bordo troppo largo")
        out = comp
    else:
        comp = (round(vx0), round(vy0), round(vx1), round(vy1))
        bx, by = cal.mm_to_px_x(cal.bleed_mm), cal.mm_to_px_y(cal.bleed_mm)
        out = (max(0, round(vx0 - bx)), max(0, round(vy0 - by)),
               min(SHEET_W, round(vx1 + bx)), min(SHEET_H, round(vy1 + by)))

    cw, ch = comp[2] - comp[0], comp[3] - comp[1]
    # Le verticali si ruotano di 90 gradi in senso orario: x dritta -> y, y dritta -> -x.
    if portrait:
        lw, lh = src_h, src_w
        ox, oy = -ps.offset_y, ps.offset_x
    else:
        lw, lh = src_w, src_h
        ox, oy = ps.offset_x, ps.offset_y
    crop = _crop_box(lw, lh, cw / ch, ox, oy, ps.zoom)
    if portrait:
        l, t, r, b = crop
        crop_u = (t, src_h - r, b, src_h - l)
    else:
        crop_u = crop
    eps = 0.5
    free_lx = crop[2] - crop[0] < lw - eps
    free_ly = crop[3] - crop[1] < lh - eps
    free_x, free_y = (free_ly, free_lx) if portrait else (free_lx, free_ly)
    return Layout(portrait, comp, out, crop, crop_u, free_x, free_y)


def settings_for_box(src_w: int, src_h: int, cal: Calibration, ps: PhotoSettings,
                     box: tuple[float, float, float, float]) -> PhotoSettings:
    """Impostazioni che riproducono (il piu' vicino possibile) un ritaglio dato nella foto dritta.

    Della box contano la larghezza (dimensione) e l'angolo in alto a sinistra (posizione);
    l'altezza segue il formato di stampa."""
    full = layout(src_w, src_h, cal, PhotoSettings(border_mm=ps.border_mm))
    mw = full.crop_upright[2] - full.crop_upright[0]
    mh = full.crop_upright[3] - full.crop_upright[1]
    zoom = max(MIN_ZOOM, min(1.0, (box[2] - box[0]) / mw))
    cw, ch = mw * zoom, mh * zoom
    exw, exh = src_w - cw, src_h - ch
    l = max(0.0, min(exw, box[0]))
    t = max(0.0, min(exh, box[1]))
    ox = 2 * l / exw - 1 if exw > 1e-6 else 0.0
    oy = 2 * t / exh - 1 if exh > 1e-6 else 0.0
    return replace(ps, offset_x=ox, offset_y=oy, zoom=zoom)


PPI_NATIVE = 280      # 300 dpi del file / ingrandimento ~1,07 della stampante
PPI_WARN = 200        # sotto: perdita di nitidezza che si nota da vicino
PPI_LOW = 150         # sotto: la stampa e' visibilmente morbida


def print_ppi(lay: Layout, cal: Calibration) -> float:
    """Pixel della foto per pollice sulla carta."""
    return source_px_per_print_px(lay) * 300 / cal.scale_x


def resolution_level(ppi: float) -> str:
    return "ok" if ppi >= PPI_WARN else ("warn" if ppi >= PPI_LOW else "low")


def source_px_per_print_px(lay: Layout) -> float:
    """Pixel della foto usati per ogni pixel stampato: sotto 1 la foto viene ingrandita."""
    return (lay.crop[2] - lay.crop[0]) / (lay.comp[2] - lay.comp[0])


def _render_device_patch(img: Image.Image, lay: Layout) -> Image.Image:
    """Ricampiona la foto (dritta) nell'area lay.out, con lo sbordo preso dalla foto
    oltre il ritaglio quando c'e', altrimenti ripetendo il bordo."""
    src = img.transpose(Image.ROTATE_270) if lay.portrait else img
    sw, sh = src.size
    cx0, cy0, cx1, cy1 = lay.crop
    s = (lay.comp[2] - lay.comp[0]) / (cx1 - cx0)
    ow, oh = lay.out[2] - lay.out[0], lay.out[3] - lay.out[1]
    # coordinata sorgente del pixel di uscita (0,0) dell'area out
    rx0 = cx0 + (lay.out[0] - lay.comp[0]) / s
    ry0 = cy0 + (lay.out[1] - lay.comp[1]) / s
    a = max(0, ceil(-rx0 * s - 1e-6)); b = min(ow, floor((sw - rx0) * s + 1e-6))
    c = max(0, ceil(-ry0 * s - 1e-6)); d = min(oh, floor((sh - ry0) * s + 1e-6))
    box = (rx0 + a / s, ry0 + c / s, rx0 + b / s, ry0 + d / s)
    inner = src.resize((b - a, d - c), Image.LANCZOS, box=box,
                       reducing_gap=3.0)
    if (a, c, b, d) == (0, 0, ow, oh):
        return inner
    arr = np.pad(np.asarray(inner), ((c, oh - d), (a, ow - b), (0, 0)), mode="edge")
    return Image.fromarray(arr)


# --------------------------------------------------------------------- ritocchi

def _tone_lut(brightness: int, contrast: int, shadows: int) -> np.ndarray:
    """Curva tonale 0..255 -> 0..255, monotona, con nero e bianco fissi."""
    x = np.linspace(0.0, 1.0, 256)
    # ombre: solleva (o scurisce) la parte bassa senza toccare nero e alte luci
    a = shadows / 50 * 1.5
    x = x + a * x * (1 - x) ** 3
    # luminosita': gamma sui toni medi
    x = np.clip(x, 0, 1) ** (2 ** (-brightness / 50))
    # contrasto: curva a S attorno al grigio medio
    k = contrast / 50 * 0.8
    x = x - k * np.sin(2 * np.pi * x) / (2 * np.pi)
    return np.clip(np.round(x * 255), 0, 255).astype(np.uint8)


_DECODE = (np.arange(256) / 255.0) ** 2.2                       # approssimazione del gamma
_ENCODE_IN = np.linspace(0, 1, 4096)
_ENCODE = np.clip(np.round(_ENCODE_IN ** (1 / 2.2) * 255), 0, 255).astype(np.uint8)


def _temperature(im: Image.Image, temp: int) -> Image.Image:
    """Bilanciamento caldo/freddo in luce lineare, a luminanza costante."""
    t = temp / 50
    gains = np.array([1 + 0.12 * t, 1.0, 1 - 0.12 * t])
    gains /= gains @ np.array([0.2126, 0.7152, 0.0722])
    lin = _DECODE[np.asarray(im)] * gains
    idx = np.clip(np.round(lin * 4095), 0, 4095).astype(np.int32)
    return Image.fromarray(_ENCODE[idx])


def adjust(im: Image.Image, ps: PhotoSettings) -> Image.Image:
    """Ritocchi leggeri per compensare la stampa, prima della conversione per la stampante."""
    b, c, s, sat, temp = ps.adjustments()
    if not any((b, c, s, sat, temp)):
        return im
    if temp:
        im = _temperature(im, temp)
    if b or c or s:
        lut = _tone_lut(b, c, s)
        im = im.point(list(lut) * 3)
    if sat:
        a = np.asarray(im).astype(np.float32)
        y = a @ np.array([0.2126, 0.7152, 0.0722], np.float32)
        a = y[..., None] + (a - y[..., None]) * (1 + sat / 50 * 0.6)
        im = Image.fromarray(np.clip(a + 0.5, 0, 255).astype(np.uint8))
    return im


# ----------------------------------------------------------------------- colore

class ColorEngine:
    """Trasformazioni LittleCMS, in cache per profilo sorgente."""

    def __init__(self, printer_icc: str | Path, display_icc: bytes | str | None = None):
        self.printer_path = str(printer_icc)
        self.printer = ImageCms.getOpenProfile(self.printer_path)
        self.srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
        if display_icc is None:
            self.display = self.srgb
        elif isinstance(display_icc, bytes):
            self.display = ImageCms.ImageCmsProfile(io.BytesIO(display_icc))
        else:
            self.display = ImageCms.getOpenProfile(display_icc)
        self._to_printer: dict[tuple, ImageCms.ImageCmsTransform] = {}
        self._proof = None
        self._to_display: dict[str, ImageCms.ImageCmsTransform] = {}

    def _src(self, icc: bytes | None):
        if not icc:
            return "srgb", self.srgb
        return hashlib.sha1(icc).hexdigest(), ImageCms.ImageCmsProfile(io.BytesIO(icc))

    def to_printer(self, im: Image.Image, icc: bytes | None, precise: bool = True) -> Image.Image:
        """precise: trasformazione LittleCMS non ottimizzata, entro 1 livello da ImageMagick
        (circa 0,5 s a foglio). Per le anteprime basta quella ottimizzata."""
        key, prof = self._src(icc)
        t = self._to_printer.get((key, precise))
        if t is None:
            # NOCACHE: la stessa trasformazione puo' girare in piu' thread contemporaneamente
            flags = ImageCms.Flags.NOCACHE | (ImageCms.Flags.NOOPTIMIZE if precise else 0)
            t = ImageCms.buildTransform(prof, self.printer, "RGB", "RGB",
                                        ImageCms.Intent.PERCEPTUAL, flags=flags)
            self._to_printer[(key, precise)] = t
        return ImageCms.applyTransform(im, t)

    def proof(self, device: Image.Image) -> Image.Image:
        """Come uscira' la stampa, sullo schermo. Colorimetrico relativo con compensazione del
        punto nero: senza, il nero della carta appariva come un velo grigio che in stampa non si
        vede (verificato su una stampa reale il 19/12/2026)."""
        if self._proof is None:
            self._proof = ImageCms.buildTransform(self.printer, self.display, "RGB", "RGB",
                                                  ImageCms.Intent.RELATIVE_COLORIMETRIC,
                                                  flags=ImageCms.Flags.BLACKPOINTCOMPENSATION
                                                  | ImageCms.Flags.NOCACHE)
        return ImageCms.applyTransform(device, self._proof)

    def simulate(self, im: Image.Image, icc: bytes | None) -> Image.Image:
        """Foto -> valori per la stampante -> schermo: la foto come verra' stampata."""
        return self.proof(self.to_printer(im, icc, precise=False))

    def to_display(self, im: Image.Image, icc: bytes | None) -> Image.Image:
        key, prof = self._src(icc)
        if self.display is self.srgb and key == "srgb":
            return im
        t = self._to_display.get(key)
        if t is None:
            t = ImageCms.buildTransform(prof, self.display, "RGB", "RGB",
                                        ImageCms.Intent.PERCEPTUAL, flags=ImageCms.Flags.NOCACHE)
            self._to_display[key] = t
        return ImageCms.applyTransform(im, t)


def render_sheet(img: Image.Image, icc: bytes | None, cal: Calibration, ps: PhotoSettings,
                 engine: ColorEngine, lay: Layout | None = None,
                 precise: bool = True) -> Image.Image:
    """Foglio 1748x1181 con valori gia' corretti per la stampante (da non riconvertire)."""
    lay = lay or layout(img.width, img.height, cal, ps)
    patch = engine.to_printer(adjust(_render_device_patch(img, lay), ps), icc, precise)
    sheet = Image.new("RGB", (SHEET_W, SHEET_H), "white")
    sheet.paste(patch, lay.out[:2])
    round_corners(sheet, lay, cal, ps)
    return sheet


def corner_radius_px(lay: Layout, cal: Calibration, ps: PhotoSettings) -> tuple[float, float]:
    """Raggio degli angoli in pixel del file (orizzontale, verticale); 0 senza bordo."""
    if ps.border_mm <= 0 or ps.corner_mm <= 0:
        return 0.0, 0.0
    w, h = lay.comp[2] - lay.comp[0], lay.comp[3] - lay.comp[1]
    return min(cal.mm_to_px_x(ps.corner_mm), w / 2), min(cal.mm_to_px_y(ps.corner_mm), h / 2)


def round_corners(sheet: Image.Image, lay: Layout, cal: Calibration, ps: PhotoSettings) -> None:
    """Arrotonda gli angoli della foto (bianco fuori), con bordi antialias."""
    rx, ry = corner_radius_px(lay, cal, ps)
    if rx <= 0:
        return
    x0, y0, x1, y1 = lay.comp
    w, h = x1 - x0, y1 - y0
    k = 4                                   # sovracampionamento della maschera
    W, H = w * k, h * k
    ex, ey = max(2, int(round(2 * rx * k))), max(2, int(round(2 * ry * k)))
    hx, hy = ex // 2, ey // 2
    mask = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(mask)
    # angoli neri, poi i quarti di ellisse tornano bianchi
    for ax, ay in ((0, 0), (W - hx, 0), (0, H - hy), (W - hx, H - hy)):
        d.rectangle((ax, ay, ax + hx - 1, ay + hy - 1), fill=0)
    for ax, ay in ((0, 0), (W - ex, 0), (0, H - ey), (W - ex, H - ey)):
        d.ellipse((ax, ay, ax + ex - 1, ay + ey - 1), fill=255)
    mask = mask.resize((w, h), Image.BOX)
    region = sheet.crop((x0, y0, x1, y1))
    sheet.paste(Image.composite(region, Image.new("RGB", (w, h), "white"), mask), (x0, y0))


# ----------------------------------------------------------------------- export

def _exif_with_thumbnail(sheet: Image.Image) -> bytes:
    th_src = sheet.copy()
    th_src.thumbnail((160, 120), Image.LANCZOS)
    th = Image.new("RGB", (160, 120), "black")
    th.paste(th_src, ((160 - th_src.width) // 2, (120 - th_src.height) // 2))
    buf = io.BytesIO()
    th.save(buf, "JPEG", quality=90)
    return piexif.dump({
        "0th": {piexif.ImageIFD.Orientation: 1, piexif.ImageIFD.Software: b"SELPHY Print",
                piexif.ImageIFD.XResolution: (300, 1), piexif.ImageIFD.YResolution: (300, 1),
                piexif.ImageIFD.ResolutionUnit: 2},
        "Exif": {piexif.ExifIFD.ExifVersion: b"0230", piexif.ExifIFD.ColorSpace: 1,
                 piexif.ExifIFD.PixelXDimension: sheet.width,
                 piexif.ExifIFD.PixelYDimension: sheet.height},
        "1st": {piexif.ImageIFD.Compression: 6, piexif.ImageIFD.XResolution: (72, 1),
                piexif.ImageIFD.YResolution: (72, 1), piexif.ImageIFD.ResolutionUnit: 2},
        "thumbnail": buf.getvalue(),
    })


def output_name(src: str | Path, ps: PhotoSettings) -> str:
    stem = Path(src).stem
    if ps.border_mm > 0:
        stem += f"_b{ps.border_mm:g}".replace(".", ",")
    return stem + ".JPG"


def unique_output_names(items: list[tuple[Path, PhotoSettings]]) -> list[str]:
    """Nomi di uscita senza collisioni (es. IMG_1.jpg e IMG_1.tif nella stessa cartella)."""
    seen: dict[str, int] = {}
    out = []
    for src, ps in items:
        name = output_name(src, ps)
        n = seen.get(name.lower(), 0)
        seen[name.lower()] = n + 1
        if n:
            stem = name[:-4]
            name = f"{stem}_{n + 1}.JPG"
        out.append(name)
    return out


def save_for_printer(sheet: Image.Image, dest: str | Path, quality: int = 98) -> None:
    """JPEG baseline, 4:4:4, senza profilo incorporato, con miniatura EXIF per la SELPHY."""
    sheet.save(dest, "JPEG", quality=quality, subsampling=0, progressive=False,
               optimize=False, dpi=(300, 300), exif=_exif_with_thumbnail(sheet))


def export_photo(src: str | Path, dest_dir: str | Path, cal: Calibration, ps: PhotoSettings,
                 engine: ColorEngine, quality: int = 98, name: str | None = None) -> Path:
    img, icc = load_photo(src)
    sheet = render_sheet(img, icc, cal, ps, engine)
    dest = Path(dest_dir) / (name or output_name(src, ps))
    save_for_printer(sheet, dest, quality)
    return dest


def list_photos(folder: str | Path) -> list[Path]:
    return sorted((p for p in Path(folder).iterdir()
                   if p.is_file() and p.suffix.lower() in EXTENSIONS),
                  key=lambda p: p.name.lower())


def has_printer_profile(icc: bytes | None) -> bool:
    return bool(icc) and b"CP1500" in icc
