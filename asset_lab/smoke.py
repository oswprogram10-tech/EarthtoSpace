import http.server,threading,functools
server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(http.server.SimpleHTTPRequestHandler,directory='dist'))
threading.Thread(target=server.serve_forever,daemon=True).start()
from pathlib import Path
from playwright.sync_api import sync_playwright
import json,hashlib
out=Path('out/review/screens');out.mkdir(exist_ok=True,parents=True)
with sync_playwright() as driver:
 b=driver.chromium.launch(executable_path='/usr/bin/chromium',args=['--enable-unsafe-swiftshader','--use-angle=swiftshader'],headless=True)
 p=b.new_page(viewport={'width':1512,'height':930})
 p.on('pageerror',lambda e:print('ERROR',e))
 p.on('console',lambda msg:print(msg.text[:150]) if msg.type=='error' else None)
 p.goto(f'http://127.0.0.1:{server.server_port}/')
 p.set_default_timeout(15000)
 def shot(name):
  p.mouse.move(1,1)
  p.screenshot(path=str(out/(name+'.png')))
 def btn(q):p.locator(q).click()
 def select(name):p.locator('#list button').filter(has_text=name).first.click()
 def download(action):
  with p.expect_download() as event:btn('#'+action)
  return Path(event.value.path())
 shot('discovery')
 select('입체 연구');shot('inclined')
 p.fill('#pitch','31.5');p.press('#pitch','Tab')
 assert p.inner_text('#notice')=='',p.inner_text('#notice')
 btn('#undo');assert float(p.input_value('#pitch'))==0
 btn('#redo');assert float(p.input_value('#pitch'))==31.5
 p.reload();btn('#restore');assert float(p.input_value('#pitch'))==31.5
 p.select_option('#parts','n1');p.fill('#x','31');p.press('#x','Tab')
 assert 'gap' in p.inner_text('#notice')
 btn('#realign');assert p.inner_text('#notice')=='',p.inner_text('#notice')
 shot('repaired')
 for name,id in [('회전형','torus'),('화성 정착지','mars'),('심우주 수송선','transit')]:
  select(name);shot(id)
 for e in range(1,7):
  p.locator('#list button').nth(12+e).click();shot('era'+str(e))
 btn('#mode button:nth-child(4)')
 for i in range(7):
  p.locator('#list button').nth(i).click();shot('growth'+str(i+1))
 for i,name in enumerate(['coast','river','mountain','plain']):
  p.locator('#list button').nth(i+7).click()
  assert p.inner_text('#notice')=='',p.inner_text('#notice')
  shot(name)
  if name=='river':
   p.mouse.move(740,440)
   p.mouse.wheel(0,1300);shot('river-far')
   assert p.inner_text('#sub').split()[1]!=p.inner_text('#sub').split()[3]
   btn('#fit')
 btn('#mode button:nth-child(3)');select('사방 결합')
 p.select_option('#add','array');btn('#free')
 assert 'detached' in p.inner_text('#notice')
 btn('#nearest');assert p.inner_text('#notice')=='',p.inner_text('#notice')
 btn('#undo');assert 'detached' in p.inner_text('#notice')
 btn('#undo');assert p.locator('#parts option').count()==1
 btn('#pins');p.select_option('#add','array');p.select_option('#socket','port');btn('#snap')
 assert p.locator('#parts option').count()==2,p.inner_text('#notice')
 shot('sockets')
 setup=download('save')
 btn('#turn');assert 'direction' in p.inner_text('#notice')
 shot('errors');btn('#del');assert p.locator('#parts option').count()==1
 p.set_input_files('#file',setup)
 p.wait_for_function("document.querySelector('#parts').length===2")
 for fmt in ('GLB','glTF'):
  p.select_option('#format',fmt)
  data=download('export').read_bytes()
  info=json.loads(download('manifest').read_bytes())
  assert info['sha256']==hashlib.sha256(data).hexdigest()
  if fmt=='glTF':assert len(json.loads(data)['nodes'])>=2
 p.select_option('#lod','2');p.select_option('#palette','Regolith')
 btn('#mode button:nth-child(2)');select('시대별 주택')
 p.select_option('#style','Cold');p.select_option('#era','3')
 p.fill('#floors','4');p.press('#floors','Tab');shot('house')
 print('Editor smoke passed',b.version)
