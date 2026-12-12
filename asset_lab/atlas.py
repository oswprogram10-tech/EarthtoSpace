"""Generate a 3x3 neutral detail atlas with a one-pixel inset per swatch."""
from PIL import Image
from io import BytesIO
import json,base64
img=Image.new("L",(48,48))
for y in range(48):
 for x in range(48):
  m=x//16+y//16*3
  i,j=x%16,y%16
  lines=[j%5==0,(j%4==0 or (i+4*(j//4))%8==0),i%7==0,
         i%7==0 or j%7==0,False,(i+j)%6==0,j%6==0,i%5==0,False]
  img.putpixel((x,y),[240,218,235,208,255,246,248,242,255][m] if lines[m] else 255)
buf=BytesIO()
img.save(buf,'PNG')
def b64(data):return base64.b64encode(data).decode()
open('swatches.json','w').write(json.dumps(dict(png=b64(buf.getvalue()),raw=b64(img.tobytes())))+'\n')
