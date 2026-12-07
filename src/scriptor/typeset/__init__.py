"""``scriptor typeset``: a prepared document set again as a PDF, page for page.

Every printed page of the source keeps its address. In the ``reference``
profile each source page is set on a page of its own; where a page needs more
room -- a translation runs longer than its original -- it runs on to a second
page, and the two are labelled ``50a`` and ``50b`` instead of pushing the
rest of the volume out of step. In the ``tablet`` profile each source page is
set on two pages in larger type, ``a`` on the left and ``b`` on the right of a
tablet held sideways; a page that needs more takes four, never three, so that
``a`` stays left. In the ``synopse`` profile each source page is set on
exactly one page, as long as it needs to be: a page for the screen, read
beside the original's page, never printed. Given the original's PDF
(``original``), the synopse becomes one file of spreads: the original's
page on the left, the translation's on the right, for any PDF viewer that
shows two pages at a time, offline.

Every setting carries in its document information which page of the source
PDF each of its pages stands for (``ScriptorSourcePages``), where the
pagination sidecar knows it, so that a reader can show the two side by side.

The size of the type is chosen once for the whole volume, never page by page:
a page set tighter than its neighbours shows when one leafs through. The
report counts the pages that ran over, which is the measure for choosing the
size. In the ``reference`` profile a page that runs over also turns every
page after it from recto to verso, out of step with the source; there the
size goes on down, as far as the profile's floor allows, until no page runs
over, and only where that cannot be reached is a share of a/b pages taken.

Requires the optional dependencies ``typst`` and ``pypdf``
(``pip install archilles-scriptor[pdf]``).
"""
from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from scriptor.typeset.model import document_model

TEMPLATE = Path(__file__).with_name("template.typ")

# Sizes in millimetres and points. The reference page is a scholarly octavo;
# the tablet page is half of a tablet held sideways (two of them side by side
# make 3:2), with even margins because a/b pages have no binding.
PROFILES: dict[str, dict] = {
    "reference": {
        "per_page": 1, "width": 150, "height": 225,
        "top": 20, "bottom": 24, "inside": 22, "outside": 18,
        "size": 10.5, "min_size": 9.0, "note": 8.5, "folio": 8.5,
        "leading": 0.58, "indent": 1.2, "parity": True, "running_heads": True,
    },
    "tablet": {
        "per_page": 2, "width": 120, "height": 160,
        "top": 12, "bottom": 16, "inside": 12, "outside": 12,
        "size": 11.5, "min_size": 10.0, "note": 9.5, "folio": 8.5,
        "leading": 0.62, "indent": 1.2, "running_heads": True,
    },
    # Half a tablet held sideways, beside the original; the height follows
    # the page's text, so the size need not be fitted.
    "synopse": {
        "per_page": 1, "width": 120, "height": None, "auto_height": True,
        "top": 10, "bottom": 12, "inside": 10, "outside": 10,
        "size": 11.5, "min_size": 11.5, "note": 9.5, "folio": 8.5,
        "leading": 0.62, "indent": 1.2,
    },
}
FONTS = ["Libertinus Serif", "New Computer Modern"]
# The share of source pages that may run over (and be split a/b) once the
# size is chosen. The size is lowered for the whole volume, a quarter point at
# a time, until no more than this share runs over -- or the profile's floor is
# reached, below which the type would no longer read comfortably.
FIT_SHARE = 0.05
FIT_STEP = 0.25
# The type may not grow past the profile's size: a short page does not ask
# for a larger face, it ends early, as a page ends before a chapter.


