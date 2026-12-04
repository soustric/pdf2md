[English version](README.md)

# pdf2md

Convertit un PDF de documentation en un dossier de notes Markdown : un fichier par
chapitre, les figures à leur place, les titres du document d'origine. Le but est de
pouvoir chercher dans une aide ou un guide depuis Obsidian, pas de reproduire sa mise
en page.

L'outil est un seul fichier, `pdf2md.py`. Il sert de la même façon sous Linux et sous
Windows, à la main ou appelé par un agent (Claude Code, OpenCode).

## Le principe

1. **Le texte est lu dans le PDF**, par [pymupdf4llm](https://pymupdf.readthedocs.io/en/latest/pymupdf4llm/).
   C'est exact et rapide : 126 pages en moins d'une minute, sans modèle ni carte graphique.
2. **Les signets du PDF font la structure.** Ils donnent les titres, leur niveau et le
   découpage en fichiers. Ce que la mise en page prend pour un titre sans qu'un signet le
   confirme (« Note: », une légende, une étape numérotée) est ramené en gras.
3. **Un modèle de vision ne lit que ce qui en a besoin**, par Ollama :
   - une formule détectée — les formules d'un PDF sont souvent des dessins, sans texte :
     la lecture directe n'en garde que le numéro « (4.1) ». Chaque formule est découpée
     et lue seule ; le texte de la page reste celui du PDF ;
   - une page sans texte, c'est-à-dire un scan : une grande image avec au plus quelques
     caractères (un numéro de page), ou un dessin sans texte.

   Une page qui ne porte que quelques mots sans image (« Part II ») garde son texte, et
   une page blanche est seulement signalée, même citée dans `--ocr-pages` : ni l'une ni
   l'autre n'occupe le modèle.
   Les symboles mathématiques écrits dans le texte du PDF (« 𝑝 », « 𝜎 ») sont rendus en
   lettres simples (« p », « σ ») : PyMuPDF les rend sinon amputés, sous la forme de
   caractères coréens.
4. **La conversion se contrôle elle-même** et dit ce qu'elle n'a pas su faire, dans la
   note d'entrée du dossier.

## Installer

Il faut Python 3.10 ou plus récent. Le plus simple est [uv](https://docs.astral.sh/uv/),
qui lit les dépendances inscrites en tête du script et n'installe rien dans le dépôt :

```
uv run pdf2md.py guide.pdf
```

Sans uv, dans un environnement virtuel :

```
# Linux
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python pdf2md.py guide.pdf

# Windows
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python pdf2md.py guide.pdf
```

Les modèles ne sont nécessaires que pour les formules et les scans :

```
ollama pull glm-ocr        # 2,7 Go — pages à formules
ollama pull qwen3.6:35b    # pages scannées
```

## Utiliser

```
pdf2md.py guide.pdf                                    # tout le document, à côté du PDF
pdf2md.py guide.pdf --ollama http://localhost:11434    # avec les modèles d'un serveur Ollama
pdf2md.py guide.pdf --level 2                          # un fichier par section « 2.1 »
pdf2md.py guide.pdf --pages 1-40 -o essai              # un extrait, ailleurs
pdf2md.py guide.pdf --ocr no                           # sans aucun modèle
pdf2md.py guide.pdf --ocr-pages 60-61                  # relire ces pages par le modèle
pdf2md.py guide.pdf --api openrouter --formula-model thinkingmachines/inkling-2-mini
```

| Option | Rôle |
| --- | --- |
| `-o`, `--output` | dossier de sortie ; par défaut un dossier au nom du PDF, à côté de lui |
| `--level N` | niveau de signet qui ouvre un nouveau fichier (défaut 1 : un fichier par chapitre) |
| `--pages 1-40,78` | pages à convertir |
| `--ocr auto\|no` | `auto` : un modèle lit les pages à formules et les pages sans texte ; `no` : jamais |
| `--ocr-pages 60-61` | pages à soumettre entières au modèle des formules, même sans formule détectée ; erreur si aucune n'est convertie |
| `--tables zones\|pdf` | `zones` (défaut) : le modèle relit seuls les tableaux qui portent des formules ; `pdf` : jamais |
| `--formulas zones\|page` | `zones` (défaut) : le modèle lit chaque formule seule ; `page` : il relit la page entière |
| `--ollama URL` | serveur Ollama (défaut : `$OLLAMA_HOST`, sinon `http://localhost:11434`) |
| `--api SERVICE\|URL` | lit par un service distant plutôt que par Ollama : `openrouter`, `scaleway`, `opencode`, ou l'adresse d'une API compatible OpenAI |
| `--formula-model` | défaut `glm-ocr` avec Ollama ; à nommer avec `--api` |
| `--scan-model` | défaut `qwen3.6:35b` avec Ollama ; à nommer avec `--api` |
| `--dpi` | résolution des figures et des pages soumises au modèle (défaut 150, au plus 600) |
| `--overwrite` | réécrit par-dessus un dossier existant |
| `--review DIR` | écrit dans ce dossier `report.json` et `review.html` ; à choisir hors d'un coffre synchronisé |
| `--cache DIR` | où garder les lectures des modèles (défaut : `$PDF2MD_CACHE`, sinon `~/.cache/pdf2md`) |
| `--no-cache` | ni reprendre ni garder de lecture |

Les noms français des options, d'avant la 0.9.0 (`--sortie`, `--niveau`, `--pages-ocr`,
`--formules`, `--tableaux`, `--modele-formules`, `--modele-scan`, `--ecraser`, `--revue`,
`--sans-cache`, et `--ocr non`), sont encore acceptés mais dépréciés : ils n'apparaissent
plus dans `--help`, et chaque emploi écrit sur la sortie d'erreur une ligne qui nomme son
remplaçant anglais.

Code de retour : `0` converti, `1` erreur, `2` converti mais des pages n'ont pas été lues, `130` conversion interrompue (Ctrl-C).
Une erreur de ligne de commande (argument manquant ou invalide) sort avec le code `1` ; le code `2`
reste réservé aux pages non lues.

La sortie standard ne porte que la progression et le compte rendu ; les messages de
pymupdf4llm vont sur la sortie d'erreur. Depuis la 0.9.0, les messages de l'outil sont en
anglais.

Pendant la lecture par un modèle, qui peut durer des heures sur un PDF scanné, chaque page
est annoncée, puis sa durée et une estimation du temps restant, tirée des pages déjà lues
par le même modèle.

Si Ollama ne répond pas, la conversion va au bout avec la lecture directe et le dit.

### Les formules, lues une à une

Sur une page où des formules sont détectées, le modèle ne reçoit pas la page : il reçoit
chaque formule, découpée à 300 dpi et entourée de blanc, et son LaTeX prend la place de
l'image de la formule dans le texte du PDF.

- **Le texte ne passe pas par le modèle** : il ne peut être ni perdu ni « corrigé ». Le
  compte rendu range ces pages à part.
- **C'est bien plus rapide** : mesuré le 03/12/2026 avec `glm-ocr` sur quatre pages d'un
  manuel technique (23 formules), 68 s contre 488 s en pages entières.
- **La justesse est comparable** sur les formules contrôlées à l'image, à condition
  d'entourer la découpe de blanc : serrée contre le bord, `glm-ocr` écrit « V » pour
  « ∇ » ou brise un « \times ». Une racine reste mal fermée dans les deux cas.
- **Les mots d'une formule retrouvent leurs espaces** : `glm-ocr` écrit `\mathrm {i f} V`,
  qui s'affiche « ifV ». Une espace est rendue autour d'un mot en minuscules et avant une
  remarque entre parenthèses (« = 0 (Arrhenius) »), sauf dans un indice, un exposant ou
  après un nom de fonction.
- **Les formules s'affichent comme imprimées** : dans un tableau, MathJax compose chaque
  cellule en style texte, les bornes d'une somme à côté d'elle et les fractions petites ;
  chaque cellule d'un tableau qui porte une somme, une intégrale ou une fraction reçoit
  `\displaystyle`. Une flèche longue sur une seule lettre (`\overrightarrow{p}`) déborde
  sur le « d » qui la précède et devient `\vec{p}`, séparée d'un « d » différentiel par
  une espace fine.
- **Le texte pris dans une zone de formule reste celui du PDF** : la mise en page range
  parfois une ligne de phrase dans la zone de la formule qui la suit (« Now, we can sum all
  torques … of all external forces in a new reference frame: »). La zone est découpée à ces
  lignes : elles viennent du texte du PDF, et seules les formules entre elles vont au modèle.
  Ces lignes comptent aussi dans le contrôle des mots : une ligne perdue ainsi est signalée.
  Une formule écrite dans une telle ligne reste telle que le PDF la donne, sans LaTeX.
- **Repli** : une formule illisible, tronquée ou sans place dans le texte fait soumettre
  la page entière au modèle, et le compte rendu le dit.
- **Ce que les zones ne voient pas** : une formule en ligne que la mise en page n'a pas
  détectée. `--ocr-pages` soumet la page entière ; `--formulas page` revient à l'ancien
  comportement pour tout le document.

### Les tableaux réunis à tort

La mise en page prend souvent pour un seul tableau plusieurs tableaux qui se suivent : dans
le manuel des données d'entrée d'un solveur, deux cartes de mots-clés et la liste de
variables qui les suit. La lecture directe en sort hachée (« DESCRIPTIO | N », « ation of
state I »).

- **Les traits de la page disent où chaque tableau commence.** Une boîte qui porte plusieurs
  grilles tracées est découpée : chaque grille devient un tableau, dont les colonnes sont
  ses traits verticaux, et le texte sans trait qui les sépare ou les suit devient un tableau
  à deux colonnes (nom, description), que sépare un blanc vertical.
- **Aucun modèle n'intervient** : les mots sont ceux du PDF, rangés d'après leur position.
- **Cellules étendues** : un tableau Markdown ne sait pas étendre une cellule sur deux
  colonnes. Quand le corps d'une carte étend les siennes (cinq variables sous dix
  numéros), le tableau prend les colonnes du corps et l'en-tête dit l'étendue :
  « 1–2 », « 3–4 ».
