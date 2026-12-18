# Écrit les 12 épisodes de la série Pubwek (fichiers ep_*.json), avec leurs bruitages.
import json
GOLD, BLUE, VIOLET = '#FBBF24', '#38BDF8', '#A78BFA'
hl = lambda s: f'<span class="hl">{s}</span>'
bl = lambda s: f'<span class="bl">{s}</span>'
BIG = lambda s, sz=170: f"<div style=\"font:800 {sz}px/1 'Plus Jakarta Sans';letter-spacing:-5px\">{s}</div>"
SMALL = lambda s, sz=40: f"<div style=\"font:800 {sz}px 'Plus Jakarta Sans';margin-top:6px\">{s}</div>"
BAL = '<div id="{id}_bal" style="position:absolute;left:42px;top:486px;width:330px;height:60px;background:rgb(8,63,96);color:#fff;font:800 50px/60px \'Plus Jakarta Sans\';padding-left:6px;z-index:5">0 FCFA</div>'
OPS = [dict(html='MTN MoMo', bg='#FFCC00', color='#111', size=30), dict(html='Moov Money', bg='#0A5BB5', color='#fff', size=30),
       dict(html='Celtiis Cash', bg='#00A859', color='#fff', size=30), dict(html='Wave', bg='#1DC8F2', color='#0B1B2B', size=30)]
MSG = ("Bonjour,<br>Je vous contacte suite à votre publicité vue sur Pubwek.<br><br>Campagne&nbsp;: n°5<br>Produit / service&nbsp;: Pâtisserie Doux Matin"
       "<br><b>Partageur&nbsp;: Koffi229</b><br><br>Je suis intéressé(e), pouvez-vous me donner plus d'informations&nbsp;?")

def chips_at(chips, start, step=.2):
    return [dict(c, at=round(start + i * step, 2)) for i, c in enumerate(chips)]

def cta(t0, t1, next_html, kicker='ÉPISODE SUIVANT →', btn=None, follow="Abonne-toi pour ne pas rater la suite"):
    s = dict(type='cta', t0=t0, t1=t1, kicker=kicker, next=next_html, nextAt=.35, logoAt=1.3, urlAt=1.6, typeAt=1.8, follow=follow, followAt=3.0)
    if btn:
        s.update(btn=dict(html=btn, at=2.6), tapAt=3.5, followAt=3.8)
    return s

E = {}
# ======================= SÉRIE A : TON STATUT VAUT DE L'ARGENT (partageurs) =======================
SA = dict(series="Ton statut vaut de l'argent", total=5, color=GOLD)
E['A1'] = dict(SA, ep=1, scenes=[
  dict(type='punch', t0=0, t1=8.6, bg='feed', word='STOP', sign=True, wordAt=0, wordOut=1.0,
       lines=[dict(html=f"Tu publies des {bl('statuts')} tous les jours&nbsp;?", at=1.1, out=4.0),
              dict(html=f"Ton statut a été vu {hl('87 fois')} aujourd'hui…", at=4.1)],
       stamp=dict(html=BIG('0 F', 180) + SMALL('pour toi'), at=6.3)),
  dict(type='clip', t0=8.6, t1=13.6, clip='clip1.webm@3', title=f"Pourtant, des commerces {hl('paient')} pour être sur des statuts comme le tien.", titleSize=72,
       pill=dict(html='Ils paient chaque vrai clic', at=2.6, top=500)),
  dict(type='status', t0=13.6, t1=18.6, title=f"Avec Pubwek, {hl('chaque vrai clic te paie')}.", titleSize=70, pops=[1.2, 1.5, 1.8, 2.3, 2.6, 3.0], count=dict(at=1.0, top=440)),
  cta(18.6, 24.0, f"Combien tu peux gagner&nbsp;? {hl('Les vrais chiffres.')}")])
