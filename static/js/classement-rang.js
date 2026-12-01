/* Image de rang a publier en statut WhatsApp (1080 x 1920), dessinee dans le
   navigateur a partir des attributs data-* du canvas. */
(function () {
  var toile = document.getElementById('rangImage');
  var ouvrir = document.getElementById('ouvrirRang');
  if (!toile || !ouvrir || !toile.getContext) return;

  var d = toile.dataset;
  var ctx = toile.getContext('2d');
  var L = 1080, H = 1920, CX = L / 2;
  var TITRE = '"Plus Jakarta Sans", "Jakarta Secours", sans-serif';
  var TEXTE = 'Inter, "Inter Secours", sans-serif';
  var pret = null;

  function image(src) {
    return new Promise(function (ok) {
      var img = new Image();
      img.onload = function () { ok(img); };
      img.onerror = function () { ok(null); };
      img.src = src;
    });
  }

  function arrondi(x, y, l, h, r) {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + l, y, x + l, y + h, r);
    ctx.arcTo(x + l, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + l, y, r);
    ctx.closePath();
  }

  /* Texte centre, reduit jusqu'a tenir dans la largeur voulue. */
  function texte(contenu, y, graisse, taille, police, couleur, largeurMax) {
    ctx.textAlign = 'center';
    ctx.textBaseline = 'alphabetic';
    ctx.fillStyle = couleur;
    do {
      ctx.font = graisse + ' ' + taille + 'px ' + police;
      taille -= 2;
    } while (largeurMax && taille > 24 && ctx.measureText(contenu).width > largeurMax);
    ctx.fillText(contenu, CX, y);
  }

  function halo(x, y, rayon, couleur) {
    var g = ctx.createRadialGradient(x, y, 0, x, y, rayon);
    g.addColorStop(0, couleur);
    g.addColorStop(1, 'rgba(8,72,110,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, L, H);
  }

  function dessiner(embleme) {
    var fond = ctx.createLinearGradient(0, 0, 0, H);
    fond.addColorStop(0, '#0A5C8C');
    fond.addColorStop(.55, '#08486E');
    fond.addColorStop(1, '#090D16');
    ctx.fillStyle = fond;
    ctx.fillRect(0, 0, L, H);
    halo(CX, 860, 620, 'rgba(30,173,236,.38)');

    /* Signature de marque */
    ctx.fillStyle = '#ffffff';
    ctx.font = '800 54px ' + TITRE;
    var largeurNom = ctx.measureText('Pubwek').width;
    var largeurPastille = 40 + 72 + 18 + largeurNom + 48;
    arrondi(CX - largeurPastille / 2, 190, largeurPastille, 116, 58);
    ctx.fill();
    var x = CX - largeurPastille / 2 + 40;
    if (embleme) ctx.drawImage(embleme, x, 212, 72, 72);
    ctx.fillStyle = '#08486E';
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    ctx.fillText('Pubwek', x + 72 + 18, 250);

    texte('CLASSEMENT ' + d.mois.toUpperCase(), 440, '700', 40, TEXTE, '#B7EBF8', 900);

    /* Medaille */
    var cy = 860, r = 310;
    ctx.lineWidth = 3;
    ctx.strokeStyle = 'rgba(255,255,255,.14)';
    [r + 46, r + 96, r + 150].forEach(function (rayon) {
      ctx.beginPath(); ctx.arc(CX, cy, rayon, 0, Math.PI * 2); ctx.stroke();
    });
    var or = ctx.createLinearGradient(0, cy - r, 0, cy + r);
    or.addColorStop(0, '#FCD34D');
    or.addColorStop(1, '#D97706');
    ctx.fillStyle = or;
    ctx.shadowColor = 'rgba(0,0,0,.45)'; ctx.shadowBlur = 70; ctx.shadowOffsetY = 34;
    ctx.beginPath(); ctx.arc(CX, cy, r, 0, Math.PI * 2); ctx.fill();
    ctx.shadowColor = 'transparent'; ctx.shadowBlur = 0; ctx.shadowOffsetY = 0;
    ctx.fillStyle = '#FFFBEB';
    ctx.beginPath(); ctx.arc(CX, cy, r - 24, 0, Math.PI * 2); ctx.fill();

    /* Rang et son ordinal, centres ensemble */
    var taille = d.rang.length > 2 ? 230 : 320;
    ctx.textBaseline = 'alphabetic';
    ctx.textAlign = 'left';
    ctx.font = '800 ' + taille + 'px ' + TITRE;
    var l1 = ctx.measureText(d.rang).width;
    ctx.font = '800 ' + taille * .34 + 'px ' + TITRE;
    var l2 = ctx.measureText(d.ordinal).width;
    var depart = CX - (l1 + l2 + 8) / 2;
    ctx.fillStyle = '#904D00';
    ctx.font = '800 ' + taille + 'px ' + TITRE;
    ctx.fillText(d.rang, depart, cy + taille * .36);
    ctx.font = '800 ' + taille * .34 + 'px ' + TITRE;
    ctx.fillText(d.ordinal, depart + l1 + 8, cy - taille * .08);

    texte(d.nom, 1372, '800', 92, TITRE, '#ffffff', 920);
    texte(d.lieu, 1454, '600', 54, TEXTE, '#B7EBF8', 920);

    /* Appel a l'action */
    ctx.fillStyle = '#D97706';
    arrondi(CX - 330, 1570, 660, 124, 62);
    ctx.fill();
    texte('Rejoignez-moi sur pubwek.com', 1649, '700', 40, TITRE, '#ffffff', 600);
    texte('Partageurs WhatsApp du Bénin · situation au ' + d.date, 1770, '500', 32, TEXTE, 'rgba(255,255,255,.66)', 940);
  }

  function preparer() {
    if (pret) return pret;
    var polices = document.fonts && document.fonts.load ? Promise.all([
      document.fonts.load('800 92px "Plus Jakarta Sans"'), document.fonts.load('700 40px "Plus Jakarta Sans"'),
      document.fonts.load('500 32px Inter'), document.fonts.load('600 54px Inter'), document.fonts.load('700 40px Inter')
    ]).catch(function () {}) : Promise.resolve();
    pret = Promise.all([image(d.embleme), polices]).then(function (r) {
      dessiner(r[0]);
      return new Promise(function (ok) { toile.toBlob(ok, 'image/png'); });
    }).then(function (blob) {
      var fichier = blob && window.File ? new File([blob], 'mon-rang-pubwek.png', { type: 'image/png' }) : null;
      if (fichier && navigator.canShare && navigator.canShare({ files: [fichier] })) {
        document.getElementById('rangPartager').classList.remove('hidden');
        document.getElementById('rangAide').classList.remove('hidden');
      }
      return { blob: blob, fichier: fichier };
    });
    return pret;
  }

  ouvrir.addEventListener('click', preparer);

  document.getElementById('rangPartager').addEventListener('click', function () {
    preparer().then(function (p) {
      return navigator.share({ files: [p.fichier], text: 'Rejoignez-moi sur Pubwek : ' + d.lien });
    }).catch(function () {});
  });

  document.getElementById('rangTelecharger').addEventListener('click', function () {
    preparer().then(function (p) {
      if (!p.blob) return;
      var lien = document.createElement('a');
      lien.href = URL.createObjectURL(p.blob);
      lien.download = 'mon-rang-pubwek.png';
      document.body.appendChild(lien);
      lien.click();
      lien.remove();
      setTimeout(function () { URL.revokeObjectURL(lien.href); }, 4000);
    });
  });
})();