- **Garde-fou** : la séparation n'est gardée que si elle rend au moins autant de mots du PDF
  que le tableau réuni, et pas moins de nombres. Sinon le tableau reste tel que lu.
- Mesuré le 04/12/2026 sur 61 pages d'un manuel technique, sans modèle : 19 boîtes sur 53
  réunissaient plusieurs tableaux ; après séparation, 86 tableaux au lieu de 53, et 88 mots
  du PDF absents au lieu de 259, aucune page n'en perdant.

### Les tableaux à formules

La lecture directe rend juste un tableau de mots, mais aplatit ce qu'une cellule porte de
mathématique : « ωCvof product », « υr= υ<br>υ0 ». Un tableau qui porte des symboles est
donc découpé et relu seul par le modèle des formules, comme une formule.

- **Seuls ces tableaux-là sont relus.** Un tableau de mots (les cartes de mots-clés d'un
  manuel de solveur) reste celui du PDF, sans appel au modèle.
- **La lecture du modèle ne remplace le tableau du PDF que si elle passe trois contrôles** ;
  sinon le tableau du PDF reste, et le compte rendu dit pourquoi :
  - *la forme* : même nombre de lignes et de colonnes. Un modèle peut glisser une cellule
    d'une ligne à l'autre, ou omettre une ligne, sans que le compte des mots le voie ;
  - *les nombres* : aucun nombre du PDF ne doit manquer. Dans un tableau de valeurs,
    « 4.2788 » lu pour « .42788 » ne coûte qu'un mot sur deux cents ;
  - *les mots* : au plus 10 % de perdus, mesurés contre les mots que le PDF porte dans
    la boîte du tableau — pas contre la lecture directe, qui colle des mots
    (« ParameterZin ») et garde les coupures de fin de ligne.
