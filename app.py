"""SELPHY Print: prepara le foto esportate da darktable per la Canon SELPHY CP1500."""
from __future__ import annotations

import json
import os
import sys
import time
import traceback
from collections import OrderedDict
from pathlib import Path

from PIL import Image, ImageCms
from PySide6.QtCore import (QEvent, QObject, QRect, QRectF, QRunnable, QSettings, QSize, Qt, QThreadPool,
                            QTimer, Signal, QPointF)
from PySide6.QtGui import (QAction, QBrush, QColor, QIcon, QImage, QKeySequence, QPainter,
                           QPainterPath, QPalette, QPen, QPixmap, QStandardItem, QStandardItemModel)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox,
                               QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QFrame, QListView, QMainWindow, QScrollArea, QSizePolicy, QMessageBox, QProgressDialog,
                               QMenu, QPushButton, QRadioButton, QSlider, QToolButton, QSpinBox, QSplitter, QStyle,
                               QStyledItemDelegate, QToolBar,
                               QVBoxLayout, QWidget)

import core
import drives
import icons

APP = "SELPHY Print"
STATE_FILE = "selphy.json"
THUMB = 220
THUMB_ROLE = Qt.UserRole + 1
PREVIEW_SIDE = 2000


# ------------------------------------------------------------------- utilita'

def pil_to_qimage(im: Image.Image) -> QImage:
    im = im.convert("RGB")
    data = im.tobytes("raw", "RGB")
    return QImage(data, im.width, im.height, 3 * im.width, QImage.Format_RGB888).copy()


def profile_name(icc: bytes | None) -> str:
    if not icc:
        return "senza profilo (sRGB)"
    try:
        import io
        return ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(icc))).strip()
    except Exception:
        return "profilo illeggibile"


def find_default_icc() -> str:
    cands = []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cands.append(Path(local) / "darktable" / "color" / "out")
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    cands += [base, Path(sys.argv[0]).resolve().parent]
    for d in cands:
        if d.is_dir():
            for p in sorted(d.glob("*.ic*")):
                try:
                    if b"CP1500" in p.read_bytes():
                        return str(p)
                except OSError:
                    pass
    return ""


def display_profile():
    try:
        p = ImageCms.get_display_profile()
        if p is not None:
            return p.tobytes()
    except Exception:
        pass
    return None


def resolution_message(w, h, cal, ps):
    """(livello, testo) per la risoluzione di stampa; livello 'ok' -> nessun avviso."""
    try:
        lay = core.layout(w, h, cal, ps)
    except ValueError:
        return "ok", ""
    ppi = core.print_ppi(lay, cal)
    level = core.resolution_level(ppi)
    if level == "ok":
        return level, ""
    full = core.layout(w, h, cal, core.PhotoSettings(border_mm=ps.border_mm))
    photo_small = core.resolution_level(core.print_ppi(full, cal)) != "ok"
    cause = "foto troppo piccola" if photo_small else "allarga il ritaglio"
    if level == "warn":
        return level, f"Risoluzione ridotta: {ppi:.0f} ppi su {core.PPI_NATIVE}, meno nitida da vicino ({cause})"
    return level, f"Risoluzione bassa: {ppi:.0f} ppi su {core.PPI_NATIVE}, stampa sfocata ({cause})"


