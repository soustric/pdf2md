[English version](details.md)

# pdf2md en détail

[`README.fr.md`](../README.fr.md) dit ce que fait pdf2md et comment le lancer. Cette page donne
chacune des règles qu'il applique, avec ses limites, ce qui a été mesuré des services distants,
et ce que contient le compte rendu.

## Ce que la lecture directe répare

- `<!-- p. 78 -->` repère chaque page du PDF, pour retrouver l'original. Quand une phrase
  court d'une page à la suivante, le repère termine la ligne qu'il coupe, pour que le
  paragraphe reste entier.
- Certaines polices ne disent pas dans le PDF quels caractères elles dessinent, ou le disent
  mal : celles du logiciel de composition 3B2 ne font que numéroter leurs signes (un livre entier
  se lisait « ���� »), et les symboles de WordPerfect se lisent comme la touche qui les porte
  (« ≥ 0.5 » donnait « $ 0.5 »). Leurs caractères sont rendus d'après une table de signes, chacun
  contrôlé sur une page de deux livres ; un signe absent de la table s'écrit « � », il n'est jamais
  deviné. Le PDF n'est pas modifié, ni l'image de ses pages.
- Un PDF qu'Acrobat produit à partir de Word peut donner chaque lettre mathématique deux fois, et une
  lettre placée dans un mot comme la première de ce mot : « 𝑣𝑏𝑙 » se lisait « vvbbbb ». Chaque lettre est
  lue une seule fois. Quand une lettre est donnée pour deux signes d'une police, celui qui rompt l'ordre
  de la police, qui est celui de l'alphabet, est lu comme la lettre de sa place, et le compte rendu
  nomme les lettres lues ainsi. Quand trop peu de lettres montrent cet ordre, ce que donne le PDF est
  gardé : « vbb » resterait, sans avertissement.
- Word peut aussi donner les signes d'une formule comme des espaces : « 0.015 » et « 0.012 » se lisaient
  tous deux « 0.01 ». Un tel signe est lu dans la table que la police contient elle-même, quand elle
  s'accorde avec le PDF sur les autres signes. Une lettre que la police ne nomme pas est lue par sa place,
  comme ci-dessus. Ce que ni l'une ni l'autre ne donne est perdu, sans avertissement.
- La police des articles d'Elsevier donne la barre d'une racine comme les accents d'une lettre (« √b̅̅̅ »).
  Elle est lue comme cette barre, et ne reste pas dans le texte.
- Un paragraphe que la mise en page a coupé en deux au sein d'une page, là où une ligne porte
  des signes plus hauts comme les flèches des vecteurs, est recollé quand sa première partie
  s'arrête sans finir sa phrase et que la seconde continue par une minuscule, juste en dessous.
- Les mots qu'une justification serrée a collés (« asimultaneouspair » : un PDF produit par
  TeX n'écrit pas d'espace, il décale seulement le mot suivant) sont séparés là où le PDF
  laisse un écart entre eux.
- Le texte qui suit un indice placé plus bas en début de ligne (« D » puis « AB ») est marqué
  en exposant par MuPDF, et la lecture directe en colle les mots
  (« <sup>becausethesetwovectorshavedifferentdirections</sup> »). Composé aussi grand que le
  texte de la page et sur la ligne de base de sa ligne, il redevient du texte, avec les espaces
  du PDF. Un vrai exposant est plus petit, et le reste.