- Un tableau rendu en HTML (`glm-ocr`) est réécrit en Markdown ; une cellule fusionnée
  le fait refuser.
- Mesuré le 04/12/2026 sur 61 pages d'un manuel technique avec Mistral (Scaleway), après
  séparation des tableaux réunis : un tableau relu sur 12 pages, 2 lectures refusées
  (une ligne omise, une forme différente), et « ωCvof product » devient
  « $\omega C_{v}$ of product ».
- `--tables pdf` laisse tous les tableaux tels que lus dans le PDF.

### Revoir les pages signalées

`--review DIR` écrit, dans un dossier à part :

- `report.json` — le compte rendu pour un programme : version, code de sortie, fichiers
  écrits, pages non lues, et pour chaque page son lecteur (`pdf`, un modèle, ou la
  mention qu'elle n'a pas été lue), la raison, les notes, les mots du PDF absents et les
  fichiers où elle figure ;
- `review.html` — chaque page signalée (lue par un modèle, non lue, ou portant une note),
  son image à côté du texte converti, avec ses notes et ses mots absents. C'est le moyen
  de voir ce qu'aucun compte de mots ne voit : une racine mal fermée, un signe perdu ;
- `pages/` — les images de ces pages, à 110 dpi.

Les formules de la page de revue s'affichent si le navigateur atteint MathJax (jsDelivr) ;
sinon leur LaTeX reste lisible tel quel. Rien n'est envoyé : le navigateur ne fait que
charger le script.