E['A2'] = dict(SA, ep=2, scenes=[
  dict(type='punch', t0=0, t1=4.2, bg='dark', word='COMBIEN&nbsp;?', wordSize=170, wordAt=0,
       lines=[dict(html=f"Combien tu gagnes {hl('vraiment')} avec Pubwek&nbsp;?", at=1.0)]),
  dict(type='cards', t0=4.2, t1=10.6, bg='dark', title="Par vrai clic de tes contacts&nbsp;:", titleSize=70, cards=[
       dict(icon='video', iconColor='#0F172A', html="Vidéo&nbsp;: 10&nbsp;F", sub="par clic", bg=GOLD, subColor='#0F172A', top=430, at=.7, slam=True, size=80),
       dict(icon='images', html="Images&nbsp;: 5&nbsp;F", sub="par image", top=730, at=1.8, slam=True, size=72),
       dict(icon='text', html="Texte&nbsp;: 5&nbsp;F", sub="par clic", top=1010, at=2.9, slam=True, size=72)]),
  dict(type='cards', t0=10.6, t1=17.8, bg='blue', title=f"Un exemple {hl('honnête')}&nbsp;:", titleSize=74, cards=[
       dict(icon='money', html="30 vrais clics × 10&nbsp;F", sub="sur une pub vidéo", top=420, at=.6),
       dict(icon='check', iconSize=110, html="= 300&nbsp;F", size=96, bg=GOLD, top=680, at=1.6, slam=True),
       dict(icon='clock', html="Retrait dès 500&nbsp;F", sub="MoMo, Moov, Celtiis ou Wave", top=930, at=2.8),
       dict(icon='shield', html="Un complément, pas un salaire", size=44, sub="Ça dépend de tes contacts et des pubs de ta zone", subSize=28, top=1180, at=4.0)]),
  dict(type='phone', t0=17.8, t1=21.8, title=f"Ton solde monte {hl('en direct')}", titleSize=74, top=560, ex=dict(at=.3),
       shots=[dict(img='c2_pd_top.png', ring=[28,212,362,428], ringAt=.6)], overlay=BAL, balance=dict(to=650, at=.7, d=1.6)),
  cta(21.8, 27.0, f"Comment ça marche&nbsp;? {hl('3 gestes, pas plus.')}")])
E['A3'] = dict(SA, ep=3, scenes=[
  dict(type='punch', t0=0, t1=3.6, bg='blue', word='3 GESTES', wordSize=170, wordAt=0,
       lines=[dict(html=f"Gagner avec ton statut&nbsp;? {hl('Voici comment.')}", at=1.0)]),
  dict(type='phone', t0=3.6, t1=8.4, badge='1', title="Choisis une pub<br>de ta zone", top=640,
       shots=[dict(img='dash_video.png', ring=[32,138,358,342], ringAt=.9)], taps=[dict(at=2.6, x=195, y=312)], toast=dict(text='Partage enregistré ✓', at=2.9, top=1400)),
  dict(type='phone', t0=8.4, t1=13.4, badge='2', title="Publie-la sur<br>ton statut", top=640,
       shots=[dict(img='instr_v1.png', rings=[dict(at=.7, box=[40,282,240,333]), dict(at=2.1, box=[40,618,350,696])])],
       taps=[dict(at=1.4, x=139, y=307), dict(at=2.8, x=195, y=657)], toast=dict(text='Légende copiée ✓', at=1.6, out=2.5, top=1400)),
  dict(type='status', t0=13.4, t1=17.6, badge='3', title="Tes contacts<br>cliquent", pops=[.9, 1.2, 1.5, 2.0, 2.3], count=dict(at=.7, top=440)),
  dict(type='phone', t0=17.6, t1=22.6, title=f"Tu encaisses {hl('dès 500&nbsp;F')}", titleSize=74, top=640, chips=chips_at(OPS, 1.6, .25), chipsTop=420,
       shots=[dict(img='c2_pd_top.png', ring=[28,212,362,428], ringAt=.5)], overlay=BAL, balance=dict(to=650, at=.5, d=1.3)),
  cta(22.6, 27.8, f"Le {hl('classement du mois')}&nbsp;: sois parmi les meilleurs.")])
