import io
import shutil
import subprocess
from pathlib import Path

import numpy as np
import piexif
import pytest
from PIL import Image, ImageCms

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core  # noqa: E402

import os
ICC = Path(os.environ.get("SELPHY_ICC", "ICC-Profile165-CP1500c.icc"))
# il profilo Farbenwerk non e' nel repository: senza, i test che ne hanno bisogno vengono saltati
needs_icc = pytest.mark.skipif(not ICC.is_file(), reason="profilo ICC assente (variabile SELPHY_ICC)")
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
CAL = core.Calibration()


@pytest.fixture(scope="module")
def engine():
    if not ICC.is_file():
        pytest.skip("profilo ICC assente (variabile SELPHY_ICC)")
    return core.ColorEngine(ICC)


def gradient(w, h):
    x = np.linspace(0, 255, w).astype("uint8")
    y = np.linspace(0, 255, h).astype("uint8")
    a = np.dstack([np.tile(x, (h, 1)), np.tile(y[:, None], (1, w)), np.full((h, w), 90, "uint8")])
    return Image.fromarray(a)


def white_margins(a):
    w = a.min(2) >= 254
    h, W = w.shape
    r, c = w[h // 2], w[:, W // 2]
    lead = lambda v: int(np.argmin(v))
    return lead(r), lead(r[::-1]), lead(c), lead(c[::-1])


def test_visible_area_matches_measurement():
    assert CAL.visible() == (52, 40, 1686, 1149)
    l = core.layout(6000, 4000, CAL, core.PhotoSettings())
    assert l.comp == (52, 40, 1686, 1149)
    # sbordo di 1 mm sulla carta = ~11 px nel file
    assert l.out == (41, 29, 1697, 1160)


def test_crop_has_ratio_of_composition_area():
    for b in (0, 3, 5, 8):
        l = core.layout(6000, 4000, CAL, core.PhotoSettings(border_mm=b))
        cw, ch = l.comp[2] - l.comp[0], l.comp[3] - l.comp[1]
        r = (l.crop[2] - l.crop[0]) / (l.crop[3] - l.crop[1])
        assert abs(r - cw / ch) < 1e-9


def test_border_is_mm_on_paper():
    l = core.layout(6000, 4000, CAL, core.PhotoSettings(border_mm=5))
    v = CAL.visible()
    left_mm = (l.comp[0] - v[0]) / core.PX_PER_MM * CAL.scale_x
    top_mm = (l.comp[1] - v[1]) / core.PX_PER_MM * CAL.scale_y
    assert abs(left_mm - 5) < 0.1 and abs(top_mm - 5) < 0.1


def test_offsets_move_crop_and_free_axis():
    # 3:2 senza bordo: la foto e' piu' larga dell'area -> si sposta in orizzontale
    c = core.layout(6000, 4000, CAL, core.PhotoSettings())
    assert c.free_x and not c.free_y
    l = core.layout(6000, 4000, CAL, core.PhotoSettings(offset_x=-1))
    r = core.layout(6000, 4000, CAL, core.PhotoSettings(offset_x=1))
    assert l.crop[0] == 0 and abs(r.crop[2] - 6000) < 1e-6
    # con bordo 5 mm l'area e' piu' larga di 3:2 -> si sposta in verticale
    b = core.layout(6000, 4000, CAL, core.PhotoSettings(border_mm=5))
    assert b.free_y and not b.free_x


def test_portrait_offsets_are_in_upright_coords():
    # verticale 4000x6000, senza bordo: nella foto dritta si sposta in verticale
    c = core.layout(4000, 6000, CAL, core.PhotoSettings())
    assert c.portrait and c.free_y and not c.free_x
    top = core.layout(4000, 6000, CAL, core.PhotoSettings(offset_y=-1))
    assert abs(top.crop_upright[1]) < 1e-6  # ritaglio attaccato in alto nella foto dritta
    assert top.crop_upright[2] - top.crop_upright[0] == pytest.approx(4000)


def test_sheet_borderless(engine):
    img = gradient(6000, 4000)
    sheet = core.render_sheet(img, SRGB, CAL, core.PhotoSettings(), engine)
    a = np.asarray(sheet)
    assert sheet.size == (1748, 1181)
    assert white_margins(a) == (41, 1748 - 1697, 29, 1181 - 1160)


def test_sheet_border_white_and_symmetric_on_paper(engine):
    img = gradient(6000, 4000)
    sheet = core.render_sheet(img, SRGB, CAL, core.PhotoSettings(border_mm=5), engine)
    l, r, t, b = white_margins(np.asarray(sheet))
    # bordo visibile = margine nel file - taglio della stampante
    vis = [(l - 52) / core.PX_PER_MM * CAL.scale_x, (r - 62) / core.PX_PER_MM * CAL.scale_x,
           (t - 40) / core.PX_PER_MM * CAL.scale_y, (b - 32) / core.PX_PER_MM * CAL.scale_y]
    assert all(abs(v - 5) < 0.1 for v in vis), vis


def test_bleed_extends_image_beyond_crop(engine):
    # una colonna rossa appena fuori dal ritaglio deve finire nello sbordo, non sparire
    img = Image.new("RGB", (6000, 4000), (128, 128, 128))
    lay = core.layout(6000, 4000, CAL, core.PhotoSettings())
    x = int(lay.crop[0]) - 20
    img.paste((255, 0, 0), (x - 10, 0, x + 10, 4000))
    sheet = np.asarray(core.render_sheet(img, SRGB, CAL, core.PhotoSettings(), engine))
    left_bleed = sheet[600, lay.out[0]:lay.comp[0]]
    assert (left_bleed[:, 0].astype(int) - left_bleed[:, 1] > 80).any()


def test_portrait_rotates_clockwise(engine):
    img = Image.new("RGB", (4000, 6000), (128, 128, 128))
    img.paste((255, 0, 0), (0, 0, 4000, 300))          # rosso in alto nella foto dritta
    sheet = np.asarray(core.render_sheet(img, SRGB, CAL, core.PhotoSettings(), engine)).astype(int)
    right, left = sheet[600, 1680], sheet[600, 60]
    assert right[0] - right[1] > 80 and abs(left[0] - left[1]) < 30


@needs_icc
def test_color_matches_validated_imagemagick_pipeline(engine, tmp_path):
    if sys.platform == "win32" or not shutil.which("convert"):
        pytest.skip("ImageMagick assente (su Windows 'convert' e' un altro programma)")
    img = gradient(600, 400)
    src = tmp_path / "g.png"
    img.save(src, icc_profile=SRGB)
    out = tmp_path / "im.png"
    subprocess.run(["convert", str(src), "-intent", "Perceptual", "-profile", str(ICC),
                    "-strip", str(out)], check=True)
    ref = np.asarray(Image.open(out).convert("RGB")).astype(int)
    ours = np.asarray(engine.to_printer(img, SRGB)).astype(int)
    assert np.abs(ref - ours).max() <= 1


def test_export_file_is_selphy_friendly(engine, tmp_path):
    src = tmp_path / "P1027620.jpg"
    e = piexif.dump({"0th": {piexif.ImageIFD.Orientation: 6}})
    gradient(6000, 4000).save(src, quality=95, icc_profile=SRGB, exif=e)
    dest = core.export_photo(src, tmp_path, CAL, core.PhotoSettings(border_mm=5), engine)
    assert dest.name == "P1027620_b5.JPG"
    im = Image.open(dest)
    assert im.size == (1748, 1181) and im.mode == "RGB"
    assert "icc_profile" not in im.info and not im.info.get("progressive")
    assert im.info["dpi"] == pytest.approx((300, 300))
    ex = piexif.load(str(dest))
    th = Image.open(io.BytesIO(ex["thumbnail"]))
    assert th.size == (160, 120) and ex["0th"][piexif.ImageIFD.Orientation] == 1
    assert im.layers == 3 and im.layer[0][1:3] == im.layer[1][1:3] == (1, 1)  # 4:4:4


def test_output_name_decimal():
    assert core.output_name("a/IMG_1.tif", core.PhotoSettings(border_mm=2.5)) == "IMG_1_b2,5.JPG"
    assert core.output_name("IMG_1.jpeg", core.PhotoSettings()) == "IMG_1.JPG"


def test_no_profile_assumed_srgb(engine):
    img = gradient(600, 400)
    a = np.asarray(engine.to_printer(img, None))
    b = np.asarray(engine.to_printer(img, SRGB))
    assert np.abs(a.astype(int) - b).max() <= 1


def test_zoom_shrinks_crop_and_frees_both_axes():
    full = core.layout(6000, 4000, CAL, core.PhotoSettings())
    half = core.layout(6000, 4000, CAL, core.PhotoSettings(zoom=0.5))
    fw = full.crop[2] - full.crop[0]
    assert half.crop[2] - half.crop[0] == pytest.approx(fw / 2)
    assert half.free_x and half.free_y
    # centrato
    assert (half.crop[0] + half.crop[2]) / 2 == pytest.approx(3000)


@pytest.mark.parametrize("w,h,border", [(6000, 4000, 0), (4000, 6000, 0), (6000, 4000, 5), (4000, 6000, 8)])
def test_settings_for_box_roundtrip(w, h, border):
    ps = core.PhotoSettings(border_mm=border, offset_x=0.3, offset_y=-0.6, zoom=0.62)
    box = core.layout(w, h, CAL, ps).crop_upright
    back = core.settings_for_box(w, h, CAL, ps, box)
    box2 = core.layout(w, h, CAL, back).crop_upright
    assert np.allclose(box, box2, atol=1e-6)


def test_settings_for_box_clamps_inside_photo():
    ps = core.PhotoSettings()
    back = core.settings_for_box(6000, 4000, CAL, ps, (-500, -500, 9000, 9000))
    box = core.layout(6000, 4000, CAL, back).crop_upright
    assert back.zoom == 1.0 and box[0] >= 0 and box[2] <= 6000 + 1e-6


def test_old_state_without_zoom_loads():
    assert core.PhotoSettings.from_dict({"border_mm": 5}).zoom == 1.0


def test_adjust_identity_and_directions():
    img = gradient(256, 64)
    assert core.adjust(img, core.PhotoSettings()) is img
    a = lambda **k: np.asarray(core.adjust(img, core.PhotoSettings(**k))).astype(int)
    base = np.asarray(img).astype(int)
    assert a(brightness=30).mean() > base.mean()
    assert a(brightness=-30).mean() < base.mean()
    gray = np.asarray(core.adjust(img, core.PhotoSettings(saturation=-50))).astype(int)
    assert np.abs(gray[..., 0] - gray[..., 1]).max() > 0  # -50 non azzera del tutto
    assert np.abs(a(saturation=40)[..., 0] - a(saturation=40)[..., 2]).mean() > \
        np.abs(base[..., 0] - base[..., 2]).mean()


@pytest.mark.parametrize("b,c,s", [(50, 50, 50), (-50, -50, -50), (50, -50, 25), (0, 50, 0)])
def test_tone_curve_monotonic_with_fixed_ends(b, c, s):
    lut = core._tone_lut(b, c, s).astype(int)
    assert lut[0] == 0 and lut[255] == 255
    assert (np.diff(lut) >= 0).all()


def test_shadows_lift_dark_tones_only():
    lut = core._tone_lut(0, 0, 40).astype(int)
    assert lut[40] > 40 and abs(lut[230] - 230) <= 2



def test_temperature_warms_and_keeps_gray_luminance():
    img = Image.new("RGB", (8, 8), (128, 128, 128))
    warm = np.asarray(core.adjust(img, core.PhotoSettings(temperature=40))).astype(int)[0, 0]
    cool = np.asarray(core.adjust(img, core.PhotoSettings(temperature=-40))).astype(int)[0, 0]
    assert warm[0] > warm[2] and cool[2] > cool[0]
    y = lambda p: 0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2]
    assert abs(y(warm) - 128) < 4 and abs(y(cool) - 128) < 4


