// Scriptor typesetting template.
//
// Reads doc.json, written by scriptor.typeset: blocks and runs of plain text,
// never markup. Every page marker of the master forces a new page, so each
// printed page of the source is set on pages of its own: one in the
// reference profile, two in the tablet profile (a left, b right). Where a
// page of the original needs more, it runs on, and the footer counts the pages with
// letters (50a, 50b). The printed labels in the footer are the citation
// addresses; the driver writes the same labels into the PDF.
//
// In a flowing setting (doc.meta.flow) the text runs on without the source's
// pages: the pages are this setting's own, counted from 1 where the text
// begins, and the source's page breaks are marked in the running text.

#let doc = json("doc.json")
#let prof = doc.profile
#let even = prof.per_page == 2
// A setting read as one page beside another (the parallel text) knows no
// recto and verso: a page left blank to reach one would be a spread with
// nothing on it.
#let sided = prof.at("sided", default: true)
#let recto(weak: false) = if sided { pagebreak(weak: weak, to: "odd") } else { pagebreak(weak: weak) }
#let verso() = if sided { pagebreak(to: "even") } else { pagebreak() }
#let flow = doc.meta.flow
// The source's title page as an image stands for the title page set here.
#let title-image = doc.blocks.any(b => b.t == "titleimage")
// The source's own front matter, page by page (model._source_front); where it
// holds the source's title page, that stands for the title page set here.
#let front-pages = doc.at("front_pages", default: ())
#let source-title = front-pages.any(p => p.kind == "title")
#let letters = "abcdefghijklmnopqrstuvwxyz"
// The design (typeset.DESIGNS): ornamented as a book is set, plain as a
// journal sets an essay.
#let ornate = prof.at("design", default: "plain") == "ornamented"

// The vignette of an ornamented setting: a lozenge between two fine rules,
// drawn, so that every face has it.
#let vignette = align(center, box(height: 0.6em, align(horizon, stack(dir: ltr, spacing: 0.45em,
  line(length: 1.4cm, stroke: 0.4pt),
  rotate(45deg, square(size: 0.32em, fill: black)),
  line(length: 1.4cm, stroke: 0.4pt)))))

// The label of the physical page `p`: the label of the last page marker at
// or before it, with a letter where its page of the original spans several pages.
#let label-of(p) = {
  let marks = query(<pmark>)
  let before = marks.filter(m => m.location().page() <= p)
  if before.len() == 0 { return none }
  let m = before.last()
  let start = m.location().page()
  let after = marks.filter(m2 => m2.location().page() > start)
  let end = if after.len() > 0 { after.first().location().page() } else { counter(page).final().first() + 1 }
  let k = p - start
  if end - start <= 1 and not even { m.value.label } else { m.value.label + letters.at(calc.min(k, 25)) }
}

// The page number the reader sees for physical page `p`, none in the front
// matter.
#let folio-of(p) = {
  if flow {
    let s = query(<bodystart>)
    if s.len() == 0 or p < s.first().location().page() { return none }
    str(counter(page).at(s.first().location()).first() + p - s.first().location().page())
  } else { label-of(p) }
}

#let next-page() = if even and not flow { pagebreak(to: "odd") } else { pagebreak() }

// Is physical page `p` a left-hand page? A tablet's a/b pages are shown odd
// on the left; a book's odd pages are rectos, on the right.
#let left-page(p) = if even and not flow { calc.odd(p) } else { calc.even(p) }

// The running head: the volume's title on the left-hand page (an essay's
// author), the chapter in force on the right, with a fine rule beneath, at the outer edge. Not in the
// front matter, and not on a page that opens a chapter: its head says it.
#let running-head(p) = {
  let start = query(<textstart>)
  if start.len() == 0 or p < start.first().location().page() { return none }
  let chapters = query(<chap>)
  if chapters.any(c => c.location().page() == p) { return none }
  let before = chapters.filter(c => c.location().page() < p)
  let chapter = if before.len() > 0 { before.last().value } else { "" }
  let on-left = left-page(p)
  let words = if on-left { doc.meta.at("verso", default: doc.meta.short_title) }
    else if chapter == "" { doc.meta.short_title } else { chapter }
  if words == "" { return none }
  set text(size: prof.folio * 1pt, hyphenate: false)
  set par(first-line-indent: 0pt, justify: false)
  // A title in capitals throughout is set in small capitals: no guess at
  // its case, and no shouting at the head of every page.
  let caps = upper(words) == words
  if ornate {
    // Centred in spaced small capitals, with no rule: a book's head.
    align(center, text(tracking: 0.06em, if caps { smallcaps(lower(words)) } else { smallcaps(words) }))
  } else {
    block(width: 100%, inset: (bottom: 0.35em), stroke: (bottom: 0.4pt),
          align(if on-left { left } else { right },
            if caps { smallcaps(lower(words)) } else { words }))
  }
}

