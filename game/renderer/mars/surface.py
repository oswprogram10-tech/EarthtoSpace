"""Body-local loading, exact shared boundaries and pick conversion. No game-state writes."""
from pathlib import Path
import hashlib
import json
import math
import numpy as np

from game.geo.schema import GeoData, pixel_of_latlon, encode_uid_rgb
from game.renderer.globe.camera import unit_of_latlon
from game.renderer.globe.picking import surface_hit_at_ndc

ROOT = Path(__file__).resolve().parents[3] / "assets/maps/mars"


def warp(point, params, inverse=False):
    p = np.array(point, dtype=np.float64, copy=True)
    for axis, amp, freq in reversed(params) if inverse else params:
        a = int(axis)
        i, j = (a + 1) % 3, (a + 2) % 3
        t = (-amp if inverse else amp) * np.sin(p[..., a] * freq)
        c, s = np.cos(t), np.sin(t)
        p[..., i], p[..., j] = c*p[..., i]-s*p[..., j], s*p[..., i]+c*p[..., j]
    return p


class MarsSurface:
    body_id = "mars"

    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.manifest = json.loads((self.root/"surface_runtime_manifest.json").read_text(encoding="utf-8"))
        m = self.manifest
        if m["schema_version"] != 1 or m["body_id"] != self.body_id:
            raise ValueError("Mars surface version mismatch")
        self.count = m["count"]
        self.radius_km = m["radius_km"]
        for name, digest in m["sha256"].items():
            with (self.root/name).open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                    raise ValueError("Mars asset checksum mismatch: " + name)
        with np.load(self.root/"surface_provinces.npz", allow_pickle=False) as r:
            self.start = r["lookup"]
            self._ids = None
            self.centers = r["center_latlon"]
            self.area = r["area_km2"]
        with np.load(self.root/"surface_mesh.npz", allow_pickle=False) as v:
            self.ptr = v["neighbor_ptr"]
            self.idx = v["neighbor_idx"]
            self.seeds = v["unit_seed"]
            self.twists = v["twist_axis_amp_frequency"]
        if (self.start.shape != (m["height"]//4, m["width"]//4) or self.start.dtype != np.int32
                or self.start.min() != 1 or self.start.max() != self.count
                or len(self.ptr) != self.count + 1 or np.diff(self.ptr).max() > 8):
            raise ValueError("invalid Mars geometry")
        self.terrain = json.loads((self.root/"terrain.json").read_text(encoding="utf-8"))
        self.dem = [np.fromfile(self.root/g["path"], "<i2").reshape(g["height"],g["width"])
                    for g in self.terrain["layers"]]
        self.bounds = self.terrain["layers"][1]["bboxWSEN"]
        for a in [self.start,self.centers,self.area,self.ptr,self.idx,self.seeds,self.twists,*self.dem]:
            a.flags.writeable = False

    @property
    def ids(self):
        """Inflate the exchange grid only for explicit raster or stock-GeoData conversion."""
        if self._ids is None:
            with np.load(self.root/"surface_provinces.npz",allow_pickle=False) as r:
                self._ids=r["province_index"]
            self._ids.flags.writeable=False
        return self._ids

    def uid(self, i):
        if not 1 <= i <= self.count:
            raise ValueError("invalid local index")
        return f"mars:{i}"

    def neighbors(self, i):
        self.uid(i)
        return self.idx[self.ptr[i-1]:self.ptr[i]] + 1

    def raster(self, lat, lon):
        if not math.isfinite(lon) or not -90 <= lat <= 90:
            raise ValueError("latitude/longitude")
        x,y = pixel_of_latlon([lat],[lon],self.ids.shape[1],self.ids.shape[0])
        return int(self.ids[y[0],x[0]])

    def at(self, lat, lon):
        """Start at the containing texel and descend the convex hull graph to the nearest site."""
        if not math.isfinite(lon) or not -90 <= lat <= 90:
            raise ValueError("latitude/longitude")
        x,y=pixel_of_latlon([lat],[lon],self.start.shape[1],self.start.shape[0])
        i=int(self.start[y[0],x[0]])-1
        p = warp(unit_of_latlon(lat,(lon+180)%360-180),self.twists)
        while True:
            nb = self.idx[self.ptr[i]:self.ptr[i+1]]
            dots = self.seeds[nb] @ p
            best = int(nb[dots.argmax()])
            if float(self.seeds[best] @ p) <= float(self.seeds[i] @ p):
                return int(i+1)
            i = best

    def pick(self, snapshot, ndc_x, ndc_y, aspect):
        hit = surface_hit_at_ndc(snapshot,ndc_x,ndc_y,aspect)
        return None if hit is None else self.uid(self.at(hit.lat,hit.lon))

    def height(self,lat,lon,detail=True):
        if not math.isfinite(lon) or not -90 <= lat <= 90:
            raise ValueError("latitude/longitude")
        if abs(lat)==90:
            return None, "pole"
        lon=(lon+180)%360-180
        west,south,east,north=self.bounds
        if detail and west<=lon<east and south<lat<=north:
            x=int((lon-west)/(east-west)*1024)
            y=int((north-lat)/(north-south)*1024)
            return int(self.dem[1][y,x])/10, "HiRISE"
        x,y=pixel_of_latlon([lat],[lon],2880,1440)
        return int(self.dem[0][y[0],x[0]]), "MOLA"

    def boundary(self,i,subdivisions=12):
        """Dense samples along exact shared curved edges in +Y north, +Z lon 0, km."""
        self.uid(i)
        with np.load(self.root/"surface_mesh.npz",allow_pickle=False) as v:
            ptr=v["polygon_ptr"]
            vertices=v["unit_corner"][v["corner_index"][ptr[i-1]:ptr[i]]]
        t=np.arange(subdivisions)[None,:,None]/subdivisions
        p=vertices[:,None,:]*(1-t)+np.roll(vertices,-1,axis=0)[:,None,:]*t
        p=p.reshape(-1,3)
        p/=np.linalg.norm(p,axis=1)[:,None]
        return warp(np.vstack([p,p[0]]),self.twists,True)*self.radius_km

    def as_globe(self):
        """Optional isolated GeoData conversion for the stock renderer. Never insert into SimState."""
        n=self.count
        codes=tuple(self.uid(i) for i in range(1,n+1))
        geo=GeoData(map_id="mars", width=self.ids.shape[1],height=self.ids.shape[0],
            province_uid=np.arange(1,n+1,dtype=np.int32),province_kind=np.zeros(n,np.int8),
            province_state_idx=np.full(n,-1,np.int32),province_latlon=self.centers,
            province_area_km2=self.area,province_coastal=np.zeros(n,np.int8),
            neighbor_ptr=self.ptr,neighbor_idx=self.idx,province_codes=codes,province_names=codes,
            state_codes=(),state_names=(),canals=(),raw={"body_id":"mars"})
        return geo,self.ids-1

    def rgb_uid(self):
        return encode_uid_rgb(self.ids)
