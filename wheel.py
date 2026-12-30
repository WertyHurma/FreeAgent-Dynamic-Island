"""Keep page scrolling independent of the setting under the pointer."""
from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWidgets import QApplication, QAbstractSpinBox, QComboBox, QSlider, QScrollArea


class PageWheel(QObject):
    def eventFilter(self, obj, event):
        if event.type() not in (QEvent.Type.Wheel, QEvent.Type.Show, QEvent.Type.Polish):
            return False
        if not isinstance(obj, (QComboBox, QAbstractSpinBox, QSlider)):
            return False
        if event.type() != QEvent.Type.Wheel:
            if obj.focusPolicy() != Qt.FocusPolicy.StrongFocus:
                obj.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            return False
        parent = obj.parentWidget()
        while parent:
            if isinstance(parent, QScrollArea):
                viewport = parent.viewport()
                forwarded = QWheelEvent(viewport.mapFromGlobal(event.globalPosition()),
                    event.globalPosition(), event.pixelDelta(), event.angleDelta(),
                    event.buttons(), event.modifiers(), event.phase(), event.inverted(),
                    Qt.MouseEventSource.MouseEventNotSynthesized, event.pointingDevice())
                QApplication.sendEvent(viewport, forwarded)
                break
            parent = parent.parentWidget()
        event.accept()
        return True
