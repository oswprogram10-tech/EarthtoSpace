"""Optional PySide6 surface for EarthtoSpace. Mount explicitly on one MainWindow."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QWidget,
)

from game.renderer.globe.camera import OrbitCamera, project_latlon, wrap_deg


class Globe(QWidget):
    picked=Signal(object)
    def __init__(self,surface,parent=None):
        super().__init__(parent)
        self.model=surface
        self.camera=OrbitCamera(-165.44,.64,2.54)
        self.frame=None
        self.press=None
        self.selected=0
        self.position=None
        self.limit=960
        self.lines=True
        self.drag=False
        self.setMinimumSize(260,225)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def focus_at(self,lat,lon,distance):
        # Same axes as OrbitCamera, with a wider inspection range for polar cells.
        self.camera.pitch_deg=max(-89.999999,min(89.999999,lat))
        self.camera.yaw_deg=wrap_deg(lon)
        self.camera.distance=max(.055,min(5.,distance))
        self.update()

    def select(self,item):
        self.selected=item['province_index'] if item else 0
        self.position=(item['lat'],item['lon']) if item else None
        self.picked.emit(item)
        self.update()

    def paintEvent(self,event):
        quality=min(self.limit,480) if self.drag else self.limit
        factor=min(1.,quality/max(self.width(),self.height()))
        w,h=max(1,round(self.width()*factor)),max(1,round(self.height()*factor))
        snap=self.camera.snapshot()
        key=(w,h,snap,self.selected,self.lines)
        if self.frame is None or self.key!=key:
            self.frame=self.model.render(snap,(w,h),self.selected,self.lines)
            self.key=key
        buf=self.frame.rgb
        image=QImage(buf.data,w,h,buf.strides[0],QImage.Format.Format_RGB888)
        p=QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(self.rect(),image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.position:
            lat,lon=self.position
            x,y,vis=project_latlon(snap,np.array([lat]),np.array([lon]),w/h)
            if vis[0]:
                loc=QPointF((x[0]+1)*self.width()/2,(1-y[0])*self.height()/2)
                p.setPen(QPen(QColor('#142535'),4))
                p.drawEllipse(loc,7,7)
                p.setPen(QPen(QColor('#c5fff5'),2))
                p.drawEllipse(loc,7,7)
        p.fillRect(10,10,207,26,QColor(5,14,22,205))
        p.setPen(QColor('#aaeade'))
        p.drawText(18,28,f'{snap.pitch_deg:+.3f}°  ·  {snap.yaw_deg%360:.3f}°E')
        p.fillRect(10,self.height()-35,217,24,QColor(5,14,22,205))
        mode='프로빈스 경계' if snap.distance<.88 and self.lines else '지형'
        p.drawText(18,self.height()-18,f'{mode}   /   {w} × {h}')
        p.end()

    def at(self,pos):
        if self.frame is None:return None
        h,w=self.frame.hits.shape
        return self.frame.pick(math.floor(pos.x()*w/self.width()),math.floor(pos.y()*h/self.height()))

    def mousePressEvent(self,e):
        if e.button()==Qt.MouseButton.LeftButton:
            self.press=e.position()
            self.start=self.camera.snapshot()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self,e):
        if self.press is None:return
        d=e.position()-self.press
        if d.manhattanLength()>4 or self.drag:
            self.drag=True
            k=36.*self.start.distance/max(1,self.height())
            self.focus_at(self.start.pitch_deg+d.y()*k,self.start.yaw_deg-d.x()*k,self.start.distance)

    def mouseReleaseEvent(self,e):
        if self.press is None:return
        if not self.drag and (e.position()-self.press).manhattanLength()<=4:
            self.select(self.at(e.position()))
        self.press=None
        self.drag=False
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.update()

    def mouseDoubleClickEvent(self,e):
        point=self.at(e.position())
        if point:
            self.select(point)
            self.focus_at(point['lat'],point['lon'],self.camera.distance*.36)
        self.press=None

    def zoom(self,ratio):
        s=self.camera.snapshot()
        self.focus_at(s.pitch_deg,s.yaw_deg,s.distance*ratio)

    def wheelEvent(self,e):
        self.zoom(.82**max(-8,min(8,e.angleDelta().y()/120.)))
        e.accept()
