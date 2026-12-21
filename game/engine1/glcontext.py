"""GL object lifecycle for the explore surface: release exactly once, in the context that made them.

Same behaviour as the giant-planet observation page's helper (M5-D R3: release on page release, on a
start/draw failure, and as a last resort when Qt destroys the context), kept here so the two optional views
stay independent packages (neither imports the other).
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QOffscreenSurface, QOpenGLContext


class GpuObjects:
    """The renderer's GL objects with the context that made them. A plain object, not the widget: Qt's
    "context about to be destroyed" signal reaches it even while the widget itself is being deleted (a slot on
    the half-destroyed widget is no longer called)."""

    def __init__(self) -> None:
        self.renderer = None
        self.context = None  # the QOpenGLContext the objects were made in
        self.surface = None  # a surface of that context's format, to make it current for the release
        self._context_ptr = 0
        self.releases = 0  # times the objects were released (0 or 1)
        self.note = ""  # why a release could not run GL calls ("" when it did or had nothing to do)

    def adopt(self, qctx) -> None:
        surf = QOffscreenSurface()
        surf.setFormat(qctx.format())
        surf.create()
        self.context, self.surface = qctx, surf
        self._context_ptr = _cpp_pointer(qctx)
        qctx.aboutToBeDestroyed.connect(self._on_context_destroyed, Qt.ConnectionType.DirectConnection)

    def _on_context_destroyed(self) -> None:
        # Emitted by the context itself from its destroy(): the C++ object is alive, but when the widget is
        # being deleted shiboken has already invalidated our Python wrapper of it; wrap the same object again
        import shiboken6

        if self.context is not None and not shiboken6.isValid(self.context) and self._context_ptr:
            self.context = shiboken6.wrapInstance(self._context_ptr, QOpenGLContext)  # not owned by Python
        self.release()
        self.context, self._context_ptr = None, 0  # the context is going away: keep nothing of it

    def release(self) -> None:
        """Release the GL objects once, in the context that made them. Safe to call again.

        The owning context is made current on its own offscreen surface (never through the widget, which may
        be half destroyed); inside initializeGL/paintGL it is already current. The context that was current
        before is made current again. Nothing is released with another context current."""
        renderer, qctx, surf = self.renderer, self.context, self.surface
        self.renderer = self.surface = None
        if renderer is None:  # nothing made (start failed: nothing to free) or released
            if surf is not None:
                surf.destroy()
            return
        try:
            if qctx is None or not qctx.isValid():
                self.note = "컨텍스트 없음: GL 호출 생략"
                return
            prev = QOpenGLContext.currentContext()
            switch = not _same_qobject(prev, qctx)
            prev_surface = prev.surface() if (switch and prev is not None) else None
            if switch and (surf is None or not qctx.makeCurrent(surf)):
                self.note = "소유 컨텍스트를 현재로 만들 수 없음: GL 호출 생략"
                return
            try:
                # unbind first: a program still current in its context is only flagged by glDeleteProgram and
                # lives on until the context dies; unbound, it goes at once
                f = qctx.extraFunctions()
                f.glUseProgram(0)
                f.glBindVertexArray(0)
                renderer.release()
                self.releases += 1
            finally:
                if switch:
                    qctx.doneCurrent()
                    if prev is not None and prev_surface is not None:
                        prev.makeCurrent(prev_surface)
        finally:
            if surf is not None:
                surf.destroy()


def _cpp_pointer(obj) -> int:
    import shiboken6

    return int(shiboken6.getCppPointer(obj)[0])


def _same_qobject(a, b) -> bool:
    if a is None or b is None:
        return a is b
    return a is b or _cpp_pointer(a) == _cpp_pointer(b)