E['A4'] = dict(SA, ep=4, scenes=[
  dict(type='punch', t0=0, t1=4.2, bg='gold', word='TOP 10', wordSize=210, wordAt=0,
       lines=[dict(html=f"Chaque mois, les meilleurs partageurs {hl('sont récompensés')}.", at=1.0)]),
  dict(type='phone', t0=4.2, t1=10.0, title=f"Une saison {hl('chaque mois')}", titleSize=74, bg='gold', top=640, ex=dict(at=2.6),
       chips=[dict(html='Par département', at=.8, size=30), dict(html='Récompenses chaque mois', at=1.1, bg=GOLD, size=30)], chipsTop=420, chipsJustify='center',
       shots=[dict(img='c2_cl_saison.png', ring=[40,205,350,315], z=1.2, ringAt=.9), dict(img='c2_cl_top.png', at=2.6, ring=[30,40,362,270], ringAt=2.9)]),
  dict(type='phone', t0=10.0, t1=14.8, title=f"Ta place, {hl('en direct')}", titleSize=74, top=600,
       shots=[dict(img='c3_rank.png', z=1.15, rings=[dict(at=.6, box=[45,176,345,256]), dict(at=1.8, box=[45,266,345,334])])],
       box=dict(kicker='OBJECTIF', kc='#0F172A', html='Encore 24 clics → Top 10', at=2.2, bg=GOLD, size=54, top=1290)),
  dict(type='phone', t0=14.8, t1=20.2, title=f"Pour participer&nbsp;: {hl('«&nbsp;Je&nbsp;participe&nbsp;»')}", titleSize=66, top=600,
       shots=[dict(img='c3_rank.png', ring=[45,346,195,392], z=1.1, ringAt=.3), dict(img='c3_join.png', at=1.3, ring=[32,308,358,353]),
              dict(img='c3_join2.png', at=2.1, ring=[32,600,358,637]), dict(img='c3_joined.png', at=3.0, ring=[45,126,345,175], z=1.1)],
       taps=[dict(at=.9, x=120, y=369), dict(at=1.6, x=195, y=330), dict(at=2.7, x=195, y=618)], toast=dict(text='Tu participes au classement ✓', at=3.2, top=1390)),
  cta(20.2, 25.4, f"Dernier épisode&nbsp;: {hl('le piège à éviter.')}")])
E['A5'] = dict(SA, ep=5, scenes=[
  dict(type='punch', t0=0, t1=5.4, bg='red', word='ATTENTION', wordSize=150, wordColor='#fff', wordAt=0, wordOut=1.0,
       lines=[dict(html=f"Quelqu'un te demande {hl('de l’argent')} pour «&nbsp;gagner&nbsp;» sur internet&nbsp;?", at=1.1)],
       stamp=dict(html=BIG('ARNAQUE', 74), at=3.4, d=420, top=1020)),
  dict(type='cards', t0=5.4, t1=12.8, bg='dark', title="Sur Pubwek&nbsp;:", titleSize=80, cards=[
       dict(icon='shield', html="On ne te demandera <span style=\"color:#DC2626\">jamais</span> d'argent", size=50, top=400, at=.6),
       dict(icon='check', html="Inscription gratuite, sans abonnement", size=50, top=700, at=2.0),
       dict(icon='cross', html="Faux clics = 0&nbsp;F", sub="Seuls les vrais clics comptent", top=1000, at=3.4)]),
  dict(type='clip', t0=12.8, t1=18.6, clip='clip3.webm@1.5', title=f"Un vrai complément, {hl('honnête')}.", titleSize=76,
       items=[dict(icon='phone', html='Ton crédit', top=560, at=1.2), dict(icon='pin', html='Ton transport', top=740, at=1.8), dict(icon='money', html='Un petit plus', top=920, at=2.4)]),
  cta(18.6, 25.0, f"Ton statut peut {hl('enfin te payer.')}", kicker='À TOI DE JOUER', btn="Je m'inscris gratuitement", follow="Inscription gratuite · pubwek.com")])