def test_rounded_corners_white_outside_and_symmetric(engine):
    img = Image.new("RGB", (6000, 4000), (40, 40, 40))
    ps = core.PhotoSettings(border_mm=5, corner_mm=4)
    lay = core.layout(6000, 4000, CAL, ps)
    a = np.asarray(core.render_sheet(img, SRGB, CAL, ps, engine)).astype(int)
    x0, y0, x1, y1 = lay.comp
    assert a[y0, x0].min() >= 250 and a[y1 - 1, x1 - 1].min() >= 250   # angoli bianchi
    assert a[(y0 + y1) // 2, x0 + 2].max() < 120                         # lati pieni
    tl = (a[y0:y0 + 60, x0:x0 + 60] > 200).all(2).sum()
    br = (a[y1 - 60:y1, x1 - 60:x1] > 200).all(2).sum()
    assert abs(tl - br) <= 6
    # senza bordo gli angoli non si arrotondano
    assert core.corner_radius_px(core.layout(6000, 4000, CAL, core.PhotoSettings(corner_mm=4)),
                                 CAL, core.PhotoSettings(corner_mm=4)) == (0.0, 0.0)


def test_unique_output_names():
    ps = core.PhotoSettings()
    names = core.unique_output_names([(Path("a/IMG.jpg"), ps), (Path("a/IMG.tif"), ps), (Path("b.png"), ps)])
    assert names == ["IMG.JPG", "IMG_2.JPG", "b.JPG"]