#set document(title: doc.meta.title, author: if doc.meta.author != "" { doc.meta.author } else { () })
#set page(
  width: prof.width * 1mm,
  height: if prof.at("auto_height", default: false) { auto } else { prof.height * 1mm },
  margin: (top: prof.top * 1mm, bottom: prof.bottom * 1mm,
           inside: prof.inside * 1mm, outside: prof.outside * 1mm),
  header: context {
    if prof.at("running_heads", default: false) { running-head(here().page()) }
  },
  footer: context {
    let p = here().page()
    let l = folio-of(p)
    // Ornamented, the number stands in the middle; plain, at the outer edge.
    if l != none { align(if ornate { center } else if left-page(p) { left } else { right },
                         text(size: prof.folio * 1pt, l)) }
  },
)
#set text(font: prof.fonts, size: prof.size * 1pt, lang: doc.meta.lang, hyphenate: true)
#set par(justify: true, leading: prof.leading * 1em, spacing: prof.leading * 1em,
         first-line-indent: prof.indent * 1em)
#set footnote.entry(separator: line(length: 30%, stroke: 0.4pt), clearance: 0.9em,
                    gap: 0.4em, indent: 0pt)
#show footnote.entry: set text(size: prof.note * 1pt)
#show footnote.entry: set par(leading: 0.5em, first-line-indent: 0pt, hanging-indent: 0pt)

// Ornamented, a chapter head larger and centred, its subheads centred in
// italics and then in spaced small capitals, as a book sets them. Plain, every
// head flush left: a chapter's larger in semibold, below it semibold in the
// size of the text, then italics, as a journal sets them.
#set heading(numbering: none)
#show heading: it => {
  set par(first-line-indent: 0pt, justify: false)
  set text(hyphenate: false)
  let body = if ornate {
    if it.level == 1 { text(size: 1.3em, it.body) }
    else if it.level == 2 { emph(it.body) }
    else { text(tracking: 0.05em, smallcaps(it.body)) }
  } else {
    if it.level == 1 { text(size: 1.2em, weight: "semibold", it.body) }
    else if it.level == 2 { text(weight: "semibold", it.body) }
    else { emph(it.body) }
  }
  let above = if it.level == 1 { 1.8em } else { 1.4em }
  // As wide as the text: a block of its own width would centre nothing.
  block(width: 100%, above: above, below: if it.level == 1 { 1.2em } else { 0.9em }, sticky: true,
        align(if ornate { center } else { left }, text(weight: "regular", body)))
}