# ======================= SÉRIE B : COMMERÇANT, OÙ SONT TES CLIENTS ? (annonceurs) =======================
SB = dict(series="Commerçant, où sont tes clients&nbsp;?", total=4, color=BLUE)
E['B1'] = dict(SB, ep=1, scenes=[
  dict(type='punch', t0=0, t1=8.8, bg='dark', word='HÉ, COMMERÇANT&nbsp;!', wordSize=118, wordColor=BLUE, wordAt=0, wordOut=1.0,
       lines=[dict(html=f"Tu imprimes des flyers… {hl('ils finissent par terre')}.", at=1.1, out=4.2),
              dict(html=f"Tu paies des pubs… {bl('sans savoir')} ce qu'elles rapportent.", at=4.3)],
       stamp=dict(html=SMALL('Clients', 54) + BIG('?', 220), at=6.8)),
  dict(type='clip', t0=8.8, t1=13.6, clip='clip5.webm@4.6', title=f"Et si tu ne payais que {hl('les vrais clics')}&nbsp;?", titleSize=78),
  dict(type='chat', t0=13.6, t1=19.0, title=f"Ta pub sur les {bl('statuts WhatsApp')} de ta ville", titleSize=64, contact='+229 01 97 •• •• ••', msg=MSG, mAt=1.0,
       lbl=dict(html="Le client t'écrit directement", at=1.6, top=1380)),
  cta(19.0, 24.4, f"Combien ça coûte&nbsp;? {hl('Le vrai prix.')}")])
E['B2'] = dict(SB, ep=2, scenes=[
  dict(type='punch', t0=0, t1=4.2, bg='dark', word='COMBIEN&nbsp;?', wordSize=170, wordColor=BLUE, wordAt=0,
       lines=[dict(html=f"Ta pub sur Pubwek, {hl('ça coûte combien')}&nbsp;?", at=1.0)]),
  dict(type='cards', t0=4.2, t1=10.8, bg='dark', title="Tu paies par vrai clic&nbsp;:", titleSize=74, cards=[
       dict(icon='video', iconColor='#0F172A', html="Vidéo&nbsp;: 10&nbsp;F", sub="par clic", bg=GOLD, subColor='#0F172A', top=420, at=.7, slam=True, size=80),
       dict(icon='images', html="Images&nbsp;: 5&nbsp;F", sub="par image (25 max)", top=720, at=1.8, slam=True, size=72),
       dict(icon='text', html="Texte&nbsp;: 5&nbsp;F", sub="par clic · + frais de service", top=1000, at=2.9, slam=True, size=72)]),
  dict(type='phone', t0=10.8, t1=16.4, title=f"Le budget se calcule {hl('tout seul')}", titleSize=72, top=600, ex=dict(at=.3),
       shots=[dict(img='a_budget.png', rings=[dict(at=.6, box=[50,150,340,210]), dict(at=1.8, box=[50,318,340,377])])],
       box=dict(kicker='EXEMPLE · 450 CLICS VIDÉO', html='Budget : 4 995 F', at=2.4, top=1290)),
  dict(type='cards', t0=16.4, t1=22.6, bg='blue', title="Et surtout&nbsp;:", titleSize=80, cards=[
       dict(icon='cross', html="Faux clics jamais facturés", size=52, top=400, at=.5),
       dict(icon='check', html="Sans abonnement", size=52, top=660, at=1.5),
       dict(icon='shield', html="Pub refusée&nbsp;? Remboursement possible", size=48, top=920, at=2.5)]),
  cta(22.6, 27.8, f"Lancer ta pub&nbsp;: {hl('étape par étape.')}")])
