[Version française](details.fr.md)

# pdf2md in detail

[`README.md`](../README.md) says what pdf2md does and how to run it. This page gives each rule
it applies, with its limits, what was measured of the remote services, and what the report
holds.

## What the direct reading mends

- `<!-- p. 78 -->` marks each page of the PDF, to find the original. When a sentence runs on
  from one page to the next, the marker ends the line it cuts, so that the paragraph stays one.
- Some fonts do not say in the PDF which characters they draw, or say it wrong: those of the 3B2
  typesetter only number their glyphs (a whole book read "����"), and the symbols of WordPerfect
  read as the key they stand on ("≥ 0.5" as "$ 0.5"). Their characters are given back from a table of
  signs, each checked on a page of two books; a sign the table does not hold is written "�", never
  guessed. The PDF is not changed, nor are the images of its pages.
- A PDF that Acrobat makes from Word may give each mathematical letter twice, and a letter inside a
  word as the first one of that word: "𝑣𝑏𝑙" read "vvbbbb". Each letter is read once. Where one letter is
  given for two signs of a font, the sign that breaks the order of the font, which is that of the
  alphabet, is read as the letter of its place, and the report names the letters read so. Where too few
  letters show that order, what the PDF gives is kept: "vbb" would stay, without a word.
- Word may also give the signs of a formula as spaces: "0.015" and "0.012" both read "0.01". Such a sign is
  read in the table that the font itself holds, where it agrees with the PDF on the other signs. A letter
  the font does not name is read by its place, as above. What neither of them tells is lost, without a word.
- The font of Elsevier's articles gives the bar of a root as the accents of a letter ("√b̅̅̅"). It is read as
  that bar, and does not stay in the text.
- A paragraph the layout cut in two within a page, where a line holds taller marks such as
  the arrows of vectors, is whole again when its first part stops without ending its sentence
  and the second goes on with a small letter, right below it.
- Words a tight justification glued together ("asimultaneouspair": a PDF made by TeX writes
  no space character, it only moves the next word along) are cut apart where the PDF leaves
  a gap between them.
- Text that follows a subscript set lower at the start of a line ("D" then "AB") is marked
  superscript by MuPDF, and the direct reading glues its words
  ("<sup>becausethesetwovectorshavedifferentdirections</sup>"). Set as large as the text of the
  page and on the baseline of its line, it is text again, with the spaces of the PDF. A
  superscript proper is smaller, and stays one.
- A formula set inside a paragraph in a math font (STIX, those of TeX, MathTime…) is written in
  LaTeX between dollars, rebuilt from the characters and strokes of the PDF: indices and
  exponents, accents (the arrow of a vector, a bar, a dot), fractions and radicals, Greek
  letters and the styles of math alphabets, as in `$\vec{\mathbf{D}}_{AB}$` or
  `$\bar{v}=\frac{\Delta x}{\Delta t}$`. A radical holds all that its bar covers, fractions
  included, and a fraction the radicals set above or below its rule (`$\sqrt{\frac{F_{T}}{\mu}}$`,
  `$\frac{1}{\sqrt{3}}$`). A letter in the italic of the text that carries an
  index is one too, in a paragraph that holds a math font (`$\frac{1}{2}m_{1}v_{1}^{2}$`). The
  script of a script, smaller again and off the line of the first, hangs on it (`$e_{V_{0}}$`,
  `$x^{p^{n}}$`): the exponent of an exponent, which stands halfway to the line above, stays
  on its own line. A letter keeps its index and its exponent when they stand one above the
  other (`$S_{ij}^{n+1}$`), and the index that Word slides under a letter that leans
  (`$\sigma_{y}$`). A script goes on past its own index (`$e^{-c|v_{r}|}$`). An accent is that of
  what the page draws it over, a letter or several (`$\widehat{\mathbf{x}'}$`), wherever the text of the PDF
  sets it: TeX writes the arrow of `$\vec{n}$` before the letter, Word the dot of `$\dot{\varepsilon}_{0}$` after
  the index, and a wide bar is a row of pieces that follows all it covers. Where no formula can be
  written, each accent follows its letter: "T̅gas". The stroke TeX draws through the "=" of "≠" goes back
  to it, in a table too. The bar of a letter is often a stroke that no character tells: it is read with
  what it covers (`$\bar{\varepsilon}_{p}$`, `$\overline{\sigma_{h}}$`), and the letters around it tell it from
  the rule of a fraction. In a title or a table, where the direct reading strikes the letter ("~~σ~~"), it is
  written over it: "σ̄". The bar drawn under a vector is read too, with what it covers (`$\underline{V}_{i}$`,
  `$\underline{f_{i}}_{0}$`): a denominator hangs from the rule of a fraction, and nothing from a bar. Since a
  text is underlined as well, this holds for letters in a math font, or for one letter in italic or in bold, or
  the null vector "0", alone over its bar. A slanted fraction, "1⁄2", goes in one piece with its index or
  exponent (`$\varepsilon^{n+1/2}$`). A number or a Greek letter alone stays text, a dollar sign of the text is
  escaped (`\$5`), and a formula that would leave a character of its own in the text, whose fraction lost
  one to another formula, or whose bar covers only a part of an index, stays text, as the PDF gives it.
