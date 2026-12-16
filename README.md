# archilles-scriptor

Turns scholarly PDFs into Markdown whose footnotes are still attached to the
sentence they belong to.

## The problem

In the humanities the argument sits in the body and the evidence sits in the
footnotes. Strip the apparatus and a page of Byzantine history becomes an
anecdote. A citation you cannot follow is worth nothing.

Every PDF-to-text tool handles the prose acceptably and the apparatus badly,
for a typographic reason. Footnote markers are superscript digits set at maybe
five points. OCR reads a superscript 6 as `&`, a 1 as `l`, a 4 as `A`. The
footnote text at the bottom of the page usually survives, because it is set in
running size. The marker that anchored it to a sentence does not. What comes
out is a body with no anchors and a heap of orphaned notes.

Nothing downstream repairs this. Not a RAG chunker, not a translation model,
not an LLM reading the file. The information was destroyed before any of them
saw it. And a footnote silently reattached to the wrong sentence is worse than
a missing one: you find out years later, when you follow the citation.

## What scriptor does

It rebuilds the paragraphs that the PDF's hard line wraps broke apart, joins
hyphenated words, drops running headers, and keeps page boundaries as inline
`[p. NN]` markers. The marker carries the page label as *printed*, so a
roman-paginated preface stays citable as `[p. xiv]` rather than being renumbered
or dropped. Page-local footnotes become document-wide Pandoc footnotes, and
so do endnotes: a notes section at the end of the book, counted through or
afresh per chapter, is read by its count and each note hung on its marker.

Where it recognises one, it also names the region a passage belongs to —
`[region: bibliography]`, `[region: index]` — on a line of its own, governing
the text that follows. That is for whatever indexes the file: a search that
answers from the index instead of from the book is a bad search. Recognition
is deliberately shy, because the two mistakes are not equally bad. An index
that shows up in results is a nuisance; a chapter mistaken for apparatus is
invisible. So where scriptor is unsure it says nothing, and unmarked text
means running text.

Where a marker was lost, it does not guess silently. Take this scanned page:

```
Firstly5 then the work& and later7 the conclusion follows here.
5) Fifth note.
6) Sixth note without a marker in the body.
7) Seventh note.
```

Note 6 has a definition and no marker. The `&` after "work" is where the
superscript 6 used to be. Scriptor knows a marker is missing, because 6 sits
between two markers it did recognise, and it knows `&` is a glyph a superscript
6 is commonly misread as. So it writes a clean file:

```markdown
[p. 1] Firstly [^1] then the work& and later [^2][^3] the conclusion follows here.

[^1]: Fifth note.

[^2]: Sixth note without a marker in the body.

[^3]: Seventh note.
```

and the proof, identical except for the flag:

```markdown
[p. 1] Firstly [^1] then the work&[?FN:6|&] and later [^2][^3] the conclusion ...
```

The clean file never carries a flag, so it stays valid Pandoc and stays
translatable. Note 6 survives there with a synthetic anchor at the last
position its lost marker could occupy — just before marker 7 — rather than
being dropped or attached to a guess. The doubt lives in the proof, in an
audit sidecar, and in a decision file you can answer with one keystroke (see
below). Correcting one flagged glyph is a two-second job. Finding it yourself in
a 400-page volume is not.

## Status

Working: three text ingestion paths, the reflow, Pandoc footnotes, the
confidence layer, within-document glyph learning that carries across a
corrected corpus, the decision loop, the source text for a translation, and a DOCX footnote
binder; and it sets a master as a PDF, an EPUB or a Word document. 1,891 tests,
about 26,000 lines of Python. It has been run against real
volumes (Baynes, *Byzantium*; Snell, *Die Entdeckung des Geistes*), which is
where most of the edge cases came from.

Not working: scanned PDFs. `extract/ocr_backend.py` raises
`NotImplementedError`. Text PDFs and the text-based paths below are what exist
today.

## Install

```bash
git clone https://github.com/kasssandr/archilles-scriptor
cd archilles-scriptor
pip install -e .
```

Python 3.11 or newer.

## Quickstart

```bash
scriptor all book.pdf --out book.md
```

## What a run writes

