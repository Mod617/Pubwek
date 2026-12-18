# Versions « voix off » : recale les scènes d'un épisode sur la voix (python3 episodes_vo.py A1).
import json, sys, contextlib, io
with contextlib.redirect_stdout(io.StringIO()):
    import episodes as EP

# Pour chaque épisode : début de la suite (s), début de chaque scène, et retouches internes.
VO = {
 'A1': dict(suite=8.4, starts=[0, 8.4, 12.2, 15.9], end=21.8,
            patch=lambda sc: (sc[0]['lines'][0].update(at=.8, out=2.7), sc[0]['lines'][1].update(at=2.8), sc[0]['stamp'].update(at=7.0))),
 'A2': dict(suite=3.3, starts=[0, 3.2, 9.5, 20.9, 23.4], end=27.8,
            patch=lambda sc: (sc[0]['lines'][0].update(at=.9),
                              [c.update(at=a) for c, a in zip(sc[1]['cards'], [1.4, 3.1, 4.4])],
                              [c.update(at=a) for c, a in zip(sc[2]['cards'], [1.5, 3.1, 4.6, 9.6])])),
}

def build(k):
    ep = json.loads(json.dumps(EP.E[k]))
    v = VO[k]; sc = ep['scenes']
    ends = v['starts'][1:] + [v['end']]
    for s, a, b in zip(sc, v['starts'], ends):
        s['t0'], s['t1'] = a, b
    v['patch'](sc)
    ep['cues'] = EP.cues(ep)
    json.dump(ep, open(f'ep_{k}_vo.json', 'w'), ensure_ascii=False, indent=1)
    print(k, 'suite à', v['suite'], 's, fin', v['end'])

for k in sys.argv[1:]:
    build(k)
