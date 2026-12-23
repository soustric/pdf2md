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
  le lit tel quel, vite et sans modèle de vision.
- **Les signets donnent la structure** : titres, niveaux, découpage en fichiers.
- **Un modèle de vision ne lit que ce que le texte ne donne pas** : formules, tableaux à
  symboles, pages scannées. En local avec Ollama, ou par un service distant.
- **La conversion se vérifie elle-même** : chaque mot du PDF absent du résultat est signalé,
  de même que chaque page lue par un modèle.

## Démarrage rapide

Avec [uv](https://docs.astral.sh/uv/), rien à installer, ni même à télécharger :

```
uv run https://raw.githubusercontent.com/soustric/pdf2md/main/pdf2md.py guide.pdf
```

Un PDF de texte ne demande rien de plus. Les formules et les scans sont lus par deux modèles,
par défaut avec [Ollama](https://ollama.com) :

```
ollama pull glm-ocr        # formules et tableaux
ollama pull qwen3.6:35b    # pages scannées
```

Pour en faire une commande : `uv tool install https://github.com/soustric/pdf2md/archive/refs/heads/main.zip`
(`pipx install` prend la même adresse). Sans uv : `pip install -r requirements.txt`, puis
`python pdf2md.py guide.pdf`, avec Python 3.11 ou plus récent.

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
- La note d'entrée se termine par le compte rendu de la conversion : les pages à vérifier, et
  pourquoi.
- **Rien n'est jamais effacé** dans le dossier de sortie, même avec `--overwrite`.

## Comment ça marche

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/how-it-works-fr-dark.svg">
  <img src="docs/images/how-it-works-fr-light.svg" width="100%"
       alt="Le PDF fournit ses signets et son texte. Le texte et sa mise en page vont directement dans les notes Markdown ; seuls les formules, les tableaux à symboles et les pages scannées passent par un modèle de vision, dont le LaTeX prend leur place. Une vérification des mots produit ensuite le compte rendu.">
</picture>

- **Sans modèle**, la lecture est réparée d'après ce que le PDF donne lui-même : mots collés
  séparés, paragraphes et lignes de tableau coupés recollés, formule dans un paragraphe écrite
  en LaTeX, listings gardés en blocs de code, en-têtes et pieds de page retirés.
- **Chaque formule est découpée et lue à part** ; le texte qui l'entoure reste celui du PDF.
  Les tableaux à formules sont relus, les pages scannées sont lues entières.
- **Le texte du PDF l'emporte sur celui d'un modèle** : une lecture qui perd un nombre, ou plus
  de 10 % des mots, est rejetée.
- **Les lectures sont mises en cache** : une conversion interrompue, relancée, reprend où elle
  s'était arrêtée.

[`docs/details.fr.md`](docs/details.fr.md) donne chaque règle, avec ses limites.

## Les modèles

`glm-ocr`, le modèle par défaut, est un petit modèle conçu pour lire des documents. Sur le
[banc des formules](bench/README.fr.md), c'est lui qui en lit le plus sans faute parmi les
modèles essayés en local.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/bench-fr-dark.svg">
  <img src="docs/images/bench-fr-light.svg" width="100%"
       alt="Graphique en barres : nombre de formules lues sans faute, sur 29, par des modèles locaux et par Mistral OCR. Les chiffres sont dans bench/results.md.">
</picture>

Toutes les mesures figurent dans [`bench/results.md`](bench/results.md). Celles du graphique
ont été prises avec pdf2md 0.9.6 à 0.9.9, sauf celle de Mistral OCR (0.9.53) ; la lecture des
formules a changé depuis.

Avec `--api`, ce que lit un modèle **quitte la machine**, sous forme d'images : les formules et
les tableaux un à un, et des pages entières, texte compris, pour les scans, pour `--ocr-pages`
et pour une page dont les formules ne peuvent être lues seules. La clé n'est lue que dans
l'environnement :

| `--api` | Clé | Modèle si aucun n'est désigné |
| --- | --- | --- |
| `openrouter` | `OPENROUTER_API_KEY` | |
| `scaleway` | `SCW_SECRET_KEY` | |
| `opencode` | `OPENCODE_API_KEY` | |
| `mistral`, `mistral-eu` | `MISTRAL_API_KEY` | `mistral-ocr-latest` |
| une adresse | `PDF2MD_API_KEY` (facultative) | |

Le modèle doit accepter les images. Quand le service n'a pas le sien, désignez-le par
`--formula-model` ou `--scan-model`. `mistral-eu` garde les pages dans l'Union européenne.

## Relire une conversion

Le compte rendu liste les pages à vérifier : celles lues par un modèle, celles où manquent des
mots du PDF (avec ces mots), et les pages non lues. `--review DIR` y ajoute `review.html`, qui
montre chaque page signalée à côté de sa conversion, et `report.json`, destiné à un programme.

<p align="center">
  <img src="docs/images/review.png" width="760"
       alt="La page de relecture : le résumé de la conversion, puis une page signalée, avec l'image du PDF à côté de son Markdown aux formules rendues, et les mots du PDF trouvés manquants.">
</p>

La vérification des mots ne voit ni un symbole de formule, ni une page scannée, ni une figure
manquante : relisez en regard du PDF les pages lues par un modèle.

## Limites

- Un PDF sans signets donne un seul fichier.
- Deux tableaux consécutifs sans filets restent réunis.
- Les figures d'une page scannée ne sont pas extraites.
- Une variable composée seule dans l'italique du texte reste telle que le PDF la donne.

Les autres sont dans [`docs/details.fr.md`](docs/details.fr.md#limites).

## À côté de Marker et de Docling

[Marker](https://github.com/datalab-to/marker) et
[Docling](https://github.com/docling-project/docling) sont les outils à essayer d'abord pour un
PDF sans signets, une mise en page complexe, un scan ou un autre format : ils trouvent la
structure avec des modèles de mise en page. Comme pdf2md, tous deux savent prendre le texte dans
le PDF lui-même, et aucun ne le réécrit par un LLM sans qu'on le demande. pdf2md fait moins,
pour des manuels à signets :

- **Plus léger** : un seul fichier, pas de PyTorch, pas de GPU ; ses modèles de mise en page
  sont les quelques mégaoctets que PyMuPDF embarque.
- **Les signets** font les titres, leurs niveaux et le découpage en une note par chapitre.
- **Un compte des mots**, page par page, de ce que le résultat a perdu.

Cela vient de leur documentation, lue en décembre 2026 : les trois n'ont pas été mesurés l'un
contre l'autre.

## Développement

```
pip install -r requirements-dev.txt
python -m pytest
```

Les tests fabriquent leurs propres PDF et simulent les modèles. pymupdf4llm et PyMuPDF sont
fixés à la version testée : une nouvelle version change le texte, elle n'entre qu'après une
comparaison avec `bench/replay.py` ([`bench/README.fr.md`](bench/README.fr.md)).

## Licence

MIT. Ses dépendances, pymupdf4llm et PyMuPDF, sont sous licence AGPL (ou sous licence
commerciale d'Artifex). Les images de `docs/images` reproduisent des pages de *University
Physics Volume 1*, d'OpenStax, sous licence CC BY 4.0.
