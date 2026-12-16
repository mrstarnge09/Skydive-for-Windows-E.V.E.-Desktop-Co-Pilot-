# -*- coding: utf-8 -*-
r"""
Skydive for Windows — Transparent Click-Through Desktop Annotation & Guidance Overlay
FILE: skydive_overlay.py
"""

from __future__ import annotations

import ctypes
import math
import os
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget

from skydive_win32 import MonitorRect, get_monitor_rect, norm_box_to_screen, norm_to_screen

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011


def apply_clickthrough_and_capture_exclusion(widget: QWidget, exclude_from_capture: bool = True) -> None:
    """Make a PySide6 window click-through on Win32 and optionally invisible to screen capture."""
    if os.name != "nt":
        return
    try:
        hwnd = int(widget.winId())
        user32 = ctypes.windll.user32
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        if exclude_from_capture:
            user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass


def apply_capture_exclusion(widget: QWidget) -> None:
    """Hide a floating widget (e.g. the Skydive pill) from mss screen capture so AI sees clean apps."""
    if os.name != "nt":
        return
    try:
        hwnd = int(widget.winId())
        ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass


COLOR_PALETTE: Dict[str, QColor] = {
    "cyan": QColor(56, 189, 248),
    "blue": QColor(96, 165, 250),
    "amber": QColor(251, 191, 36),
    "emerald": QColor(52, 211, 153),
    "rose": QColor(251, 113, 133),
    "violet": QColor(167, 139, 250),
}


@dataclass
class OverlayAnnotation:
    kind: str  # 'box' | 'circle' | 'arrow' | 'ripple'
    nx: float
    ny: float
    nw: float = 80.0
    nh: float = 40.0
    from_nx: Optional[float] = None
    from_ny: Optional[float] = None
    label: str = ""
    step: Optional[int] = None
    color_name: str = "cyan"
    created_at: float = field(default_factory=time.monotonic)
    ttl: Optional[float] = None  # seconds; None = persistent until cleared


