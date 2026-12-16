"""``scriptor idml``: a prepared document as an InDesign document (IDML), for
further work in a layout program.

The text is the Word document's (``scriptor docx``), placed by DesignCraft
into a document set as ``scriptor typeset --flow`` sets a book: the page and
its margins, the face, the heads, running heads and folios, the notes at the
foot of the page. What InDesign or DesignCraft makes of it is theirs: they
set the lines and break the pages anew, and the person goes on from there.

The paragraph styles are named as the Word document's (``Normal``, ``First
Paragraph``, ``Heading 1`` …), so the text takes them without a map. Two
parents: ``A`` with running head and folio, ``B`` with the folio alone for a
page that opens a chapter. The pages before the first heading (the title
pages) have no parent; the front matter is counted in Roman numbers and the
text from its first page with an Arabic number on in Arabic ones, from 1 on
a right-hand page, as the flowing PDF counts them. The pages of the original
stand in the outer margin (``marks="margin"``), each in a frame anchored where
its page begins, so that it moves with the text, or in the text in brackets
(``inline``), as Word has them.

It needs DesignCraft (ArtCraft), whose command line does the setting: found
by ``DESIGNCRAFT_CLI``, on the ``PATH`` as ``designcraft-cli`` or where its
installer puts it. The face goes beside the document in a folder ``Document
Fonts``, where InDesign and DesignCraft look for it when they open it.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from scriptor.typeset import FONT_DIR, FONT_SETS, PAPERS, PROFILES, DESIGN_FONT, DESIGNS
from scriptor.typeset.docx import write_docx
from scriptor.typeset.model import _plain, document_model

CLI_DEFAULT = Path(r"C:\Program Files\ArtCraft\DesignCraft\designcraft-cli.exe")
FONTS_FOLDER = "Document Fonts"

# The files of each face, beside the faces Typst brings. Libertinus is one of
# those and has no files here: a document asked for in it is set in Garamond.
FACE_FILES = {
    "garamond": ("EB Garamond", ["EBGaramond-Regular.ttf", "EBGaramond-Italic.ttf",
                                 "EBGaramond-Bold.ttf", "EBGaramond-BoldItalic.ttf", "OFL-EBGaramond.txt"]),
    "gentium": ("Gentium Book Plus", ["GentiumBookPlus-Regular.ttf", "GentiumBookPlus-Italic.ttf",
                                      "GentiumBookPlus-Bold.ttf", "GentiumBookPlus-BoldItalic.ttf",
                                      "OFL-GentiumBookPlus.txt"]),
    "noto": ("Noto Serif", ["NotoSerif-Regular.ttf", "NotoSerif-Italic.ttf", "NotoSerif-Bold.ttf",
                            "NotoSerif-BoldItalic.ttf", "NotoSerif-SemiBold.ttf", "OFL-Noto.txt"]),
}
HEBREW_FILES = ["NotoSerifHebrew-Regular.ttf", "NotoSerifHebrew-Bold.ttf"]

# DesignCraft's character for the number of the page it stands on.
PAGE_NUMBER = "\ue000"
VERSO_HEAD = "Running head left"        # a text variable: the volume's title (an essay's author)
RECTO_HEAD = "Running head right"       # a text variable: the chapter in force


def pt(mm: float) -> float:
    return mm * 72 / 25.4


def find_cli() -> Path:
    for c in (os.environ.get("DESIGNCRAFT_CLI"), shutil.which("designcraft-cli"), CLI_DEFAULT):
        if c and Path(c).is_file():
            return Path(c)
    raise RuntimeError("DesignCraft is not installed (or set DESIGNCRAFT_CLI to its designcraft-cli)")


@dataclass
class IdmlReport:
    out: Path
    pages: int = 0
    chapters: int = 0
    font: str = ""
    design: str = ""
    paper: str = ""
    margin: int = 0         # the pages of the original in the margin (groups)
    notes: list[str] = field(default_factory=list)

    def text(self) -> str:
        return "\n".join([f"Written: {self.out}",
                          f"IDML: {self.pages} pages, {self.chapters} chapter openings, {self.design}, "
                          f"{self.font}, {self.paper}; the face in '{FONTS_FOLDER}' beside it"]
                         + ([f"Pages of the original in the margin: {self.margin}"] if self.margin else [])
                         + [f"Note: {n}" for n in self.notes])


@dataclass
class _Setting:
    """The measures of the page and the type, as ``typeset`` takes them for
    a flowing setting on ``paper`` in ``font`` (sizes in pt, lengths in mm)."""
    width: float
    height: float
    top: float
    bottom: float
    inside: float
    outside: float
    size: float
    note: float
    folio: float
    leading: float          # Typst's leading in em: the space between the lines
    indent: float           # the first line's indent in em
    family: str
    ornate: bool

    @property
    def line(self) -> float:
        # Typst measures its leading from the baseline to the next line's
        # top edge (cap height, some 0.65 em): the distance of baselines.
        return round(self.size * (0.65 + self.leading) + 0.4, 2)

    @property
    def note_line(self) -> float:
        return round(self.note * (0.65 + 0.5) + 0.4, 2)


def _setting(paper: str, font: str, design: str) -> _Setting:
    prof = dict(PROFILES["page_for_page"], **PAPERS[paper])
    scale = FONT_SETS[font]["scale"]
    return _Setting(width=prof["width"], height=prof["height"], top=prof["top"], bottom=prof["bottom"],
                    inside=prof["inside"], outside=prof["outside"],
                    size=round(prof["size"] * scale, 2), note=round(prof["note"] * scale, 2),
                    folio=prof["folio"], leading=prof["leading"], indent=prof["indent"],
                    family=FACE_FILES[font][0], ornate=design == "ornamented")


def _style(name: str, based: str = "Normal", para: dict | None = None, chars: dict | None = None) -> dict:
    p: dict = {"name": name, "basedOn": based}
    if para:
        p["para"] = para
    if chars:
        p["chars"] = chars
    return {"command": "style.paragraph.create", "params": p}


def _lead(v: float) -> dict:
    return {"kind": "points", "value": v}


def template_commands(s: _Setting, lang: str) -> list[dict]:
    """A document with no text yet: page, styles, notes, parents."""
    em = s.size
    language = {"de": "German: 2006 Reform", "en": "English: UK", "fr": "French", "it": "Italian",
                "es": "Spanish", "nl": "Dutch: 2005 Reform"}.get(lang, "English: UK")
    head_align = "center" if s.ornate else None
    cmds: list[dict] = [
        # In points: with millimetres DesignCraft 0.22 lets a placed text flow
        # on into the void (autoflow stops after 2000 pages).
        {"command": "file.new", "params": {
            "units": "points", "width": pt(s.width), "height": pt(s.height), "facingPages": True, "pages": 1,
            "margins": {"top": pt(s.top), "bottom": pt(s.bottom), "inside": pt(s.inside), "outside": pt(s.outside)},
            "primaryTextFrame": False, "title": "Scriptor"}},
        {"command": "prefs.set", "params": {"typographersQuotes": False}},
        {"command": "style.character.create", "params": {"name": "Original page", "chars": {
            "fontStyle": "Regular", "size": round(0.75 * em, 1), "fill": "[Black]", "fillTint": 0.55}}},
        {"command": "style.character.create", "params": {"name": "Small caps", "chars": {
            "capitalization": "smallCaps", "tracking": 30.0}}},
        {"command": "style.character.create", "params": {"name": "Footnote reference", "chars": {}}},
        {"command": "style.paragraph.create", "params": {"name": "Normal", "basedOn": "[No Paragraph Style]",
            "para": {"align": "leftJustified", "firstLineIndent": s.indent * em, "hyphenate": True,
                     "keepFirst": 2, "keepLast": 2},
            "chars": {"fontFamily": s.family, "fontStyle": "Regular", "size": s.size, "leading": _lead(s.line),
                      "kerning": {"kind": "metrics"}, "language": language}}},
        # The paragraph after a head: no indent; in a book its opening words in
        # small capitals, as the PDF opens a chapter.
        _style("First Paragraph", para={"firstLineIndent": 0.0, **({"grepStyles": [
            {"style": "Small caps", "pattern": r"^\S+(\s+\S+){0,2}"}]} if s.ornate else {})}),
        _style("Heading 1", para={"align": head_align or "left", "firstLineIndent": 0.0,
                                  "spaceBefore": 1.8 * em, "spaceAfter": 1.2 * em, "startParagraph": "nextPage",
                                  "keepWithNext": 2, "hyphenate": False},
               chars={"size": round((1.3 if s.ornate else 1.2) * em, 2), "leading": _lead(round(1.3 * s.line, 2)),
                      **({} if s.ornate else {"fontStyle": "SemiBold" if s.family == "Noto Serif" else "Bold"})}),
        _style("Heading 2", para={"align": head_align or "left", "firstLineIndent": 0.0, "spaceBefore": 1.4 * em,
                                  "spaceAfter": 0.9 * em, "keepWithNext": 2, "hyphenate": False},
               chars={"fontStyle": "Italic"} if s.ornate
               else {"fontStyle": "SemiBold" if s.family == "Noto Serif" else "Bold"}),
        _style("Heading 3", para={"align": head_align or "left", "firstLineIndent": 0.0, "spaceBefore": 1.4 * em,
                                  "spaceAfter": 0.9 * em, "keepWithNext": 2, "hyphenate": False},
               chars={"capitalization": "smallCaps", "tracking": 50.0} if s.ornate else {"fontStyle": "Italic"}),
        _style("Title", para={"align": "center", "firstLineIndent": 0.0, "spaceAfter": 12.0, "hyphenate": False},
               chars={"size": round(1.8 * em, 1), "leading": _lead(round(2.2 * em, 1))}),
        _style("Subtitle", para={"align": "center", "firstLineIndent": 0.0, "spaceAfter": 8.0, "hyphenate": False},
               chars={"fontStyle": "Italic", "size": round(1.2 * em, 1), "leading": _lead(round(1.45 * em, 1))}),
        _style("Imprint", para={"align": "left", "firstLineIndent": 0.0, "hyphenate": False},
               chars={"size": s.folio, "leading": _lead(round(1.3 * s.folio, 1))}),
        _style("Colophon", based="Imprint"),
        _style("Dedication", para={"align": "center", "firstLineIndent": 0.0}, chars={"fontStyle": "Italic"}),
        _style("Entry", para={"firstLineIndent": -s.indent * em, "leftIndent": s.indent * em}),
        _style("List Paragraph", para={"firstLineIndent": 0.0, "leftIndent": s.indent * em}),
        _style("Footnote Text", para={"firstLineIndent": 0.0}, chars={"size": s.note, "leading": _lead(s.note_line)}),
        # DesignCraft 0.22 gives a note it places from Word [Basic Paragraph],
        # not the note's own style, and its Find/Change does not reach the
        # notes: [Basic Paragraph] looks as a note does. Nothing else uses it.
        {"command": "style.paragraph.edit", "params": {"name": "[Basic Paragraph]",
            "para": {"align": "leftJustified", "firstLineIndent": 0.0, "hyphenate": True},
            "chars": {"fontFamily": s.family, "fontStyle": "Regular", "size": s.note,
                      "leading": _lead(s.note_line), "language": language}}},
        # A page of the original in the outer margin (``marks="margin"``), as
        # the flowing PDF sets it: towards the text, on either side.
        _style("Margin page", based="[No Paragraph Style]",
               para={"align": "towardsSpine", "firstLineIndent": 0.0, "hyphenate": False},
               chars={"fontFamily": s.family, "fontStyle": "Regular", "size": round(0.72 * em, 2),
                      "leading": _lead(round(0.9 * em, 2)), "fill": "[Black]", "fillTint": 0.65}),
        _style("Running head", para={"align": "center", "firstLineIndent": 0.0, "hyphenate": False},
               chars={"size": s.folio, "leading": _lead(round(1.2 * s.folio, 1)),
                      **({"capitalization": "smallCaps", "tracking": 60.0} if s.ornate else {})}),
        _style("Folio", para={"align": "center", "firstLineIndent": 0.0},
               chars={"size": s.folio, "leading": _lead(round(1.2 * s.folio, 1))}),
        {"command": "footnote.options", "params": {
            "style": "arabic", "startAt": 1, "restart": "never", "paraStyle": "Footnote Text",
            "refCharStyle": "Footnote reference", "refPosition": "superscript", "separator": "\u2002",
            "spaceBefore": 0.9 * em, "spaceBetween": 0.4 * s.note, "firstBaseline": "leading",
            "rule": {"on": True, "weight": 0.4, "width": pt(0.3 * (s.width - s.inside - s.outside)), "offset": 0.0}}},
        {"command": "variables.define", "params": {"name": VERSO_HEAD, "type": "custom", "text": "Title"}},
        {"command": "variables.define", "params": {"name": RECTO_HEAD, "type": "runningHeader",
                                                   "style": "Heading 1", "use": "firstOnPage"}},
        # Parent B, for a page that opens a chapter: the folio alone, as the
        # head of the chapter says what the running head would.
        {"command": "layout.parents.new", "params": {"prefix": "B", "name": "Chapter opening"}},
    ]
    # Typst sets a header in the top margin ending at 70 % of it, a footer
    # from 30 % of the bottom margin on.
    head = (s.top * 0.7 - 5.0, s.top * 0.7)
    foot = (s.height - s.bottom * 0.7, s.height - s.bottom * 0.7 + 5.0)
    for parent, side, x0 in ((0, "left", 0.0), (0, "right", s.width), (1, "left", 0.0), (1, "right", s.width)):
        x1 = x0 + (s.outside if side == "left" else s.inside)
        x2 = x0 + s.width - (s.inside if side == "left" else s.outside)
        edge = "center" if s.ornate else side
        spread = {"kind": "parent", "index": parent}
        if parent == 0:
            cmds += [
                {"command": "frame.create", "params": {"spread": spread, "rect": [pt(x1), pt(head[0]), pt(x2), pt(head[1])],
                                                       "content": "text", "caret": True}},
                {"command": "style.paragraph.apply", "params": {"name": "Running head"}},
                {"command": "type.para", "params": {"attrs": {"align": edge, **({} if s.ornate else {
                    "ruleBelow": {"on": True, "weight": 0.4, "offset": 3.0}})}}},
                {"command": "variables.insert", "params": {"name": VERSO_HEAD if side == "left" else RECTO_HEAD}},
                {"command": "object.textFrameOptions", "params": {"verticalJustification": "bottom"}},
            ]
        cmds += [
            {"command": "frame.create", "params": {"spread": spread, "rect": [pt(x1), pt(foot[0]), pt(x2), pt(foot[1])],
                                                   "content": "text", "caret": True}},
            {"command": "style.paragraph.apply", "params": {"name": "Folio"}},
            {"command": "type.para", "params": {"attrs": {"align": edge}}},
            {"command": "text.insert", "params": {"text": PAGE_NUMBER, "raw": True}},
        ]
    return cmds


def _run(cli: Path, cmds: list[dict], *args: str) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as f:
        f.write("\n".join(json.dumps(c, ensure_ascii=False) for c in cmds) + "\n")
        script = f.name
    try:
        res = subprocess.run([str(cli), "script", script, *args], capture_output=True, text=True,
                             encoding="utf-8", errors="replace")
    finally:
        os.unlink(script)
    if res.returncode != 0:
        raise RuntimeError("DesignCraft: " + (res.stderr.strip().splitlines() or ["failed"])[-1])
    return json.loads(res.stdout) if res.stdout.strip() else {}


def _heading_pages(pdf: Path, heads: list[str], size: float) -> list[int | None]:
    """The page (from 0) of each chapter's head, in their order: the first page
    from the one before on whose lines in the size of a head its words stand
    (the contents name them smaller)."""
    import fitz

    doc = fitz.open(str(pdf))
    pages = []
    for page in doc:
        parts = [sp["text"] for b in page.get_text("dict")["blocks"] for ln in b.get("lines", [])
                 for sp in ln["spans"] if abs(sp["size"] - size) < 0.3]
        pages.append(" ".join(" ".join(parts).split()).replace("- ", ""))
    doc.close()
    out, start = [], 0
    for h in heads:
        h = " ".join(h.split())
        k = next((i for i in range(start, len(pages)) if h and h in pages[i]), None)
        out.append(k)
        if k is not None:
            start = k
    return out


def _mark_groups(marks: list[dict], texts: dict[int, bytes]) -> list[dict]:
    """The page marks as the margin shows them: marks with nothing but space
    between them (the pages of a part's title, a blank page) one group, its
    label the first and the last ("26–29"). Offsets are bytes of UTF-8."""
    groups: list[dict] = []
    for m in sorted(marks, key=lambda m: (m["story"], m["start"])):
        label = m["text"].strip().strip("[]")
        g = groups[-1] if groups else None
        if (g and g["story"] == m["story"]
                and not texts[m["story"]][g["end"]:m["start"]].decode("utf-8", "ignore").strip()):
            g["end"], g["last"] = m["end"], label
        else:
            groups.append({"story": m["story"], "start": m["start"], "end": m["end"], "first": label, "last": label})
    for g in groups:
        g["label"] = g["first"] if g["first"] == g["last"] else f"{g['first']}–{g['last']}"
    return groups


def _margin_marks(cli: Path, doc: Path, s: _Setting) -> int:
    """The pages of the original moved from the text to the outer margin: a
    stroke where the page begins, its number beside the line in a frame
    anchored there, so it moves with the text. Returns how many."""
    found = _run(cli, [{"command": "find.find", "params": {"find": "", "scope": "document",
                                                           "findFormat": {"charStyle": "Original page"}}}],
                 "--in", str(doc))["results"][0]
    if not found:
        return 0
    stories = sorted({m["story"] for m in found})
    got = _run(cli, [{"command": "story.get", "params": {"story": n}} for n in stories], "--in", str(doc))["results"]
    texts = {n: r["text"].encode("utf-8") for n, r in zip(stories, got)}
    groups = _mark_groups(found, texts)
    width, gap = pt(12.0), pt(2.5)
    cmds: list[dict] = []
    for g in groups:
        cmds += [{"command": "frame.create", "params": {"spread": 0, "rect": [0, 0, width, s.size],
                                                         "content": "text", "caret": True}},
                 {"command": "style.paragraph.apply", "params": {"name": "Margin page"}},
                 {"command": "text.insert", "params": {"text": g["label"], "raw": True}}]
    made = _run(cli, cmds, "--in", str(doc), "--save", str(doc))["results"]
    ids = [r["id"] for r in made if isinstance(r, dict) and "id" in r and "story" in r]
    if len(ids) != len(groups):
        raise RuntimeError("DesignCraft: the frames for the margin were not all made")
    cmds = []
    # From the end back, so that each change leaves the offsets before it as they were.
    for g, i in sorted(zip(groups, ids), key=lambda x: (x[0]["story"], -x[0]["start"])):
        cmds += [{"command": "story.replaceRange", "params": {"story": g["story"], "start": g["start"],
                                                             "end": g["end"], "text": "|"}},
                 # Described for a left-hand page, mirrored on a right-hand one:
                 # its top right corner a gap left of the type area, level with the line.
                 {"command": "anchored.insert", "params": {
                     "ids": [i], "story": g["story"], "pos": g["start"], "position": "custom",
                     "spineRelative": True, "xRelative": "pageMargin", "refPoint": 0, "objectPoint": 2,
                     "xOffset": -gap, "yRelative": "anchor", "yOffset": -round(0.72 * s.size, 2)}}]
    _run(cli, cmds, "--in", str(doc), "--save", str(doc))
    return len(groups)


def write_idml(master: str | Path, out: str | Path, *, lang: str | None = None, note_style: str = "auto",
               enrichments: str = "notes", note_form: str = "auto", colophon_note: str = "",
               design: str | None = None, font: str | None = None, paper: str = "octavo",
               marks: str = "margin") -> IdmlReport:
    master, out = Path(master), Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cli = find_cli()
    model = document_model(master, flow=True, note_style=note_style, lang=lang, enrichments=enrichments,
                           note_form=note_form, colophon_note=colophon_note)
    meta, blocks = model["meta"], model["blocks"]
    design = design or ("plain" if meta.get("essay") else "ornamented")
    font = font or DESIGN_FONT[design]
    report = IdmlReport(out=out, design=design, paper=paper)
    if font not in FACE_FILES:
        report.notes.append(f"{FONT_SETS[font]['name']} has no font files here; set in EB Garamond")
        font = "garamond"
    s = _setting(paper, font, design)
    report.font = s.family
    # Where the text begins: the first head after the front matter, as the
    # flowing PDF counts its pages from 1 at the first page with an Arabic number.
    body = next((k for k, b in enumerate(blocks) if b["t"] == "body"), None)
    opening = None
    if body is not None:
        first = next((b for b in blocks[body + 1:] if b["t"] == "heading"), None)
        opening = " ".join(_plain(first["runs"]).split()) if first else None

    with tempfile.TemporaryDirectory(prefix="scriptor-idml-") as tmp:
        work = Path(tmp)
        fonts = work / FONTS_FOLDER
        fonts.mkdir()
        for name in FACE_FILES[font][1] + HEBREW_FILES:
            if (FONT_DIR / name).is_file():
                shutil.copy2(FONT_DIR / name, fonts / name)
        docx = work / "text.docx"
        write_docx(master, docx, lang=lang, note_style=note_style, enrichments=enrichments,
                   note_form=note_form, colophon_note=colophon_note)
        template, placed, proof = work / "template.designcraft", work / "placed.designcraft", work / "proof.pdf"
        _run(cli, template_commands(s, (lang or meta.get("lang") or "en").split("-")[0]),
             "--sample", "--save", str(template))
        res = _run(cli, [
            {"command": "variables.define", "params": {"name": VERSO_HEAD, "type": "custom",
                                                       "text": meta.get("verso") or meta.get("short_title") or ""}},
            {"command": "file.place", "params": {"path": str(docx), "page": 1, "autoflow": True,
                "rect": [pt(s.inside), pt(s.top), pt(s.width - s.outside), pt(s.height - s.bottom)],
                "styleConflicts": "useExisting"}},
            {"command": "find.find", "params": {"find": "", "scope": "document",
                                                "findFormat": {"paraStyle": "Heading 1"}}},
        ], "--in", str(template), "--save", str(placed))
        if res["results"][1].get("overset"):
            report.notes.append("text left over at the end (overset)")
        heads = [h["text"] for h in res["results"][2]]
        if marks == "margin":
            report.margin = _margin_marks(cli, placed, s)
        # Where the chapters stand is read from the setting as it now is.
        _run(cli, [{"command": "prefs.set", "params": {}}], "--in", str(placed), "--export", str(proof))
        pages = _heading_pages(proof, heads, round((1.3 if s.ornate else 1.2) * s.size, 2))
        found = [k for k in pages if k is not None]
        if len(found) < len(heads):
            report.notes.append(f"{len(heads) - len(found)} chapter heads not found on their page; "
                                "their pages keep parent A")
        cmds: list[dict] = []
        k = next((pages[i] for i, h in enumerate(heads)
                  if " ".join(h.split()) == opening and pages[i] is not None), None) if opening else None
        if k is not None and k % 2 == 1:
            # Page 1 is a right-hand page; where the front matter ends on one,
            # an empty left-hand page comes between.
            cmds.append({"command": "layout.pages.insert", "params": {"count": 1, "after": k - 1, "parent": "[None]"}})
            pages = [x + 1 if x is not None and x >= k else x for x in pages]
            found = [x + 1 if x >= k else x for x in found]
            k += 1
        if found and found[0] > 0:
            cmds.append({"command": "layout.pages.applyParent", "params": {"pages": list(range(found[0])), "parent": None}})
        if found:
            cmds.append({"command": "layout.pages.applyParent", "params": {"pages": sorted(set(found)), "parent": "B"}})
        if k is not None and k > 0:
            cmds += [{"command": "layout.section", "params": {"page": 1, "startNumber": 1, "style": "lowerRoman"}},
                     {"command": "layout.section", "params": {"page": k + 1, "startNumber": 1, "style": "arabic"}}]
        cmds += [{"command": "document.inspect", "params": {}},
                 {"command": "file.saveACopy", "params": {"path": str(out.resolve()), "allowLoss": True}}]
        res = _run(cli, cmds, "--in", str(placed))
        report.pages = res["results"][-2].get("pageCount", 0)
        report.chapters = len(set(found))
        if w := res["results"][-1].get("warnings"):
            report.notes += [str(x) for x in w]
        target = out.parent / FONTS_FOLDER
        target.mkdir(exist_ok=True)
        for f in fonts.iterdir():
            if not (target / f.name).is_file():
                shutil.copy2(f, target / f.name)
    if any(b["t"] in ("image", "titleimage") for b in blocks):
        report.notes.append("DesignCraft does not take the images from the Word document: place them by hand")
    return report


def main(src: Path, out: Path | None, lang: str | None, note_style: str = "auto", enrichments: str = "notes",
         note_form: str = "auto", colophon_note: str = "", design: str | None = None,
         font: str | None = None, paper: str = "octavo", marks: str = "margin") -> int:
    out = out or Path.cwd() / f"{src.stem}.idml"
    if design is not None and design not in DESIGNS:
        raise ValueError(f"unknown design {design!r}")
    print(write_idml(src, out, lang=lang, note_style=note_style, enrichments=enrichments, note_form=note_form,
                     colophon_note=colophon_note, design=design, font=font, paper=paper,
                     marks=marks).text())
    return 0
