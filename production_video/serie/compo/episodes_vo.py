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

 # Voix rapide : la suite est coupée aux silences et chaque morceau posé sur sa scène.
 'A3': dict(suite=3.6, pieces=[[0, 3.6], [2.2, 7.24], [5.0, 11.36], [8.9, 15.37], [14.95, 21.34]],
            starts=[0, 3.5, 7.3, 11.5, 15.5, 21.5], end=26.7,
            patch=lambda sc: (sc[1]['taps'][0].update(at=2.2), sc[1]['toast'].update(at=2.5),
                              sc[3].update(pops=[1.9, 2.2, 2.5, 2.9, 3.2]),
                              sc[4].update(chips=EP.chips_at(EP.OPS, 2.0, .6)))),
 'A4': dict(suite=4.2, pieces=[[0, 4.2], [9.85, 15.05], [12.75, 19.22]],
            starts=[0, 4.1, 11.4, 15.2, 19.4], end=24.6,
            patch=lambda sc: (sc[1]['chips'][0].update(at=2.1), sc[1]['chips'][1].update(at=3.2),
                              sc[1]['shots'][1].update(at=4.0, ringAt=4.3), sc[1]['ex'].update(at=4.0))),
 'A5': dict(suite=5.2, starts=[0, 5.1, 14.6, 19.9], end=26.3,
            patch=lambda sc: (sc[0]['lines'][0].update(at=.9), sc[0]['stamp'].update(at=3.45),
                              [c.update(at=a) for c, a in zip(sc[1]['cards'], [1.0, 3.3, 6.0])],
                              [c.update(at=a) for c, a in zip(sc[2]['items'], [2.3, 3.2, 4.1])])),
 'B2': dict(suite=3.2, starts=[0, 3.1, 10.3, 15.6, 22.1], end=27.3,
            patch=lambda sc: (sc[0]['lines'][0].update(at=.95),
                              [c.update(at=a) for c, a in zip(sc[1]['cards'], [1.8, 3.4, 4.6])],
                              sc[2]['box'].update(at=3.4),
                              [c.update(at=a) for c, a in zip(sc[3]['cards'], [.5, 2.7, 3.65])])),
 'B3': dict(suite=3.75, pieces=[[0, 3.75], [3.6, 8.15], [5.85, 12.0], [11.2, 17.55], [15.6, 22.2]],
            starts=[0, 3.6, 8.0, 11.9, 17.4, 22.1], end=27.3,
            patch=lambda sc: ([r.update(at=a) for r, a in zip(sc[1]['shots'][0]['rings'], [1.9, 2.4, 2.9, 3.6])],
                              [c.update(at=a) for c, a in zip(sc[1]['chips'], [1.9, 2.4, 2.9])], sc[1]['taps'][0].update(at=3.9),
                              [c.update(at=round(1.4 + .3 * i, 2)) for i, c in enumerate(sc[3]['chips'])],
                              sc[3]['shots'][0].update(ringAt=3.6), sc[3]['shots'][1].update(at=4.3, ringAt=4.5),
                              sc[3]['toast'].update(at=3.9, out=4.8))),
 'B4': dict(suite=3.5, starts=[0, 3.4, 7.3, 11.2, 15.8], end=22.0,
            patch=lambda sc: (sc[1].update(tapAt=3.0), sc[2]['lbl'].update(at=1.9), sc[2].update(rAt=3.2),
                              sc[3]['box'].update(at=3.5),
                              sc[4]['btn'].update(at=2.8), sc[4].update(tapAt=3.6, followAt=3.9))),
 'C1': dict(suite=4.0, starts=[0, 11.9, 18.8], end=23.8,
            patch=lambda sc: (sc[0].update(qAt=1.2, vAt=3.0),
                              [r.update(at=a) for r, a in zip(sc[0]['reasons'], [4.0, 7.2, 8.7])],
                              [c.update(at=a) for c, a in zip(sc[1]['cards'], [.9, 4.2])])),
 'B1': dict(suite=7.6, starts=[0, 7.5, 10.4, 18.5], end=23.5,
            patch=lambda sc: (sc[0]['lines'][0].update(at=1.05, out=3.25), sc[0]['lines'][1].update(at=3.35), sc[0]['stamp'].update(at=5.9),
                              sc[2].update(mAt=2.6), sc[2]['lbl'].update(at=4.9))),
 'C2': dict(suite=4.6, starts=[0, 12.1, 16.1], end=21.1,
            patch=lambda sc: (sc[0].update(qAt=1.15, vAt=3.85),
                              [r.update(at=a) for r, a in zip(sc[0]['reasons'], [4.6, 6.3, 9.0])],
                              sc[1]['pill'].update(at=1.8))),
 'C3': dict(suite=4.5, starts=[0, 13.6, 19.1], end=24.8,
            patch=lambda sc: (sc[0].update(qAt=.9, vAt=3.6),
                              [r.update(at=a) for r, a in zip(sc[0]['reasons'], [4.5, 6.8, 10.1])],
                              [c.update(at=a) for c, a in zip(sc[1]['cards'], [1.2, 3.2])],
                              sc[2]['btn'].update(at=2.75), sc[2].update(tapAt=3.6, followAt=3.9))),
}

def vo_filter(k):
    """Filtre ffmpeg qui pose l'accroche à 0 s et les morceaux de la suite (entrée 1)."""
    v = VO[k]; pieces = v.get('pieces') or [[0, v['suite']]]
    parts = ['[0]aresample=48000[h]']; labels = ['[h]']
    for i, (src, at) in enumerate(pieces):
        nxt = pieces[i + 1][0] if i + 1 < len(pieces) else None
        trim = f'atrim=start={src}' + (f':end={nxt}' if nxt else '')
        parts.append(f'[1]{trim},asetpts=PTS-STARTPTS,aresample=48000,adelay={int(at * 1000)}[p{i}]'); labels.append(f'[p{i}]')
    return ';'.join(parts + [''.join(labels) + f'amix=inputs={len(labels)}:normalize=0[o]'])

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
