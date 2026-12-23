[English version](README.md)

# Banc des formules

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

Chaque mesure ajoute une ligne à [`bench/results.md`](results.md), ou à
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