class SkydiveOverlayWindow(QWidget):
    """
    Full-monitor transparent click-through overlay for Skydive-style visual teaching,
    highlights, arrows, click ripples, and edge activity halo.
    """

    add_annotation_sig = Signal(object)
    clear_annotations_sig = Signal()
    set_banner_sig = Signal(str)
    set_mode_state_sig = Signal(str, bool)

    def __init__(self, monitor_index: int = 1):
        super().__init__()
        self.monitor_index = monitor_index
        self.monitor_rect: MonitorRect = get_monitor_rect(monitor_index)

        self.annotations: List[OverlayAnnotation] = []
        self.guide_banner: str = ""
        self.banner_ts: float = 0.0
        self.session_active: bool = False
        self.mode_state: str = "idle"  # idle | listening | thinking | acting | guiding | paused
        self._phase: float = 0.0

        self.add_annotation_sig.connect(self._on_add_annotation)
        self.clear_annotations_sig.connect(self._on_clear_annotations)
        self.set_banner_sig.connect(self._on_set_banner)
        self.set_mode_state_sig.connect(self._on_set_mode_state)

        self._setup_window()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)  # ~60 FPS smooth pulse & ripples

    def _setup_window(self) -> None:
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        # Convert physical pixels to Qt logical geometry
        dpr = self._screen_dpr()
        self.setGeometry(
            int(self.monitor_rect.left / dpr),
            int(self.monitor_rect.top / dpr),
            int(self.monitor_rect.width / dpr),
            int(self.monitor_rect.height / dpr),
        )
        self.show()
        apply_clickthrough_and_capture_exclusion(self, exclude_from_capture=True)

    def _screen_dpr(self) -> float:
        screen = QApplication.primaryScreen()
        return float(screen.devicePixelRatio()) if screen else 1.0

    def _to_local_pt(self, nx: float, ny: float) -> QPointF:
        px, py = norm_to_screen(nx, ny, self.monitor_rect)
        dpr = self._screen_dpr()
        return QPointF((px - self.monitor_rect.left) / dpr, (py - self.monitor_rect.top) / dpr)

    def _to_local_box(self, nx: float, ny: float, nw: float, nh: float) -> QRectF:
        px, py, pw, ph = norm_box_to_screen(nx, ny, nw, nh, self.monitor_rect)
        dpr = self._screen_dpr()
        return QRectF(
            (px - self.monitor_rect.left) / dpr,
            (py - self.monitor_rect.top) / dpr,
            pw / dpr,
            ph / dpr,
        )

    # Thread-safe public slots/emitters
    def push_annotation(self, ann: OverlayAnnotation) -> None:
        self.add_annotation_sig.emit(ann)

    def clear_all(self) -> None:
        self.clear_annotations_sig.emit()

    def set_banner(self, text: str) -> None:
        self.set_banner_sig.emit(text)

    def set_mode_state(self, state: str, active: bool) -> None:
        self.set_mode_state_sig.emit(state, active)

    @Slot(object)
    def _on_add_annotation(self, ann: OverlayAnnotation) -> None:
        # Cap active annotations to prevent clutter
        if ann.kind != "ripple":
            non_ripples = [a for a in self.annotations if a.kind != "ripple"]
            if len(non_ripples) >= 12:
                # Drop oldest non-ripple
                oldest = non_ripples[0]
                self.annotations.remove(oldest)
        self.annotations.append(ann)
        self.update()

    @Slot()
    def _on_clear_annotations(self) -> None:
        self.annotations.clear()
        self.guide_banner = ""
        self.update()

    @Slot(str)
    def _on_set_banner(self, text: str) -> None:
        self.guide_banner = text.strip()
        self.banner_ts = time.monotonic()
        self.update()

    @Slot(str, bool)
    def _on_set_mode_state(self, state: str, active: bool) -> None:
        self.mode_state = state
        self.session_active = active
        self.update()

    def _tick(self) -> None:
        now = time.monotonic()
        self._phase = (self._phase + 0.06) % (2.0 * math.pi)
        before = len(self.annotations)
        self.annotations = [
            a for a in self.annotations if a.ttl is None or (now - a.created_at) < a.ttl
        ]
        if self.guide_banner and (now - self.banner_ts) > 18.0:
            self.guide_banner = ""
        if self.session_active or self.annotations or self.guide_banner or len(self.annotations) != before:
            self.update()

    def paintEvent(self, event) -> None:
        if not self.session_active and not self.annotations and not self.guide_banner:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        now = time.monotonic()
        w = float(self.width())
        h = float(self.height())

        # 1. Subtle Screen-Edge Activity Halo (like macOS Skydive live screen border)
        if self.session_active and self.mode_state in ("listening", "thinking", "acting", "guiding"):
            halo_map = {
                "listening": QColor(56, 189, 248, 120),
                "thinking": QColor(129, 140, 248, 130),
                "acting": QColor(52, 211, 153, 155),
                "guiding": QColor(251, 191, 36, 145),
            }
            base_c = halo_map.get(self.mode_state, QColor(56, 189, 248, 120))
            pulse_alpha = int(base_c.alpha() * (0.72 + 0.28 * math.sin(self._phase * 1.4)))
            pen_c = QColor(base_c.red(), base_c.green(), base_c.blue(), pulse_alpha)
            painter.setPen(QPen(pen_c, 3.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(QRectF(1.5, 1.5, w - 3.0, h - 3.0), 10.0, 10.0)

        # 2. Visual Annotations & Click Ripples
        for ann in self.annotations:
            color = COLOR_PALETTE.get(ann.color_name, COLOR_PALETTE["cyan"])
            age = now - ann.created_at
            if ann.kind == "ripple":
                self._draw_ripple(painter, ann, color, age)
            elif ann.kind == "box":
                self._draw_box(painter, ann, color)
            elif ann.kind == "circle":
                self._draw_circle(painter, ann, color)
            elif ann.kind == "arrow":
                self._draw_arrow(painter, ann, color)

        # 3. Bottom-Center Teaching / Step Banner
        if self.guide_banner:
            self._draw_banner(painter, w, h)

    def _draw_ripple(self, painter: QPainter, ann: OverlayAnnotation, color: QColor, age: float) -> None:
        ttl = ann.ttl or 0.95
        progress = max(0.0, min(1.0, age / ttl))
        alpha = int(230 * (1.0 - progress))
        pt = self._to_local_pt(ann.nx, ann.ny)

        r1 = 10.0 + 36.0 * progress
        r2 = 4.0 + 18.0 * progress
        c1 = QColor(color.red(), color.green(), color.blue(), alpha)
        c2 = QColor(255, 255, 255, int(alpha * 0.85))

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(c1, 2.5))
        painter.drawEllipse(pt, r1, r1)
        painter.setPen(QPen(c2, 1.5))
        painter.drawEllipse(pt, r2, r2)

        if ann.label and progress < 0.85:
            self._draw_label_pill(painter, QPointF(pt.x() + 18, pt.y() - 18), ann.label, color, alpha=alpha)

    def _draw_box(self, painter: QPainter, ann: OverlayAnnotation, color: QColor) -> None:
        rect = self._to_local_box(ann.nx, ann.ny, ann.nw, ann.nh)
        pulse = 0.7 + 0.3 * math.sin(self._phase * 2.0)

        # Soft tinted fill
        fill = QColor(color.red(), color.green(), color.blue(), int(28 * pulse))
        stroke = QColor(color.red(), color.green(), color.blue(), int(235 * pulse))
        painter.setBrush(QBrush(fill))
        painter.setPen(QPen(stroke, 2.5))
        painter.drawRoundedRect(rect, 8.0, 8.0)

        # Outer glow ring
        glow = QColor(color.red(), color.green(), color.blue(), int(70 * pulse))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(glow, 6.0))
        painter.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 10.0, 10.0)

        if ann.step is not None:
            badge_center = QPointF(rect.left() - 6, rect.top() - 6)
            painter.setBrush(QBrush(color))
            painter.setPen(QPen(QColor(15, 23, 42), 1.5))
            painter.drawEllipse(badge_center, 11, 11)
            painter.setPen(QPen(QColor(15, 23, 42)))
            painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            painter.drawText(QRectF(badge_center.x() - 11, badge_center.y() - 11, 22, 22), Qt.AlignmentFlag.AlignCenter, str(ann.step))

        if ann.label:
            lbl_pt = QPointF(rect.left(), max(16.0, rect.top() - 32.0))
            self._draw_label_pill(painter, lbl_pt, ann.label, color)

    def _draw_circle(self, painter: QPainter, ann: OverlayAnnotation, color: QColor) -> None:
        pt = self._to_local_pt(ann.nx, ann.ny)
        dpr = self._screen_dpr()
        rx = max(18.0, (ann.nw / 1000.0) * (self.monitor_rect.width / dpr) * 0.5)
        ry = max(18.0, (ann.nh / 1000.0) * (self.monitor_rect.height / dpr) * 0.5)
        r = max(rx, ry)
        pulse = 1.0 + 0.06 * math.sin(self._phase * 2.2)

        painter.setBrush(QBrush(QColor(color.red(), color.green(), color.blue(), 26)))
        painter.setPen(QPen(color, 2.8))
        painter.drawEllipse(pt, r * pulse, r * pulse)

        if ann.label:
            self._draw_label_pill(painter, QPointF(pt.x() - 40, max(16.0, pt.y() - r - 34)), ann.label, color)

    def _draw_arrow(self, painter: QPainter, ann: OverlayAnnotation, color: QColor) -> None:
        end_pt = self._to_local_pt(ann.nx, ann.ny)
        if ann.from_nx is not None and ann.from_ny is not None:
            start_pt = self._to_local_pt(ann.from_nx, ann.from_ny)
        else:
            start_pt = QPointF(max(24.0, end_pt.x() - 110.0), max(24.0, end_pt.y() - 90.0))

        dx = end_pt.x() - start_pt.x()
        dy = end_pt.y() - start_pt.y()
        length = math.hypot(dx, dy)
        if length < 1.0:
            return
        ux, uy = dx / length, dy / length

        # Line shaft
        painter.setPen(QPen(QColor(15, 23, 42, 180), 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(start_pt, end_pt)
        painter.setPen(QPen(color, 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(start_pt, end_pt)

        # Arrowhead
        head_len = 14.0
        left_wing = QPointF(
            end_pt.x() - head_len * (ux * 0.86 - uy * 0.5),
            end_pt.y() - head_len * (uy * 0.86 + ux * 0.5),
        )
        right_wing = QPointF(
            end_pt.x() - head_len * (ux * 0.86 + uy * 0.5),
            end_pt.y() - head_len * (uy * 0.86 - ux * 0.5),
        )
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(QPolygonF([end_pt, left_wing, right_wing]))

        if ann.label:
            self._draw_label_pill(painter, QPointF(start_pt.x() - 10, max(16.0, start_pt.y() - 32)), ann.label, color)

    def _draw_label_pill(
        self, painter: QPainter, pos: QPointF, text: str, accent: QColor, alpha: int = 240
    ) -> None:
        font = QFont("Segoe UI", 10, QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        tw = metrics.horizontalAdvance(text)
        th = metrics.height()
        pad_x, pad_y = 10, 5
        box_w = tw + pad_x * 2
        box_h = th + pad_y * 2

        x = max(8.0, min(self.width() - box_w - 8.0, pos.x()))
        y = max(8.0, min(self.height() - box_h - 8.0, pos.y()))
        rect = QRectF(x, y, box_w, box_h)

        bg = QColor(15, 20, 30, int(alpha * 0.92))
        border = QColor(accent.red(), accent.green(), accent.blue(), alpha)
        painter.setBrush(QBrush(bg))
        painter.setPen(QPen(border, 1.4))
        painter.drawRoundedRect(rect, 8.0, 8.0)

        painter.setPen(QPen(QColor(244, 247, 252, alpha)))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_banner(self, painter: QPainter, w: float, h: float) -> None:
        font = QFont("Segoe UI", 11, QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        text = self.guide_banner
        tw = min(int(w * 0.7), metrics.horizontalAdvance(text) + 36)
        bh = 44.0
        bx = (w - tw) / 2.0
        by = h - 92.0
        rect = QRectF(bx, by, float(tw), bh)

        painter.setBrush(QBrush(QColor(15, 19, 28, 232)))
        painter.setPen(QPen(QColor(56, 189, 248, 210), 1.5))
        painter.drawRoundedRect(rect, 22.0, 22.0)

        painter.setPen(QPen(QColor(240, 248, 255)))
        painter.drawText(rect.adjusted(14, 0, -14, 0), Qt.AlignmentFlag.AlignCenter, text)
