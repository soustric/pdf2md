[English version](README.md)

<h1 align="center">pdf2md</h1>

<p align="center">
  <b>Transforme un PDF en notes Markdown, avec ses formules en LaTeX.</b>
</p>

<p align="center">
  <a href="LICENSE"><img alt="Licence MIT" src="https://img.shields.io/badge/licence-MIT-blue"></a>
  <img alt="Essayé sous Linux avec Python 3.14" src="https://img.shields.io/badge/essay%C3%A9%20sous-Linux%20%C2%B7%20Python%203.14-informational">
  <img alt="Un seul fichier" src="https://img.shields.io/badge/un%20seul%20fichier-pdf2md.py-success">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/before-after-fr-dark.png">
    <img src="docs/images/before-after-fr.png" width="760"
         alt="Un passage d'un manuel de physique contenant deux formules de sommes, puis le même passage devenu note Markdown, où les formules sont du LaTeX rendu par MathJax.">
  </picture>
  <br>
  <sub>Une page de <i>University Physics Volume 1</i> (OpenStax, CC BY 4.0) convertie par pdf2md avec <code>glm-ocr</code>.</sub>
</p>

pdf2md fait d'un manuel, d'un guide ou d'un livre de cours un dossier de notes Markdown, à
raison d'un fichier par chapitre, prêt pour [Obsidian](https://obsidian.md) ou pour tout autre outil Markdown.