Ce dossier ne doit pas être dans un coffre synchronisé : les images de pages s'y
répandraient sur tous les appareils. Les fichiers qu'il contient déjà sous ces noms sont
réécrits.

### Reprendre une conversion

Rien n'est écrit dans le dossier de sortie avant la fin. Chaque lecture réussie d'un modèle
est donc gardée à part, dans le cache : une conversion interrompue (Ctrl-C, arrêt du
serveur, quota épuisé) se relance avec la même commande et reprend les pages déjà lues,
sans appel au modèle. La progression les annonce.

- Une lecture est reprise si la page rend la même image (même PDF, même `--dpi`), pour le
  même modèle, à la même adresse (`--ollama` ou `--api`) et avec la même consigne.
  Changer l'un d'eux relit la page.
- Le cache n'est jamais dans le dossier de sortie, qui peut être un coffre synchronisé.
  Il ne garde que du texte, quelques kilo-octets par page, et rien ne le vide : il se
  supprime à la main.
- Un échec n'est pas gardé : une page refusée ou interrompue sera relue.

### Par un service distant

`--api` remplace Ollama par un service qui parle l'API d'OpenAI (`/chat/completions`).
**Les pages lues par un modèle quittent alors la machine**, sous forme d'images : l'outil
le rappelle au lancement. Les pages lues directement dans le PDF, elles, ne sont jamais
envoyées.

| `--api` | Adresse | Variable qui porte la clé |
| --- | --- | --- |
| `openrouter` | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |
| `scaleway` | `https://api.scaleway.ai/v1` | `SCW_SECRET_KEY` |
| `opencode` | `https://opencode.ai/zen/v1` | `OPENCODE_API_KEY` |
| une adresse | telle quelle | `PDF2MD_API_KEY`, facultative |

```
export OPENROUTER_API_KEY=…
pdf2md.py guide.pdf --api openrouter --formula-model thinkingmachines/inkling-2-mini
pdf2md.py guide.pdf --api http://localhost:11434/v1 --scan-model qwen3.6:35b
```

- La clé ne se donne que par l'environnement : en argument, elle se lirait dans la liste
  des processus.
- Les modèles par défaut sont ceux d'Ollama : avec `--api`, il faut en nommer un, sous le
  nom que lui donne le service. Un seul nommé vaut pour les formules et pour les scans.
- Le modèle doit accepter une image ; chez OpenCode, seuls ceux servis par
  `/chat/completions` conviennent.
- Le raisonnement est coupé (`reasoning_effort: none`) : sans cela, un modèle qui raisonne
  dépense sa réponse à réfléchir et rend une page vide. Un champ qu'un modèle refuse (400)
  est retiré et la page redemandée.
- `lightonocr-3-0.8b`, chez Scaleway, attend la page sous une autre forme (`file`) : il
  n'est pas utilisable par `--api`.
- Un refus passager (429, 5xx) est redemandé quatre fois, en respectant `Retry-After`.
  Une clé refusée ou un crédit épuisé (401, 402, 403) arrête la lecture : les pages
  restantes gardent le texte du PDF, comme lorsqu'Ollama ne répond pas. Il en va de même
  d'un quota épuisé, arrêté sans attendre, et d'un 429 qui dure malgré les quatre demandes :
  chaque page restante coûterait sinon les mêmes attentes pour le même refus.
- Les formules qu'un modèle délimite par `\( … \)` ou `\[ … \]` sont réécrites en `$ … $` et
  `$$ … $$`, seules formes qu'Obsidian affiche. Cela vaut aussi pour Ollama.
- Les garde-fous sont les mêmes qu'avec Ollama : lecture rejetée au-delà de 10 % de mots
  perdus, pages lues par un modèle signalées dans le compte rendu.

## Ce qui est produit

