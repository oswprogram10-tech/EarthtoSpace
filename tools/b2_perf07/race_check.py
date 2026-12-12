"""B2-PERF-07 tool check: N processes create the same synthetic case file at once in an empty directory
(B2-PERF-06 P06-OI-02). Every process must load a complete file and all must report the same content hash.
    python -I tools/b2_perf07/race_check.py ROOT EMPTY_DIR [N]"""
import hashlib, json, subprocess, sys
from pathlib import Path
root, cdir = sys.argv[1], Path(sys.argv[2]); n = int(sys.argv[3]) if len(sys.argv) > 3 else 6
cdir.mkdir(parents=True, exist_ok=False)
child = ("import sys,hashlib; A=list(sys.argv); sys.argv=['bench.py','--root',A[1]]; sys.path.insert(0, A[2]);"
         "import bench; from pathlib import Path;"
         "core,ai,w=bench.load_case('codex-500-1', Path(A[3]), 42);"
         "print(hashlib.sha256((Path(A[3])/'codex-500-1-v2.json').read_bytes()).hexdigest(), core.state.compute_state_hash())")
here = str(Path(__file__).resolve().parent)
ps = [subprocess.Popen([sys.executable, "-I", "-c", child, root, here, str(cdir)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
      for _ in range(n)]
res = [(p.wait(), *p.communicate()) for p in ps]
ok = all(rc == 0 for rc, _, _ in res) and len({o.strip() for _, o, _ in res}) == 1
leftover = sorted(x.name for x in cdir.iterdir())
print(json.dumps({"processes": n, "all_rc0": all(rc == 0 for rc, _, _ in res), "identical_results": len({o.strip() for _, o, _ in res}) == 1,
                  "files_left": leftover, "errors": [e[-300:] for rc, _, e in res if rc]}))
sys.exit(0 if ok and leftover == ["codex-500-1-v2.json"] else 1)