E['B3'] = dict(SB, ep=3, scenes=[
  dict(type='punch', t0=0, t1=3.6, bg='blue', word='4 ÉTAPES', wordSize=170, wordColor=BLUE, wordAt=0,
       lines=[dict(html=f"Lancer ta pub sur Pubwek&nbsp;? {hl('Suis le guide.')}", at=1.0)]),
  dict(type='phone', t0=3.6, t1=8.6, badge='1', title="Choisis ton<br>format", top=640,
       shots=[dict(img='a_style1.png', rings=[dict(at=.6, box=[40,140,350,259]), dict(at=1.4, box=[40,259,350,378]), dict(at=2.2, box=[40,378,350,497]), dict(at=3.0, box=[40,140,350,259])])],
       chips=[dict(html='Vidéo', icon='video', at=.6, size=28), dict(html='Images', icon='images', at=1.4, size=28), dict(html='Texte', icon='text', at=2.2, size=28)], chipsTop=430, taps=[dict(at=3.4, x=195, y=200)]),
  dict(type='phone', t0=8.6, t1=12.8, badge='2', title="Choisis tes<br>communes", top=640,
       shots=[dict(img='a_zones.png', rings=[dict(at=.6, box=[40,265,350,303]), dict(at=1.6, box=[40,461,350,499])])], taps=[dict(at=1.0, x=100, y=284), dict(at=2.0, x=90, y=480)],
       chips=[dict(html='Littoral', icon='pin', at=1.1, size=30), dict(html='Atlantique', icon='pin', at=2.1, size=30)], chipsTop=430),
  dict(type='phone', t0=12.8, t1=17.6, badge='3', title="Paie, on vérifie<br>ta pub", top=680,
       chips=[dict(html='MTN MoMo', bg='#FFCC00', color='#111', at=.5, size=28), dict(html='Moov Money', bg='#0A5BB5', color='#fff', at=.65, size=28),
              dict(html='Celtiis Cash', bg='#00A859', color='#fff', at=.8, size=28), dict(html='Carte', at=.95, size=28)], chipsTop=430,
       shots=[dict(img='a_attente.png', ring=[258,132,352,166], ringAt=1.2), dict(img='a_diffusion.png', at=2.6, ring=[251,132,352,166], ringAt=2.8)],
       toast=dict(text='Campagne validée ✓', at=2.2, out=3.4, top=1420)),
  dict(type='phone', t0=17.6, t1=22.8, badge='4', title="Suis tes clics<br>en direct", top=640,
       shots=[dict(img='a_stats1.png', rings=[dict(at=.5, box=[28,234,362,417]), dict(at=1.5, box=[28,429,362,547])]), dict(img='a_stats2.png', at=2.6, ring=[28,156,362,378], ringAt=2.8)]),
  cta(22.8, 28.0, f"La preuve&nbsp;: {hl('le message que tu reçois.')}")])
E['B4'] = dict(SB, ep=4, scenes=[
  dict(type='punch', t0=0, t1=4.2, bg='dark', word='LA PREUVE', wordSize=170, wordColor=BLUE, wordAt=0,
       lines=[dict(html=f"Un client clique sur ta pub… {hl('et ensuite&nbsp;?')}", at=1.0)]),
  dict(type='status', t0=4.2, t1=8.6, title="Ta pub tourne sur le statut<br>d'un partageur de ta ville", titleSize=60, who='K', whoName='Koffi', tapAt=1.8),
  dict(type='chat', t0=8.6, t1=14.8, title=f"Il t'écrit {bl('sur ton WhatsApp')}", titleSize=72, contact='+229 01 97 •• •• ••', msg=MSG, mAt=.8,
       reply="Bonjour&nbsp;! Oui bien sûr, pour quelle date&nbsp;?", rAt=2.8, lbl=dict(html='Avec le nom du partageur', at=1.6, top=1380)),
  dict(type='phone', t0=14.8, t1=20.4, title=f"Tu sais {hl('qui t’a amené')} chaque client", titleSize=66, top=600,
       shots=[dict(img='a_stats2.png', rings=[dict(at=.6, box=[28,156,362,378]), dict(at=2.0, box=[240,302,350,336])])],
       box=dict(html='Faux clics : 0 F facturé', at=2.4, bg='#FEE2E2', size=52, top=1290)),
  cta(20.4, 26.8, f"Tes futurs clients sont {hl('déjà sur WhatsApp.')}", kicker='À TOI DE JOUER', btn='Lance ta campagne', follow="Inscription gratuite · pubwek.com")])