| File | Contents |
|---|---|
| `book.md` | Clean Pandoc Markdown, no flags. This is what you feed a translator or a vector store. |
| `book.proof.md` | The proof: the same text plus inline uncertainty flags. This is the file you read. |
| `book.md.audit.txt` | One line per uncertain footnote: page, confidence class, candidate glyphs with scores and the reason each was scored that way. Plus a run summary, so you know before you start whether the volume needs two corrections or two hundred. |
| `book.md.decisions.txt` | The still-open choices, one line per candidate, each with an empty box. This is the file you edit. |
| `book.md.pagination.json`, `.txt` | Where every page label came from: printed on the page, confirmed by the contents, or merely counted. |
| `book.md.structure.json`, `.txt` | The volume's division as scriptor read it: every heading with its true depth, the page it stands on and the witness that placed it, plus the contents entries it found nowhere. |
| `book.md.notes.json` | The number printed behind every `[^N]`, the page its anchor stands on, and for an endnote the head it is collected under and the page it is printed on. |
| `book.md.run.txt` | Everything the run reported on the console, word for word, headed by the scriptor and format version. A record of the run, not part of the format. |

Kept together in one folder, these files are a *bundle*: the master and the
sidecars that say what the master cannot. That folder is what a consumer takes
over (see [The bundle](#the-bundle) below).

## Input formats

Each input has its own subcommand. They all converge on the same output.

```bash
scriptor extract input.pdf --out build/pages/   # text PDF -> per-page JSON page model
scriptor extract input.pdf --out build/pages/ --emit-txt   # …and a readable text copy
scriptor reflow build/pages/ --out book.md      # page model (or legacy TXT) -> Markdown
scriptor reflow build/pages/ --out book.txt --format txt
scriptor reflow build/pages/ --out book.md --decisions book.md.decisions.txt

scriptor prepared cleaned.txt --out book.md     # hand-corrected single TXT
scriptor clippings article.md                   # Cambridge Core / JSTOR export
scriptor pages-zip book.zip --out book.md       # Internet Archive page ZIP
scriptor learn *.decisions.txt --out corpus.json # corrected corpus -> OCR profile
scriptor headings book.md                       # mark the headings of an edited master
```

`headings` is for a master you have already worked on and must not build
again: it reads the volume's own contents list out of the finished file, finds
each entry where it stands in the text and writes the `#` lines in — nothing
else. `--dry-run` reports without writing.

`prepared` reads a convention: `---` on its own line is a page break that does
not break paragraphs, `--` opens the footnote region, `(1)` is a marker, and a
page marker may be written `[p. 211]`, `[S. 223]` or bare `[222]`.

`clippings` handles Markdown exports from journal portals, where markers appear
as bare digits glued to a word (`religion.1`) and definitions collect at the
end as `<sup>N</sup> Text`. The hard part is that most digits in scholarly prose
are not footnote markers: years, scripture references (`Deut. 21:10-13`),
edition references (`Stromateis 1.5.28-9.45`). Two rules rule them out. A digit
qualifies only when preceded by a letter or sentence-ending punctuation, never
by a hyphen, an opening bracket, or another digit. And numbers resolve in
ascending order, so the search for marker *n+1* resumes past the position of
*n*. A stray digit between two real markers can never be substituted. Output
goes to a sidecar; the original clipping stays untouched.

`pages-zip` unpacks Internet Archive `_djvu.txt` archives, sorts pages
naturally (`page_9` before `page_10`), skips covers and plates, and recovers
from the encodings that old OCR text tends to be in.

## The confidence layer

Borrowed from error propagation in physics: name the uncertainty at its source
and carry it through the calculation, rather than discovering at the end that
the answer does not add up.

An unclaimed footnote is classified by what the candidate search finds in the
gap:

| Class | Meaning | In the proof |
|---|---|---|
| certain | Marker present, sequence intact. | Set cleanly, no flag. |
| suggested | Exactly one plausible candidate. | `[?FN:6\|&]` |
| guessed | Several candidates, or weak evidence. | One `[??FN:6\|&:0.7]` per candidate, each at its own position |
| orphan | No candidate at all. | `[?FN:6]` at the last position the marker could occupy |

The candidate search is deliberately narrow. It only fires on an *interior
gap*, one bounded by a confidently placed marker both below and above it in
number order. It never considers a glyph wedged mid-word. It scores by an OCR
confusion table (`OCR_CONFUSION` in `reflow/confidence.py`, kept as data, not
code) plus position: is the glyph attached to a word end, does punctuation
follow. Every score and every rejection lands in the audit with its reason.

Edge gaps stay unflagged, and their text is preserved as a hanging reference at
the end of the paragraph. Under-flagging is the cheaper failure. A reader who
learns to ignore flags has lost the whole benefit.

### What the book teaches the run

A volume was scanned once, in one typeface, by one engine. Whatever it made of a
superscript 2, it made of every superscript 2. So before scoring anything,
scriptor counts which glyphs actually stand in this document's own sequence gaps,
and weights them by what it finds:

```
Glyph evidence for footnote 2: 'z' 6x (86%), 'Z' 1x (14%)
```

A glyph the volume repeats says so in the decision file:

```
[ ] p. 6  fn 2  cand 1  'z'  conf 0.9  seen 6x  ctx: …bore the mintZ or the mintz mark and the die [3]…
[ ] p. 6  fn 2  cand 2  'Z'  conf 0.7  ctx: …bore the mintZ or the mintz mark and the die [3]…
```

The effect is not subtle. A gap holding both `z` and `Z` is a coin toss to the
flat table — two rivals, equal scores, and the proof asks you to choose.
With the book's own statistics the choice is already made: one flag instead of
two, and `z` ranked first rather than whichever happened to come earlier in the
line. Since the decision file's `cand 1` means "the best candidate", getting that
order right matters as much as getting the class right.

Two guardrails hold this in place. Evidence may **reweight and rank** the
candidates the structural rules found; it may never add one, drop one, or open a
gap. And a score lead only settles a choice when statistics back it — without
them a lead means merely "better placed", which is not enough.

None of this costs reproducibility. The statistics are a pure function of the
pages: nothing accumulates between runs behind your back, so the same volume
always yields the same decision file.

### Learning across volumes

One book has one book's worth of evidence. A gap you see for the first time, in a
volume too thin to have a pattern of its own, gets no help from the paragraph
around it. But you may have corrected the same typeface before, and those
corrections are sitting in the decision files you already answered. `scriptor
learn` turns them into a profile:

```bash
scriptor learn *.md.decisions.txt --out corpus.json
scriptor reflow pages/ --out book.md --ocr-profile corpus.json
```

The profile carries a different kind of evidence from the within-document count,
and the code keeps the two apart. A document count says "this glyph once stood in
a gap" — a guess the confusion table proposed. A profile entry says "a human
confirmed this glyph *is* that digit". So a profile enters scoring as a handful of
pseudo-observations: enough to rank a book that has nothing of its own to go on,
never enough to outvote a book that does. The volume's own typography always wins,
because it is the same scan under the same lens. And it stays an explicit file for
the same reason the decision loop does — a table that grew as a side effect of
past runs would make today's pages score differently tomorrow.

## Correcting what the machine would not decide

Scriptor flags rather than guesses, which leaves you with a worklist. You do not
edit the Markdown to resolve it. You mark a decision and run the reflow again:

```bash
scriptor reflow build/pages/ --out book.md                    # 1. flags the doubts
$EDITOR book.md.decisions.txt                                 # 2. you put an x in a box
scriptor reflow build/pages/ --out book.md \
    --decisions book.md.decisions.txt                         # 3. places the markers
```

The decision file is generated for you:

```
[ ] p. 1  fn 6  cand 1  '&'  conf 0.8  ctx: …then the work& and later [7] the conclusion…
```

Put an `x` in the box and footnote 6 is anchored where that `&` sits — the glyph
is replaced by the marker, because the glyph *is* the marker, misread. Leave the
box empty and the footnote stays an unreferenced definition at the end of its
paragraph. Nothing is lost either way. Marking two candidates for one footnote is
refused rather than resolved by guessing. The file is regenerated on every run and
shrinks as you work.

This works because the pipeline is deterministic: no model sits in the loop, so
the same pages and the same code always produce the same candidates. Replaying the
run with your decisions reproduces every certain choice untouched and applies the
uncertain ones you made. A round trip through the rendered Markdown would be worse
as well as harder — the master records only the document-wide id `[^3]`, never the
page-local footnote it came from, so it cannot be read back into the model at all.
Determinism replaces the round trip.

## Preparing text for translation

```bash
scriptor translate-prep book.md --out book.translate.md
```

Machine translators cheerfully render *Römische Geschichte* as *Roman History*,
which turns a bibliographic reference into a dead end. Two layers of defense.
Scriptor tags what it can prove is bibliographic (URLs, quoted work titles in
footnote definitions) with `<dnt>…</dnt>`, which is hard, auditable protection.
The briefing sidecar it writes alongside tells the translating model to leave
the rest of the apparatus alone, which is soft protection for the cases no rule
can catch, such as a title sitting bare in the middle of a footnote sentence.
Open confidence flags are stripped on the way out, so the result is always
translatable Pandoc.

## Binding footnotes in DOCX

```bash
scriptor bind-footnotes in.docx --out out.docx
```

For documents whose footnotes were flattened into loose `N.)` paragraphs.
Scriptor uses the surviving superscript run as its signal, matches definitions
to references by position, moves each definition to the end of the paragraph
holding its reference, and indents it. Only unambiguous pairs get moved.
Everything else is highlighted in the document and listed in
`out.docx.bind-log.txt`, sorted by paragraph order, each line carrying a
searchable snippet of the text, because Word will not show you a paragraph
number. Running it twice changes nothing the second time.

## Setting a master as PDF, EPUB, Word or InDesign

```bash
scriptor typeset book.md                          # PDF, page for page
scriptor typeset book.md --flow --marks margin    # PDF that runs on
scriptor typeset essay.md --flow --paper a4 --design ornamented --font gentium
scriptor typeset book.de.md --profile parallel --original book.pdf --overrun extra
scriptor epub book.md                             # EPUB 3
scriptor docx book.md                             # Word
scriptor idml book.md --paper a5                  # InDesign (IDML), needs DesignCraft
```

Every setting keeps what a scholar cites by: the printed page of the original
and the printed number of a note. `typeset` sets each page of the original on a
page of its own (`page_for_page`), on two pages for a tablet held sideways
(`tablet`), or beside the original as a parallel text (`parallel`). There a page that needs more
room than the original's either runs as long as it needs (`--overrun
extended`) or keeps the original's size and runs on to an extra page, beside
which the original's page stands again (`--overrun extra`). Given the
original's PDF, the parallel text keeps the original's measure, read from the
page image, close to the inner edge, so the eye's way across is short and the
outer margin is free for notes; each paragraph, and each block of verse,
begins level with its counterpart. A page whose translation does not fit widens
step by step towards the outer margin, then moves its text up a step at a time;
where even that is not enough, it keeps the original's measure and runs on to
an extra page, which begins where the original's text begins. Its notes begin
level with the original's where the text leaves room. With `--flow` the
text runs on and the original's page numbers stand in the text or the margin.
The EPUB flows too and knows the original's pages in its page list. The Word
document is for further work: its notes are real footnotes, which Word counts
itself where the original counts on, in a section of their own where the original
begins again from 1; the original's pages are bookmarks. The InDesign document
(IDML) is for further work in a layout program: the Word document's text,
placed by [DesignCraft](https://getartcraft.com/apps/designcraft) into a
document with the flowing PDF's page, design and face. Its paragraph styles are
named as Word's; parent A carries running head and folio, parent B the folio
alone for a chapter's opening page; the front matter is counted in Roman
numbers, the text from 1. The pages of the original stand in the outer margin,
each in a frame anchored where its page begins, so that it moves with the text
(`--marks inline` keeps them in the text). The face goes beside it in `Document Fonts`, where
InDesign and DesignCraft look for it. Images are placed by hand.

A PDF has a design. `--design ornamented` sets it as a book is set: centred
heads in spaced small capitals, a chapter's opening words in small capitals, a
vignette at the end. `--design plain` sets it as a journal sets an essay: heads
flush left in semibold and nothing added. By default an essay (a text of one
chapter at most) is plain and a book ornamented. Four faces come with Scriptor,
each with polytonic Greek and Cyrillic and with Hebrew beside it: EB Garamond,
Libertinus Serif, Noto Serif and Gentium Book Plus (`--font garamond`,
`libertinus`, `noto`, `gentium`; by default Garamond when ornamented and Noto
Serif when plain). A setting that runs on can take another page (`--paper`):
octavo 150 × 225 mm, A5, or a working copy on A4 or US Letter with a wide outer
margin for notes by hand. The faces are under the SIL Open Font License; their
licences lie beside them in `typeset/fonts/`.

Enrichments, the translations, corrigenda and addenda a later hand adds in
brackets with a label (spec §4.9), are a series of lettered notes in the study
edition (`--enrichments notes`, the default), stay in the text (`inline`), or
are left out, which gives the reading edition (`none`).

On the back of the title page every setting keeps the original's imprint line
by line, cites the original in the volume's language, and says how it was set:
German in the manner of the German humanities, every other language in
Chicago's. The citation comes from the master's header: `title`, `author`,
`journal` or `publisher`, and where given `place`, `year` (or `published`) and
`doi`. A translation carries its own title in `title` and the original's in
`original_title`, and the colophon says it is one: from `original_language`,
`translator` (a person) and `translated_with` (a tool or model, which says the
translation was made with the help of AI).

A note on the edition goes behind the citation with `--colophon-note FILE`, in
`typeset`, `epub` and `docx` alike: say, that some passages also give an older
translation, with its translator and title. A line break in the file stays one,
a blank line begins a paragraph, and `*emphasis*` is Markdown's. The note is
not part of the master: it belongs to the setting.

## The bundle

A run's files, kept together in one folder, are a *bundle*
([spec §3](docs/PREPARED_FORMAT_SPEC.md)). The bundle is how scriptor's text
reaches the tools that use it. [Archilles](https://github.com/kasssandr/archilles)
keeps one per book inside the library, at `<library>/.archilles/scriptor/<book id>/`,
and where it finds one it indexes the master instead of reading the PDF. The
book keeps its metadata and annotations; only the base text changes. The
same text is what Archillator translates and what you read.

Four things follow for scriptor.

**The master is a source, not a build product.** Once you have corrected
`book.md` by hand, the corrected file is the text of the book, and it must not
be built again. That is why `scriptor headings` exists: it writes heading
lines into a finished master and touches nothing else.

**A bundle is a snapshot.** It names the `format_version` it was written
under and carries the text of the scriptor that wrote it. A better scriptor
does not improve the bundles already built. Rebuilding one produces new text,
and whatever indexed the old text has to index the book again.

**The reader ships with the writer.** `scriptor.document` is the format's
reference reader, and consumers import it instead of keeping their own copy of
the grammar:

```python
from scriptor.document import load_bundle

bundle = load_bundle("book.md")            # master + pagination + structure sidecars
locus = bundle.locate(
    "at least eight consecutive words of the passage you are citing",
    page="88",
)
```

`locate` resolves a citation address: the printed page, the occurrence where a
label repeats, and a wording of eight words or more. The wording is a
checksum, not a pointer. If page 88 no longer carries it, the answer is
`None`, and the same words elsewhere in the volume are never taken instead.

**Admission is the consumer's decision.** Scriptor writes what it can read and
records its doubts. Whether a volume is good enough to replace its PDF in an
index is decided where the bundle is taken over. Archilles measures four
conditions against the PDF (text coverage, footnote count against the audit,
share of attested page labels, share of text under another page's number) and
leaves a volume that fails on its old path. The check needs nothing but the
bundle and the PDF: the note count comes from the audit, the two page shares
from the pagination sidecar.

## Design rules

**Structure is decided deterministically.** A model may turn pixels into text.
Whether something is a marker, and which sentence it belongs to, is decided in
code you can audit. A VLM will smooth a year, invent a marker, or complete a
footnote plausibly and wrongly. For a citation, "usually correct" is the most
expensive kind of correct.

**Never guess silently.** The default flags and waits. There will be an
aggressive mode, and it will still record what it did.

**A backend reports, it does not judge.** It says where a line sits, how big it
is set, and how sure it is. Whether that line is a running head is decided here.
Marker, MinerU, Docling and olmOCR exist and are good at turning a page into
Markdown — but Markdown has no boxes and no page number, and the page number is
the citation. So the seam is a page model, not a Markdown pipe.

**YAGNI**, ranked equal with modularity. Because clean seams make later
extensions cheap, nothing gets built on speculation.

## Where this is going

A real OCR backend behind the existing stub, for the minority of PDFs that carry
no text layer at all. Per-token confidence from that backend, feeding the same
candidate machinery — a backend that reports low confidence on a superscript
glyph knows something the confusion table can only guess. Running heads and page
numbers recognised by geometry, since a lexicon prints a different head on every
page and similarity finds nothing there. An HTML
review view, since Markdown cannot show colour and the classes want to be told
apart at a glance.

## Layout

```
src/scriptor/
  cli.py                # subcommand dispatcher
  pipeline.py           # end-to-end orchestration
  clippings.py          # journal-clipping path
  pages_zip.py          # Internet Archive page ZIPs
  page.py               # the page model a backend delivers: lines, spans, boxes
  document.py           # the format's reference reader: parse_prepared, load_bundle, Bundle.locate
  structure.py          # the heading tree: depth, chapter level, the fields a consumer derives
  headings.py           # heading lines for a master that must not be built again
  extract/
    pymupdf_backend.py  # text PDFs — reads the text layer, never OCRs
    ocr_backend.py      # stub
  reflow/
    core.py             # reflow, calibration, rendering
    textlines.py        # printed lines, clustered from the fragments a backend reports
    pagelabel.py        # the printed page label (arabic or roman) and its ordinal
    footnotes.py        # marker substitution and rescue
    confidence.py       # candidate search, classification, audit
    decisions.py        # the decision sidecar: accept a candidate, replay the run
    profile.py          # OCR profile: what a corrected corpus says the glyphs are
    prepared.py         # hand-corrected TXT path
    running_elements.py # header/footer detection
    toc.py              # table of contents, preserved and linked
    translation.py      # <dnt> protection, flag stripping
  docx/
    document.py         # minimal OOXML layer over lxml
    footnotes.py        # binding logic
  typeset/
    model.py            # the master as blocks, runs and notes, for every setting
    enrichments.py      # found, lettered, short ones kept in the text
    colophon.py         # what a setting says about itself, in German or English
    template.typ        # the Typst template of the PDF settings
    fonts/              # the faces it sets in, with their licences (OFL)
    epub.py             # EPUB 3
    docx.py             # Word
skills/pdf-text-reflow/ # the reflow rules as a Claude skill
tests/fixtures/         # golden files
```

## Related

Scriptor exists because Archilles needed it. Retrieval quality is capped by
ingestion quality — the first study to evaluate PDF processing by its effect on
downstream question-answering found data preparation quality to be the dominant
factor in RAG performance ([arXiv:2604.04948](https://arxiv.org/abs/2604.04948)).
Scriptor is the family's answer to that bottleneck — and useful without the
family: a footnote-true converter serves people who will never build an index
or translate a page.

Scriptor prepares, Archilles retrieves, Archillator translates — three tools,
one path: from the printed apparatus to a citable answer, in any language, on
your own machine. Scriptor and Archillator stand alone. Archilles installs
scriptor as a library, because it reads prepared documents through scriptor's
own reader instead of keeping a copy of the format. All three
are developed under one fixed charter: **local-first, source-true, the scholar
as the acting subject**. Contributions are welcome within that charter; beyond
it, the license invites forks.

The interchange contract between the tools — the *prepared document* — is
specified in [docs/PREPARED_FORMAT_SPEC.md](docs/PREPARED_FORMAT_SPEC.md),
currently version 0.6.0.

- [archilles](https://github.com/kasssandr/archilles) — Informed RAG over a
  personal research library: retrieval grounded in page-level citations rather
  than in whatever the chunker happened to keep. Scriptor feeds it: a book
  with a [bundle](#the-bundle) is indexed from scriptor's text, not from its
  PDF.
- [archillator](https://github.com/kasssandr/archillator) — browser-based
  translation of books and academic texts. Scriptor feeds it too, which is what
  `translate-prep` is for.
- [archilles-dictateur](https://github.com/kasssandr/archilles-dictateur) —
  offline push-to-talk dictation.

## License

MIT. See [LICENSE](LICENSE).