@dataclass
class Report:
    pdf: Path
    pages: int = 0                       # physical pages of the PDF
    source_pages: int = 0                # page markers set
    overflow: list[str] = field(default_factory=list)   # labels that ran over
    profile: str = "reference"
    size: float = 0.0                    # the type size chosen for the volume
    tried: list[tuple[float, float]] = field(default_factory=list)  # (size, share)
    flow: bool = False                   # set without the source's pages
    missing_images: list[str] = field(default_factory=list)  # named, not found, left out
    note_style: dict | None = None       # {"original": …, "set": …} (scriptor.notestyle)
    note_form: dict | None = None        # {"original": …, "set": …} (notestyle.resolve_form)
    additions: int = 0                   # added translations set as lettered notes

    @property
    def overflow_share(self) -> float:
        return len(self.overflow) / self.source_pages if self.source_pages else 0.0

    def text(self) -> str:
        per = PROFILES[self.profile]["per_page"]
        from scriptor.notestyle import report, report_form

        missing = ([f"Images not found, left out: {', '.join(self.missing_images)}"]
                   if self.missing_images else []) + report(self.note_style) + report_form(
            self.note_form) + (
            [f"Added translations as lettered notes: {self.additions}"] if self.additions else [])
        if self.flow:
            return "\n".join([f"Written: {self.pdf}",
                              f"Profile: {self.profile}, flowing, type {self.size:g} pt",
                              f"PDF pages: {self.pages}"] + missing)
        lines = [
            f"Written: {self.pdf}",
            f"Profile: {self.profile} ({per} page{'s' if per > 1 else ''} per source page), "
            f"type {self.size:g} pt"
            + (" (tried " + ", ".join(f"{s:g} pt: {r:.0%}" for s, r in self.tried) + ")"
               if len(self.tried) > 1 else ""),
            f"Source pages: {self.source_pages}, PDF pages: {self.pages}",
            f"Ran over: {len(self.overflow)} ({self.overflow_share:.1%})"
            + (f" -- {', '.join(self.overflow[:20])}{' …' if len(self.overflow) > 20 else ''}"
               if self.overflow else ""),
        ]
        return "\n".join(lines + missing)


def _provenance(model: dict, profile: str) -> str:
    meta = model["meta"]
    lettered = (" Übersetzungen, die dem Text hinzugefügt sind, stehen als Fußnoten mit "
                "Buchstaben (a, b, c, durch den Band gezählt); kurze Wendungen "
                "behalten ihre Übersetzung in eckigen Klammern im Text."
                if meta.get("additions") else "")
    per = PROFILES[profile]["per_page"]
    how = ("Jede Seite der Vorlage steht auf einer eigenen Seite; reicht eine nicht, "
           "folgen 50a, 50b." if per == 1 else
           "Jede Seite der Vorlage steht auf zwei Seiten (a links, b rechts).")
    if PROFILES[profile].get("auto_height"):
        how = ("Jede Seite der Vorlage steht auf genau einer Seite, so lang wie nötig, "
               "zum Lesen neben dem Original.")
    if meta.get("flow"):
        return (f"Neusatz aus dem Scriptor-Master „{meta['master']}“, {date.today().isoformat()}. "
                "Fließend gesetzt: Die Seitenzahlen sind die dieses Satzes; wo eine Seite "
                "der Vorlage beginnt, steht ihre Zahl in eckigen Klammern im Text. "
                "Zitiert wird nach der Vorlage." + lettered)
    version = f", Format {meta['format_version']}" if meta["format_version"] else ""
    titled = (" Die Titelseite ist die der Vorlage, als Bild."
              if any(b["t"] == "titleimage" for b in model["blocks"]) else "")
    return (f"Neusatz aus dem Scriptor-Master „{meta['master']}“{version}, "
            f"{date.today().isoformat()}. Die Seitenzahlen am Fuß sind die der Vorlage. "
            f"{how}{titled}{lettered}")


def _labels(marks: list[dict], total: int, per_page: int) -> tuple[list[str], list[str]]:
    """The label of every physical page, and the source pages that ran over."""
    labels = [""] * total
    overflow = []
    starts = [m["page"] for m in marks] + [total + 1]
    for i, m in enumerate(marks):
        span = starts[i + 1] - starts[i]
        if span > per_page:
            overflow.append(m["label"])
        for k in range(span):
            p = starts[i] + k
            if 1 <= p <= total:
                labels[p - 1] = (m["label"] if span == 1 and per_page == 1
                                 else m["label"] + "abcdefghijklmnopqrstuvwxyz"[min(k, 25)])
    return labels, overflow


