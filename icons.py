"""Icone vettoriali disegnate al volo: nitide a qualsiasi scala, nessun file da distribuire."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def _pen(color, w=1.8):
    return QPen(QColor(color), w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)


def _folder(p, c):
    path = QPainterPath()
    path.moveTo(3, 7); path.lineTo(3, 18.5); path.quadTo(3, 20, 4.5, 20)
    path.lineTo(19.5, 20); path.quadTo(21, 20, 21, 18.5); path.lineTo(21, 9.5)
    path.quadTo(21, 8, 19.5, 8); path.lineTo(11.5, 8); path.lineTo(9.5, 5.5)
    path.lineTo(4.5, 5.5); path.quadTo(3, 5.5, 3, 7); path.closeSubpath()
    p.setPen(_pen(c)); p.drawPath(path)


def _undo(p, c, mirror=False):
    if mirror:
        p.translate(24, 0); p.scale(-1, 1)
    path = QPainterPath()
    path.moveTo(5, 10); path.lineTo(14, 10)
    path.cubicTo(18.5, 10, 20, 13, 20, 15); path.cubicTo(20, 17.5, 18, 19.5, 14.5, 19.5)
    path.lineTo(10, 19.5)
    p.setPen(_pen(c)); p.drawPath(path)
    p.drawPolyline([QPointF(9, 6), QPointF(5, 10), QPointF(9, 14)])


def _check(p, c, state):
    r = QRectF(4, 4, 16, 16)
    if state == "off":
        p.setPen(_pen(c)); p.setBrush(Qt.NoBrush); p.drawRoundedRect(r, 3.5, 3.5)
        return
    p.setPen(Qt.NoPen); p.setBrush(QColor(40, 150, 70)); p.drawRoundedRect(r, 3.5, 3.5)
    p.setPen(_pen("white", 2.2))
    if state == "on":
        p.drawPolyline([QPointF(8, 12.2), QPointF(11, 15), QPointF(16.2, 9)])
    else:
        p.drawLine(QPointF(8, 12), QPointF(16, 12))


def _export(p, c):
    # stampante con foglio in uscita
    p.setPen(_pen(c))
    p.drawRoundedRect(QRectF(3, 9, 18, 8), 2, 2)
    p.drawPolyline([QPointF(7, 9), QPointF(7, 4), QPointF(17, 4), QPointF(17, 9)])
    p.setBrush(QColor(c)); p.drawRect(QRectF(7, 14, 10, 7))
    p.setBrush(Qt.NoBrush)


def _settings(p, c):
    p.setPen(_pen(c)); p.translate(12, 12)
    path = QPainterPath()
    teeth = 8
    for i in range(teeth * 2):
        a = math.pi * i / teeth
        r = 9 if i % 2 == 0 else 7
        a1, a2 = a - math.pi / teeth / 2.2, a + math.pi / teeth / 2.2
        pts = [QPointF(r * math.cos(a1), r * math.sin(a1)), QPointF(r * math.cos(a2), r * math.sin(a2))]
        if i == 0:
            path.moveTo(pts[0])
        else:
            path.lineTo(pts[0])
        path.lineTo(pts[1])
    path.closeSubpath()
    p.drawPath(path)
    p.drawEllipse(QPointF(0, 0), 3, 3)


def _eye(p, c):
    p.setPen(_pen(c))
    path = QPainterPath()
    path.moveTo(2.5, 12); path.quadTo(12, 3, 21.5, 12); path.quadTo(12, 21, 2.5, 12)
    p.drawPath(path)
    p.setBrush(QColor(c)); p.drawEllipse(QPointF(12, 12), 3, 3)


def _eject(p, c):
    p.setPen(Qt.NoPen); p.setBrush(QColor(c))
    path = QPainterPath(); path.moveTo(12, 4.5); path.lineTo(20, 13); path.lineTo(4, 13); path.closeSubpath()
    p.drawPath(path)
    p.drawRoundedRect(QRectF(4, 16, 16, 3.2), 1, 1)


_DRAW = {"eject": _eject, "folder": _folder, "undo": _undo, "redo": lambda p, c: _undo(p, c, True),
         "export": _export, "settings": _settings, "eye": _eye,
         "check_on": lambda p, c: _check(p, c, "on"), "check_off": lambda p, c: _check(p, c, "off"),
         "check_some": lambda p, c: _check(p, c, "some")}


def icon(name: str, color: str = "#3b4250", disabled: str = "#b0b4ba") -> QIcon:
    ic = QIcon()
    for size in (24, 48, 72):
        for mode, col in ((QIcon.Normal, color), (QIcon.Disabled, disabled)):
            pm = QPixmap(size, size); pm.fill(Qt.transparent)
            p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
            p.scale(size / 24, size / 24)
            _DRAW[name](p, col)
            p.end()
            ic.addPixmap(pm, mode)
    return ic


def menu_arrow_file(color: str = "white") -> str:
    """Piccola freccia per il pulsante a tendina, salvata come PNG temporaneo (serve un file
    per il foglio di stile). Disegnata al triplo per restare nitida su schermi HiDPI."""
    import os
    import tempfile
    path = os.path.join(tempfile.gettempdir(), f"selphy_arrow_{color.strip('#')}.png")
    pm = QPixmap(24, 15); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(color), 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPolyline([QPointF(4, 3), QPointF(12, 11), QPointF(20, 3)])
    p.end()
    pm.save(path)
    return path.replace("\\", "/")
