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

Avec [uv](https://docs.astral.sh/uv/), rien à installer, ni même à télécharger :

```
uv run https://raw.githubusercontent.com/soustric/pdf2md/main/pdf2md.py guide.pdf
```

Depuis une copie du fichier, `uv run pdf2md.py guide.pdf` fait de même. Pour en faire une commande :

```
uv tool install https://github.com/soustric/pdf2md/archive/refs/heads/main.zip
pdf2md guide.pdf
```

`pipx install` prend la même adresse. Sans uv :
`pip install -r requirements.txt`, puis `python pdf2md.py guide.pdf`. Python 3.11 ou
plus récent : pymupdf4llm l'exige. pymupdf4llm et PyMuPDF sont fixés à la version testée : une
nouvelle version change le texte, elle n'entre qu'après une comparaison avec `bench/replay.py`.

Les modèles ne servent qu'aux formules et aux pages scannées :

```
ollama pull glm-ocr        # formules et tableaux
ollama pull qwen3.6:35b    # pages scannées
```

## Utilisation

Les exemples écrivent `pdf2md.py` pour `uv run pdf2md.py`, `python pdf2md.py`, ou `pdf2md` une fois installé.

```
pdf2md.py guide.pdf                          # tout le document, à côté du PDF
pdf2md.py guide.pdf --pages 1-40 -o essai    # un extrait, dans un autre dossier
pdf2md.py guide.pdf --level 2                # un fichier par section
pdf2md.py guide.pdf --ocr no                 # sans aucun modèle
pdf2md.py guide.pdf --api openrouter --formula-model thinkingmachines/inkling-2-mini
pdf2md.py guide.pdf --api mistral --jobs 4   # Mistral OCR, quatre lectures à la fois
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
| `--api SERVICE\|URL` | passer par `openrouter`, `scaleway`, `opencode`, `mistral`, `mistral-eu`, ou toute adresse compatible OpenAI |
| `--formula-model`, `--scan-model` | modèles à employer (par défaut `glm-ocr` et `qwen3.6:35b`) |
| `--jobs N` | lectures demandées au modèle à la fois (par défaut 1) |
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

- `<!-- p. 78 -->` repère chaque page du PDF, pour retrouver l'original.
- **La lecture directe est réparée d'après ce que le PDF donne lui-même**, sans modèle : les
  mots qu'une justification serrée a collés sont séparés, les paragraphes et les lignes de
  tableau que la mise en page a coupés sont recollés, une formule composée dans un paragraphe
  en police mathématique est écrite en LaTeX (`$\bar{v}=\frac{\Delta x}{\Delta t}$`), les
  listings de code restent des blocs de code, une liste de noms face à leurs descriptions
  devient un tableau, et les en-têtes et pieds de page sont retirés, chaque retrait étant
  consigné.
- **Rien n'est jamais effacé** dans le dossier de sortie, même avec `--overwrite`.

## Le recours aux modèles

- **Les formules** sont découpées et lues une à une ; le texte qui les entoure reste celui du
  PDF. Une lecture à laquelle manquent des mots, des chiffres ou des symboles que le PDF
  imprime à cet endroit est refaite à d'autres résolutions, et signalée pour relecture s'il lui
  manque encore quelque chose.
- **Les tableaux à formules** sont relus. La lecture remplace le tableau du PDF, ou seulement
  ses lignes à formules, quand elle garde la forme du tableau, ses nombres et ses mots.
- **Les pages scannées** sont lues entières par le modèle des scans. Une réponse coupée avant
  la fin compte comme une lecture échouée (code `3`).
- **Une page qui a du texte et qui est lue entière** (formule illisible seule, `--ocr-pages`,
  scan à couche OCR) garde le texte du PDF si la lecture perd un nombre, ou plus de 10 % des
  mots.

[`docs/details.fr.md`](docs/details.fr.md) donne chacune de ces règles, et chaque réparation
de la lecture directe, avec ses limites.

Les lectures sont mises en cache : une conversion interrompue, relancée avec la même
commande, reprend sans rappeler le modèle pour les pages déjà lues. Un cache impossible à
écrire (disque plein) est signalé une fois, et la conversion continue sans lui.

### Quel modèle pour les formules ?

`glm-ocr`, le modèle par défaut, est un petit modèle conçu pour lire des documents. Sur le
[banc des formules](bench/README.fr.md), c'est lui qui en lit le plus sans faute parmi les modèles
essayés en local, à raison de quelques secondes par formule.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/bench-fr-dark.svg">
  <img src="docs/images/bench-fr-light.svg" width="100%"
       alt="Graphique en barres : nombre de formules lues sans faute, sur 29, par des modèles locaux et par Mistral OCR. Les chiffres sont dans bench/results.md.">
</picture>

Toutes les mesures, locales ou distantes, figurent dans [`bench/results.md`](bench/results.md).
Celles du graphique ont été prises avec pdf2md 0.9.6 à 0.9.9, sauf celle de Mistral OCR (0.9.53) ;
la lecture des formules a changé depuis.

### Services distants

Avec `--api`, les pages lues par un modèle **quittent la machine**, sous forme d'images. La
clé n'est lue que dans l'environnement :

| `--api` | Clé | Modèle si aucun n'est désigné |
| --- | --- | --- |
| `openrouter` | `OPENROUTER_API_KEY` | |
| `scaleway` | `SCW_SECRET_KEY` | |
| `opencode` | `OPENCODE_API_KEY` | |
| `mistral`, `mistral-eu` | `MISTRAL_API_KEY` | `mistral-ocr-latest` |
| une adresse | `PDF2MD_API_KEY` (facultative) | |

Le modèle doit accepter les images. Quand le service n'a pas le sien, désignez-le par
`--formula-model` ou `--scan-model`.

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

## Relire une conversion

La section « Conversion » de la note d'entrée liste les pages à vérifier : celles lues par
un modèle, avec les mots qu'ajoute une lecture entière, celles où manquent des mots du PDF
(avec ces mots), les pages non lues, et les signets introuvables. Elle compte aussi, par page, les tableaux
dessinés que la conversion ne rend pas tels qu'ils sont dessinés : laissés en image, écrits en
texte simple, ou écrits avec d'autres cases que celles des filets. Les pages qui perdent plusieurs mots (de trois lettres ou plus) sont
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

`bench/bench.py` mesure un modèle sur les formules, en le comparant à des références relues à
la main, et `bench/replay.py` rejoue une conversion à partir du cache des lectures des
modèles, pour vérifier une modification de pdf2md sur des centaines de vraies pages sans
modèle : voir [`bench/README.fr.md`](bench/README.fr.md).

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
