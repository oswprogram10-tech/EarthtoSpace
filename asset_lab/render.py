import sys,csv,http.server,threading,functools,subprocess
from pathlib import Path
from playwright.sync_api import sync_playwright
subprocess.run(['node','--input-type=module','-e',"""import {build} from 'esbuild';await build({entryPoints:['benchmark.js'],bundle:true,outfile:'out/bench/b.js'})"""],check=True)
Path('out/bench/index.html').write_text('<body><script src="b.js"></script>')
server=http.server.ThreadingHTTPServer(('127.0.0.1',0),functools.partial(http.server.SimpleHTTPRequestHandler,directory='out/bench'))
threading.Thread(target=server.serve_forever,daemon=True).start()
hardware='--hardware' in sys.argv
with sync_playwright() as driver:
 b=driver.chromium.launch(executable_path='/usr/bin/chromium',args=[] if hardware else ['--enable-unsafe-swiftshader','--use-angle=swiftshader'],headless=not hardware)
 p=b.new_page()
 p.on('console',lambda msg:print(msg.text[:480],flush=True))
 p.goto(f'http://127.0.0.1:{server.server_port}/')
 if hardware and p.evaluate('window.renderBackend')!='hardware-reported': raise RuntimeError('Hardware renderer not verified')
 rows=p.evaluate('runBench()')
 assert not any(r['context_lost'] or r['live_geometries'] or r['live_textures'] for r in rows)
 Path('out/review').mkdir(exist_ok=True)
 with open('out/review/HARDWARE.csv' if hardware else 'out/review/RENDER_BENCHMARK.csv','w') as f:
  w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