def resource(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    return base / name


# ------------------------------------------------------------------ lavori in background

class Signals(QObject):
    done = Signal(object, object)       # chiave, risultato
    failed = Signal(object, str)
    progress = Signal(int, str)


class Task(QRunnable):
    def __init__(self, key, fn, *args):
        super().__init__()
        self.key, self.fn, self.args = key, fn, args
        self.signals = Signals()

    def run(self):
        try:
            res = self.fn(*self.args)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            self.signals.failed.emit(self.key, str(e))
            return
        self.signals.done.emit(self.key, res)


def make_thumb(path: Path, engine: core.ColorEngine | None):
    im, icc = core.load_photo(path, max_side=THUMB * 4)
    size = core.upright_size(path)
    im.thumbnail((THUMB * 2, THUMB * 2), Image.LANCZOS)      # 2x: nitide anche su schermi HiDPI
    if engine:
        im = engine.to_display(im, icc)
    return pil_to_qimage(im), icc, size


def load_preview(path: Path):
    im, icc = core.load_photo(path, max_side=PREVIEW_SIDE)
    return im, icc, core.upright_size(path)


# ------------------------------------------------------------------ anteprima

class PreviewView(QWidget):
    """Mostra la foto con il ritaglio (spostabile e ridimensionabile) o il foglio stampato."""
    dragged = Signal(float, float)          # spostamento, in pixel della foto originale dritta
    resized = Signal(str, float, float)     # angolo trascinato ("tl", "tr", "bl", "br") e spostamento
    zoomed = Signal(float)                  # fattore di scala del ritaglio (rotellina)
    dragFinished = Signal()
    HANDLE = 12

    def __init__(self):
        super().__init__()
        self.setMinimumSize(480, 340)
        self.pix: QPixmap | None = None
        self.mode = "crop"
        self.crop: QRectF | None = None      # nella pixmap
        self.radius = (0.0, 0.0)
        self.badge = ""
        self.src_scale = 1.0                 # px originale per px pixmap
        self.visible: QRectF | None = None   # nel foglio
        self.message = "Apri una cartella"
        self._drag = None
        self._corner = None
        self.vz = 1.0                        # zoom dell'anteprima di stampa (1 = foglio intero)
        self.vc = QPointF()                  # punto del foglio al centro della vista
        self._pan = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

    def set_crop(self, pix, crop, src_scale, radius=(0.0, 0.0)):
        self.mode, self.pix, self.crop, self.src_scale = "crop", pix, crop, src_scale
        self.radius = radius                 # raggio degli angoli, in px della pixmap
        self.update()

    def set_sheet(self, pix, visible, keep_zoom=False):
        """keep_zoom: stessa foto ricalcolata (ritocchi, risoluzione piena): lo zoom resta."""
        same_size = self.pix is not None and self.pix.size() == pix.size()
        self.mode, self.pix, self.visible = "sheet", pix, visible
        if not (keep_zoom and same_size):
            self.vz = 1.0
            self.vc = QPointF(pix.width() / 2, pix.height() / 2)
        self.setCursor(Qt.OpenHandCursor if self.vz > 1 else Qt.ArrowCursor)
        self.update()

    def set_message(self, text):
        self.pix, self.message = None, text
        self.update()

    def _fit(self) -> float:
        return min((self.width() - 30) / self.pix.width(), (self.height() - 30) / self.pix.height())

    def _target(self) -> QRectF:
        pw, ph = self.pix.width(), self.pix.height()
        if self.mode != "sheet" or self.vz <= 1.0:
            s = self._fit()
            w, h = pw * s, ph * s
            return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)
        s = self._fit() * self.vz
        cx = min(max(self.vc.x(), 0), pw); cy = min(max(self.vc.y(), 0), ph)
        return QRectF(self.width() / 2 - cx * s, self.height() / 2 - cy * s, pw * s, ph * s)

    def _crop_on_screen(self) -> QRectF:
        t = self._target(); k = t.width() / self.pix.width()
        return QRectF(t.x() + self.crop.x() * k, t.y() + self.crop.y() * k,
                      self.crop.width() * k, self.crop.height() * k)

    def _corners(self):
        c = self._crop_on_screen()
        return {"tl": c.topLeft(), "tr": c.topRight(), "bl": c.bottomLeft(), "br": c.bottomRight()}

    def _corner_at(self, pos):
        if self.mode != "crop" or self.pix is None or self.crop is None:
            return None
        for name, pt in self._corners().items():
            if abs(pos.x() - pt.x()) <= self.HANDLE and abs(pos.y() - pt.y()) <= self.HANDLE:
                return name
        return None

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(60, 60, 60))
        if self.pix is None:
            p.setPen(QColor(200, 200, 200))
            p.drawText(self.rect(), Qt.AlignCenter, self.message)
            return
        t = self._target()
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawPixmap(t, self.pix, QRectF(self.pix.rect()))
        k = t.width() / self.pix.width()
        if self.mode == "crop" and self.crop is not None:
            c = self._crop_on_screen()
            rx, ry = self.radius[0] * k, self.radius[1] * k
            path = QPainterPath(); path.addRect(t)
            inner = QPainterPath(); inner.addRoundedRect(c, rx, ry)
            p.fillPath(path.subtracted(inner), QColor(0, 0, 0, 150))
            p.setPen(QPen(QColor(255, 200, 0), 3 if self.hasFocus() else 2)); p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(c, rx, ry)
            p.setBrush(QColor(255, 200, 0)); p.setPen(QPen(QColor(40, 40, 40), 1))
            h = self.HANDLE
            for pt in self._corners().values():
                p.drawRect(QRectF(pt.x() - h / 2, pt.y() - h / 2, h, h))
        if self.mode == "sheet" and self.visible is not None:
            v = QRectF(t.x() + self.visible.x() * k, t.y() + self.visible.y() * k,
                       self.visible.width() * k, self.visible.height() * k)
            path = QPainterPath(); path.addRect(t)
            inner = QPainterPath(); inner.addRect(v)
            p.fillPath(path.subtracted(inner), QColor(60, 60, 60, 190))
            p.setPen(QPen(QColor(255, 200, 0), 1, Qt.DashLine)); p.drawRect(v)
        if self.badge:
            p.setFont(self.font())
            r = QRectF(12, 12, p.fontMetrics().horizontalAdvance(self.badge) + 20, 26)
            p.setPen(Qt.NoPen); p.setBrush(QColor(0, 0, 0, 170)); p.drawRoundedRect(r, 6, 6)
            p.setPen(Qt.white); p.drawText(r, Qt.AlignCenter, self.badge)

    def mousePressEvent(self, e):
        self.setFocus()
        if self.mode == "sheet" and self.pix is not None and self.vz > 1:
            self._pan = e.position(); self.setCursor(Qt.ClosedHandCursor)
            return
        if self.mode != "crop" or self.pix is None or self.crop is None:
            return
        self._corner = self._corner_at(e.position())
        if self._corner or self._crop_on_screen().contains(e.position()):
            self._drag = e.position()
            if not self._corner:
                self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._pan is not None:
            d = e.position() - self._pan
            self._pan = e.position()
            s = self._fit() * self.vz
            self.vc = QPointF(self.vc.x() - d.x() / s, self.vc.y() - d.y() / s)
            self.update()
            return
        if self.mode == "sheet":
            return
        if self._drag is None:
            c = self._corner_at(e.position())
            if c:
                self.setCursor(Qt.SizeFDiagCursor if c in ("tl", "br") else Qt.SizeBDiagCursor)
            elif self.mode == "crop" and self.pix is not None and self.crop is not None \
                    and self._crop_on_screen().contains(e.position()):
                self.setCursor(Qt.OpenHandCursor)
            else:
                self.setCursor(Qt.ArrowCursor)
            return
        d = e.position() - self._drag
        self._drag = e.position()
        k = self._target().width() / self.pix.width() / self.src_scale
        if self._corner:
            self.resized.emit(self._corner, d.x() / k, d.y() / k)
        else:
            self.dragged.emit(d.x() / k, d.y() / k)

    def mouseReleaseEvent(self, _):
        if self._pan is not None:
            self._pan = None
            self.setCursor(Qt.OpenHandCursor if self.vz > 1 else Qt.ArrowCursor)
            return
        if self._drag is not None:
            self._drag = self._corner = None
            self.setCursor(Qt.ArrowCursor)
            self.dragFinished.emit()

    compareKey = Signal(bool)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key_Backslash and not e.isAutoRepeat():
            self.compareKey.emit(False)
            return
        super().keyReleaseEvent(e)

    def keyPressEvent(self, e):
        """Frecce: microspostamenti (Maiusc: passo 10 volte piu' grande). +/-: dimensione.
        Tasto \\ tenuto premuto: foto senza ritocchi."""
        if e.key() == Qt.Key_Backslash:
            if not e.isAutoRepeat():
                self.compareKey.emit(True)
            return
        if self.mode != "crop" or self.pix is None or self.crop is None:
            return super().keyPressEvent(e)
        step = self.crop.width() * self.src_scale * (0.02 if e.modifiers() & Qt.ShiftModifier else 0.002)
        moves = {Qt.Key_Left: (-step, 0), Qt.Key_Right: (step, 0),
                 Qt.Key_Up: (0, -step), Qt.Key_Down: (0, step)}
        if e.key() in moves:
            self.dragged.emit(*moves[e.key()])
            self.dragFinished.emit()
        elif e.key() in (Qt.Key_Plus, Qt.Key_Equal):
            self.zoomed.emit(1 / 0.98); self.dragFinished.emit()
        elif e.key() == Qt.Key_Minus:
            self.zoomed.emit(0.98); self.dragFinished.emit()
        else:
            super().keyPressEvent(e)

    def focusInEvent(self, e):
        self.update(); super().focusInEvent(e)

    def focusOutEvent(self, e):
        self.update(); super().focusOutEvent(e)

    def mouseDoubleClickEvent(self, e):
        if self.mode == "sheet" and self.pix is not None:
            if self.vz > 1:
                self.vz = 1.0
            else:
                self._zoom_at(e.position(), 1 / self._fit())     # 1:1 sul punto cliccato
            self.setCursor(Qt.OpenHandCursor if self.vz > 1 else Qt.ArrowCursor)
            self.update()

    def _zoom_at(self, pos, new_vz):
        """Zoom dell'anteprima di stampa tenendo fermo il punto del foglio sotto il mouse."""
        t = self._target(); s = t.width() / self.pix.width()
        q = QPointF((pos.x() - t.x()) / s, (pos.y() - t.y()) / s)
        self.vz = min(max(new_vz, 1.0), 4 / self._fit())        # fino a 4 pixel schermo per pixel stampa
        if self.vz <= 1.0:
            self.vc = QPointF(self.pix.width() / 2, self.pix.height() / 2)
            return
        s2 = self._fit() * self.vz
        self.vc = QPointF(q.x() - (pos.x() - self.width() / 2) / s2,
                          q.y() - (pos.y() - self.height() / 2) / s2)

    def wheelEvent(self, e):
        if self.mode == "sheet" and self.pix is not None:
            steps = e.angleDelta().y() / 120
            if steps:
                self._zoom_at(e.position(), self.vz * 1.2 ** steps)
                self.setCursor(Qt.OpenHandCursor if self.vz > 1 else Qt.ArrowCursor)
                self.update()
            return
        if self.mode == "crop" and self.pix is not None:
            steps = e.angleDelta().y() / 120
            if steps:
                self.zoomed.emit(0.95 ** steps)
                self.dragFinished.emit()

    def resizeEvent(self, e):
        self.update()


# ------------------------------------------------------------------ impostazioni

