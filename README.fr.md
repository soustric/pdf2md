[English version](README.md)

<h1 align="center">pdf2md</h1>

<p align="center">
  <b>Transformer un PDF de documentation en notes Markdown que l'on peut chercher,<br>
  avec les formules en LaTeX et rien de perdu en silence.</b>
</p>

<p align="center">
  <a href="LICENSE"><img alt="Licence MIT" src="https://img.shields.io/badge/license-MIT-blue"></a>
  <img alt="Essayé sous Linux avec Python 3.12" src="https://img.shields.io/badge/tested-Linux%20%C2%B7%20Python%203.12-informational">
  <img alt="Un seul fichier" src="https://img.shields.io/badge/a%20single%20file-pdf2md.py-success">
</p>

<p align="center">
  <img src="docs/images/before-after.png" width="760"
       alt="Un passage d'un manuel de physique avec deux formules de sommes, au-dessus du même passage en note Markdown, où les formules sont du LaTeX rendu par MathJax.">
  <br>
  <sub>Une page de <i>University Physics Volume 1</i> (OpenStax, CC BY 4.0), convertie par pdf2md avec <code>glm-ocr</code>.</sub>
</p>

pdf2md convertit un manuel, un guide ou un livre de cours en un dossier de notes Markdown,
un fichier par chapitre, prêt pour Obsidian ou tout outil Markdown.