```
guide/
  guide.md                         note d'entrée : sommaire lié, compte rendu de conversion
  1 - Chapter 1 Introduction.md
  2 - Chapter 2 Steady-State.md
  images/
    guide-p0021-16.png             page 21, 16ᵉ boîte de la page
```

Depuis la 0.9.0, ce que l'outil écrit dans les notes (titres de la note d'entrée, compte
rendu) est en anglais.

- La note d'entrée porte le nom du dossier. Si une section devait porter le même nom
  (un PDF `3 - Installation.pdf` dont la 3ᵉ section est « Installation »), la section
  prend un suffixe plutôt que d'être écrasée.
- Le résultat reste **là où la conversion a eu lieu**. Le ranger ailleurs est une autre
  opération : le dossier se déplace d'un bloc, ses liens sont relatifs.
- Chaque fichier commence par le titre de son signet ; les sous-titres sont comptés à
  partir de lui.
- `<!-- p. 78 -->` marque chaque changement de page du PDF. Invisible à la lecture dans
  Obsidian, il permet de retrouver la page d'origine.
- Les en-têtes et pieds de page répétés ne sont pas repris.
- L'outil **ne supprime jamais rien** dans le dossier de sortie, même avec `--overwrite` :
  le dossier peut se trouver dans un coffre synchronisé, où une suppression faite hors
  d'Obsidian peut être défaite par un autre appareil. Après une reconversion avec un
  autre `--level`, les fichiers de l'ancien découpage restent donc à côté des nouveaux.

## La méthode

1. **Convertir.** Sur un gros document, essayer d'abord un extrait (`--pages 1-30 -o essai`).
2. **Lire la section « Conversion » de la note d'entrée.** Elle liste :
   - les pages lues par un modèle — **à relire en priorité**, un modèle peut se tromper
     sans le signaler ;
   - les pages où des mots du PDF sont absents du texte converti, avec ces mots ;
   - les signets dont le titre n'a pas été retrouvé dans la page ;
   - les pages non lues ;
   - les pages dont le texte a été repris tel quel : la lecture directe avait pris leur
     ligne unique pour un pied de page ;
   - les liens vers une figure inexistante qu'un modèle avait écrits, et qui ont été
     retirés ;
   - les pages blanches.
3. **Relire les pages signalées** en regard du PDF, et corriger à la main.
4. **Ranger** le dossier là où il doit vivre.

### Ce que le compte rendu ne dit pas

Le contrôle compare les mots de chaque page du PDF à ceux du texte converti. Il voit un
mot perdu, coupé (« TGRAD-MAG ») ou collé à son voisin. Il ne voit pas :

- **une page scannée** : il n'y a pas de texte auquel comparer, donc aucun contrôle ;
- **un symbole de formule** : il n'est pas dans le texte du PDF ;
- **un tableau mal découpé** dont tous les mots sont présents ;
- **une figure manquante ou mal placée**.

## Les modèles, mesurés

Essais du 11/11/2026, Ollama sur un processeur graphique intégré.

| Cas | Modèle | Durée | Constat |
| --- | --- | --- | --- |
| page à formules | `glm-ocr` | 30 s, 2 min au premier appel | LaTeX juste, numéros d'équation gardés |
| page scannée | `qwen3.6:35b` | 5 à 6 min | texte, titres et tableaux justes ; **a inventé une fin de phrase là où le scan était masqué**, y compris avec la consigne de ne rien compléter |
| page scannée | `glm-ocr` | ≈ 4 min | plus rapide, mais fautes répétées (« mémoisés ») et valeurs perdues |

`deepseek-ocr` a échoué sur deux pages sur trois et n'est pas retenu.

Une page rendue à 150 dpi coûte près de 2 800 jetons : l'outil demande à Ollama un
contexte de 16 384 jetons, faute de quoi la réponse est tronquée avant la fin de la page.