def _compile(model: dict, prof: dict, size: float) -> tuple[bytes, list[dict], int]:
    """One setting of the volume at ``size``: the PDF, the page markers with
    the physical page each landed on, and the number of pages."""
    import pypdf
    import typst

    scale = size / prof["size"]
    model = dict(model, profile=dict(prof, size=size, note=round(prof["note"] * scale, 2)))
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        shutil.copyfile(TEMPLATE, tmp / "main.typ")
        # Typst reads files only below its root: the images go there, under
        # names of their own.
        blocks = []
        for k, b in enumerate(model["blocks"]):
            if b["t"] in ("image", "titleimage") and b.get("path"):
                (tmp / "img").mkdir(exist_ok=True)
                name = f"img/{k}{Path(b['path']).suffix.lower()}"
                shutil.copyfile(b["path"], tmp / name)
                b = dict(b, file=name)
            blocks.append(b)
        model = dict(model, blocks=blocks)
        (tmp / "doc.json").write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
        compiler = typst.Compiler(str(tmp / "main.typ"), root=str(tmp))
        pdf = compiler.compile()
        marks = json.loads(compiler.query("<pmark>", field="value"))
        if model["meta"].get("flow"):
            # Where the text begins: the pages before it are front matter.
            starts = json.loads(compiler.query("<bodystart>", field="value"))
            marks = [{"label": "", "page": starts[0]["page"]}] if starts else []
    return pdf, marks, len(pypdf.PdfReader(io.BytesIO(pdf)).pages)