- **Le texte vient du PDF**, lu par [pymupdf4llm](https://pymupdf.readthedocs.io/en/latest/pymupdf4llm/) :
  exact et rapide, sans modèle.
- **Les signets donnent la structure** : titres, niveaux et découpage en fichiers.
- **Un modèle de vision ne lit que ce que le texte ne donne pas** : formules, tableaux qui
  portent des symboles, pages scannées. En local avec Ollama, ou par un service compatible
  OpenAI.
- **La conversion se contrôle elle-même** : chaque mot du PDF absent du résultat, et chaque
  page lue par un modèle, est signalé.

## Le fonctionnement

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/how-it-works-dark.svg">
  <img src="docs/images/how-it-works-light.svg" width="100%"
       alt="Le PDF donne ses signets et son texte. Le texte et sa mise en page vont droit dans les notes Markdown ; seuls les formules, les tableaux à symboles et les pages scannées passent par un modèle de vision, dont le LaTeX prend leur place. Un contrôle des mots produit ensuite le compte rendu.">
</picture>

Chaque formule est découpée et lue seule ; son LaTeX remplace la formule dans le texte du
PDF, et le texte lui-même ne passe jamais par le modèle.

## Démarrage rapide

Avec [uv](https://docs.astral.sh/uv/), rien à installer :

```
uv run pdf2md.py guide.pdf
```

Sinon : `pip install -r requirements.txt`, puis `python pdf2md.py guide.pdf`.

Les modèles ne servent qu'aux formules et aux scans :

```
ollama pull glm-ocr        # formules et tableaux
ollama pull qwen3.6:35b    # pages scannées
```

## Utilisation

```
pdf2md.py guide.pdf                          # tout le document, à côté du PDF
pdf2md.py guide.pdf --pages 1-40 -o essai    # un extrait, ailleurs
pdf2md.py guide.pdf --level 2                # un fichier par section
pdf2md.py guide.pdf --ocr no                 # aucun modèle
pdf2md.py guide.pdf --api openrouter --formula-model thinkingmachines/inkling-2-mini
```

<details>
<summary><b>Toutes les options</b></summary>

| Option | Rôle |
| --- | --- |
| `-o`, `--output` | dossier de sortie (défaut : au nom du PDF, à côté de lui) |
| `--level N` | niveau de signet qui ouvre un nouveau fichier (défaut 1) |
| `--pages 1-40,78` | pages à convertir |
| `--ocr auto\|no` | laisser un modèle lire formules et scans, ou jamais |
| `--ocr-pages 60-61` | pages à soumettre entières au modèle |
| `--formulas zones\|page` | lire chaque formule seule (défaut), ou la page entière |
| `--tables zones\|pdf` | relire les tableaux qui portent des symboles (défaut), ou garder ceux du PDF |
| `--ollama URL` | serveur Ollama (défaut `$OLLAMA_HOST`, ou `http://localhost:11434`) |
| `--api SERVICE\|URL` | passer par `openrouter`, `scaleway`, `opencode` ou toute adresse compatible OpenAI |
| `--formula-model`, `--scan-model` | modèles à utiliser (défauts : `glm-ocr`, `qwen3.6:35b`) |
| `--dpi` | résolution des figures et des pages soumises à un modèle (défaut 150) |
| `--overwrite` | écrire par-dessus un dossier existant |
| `--review DIR` | y écrire `report.json` et `review.html` |
| `--cache DIR`, `--no-cache` | où garder les lectures des modèles, ou ne pas les garder |

Code de retour : `0` converti, `1` erreur, `2` converti avec des pages non lues, `130` interrompu.

</details>

## Le résultat

```
guide/
  guide.md                      note d'entrée : sommaire et compte rendu
  1 - Introduction.md
  2 - Installation.md
  images/
```

- `<!-- p. 78 -->` marque chaque page du PDF, pour retrouver l'original.
- Les en-têtes et pieds de page répétés sont retirés.
- **Rien n'est jamais supprimé** dans le dossier de sortie, même avec `--overwrite`.

## L'usage des modèles

- **Les formules** sont découpées et lues une à une. Une formule illisible fait soumettre
  la page entière au modèle.
- **Les tableaux** qui portent des symboles sont relus par le modèle des formules. Sa
  lecture ne remplace le tableau du PDF que si elle a la même forme, tous les nombres du
  PDF, et perd au plus 10 % de ses mots.
- **Les tableaux réunis par la mise en page** sont séparés d'après les traits de la page,
  sans modèle.
- **Les pages scannées** sont lues entières par le modèle des scans.
- Une page qui a du texte et qu'un modèle lit entière (repli, `--ocr-pages`) garde le texte
  du PDF si la lecture perd plus de 10 % de ses mots, ou un seul nombre.

Les lectures sont gardées en cache : une conversion interrompue, relancée par la même
commande, reprend sans rappeler le modèle pour les pages déjà lues.

### Quel modèle pour les formules

`glm-ocr`, le modèle par défaut, est un petit modèle fait pour lire des documents. Sur le
banc des formules ci-dessous, il lit juste plus de formules que tous les autres modèles
essayés en local, en quelques secondes chacune.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/bench-dark.svg">
  <img src="docs/images/bench-light.svg" width="100%"
       alt="Graphique en barres des formules lues exactement sur 29 par des modèles locaux ; les chiffres sont dans bench/results.md.">
</picture>

Toutes les mesures, locales ou distantes, sont dans [`bench/results.md`](bench/results.md).

### Services distants

Avec `--api`, les pages qu'un modèle lit **quittent la machine**, en images. La clé ne se
lit que dans l'environnement :

| `--api` | Clé |
| --- | --- |
| `openrouter` | `OPENROUTER_API_KEY` |
| `scaleway` | `SCW_SECRET_KEY` |
| `opencode` | `OPENCODE_API_KEY` |
| une adresse | `PDF2MD_API_KEY` (facultative) |

Le modèle doit accepter les images, et se nommer par `--formula-model` ou `--scan-model`.

## Relire une conversion

La section « Conversion » de la note d'entrée liste les pages à contrôler : lues par un
modèle, où des mots du PDF manquent (avec ces mots), non lues, et les signets non retrouvés.
`--review DIR` ajoute `review.html`, chaque page signalée à côté de sa conversion, et
`report.json` pour un programme. Gardez ce dossier hors d'un coffre synchronisé.

<p align="center">
  <img src="docs/images/review.png" width="760"
       alt="La page de relecture : le résumé de la conversion, puis une page signalée, l'image du PDF à côté de son Markdown aux formules rendues, et les mots du PDF trouvés manquants.">
</p>

Le contrôle des mots ne voit ni un symbole de formule, ni une page scannée, ni une figure
manquante : relisez les pages lues par un modèle en regard du PDF.

## Limites

- Une formule dans le texte que la mise en page ne détecte pas reste telle que le PDF la
  donne ; `--ocr-pages` soumet sa page au modèle.
- Deux tableaux consécutifs sans traits restent réunis.
- Un PDF sans signets donne un seul fichier.
- Les figures d'une page scannée ne sont pas extraites.

## Banc des formules

`bench/bench.py` mesure un modèle sur les formules, contre des références relues à la main :

```
bench/bench.py seed NOM guide.pdf --pages 19,53    # première lecture, à relire
bench/bench.py review NOM -o review.html           # chaque formule à côté de sa référence
bench/bench.py measure NOM --model glm-ocr         # formules exactes, différences, durée
```

La référence fournie, `openstax-physics-1`, porte 29 formules de *University Physics
Volume 1* (OpenStax, CC BY 4.0, https://openstax.org/books/university-physics-volume-1).
Téléchargez le PDF depuis sa `source` dans `bench/local/`, que git ignore.

Chaque mesure ajoute une ligne à [`bench/results.md`](bench/results.md), ou à
`bench/local/results.md` pour une référence gardée en local ; `--no-record` n'y touche pas.
`--prompt` essaie la consigne propre à un modèle (`""` pour l'image seule) avant de l'écrire dans pdf2md ;
`--think` laisse un modèle d'Ollama réfléchir avant de répondre.

## Développement

```
pip install -r requirements-dev.txt
python -m pytest
```

Les essais fabriquent leurs PDF et simulent les modèles.

## Licence

MIT. Ses dépendances pymupdf4llm et PyMuPDF sont sous AGPL (ou licence commerciale
d'Artifex). Les images de `docs/images` montrent des pages de *University Physics Volume 1*,
OpenStax, sous CC BY 4.0.