class SettingsDialog(QDialog):
    def __init__(self, parent, icc, cal: core.Calibration, default_border, quality):
        super().__init__(parent)
        self.setWindowTitle("Impostazioni")
        f = QFormLayout(self)
        row = QHBoxLayout()
        self.icc = QLineEdit(icc)
        b = QPushButton("Sfoglia...")
        b.clicked.connect(self.browse)
        row.addWidget(self.icc); row.addWidget(b)
        self.icc.setToolTip("ICC-Profile165-CP1500c.icc (Farbenwerk)")
        f.addRow("Profilo ICC della SELPHY", row)

        self.cuts = []
        for label, val in (("Taglio sinistra (px)", cal.cut_left), ("Taglio su (px)", cal.cut_top),
                           ("Taglio destra (px)", cal.cut_right), ("Taglio giu' (px)", cal.cut_bottom)):
            s = QDoubleSpinBox(); s.setRange(0, 200); s.setDecimals(1); s.setValue(val)
            s.setToolTip("Pixel del file tagliati su quel lato (dalla griglia)")
            self.cuts.append(s); f.addRow(label, s)
        self.sx = QDoubleSpinBox(); self.sx.setRange(0.9, 1.3); self.sx.setDecimals(4); self.sx.setValue(cal.scale_x)
        self.sy = QDoubleSpinBox(); self.sy.setRange(0.9, 1.3); self.sy.setDecimals(4); self.sy.setValue(cal.scale_y)
        for w in (self.sx, self.sy):
            w.setToolTip("Ingrandimento della stampante senza bordi (dalla griglia)")
        f.addRow("Ingrandimento orizzontale", self.sx)
        f.addRow("Ingrandimento verticale", self.sy)
        self.bleed = QDoubleSpinBox(); self.bleed.setRange(0, 4); self.bleed.setSingleStep(0.5); self.bleed.setValue(cal.bleed_mm)
        self.bleed.setToolTip("Margine di sicurezza oltre l'area visibile, senza bordo")
        f.addRow("Sbordo senza bordo (mm)", self.bleed)
        self.border = QDoubleSpinBox(); self.border.setRange(0.5, 20); self.border.setSingleStep(0.5); self.border.setValue(default_border)
        self.border.setToolTip("Proposto quando scegli Bordo bianco")
        f.addRow("Bordo predefinito (mm)", self.border)
        self.quality = QSpinBox(); self.quality.setRange(80, 100); self.quality.setValue(quality)
        self.quality.setToolTip("98 consigliato")
        f.addRow("Qualita' JPEG", self.quality)
        reset = QPushButton("Ripristina la calibrazione misurata")
        reset.clicked.connect(self.reset)
        f.addRow(reset)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        f.addRow(bb)

    def browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "Profilo ICC", self.icc.text(), "Profili ICC (*.icc *.icm)")
        if p:
            self.icc.setText(p)

    def reset(self):
        d = core.Calibration()
        for s, v in zip(self.cuts, (d.cut_left, d.cut_top, d.cut_right, d.cut_bottom)):
            s.setValue(v)
        self.sx.setValue(d.scale_x); self.sy.setValue(d.scale_y); self.bleed.setValue(d.bleed_mm)

    def calibration(self) -> core.Calibration:
        l, t, r, b = (s.value() for s in self.cuts)
        return core.Calibration(l, t, r, b, self.sx.value(), self.sy.value(), self.bleed.value())


