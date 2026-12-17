"""Read-only surface layer for the existing EarthtoSpace MainWindow."""
import moderngl
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from game.renderer.globe.camera import OrbitCamera, ndc_of_pixel, wrap_deg
from game.renderer.globe.picking import surface_hit_at_ndc

from .gpu import Renderer


class MarsViewport(QOpenGLWidget):
    province_selected=Signal(str)
    report=Signal(str)
    def __init__(self,model):
        super().__init__()
        fmt=QSurfaceFormat()
        fmt.setVersion(3,3)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        fmt.setSamples(0)
        self.setFormat(fmt)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320,290)
        self.model=model
        self.camera=OrbitCamera(41,-5,2.44)
        self.selected=0
        self.renderer=None
        self.last=None
        self.press=None
        self.error=""
        self.render_count=0
        self.setToolTip("드래그 회전 · 휠 확대 · 클릭 선택 · 더블 클릭으로 접근")

    def initializeGL(self):
        try:
            self.ctx=moderngl.create_context(require=330)
            self.renderer=Renderer(self.ctx,self.model)
            self.context().aboutToBeDestroyed.connect(self.release)
        except Exception as e:
            self.error=str(e)
            self.report.emit("OpenGL 3.3 초기화 오류  "+self.error[:65])

    def release(self):
        if self.renderer:
            self.makeCurrent()
            self.renderer.release()
            self.renderer=None
            self.doneCurrent()

    def restore(self):
        f=self.context().functions()
        f.glPixelStorei(0x0CF5,4)
        f.glPixelStorei(0x0D05,4)

    def paintGL(self):
        if not self.renderer:
            return
        fbo=self.ctx.detect_framebuffer(self.defaultFramebufferObject())
        frame=self.camera.snapshot()
        self.renderer.draw(fbo,frame,fbo.size,self.selected)
        self.restore()
        self.last=(frame,fbo.size)
        self.render_count+=1

    def point(self,pos):
        if not self.last:
            return None
        snap,(w,h)=self.last
        x=int(pos.x()*w/self.width())
        y=int(pos.y()*h/self.height())
        hit=surface_hit_at_ndc(snap,*ndc_of_pixel(x,y,w,h),w/h)
        if hit is None:
            return None
        return snap,w,h,x,y,hit

    def select_at(self,pos):
        pt=self.point(pos)
        if not pt:
            return None
        snap,w,h,x,y,hit=pt
        self.makeCurrent()
        try:
            i=self.renderer.pick_pixel(snap,(w,h),x,y)
            self.ctx.detect_framebuffer(self.defaultFramebufferObject()).use()
            self.restore()
        finally:
            self.doneCurrent()
        if i:
            self.select(i,hit.lat,hit.lon,snap.distance)
            return self.model.uid(i)

    def select(self,i,lat,lon,zoom):
        self.selected=int(i)
        uid=self.model.uid(i)
        z,source=self.model.height(lat,lon,zoom<=.012)
        altitude=f"{z:,.1f} m" if z is not None else "극점 고도 미표시"
        self.report.emit(f"{uid}    {self.model.area[i-1]:,.1f} km²    이웃 {len(self.model.neighbors(i))}곳\n"
             f"{lat:+.5f}°   {lon%360:.5f}°E    {source}  {altitude}")
        self.province_selected.emit(uid)
        self.update()

    def focus_at(self,lat,lon,distance):
        self.camera.yaw_deg=wrap_deg(lon)
        self.camera.pitch_deg=max(-90.,min(90.,lat))
        self.camera.distance=max(.00085,min(5.,distance))
        self.update()

    def goto(self,lat,lon,distance):
        self.focus_at(lat,lon,distance)
        self.select(self.model.at(lat,lon),lat,lon,distance)

    def mousePressEvent(self,e):
        if e.button()==Qt.MouseButton.LeftButton:
            self.press=(e.position(),self.camera.snapshot())

    def mouseMoveEvent(self,e):
        if self.press:
            start,snap=self.press
            delta=e.position()-start
            if delta.manhattanLength()>3:
                speed=36.*snap.distance/max(self.height(),1)
                self.focus_at(snap.pitch_deg+speed*delta.y(),snap.yaw_deg-speed*delta.x(),snap.distance)

    def mouseReleaseEvent(self,e):
        if self.press and (e.position()-self.press[0]).manhattanLength()<=3:
            self.select_at(e.position())
        self.press=None

    def mouseDoubleClickEvent(self,e):
        self.press=None
        pt=self.point(e.position())
        if pt:
            hit=pt[-1]
            self.goto(hit.lat,hit.lon,self.camera.distance*.24)

    def wheelEvent(self,e):
        steps=e.angleDelta().y()/120
        if not steps:
            return
        pt=self.point(e.position())
        cam=self.camera
        new=max(.00085,min(5.,cam.distance*.78**steps))
        self.focus_at(cam.pitch_deg,cam.yaw_deg,new)
        if pt and abs(cam.pitch_deg)<88:
            _,w,h,x,y,hit=pt
            for _ in range(5):
                p=surface_hit_at_ndc(cam.snapshot(),*ndc_of_pixel(x,y,w,h),w/h)
                if not p:
                    break
                self.focus_at(cam.pitch_deg+hit.lat-p.lat,cam.yaw_deg+wrap_deg(hit.lon-p.lon),new)
        e.accept()