# ======================= SÉRIE C : VRAI OU FAUX ? (confiance) =======================
SC_ = dict(series="Vrai ou faux&nbsp;?", total=3, color=VIOLET)
E['C1'] = dict(SC_, ep=1, scenes=[
  dict(type='quiz', t0=0, t1=9.8, q="Pubwek, c'est encore une arnaque.", qAt=.5, verdict='FAUX', vAt=2.8, vTop=740, reasons=[
       dict(icon='check', html="Inscription gratuite&nbsp;: on ne te demande jamais d'argent", top=900, at=3.8),
       dict(icon='check', html="Ce sont les commerces qui paient", top=1080, at=5.2),
       dict(icon='shield', html="Chaque pub est vérifiée avant diffusion", top=1260, at=6.6)]),
  dict(type='cards', t0=9.8, t1=15.8, bg='dark', title=f"La preuve&nbsp;: {hl('on refuse')} les pubs douteuses", titleSize=64, cards=[
       dict(icon='cross', html="Trading, forex, crypto, «&nbsp;placements miracles&nbsp;»&nbsp;: refusés", size=44, sub="Pour protéger nos partageurs et leurs contacts", top=470, at=.7),
       dict(icon='check', html="Les faux clics ne sont jamais payés", size=48, top=820, at=2.2)]),
  cta(15.8, 21.6, "«&nbsp;Il faut beaucoup de contacts pour gagner.&nbsp;»", kicker='ÉPISODE 2 : VRAI OU FAUX ?')])
E['C2'] = dict(SC_, ep=2, scenes=[
  dict(type='quiz', t0=0, t1=10.0, q="Il faut des milliers de contacts pour gagner.", qAt=.5, verdict='FAUX', vAt=2.8, vTop=740, reasons=[
       dict(icon='check', html="Pas besoin d'une grosse audience", top=900, at=3.8),
       dict(icon='check', html="Tes proches cliquent plus volontiers que des inconnus", top=1080, at=5.2),
       dict(icon='check', html="Publier souvent&nbsp;: c'est ça qui fait la différence", top=1260, at=6.6)]),
  dict(type='clip', t0=10.0, t1=14.8, clip='clip2.webm@4', title=f"Ton carnet de contacts {hl('suffit')}.", titleSize=78,
       pill=dict(html='Plus tu publies, plus tu peux gagner', at=1.6, top=450, size=46)),
  cta(14.8, 20.6, "«&nbsp;On peut tricher avec les clics.&nbsp;»", kicker='ÉPISODE 3 : VRAI OU FAUX ?')])
E['C3'] = dict(SC_, ep=3, scenes=[
  dict(type='quiz', t0=0, t1=10.6, q="On peut tricher en cliquant soi-même.", qAt=.5, verdict='FAUX', vAt=2.8, vTop=740, reasons=[
       dict(icon='cross', html="Tes propres clics&nbsp;: 0&nbsp;F", top=900, at=3.8),
       dict(icon='cross', html="Le même contact qui clique 10 fois&nbsp;: payé une seule fois", top=1080, at=5.2),
       dict(icon='shield', html="Tricheur signalé&nbsp;: clics annulés, écarté de la campagne", top=1260, at=6.6)]),
  dict(type='cards', t0=10.6, t1=15.8, bg='dark', title="Résultat&nbsp;:", titleSize=80, cards=[
       dict(icon='check', html="Les commerces paient de vrais clics", size=50, top=420, at=.6),
       dict(icon='money', html="Les partageurs honnêtes sont payés", size=50, top=720, at=1.9)]),
  cta(15.8, 22.0, f"Pubwek&nbsp;: {hl('honnête')}, par principe.", kicker='À TOI DE JOUER', btn="Je m'inscris gratuitement", follow="Inscription gratuite · pubwek.com")])

