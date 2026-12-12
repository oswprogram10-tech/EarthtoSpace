"""Render a matched pair from each original and current GLB set."""
import csv, functools, hashlib, http.server, json, shutil, subprocess, sys, threading
from pathlib import Path
from playwright.sync_api import sync_playwright

old, new = Path(sys.argv[1]), Path("out")
temp = new / "pairs"
review = new / "review"
dest = review / "comparisons"
dest.mkdir(exist_ok=True)
sets = {}
for side, root in [("old", old), ("new", new)]:
    sets[side] = {r["file"]: r for r in json.loads((root/"review/ASSET_MANIFEST.json").read_text())}
    for file, item in sets[side].items():
        assert hashlib.sha256((root/file).read_bytes()).hexdigest() == item["sha256"], file
    (temp/side).mkdir(parents=True, exist_ok=True)
assert len(sets["old"]) == 351 and sets["old"].keys() <= sets["new"].keys()
with (review/"GLB_DELTA.csv").open("w") as f:
    writer = csv.writer(f)
    writer.writerow(["file","old_triangles","new_triangles","old_bytes","new_bytes","old_sha256","new_sha256"])
    for path, item in sets["new"].items():
        writer.writerow([path]+[sets[s].get(path,{}).get(k) for k in ["triangles","file_bytes","sha256"] for s in ["old","new"]])
cases = {}
for i,name in enumerate(["Steam & brick","Electrification","Aviation","Space age","Automation","Future industry"],1):
    cases[f"era{i}"] = f"Era {i:02d}   /   {name}"
for i in range(1,8):
    cases[f"growth{i}"] = f"Urban growth   /   Stage {i:02d}"
for k,name in dict(factory="Factory", cooler="Cooling tower",wind="Wind turbine",launch="Launch complex",tower="High-rise",wheel="Habitat wheel",torus="Orbital ring").items():
    cases[k] = "Profile   /   " + name
subprocess.run(["node","--input-type=module","-e","import {build} from 'esbuild';await build({entryPoints:['compare.js'],bundle:true,outfile:'out/pairs/show.js'})"],check=True)
(temp/"index.html").write_text("""<!doctype html><meta charset=utf-8>
<style>
*{box-sizing:border-box}body{margin:0;background:#101a22;color:#ebf0f2;font:16px Arial,sans-serif;padding:24px}
header,section,footer,div{display:flex;align-items:center;justify-content:space-between}
header{height:44px;margin-bottom:20px} b{letter-spacing:2px;color:#a0bccd;font-size:15px}
strong{font-size:25px}em{font: bold 16px monospace;color:#ffd386}
article{background:#20303e;border-radius:9px;overflow:hidden}
div{height:48px;padding:0 20px;font-weight:bold} span{color:#adc4d6;font:15px monospace}
img{display:block;background:radial-gradient(ellipse at center,#304456,#182633)}
footer{height:44px;font:14px monospace;color:#a0b5c4;padding-top:12px}
</style><header><b>EARTH TO SPACE &nbsp; / &nbsp; ASSET LAB</b><strong id=title></strong><em id=lod></em></header>
<section>"""+''.join(f'<article><div>PREP 0{i+1}<span id=tris{i}></span></div><img id=view{i} width=720 height=480></article>' for i in range(2))+"""</section>
<footer>GLB &nbsp; / &nbsp; 720 × 480 px per view <label>Matched camera &nbsp; · &nbsp; 35° vertical FOV &nbsp; · &nbsp; Shared lighting</label></footer>
<script src="show.js"></script>""")
server=http.server.ThreadingHTTPServer(("127.0.0.1",0),functools.partial(http.server.SimpleHTTPRequestHandler,directory=str(temp)))
threading.Thread(target=server.serve_forever,daemon=True).start()
cameras={}
with sync_playwright() as driver, (review/"SILHOUETTE.csv").open("w") as f:
    browser=driver.chromium.launch(executable_path="/usr/bin/chromium",args=["--enable-unsafe-swiftshader","--use-angle=swiftshader"])
    p=browser.new_page(viewport={"width":1504,"height":684})
    p.goto(f"http://127.0.0.1:{server.server_port}/")
    w=csv.writer(f)
    w.writerow(["id","prep01_L0","prep02_L0","prep01_L2","prep02_L2","prep01_IoU","prep02_IoU"])
    for id,title in cases.items():
        family=next(a["model_family"] for path,a in sets["new"].items() if path.endswith("/"+id+".L0.glb"))
        stats=[]
        for lod in [0,2]:
            for side,root in [("old",old),("new",new)]:
                name=f"{id}.L{lod}.glb"
                path=next(k for k in sets[side] if k.endswith("/"+name))
                shutil.copy(root/path,temp/side/name)
                stats.append(sets[side][path]["triangles"])
        cameras[id]=p.evaluate("a=>window.prepare(...a)",[id,title,family])
        for lod in [0,2]:
            pair=p.evaluate("l=>window.capturePair(l)",lod)
            assert [v["triangles"] for v in pair]==stats[lod:lod+2], (id,pair,stats)
            p.screenshot(path=dest/f"{id}-L{lod}.png")
        w.writerow([id]+stats+["" if id.startswith("growth") else round(v["iou"],5) for v in pair])
        f.flush()
    p.set_viewport_size({"width":1440,"height":960})
    for id,kind,delta in [("coast","port",[-29,20,31]),("river","rail",[15,15,27]),("river","road",[-12,12,31]),("mountain","tunnel",[18,8,7]),("plain","rail",[9,63,14])]:
        scene=json.loads((new/f"city_samples/models/{id}.json").read_text())
        chain=next(r["chain"] for r in scene["network"] if r["kind"]==kind)
        wet=[point for point in chain if point["wet"]]
        target=chain[0] if kind in ["tunnel","port"] else (wet or chain)[len(wet or chain)//2]
        center=[target["x"],target["y"]+1,target["z"]]
        path=f"city_samples/models/{id}.L0.glb"
        shutil.copy(new/path,temp/"detail.glb")
        name=id+"-"+kind
        cameras[name]={"center":center,"delta":delta}
        count=p.evaluate("a=>window.detail(...a)",["detail.glb?"+name,center,delta])
        assert count==sets["new"][path]["triangles"]
        p.screenshot(path=review/"screens"/(name+".png"))
    browser.close()
(review/"CAMERAS.json").write_text(json.dumps(cameras,indent=2))
