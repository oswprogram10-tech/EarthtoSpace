"""Read-only game-native integration. Mount only after constructing MainWindow."""
import moderngl
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from game.renderer.globe.camera import (
    OrbitCamera,
    latlon_at_ndc,
    ndc_of_pixel,
    wrap_deg,
)

from .render import Renderer


class Globe(QOpenGLWidget):
    picked=Signal(dict)
    failed=Signal(str)
    def __init__(self,model):
        super().__init__()
        fmt=QSurfaceFormat()
        fmt.setVersion(3,3)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        self.setFormat(fmt)
        self.setMinimumSize(380,310)
        self.model=model
        self.camera=OrbitCamera(161.98,31.65,2.65)
        self.selected=0
        self.relief=9.
        self.borders=True
        self.renderer=None
        self.record=None
        self.anchor=None
        self.frames=0

    def initializeGL(self):
        try:
            self.ctx=moderngl.create_context(require=330)
            self.renderer=Renderer(self.ctx,self.model)
            self.context().aboutToBeDestroyed.connect(self.cleanup)
        except Exception as e:
            self.failed.emit(str(e))

    def cleanup(self):
        if self.renderer:
            self.makeCurrent()
            self.renderer.release()
            self.renderer=None
            self.doneCurrent()

    def paintGL(self):
        if self.renderer is None:return
        fb=self.ctx.detect_framebuffer(self.defaultFramebufferObject())
        snapshot=self.camera.snapshot()
        size=fb.size
        if min(size)<=0:return
        self.renderer.draw(fb,snapshot,size,self.selected,self.borders,self.relief)
        self.record=(snapshot,size)
        self.frames+=1

    def pick(self,x,y):
        if self.record is None or not self.renderer:return None
        snap,(w,h)=self.record
        px,py=int(x*w/self.width()),int(y*h/self.height())
        if not (0<=px<w and 0<=py<h):return None
        latlon=latlon_at_ndc(snap,*ndc_of_pixel(px,py,w,h),w/h)
        if latlon is None:return None
        self.makeCurrent()
        try:
            idx=self.renderer.pick(snap,(w,h),px,py)
            self.ctx.detect_framebuffer(self.defaultFramebufferObject()).use()
        finally:self.doneCurrent()
        if not idx:return None
        return self.model.describe(*latlon,index=idx)

    def select(self,info):
        if not info:return
        self.selected=info['index']
        self.picked.emit(info)
        self.update()

    def focus_site(self,lat,lon,dist=.21):
        self.camera.pitch_deg=max(-89.999,min(89.999,lat))
        self.camera.yaw_deg=wrap_deg(lon)
        self.camera.distance=dist
        self.select(self.model.describe(lat,lon))

    def mousePressEvent(self,e):
        if e.button()==Qt.MouseButton.LeftButton:
            self.anchor=e.position()
            self.prior=self.anchor
            self.dragging=False

    def mouseMoveEvent(self,e):
        if self.anchor is None:return
        if (e.position()-self.anchor).manhattanLength()>3:self.dragging=True
        if self.dragging:
            delta=e.position()-self.prior
            self.prior=e.position()
            k=.064*self.camera.distance*600/max(self.height(),1)
            self.camera.yaw_deg=wrap_deg(self.camera.yaw_deg-delta.x()*k)
            self.camera.pitch_deg=max(-89.999,min(89.999,self.camera.pitch_deg+delta.y()*k))
            self.update()

    def mouseReleaseEvent(self,e):
        if self.anchor is None:return
        self.anchor=None
        if not self.dragging:self.select(self.pick(e.position().x(),e.position().y()))

    def zoom(self,factor):
        self.camera.distance=max(.056,min(3.9,self.camera.distance*factor))
        self.update()

    def wheelEvent(self,e):
        self.zoom(.82**(e.angleDelta().y()/120))
        e.accept()
