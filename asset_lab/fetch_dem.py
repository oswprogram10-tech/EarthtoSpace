import math,urllib.request,hashlib,io,json
from PIL import Image
from pathlib import Path
import numpy as np
for name,lat,lon in [('coast',37.760,-122.5085),('river',45.518,-122.668),('mountain',40.005,-105.289),('plain',38.89,-97.58)]:
 z=12;size=256*2**z
 x=int(size*(lon+180)/360);y=int(size*(1-math.asinh(math.tan(math.radians(lat)))/math.pi)/2)
 N=65
 a=np.zeros((N,N))
 sources=[]
 for i in range((x-32)//256,(x+32)//256+1):
  for j in range((y-32)//256,(y+32)//256+1):
   url=f'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{i}/{j}.png'
   data=urllib.request.urlopen(url,timeout=25).read()
   sources.append([url,hashlib.sha256(data).hexdigest()])
   pix=np.asarray(Image.open(io.BytesIO(data)),dtype=float)
   dem=pix[:,:,0]*256+pix[:,:,1]+pix[:,:,2]/256-32768
   for r in range(N):
    for c in range(N):
     u=x-32+c-i*256;v=y-32+r-j*256
     if 0<=u<256 and 0<=v<256:a[r,c]=dem[v,u]
 def coord(c,r):
  return [round((x-32+c+.5)/size*360-180,7),round(math.degrees(math.atan(math.sinh(math.pi*(1-2*(y-32+r+.5)/size)))),7)]
 print(name,a.min(),a.max(),coord(0,0),coord(64,64))
 for row in a[::6]:
  print(''.join('~' if h<=0 else ' .:o*#@'[int(min(6,max(0,h/(a.max() or 1)*6)))] for h in row[::2]))
 Path('terrain').mkdir(exist_ok=True)
 Path('terrain/'+name+'.json').write_text(json.dumps(dict(name=name,crs="EPSG:4326",nw=coord(0,0),se=coord(64,64),sources=sources,heights=a.round(2).tolist()),separators=(',',':'))+'\n')