- Une formule composée dans un paragraphe en police mathématique (STIX, celles de TeX,
  MathTime…) est écrite en LaTeX entre dollars, reconstruite d'après les caractères et les
  traits du PDF : indices et exposants, accents (la flèche d'un vecteur, une barre, un point),
  fractions et racines, lettres grecques et styles des alphabets mathématiques, comme
  `$\vec{\mathbf{D}}_{AB}$` ou `$\bar{v}=\frac{\Delta x}{\Delta t}$`. Une racine contient tout ce que
  sa barre couvre, fractions comprises, et une fraction les racines placées au-dessus ou au-dessous
  de son trait (`$\sqrt{\frac{F_{T}}{\mu}}$`, `$\frac{1}{\sqrt{3}}$`). Une lettre dans l'italique
  du texte qui porte un indice en est une aussi, dans un paragraphe qui contient une police
  mathématique (`$\frac{1}{2}m_{1}v_{1}^{2}$`). L'indice ou l'exposant d'un autre, plus petit
  encore et hors de la ligne du premier, s'accroche à lui (`$e_{V_{0}}$`, `$x^{p^{n}}$`) :
  l'exposant d'un exposant, qui se tient à mi-chemin de la ligne du dessus, reste sur sa
  ligne. Une lettre garde son indice et son exposant quand ils sont l'un au-dessus de l'autre
  (`$S_{ij}^{n+1}$`), et l'indice que Word glisse sous une lettre penchée (`$\sigma_{y}$`).
  Un indice ou un exposant continue après son propre indice (`$e^{-c|v_{r}|}$`). Un accent est celui
  de ce que la page en couvre, une lettre ou plusieurs (`$\widehat{\mathbf{x}'}$`), où que le texte du
  PDF le place : TeX écrit la flèche de `$\vec{n}$` avant la lettre, Word le point de
  `$\dot{\varepsilon}_{0}$` après l'indice, et une barre large est une suite de morceaux qui vient après
  tout ce qu'elle couvre. Là où aucune formule ne peut être écrite, chaque accent suit sa lettre :
  « T̅gas ». Le trait que TeX tire à travers le « = » de « ≠ » lui revient, dans un tableau aussi. La
  barre d'une lettre est souvent un trait qu'aucun caractère ne donne : elle est lue avec ce qu'elle
  couvre (`$\bar{\varepsilon}_{p}$`, `$\overline{\sigma_{h}}$`), et les lettres qui l'entourent la distinguent du
  trait d'une fraction. Dans un titre ou un tableau, où la lecture directe barre la lettre (« ~~σ~~ »), elle
  est écrite au-dessus : « σ̄ ». La barre dessinée sous un vecteur est lue aussi, avec ce qu'elle couvre
  (`$\underline{V}_{i}$`, `$\underline{f_{i}}_{0}$`) : un dénominateur pend au trait d'une fraction, et rien à une
  barre. Comme un texte peut aussi être souligné, cela vaut pour des lettres en police mathématique, ou pour
  une lettre en italique ou en gras, ou le vecteur nul « 0 », seuls sur leur barre. Une fraction penchée,
  « 1⁄2 », va d'un bloc avec son indice ou son exposant (`$\varepsilon^{n+1/2}$`). Un nombre ou une lettre
  grecque seuls restent du texte, un signe dollar du texte est échappé (`\$5`), et une formule qui
  laisserait dans le texte un de ses caractères, dont une fraction en a perdu un au profit d'une autre
  formule, ou dont une barre ne couvre qu'une partie d'un indice, reste du texte, telle que le PDF la donne.
- Une formule est délimitée de façon qu'un lecteur Markdown la prenne pour une formule. Du
  LaTeX valide entre deux dollars ne suffit pas à Obsidian, et chacun de ces cas a été
  contrôlé sur son rendu : une formule qui ferme un crochet ouvert par le texte
  (« [time]⁻¹ » lu `[time $]^{-1}$`) rend le crochet au texte, `[time]$^{-1}$` ; une formule
  en ligne écrit son étoile `\ast`, le même signe, car une étoile du texte s'apparierait avec
  elle comme les deux marques d'un italique ; un tiret bas à l'intérieur d'un mot
  (« INITIAL_STRESS ») s'apparie de même avec celui d'un indice : dans un paragraphe, ou une
  case de tableau, qui porte une formule à indice, les tirets bas à l'intérieur des mots du
  texte sont échappés (`INITIAL\_STRESS`). Partout ailleurs ils restent nus : une recherche
  lit le fichier, pas ce qu'il affiche, et « MAT_024 » se retrouve tel qu'on le tape — mais
  pas dans ces paragraphes-là. Une formule qu'un modèle écrit avec une espace à l'intérieur
  de ses dollars (`$ \alpha_{11} $`) perd cette espace, quand ce qui se trouve entre eux est
  une formule et non des mots. Le code, les formules hors ligne et le texte des images sont
  laissés tels quels.
- Un trait bas que LaTeX dessine comme un filet et non comme un caractère, et que la lecture
  directe prend pour un barré (« linear ~~e~~ lastic »), est rétabli : « linear_elastic ».
- Le tiret entre deux nombres qu'un saut de ligne sépare (« pp. 451- » puis « 465 ») n'est pas
  la césure d'un mot : la lecture directe le supprime (« 451465 »), il est remis. Quand la page
  imprime aussi ailleurs le nombre collé en entier, rien ne dit lequel est lequel : le texte
  reste tel qu'il a été lu, et le compte rendu signale les deux nombres comme manquants.
- Le titre d'un signet est écrit de façon à s'afficher lettre pour lettre :
  « *KEY_010/*KEY_NAME » garde ses astérisques, dans son titre et dans le sommaire, au lieu de
  passer en italique.
- Un titre composé en tête de son paragraphe (« 4.1.7 OBSOLETE ALLOYS – Table 4.1.7
  includes… ») reçoit son signet juste avant ce paragraphe, qui reste entier.
- Les en-têtes et pieds de page courants conservent les règles éprouvées : récurrence exacte sur
  au moins trois pages, nombre suivant la page du PDF avec le même décalage sur au moins trois
  pages, numéros de page et nom de la section en cours. Les folios explicites non linéaires en
  marge sont aussi reconnus. Les lignes numérotées retirées par la règle de décalage sont signalées
  pour relecture, sans liste de mots interdits. Chaque occurrence est consignée dans `report.json`
  avec `--review` ; les résumés Markdown sont groupés par raison, sans note par page.
- Les listings de code (le texte en police à chasse fixe) restent dans des blocs de code,
  ligne à ligne, même là où la mise en page a pris certaines de leurs lignes pour des
  éléments de liste, un listing aux colonnes alignées pour un tableau, ou un listing court
  pour une image. Une boîte entièrement en police à chasse fixe est du code, ses lignes
  rendues entières et ses espaces gardés ; les points qui tiennent lieu de lignes omises
  peuvent être dans une autre police. Une image n'est du code que si rien n'y est dessiné
  hormis des traits droits : une courbe parmi des étiquettes à chasse fixe reste une figure.
  Une ligne de listing que la mise en page a prise pour un titre est du code là où elle
  touche un bloc de code ; ailleurs, un titre en police à chasse fixe reste un titre.
  Un listing qui porte une formule dans une autre police est laissé tel que la mise en page
  l'a donné.
- Dans un tableau, les mots que la lecture directe colle (« seeRemark »), coupe à une colonne
  (« |Card 2.T|his card is r|equired.| ») ou laisse coupés en fin de ligne d'une cellule sont
  réparés d'après les mots que le PDF y donne. Une ligne dont les cellules tiennent sur
  plusieurs lignes est refaite d'après les lignes du PDF qui la composent : une phrase dans une
  cellule, une ligne de valeurs dans ses colonnes. Une valeur centrée sur deux colonnes et
  coupée à leur frontière (« |6|.5| ») est recollée dans la première.

## Le recours aux modèles

- **Les formules** sont découpées et lues une à une. Si l'une d'elles reste illisible, c'est
  la page entière qui est confiée au modèle. Une lecture à laquelle manquent des mots, des
  chiffres ou des symboles (lettres grecques, primes, points, barres sur ou sous une lettre, même
  dessinées comme des traits, dérivées partielles, signes) que le PDF
  imprime dans la zone de la formule (un terme ou une ligne perdus, une lettre mal lue, un
  tableau pris pour une formule), ou dont une racine ne s'arrête pas là où le PDF arrête sa
  barre et ne peut pas être corrigée, est refaite à 150 dpi, puis à 400 dpi, et la lecture à
  laquelle il manque le moins est gardée ; si quelque chose manque encore, elle est signalée
  pour relecture, dans le compte rendu et par un commentaire `<!-- pdf2md: … -->` placé juste
  avant la formule, qui dit combien des chiffres imprimés manquent, et ce qu'une racine laisse
  dehors ou prend en trop. La barre d'une racine dit ce qu'elle couvre : chaque lettre et chaque
  chiffre est compté avec le nombre de barres qui le couvrent dans le PDF, et de racines qui
  l'entourent dans la lecture ; celui qui a changé de côté a été déplacé (« √(a/b) c » pour
  « √(a/b c) »). Un signe qui a changé de côté est vu aussi. Une racine qui s'arrête trop tôt, ou du
  mauvais côté d'une parenthèse, est corrigée sans le modèle : elle est arrêtée là où elle contient
  exactement les lettres, les chiffres et les signes que sa barre couvre, et le compte rendu dit ce
  qui a été déplacé. Quand cet endroit n'existe pas (une lettre mal lue, une barre non reconnue),
  quand deux conviendraient, ou quand la racine contient plus que sa barre ne couvre, elle est
  laissée telle qu'elle a été lue. Ce que le PDF imprime à côté
  d'une formule, dans la même zone, reste celui du PDF : une étiquette (« where »,
  « EQ.0.0: ») omise par le modèle est remise, et une phrase qu'il a écrite dans la formule
  en lettres collées est rendue avec les mots du PDF. Une ligne de texte que la page donne
  déjà n'est ni cherchée dans la lecture, ni répétée dedans ; entre deux formules que la mise
  en page a réunies, elle revient entre elles. Une ligne de texte que la mise en page a prise
  pour une formule (« EQ.2.0: Linear hardening ») reste celle du PDF, sans modèle. Une lecture qui perd encore une phrase fait lire la page entière.
- **Les tableaux à formules** sont relus par le modèle des formules : une lettre grecque
  voisine d'un opérateur ou composée en italique compte, pas celle qui nomme une grandeur
  (ω pour une masse volumique dans un tableau de valeurs). Sa lecture ne remplace
  le tableau du PDF que si elle en garde la forme, tous les nombres, au moins 90 % des mots
  et un alignement démontrable des lignes et colonnes. Une permutation prouvée, une alternative
  spatiale ambiguë et un contenu de cellule ou une notation incompatibles empêchent la lecture
  entière de remplacer le PDF, avec des notes distinctes. Seuls les deux refus spatiaux invalident
  toutes les lignes de repli ; les cellules incompatibles sont refusées individuellement. À défaut,
  ses lignes à formules remplacent celles du PDF une à une, chacune repérée par une clé normalisée
  unique de première cellule, ou de seconde cellule si la première est vide dans les deux lectures.
  Elle doit avoir autant de cellules et garder les mots de sa ligne. Une ligne cache qui fusionne
  une ligne native et sa continuation à première cellule vide remplace les deux seulement si leurs
  cellules combinées passent les mêmes contrôles ; sinon les contrôles ordinaires ligne par ligne
  s'appliquent, sans dupliquer la continuation aplatie. La prose ajoutée, les commandes inconnues
  et les changements d'opérateurs reconnus sont refusés. Les apostrophes de prose appariées, les
  signes de relation pleine chasse, les césures de fin de ligne démontrées et les écritures reconnues
  `\circ`, `\dots`, `\ln` et `\sin` sont comparées par leur
  sens, sans masquer une prime ailleurs dans la cellule. Un tiret demi-cadratin en exposant natif
  compte comme une barre et n'est canonisé que si l'autre lecture porte le `\bar`/`\overline`
  correspondant ; les exposants `-` et `−` ne sont pas réparés. Une cellule lue avec les caractères
  du PDF mais sans ses indices et ses exposants (« 3.0×104 » pour « 3.0 × 10⁴ ») reçoit ceux du PDF.
  Un en-tête majuscule tronqué n'est complété
  que dans la ligne d'en-tête, avec un suffixe exact, un préfixe de une ou deux majuscules et des
  mots du PDF qui contiennent le mot complété mais pas le fragment tronqué ; sans ce témoin du
  compteur PDF, la complétion reste refusée. Ce contrôle ne prouve pas toute la sémantique LaTeX
  et ne corrige pas globalement l'orthographe : les compteurs de symboles n'établissent pas l'ordre
  des opérateurs, et les structures de fractions ou de mise en page hors des contrôles reconnus
  restent une limite de relecture, pas une garantie de fidélité.
- **Les racines d'un tableau, et d'une page lue entière,** sont contrôlées aussi, d'après les
  barres du tableau ou de la page. Chaque racine reçoit une barre qui couvre ce qu'elle contient, et
  chaque barre n'est donnée qu'une fois. Une racine restée sans barre est arrêtée là où elle
  contient exactement ce que couvre une barre restée sans racine, si cette barre ne peut revenir à
  aucune autre, et le compte rendu dit ce qui a été déplacé. Sinon elle est signalée, dans le compte
  rendu et par un commentaire placé avant son paragraphe ou son tableau, quand les lettres que
  couvre une telle barre suivent la racine dans la lecture, ou quand le PDF imprime juste après la
  barre des lettres que la racine contient (« √(3F) » pour « √3 F »). Une racine sans barre pour une
  autre raison (une barre non reconnue, une lettre mal lue) n'est pas signalée.
- **Un exposant ou un indice refermé avant sa barre de fraction,** `x^{n+1}/2` pour `x^{n+1/2}`, est cherché
  dans toute formule lue par un modèle, seule, dans un tableau ou sur une page lue entière. Le PDF distingue les
  deux : les signes d'un exposant sont d'une même taille, hors de la ligne du signe qui les porte. L'exposant est
  refermé là où le PDF l'arrête quand le PDF en imprime plus que la lecture n'en contient, avec exactement ces
  signes avant et après la barre, et aucune de ces barres sur la ligne ; le compte rendu dit lequel. Il est
  signalé à la place, et une formule lue seule est relue, quand le PDF imprime les deux, quand une somme est
  au-dessus ou au-dessous d'une barre penchée (« k−1⁄k » : elle ne dit pas que « k−1 » entier est divisé), ou
  quand un indice, un exposant ou une prime vient ensuite.
- **Une somme que divise une barre penchée,** « k−1⁄k » dans un exposant ou un indice, est mise entre parenthèses
  quand un modèle les omet, `x^{(k-1)/k}` pour `x^{k-1/k}` : la pente dit ce qui est divisé, tout ce qui se tient
  au-dessus de la ligne de la barre, et par quoi. Le compte rendu dit de quelle somme il s'agit. L'exposant doit
  contenir exactement les signes que le PDF imprime. Il est signalé à la place, et une formule lue seule est relue,
  quand le PDF imprime ces signes des deux façons, ou quand une prime suit la somme placée sous la barre.
- **Une formule que MathJax refuse,** et dont Obsidian montre alors le code LaTeX, est cherchée dans tout ce que lit
  un modèle, scans compris. Un terme à deux exposants ou à deux indices garde les deux, `{x^{a}}^{b}` pour
  `x^{a}^{b}`, et le compte rendu le dit. Un `\left(` ou un `\right)` sans son pendant devient une parenthèse
  simple, sans avertissement quand la formule en ouvre autant qu'elle en ferme. Une formule à laquelle il manque de
  quoi être entière, une parenthèse, une accolade, la fin d'un tableau, est relue si elle est lue seule ; si aucune
  lecture n'est entière, elle est refermée de façon à s'afficher, et signalée. Une commande que MathJax ne connaît
  pas n'est pas cherchée.
- **Les tableaux que la mise en page a réunis** sont séparés d'après les filets de la page,
  sans modèle.
- **Un tableau dessiné avec des filets** que la lecture directe n'écrit pas case pour case est
  réécrit comme ses filets le découpent : une rangée est ce que les filets ferment, quelles
  que soient ses lignes de texte (« ALIAS or » au-dessus de « RE » est une seule case d'une
  carte de mots-clés), et une carte d'une rangée est un tableau d'une rangée, champs vides
  compris. Seul le découpage change : chaque ligne d'une case reste celle que la lecture
  directe a écrite, avec son gras et ses indices, et un tableau dont elle n'a pas écrit une
  ligne (une formule mise en LaTeX, des mots collés, un signe mis à part) est laissé tel que lu. Là où les lignes
  de plusieurs cases d'une rangée tombent sur les mêmes lignes, dans une grille qui ne trace
  aucune rangée ou sur quatre lignes et plus qui tiennent l'essentiel du tableau, chaque ligne
  reste une rangée : un tableau de valeurs qui n'a de filets que sur ses côtés se lit comme
  avant. Une grille où des mots s'écartent dans une case comme le font des colonnes n'est pas
  le tableau, et rien n'en est tiré.
- **Les tableaux que la mise en page a pris pour une image ou un paragraphe, ou fusionnés avec
  ce qui les sépare** : là où des filets dessinent des cases fermées dans une telle zone, elle
  est écrite partie par partie, de haut en bas : chaque tableau d'après ses filets, une liste
  de noms face à leurs descriptions en deux colonnes, une phrase entre deux tableaux (« Card 2.
  The flag of the first card calls for this one. ») en paragraphe. Les mots viennent du PDF,
  donc la réécriture n'est gardée que si elle n'en perd pas plus que la lecture directe une
  fois son tableau réparé, et aucun nombre — pour une image, dont le contrôle ne compte pas le
  texte autrement, pas un seul mot — et les mots de la zone sont alors comptés comme ceux de
  n'importe quel tableau. Des rangées distantes de moins de 8 points sont un seul tableau : un
  en-tête séparé de ses rangées par un double filet reste avec elles. Quand
  la mise en page encadre aussi la phrase seule, ses mots sont ceux de cette boîte : le
  paragraphe que la lecture a écrit après le tableau revient entre les deux tableaux. Restent
  tels quels : une figure (elle a une courbe ou un trait oblique), une image dont les cases
  portent des formules (l'image les montre telles qu'elles sont composées), une zone que la
  lecture a écrite avec du gras, des indices, un lien ou une formule (les filets ne les
  rendraient pas), une zone où un mot se trouve à côté d'un tableau, dans aucune de ses cases,
  ou qui porte plus de trois lignes de texte qui ne sont pas une liste. Le compte rendu les
  compte toujours.
- **Une liste de noms face à leurs descriptions**, composée en texte courant, est écrite en
  tableau à deux colonnes : une rangée par nom, les paragraphes de sa description — ses
  options — un par ligne (`<br>`). Elle est reconnue à son dessin, pas à ses mots : deux
  en-têtes sur une ligne (« VARIABLE », « DESCRIPTION »), un filet sous le second seulement,
  puis des lignes qui tiennent dans les deux colonnes, chaque nom seul à gauche du début du
  filet. Elle s'arrête à la première ligne qui n'y tient pas (un paragraphe sur toute la
  largeur, un mot seul qui ne termine aucun nom), et à la première que la mise en page range
  dans un tableau ou une image, ou dans un titre qui ne tient pas dans les deux colonnes (la
  mise en page prend parfois un nom pour un titre) ; une boîte de la mise en page est prise entière ou
  la liste s'arrête avant elle. Chaque case est écrite comme l'est un paragraphe, à partir
  des mêmes caractères, donc ses formules sont en LaTeX (la taille du texte, qui distingue un
  indice d'une lettre, est lue dans toute la colonne : une case peut n'être qu'une formule) ;
  une barre s'écrit `\vert` dans une formule et `\|` dans le texte, une barre nue fermerait
  la case. Limites : un nom suffit, mais sans
  aucun nom, pas de tableau (la fin d'une description seule en haut de page reste telle
  que lue) ; rien n'est reporté d'une page à la suivante, et une description coupée par le
  saut de page ouvre le tableau suivant avec un nom vide ; une liste que la mise en page a
  prise pour un tableau est laissée aux règles des tableaux ; le tableau n'est gardé que s'il
  ne perd aucun mot que les boîtes donnaient.
- **Les tableaux dessinés que la conversion ne rend pas tels qu'ils sont dessinés** sont comptés
  dans le compte rendu, par page, et leurs pages signalées pour relecture : une image ou un bloc
  de texte qui contient une grille de filets dont les cases portent des mots du PDF, et un
  tableau qui n'écrit pas autant de cases que sa grille en ferme. Aucun mot ne manque sur une
  telle page, le contrôle des mots n'y voit donc rien. Une figure a des filets elle aussi, ses
  axes et son cadre : elle a également des courbes ou des traits obliques, et n'est pas comptée.
  Une grille demande trois filets verticaux : un tableau qui n'a que des filets horizontaux
  n'est pas mesuré, pas plus qu'une liste sur deux colonnes sans filets. Une page qu'un modèle a
  lue en entier n'est pas comptée : le modèle a écrit ses tableaux lui-même.
- **Ce qu'un lecteur Markdown ne montrerait pas** est rétabli dans le texte final de chaque page,
  qu'elle soit lue dans le PDF ou par un modèle, et compté dans le compte rendu. Un lecteur
  abandonne les cases qu'une rangée a de plus que son en-tête, et les barres du texte en font
  (« |LOI| donne une table… ») : elles reviennent dans la dernière colonne, avec leurs barres. Un
  bloc de code ou une formule qu'un modèle a laissés ouverts avaleraient les pages suivantes :
  ils sont fermés avec leur page. Les pages qui ont des caractères illisibles (« � » ou un code
  privé) sont seulement comptées, sans regarder le texte de leurs images. Le trait d'un tableau
  dont l'en-tête a été écrit sur plusieurs rangées passe sous la première, sans être compté :
  rien ne s'y perd.
- **Les pages scannées** sont lues entières par le modèle des scans. Une réponse coupée avant
  sa fin garde ce qui a été lu, mais la page compte comme une lecture en échec (code `3`) :
  rien sur un scan ne mesure ce qui manque. La réponse coupée est gardée en cache ; seul un
  autre modèle la relit. Une réponse coupée qui ne contient rien laisse la page non lue
  (code `2`). Une page dont plus de la moitié du texte est « � », parce que ses polices ne disent
  pas leurs caractères, est lue de la même façon : sans modèle, elle reste non lue, plutôt que
  donnée pour convertie.
- Une page qui a du texte et qu'un modèle lit en entier (en repli, ou avec `--ocr-pages`)
  garde le texte du PDF si la lecture perd plus de 10 % des mots que porte le PDF, ou un seul
  nombre. La mesure se fait sur les mots du PDF, et non sur sa lecture directe, qui écrit les
  indices d'une formule comme un nombre (« v 20 » pour v₀²). Un numéro d'équation que la
  lecture a perdu est repris du PDF quand la page a autant de numéros que de formules ;
  sinon, le compte rendu le signale. Une phrase que le modèle a écrite dans une formule
  centrée revient dans le texte ; une formule où reste un `$` égaré est signalée dans le
  compte rendu. Les mots de trois lettres ou plus que la lecture contient et que la page ne
  porte pas (une phrase inventée par le modèle, un paragraphe lu deux fois, mais aussi le
  texte d'une figure que le PDF ne porte qu'en image) sont nommés dans le compte rendu, sans
  faire rejeter la lecture. Les figures extraites de la page reprennent place là où le modèle
  a écrit pour elles un lien à lui, s'il en a écrit un par figure, sinon après la ligne qui
  les précédait dans le PDF ; un lien qui ne mène nulle part laisse place à son texte.
- **Les scans à couche OCR** (un texte invisible posé sur l'image de la page) dont la lecture
  directe perd plusieurs mots sont lus entiers par le modèle des formules. La couche n'est
  qu'une ancienne lecture de l'image (« 7 » pour « I ») : la lecture est gardée sauf si elle
  perd plus de 10 % des mots de trois lettres ou plus de la couche, titre courant omis mis à
  part ; un nombre perdu ne la fait pas rejeter. Ses formules ne comptent pas parmi les mots
  qu'ajoute la lecture : la couche les lit comme des lettres.
- Les lectures sont mises en cache : une conversion interrompue, relancée avec la même
  commande, reprend sans rappeler le modèle pour les pages déjà lues. Un cache impossible à
  écrire (disque plein) est signalé une fois, et la conversion continue sans lui.

## Services distants

[`README.fr.md`](../README.fr.md) nomme les services et leurs clés.

- **Mistral OCR** est fait pour lire des documents : il prend l'image seule et rend son
  Markdown, à un prix par page. `mistral-eu` est l'adresse qui garde les pages dans l'Union
  européenne. Ses lectures passent par les mêmes contrôles que celles de tout modèle. Au banc
  des formules, il lit exactement 21 formules isolées sur 29, et 23 quand on lui donne la page
  entière, en 2 à 3 secondes par page, contre 26 pour `glm-ocr` en 31 secondes ; interrogé sur
  une seule formule, il répond avec le texte voisin quand la zone en contient, et cette
  lecture est refusée.
- Le `lightonocr-3-0.8b` de **Scaleway** reçoit l'image seule, la seule demande qu'il accepte,
  mais on ne peut pas s'y fier ici : aucune des 29 formules seules au banc, et sur huit pages
  entières du même manuel il a perdu de 4 à 15 % des mots selon la résolution, des nombres
  compris. Rien ne mesure la lecture d'un scan : préférez-y un modèle généraliste.
- **`--jobs 4`** demande quatre lectures à la fois, quand un service en sert plusieurs : les
  pages restent traitées dans l'ordre, et le résultat est le même. Seule la première lecture de
  chaque formule, tableau ou page est demandée d'avance, le gain dépend donc du nombre de
  relectures : 34 s ramenées à 22 s sur sept pages de formules chez Scaleway. Un service qui
  répond 429 en veut moins.

## Le compte rendu

La section « Conversion » de la note d'entrée liste les pages à vérifier : celles lues par
un modèle, avec les mots qu'ajoute une lecture entière, celles où manquent des mots du PDF
(avec ces mots), les pages non lues, et les signets introuvables. Elle compte aussi, par page, les tableaux
dessinés que la conversion ne rend pas tels qu'ils sont dessinés : laissés en image, écrits en
texte simple, ou écrits avec d'autres cases que celles des filets ; les lettres d'un titre, d'un tableau ou
d'un paragraphe restées sans la barre que le PDF dessine au-dessus ; et ce qu'un lecteur Markdown ne
montrerait pas : rangées plus longues que leur en-tête, code ou formules laissés ouverts, caractères
illisibles. Les pages qui perdent plusieurs mots (de trois lettres ou plus) sont
données sous la forme d'une option `--ocr-pages`, pour les faire lire en entier par un
modèle à une seconde passe ; une page dont la lecture entière a déjà été rejetée ne l'est pas.
Un indice que le PDF colle à sa lettre (« DAB » pour D d'indice AB) compte comme un mot à part
là où les lectures l'en séparent : dans le LaTeX d'une formule, ou composé en police
mathématique ou dans un style propre, mais pas dans un tableau. Une puissance reste un seul
nombre (« 10⁴ » compte pour 104).
`--review DIR` y ajoute `review.html`, qui montre chaque page signalée
à côté de sa conversion, et `report.json`, destiné à un programme. La liste `margin_lines` de ce
dernier consigne chaque occurrence de marge retirée ou ambiguë ; les lignes ambiguës conservées dans
le texte signalent aussi leur page pour relecture. Le compte rendu Markdown groupe seulement ces
décisions par raison. Gardez ce dossier hors d'un coffre synchronisé.

La vérification des mots ne voit ni un symbole de formule, ni une page scannée, ni une figure
manquante : relisez en regard du PDF les pages lues par un modèle.

## Limites

- Un caractère dont le plan mathématique a été tronqué n'est réparé que si son span ou le contexte de la page courante fournit une preuve positive de police mathématique. Les caractères ambigus entre hangul et mathématiques sont conservés tels qu'imprimés et signalés dans le rapport ; une police inconnue ou personnalisée, ou un conflit dans la même page, peut donc laisser le caractère non réparé.
- Une légende et une ligne courante peuvent avoir le même texte, la même position et la même police.
  Une ligne numérotée qui correspond à la règle de décalage peut être retirée, mais chaque retrait
  est consigné dans `margin_lines` et signalé pour relecture. Les autres numérotations ambiguës sont
  conservées et signalées ; une ligne exactement récurrente est toujours retirée après trois
  occurrences, avec chaque retrait consigné plutôt que silencieux.
- Une formule composée dans un paragraphe n'est reconstruite que si ce paragraphe contient une
  police mathématique : une variable composée seule dans l'italique du texte reste telle que le
  PDF la donne, de même qu'une formule que la mise en page prend pour une image, une formule que
  la lecture ne peut écrire entière (un symbole auquel le PDF ne donne pas d'Unicode), ou celle
  d'un bloc que les fonctions mêmes de pymupdf4llm ne réécriraient pas exactement comme elles
  l'ont fait. `--ocr-pages` confie alors sa page au modèle.
- Un trait dessiné au-dessus ou au-dessous d'un mot de quatre lettres ou plus, ou plus long que six fois la
  taille de ses lettres, est pris pour un filet de la mise en page, pas pour une barre. La flèche d'un
  vecteur dessinée avec des traits est perdue, sans avertissement. La barre sous une lettre l'est aussi dans
  un tableau ; dans un titre, elle reste un soulignement (`<u>V</u>`).
- Dans un titre ou un tableau, un accent reste où le texte du PDF le place, et PyMuPDF abandonne celui qui
  est écrit seul en fin de ligne.
- Rien ne contrôle où s'arrête une racine sur un scan, ni quand son signe est tapé sans barre
  (« √3 »). Dans une formule lue seule, deux racines fausses ne sont pas vues quand l'une laisse
  dehors les lettres mêmes que l'autre prend en trop. Dans un tableau, ou sur une page lue entière,
  une racine que le modèle a omise n'est pas vue.
- Un exposant refermé avant sa barre de fraction n'est pas vu sur un scan, même avec une couche OCR, dont les
  signes ne sont pas là où la page les imprime ; ni quand un de ses signes est mal lu, ou quand il porte lui-même un
  exposant ou un indice avant la barre. Il en va de même pour une somme à laquelle ses parenthèses manquent, où que
  soit cet exposant ou cet indice.
- Une parenthèse perdue ou mal lue n'est pas vue dans une formule que MathJax accepte sans elle.
- Deux tableaux consécutifs sans filets restent réunis.
- Un PDF sans signets donne un seul fichier.
- Les figures d'une page scannée ne sont pas extraites, ni celles d'une page dont les polices ne
  donnent aucun texte lisible, ou d'un scan à couche OCR lu entier ; ses légendes peuvent se
  perdre avec elles.
