# python3 build_series.py episode.json sortie.html timeline.json
# Assemble un épisode de série : moteur + description de l'épisode.
import json, sys
P = json.load(open('parts.json'))
ep = json.load(open(sys.argv[1]))
eng = P["eng"].replace("const DUR=T.s9[1];", "const DUR=Math.max(...Object.values(T).map(v=>v[1]));")
wrap = P["wrap"].replace("id!=='s9'", "id!==LAST")
engine = open('series_engine.js').read()
render = open('series_render.js').read()
T = {f"s{i+1}": [s["t0"], s["t1"]] for i, s in enumerate(ep["scenes"])}
html = f'''<!doctype html>
<html lang="fr"><head><meta charset="utf-8">
<link rel="stylesheet" href="file:///home/user/Pubwek/static/css/fonts.css">
<style>{P["css"]}</style></head>
<body><div id="stage">
<div id="sub" style="position:absolute;left:50px;right:50px;top:1380px;text-align:center;z-index:50;display:none">
  <span id="subt" style="display:inline;background:rgba(5,11,20,.82);color:#fff;font:800 46px/1.36 'Plus Jakarta Sans';padding:8px 22px;border-radius:18px;-webkit-box-decoration-break:clone;box-decoration-break:clone"></span></div>
</div>
<script>window.EP={json.dumps(ep, ensure_ascii=False)};</script>
<script>
{eng}
const LAST=Object.keys(T).pop();
{engine}
// ---------- décor des téléphones ----------
{P["icons"]}
{render}
{wrap}
{P["step"]}
{P["mk"]}
{P["sub"]}
window.render=function(t){{SEEKS=[];for(const id in FN){{const lt=sceneWrap(id,t);if(lt!==null)FN[id](lt);}}SUB(t);TAG(t);return Promise.all(SEEKS).then(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));}};
window.DUR=DUR;
render(0);
</script></body></html>'''
open(sys.argv[2], 'w').write(html)
tl = {"T": T, "EXTRA": {"drop": ep.get("drop", ep["scenes"][1]["t0"] if len(ep["scenes"]) > 1 else 0),
                        "zero": ep.get("zero", (ep["scenes"][1]["t0"] if len(ep["scenes"]) > 1 else 1) - 0.35)},
      "SUBS": ep.get("subs", []), "CUES": ep.get("cues", [])}
json.dump(tl, open(sys.argv[3], 'w'), ensure_ascii=False)
print("ok", sys.argv[2], max(v[1] for v in T.values()))