_ROMAN = [(1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
          (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]


def _roman_value(label: str) -> int | None:
    """The value of a Roman label ("vii", "VII" -> 7), None for others."""
    if not label or not re.fullmatch(r"[ivxlcdm]+|[IVXLCDM]+", label):
        return None
    value, rest = 0, label.lower()
    for n, sym in _ROMAN:
        while rest.startswith(sym):
            value += n
            rest = rest[len(sym):]
    return value if not rest else None


def _front_start(front: int, first_label: str) -> int:
    """The Roman number of the first page of the front matter.

    Where the source's own front matter begins with a Roman page (a preface
    on vii), the front matter set before it counts up to that page, as the
    source's did; otherwise it counts from i.
    """
    v = _roman_value(first_label)
    return v - front if v is not None and v > front else 1


def _to_roman(n: int) -> str:
    out = ""
    for value, sym in _ROMAN:
        while n >= value:
            out += sym
            n -= value
    return out


def _with_original(writer, own: list[str], pairs: list[list], original: Path) -> list[str]:
    """Put the original's page in front of every page of a synopse setting,
    so that a viewer showing two pages at a time shows them side by side.

    Which page of the original belongs to which: the pagination sidecar's
    ``[label, pos]`` where there is one, else the original's page labels; a
    label that recurs is matched by its occurrence (the second "1" with the
    second "1"). A page without a partner -- the title, the contents -- gets
    a blank page on its left. Returns the label of every page now.
    """
    import pypdf
    from pypdf.generic import NameObject

    source = pypdf.PdfReader(str(original))
    if pairs:
        listed = [(str(label), int(pos) - 1) for label, pos in pairs]
    else:
        listed = [(label, i) for i, label in enumerate(source.page_labels)]
    where: dict[tuple[str, int], int] = {}
    seen: dict[str, int] = {}
    for label, idx in listed:
        seen[label] = seen.get(label, 0) + 1
        where[(label, seen[label])] = idx
    count: dict[str, int] = {}
    labels: list[str] = []
    # From the back, so that every index in front stays where it was.
    partners = []
    for label in own:
        count[label] = count.get(label, 0) + 1
        partners.append(where.get((label, count[label])))
    for i in reversed(range(len(own))):
        idx = partners[i]
        if idx is not None and 0 <= idx < len(source.pages):
            writer.insert_page(source.pages[idx], i)
            page = writer.pages[i]
            if "/Annots" in page:
                # The original's own links point into a file that is not here.
                del page[NameObject("/Annots")]
        else:
            box = writer.pages[i].mediabox
            writer.insert_blank_page(width=box.width, height=box.height, index=i)
    for label in own:
        labels += [label, label]
    return labels


def _source_pages(master: Path, sidecar: str | Path | None) -> list[list]:
    """``[label, pos]`` for every page the pagination sidecar knows, in its
    order: which physical page of the source PDF carries which label."""
    path = Path(sidecar) if sidecar else master.with_name(master.name + ".pagination.json")
    if not path.exists():
        return []
    pages = json.loads(path.read_text(encoding="utf-8")).get("pages", [])
    return [[p["label"], p["pos"]] for p in pages
            if p.get("label") is not None and p.get("pos") is not None]


def typeset(master: str | Path, out: str | Path, profile: str = "reference", *,
            size: float | None = None, title_page: bool = True,
            lang: str | None = None, flow: bool = False, marks: str = "inline",
            source_pages: str | Path | None = None,
            original: str | Path | None = None, note_style: str = "auto",
            added: str = "notes", running_heads: bool = True,
            note_form: str = "auto") -> Report:
    """Set ``master`` as a PDF at ``out``.

    Without ``size`` the type size is fitted to the volume (``FIT_SHARE``);
    with it, that size is used as given. With ``flow`` the text runs on
    without the source's pages and is set at the profile's size; ``marks``
    says where the source's page numbers stand then: ``inline`` in brackets
    in the text, ``margin`` in the outer margin beside the line, with a
    stroke in the text where the page begins.

    ``source_pages`` is the pagination sidecar (spec §6.3) that says which
    page of the source PDF carries which label; by default the master's own.
    A translation has none of its own and is given its original's.

    ``note_style`` says on which side of the punctuation the note numbers
    stand (``scriptor.notestyle``): by default the original's, unless the
    language the volume is set in forbids it. ``added`` says where translations
    added to the text go (``typeset.additions``). ``note_form`` prints the
    numbers raised or raised with a bracket, by default as the original does.
    ``running_heads`` sets the
    volume's title and the chapter at the head of the page, where the profile
    has room for them.
    """
    import pypdf

    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r} (known: {', '.join(PROFILES)})")
    if original is not None and (flow or not PROFILES[profile].get("auto_height")):
        raise ValueError("an original goes along only with the synopse profile")
    if marks not in ("inline", "margin"):
        raise ValueError(f"unknown marks {marks!r} (known: inline, margin)")
    master, out = Path(master), Path(out)
    model = document_model(master, flow=flow, note_style=note_style, lang=lang, added=added,
                           note_form=note_form)
    prof = dict(PROFILES[profile], fonts=FONTS, title_page=title_page, marks=marks)
    prof["running_heads"] = running_heads and prof.get("running_heads", False)
    if lang:
        model["meta"]["lang"] = lang
    model["provenance"] = _provenance(model, profile)

    tried: list[tuple[float, float]] = []
    candidates = [size] if size is not None else []
    if size is None and flow:
        candidates.append(prof["size"])
    elif size is None:
        s = prof["size"]
        while s >= prof["min_size"] - 1e-9:
            candidates.append(round(s, 2))
            s -= FIT_STEP
    chosen = setting = None
    for s in candidates:
        pdf, pmarks, total = _compile(model, prof, s)
        if flow:
            chosen = (s, pdf, pmarks, total, [], [])
            tried.append((s, 0.0))
            break
        labels, overflow = _labels(pmarks, total, prof["per_page"])
        share = len(overflow) / len(pmarks) if pmarks else 0.0
        tried.append((s, share))
        setting = (s, pdf, pmarks, total, labels, overflow)
        if not overflow:
            chosen = setting
            break
        # One page may always run over: that is what a/b is for, and in a
        # short article one page is already more than the share. Where a
        # page run over puts the rest out of recto and verso, a smaller size
        # without one is looked for first, down to the floor.
        if chosen is None and len(overflow) <= max(1, int(FIT_SHARE * len(pmarks))):
            chosen = setting
            if not prof.get("parity"):
                break
    s, pdf, pmarks, total, labels, overflow = chosen or setting

    reader = pypdf.PdfReader(io.BytesIO(pdf))
    writer = pypdf.PdfWriter(clone_from=reader)
    pairs = _source_pages(master, source_pages)
    if pairs:
        writer.add_metadata({"/ScriptorSourcePages": json.dumps(pairs, ensure_ascii=False)})
    body = pmarks[0]["page"] - 1 if pmarks else total
    if body:
        # The front matter counts in the source's own figures: "I" before "II".
        first = pmarks[0]["label"] if pmarks else ""
        writer.set_page_label(0, body - 1,
                              style="/R" if _roman_value(first) and first.isupper() else "/r",
                              start=_front_start(body, first))
    if original is not None:
        # The synopsis in one file: the original's page on the left of every
        # spread, the translation's page on the right.
        start = _front_start(body, pmarks[0]["label"] if pmarks else "")
        own = [_to_roman(start + i) if i < body else labels[i] for i in range(total)]
        for i, label in enumerate(_with_original(writer, own, pairs, Path(original))):
            writer.set_page_label(i, i, prefix=label)
        writer.page_layout = "/TwoPageLeft"
    elif flow and body < total:
        writer.set_page_label(body, total - 1, style="/D", start=1)
    else:
        for i, label in enumerate(labels):
            if label:
                writer.set_page_label(i, i, prefix=label)
    if prof["per_page"] == 2 and not flow:
        writer.page_layout = "/TwoPageLeft"
    # The window shows the title, not the file name; and the file keeps the
    # version Typst wrote (pypdf would declare 1.3, older than tagged PDF).
    writer.create_viewer_preferences()
    writer.viewer_preferences.display_doctitle = True
    writer.pdf_header = reader.pdf_header
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as fh:
        writer.write(fh)
    return Report(pdf=out, pages=total, source_pages=0 if flow else len(pmarks),
                  overflow=overflow, profile=profile, size=s, tried=tried,
                  flow=flow, missing_images=model["missing_images"],
                  note_style=model["meta"].get("note_style"),
                  note_form=model["meta"].get("note_form"),
                  additions=model["meta"].get("additions", 0))


def main(src: Path, out: Path | None, profile: str, size: float | None,
         title_page: bool, lang: str | None, flow: bool = False, marks: str = "inline",
         check: bool = False, source_pages: Path | None = None,
         original: Path | None = None, note_style: str = "auto", added: str = "notes",
         running_heads: bool = True, note_form: str = "auto") -> int:
    try:
        import pypdf  # noqa: F401
        import typst  # noqa: F401
    except ImportError:
        print("scriptor typeset needs the optional dependencies: "
              "pip install 'archilles-scriptor[pdf]' (typst, pypdf)")
        return 2
    out = out or Path.cwd() / (f"{src.stem}.{profile}{'.flow' if flow else ''}"
                               f"{'.mit-original' if original else ''}.pdf")
    report = typeset(src, out, profile, size=size, title_page=title_page, lang=lang, flow=flow,
                     marks=marks, source_pages=source_pages, original=original,
                     note_style=note_style, added=added, running_heads=running_heads,
                     note_form=note_form)
    print(report.text())
    if check:
        from scriptor.typeset.acceptance import accept

        acceptance = accept(out)
        print(acceptance.text())
        if acceptance.checked and not acceptance.ok:
            return 1
    return 0
