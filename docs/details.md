[Version française](details.fr.md)

# pdf2md in detail

[`README.md`](../README.md) says what pdf2md does and how to run it. This page gives each rule
it applies, with its limits.

## What the direct reading mends

- `<!-- p. 78 -->` marks each page of the PDF, to find the original. When a sentence runs on
  from one page to the next, the marker ends the line it cuts, so that the paragraph stays one.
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
  `$\bar{v}=\frac{\Delta x}{\Delta t}$`. A letter in the italic of the text that carries an
  index is one too, in a paragraph that holds a math font (`$\frac{1}{2}m_{1}v_{1}^{2}$`). The
  script of a script, smaller again and off the line of the first, hangs on it (`$e_{V_{0}}$`,
  `$x^{p^{n}}$`): the exponent of an exponent, which stands halfway to the line above, stays
  on its own line. A
  number or a Greek letter alone stays text, a dollar sign of the text is escaped (`\$5`), and a
  formula that would leave a character of its own in the text stays text, as the PDF gives it.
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
  letters, primes, dots, bars, partials, signs) the PDF prints in the formula's zone (a lost term or
  line, a misread letter, a table taken for a formula) is read again at 150 dpi, then at 400 dpi, and the reading that lacks least is kept; one that
  still lacks something is flagged for review, in the report and by a `<!-- pdf2md: … -->`
  comment just before the formula, which says how many of the printed digits are lacking.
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
  the other reading has a matching `\bar`/`\overline`; `-` and `−` superscripts are not repaired. A clipped uppercase header is completed only in the header row, with an exact
  suffix, a one-or-two-letter capital prefix, and PDF words that contain the completed word but
  not the clipped fragment; without that counter evidence, the completion remains refused.
  This is not a complete LaTeX semantic proof or a general spelling correction: symbol counters
  do not establish operator order, and fraction or layout structures outside the recognized
  checks remain a review limit, not a guarantee of fidelity.
- **Tables merged by the layout** are split along the ruling lines of the page, without a
  model.
- **A table drawn with rules** that the direct reading does not write cell for cell is written
  again as its rules cut it: a row is what the rules close, whatever its lines of text ("ALIAS
  or" over "RE" is one cell of a keyword card), and a card of one row is a table of one row,
  its empty fields included. Only the cutting changes: each line of a cell stays the one the
  direct reading wrote, with its bold and its scripts, and a table one line of which it did
  not write (a formula set in LaTeX, words run together) is left as read. Where the lines of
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
- **Scanned pages** are read whole by the scan model. An answer cut before its end keeps
  what was read, but the page counts as a failed reading (exit `3`): nothing on a scan
  measures what is missing. The cut answer is cached; only another model reads it again. A
  cut answer that holds nothing leaves the page unread (exit `2`).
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