- A formula is delimited so that a Markdown reader takes it for one. Valid LaTeX between two
  dollars is not enough for Obsidian, and each of these was checked against its rendering:
  a formula that closes a bracket the text opened ("[time]⁻¹" read `[time $]^{-1}$`) gives
  the bracket back to the text, `[time]$^{-1}$`; a formula set in a line writes its star
  `\ast`, the same sign, since a star of the text would pair with it as the two marks of an
  emphasis; an underscore inside a word ("INITIAL_STRESS") pairs the same way with the one of
  an index, so in a paragraph, or a cell of a table, that holds a formula with an index, the
  underscores inside the words of the text are escaped (`INITIAL\_STRESS`). Everywhere else
  they stay bare: a search reads the file, not what it displays, and "MAT_024" is still found
  as typed — but not in those paragraphs. A formula a model writes with a space inside its
  dollars (`$ \alpha_{11} $`) loses the space, when what stands between them is a formula and
  not words. Code, displayed formulas and the text of pictures are left as they are.
- An underscore LaTeX draws as a rule rather than a character, which the direct reading takes
  for a strikethrough ("linear ~~e~~ lastic"), is put back: "linear_elastic".
- The hyphen between two numbers a line break parts ("pp. 451-" then "465") is not the cut of a
  word: the direct reading drops it ("451465"), and it is put back. Where the page also prints
  the run-together number whole, nothing says which is which: the text stays as read, and the
  report names the two numbers as missing.
- The title of a bookmark is written so that it displays letter for letter: "*KEY_010/*KEY_NAME"
  keeps its asterisks, in its heading and in the contents, instead of turning italic.