- **Le texte vient du PDF** : [pymupdf4llm](https://pymupdf.readthedocs.io/en/latest/pymupdf4llm/)
  le lit tel quel, vite et sans modèle.
- **Les signets donnent la structure** : titres, niveaux, découpage en fichiers.
- **Un modèle de vision ne lit que ce que le texte ne donne pas** : formules, tableaux à
  symboles, pages scannées. En local avec Ollama, ou par un service compatible OpenAI.
- **La conversion se vérifie elle-même** : chaque mot du PDF absent du résultat est signalé,
  de même que chaque mot qu'ajoute la lecture d'une page entière par un modèle, et chaque
  page lue par un modèle.

## Comment ça marche

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/how-it-works-fr-dark.svg">
  <img src="docs/images/how-it-works-fr-light.svg" width="100%"
       alt="Le PDF fournit ses signets et son texte. Le texte et sa mise en page vont directement dans les notes Markdown ; seuls les formules, les tableaux à symboles et les pages scannées passent par un modèle de vision, dont le LaTeX prend leur place. Une vérification des mots produit ensuite le compte rendu.">
</picture>

Chaque formule est découpée et lue à part, puis son LaTeX prend sa place dans le texte du
PDF. Le texte qui l'entoure ne passe pas par le modèle. Seules les pages scannées, et une page
dont les formules ne peuvent être lues une à une ou que nomme `--ocr-pages`, sont envoyées
entières au modèle, texte compris : avec `--api`, ce texte quitte la machine. Une formule composée dans un paragraphe en
police mathématique se passe de modèle : son LaTeX est écrit d'après les caractères et les
traits du PDF.

## Démarrage rapide

Avec [uv](https://docs.astral.sh/uv/), rien à installer :

```
uv run pdf2md.py guide.pdf
```

Sinon : `pip install -r requirements.txt`, puis `python pdf2md.py guide.pdf`. Python 3.11 ou
plus récent : pymupdf4llm l'exige. pymupdf4llm et PyMuPDF sont fixés à la version testée : une
nouvelle version change le texte, elle n'entre qu'après une comparaison avec `bench/replay.py`.

Les modèles ne servent qu'aux formules et aux pages scannées :

```
ollama pull glm-ocr        # formules et tableaux
ollama pull qwen3.6:35b    # pages scannées
```

## Utilisation

Les exemples écrivent `pdf2md.py` pour `uv run pdf2md.py` ou `python pdf2md.py`.

```
pdf2md.py guide.pdf                          # tout le document, à côté du PDF
pdf2md.py guide.pdf --pages 1-40 -o essai    # un extrait, dans un autre dossier
pdf2md.py guide.pdf --level 2                # un fichier par section
pdf2md.py guide.pdf --ocr no                 # sans aucun modèle
pdf2md.py guide.pdf --api openrouter --formula-model thinkingmachines/inkling-2-mini
```

<details>
<summary><b>Toutes les options</b></summary>

| Option | Rôle |
| --- | --- |
| `-o`, `--output` | dossier de sortie (par défaut : à côté du PDF, sous son nom) |
| `--level N` | niveau de signet qui ouvre un nouveau fichier (par défaut 1) |
| `--pages 1-40,78` | pages à convertir |
| `--ocr auto\|no` | confier formules et scans à un modèle, ou jamais |
| `--ocr-pages 60-61` | pages à confier entières au modèle |
| `--formulas zones\|page` | lire chaque formule à part (par défaut), ou la page entière |
| `--tables zones\|pdf` | faire relire les tableaux à symboles (par défaut), ou garder ceux du PDF |
| `--ollama URL` | serveur Ollama (par défaut `$OLLAMA_HOST`, sinon `http://localhost:11434`) |
| `--api SERVICE\|URL` | passer par `openrouter`, `scaleway`, `opencode`, ou toute adresse compatible OpenAI |
| `--formula-model`, `--scan-model` | modèles à employer (par défaut `glm-ocr` et `qwen3.6:35b`) |
| `--dpi` | résolution des figures et des pages confiées à un modèle (par défaut 150) |
| `--overwrite` | écrire dans un dossier qui existe déjà |
| `--review DIR` | y écrire `report.json` et `review.html` |
| `--cache DIR`, `--no-cache` | où garder les lectures des modèles, ou ne pas les garder |

Codes de retour : `0` converti, `1` erreur, `2` converti avec des pages non lues, `3` converti
mais des lectures par un modèle ont échoué (ces pages gardent le texte du PDF, ou la partie d'un
scan lue avant que la réponse soit coupée ; le compte rendu dit lesquelles, comme `report.json`
avec `--review`), `130` interrompu.

</details>

## Ce que l'on obtient

```
guide/
  guide.md                      note d'entrée : sommaire et compte rendu
  1 - Introduction.md
  2 - Installation.md
  images/
```

- `<!-- p. 78 -->` repère chaque page du PDF, pour retrouver l'original. Quand une phrase
  court d'une page à la suivante, le repère termine la ligne qu'il coupe, pour que le
  paragraphe reste entier.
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
  `$\vec{\mathbf{D}}_{AB}$` ou `$\bar{v}=\frac{\Delta x}{\Delta t}$`. Une lettre dans l'italique
  du texte qui porte un indice en est une aussi, dans un paragraphe qui contient une police
  mathématique (`$\frac{1}{2}m_{1}v_{1}^{2}$`). Un nombre ou une lettre grecque seuls restent du
  texte, un signe dollar du texte est échappé (`\$5`), et une formule qui laisserait dans le
  texte un de ses caractères reste du texte, telle que le PDF la donne.
- Un trait bas que LaTeX dessine comme un filet et non comme un caractère, et que la lecture
  directe prend pour un barré (« linear ~~e~~ lastic »), est rétabli : « linear_elastic ».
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
  éléments de liste.
- Dans un tableau, les mots que la lecture directe colle (« seeRemark »), coupe à une colonne
  (« |Card 2.T|his card is r|equired.| ») ou laisse coupés en fin de ligne d'une cellule sont
  réparés d'après les mots que le PDF y donne. Une ligne dont les cellules tiennent sur
  plusieurs lignes est refaite d'après les lignes du PDF qui la composent : une phrase dans une
  cellule, une ligne de valeurs dans ses colonnes. Une valeur centrée sur deux colonnes et
  coupée à leur frontière (« |6|.5| ») est recollée dans la première.
- **Rien n'est jamais effacé** dans le dossier de sortie, même avec `--overwrite`.

## Le recours aux modèles

- **Les formules** sont découpées et lues une à une. Si l'une d'elles reste illisible, c'est
  la page entière qui est confiée au modèle. Une lecture à laquelle manquent des mots, des
  chiffres ou des symboles (lettres grecques, primes, points, barres, dérivées partielles, signes) que le PDF
  imprime dans la zone de la formule (un terme ou une ligne perdus, une lettre mal lue, un
  tableau pris pour une formule) est refaite à 150 dpi, puis à 400 dpi, et la lecture à
  laquelle il manque le moins est gardée ; si quelque chose manque encore, elle est signalée
  pour relecture, dans le compte rendu et par un commentaire `<!-- pdf2md: … -->` placé juste
  avant la formule, qui dit combien des chiffres imprimés manquent. Ce que le PDF imprime à côté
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
  correspondant ; les exposants `-` et `−` ne sont pas réparés. Un en-tête majuscule tronqué n'est complété
  que dans la ligne d'en-tête, avec un suffixe exact, un préfixe de une ou deux majuscules et des
  mots du PDF qui contiennent le mot complété mais pas le fragment tronqué ; sans ce témoin du
  compteur PDF, la complétion reste refusée. Ce contrôle ne prouve pas toute la sémantique LaTeX
  et ne corrige pas globalement l'orthographe : les compteurs de symboles n'établissent pas l'ordre
  des opérateurs, et les structures de fractions ou de mise en page hors des contrôles reconnus
  restent une limite de relecture, pas une garantie de fidélité.
- **Les tableaux que la mise en page a réunis** sont séparés d'après les filets de la page,
  sans modèle.
- **Les pages scannées** sont lues entières par le modèle des scans. Une réponse coupée avant
  sa fin garde ce qui a été lu, mais la page compte comme une lecture en échec (code `3`) :
  rien sur un scan ne mesure ce qui manque. La réponse coupée est gardée en cache ; seul un
  autre modèle la relit. Une réponse coupée qui ne contient rien laisse la page non lue
  (code `2`).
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

Les lectures sont mises en cache : une conversion interrompue, relancée avec la même
commande, reprend sans rappeler le modèle pour les pages déjà lues. Un cache impossible à
écrire (disque plein) est signalé une fois, et la conversion continue sans lui.

### Quel modèle pour les formules ?

`glm-ocr`, le modèle par défaut, est un petit modèle conçu pour lire des documents. Sur le
banc des formules ci-dessous, c'est lui qui en lit le plus sans faute parmi les modèles
essayés en local, à raison de quelques secondes par formule.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/bench-fr-dark.svg">
  <img src="docs/images/bench-fr-light.svg" width="100%"
       alt="Graphique en barres : nombre de formules lues sans faute, sur 29, par des modèles locaux. Les chiffres sont dans bench/results.md.">
</picture>

Toutes les mesures, locales ou distantes, figurent dans [`bench/results.md`](bench/results.md).
Elles ont été prises avec pdf2md 0.9.6 à 0.9.9 ; la lecture des formules a changé depuis.

### Services distants

Avec `--api`, les pages lues par un modèle **quittent la machine**, sous forme d'images. La
clé n'est lue que dans l'environnement :

| `--api` | Clé |
| --- | --- |
| `openrouter` | `OPENROUTER_API_KEY` |
| `scaleway` | `SCW_SECRET_KEY` |
| `opencode` | `OPENCODE_API_KEY` |
| une adresse | `PDF2MD_API_KEY` (facultative) |

Le modèle doit accepter les images, et être désigné par `--formula-model` ou `--scan-model`.

## Relire une conversion

La section « Conversion » de la note d'entrée liste les pages à vérifier : celles lues par
un modèle, avec les mots qu'ajoute une lecture entière, celles où manquent des mots du PDF
(avec ces mots), les pages non lues, et les signets introuvables. Les pages qui perdent plusieurs mots (de trois lettres ou plus) sont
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

<p align="center">
  <img src="docs/images/review.png" width="760"
       alt="La page de relecture : le résumé de la conversion, puis une page signalée, avec l'image du PDF à côté de son Markdown aux formules rendues, et les mots du PDF trouvés manquants.">
</p>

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
- Deux tableaux consécutifs sans filets restent réunis.
- Un PDF sans signets donne un seul fichier.
- Les figures d'une page scannée ne sont pas extraites, ni celles d'un scan à couche OCR lu
  entier ; ses légendes peuvent se perdre avec elles.

## Banc des formules

`bench/bench.py` mesure un modèle sur les formules, en le comparant à des références relues
à la main (`python bench/bench.py`, comme `python bench/replay.py` plus bas) :

```
bench/bench.py seed NOM guide.pdf --pages 19,53    # première lecture, à relire
bench/bench.py review NOM -o review.html           # chaque formule à côté de sa référence
bench/bench.py measure NOM --model glm-ocr         # formules exactes, écarts, durée
```

La référence fournie, `openstax-physics-1`, compte 29 formules tirées de *University Physics
Volume 1* (OpenStax, CC BY 4.0, https://openstax.org/books/university-physics-volume-1).
Téléchargez le PDF à l'adresse indiquée dans sa `source`, et placez-le dans `bench/local/`,
que git ignore ; une référence refuse un PDF dont le SHA-256 n'est pas celui qu'elle enregistre.

Une nouvelle référence s'écrit dans `bench/local/` : elle contient ce que le document imprime,
et la plupart des documents ne peuvent être publiés. `seed --public` l'écrit dans
`bench/references/`, pour un document dont la licence le permet ; hors de `bench/`, seul le nom
du PDF est enregistré.

Chaque mesure ajoute une ligne à [`bench/results.md`](bench/results.md), ou à
`bench/local/results.md` pour une référence gardée en local ; `--no-record` laisse le tableau
intact. `--prompt` essaie la consigne propre à un modèle (`""` pour envoyer l'image seule)
avant qu'on l'inscrive dans pdf2md ; `--think` laisse un modèle d'Ollama réfléchir avant de
répondre.

`bench/replay.py` rejoue une conversion à partir du cache des lectures des modèles, sans
modèle : une modification de pdf2md se vérifie en quelques minutes sur des centaines de vraies
pages, par comparaison avec un instantané pris avant elle.

```
bench/replay.py guide.pdf --pages 700-1000 --save bench/local/avant.json
bench/replay.py guide.pdf --pages 700-1000 --against bench/local/avant.json --show 812
```

Il affiche les comptes du compte rendu avant et après (pages lues par un modèle, notes par
type, signets introuvables), les pages dont le texte a changé, et les notes apparues ou
disparues. Une lecture absente du cache laisse sa page telle que le PDF la donne, et elle est
comptée.

## Développement

```
pip install -r requirements-dev.txt
python -m pytest
```

Les tests fabriquent leurs propres PDF et simulent les modèles.

## Licence

MIT. Ses dépendances, pymupdf4llm et PyMuPDF, sont sous licence AGPL (ou sous licence
commerciale d'Artifex). Les images de `docs/images` reproduisent des pages de *University
Physics Volume 1*, d'OpenStax, sous licence CC BY 4.0.