La lecture d'un modèle sur une page à formules n'est acceptée que si elle rend au moins
90 % des mots du PDF ; sinon le texte du PDF est conservé et le compte rendu le dit.
Elle est aussi rejetée s'il y manque un seul nombre du PDF : une valeur fausse ne coûte
qu'un mot, et passerait sous ce seuil.
Une lettre grecque écrite en LaTeX (`\rho`) vaut celle que porte le PDF (« ρ ») : sans
cela, une page chargée de symboles était rejetée à tort (17 % de « mots perdus » sur une
page d'un manuel technique, 6 % depuis la 0.3.1).

## Le banc d'essai des formules

Le garde-fou compte des mots : il ne voit ni une racine mal fermée, ni un point ajouté sur
un symbole, ni un signe perdu — trois fautes relevées le 03/12/2026 sur des lectures que
rien ne signalait. `bench/bench.py` juge un modèle sur les formules elles-mêmes, contre des
références relues une fois.

```
bench/bench.py seed NOM guide.pdf --pages 19,53     # lit les formules, écrit bench/references/NOM.json
bench/bench.py review NOM -o review.html            # chaque formule du PDF à côté de sa référence
bench/bench.py measure NOM --model glm-ocr          # formules justes, écarts, durée
bench/bench.py measure NOM --formulas page --api scaleway --model mistral-small-3.2-24b-instruct-2506
```

- Une référence fausse se corrige à la main dans `bench/references/NOM.json`, puis se
  marque `"reviewed": true`. Tant qu'elle ne l'est pas, la mesure le rappelle : amorcée par
  un modèle, une référence non relue ne juge que la ressemblance à ce modèle.
- Deux formules sont tenues pour égales quand elles ne diffèrent que par le style
  (`\mathrm`, `\left`, espacements, accolades superflues, `\overline` pour `\bar`).
  Sinon la mesure dit l'écart : « `\nabla` » → « `V` ».
- Limite : deux écritures d'une même structure (`cases` contre `array`, une équation en
  deux blocs) comptent comme un écart alors qu'elles s'affichent pareil. Le détail
  permet d'en juger.
- La référence fournie dans `bench/references/`, `openstax-physics-1`, porte 29 formules
  de 10 pages de *University Physics Volume 1* (OpenStax, CC BY 4.0 ; accès libre sur
  https://openstax.org/books/university-physics-volume-1). Le PDF n'est pas dans le dépôt :
  le télécharger depuis l'adresse `source` de la référence dans `bench/local/`, ou passer
  `--pdf`.
  Les références tirées de documents qui ne peuvent pas être publiés vont dans
  `bench/local/`, que git ignore.

## Limites connues

- **Formules** : la détection repose sur le modèle de mise en page de pymupdf4llm. Une
  formule en ligne dans un paragraphe peut lui échapper — il reste « = magnitude of the
  velocity vector » sans le symbole. `--ocr-pages` soumet les pages concernées entières
  au modèle, qui est alors seul à pouvoir la rendre.
- **Tableaux** : la séparation des tableaux réunis à tort repose sur les traits de la page.
  Deux tableaux sans trait qui se suivent restent réunis, la légende du second coupée entre
  les colonnes. Une cellule étendue ailleurs que dans tout le corps du tableau (une seule
  ligne qui couvre deux colonnes) est rangée dans l'une des deux, l'autre restant vide.
- **Scans** : les figures d'une page scannée ne sont pas extraites, seul le texte l'est.
- **PDF sans signets** : un seul fichier, avec les titres que la mise en page laisse
  deviner. Il en va de même pour un extrait dont aucune page ne porte de signet ; le
  compte rendu le distingue d'un PDF qui n'en a aucun, et le fichier porte un autre nom.
- **Table des matières imprimée** : elle est convertie comme le reste, et répond donc à
  toutes les recherches. La note d'entrée la remplace : ce fichier peut être écarté.

## Dans un coffre Obsidian

- Convertir par le chemin que voit le client Obsidian : si le coffre est accessible par
  deux chemins (un partage et le disque qui le porte, par exemple), Obsidian peut ne pas
  voir ce qui est écrit par l'autre.
- Rendre les fichiers au compte sous lequel tourne Obsidian (par exemple `chown -R`), pour
  qu'il puisse les modifier.
- Dans un coffre synchronisé, vérifier la remontée, et déplacer par Obsidian, pas par le
  système de fichiers.

## Développer

```
pip install -r requirements-dev.txt
python -m pytest
```

Les essais fabriquent leur PDF : aucun document réel n'est requis, ni Ollama, ni clé —
le service distant est simulé par un serveur local.

## Licence

pdf2md est publié sous [licence MIT](LICENSE).

Ses dépendances pymupdf4llm et PyMuPDF sont sous licence AGPL (ou sous licence commerciale
d'Artifex) : leurs conditions s'appliquent à elles, et à ce qui est distribué avec elles.