- A heading set at the start of its paragraph ("4.1.7 OBSOLETE ALLOYS – Table 4.1.7
  includes…") takes its bookmark just before that paragraph, which stays whole.
- Running headers and footers keep the proven rules: exact recurrence on at least three pages,
  a number following the PDF page with the same offset on at least three pages, page numbers,
  and the current section's name. Explicit non-linear folios in margins are also recognized.
  Numbered lines removed by the page-offset rule are flagged for review, without a keyword
  blacklist. Every occurrence is recorded in `report.json` with `--review`; Markdown summaries
  are grouped by reason, not written as one note per page.
- Code listings (text in a monospaced font) stay in code blocks, line by line, even where
  the layout took some of their lines for list items, a listing whose columns line up for a
  table, or a short one for a picture. A box all in a monospaced font is code, its lines
  given whole and its spaces kept; the dots that stand for lines left out may be in another
  font. A picture is code only if nothing is drawn there but straight rules: a curve among
  monospaced labels stays a figure. A line of a listing the layout took for a heading is code
  where it stands against a code block; elsewhere a heading in a monospaced font stays a
  heading. A listing that holds a formula in another font is left
  as the layout gave it.
- In a table, the words the direct reading runs together ("seeRemark"), cuts at a column
  ("|Card 2.T|his card is r|equired.|") or leaves hyphenated across the lines of a cell are
  mended against the words the PDF gives there. A row whose cells hold several lines is rebuilt
  from the lines of the PDF it is made of: a sentence in one cell, a row of values in its columns.
  A value centred over two columns and cut at their boundary ("|6|.5|") is whole again in the
  first.

## How models are used

- **Formulas** are cropped and read one by one. A formula that cannot be read sends the
  whole page to the model instead. A reading that lacks words, digits or symbols (Greek
  letters, primes, dots, bars over or under a letter, even drawn as strokes, partials, signs) the PDF
  prints in the formula's zone (a lost term or line, a misread letter, a table taken for a formula), or whose
  roots do not end where the PDF ends their bars and cannot be put right, is read again at
  150 dpi, then at 400 dpi, and the reading that lacks least is kept; one that
  still lacks something is flagged for review, in the report and by a `<!-- pdf2md: … -->`
  comment just before the formula, which says how many of the printed digits are lacking, and
  what a root leaves out or takes in. The bar of a root says what it covers: each letter and
  digit is counted with the number of bars above it in the PDF, of roots around it in the
  reading, and one that changed sides was moved ("√(a/b) c" for "√(a/b c)"). A sign that
  changed sides is seen too. A root that ends too early, or on the wrong side of a bracket, is put
  right without the model: it is ended where it holds exactly the letters, digits and signs its bar
  covers, and the report says what was moved. Where there is no such place (a letter misread, a bar
  not recognised), where two would do, or where the root holds more than its bar covers, it is left
  as it was read.
  What the PDF prints beside a formula, in the same zone, stays the PDF's: a label
  ("where", "EQ.0.0:") the model dropped is put back, and a sentence it wrote in the formula
  as run-together letters comes back in the PDF's words. A line of text the page already
  gives is neither looked for in the reading nor repeated in it; between two formulas the
  layout boxed together, it goes back between them. A line of text the layout took for a
  formula ("EQ.2.0: Linear hardening") is the PDF's, without a model. A
  reading that still loses a sentence sends the whole page to the model.
- **Tables** that carry formulas are reread by the formula model: a Greek letter next to an
  operator or set in italics counts, not one that names a quantity (ω for a density in a table
  of values). The reading replaces the
  PDF's table only if it has the same shape, every number of the PDF, loses at most 10 % of
  its words, and has a demonstrable row/column alignment. A proven permutation, an ambiguous
  spatial alternative, and incompatible cell content or notation keep the whole reading from
  replacing the PDF, with distinct notes. Only the two spatial refusals veto every fallback row;
  incompatible cells are refused individually. Failing that, its rows with formulas replace the
  PDF's one by one, each matched by a unique normalized first-cell key, or a unique second-cell
  key when the first cell is empty in both readings. It must have as many cells and keep the
  words of its row. A cache row that merges a native row and the following blank-first-cell
  continuation replaces both only when their combined cells pass the same checks; otherwise the
  ordinary one-row checks apply, without duplicating a flattened continuation. Added prose,
  unknown commands, and changes to recognized mathematical operators are refused. Paired prose
  apostrophes, full-width relation signs, evidenced line-break hyphenation, and the recognized
  `\circ`, `\dots`, `\ln` and `\sin` writings are compared by meaning, without hiding a prime elsewhere
  in the cell. A native superscript en dash is counted as a bar and is canonicalized only when
  the other reading has a matching `\bar`/`\overline`; `-` and `−` superscripts are not repaired.
  A cell read with the characters of the PDF but without its indices and exponents ("3.0×104" for
  "3.0 × 10⁴") is given those of the PDF.
  A clipped uppercase header is completed only in the header row, with an exact
  suffix, a one-or-two-letter capital prefix, and PDF words that contain the completed word but
  not the clipped fragment; without that counter evidence, the completion remains refused.
  This is not a complete LaTeX semantic proof or a general spelling correction: symbol counters
  do not establish operator order, and fraction or layout structures outside the recognized
  checks remain a review limit, not a guarantee of fidelity.
- **The roots of a table, and of a page read whole,** are checked too, against the bars of the
  table or of the page. Each root is given a bar that covers what it holds, and each bar is given
  once. A root left without one is ended where it holds exactly what a bar left without a root
  covers, if no other could be meant for that bar, and the report says what was moved. Otherwise it
  is flagged, in the report and by a comment before its paragraph or its table, when the letters
  such a bar covers stand just after the root in the reading, or when the PDF prints just past the
  bar letters the root holds ("√(3F)" for "√3 F"). A root without a bar for another reason (a bar
  not recognised, a letter misread) is not flagged.
- **An exponent or an index closed before its slash,** `x^{n+1}/2` for `x^{n+1/2}`, is looked for in every
  formula a model reads, alone, in a table or on a page read whole. The PDF tells the two apart: the signs of
  a script are of one size, off the line of the sign that carries them. The script is closed where the PDF ends
  it when the PDF prints more scripts with these very signs, before the slash and after it, than the reading
  holds, and none of these slashes on the line; the report says which. It is flagged instead, and a formula read
  alone is read again, when the PDF prints both, when a sum stands above or below a slanted slash ("k−1⁄k": it
  does not say that all of "k−1" is divided), or when an index, an exponent or a prime comes next.
- **A sum that a slanted slash divides,** "k−1⁄k" in an exponent or an index, is written between parentheses where a
  model leaves them out, `x^{(k-1)/k}` for `x^{k-1/k}`: the slant tells what is divided, all that stands above the
  line of the slash, and by what. The report says which sum it was. The script has to hold the very signs the PDF
  prints. It is flagged instead, and a formula read alone is read again, when the PDF prints these signs both
  ways, or when a prime follows the sum under the slash.
- **A formula that MathJax refuses,** whose LaTeX Obsidian then shows as it is, is looked for in all that a model
  reads, scans included. A term given two exponents or two indices keeps both, `{x^{a}}^{b}` for `x^{a}^{b}`, and the
  report says so. A `\left(` or a `\right)` without the other becomes a plain bracket, without a word when
  the formula holds as many opening brackets as closing ones. A formula that lacks something to be whole, a
  bracket, a brace, the end of an array, is read again if it is read alone; if no reading is whole, it is closed so
  that it shows, and flagged. A command that MathJax does not know is not looked for.
- **Tables merged by the layout** are split along the ruling lines of the page, without a
  model.
- **A table drawn with rules** that the direct reading does not write cell for cell is written
  again as its rules cut it: a row is what the rules close, whatever its lines of text ("ALIAS
  or" over "RE" is one cell of a keyword card), and a card of one row is a table of one row,
  its empty fields included. Only the cutting changes: each line of a cell stays the one the
  direct reading wrote, with its bold and its scripts, and a table one line of which it did
  not write (a formula set in LaTeX, words run together, a sign set apart) is left as read. Where the lines of
  several cells of a row fall on the same lines, in a grid that rules no row at all or over
  four lines and more that hold most of the table, each line stays a row: a table of values
  ruled on its sides only reads as before. A grid where words stand apart in a cell as columns
  do is not the table, and nothing is written from it.
- **Tables the layout took for a picture or a paragraph, or merged with what stands between
  them**: where rules draw closed cells in such a zone, it is written part by part, from top to
  bottom: each table from its rules, a list of names facing their descriptions as two columns,
  a sentence between two tables ("Card 2. The flag of the first card calls for this one.")
  as a paragraph. The words come from the PDF, so the rewriting is kept only if it loses no
  more of them than the direct reading does once its table is mended, and no number — for a
  picture, whose text the check does not otherwise count, not a single word — and the words
  of the zone are then counted like those of any table. Rows less than 8 points apart are one
  table: a header parted from its rows by a double rule stays with them. When the layout also frames the sentence alone, its words
  are that box's: the paragraph the reading wrote after the table comes back between the two
  tables. Left as they are: a figure (it has a curve or an oblique stroke), a picture whose
  cells carry formulas (the image shows them as they are set), a zone the reading wrote with
  bold, scripts, a link or a formula (the rules would not give them back), a zone with a word
  beside a table, in none of its cells, or with more than three lines of text that are not a
  list. The report still counts these.
- **A list of names facing their descriptions**, set as running text, is written as a table of
  two columns: one row for each name, the paragraphs of its description — its options — one
  to a line (`<br>`). It is known by its drawing, not by its words: two headings on a line
  ("VARIABLE", "DESCRIPTION"), a rule under the second one only, then lines that keep to the
  two columns, each name alone left of where the rule starts. It stops at the first line that
  does not (a paragraph that fills the width, a lone word that ends no name), and at the first
  one the layout holds in a table or a picture, or in a title that does not keep to the two
  columns (the layout takes a name for a title now and then); a box of the layout is taken whole
  or the list stops before it. Each cell is written as a paragraph is, from the same
  characters, so its formulas are in LaTeX (the size of the text, which tells an index from a
  letter, is read in the whole column: a cell may be one formula and nothing else); a bar is
  `\vert` in a formula and `\|` in the text, a bare one would close the cell. Limits: one name is enough, but with none there is no table
  (the end of a description alone at the top of a page stays as read); nothing is
  carried from a page to the next, and a description the page break cuts opens the next
  table with an empty name; a list the layout took for a table is left to the rules of
  tables; the table is kept only if it loses no word the boxes gave.
- **Drawn tables the conversion does not give as drawn** are counted in the report, by page,
  and their pages flagged for review: a picture or a box of text that holds a ruled grid whose
  cells carry words of the PDF, and a table that does not write as many cells as its grid
  closes. No word is missing on such a page, so the word check sees nothing there. A figure has
  rules too, its axes and its frame: it also has curves or oblique strokes, and is not counted.
  A grid needs three vertical rules: a table ruled with horizontal lines only is not measured,
  and neither is a list set in two columns without rules. A page a model read whole is not
  counted: the model wrote its tables itself.
- **What a Markdown reader would not show** is put right in the final text of each page, read from
  the PDF or by a model alike, and counted in the report. A reader drops the cells a row has
  beyond its header, which the bars of the text make ("|LAW| gives a table…"): they go back in the
  last column with their bars. A block of code or a formula a model left open would take in the
  pages that follow: it is closed with its page. Pages with unreadable characters ("�" or a
  private code) are only counted, the text of their pictures aside. The rule of a table whose
  header was written on several rows goes under the first one, without being counted: nothing is
  lost there.
- **Scanned pages** are read whole by the scan model. An answer cut before its end keeps
  what was read, but the page counts as a failed reading (exit `3`): nothing on a scan
  measures what is missing. The cut answer is cached; only another model reads it again. A
  cut answer that holds nothing leaves the page unread (exit `2`). A page more than half of
  whose text is "�", since its fonts do not say their characters, is read in the same way: without
  a model it is left unread, rather than given as converted.
- A page that has text and is read whole (fallback, `--ocr-pages`) keeps the PDF text if
  the reading loses more than 10 % of the words the PDF carries, or a single number. The
  measure is the PDF's words, not its direct reading, which writes the indices of a formula
  as a number ("v 20" for v₀²). An equation number the reading lost is put back from the PDF
  when the page has as many numbers as formulas; otherwise the report names it. A sentence
  the model wrote inside a displayed formula goes back to the text; a formula still holding
  a stray `$` is named in the report. The words of three letters or more that the reading
  holds and the page does not carry (a sentence the model invented, a paragraph read twice,
  but also the text of a figure the PDF holds as an image) are named in the report, without
  rejecting the reading. The figures extracted from the page go back where the model wrote a
  link of its own for them, if it wrote one per figure, otherwise after the line that
  preceded them in the PDF; a link that leads nowhere gives way to its text.
- **Scans with an OCR layer** (invisible text over a picture of the page) whose direct
  reading loses several words are read whole by the formula model. The layer is only an old
  reading of the image ("7" for "I"): the reading is kept unless it loses more than 10 % of
  the layer's words of three letters or more, a running head it leaves out aside; a lost
  number does not reject it. Its formulas do not count among the words the reading adds:
  the layer reads them as letters.
- Readings are cached: an interrupted conversion, run again with the same command, resumes
  without calling the model for pages already read. A cache that cannot be written (a full
  disk) is reported once, and the conversion goes on without it.

## Remote services

[`README.md`](../README.md) names the services and their keys.

- **Mistral OCR** is made for reading documents: it takes the image alone and returns its
  Markdown, at a price per page. `mistral-eu` is the address that keeps the pages in the
  European Union. Its readings go through the same checks as any model's. On the formula
  bench it reads 21 of 29 lone formulas exactly, and 23 when it is given the whole page, in 2
  to 3 seconds a page, against 26 for `glm-ocr` in 31 seconds; asked for one formula, it
  answers with the text around it when the zone holds some, and that reading is refused.
- **Scaleway**'s `lightonocr-3-0.8b` is asked with the image alone, the only request it
  accepts, but is not one to rely on here: none of 29 lone formulas on the bench, and on eight
  whole pages of the same textbook it lost 4 to 15 % of the words, numbers among them, depending
  on the resolution. Nothing measures the reading of a scan: prefer a general model there.
- **`--jobs 4`** asks four readings at once, where a service answers several: the pages are
  still worked on in order, and the result is the same. Only the first reading of each formula,
  table or page is asked ahead, so the gain depends on how many are read again: 34 s down to
  22 s on seven pages of formulas at Scaleway. A service that answers 429 wants fewer.

## The report

The "Conversion" section of the entry note lists the pages to check: those read by a
model, with the words a whole reading adds, those where PDF words are missing (with the
words), unread pages, and bookmarks not found. It also counts, by page, the drawn tables the conversion
did not give as drawn: left as pictures, written as plain text, or written with other cells than
the ruled ones; the letters of a title, a table or a paragraph left without the bar the PDF draws over them;
and what a Markdown reader would not show: rows longer than their header, code or
formulas left open, unreadable characters. Pages that lose several words (of three letters or more) are given as an
`--ocr-pages` option, to have a model read them whole in a second run; a page whose whole
reading was already rejected is not. An index the PDF sets against its letter ("DAB" for D with
the index AB) counts as a word of its own where the readings write it apart: in a formula's
LaTeX, or set in a math font or in a style of its own, but not in a table. A power stays one
number ("10⁴" counts as 104). `--review DIR` adds `review.html`, each flagged page next to its
conversion, and `report.json` for a program. The latter's `margin_lines` list records every dropped
or ambiguous margin occurrence; ambiguous lines kept in the text also flag their page for review.
The Markdown report only groups these decisions by reason. Keep that folder outside a synced vault.

The word check cannot see a formula symbol, a scanned page, or a missing figure: review
the pages read by a model against the PDF.

## Limits

- A character whose mathematical plane was cut is repaired only when its span or current-page context gives positive math-font evidence. Ambiguous Hangul/math characters are kept as printed and named in the report; unknown or custom fonts and conflicts on the same page may therefore remain unrepaired.
- A caption and a running line can have identical text, position and font. A numbered line that
  matches the page-offset rule may be dropped, but every removal is recorded in `margin_lines`
  and flagged for review. Other ambiguous numbering is kept and flagged; an exactly recurrent
  line is still dropped after three occurrences, with each removal recorded rather than silent.
- A formula inside a paragraph is rebuilt only when the paragraph holds a math font: a variable
  set alone in the italic of the text stays as the PDF text gives it, and so does a formula the
  layout takes for a picture, one the reading cannot write whole (a symbol the PDF gives no
  Unicode for), or one in a box that pymupdf4llm's own functions would not write again exactly
  as it did. `--ocr-pages` sends such a page to the model.
- A stroke drawn over or under a word of four letters or more, or longer than six times the size of its
  letters, is taken for a line of the layout, not for a bar. The arrow of a vector drawn as strokes is lost,
  without a word. So is the bar under a letter in a table; in a title, it stays an underline (`<u>V</u>`).
- In a title or a table, an accent stays where the text of the PDF sets it, and PyMuPDF drops one that is
  written alone at the end of a line.
- Nothing checks where a root ends on a scan, nor when its sign is typed without a bar ("√3"). In a
  formula read alone, two wrong roots are not seen when one leaves out the very letters the other
  takes in. In a table, or on a page read whole, a root the model left out altogether is not seen.
- A script closed before its slash is not seen on a scan, even with an OCR layer, whose signs are not where the page
  prints them; nor when one of its signs is misread, or when it holds a script of its own before the slash. The same
  holds for a sum that lacks its parentheses there, wherever the script of its own stands.
- A bracket lost or misread is not seen in a formula that MathJax accepts without it.
- Two consecutive tables without ruling lines stay merged.
- A PDF without bookmarks gives a single file.
- The figures of a scanned page are not extracted, nor are those of a page whose fonts give no
  readable text, or of a scan with an OCR layer read whole; its captions may be lost with them.
