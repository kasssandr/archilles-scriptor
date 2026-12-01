// Scriptor typesetting template.
//
// Reads doc.json, written by scriptor.typeset: blocks and runs of plain text,
// never markup. Every page marker of the master forces a new page, so each
// printed page of the source is set on pages of its own: one in the
// reference profile, two in the tablet profile (a left, b right). Where a
// source page needs more, it runs on, and the footer counts the pages with
// letters (50a, 50b). The printed labels in the footer are the citation
// addresses; the driver writes the same labels into the PDF.

#let doc = json("doc.json")
#let prof = doc.profile
#let even = prof.per_page == 2
#let letters = "abcdefghijklmnopqrstuvwxyz"

// The label of the physical page `p`: the label of the last page marker at
// or before it, with a letter where its source page spans several pages.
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

#set document(title: doc.meta.title, author: if doc.meta.author != "" { doc.meta.author } else { () })
#set page(
  width: prof.width * 1mm,
  height: prof.height * 1mm,
  margin: (top: prof.top * 1mm, bottom: prof.bottom * 1mm,
           inside: prof.inside * 1mm, outside: prof.outside * 1mm),
  footer: context {
    let l = label-of(here().page())
    if l != none { align(center, text(size: prof.folio * 1pt, l)) }
  },
)
#set text(font: prof.fonts, size: prof.size * 1pt, lang: doc.meta.lang, hyphenate: true)
#set par(justify: true, leading: prof.leading * 1em, spacing: prof.leading * 1em,
         first-line-indent: prof.indent * 1em)
#set footnote.entry(separator: line(length: 30%, stroke: 0.4pt), clearance: 0.9em,
                    gap: 0.4em, indent: 0pt)
#show footnote.entry: set text(size: prof.note * 1pt)
#show footnote.entry: set par(leading: 0.5em, first-line-indent: 0pt, hanging-indent: 0pt)

#set heading(numbering: none)
#show heading: it => {
  set par(first-line-indent: 0pt, justify: false)
  let size = if it.level == 1 { 1.3em } else if it.level == 2 { 1.12em } else { 1em }
  let style = if it.level >= 3 { "italic" } else { "normal" }
  block(above: 1.8em, below: 1.1em, sticky: true,
        text(size: size, style: style, weight: "regular", it.body))
}

#let runs(rs) = {
  for r in rs {
    if r.t == "text" {
      let body = if "lang" in r { text(lang: r.lang, r.s) } else { [#r.s] }
      if r.at("i", default: false) { body = emph(body) }
      if r.at("b", default: false) { body = strong(body) }
      body
    } else if r.t == "note" {
      let n = doc.notes.at(str(r.id), default: none)
      if n == none { super[#str(r.id)] } else {
        footnote(numbering: (..x) => n.printed, [#h(0.3em)#runs(n.runs)])
      }
    } else if r.t == "br" {
      linebreak()
    }
  }
}

// Title page: what the volume is, and where this setting comes from.
#if prof.title_page {
  set par(first-line-indent: 0pt, justify: false)
  align(center + horizon, {
    if doc.meta.author != "" { text(size: 1.1em, doc.meta.author); v(1.2em) }
    text(size: 1.6em, doc.meta.title)
    if doc.meta.source != "" { v(1.2em); text(size: 0.95em, style: "italic", doc.meta.source) }
  })
  place(bottom + center, text(size: 0.75em, doc.provenance))
  if even { pagebreak(to: "odd") } else { pagebreak() }
}

#for b in doc.blocks {
  if b.t == "page" {
    if not b.at("first", default: false) {
      if even { pagebreak(to: "odd") } else { pagebreak() }
    }
    context [#metadata((label: b.label, page: here().page())) <pmark>]
  } else if b.t == "heading" {
    heading(level: calc.min(b.depth, 6), runs(b.runs))
  } else if b.t == "para" {
    if b.at("cont", default: false) {
      par(first-line-indent: 0pt, runs(b.runs))
    } else {
      par(runs(b.runs))
    }
  } else if b.t == "item" {
    pad(left: b.level * 1.2em,
        par(first-line-indent: 0pt, hanging-indent: 1em, justify: false, runs(b.runs)))
  } else if b.t == "quote" {
    pad(left: 1.5em, right: 1em, text(size: 0.93em, par(first-line-indent: 0pt, runs(b.runs))))
  } else if b.t == "table" {
    set par(first-line-indent: 0pt, justify: false)
    // One level only: a cell is itself a list of runs, which flatten() would
    // take apart as well.
    text(size: 0.9em, table(columns: b.cols, stroke: 0.4pt, inset: 4pt,
                            ..b.rows.map(row => row.map(c => runs(c))).join()))
  }
}