// The contents: this setting's headings, with the page a reader finds them on
// and a link there.
#show outline.entry: it => context {
  let loc = it.element.location()
  let p = folio-of(loc.page())
  link(loc, it.indented(none, [#it.body()#box(width: 1fr, repeat(gap: 0.25em)[.])#if p != none { p }]))
}
#show outline.entry.where(level: 1): set block(above: 0.9em)

#let runs(rs) = {
  for r in rs {
    if r.t == "text" {
      let body = if "lang" in r { text(lang: r.lang, r.s) } else { [#r.s] }
      if r.at("i", default: false) { body = emph(body) }
      if r.at("b", default: false) { body = strong(body) }
      body
    } else if r.t == "note" {
      let n = doc.notes.at(str(r.id), default: none)
      if n == none { super[#str(r.id)] }
      else if n.end and r.at("back", default: false) {
        // The first anchor is where the endnote's number leads back to.
        [#super(link(label("en-" + str(r.id)), n.printed))#label("an-" + str(r.id))]
      }
      else if n.end { super(link(label("en-" + str(r.id)), n.printed)) }
      else { footnote(numbering: (..x) => n.printed, [#h(0.3em)#runs(n.runs)]) }
    } else if r.t == "notecont" {
      // The rest of the last note of the page before, at the head of this
      // page's notes, without a number: as a book sets a long note.
      footnote(numbering: (..x) => "", runs(r.runs))
    } else if r.t == "page" and prof.marks == "margin" {
      // A flowing setting marks where a page of the original begins: a stroke at the
      // place, the page number in the outer margin beside the line, as an
      // edition sets its line numbers.
      text(fill: luma(140), "|")
      h(0.25em, weak: true)
      box(width: 0pt, context {
        let x = here().position().x
        let recto = calc.odd(here().page())
        let gap = 2.5mm
        let w = 12mm
        let at = if recto { prof.width * 1mm - prof.outside * 1mm + gap } else { prof.outside * 1mm - gap - w }
        place(top + left, dx: at - x, dy: -0.72em,
              box(width: w, align(if recto { left } else { right },
                  text(size: 0.72em, fill: luma(90), r.label))))
      })
    } else if r.t == "page" {
      // A flowing setting marks where a page of the original begins.
      text(size: 0.7em, fill: luma(110), "[" + r.label + "]")
      h(0.3em, weak: true)
    } else if r.t == "br" {
      linebreak()
    }
  }
}

// The first paragraph under a head of the first or second rank has no
// indent; ornamented, its first words stand in small capitals, as a book
// opens a chapter.
#let opening(rs) = {
  let i = rs.position(r => r.t == "text" and r.s.trim() != "")
  let m = if i == none { none } else { rs.at(i).s.match(regex("^\\s*\\S+(?:\\s+\\S+){0,2}")) }
  if not ornate or m == none { return runs(rs) }
  let r = rs.at(i)
  runs(rs.slice(0, i))
  text(tracking: 0.03em, smallcaps(runs(((..r, s: m.text),))))
  runs(((..r, s: r.s.slice(m.end)),) + rs.slice(i + 1))
}

// What the source's title verso says of its printing, and where this setting
// comes from.
#let provenance-note = {
  set text(size: 0.8em)
  set par(first-line-indent: 0pt)
  for p in doc.imprint { par(runs(p)) }
  if doc.at("citation", default: "") != "" { par(doc.citation) }
  for p in doc.at("colophon_note", default: ()) { par(runs(p)) }
  par(doc.provenance)
}

// An image as large as the page lets it be: as wide as the text, and no
// higher than the page -- or than most of it, where text shares the page.
#let picture(b) = layout(size => {
  let natural = measure(image(b.file))
  let room = size.height * if b.at("alone", default: false) { 1.0 } else { 0.8 }
  let high = size.width * (natural.height / natural.width)
  align(center, if high > room { image(b.file, height: room, alt: b.alt) }
                else { image(b.file, width: 100%, alt: b.alt) })
})

// Where the pages run on downwards as long as they need, the pages before
// the text, having no page of the original to match, keep the original's
// height (``least``).
// Title page and its verso: what the volume is, and where this setting
// comes from.
#if prof.title_page and not title-image and not source-title {
  set page(height: prof.least * 1pt) if prof.at("least", default: none) != none
  set par(first-line-indent: 0pt, justify: false)
  if ornate {
    // Centred, the title between two fine rules, the author in small capitals.
    align(center + horizon, text(hyphenate: false, {
      if doc.meta.author != "" { text(size: 1.1em, tracking: 0.08em, smallcaps(doc.meta.author)); v(1.6em) }
      line(length: 35%, stroke: 0.4pt)
      v(0.9em)
      text(size: 1.6em, doc.meta.title)
      v(0.5em)
      line(length: 35%, stroke: 0.4pt)
      if doc.meta.published_in != "" { v(1.4em); text(size: 0.95em, style: "italic", doc.meta.published_in) }
      v(3em)
      vignette
    }))
  } else {
    // Flush left, set high on the page, with nothing added.
    v(18%)
    text(hyphenate: false, {
      if doc.meta.author != "" { text(size: 1.1em, doc.meta.author); v(0.9em) }
      text(size: 1.6em, weight: "semibold", doc.meta.title)
      if doc.meta.published_in != "" { v(1.1em); text(size: 0.95em, style: "italic", doc.meta.published_in) }
    })
  }
  pagebreak()
  place(bottom, provenance-note)
  recto()
}

// A page of the source's front matter: its headings centred in their sizes,
// not in the contents and with no running head of their own.
#let front-content(blocks, justify: false) = {
  // Without an indent the paragraphs are told apart by a little air.
  set par(first-line-indent: 0pt, justify: justify, spacing: prof.leading * 1em + 0.6em)
  for b in blocks {
    if b.t == "heading" {
      let size = (1.8em, 1.35em, 1.15em, 1.05em, 1em, 1em).at(calc.min(b.depth, 6) - 1)
      block(above: 1em, below: 1em, text(size: size, hyphenate: false, runs(b.runs)))
    } else if b.t == "image" {
      if b.at("file", default: none) != none { picture(b) }
    } else if b.at("runs", default: none) != none {
      par(runs(b.runs))
    }
  }
}

// The front matter of the source, each page on its side: an odd page of the
// source (i, iii, v) on the right, an even one on the left; its blank pages
// are gone, a blank page is set only where a side asks for it.
#if front-pages.len() > 0 {
  set page(height: prof.least * 1pt) if prof.at("least", default: none) != none
  // A title image stands first, before the source's own front matter, on a
  // page of its own; the source's title page with its imprint holds this
  // setting's note.
  let opening = doc.blocks.find(b => b.t == "titleimage")
  if opening != none and opening.at("file", default: none) != none {
    align(center + horizon, picture(opening + (alone: true)))
  }
  for (i, p) in front-pages.enumerate() {
    if p.side == "recto" { recto(weak: i == 0 and opening == none) }
    else if p.side == "verso" { verso() }
    else if i > 0 or opening != none { pagebreak() }
    if p.kind == "title" {
      align(center + horizon, front-content(p.blocks))
      let next = front-pages.at(i + 1, default: none)
      if prof.title_page and (next == none or next.kind != "imprint") {
        // No imprint page of the source follows: the title's verso holds
        // this setting's note alone.
        pagebreak()
        place(bottom, provenance-note)
      }
    } else if p.kind == "imprint" {
      // The title's verso: the source's imprint, with this setting's note
      // below it, at the foot of the page.
      place(bottom, {
        set text(size: 0.85em)
        front-content(p.blocks)
        if prof.title_page { v(1.5em); provenance-note }
      })
    } else if p.kind == "short" {
      v(22%)
      align(center, front-content(p.blocks))
    } else {
      front-content(p.blocks, justify: true)
    }
  }
  recto()
}

#{
  let started = false
  // A paragraph that opens a chapter, or the text: opened as one.
  let opens = false
  // A parallel text's page of the original: its type area in millimetres
  // from the page's edges (typeset._aligned), where it is known.
  let frame = none
  // What stands in the type area: a page's blocks together, on a page of
  // their own whose margins are the type area, so that the pages it runs
  // on to have them too; and a paragraph after a paragraph is indented as
  // it is elsewhere.
  let framed = ("para", "quote", "heading", "item", "attribution", "table", "endnote", "image", "dedication", "section")
  // After a section break the next paragraph opens without an indent.
  let after-break = false
  let area = none
  let area-frame = none
  let in-frame = false
  let prev = none
  let framed-page(f, body) = page(margin: (top: f.t * 1mm, bottom: f.at("b", default: prof.bottom) * 1mm,
                                           left: f.l * 1mm, right: f.r * 1mm), body)
  for b in doc.blocks {
    if area != none and not (frame != none and b.t in framed) {
      // A page of the original's height that ends early ends with the room
      // it leaves: its notes and its number stay at its foot.
      if b.t == "page" and b.at("pad", default: 0) > 0 { area = area + v(b.pad * 1pt) }
      framed-page(area-frame, area)
      area = none
      in-frame = true
    }
    // A paragraph found on the original's page begins no higher than there:
    // on the page that stands beside it, not on an extra page after it.
    let rise = if frame != none and "y" in b {
      context {
        let here-page = here().page()
        let marks = query(<pmark>).filter(m => m.location().page() <= here-page)
        let y = here().position().y
        // A block, not bare spacing: Typst settles a block's place across
        // its layout passes, an empty context's or a v()'s not reliably. It
        // takes the place of the spacing before the paragraph, and gives it
        // back below itself.
        let space = (prof.leading * 1em).to-absolute()
        let gap = if marks.len() > 0 and marks.last().location().page() == here-page and y + space < b.y * 1mm - 0.5pt {
          b.y * 1mm - y - space
        } else { 0pt }
        block(height: gap, above: 0pt, below: space)
      }
    }
    if b.t in ("para", "quote", "item", "table", "endnote", "toc") and not (b.t == "para" and opens) { opens = false }
    let out = if b.t == "titleimage" and front-pages.len() > 0 {
      // Set already, in front of the source's front matter.
      none
    } else if b.t == "titleimage" {
      // The first page, as the source's; its verso is the next page of the
      // source, with this setting's note at its foot -- or, where more front
      // matter follows or the next page is a recto, a page of the note
      // alone, and the rest begins recto.
      align(center + horizon, picture(b + (alone: true)))
      pagebreak()
      if prof.title_page { place(bottom, float: true, clearance: 1.5em, provenance-note) }
      if flow or b.at("own_verso", default: false) { recto() }
    } else if b.t == "image" {
      if b.at("file", default: none) != none { picture(b) }
    } else if b.t == "section" {
      // A section break: a blank line, or the original's mark between
      // blank lines. A blank that falls at the head of a page would not
      // show: there the mark stands.
      after-break = true
      let blank = doc.meta.at("section_break", default: "asterisks") == "blank"
      let mark = align(center, text(hyphenate: false, doc.meta.at("section_mark", default: "*  *  *")))
      let top = if frame != none { frame.t * 1mm } else { prof.top * 1mm }
      if blank {
        context {
          if here().position().y <= top + 1pt { block(above: 0.6em, below: 0.6em, mark) }
          else { v(1em + prof.leading * 1em, weak: true) }
        }
      } else { block(above: 0.9em, below: 0.9em, mark) }
    } else if b.t == "body" {
      started = true
      if (prof.title_page and not title-image) or b.front { recto(weak: true) }
      if flow { counter(page).update(1); context [#metadata((page: here().page())) <bodystart>] }
      [#metadata(none) <textstart>]
      opens = true
    } else if b.t == "page" and "frame" in b {
      // Its type area known: its page is set when its blocks are together.
      frame = b.frame
      area = context [#metadata((label: b.label, page: here().page())) <pmark>]
      area-frame = frame
    } else if b.t == "page" {
      if b.at("pad", default: 0) > 0 and not in-frame { v(b.pad * 1pt) }
      // After a page set with its type area, a new page has begun already.
      if in-frame { pagebreak(weak: true) } else if not b.at("first", default: false) { next-page() }
      in-frame = false
      context [#metadata((label: b.label, page: here().page())) <pmark>]
      frame = none
    } else if b.t == "break" {
      next-page()
    } else if b.t == "dedication" {
      v(22%)
      for p in b.paras { align(center, par(first-line-indent: 0pt, justify: false, runs(p))) }
    } else if b.t == "toc" {
      recto(weak: true)
      heading(level: 1, outlined: false,
              if b.runs.len() > 0 { runs(b.runs) } else if doc.meta.lang == "de" [Inhalt] else [Contents])
      outline(title: none, depth: 2)
    } else if b.t == "heading" {
      if flow and started and b.depth == 1 { pagebreak(weak: true) }
      if b.depth == 1 [#metadata(b.at("short", default: "")) <chap>]
      // A head the original printed in capitals throughout is set in small
      // capitals, as the running head is: no guess at its case.
      let texts = b.runs.filter(r => r.t == "text")
      let caps = texts.len() > 0 and texts.all(r => upper(r.s) == r.s) and texts.any(r => lower(r.s) != r.s)
      heading(level: calc.min(b.depth, 6), outlined: b.at("outlined", default: true),
              if caps { smallcaps(runs(b.runs.map(r => if r.t == "text" { (..r, s: lower(r.s)) } else { r }))) }
              else { runs(b.runs) })
      if started and b.depth <= 2 { opens = true }
    } else if b.t == "para" {
      let entry = b.at("entry", default: false)
      let cont = b.at("cont", default: false)
      let first = not entry and not cont and opens
      if first { opens = false }
      let body = if first { opening(b.runs) } else { runs(b.runs) }
      // An entry of a bibliography, an index, a list of abbreviations: its
      // first line out at the left, the rest hanging. After the block that
      // brings a paragraph level, the indent a paragraph after a paragraph
      // has, all the same.
      let broke = after-break and not cont
      after-break = false
      let indent = if entry or cont or first or broke { 0pt }
        else if rise != none and prev == "para" { (amount: prof.indent * 1em, all: true) }
        else { prof.indent * 1em }
      let hang = if entry { 1.5em } else { 0pt }
      if "ends" in b {
        // The part of a paragraph that ends a page, its sentence going on
        // over the leaf. Where its last line stops is told to the setting
        // (typeset: <pend>): nearly full, or holding a word or so alone, it
        // is filled out to the right edge, the spaces giving a little.
        let edge = context {
          let p = here().page()
          let l = if frame != none { frame.l } else if sided and left-page(p) { prof.outside } else { prof.inside }
          let r = if frame != none { frame.r } else if sided and left-page(p) { prof.inside } else { prof.outside }
          [#metadata((id: b.ends, fill: (here().position().x / 1mm - l) / (prof.width - l - r),
                      page: p, y: here().position().y / 1pt)) <pend>]
        }
        let start = context [#metadata((id: b.ends, page: here().page(), y: here().position().y / 1pt)) <pstart>]
        let tail = if b.at("fill", default: false) { linebreak(justify: true) } else { none }
        par(first-line-indent: indent, hanging-indent: hang, start + body + edge + tail)
      } else {
        par(first-line-indent: indent, hanging-indent: hang, body)
      }
    } else if b.t == "endnote" {
      let n = doc.notes.at(str(b.id))
      [#block(above: 0.45em, below: 0.45em, text(size: prof.note * 1pt,
        par(first-line-indent: 0pt, hanging-indent: 1.4em, leading: 0.5em,
            [#if n.at("back", default: false) { link(label("an-" + str(b.id)), n.printed) } else { n.printed }#if not n.printed.ends-with(")") [.]#h(0.4em)#runs(n.runs)])))#label("en-" + str(b.id))]
    } else if b.t == "item" {
      pad(left: b.level * 1.2em,
          par(first-line-indent: 0pt, hanging-indent: 1em, justify: false, runs(b.runs)))
    } else if b.t == "quote" and b.at("verse", default: false) {
      // Verse: one line a paragraph, a long one runs on with a hanging indent;
      // the lines sit close, a stanza keeps a little air above it.
      let gap = b.at("gap", default: "")
      block(above: if gap == "first" { 0.9em } else if gap == "stanza" { prof.leading * 1em + 0.5em }
                   else { prof.leading * 1em },
        below: if b.at("end", default: false) { 0.9em } else { prof.leading * 1em },
        pad(left: 1.5em, right: 1em, text(size: 0.93em,
          par(first-line-indent: 0pt, hanging-indent: 1.2em, justify: false, runs(b.runs)))))
    } else if b.t == "quote" {
      pad(left: 1.5em, right: 1em, text(size: 0.93em, par(first-line-indent: 0pt, runs(b.runs))))
    } else if b.t == "attribution" {
      // The attribution of verse, flush right; a pad would shrink to the text.
      block(above: prof.leading * 1em, below: if b.at("end", default: false) { 0.9em } else { prof.leading * 1em },
        width: 100%, inset: (right: 1em),
        align(right, text(size: 0.93em, runs(b.runs))))
    } else if b.t == "table" {
      set par(first-line-indent: 0pt, justify: false)
      // One level only: a cell is itself a list of runs, which flatten() would
      // take apart as well. The head is a head for a reader that reads aloud,
      // and the table says what it lists (its columns) as its summary.
      let cells = b.rows.map(row => row.map(c => runs(c)))
      let head = b.at("head", default: 0)
      let cols = b.at("columns", default: ()).filter(c => c != "")
      let summary = if doc.meta.lang == "de" { "Tabelle" } else { "Table" } + if cols.len() > 0 {
        (if doc.meta.lang == "de" { " mit den Spalten: " } else { " with the columns: " }) + cols.join(", ")
      } else { "" }
      // Cells read from the left, with or without a figure around the table
      // (a figure would centre them); the table itself stands centred.
      let t = text(size: 0.9em, table(columns: b.cols, stroke: 0.4pt, inset: 4pt, align: left,
        ..if head > 0 { (table.header(..cells.slice(0, head).join()),) } else { () },
        ..cells.slice(head).join()))
      // Typst gives a table its summary only as the alternative text of a
      // figure, which replaces what it holds: a table with note anchors keeps
      // them reachable and goes without.
      show figure: set block(breakable: true)
      if b.at("notes", default: false) { align(center, t) } else { figure(alt: summary, t) }
    }
    // In the original's type area, where the page has one.
    if frame != none and b.t in framed {
      area = area + rise + out
    } else { out }
    if b.t != "page" { prev = b.t }
  }
  if area != none { framed-page(area-frame, area) }
  // Ornamented, a flowing text ends with a vignette.
  if ornate and flow { v(2.2em); vignette }
  if prof.at("last_pad", default: 0) > 0 { v(prof.last_pad * 1pt) }
}