class ThumbDelegate(QStyledItemDelegate):
    """Miniatura, casella di export, nome e bordo; evidenzia la selezione senza tingere la foto."""
    PAD = 8

    def sizeHint(self, option, index):
        return QSize(THUMB + 2 * self.PAD, THUMB + 2 * self.PAD + 40)

    def _check_rect(self, rect):
        return QRect(rect.x() + self.PAD + 4, rect.y() + self.PAD + 4, 22, 22)

    def paint(self, p: QPainter, option, index):
        p.save()
        p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(option.rect).adjusted(3, 3, -3, -3)
        selected = bool(option.state & QStyle.State_Selected)
        if selected:
            p.setPen(QPen(QColor(40, 110, 220), 2.5)); p.setBrush(QColor(40, 110, 220, 40))
            p.drawRoundedRect(r, 8, 8)
        elif option.state & QStyle.State_MouseOver:
            p.setPen(Qt.NoPen); p.setBrush(QColor(0, 0, 0, 14))
            p.drawRoundedRect(r, 8, 8)
        pm = index.data(THUMB_ROLE)
        if pm is not None:
            p.drawPixmap(QRectF(r.x() + (r.width() - THUMB) / 2, r.y() + self.PAD - 3, THUMB, THUMB),
                         pm, QRectF(pm.rect()))
        cr = QRectF(self._check_rect(option.rect))
        checked = index.data(Qt.CheckStateRole) == Qt.Checked.value or index.data(Qt.CheckStateRole) == Qt.Checked
        p.setPen(QPen(QColor(40, 40, 40, 160), 1.2)); p.setBrush(QColor(40, 150, 70) if checked else QColor(255, 255, 255, 230))
        p.drawRoundedRect(cr, 5, 5)
        if checked:
            p.setPen(QPen(Qt.white, 2.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPolyline([QPointF(cr.x() + 5, cr.y() + 11), QPointF(cr.x() + 9, cr.y() + 16),
                            QPointF(cr.x() + 17, cr.y() + 6)])
        lines = (index.data(Qt.DisplayRole) or "").split("\n")
        tr = QRect(int(r.x()) + 4, int(r.y()) + THUMB + self.PAD, int(r.width()) - 8, 18)
        p.setPen(option.palette.color(QPalette.Text))
        fm = p.fontMetrics()
        p.drawText(tr, Qt.AlignHCenter | Qt.AlignVCenter, fm.elidedText(lines[0], Qt.ElideMiddle, tr.width()))
        if len(lines) > 1:
            f = p.font(); f.setBold(True); p.setFont(f)
            p.setPen(QColor(40, 110, 220) if "bordo " in lines[1] else QColor(120, 120, 120))
            p.drawText(tr.translated(0, 18), Qt.AlignHCenter | Qt.AlignVCenter, lines[1])
        p.restore()

    def editorEvent(self, event, model, option, index):
        if event.type() == QEvent.MouseButtonRelease and self._check_rect(option.rect).contains(event.position().toPoint()):
            cur = index.data(Qt.CheckStateRole) in (Qt.Checked, Qt.Checked.value)
            model.setData(index, Qt.Unchecked if cur else Qt.Checked, Qt.CheckStateRole)
            return True
        if event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonDblClick) and \
                self._check_rect(option.rect).contains(event.position().toPoint()):
            return True
        return False


# ------------------------------------------------------------------ finestra principale

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP)
        self.resize(1400, 860)
        self.qs = QSettings("SELPHYPrint", "SELPHYPrint")
        self.pool = QThreadPool.globalInstance()
        self.tasks = set()                       # riferimenti ai Task in corso
        self.folder: Path | None = None
        self.photos: list[Path] = []
        self.state: dict[str, core.PhotoSettings] = {}
        self.info: dict[str, tuple] = {}         # nome -> (thumb QImage, icc, upright size)
        self.cache: OrderedDict[str, tuple] = OrderedDict()   # anteprime caricate
        self.full: OrderedDict[str, tuple] = OrderedDict()    # foto a piena risoluzione
        self.full_pending: set[str] = set()
        self.sheet_cache: OrderedDict[tuple, tuple] = OrderedDict()   # anteprime di stampa pronte
        self.crop_cache: OrderedDict[tuple, QPixmap] = OrderedDict()
        self.compare = False
        self.undo_stack: list[dict] = []
        self.redo_stack: list[dict] = []
        self._last_kind, self._last_time = None, 0.0
        self.current: str | None = None
        self.preview_mode = "crop"
        self.render_gen = 0
        self._updating = False

        self.load_app_settings()
        self.build_ui()
        self.save_timer = QTimer(self, singleShot=True, interval=400, timeout=self.save_state)
        self.render_timer = QTimer(self, singleShot=True, interval=120, timeout=self.render_preview)
        last = self.qs.value("last_folder", "")
        if last and Path(last).is_dir():
            QTimer.singleShot(0, lambda: self.open_folder(last))

    # ---- impostazioni applicazione
    def load_app_settings(self):
        d = core.Calibration()
        g = lambda k, v: float(self.qs.value(k, v))
        self.cal = core.Calibration(g("cut_left", d.cut_left), g("cut_top", d.cut_top),
                                    g("cut_right", d.cut_right), g("cut_bottom", d.cut_bottom),
                                    g("scale_x", d.scale_x), g("scale_y", d.scale_y),
                                    g("bleed_mm", d.bleed_mm))
        self.default_border = g("default_border", 5.0)
        self.quality = int(self.qs.value("quality", 98))
        self.icc_path = self.qs.value("icc", "") or find_default_icc()
        self.make_engine()

    def make_engine(self):
        self.engine = None
        if self.icc_path and Path(self.icc_path).is_file():
            try:
                self.engine = core.ColorEngine(self.icc_path, display_profile())
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, APP, f"Profilo ICC non valido:\n{e}")

    def open_settings(self):
        dlg = SettingsDialog(self, self.icc_path, self.cal, self.default_border, self.quality)
        if dlg.exec() != QDialog.Accepted:
            return
        self.cal = dlg.calibration()
        self.default_border = dlg.border.value()
        self.quality = dlg.quality.value()
        self.icc_path = dlg.icc.text().strip()
        for k, v in (("cut_left", self.cal.cut_left), ("cut_top", self.cal.cut_top),
                     ("cut_right", self.cal.cut_right), ("cut_bottom", self.cal.cut_bottom),
                     ("scale_x", self.cal.scale_x), ("scale_y", self.cal.scale_y),
                     ("bleed_mm", self.cal.bleed_mm), ("default_border", self.default_border),
                     ("quality", self.quality), ("icc", self.icc_path)):
            self.qs.setValue(k, v)
        self.make_engine()
        self.cache.clear()
        self.update_banner()
        for r in range(self.model.rowCount()):
            self.decorate(self.model.item(r))
        self.update_controls()
        self.refresh_preview()

    # ---- interfaccia
    def build_ui(self):
        tb = QToolBar(); tb.setMovable(False); tb.setFloatable(False); self.addToolBar(tb)
        tb.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        tb.setIconSize(QSize(24, 24))
        tb.setStyleSheet(
            "QToolBar { spacing: 4px; padding: 6px 10px; border: none; border-bottom: 1px solid #d6d9de; }"
            "QToolButton { padding: 4px 10px; border-radius: 6px; min-width: 70px; }"
            "QToolButton:hover { background: #e7eaef; }"
            "QToolButton:pressed { background: #d6dbe3; }"
            "QToolButton#primary { background: #2a6fdb; color: white; font-weight: bold; }"
            "QToolButton#primary:hover { background: #2462c4; }"
            "QToolButton#primary:disabled { background: #a9c2ec; }"
            "QToolButton#primary { padding-right: 16px; }"
            "QToolButton#primary::menu-button { width: 14px; border-left: 1px solid #1f58b3;"
            " border-top-right-radius: 6px; border-bottom-right-radius: 6px; }"
            "QToolButton#primary::menu-button:hover { background: #1f58b3; }"
            f"QToolButton#primary::menu-arrow {{ image: url({icons.menu_arrow_file()}); width: 8px; height: 5px; }}")

        def act(text, fn, tip, icon_name, key=None, keys=None):
            a = QAction(icons.icon(icon_name), text, self); a.triggered.connect(fn)
            if key:
                a.setShortcuts([QKeySequence(k) for k in (keys or [key])])
                tip += f" ({QKeySequence(key).toString(QKeySequence.NativeText)})"
            a.setToolTip(tip)
            tb.addAction(a); return a

        def spacer():
            w = QWidget(); w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred); tb.addWidget(w)

        act("Apri", self.choose_folder, "Apri la cartella con le foto", "folder", "Ctrl+O")
        tb.addSeparator()
        self.undo_action = act("Annulla", self.undo, "Annulla", "undo", "Ctrl+Z")
        self.redo_action = act("Ripeti", self.redo, "Ripeti", "redo", "Ctrl+Y", ["Ctrl+Y", "Ctrl+Shift+Z"])
        self.undo_action.setEnabled(False); self.redo_action.setEnabled(False)
        tb.addSeparator()
        self.all_action = act("Seleziona tutte", self.toggle_all,
                              "Seleziona o deseleziona tutte le foto per l'export", "check_off", "Ctrl+Shift+A")
        spacer()
        act("Impostazioni", self.open_settings, "Profilo ICC, calibrazione, valori predefiniti", "settings")
        tb.addSeparator()
        self.export_action = QAction(icons.icon("export", "white", "#eef3fc"), "Esporta", self)
        self.export_action.triggered.connect(lambda: self.export())
        self.export_action.setShortcut(QKeySequence("Ctrl+E"))
        self.export_menu = QMenu(self)
        self.export_menu.aboutToShow.connect(self.fill_export_menu)
        self.export_action.setMenu(self.export_menu)
        tb.addAction(self.export_action)
        eb = tb.widgetForAction(self.export_action)
        eb.setObjectName("primary"); eb.setPopupMode(QToolButton.MenuButtonPopup)
        self.eject_action = act("Espelli", self.eject, "Espelli la chiavetta in sicurezza", "eject")
        self.eject_action.setVisible(drives.WINDOWS)
        self.eject_action.setEnabled(False)
        self.target_timer = QTimer(self, interval=2000, timeout=self.update_export_target)
        self.target_timer.start()

        # ---- elenco foto
        self.model = QStandardItemModel(self)
        self.model.itemChanged.connect(self.item_changed)
        self.list = QListView()
        self.list.setModel(self.model)
        self.list.setViewMode(QListView.IconMode)
        self.list.setResizeMode(QListView.Adjust)
        self.list.setMovement(QListView.Static)
        self.list.setIconSize(QSize(THUMB, THUMB))
        self.list.setMouseTracking(True)
        self.list.setItemDelegate(ThumbDelegate(self.list))
        self.list.setSpacing(6)
        self.list.setUniformItemSizes(True)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.verticalScrollBar().setSingleStep(40)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.selectionModel().selectionChanged.connect(self.selection_changed)
        self.list.selectionModel().currentChanged.connect(lambda *_: self.current_changed())
        toggle = QAction(self); toggle.setShortcut(QKeySequence(Qt.Key_Space))
        toggle.setShortcutContext(Qt.WidgetShortcut)
        toggle.triggered.connect(self.toggle_selected); self.list.addAction(toggle)

        # ---- anteprima (colonna centrale)
        center = QWidget(); cl = QVBoxLayout(center); cl.setContentsMargins(6, 6, 6, 6)
        self.banner = QLabel(); self.banner.setWordWrap(True)
        self.banner.setStyleSheet("background:#7a4a00;color:white;padding:6px;")
        cl.addWidget(self.banner)
        modes = QHBoxLayout()
        self.mode_crop = QRadioButton("Ritaglio"); self.mode_sheet = QRadioButton("Anteprima stampa")
        self.mode_crop.setToolTip("Trascina per spostare, angoli o rotellina per ridimensionare.\n"
                                  "Dopo un clic: frecce per spostare di poco (Maiusc: di piu'), + e - per la dimensione")
        self.mode_sheet.setToolTip("Il foglio come verra' stampato. Tratteggio: cio' che resta dopo lo strappo.\n"
                                   "Rotellina: zoom; trascina per spostarti; doppio clic: 1:1 / intero")
        self.mode_crop.setChecked(True)
        mg = QButtonGroup(self); mg.addButton(self.mode_crop); mg.addButton(self.mode_sheet)
        self.mode_crop.toggled.connect(self.mode_changed)
        modes.addWidget(self.mode_crop); modes.addWidget(self.mode_sheet); modes.addStretch()
        self.bt_compare = QPushButton(icons.icon("eye"), " Prima")
        self.bt_compare.setIconSize(QSize(18, 18))
        self.bt_compare.setToolTip("Tieni premuto per vedere la foto senza ritocchi (anche tasto \\)")
        self.bt_compare.pressed.connect(lambda: self.set_compare(True))
        self.bt_compare.released.connect(lambda: self.set_compare(False))
        modes.addWidget(self.bt_compare)
        cl.addLayout(modes)
        self.view = PreviewView()
        self.view.dragged.connect(self.crop_dragged)
        self.view.resized.connect(self.crop_resized)
        self.view.zoomed.connect(self.crop_zoomed)
        self.view.dragFinished.connect(self.crop_drag_finished)
        self.view.compareKey.connect(self.set_compare)
        cl.addWidget(self.view, 1)
        self.hint = QLabel(); self.hint.setWordWrap(True); self.hint.hide()
        cl.addWidget(self.hint)

        # ---- comandi (colonna destra)
        panel = QWidget(); pl = QVBoxLayout(panel); pl.setContentsMargins(8, 8, 8, 8); pl.setSpacing(10)
        self.box = panel
        self.lb_title = QLabel(); f = self.lb_title.font(); f.setBold(True); f.setPointSizeF(f.pointSizeF() * 1.15)
        self.lb_title.setFont(f); self.lb_title.setWordWrap(True)
        pl.addWidget(self.lb_title)
        self.cb_export = QCheckBox("Selezionata per l'export"); self.cb_export.setTristate(False)
        self.cb_export.setToolTip("Come la casella sulla miniatura (Spazio)")
        self.cb_export.clicked.connect(self.ui_export_changed)
        pl.addWidget(self.cb_export)

        g_border = QGroupBox("Bordo"); gb = QGridLayout(g_border)
        self.rb_none = QRadioButton("Senza"); self.rb_border = QRadioButton("Bianco")
        self.rb_none.setToolTip("La foto riempie il foglio")
        self.rb_border.setToolTip("Cornice bianca uguale sui quattro lati")
        self.bg = QButtonGroup(self); self.bg.setExclusive(False)
        self.bg.addButton(self.rb_none); self.bg.addButton(self.rb_border)
        self.rb_none.clicked.connect(lambda: self.ui_border_changed(False))
        self.rb_border.clicked.connect(lambda: self.ui_border_changed(True))
        self.sp_border = QDoubleSpinBox(); self.sp_border.setRange(0.5, 20); self.sp_border.setSingleStep(0.5)
        self.sp_border.setSuffix(" mm"); self.sp_border.setValue(self.default_border)
        self.sp_border.setToolTip("Larghezza del bordo sulla carta")
        self.sp_border.valueChanged.connect(self.ui_border_value)
        self.lb_corner = QLabel("Angoli")
        self.sp_corner = QDoubleSpinBox(); self.sp_corner.setRange(0, 15); self.sp_corner.setSingleStep(0.5)
        self.sp_corner.setSuffix(" mm"); self.sp_corner.setSpecialValueText("squadrati")
        self.sp_corner.setToolTip("Raggio degli angoli arrotondati (solo con il bordo)")
        self.lb_corner.setToolTip(self.sp_corner.toolTip())
        self.sp_corner.valueChanged.connect(self.ui_corner_value)
        self.lb_width = QLabel("Larghezza")
        gb.addWidget(self.rb_none, 0, 0); gb.addWidget(self.rb_border, 0, 1)
        gb.addWidget(self.lb_width, 1, 0); gb.addWidget(self.sp_border, 1, 1)
        gb.addWidget(self.lb_corner, 2, 0); gb.addWidget(self.sp_corner, 2, 1)
        pl.addWidget(g_border)

        g_crop = QGroupBox("Ritaglio"); gc = QHBoxLayout(g_crop)
        self.bt_center = QPushButton("Centra"); self.bt_center.clicked.connect(self.center_crop)
        self.bt_center.setToolTip("Al centro, stessa dimensione")
        self.bt_full = QPushButton("Massimo"); self.bt_full.clicked.connect(self.full_crop)
        self.bt_full.setToolTip("Il piu' grande possibile, centrato")
        gc.addWidget(self.bt_center); gc.addWidget(self.bt_full)
        pl.addWidget(g_crop)

        g_adj = QGroupBox("Ritocchi per la stampa"); grid = QGridLayout(g_adj); grid.setColumnStretch(1, 1)
        self.sliders = {}
        for row, (key, label, tip) in enumerate((
                ("brightness", "Luminosita'", "Toni medi; nero e bianco fissi"),
                ("contrast", "Contrasto", "Curva a S"),
                ("shadows", "Ombre", "Apre o chiude solo le zone scure"),
                ("saturation", "Saturazione", "Intensita' dei colori"),
                ("temperature", "Temperatura", "Piu' fredda (-) o piu' calda (+)"))):
            lb = QLabel(label); lb.setToolTip(tip)
            sl = QSlider(Qt.Horizontal); sl.setRange(-50, 50); sl.setPageStep(5); sl.setToolTip(tip)
            val = QLabel("0"); val.setFixedWidth(30); val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            sl.valueChanged.connect(lambda v, k=key: self.ui_adjust(k, v))
            grid.addWidget(lb, row, 0); grid.addWidget(sl, row, 1); grid.addWidget(val, row, 2)
            self.sliders[key] = (sl, val)
        self.bt_reset = QPushButton("Azzera ritocchi"); self.bt_reset.clicked.connect(self.reset_adjust)
        grid.addWidget(self.bt_reset, len(self.sliders), 0, 1, 3)
        pl.addWidget(g_adj)

        self.lb_info = QLabel(); self.lb_info.setWordWrap(True); self.lb_info.setStyleSheet("color:gray;")
        pl.addWidget(self.lb_info)
        pl.addStretch()
        scroll = QScrollArea(); scroll.setWidget(panel); scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame); scroll.setMinimumWidth(300); scroll.setMaximumWidth(420)

        sp = QSplitter(); sp.addWidget(self.list); sp.addWidget(center); sp.addWidget(scroll)
        sp.setChildrenCollapsible(False)
        sp.setStretchFactor(0, 0); sp.setStretchFactor(1, 1); sp.setStretchFactor(2, 0)
        sp.setSizes([540, 1000, 330])         # due colonne di miniature
        self.setCentralWidget(sp)
        self.update_banner()
        self.update_controls()
        self.update_export_target()

    def update_banner(self):
        if self.engine is None:
            self.banner.setText("Profilo ICC della SELPHY non trovato: impostalo in Impostazioni.")
            self.banner.show()
        else:
            self.banner.hide()
        self.export_action.setEnabled(self.engine is not None)

    # ---- cartella e stato
    def choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Cartella con le foto da stampare",
                                             str(self.folder or self.qs.value("last_folder", "")))
        if d:
            self.open_folder(d)

    def open_folder(self, d):
        self.save_state()
        self.folder = Path(d)
        self.qs.setValue("last_folder", str(self.folder))
        self.setWindowTitle(f"{APP} - {self.folder}")
        try:
            self.photos = core.list_photos(self.folder)
        except OSError as e:
            QMessageBox.warning(self, APP, str(e)); return
        saved = {}
        sf = self.folder / STATE_FILE
        if sf.is_file():
            try:
                saved = json.loads(sf.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                saved = {}
        self.state = {p.name: core.PhotoSettings.from_dict(saved.get(p.name, {})) for p in self.photos}
        self.info.clear(); self.cache.clear(); self.full.clear(); self.current = None
        self.sheet_cache.clear(); self.crop_cache.clear()
        self.undo_stack.clear(); self.redo_stack.clear(); self._last_kind = None
        self.update_undo_actions()
        self._updating = True
        self.model.clear()
        for p in self.photos:
            it = QStandardItem(p.name)
            it.setEditable(False); it.setCheckable(True)
            it.setData(p.name, Qt.UserRole)
            self.model.appendRow(it)
            self.decorate(it)
        self._updating = False
        for p in self.photos:
            self.start(Task(("thumb", p.name), make_thumb, p, self.engine), self.thumb_done)
        if self.photos:
            self.list.setCurrentIndex(self.model.index(0, 0))
        else:
            self.view.set_message("Nessuna foto JPEG/TIFF/PNG in questa cartella")
        self.update_status()

    def start(self, task, on_done, on_fail=None):
        self.tasks.add(task)
        task.signals.done.connect(lambda k, r, t=task: (self.tasks.discard(t), on_done(k, r)))
        task.signals.failed.connect(lambda k, m, t=task: (self.tasks.discard(t),
                                                          (on_fail or self.task_failed)(k, m)))
        self.pool.start(task)

    def task_failed(self, key, msg):
        self.statusBar().showMessage(f"Errore su {key[1]}: {msg}", 8000)

    def save_state(self):
        if not self.folder:
            return
        data = {k: v.to_dict() for k, v in self.state.items()}
        try:
            (self.folder / STATE_FILE).write_text(json.dumps(data, indent=1), encoding="utf-8")
        except OSError as e:
            self.statusBar().showMessage(f"Non riesco a salvare {STATE_FILE}: {e}", 8000)

    def changed(self):
        self.save_timer.start()
        self.update_status()

    # ---- miniature
    def item(self, name) -> QStandardItem | None:
        for r in range(self.model.rowCount()):
            it = self.model.item(r)
            if it.data(Qt.UserRole) == name:
                return it
        return None

    def thumb_done(self, key, res):
        name = key[1]
        if name not in self.state:
            return
        self.info[name] = res
        it = self.item(name)
        if it:
            self.decorate(it)
        if name == self.current:
            self.update_controls()

    def decorate(self, it: QStandardItem):
        name = it.data(Qt.UserRole)
        ps = self.state[name]
        info = self.info.get(name)
        self._updating, was = True, self._updating
        it.setCheckState(Qt.Checked if ps.export else Qt.Unchecked)
        label = "senza bordo" if ps.border_mm <= 0 else f"bordo {ps.border_mm:g} mm"
        it.setText(f"{name}\n{label}")
        tip = [name]
        if info:
            tip.append(f"{info[2][0]}x{info[2][1]} px  ·  {profile_name(info[1])}")
        extra = [label] + ([f"ritaglio {ps.zoom * 100:.0f}%"] if ps.zoom < 0.999 else [])
        if ps.border_mm > 0 and ps.corner_mm > 0:
            extra.append(f"angoli {ps.corner_mm:g} mm")
        if any(ps.adjustments()):
            extra.append("ritoccata")
        tip.append(("Selezionata" if ps.export else "Non selezionata") + "  ·  " + ", ".join(extra))
        if info and core.has_printer_profile(info[1]):
            tip.append("! Gia' corretta per la SELPHY: verrebbe corretta due volte")
        elif info and not info[1]:
            tip.append("! Senza profilo colore: trattata come sRGB")
        if info:
            level, rtext = resolution_message(info[2][0], info[2][1], self.cal, ps)
            if level != "ok":
                tip.append("! " + rtext)
        it.setToolTip("\n".join(tip))
        if info:
            pm = QPixmap.fromImage(info[0])
            lw, lh = pm.width() / 2, pm.height() / 2
            canvas = QPixmap(THUMB * 2, THUMB * 2); canvas.fill(Qt.transparent)
            p = QPainter(canvas)
            p.setRenderHint(QPainter.Antialiasing); p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.scale(2, 2)
            x, y = (THUMB - lw) / 2, (THUMB - lh) / 2
            p.drawPixmap(QRectF(x, y, lw, lh), pm, QRectF(pm.rect()))
            if not ps.export:
                p.fillRect(QRectF(x, y, lw, lh), QColor(40, 40, 40, 150))

            def badge(cx, cy, color):
                r = QRectF(cx, cy, 22, 22)
                p.setPen(Qt.NoPen); p.setBrush(color); p.drawEllipse(r)
                f = p.font(); f.setBold(True); p.setFont(f)
                p.setPen(Qt.white); p.drawText(r, Qt.AlignCenter, "!")
            icc = info[1]
            if not icc or core.has_printer_profile(icc):
                badge(x + lw - 28, y + 6, QColor(220, 140, 0))
            level, _ = resolution_message(info[2][0], info[2][1], self.cal, ps)
            if level == "low":
                badge(x + lw - 28, y + lh - 28, QColor(200, 0, 30))
            p.end()
            canvas.setDevicePixelRatio(2)
            it.setData(canvas, THUMB_ROLE)
        self._updating = was

    def item_changed(self, it: QStandardItem):
        if self._updating:
            return
        name = it.data(Qt.UserRole)
        ps = self.state.get(name)
        if ps is None:
            return
        new = it.checkState() == Qt.Checked
        if new != ps.export:
            self.checkpoint()
            ps.export = new
            self.decorate(it)
            self.update_controls()
            self.changed()

    # ---- selezione
    def selected_names(self) -> list[str]:
        return [self.model.itemFromIndex(i).data(Qt.UserRole)
                for i in sorted(self.list.selectionModel().selectedIndexes(), key=lambda i: i.row())]

    def selection_changed(self, *_):
        self.update_controls()

    def current_changed(self):
        idx = self.list.currentIndex()
        self.current = self.model.itemFromIndex(idx).data(Qt.UserRole) if idx.isValid() else None
        self.update_controls()
        self.refresh_preview()

    def update_controls(self):
        names = self.selected_names() or ([self.current] if self.current else [])
        self.box.setEnabled(bool(names))
        self.lb_title.setText(f"{len(names)} foto" if len(names) > 1 else (names[0] if names else ""))
        if not names:
            self.lb_info.setText(""); return
        sts = [self.state[n] for n in names]
        self._updating = True
        ex = {s.export for s in sts}
        self.cb_export.setTristate(len(ex) > 1)
        self.cb_export.setCheckState(Qt.PartiallyChecked if len(ex) > 1 else
                                     (Qt.Checked if ex.pop() else Qt.Unchecked))
        borders = {s.border_mm for s in sts}
        none = all(b <= 0 for b in borders); some = all(b > 0 for b in borders)
        self.rb_none.setChecked(none); self.rb_border.setChecked(some)
        vals = {b for b in borders if b > 0}
        if len(vals) == 1:
            self.sp_border.setValue(vals.pop())
        self.sp_border.setEnabled(some)
        corners = {st.corner_mm for st in sts}
        if len(corners) == 1:
            self.sp_corner.setValue(corners.pop())
        self.sp_corner.setEnabled(some); self.lb_corner.setEnabled(some); self.lb_width.setEnabled(some)
        for key, (sl, val) in self.sliders.items():
            vs = {getattr(st, key) for st in sts}
            v = vs.pop() if len(vs) == 1 else None
            sl.setValue(v or 0)
            val.setText("-" if v is None else f"{v:+d}" if v else "0")
        self._updating = False
        self.update_info(names)

    def update_info(self, names=None):
        names = names or self.selected_names() or ([self.current] if self.current else [])
        if len(names) == 1 and names[0] in self.info:
            _, icc, (w, h) = self.info[names[0]]
            ps = self.state[names[0]]
            try:
                lay = core.layout(w, h, self.cal, ps)
                c = lay.crop_upright
                q = core.source_px_per_print_px(lay)
                txt = (f"{w}x{h} px  ·  {profile_name(icc)}  ·  ritaglio {c[2] - c[0]:.0f}x{c[3] - c[1]:.0f} px"
                       f" ({ps.zoom * 100:.0f}%)")
            except ValueError as e:
                txt = str(e)
            if core.has_printer_profile(icc):
                txt += "  ·  gia' corretta per la SELPHY"
            self.lb_info.setText(txt)
        else:
            self.lb_info.setText("")

    # ---- annulla / ripeti
    def snapshot(self):
        return {k: v.to_dict() for k, v in self.state.items()}

    def checkpoint(self, kind=None):
        """Salva lo stato prima di una modifica. Modifiche continue dello stesso tipo
        (trascinamento, cursore, rotellina) entro un secondo diventano un solo passo."""
        now = time.monotonic()
        if kind and kind == self._last_kind and now - self._last_time < 1.0:
            self._last_time = now
            return
        self._last_kind, self._last_time = kind, now
        self.undo_stack.append(self.snapshot())
        del self.undo_stack[:-100]
        self.redo_stack.clear()
        self.update_undo_actions()

    def restore(self, snap):
        for k, d in snap.items():
            if k in self.state:
                self.state[k] = core.PhotoSettings.from_dict(d)
        self._last_kind = None
        for r in range(self.model.rowCount()):
            self.decorate(self.model.item(r))
        self.update_controls(); self.changed(); self.refresh_preview()
        self.update_undo_actions()

    def undo(self):
        if self.undo_stack:
            self.redo_stack.append(self.snapshot())
            self.restore(self.undo_stack.pop())

    def redo(self):
        if self.redo_stack:
            self.undo_stack.append(self.snapshot())
            self.restore(self.redo_stack.pop())

    def update_undo_actions(self):
        self.undo_action.setEnabled(bool(self.undo_stack))
        self.redo_action.setEnabled(bool(self.redo_stack))

    def apply(self, fn, kind=None):
        self.checkpoint(kind)
        names = self.selected_names() or ([self.current] if self.current else [])
        for n in names:
            fn(self.state[n])
            it = self.item(n)
            if it:
                self.decorate(it)
        self.update_controls()
        self.changed()
        self.refresh_preview()

    def ui_export_changed(self):
        val = self.cb_export.checkState() != Qt.Unchecked
        self.cb_export.setTristate(False)
        self.apply(lambda s: setattr(s, "export", val))

    def ui_border_changed(self, border: bool):
        mm = self.sp_border.value() if border else 0.0
        self.apply(lambda s: setattr(s, "border_mm", mm))

    def ui_border_value(self, v):
        if self._updating or not self.rb_border.isChecked():
            return
        self.apply(lambda s: setattr(s, "border_mm", v), "border_mm")

    def center_crop(self):
        def f(s):
            s.offset_x = s.offset_y = 0.0
        self.apply(f)

    def ui_corner_value(self, v):
        if self._updating:
            return
        self.apply(lambda st: setattr(st, "corner_mm", v), "corner_mm")

    def ui_adjust(self, key, v):
        if self._updating:
            return
        self.sliders[key][1].setText(f"{v:+d}" if v else "0")
        self.apply(lambda st: setattr(st, key, v), "adj:" + key)

    def reset_adjust(self):
        def f(st):
            st.brightness = st.contrast = st.shadows = st.saturation = st.temperature = 0
        self.apply(f)

    def full_crop(self):
        def f(s):
            s.offset_x = s.offset_y = 0.0
            s.zoom = 1.0
        self.apply(f)

    def toggle_selected(self):
        names = self.selected_names()
        if not names:
            return
        val = not all(self.state[n].export for n in names)
        self.apply(lambda s: setattr(s, "export", val))

    def toggle_all(self):
        self.set_export_all(not all(s.export for s in self.state.values()))

    def set_export_all(self, val):
        self.checkpoint()
        for s in self.state.values():
            s.export = val
        for r in range(self.model.rowCount()):
            self.decorate(self.model.item(r))
        self.update_controls(); self.changed()

    def update_status(self):
        n = sum(s.export for s in self.state.values())
        self.statusBar().showMessage(f"{len(self.photos)} foto, {n} selezionate")
        state = "check_on" if n and n == len(self.photos) else "check_some" if n else "check_off"
        if getattr(self, "_all_icon", None) != state:
            self._all_icon = state
            self.all_action.setIcon(icons.icon(state))
        self.all_action.setText("Deseleziona tutte" if state == "check_on" else "Seleziona tutte")
        self.export_action.setText(f"Esporta ({n})" if n else "Esporta")

    # ---- anteprima
    def set_compare(self, on: bool):
        if on == self.compare:
            return
        self.compare = on
        self.view.badge = "Senza ritocchi" if on else ""
        self.render_preview()            # subito, senza attesa: le due versioni sono in cache

    def mode_changed(self, _):
        self.preview_mode = "crop" if self.mode_crop.isChecked() else "sheet"
        self.refresh_preview()

    def refresh_preview(self):
        self.render_timer.start()

    def effective(self, name, original=None):
        """Impostazioni da mostrare: con il pulsante 'Prima' premuto, senza ritocchi."""
        ps = self.state[name]
        if original if original is not None else self.compare:
            from dataclasses import replace
            return replace(ps, brightness=0, contrast=0, shadows=0, saturation=0, temperature=0)
        return ps

    def render_preview(self):
        name = self.current
        if not name:
            return
        if name not in self.cache:
            self.view.set_message("Caricamento...")
            path = self.folder / name
            self.start(Task(("preview", name), load_preview, path), self.preview_loaded)
            return
        im, icc, size = self.cache[name]
        self.cache.move_to_end(name)
        ps = self.state[name]
        try:
            lay = core.layout(size[0], size[1], self.cal, ps)
        except ValueError as e:
            self.view.set_message(str(e)); return
        if self.preview_mode == "crop":
            self.show_crop(name, lay)
        else:
            self.render_gen += 1
            gen = self.render_gen
            cal, ps2 = self.cal, core.PhotoSettings(**self.effective(name).to_dict())
            full = self.full.get(name)
            if full is None:
                # prima l'anteprima ridotta, poi la foto intera per vedere il dettaglio vero
                if name not in self.full_pending:
                    self.full_pending.add(name)
                    self.start(Task(("full", name), core.load_photo, self.folder / name),
                               self.full_loaded, lambda k, m: self.full_pending.discard(k[1]))
            else:
                self.full.move_to_end(name)
                im, icc = full
            ckey = (name, tuple(ps2.to_dict().values()), full is not None, id(self.engine), str(cal))
            hit = self.sheet_cache.get(ckey)
            if hit is not None:
                self.sheet_done(("sheet", gen, name, ckey), hit)
                return
            self.start(Task(("sheet", gen, name, ckey), self.make_sheet, im, icc, cal, ps2), self.sheet_done)
            if any(ps2.adjustments()) and not self.compare:
                # prepara anche la versione senza ritocchi, per il pulsante 'Prima'
                orig = self.effective(name, original=True)
                okey = (name, tuple(orig.to_dict().values()), full is not None, id(self.engine), str(cal))
                if okey not in self.sheet_cache:
                    self.start(Task(("sheet", -1, name, okey), self.make_sheet, im, icc, cal, orig),
                               self.sheet_done)

    def full_loaded(self, key, res):
        name = key[1]
        self.full_pending.discard(name)
        if name not in self.state:
            return
        self.full[name] = res
        while len(self.full) > 2:
            self.full.popitem(last=False)
        if name == self.current and self.preview_mode == "sheet":
            self.render_preview()

    def preview_loaded(self, key, res):
        name = key[1]
        self.cache[name] = res
        while len(self.cache) > 6:
            self.cache.popitem(last=False)
        if name == self.current:
            self.render_preview()

    def show_crop(self, name, lay):
        im, icc, size = self.cache[name]
        def crop_pix(ps):
            key = (name, ps.adjustments(), id(self.engine))
            pix = self.crop_cache.get(key)
            if pix is None:
                small = im.copy(); small.thumbnail((1400, 1400), Image.BILINEAR)
                adj = core.adjust(small, ps)
                disp = self.engine.simulate(adj, icc) if self.engine else adj
                pix = QPixmap.fromImage(pil_to_qimage(disp))
                self.crop_cache[key] = pix
                while len(self.crop_cache) > 4:
                    self.crop_cache.popitem(last=False)
            return pix
        pix = crop_pix(self.effective(name))
        k = pix.width() / size[0]
        c = lay.crop_upright
        crop = QRectF(c[0] * k, c[1] * k, (c[2] - c[0]) * k, (c[3] - c[1]) * k)
        rx, ry = core.corner_radius_px(lay, self.cal, self.state[name])
        cw = lay.comp[2] - lay.comp[0]; ch = lay.comp[3] - lay.comp[1]
        # raggio relativo all'area composta; nelle verticali gli assi sono scambiati
        fx, fy = (ry / ch, rx / cw) if lay.portrait else (rx / cw, ry / ch)
        self.view.set_crop(pix, crop, 1 / k, (fx * crop.width(), fy * crop.height()))
        self.update_resolution_hint(name)
        self.update_info()

    def update_resolution_hint(self, name):
        w, h = self.cache[name][2]
        level, text = resolution_message(w, h, self.cal, self.state[name])
        self.hint.setText(text)
        self.hint.setStyleSheet("color:#c07000;" if level == "warn" else
                                "color:white; background:#b00020; padding:4px;")
        self.hint.setVisible(level != "ok")

    def make_sheet(self, im, icc, cal, ps):
        """Anteprima del foglio (im e' ridotta, stesse proporzioni dell'originale).
        Le verticali tornano dritte: la rotazione serve solo al file per la stampante."""
        lay = core.layout(im.width, im.height, cal, ps)
        patch = core.adjust(core._render_device_patch(im, lay), ps)
        if self.engine:
            patch = self.engine.simulate(patch, icc)
        sheet = Image.new("RGB", (core.SHEET_W, core.SHEET_H), "white")
        sheet.paste(patch, lay.out[:2])
        core.round_corners(sheet, lay, cal, ps)
        v = cal.visible()
        if lay.portrait:
            sheet = sheet.transpose(Image.ROTATE_90)          # antiorario: torna dritta
            v = (v[1], core.SHEET_W - v[2], v[3], core.SHEET_W - v[0])
        return pil_to_qimage(sheet), v

    def sheet_done(self, key, res):
        self.sheet_cache[key[3]] = res
        while len(self.sheet_cache) > 6:
            self.sheet_cache.popitem(last=False)
        if key[1] != self.render_gen or self.preview_mode != "sheet":
            return
        qimg, v = res
        keep = getattr(self, "_sheet_name", None) == key[2]
        self._sheet_name = key[2]
        self.view.set_sheet(QPixmap.fromImage(qimg), QRectF(v[0], v[1], v[2] - v[0], v[3] - v[1]), keep)
        if self.current in self.cache:
            self.update_resolution_hint(self.current)

    def _src_size(self):
        name = self.current
        if not name or name not in self.cache:
            return None, None
        return name, self.cache[name][2]

    def _set_crop_settings(self, name, new):
        ps = self.state[name]
        ps.offset_x, ps.offset_y, ps.zoom = new.offset_x, new.offset_y, new.zoom
        w, h = self.cache[name][2]
        self.show_crop(name, core.layout(w, h, self.cal, ps))

    def crop_dragged(self, dx, dy):
        name, size = self._src_size()
        if not name:
            return
        self.checkpoint("crop")
        ps = self.state[name]
        c = core.layout(size[0], size[1], self.cal, ps).crop_upright
        box = (c[0] + dx, c[1] + dy, c[2] + dx, c[3] + dy)
        self._set_crop_settings(name, core.settings_for_box(size[0], size[1], self.cal, ps, box))

    def crop_resized(self, corner, dx, dy):
        name, size = self._src_size()
        if not name:
            return
        w, h = size
        self.checkpoint("crop")
        ps = self.state[name]
        l, t, r, b = core.layout(w, h, self.cal, ps).crop_upright
        ratio = (r - l) / (b - t)
        sx = -1 if "l" in corner else 1
        sy = -1 if "t" in corner else 1
        new_w = (r - l) + (sx * dx + sy * dy * ratio) / 2
        # l'angolo opposto resta fermo; il riquadro non esce dalla foto
        fx = r if sx < 0 else l
        fy = b if sy < 0 else t
        room_x = fx if sx < 0 else w - fx
        room_y = fy if sy < 0 else h - fy
        new_w = max(1.0, min(new_w, room_x, room_y * ratio))
        new_h = new_w / ratio
        nl = fx - new_w if sx < 0 else fx
        nt = fy - new_h if sy < 0 else fy
        new = core.settings_for_box(w, h, self.cal, ps, (nl, nt, nl + new_w, nt + new_h))
        self._set_crop_settings(name, new)

    def crop_zoomed(self, factor):
        name, size = self._src_size()
        if not name:
            return
        self.checkpoint("crop")
        ps = self.state[name]
        l, t, r, b = core.layout(size[0], size[1], self.cal, ps).crop_upright
        cx, cy = (l + r) / 2, (t + b) / 2
        nw, nh = (r - l) * factor, (b - t) * factor
        new = core.settings_for_box(size[0], size[1], self.cal, ps,
                                    (cx - nw / 2, cy - nh / 2, cx + nw / 2, cy + nh / 2))
        self._set_crop_settings(name, new)

    def crop_drag_finished(self):
        if self.current and self.item(self.current):
            self.decorate(self.item(self.current))
        self.changed()

    # ---- export
    # ---- destinazione dell'export
    def recent_exports(self) -> list[str]:
        v = self.qs.value("recent_exports", [])
        v = [v] if isinstance(v, str) else list(v or [])
        last = self.qs.value("last_export", "")
        if last and last not in v:
            v.insert(0, last)
        return v[:5]

    def remember_export(self, d: str):
        v = [d] + [x for x in self.recent_exports() if x != d]
        self.qs.setValue("last_export", d)
        self.qs.setValue("recent_exports", v[:5])
        self.update_export_target()

    def update_export_target(self):
        last = self.qs.value("last_export", "")
        present = drives.is_present(last)
        removable = present and drives.is_removable(last)
        where = drives.describe(last) if last else ""
        if not last:
            tip = "Scegli dove salvare i file per la SELPHY"
        elif present:
            tip = f"Esporta in {where}"
        else:
            tip = f"{where} non e' collegata: ti chiedero' un'altra cartella"
        self.export_action.setToolTip(tip + " (Ctrl+E). Freccia: altre destinazioni")
        self.eject_action.setEnabled(bool(removable))
        self.eject_action.setToolTip(f"Espelli {where} in sicurezza" if removable else "Nessuna chiavetta da espellere")

    def fill_export_menu(self):
        m = self.export_menu; m.clear()
        last = self.qs.value("last_export", "")
        for d in self.recent_exports():
            ok = drives.is_present(d)
            a = m.addAction(drives.describe(d) + ("" if ok else "  (non collegata)"))
            a.setCheckable(True); a.setChecked(d == last); a.setEnabled(ok)
            a.triggered.connect(lambda _=False, d=d: self.export(Path(d)))
        if m.actions():
            m.addSeparator()
        m.addAction("Scegli cartella...", self.export_choose)

    def export_choose(self):
        d = QFileDialog.getExistingDirectory(self, "Cartella di destinazione",
                                             self.qs.value("last_export", str(self.folder or "")))
        if d:
            self.export(Path(d))

    def eject(self):
        last = self.qs.value("last_export", "")
        if not (drives.is_present(last) and drives.is_removable(last)):
            return
        self.statusBar().showMessage(f"Espulsione di {drives.describe(last)}...")
        self.eject_action.setEnabled(False)

        def done(_, res):
            ok, msg = res
            self.statusBar().showMessage(msg, 10000)
            if not ok:
                QMessageBox.warning(self, APP, msg)
            self.update_export_target()
        self.start(Task(("eject", last), drives.eject, last), done)

    def export(self, dest: Path | None = None):
        if self.engine is None:
            QMessageBox.warning(self, APP, "Imposta prima il profilo ICC in Impostazioni."); return
        todo = [p for p in self.photos if self.state[p.name].export]
        if not todo:
            QMessageBox.information(self, APP, "Nessuna foto selezionata per l'export."); return
        if dest is None:
            last = self.qs.value("last_export", "")
            if last and drives.is_present(last):
                dest = Path(last)
            else:
                if last and QMessageBox.question(
                        self, APP, f"{drives.describe(last)} non e' collegata.\nScegliere un'altra cartella?") \
                        != QMessageBox.Yes:
                    return
                d = QFileDialog.getExistingDirectory(self, "Cartella di destinazione", str(self.folder or ""))
                if not d:
                    return
                dest = Path(d)
        if self.folder and dest.resolve() == self.folder.resolve():
            QMessageBox.warning(self, APP, "Scegli una cartella diversa da quella delle foto originali.")
            return
        self.remember_export(str(dest))
        out_names = core.unique_output_names([(p, self.state[p.name]) for p in todo])
        exist = [n for n in out_names if (dest / n).exists()]
        if exist and QMessageBox.question(self, APP, f"{len(exist)} file esistono gia' in quella "
                                          "cartella. Sovrascriverli?") != QMessageBox.Yes:
            return
        self.save_state()
        prog = QProgressDialog("Esportazione...", "Annulla", 0, len(todo), self)
        prog.setWindowModality(Qt.WindowModal); prog.setMinimumDuration(0); prog.setValue(0)
        jobs = [(p, core.PhotoSettings(**self.state[p.name].to_dict()), n) for p, n in zip(todo, out_names)]
        self.cancel = False
        prog.canceled.connect(lambda: setattr(self, "cancel", True))
        cal, engine, q = self.cal, self.engine, self.quality

        def work():
            done, errors = [], []
            for i, (p, ps, out_name) in enumerate(jobs):
                if self.cancel:
                    break
                task.signals.progress.emit(i, p.name)
                try:
                    done.append(core.export_photo(p, dest, cal, ps, engine, q, out_name))
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{p.name}: {e}")
            return done, errors

        task = Task(("export", ""), work)
        task.signals.progress.connect(lambda i, n: (prog.setValue(i), prog.setLabelText(f"Esporto {n}...")))

        def finished(_, res):
            prog.setValue(len(todo)); prog.close()
            done, errors = res
            msg = f"Esportate {len(done)} foto in\n{drives.describe(dest)}"
            if errors:
                msg += "\n\nErrori:\n" + "\n".join(errors)
            if len(done) + len(errors) < len(todo):
                msg += "\n\nEsportazione annullata."
            box = QMessageBox(QMessageBox.Information, APP, msg, QMessageBox.Ok, self)
            eject_btn = None
            if drives.is_removable(dest):
                eject_btn = box.addButton("Espelli " + drives.describe(dest), QMessageBox.ActionRole)
            box.exec()
            if eject_btn is not None and box.clickedButton() is eject_btn:
                self.eject()
        self.start(task, finished)

    def closeEvent(self, e):
        self.save_state()
        self.pool.waitForDone(3000)
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    icon = resource("icon.png")
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    w = MainWindow()
    w.showMaximized()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