# ---------------------------------------------------------------- bruitages automatiques
def cues(ep):
    C = []
    add = lambda k, t, g=.6, p=0: C.append([k, round(t, 3), g, p])
    for i, s in enumerate(ep['scenes']):
        T0 = s['t0']
        if i: add('whoosh', T0 - .05, .3)
        if s.get('badge') or s.get('title'): add('pop', T0 + (s.get('titleAt') or .15), .45)
        for c in s.get('chips', []): add('pop', T0 + c['at'], .4)
        ty = s['type']
        if ty == 'punch':
            add('impact', T0 + s.get('wordAt', 0), .9); add('clap', T0 + s.get('wordAt', 0), .7)
            if s.get('sign'): add('bonk', T0 + .05, .6)
            for l in s.get('lines', []): add('pop', T0 + l['at'], .4)
            if s.get('stamp'): add('bonk', T0 + s['stamp']['at'], .8); add('impact', T0 + s['stamp']['at'], .5)
            if s.get('pill'): add('success', T0 + s['pill']['at'], .5)
        if ty == 'clip':
            if s.get('pill'): add('success', T0 + s['pill']['at'], .5)
            for it in s.get('items', []): add('success', T0 + it['at'], .4)
        if ty == 'phone':
            for j, sh in enumerate(s['shots']):
                if j: add('whoosh', T0 + sh.get('at', 0), .22)
                for r in sh.get('rings', []): add('pop', T0 + r['at'], .25)
            for q in s.get('taps', []): add('click', T0 + q['at'], .9)
            if s.get('toast'): add('success', T0 + s['toast']['at'], .5)
            if s.get('box'): add('impact', T0 + s['box']['at'], .3); add('success', T0 + s['box']['at'], .5)
            if s.get('balance'):
                b = s['balance']
                for k in range(12): add('tick', T0 + b['at'] + k * b.get('d', 1.3) / 12, .3)
                add('success', T0 + b['at'] + b.get('d', 1.3), .55)
        if ty == 'cards':
            for c in s['cards']: add('impact', T0 + c['at'], .35); add('pop', T0 + c['at'], .55)
        if ty == 'quiz':
            add('pop', T0 + .1, .45); add('pop', T0 + s.get('qAt', .4), .5)
            add('impact', T0 + s['vAt'], .85); add('bonk', T0 + s['vAt'], .6)
            for r in s.get('reasons', []): add('success', T0 + r['at'], .45)
        if ty == 'chat':
            add('ding', T0 + s['mAt'], .6)
            if s.get('reply'): add('pop', T0 + s['rAt'], .45)
            if s.get('lbl'): add('pop', T0 + s['lbl']['at'], .4)
        if ty == 'status':
            for j, ta in enumerate(s.get('pops', [])): add('coin', T0 + ta, .5, (-1) ** j * .5)
            if s.get('count'): add('pop', T0 + s['count']['at'], .4)
            if s.get('tapAt') is not None: add('click', T0 + s['tapAt'], .9)
        if ty == 'cta':
            add('pop', T0 + .1, .45); add('whoosh', T0 + s.get('nextAt', .35), .25)
            add('impact', T0 + s.get('logoAt', 1.3), .4)
            for k in range(10): add('type', T0 + s.get('typeAt', 1.8) + k * .08, .6)
            if s.get('btn'): add('success', T0 + s['btn']['at'], .5)
            if s.get('tapAt'): add('click', T0 + s['tapAt'], .9); add('success', T0 + s['tapAt'] + .1, .5)
            if s.get('follow'): add('pop', T0 + s.get('followAt', 3.0), .35)
    return C

for k, ep in E.items():
    ep['cues'] = cues(ep)
    json.dump(ep, open(f'ep_{k}.json', 'w'), ensure_ascii=False, indent=1)
print(' '.join(f"{k}:{max(s['t1'] for s in e['scenes'])}s" for k, e in E.items()))
