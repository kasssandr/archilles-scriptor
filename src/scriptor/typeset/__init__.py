"""``scriptor typeset``: a prepared document set again as a PDF, page for page.

Every printed page of the source keeps its address. In the ``reference``
profile each source page is set on a page of its own; where a page needs more
room -- a translation runs longer than its original -- it runs on to a second
page, and the two are labelled ``50a`` and ``50b`` instead of pushing the
rest of the volume out of step. In the ``tablet`` profile each source page is
set on two pages in larger type, ``a`` on the left and ``b`` on the right of a
tablet held sideways; a page that needs more takes four, never three, so that
``a`` stays left.

The size of the type is chosen once for the whole volume, never page by page:
a page set tighter than its neighbours shows when one leafs through. The
report counts the pages that ran over, which is the measure for choosing the
size.

Requires the optional dependencies ``typst`` and ``pypdf``
(``pip install archilles-scriptor[pdf]``).
"""
from __future__ import annotations

import io
import json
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
        "leading": 0.58, "indent": 1.2,
    },
    "tablet": {
        "per_page": 2, "width": 120, "height": 160,
        "top": 12, "bottom": 16, "inside": 12, "outside": 12,
        "size": 11.5, "min_size": 10.0, "note": 9.5, "folio": 8.5,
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

    @property
    def overflow_share(self) -> float:
        return len(self.overflow) / self.source_pages if self.source_pages else 0.0

    def text(self) -> str:
        per = PROFILES[self.profile]["per_page"]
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
        return "\n".join(lines)


def _provenance(model: dict, profile: str) -> str:
    meta = model["meta"]
    per = PROFILES[profile]["per_page"]
    how = ("Jede Seite der Vorlage steht auf einer eigenen Seite; reicht eine nicht, "
           "folgen 50a, 50b." if per == 1 else
           "Jede Seite der Vorlage steht auf zwei Seiten (a links, b rechts).")
    version = f", Format {meta['format_version']}" if meta["format_version"] else ""
    return (f"Neusatz aus dem Scriptor-Master „{meta['master']}“{version}, "
            f"{date.today().isoformat()}. Die Seitenzahlen am Fuß sind die der Vorlage. {how}")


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
        (tmp / "doc.json").write_text(json.dumps(model, ensure_ascii=False), encoding="utf-8")
        compiler = typst.Compiler(str(tmp / "main.typ"), root=str(tmp))
        pdf = compiler.compile()
        marks = json.loads(compiler.query("<pmark>", field="value"))
    return pdf, marks, len(pypdf.PdfReader(io.BytesIO(pdf)).pages)


def typeset(master: str | Path, out: str | Path, profile: str = "reference", *,
            size: float | None = None, title_page: bool = True,
            lang: str | None = None) -> Report:
    """Set ``master`` as a PDF at ``out``.

    Without ``size`` the type size is fitted to the volume (``FIT_SHARE``);
    with it, that size is used as given.
    """
    import pypdf

    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r} (known: {', '.join(PROFILES)})")
    master, out = Path(master), Path(out)
    model = document_model(master)
    prof = dict(PROFILES[profile], fonts=FONTS, title_page=title_page)
    if lang:
        model["meta"]["lang"] = lang
    model["provenance"] = _provenance(model, profile)

    tried: list[tuple[float, float]] = []
    candidates = [size] if size is not None else []
    if size is None:
        s = prof["size"]
        while s >= prof["min_size"] - 1e-9:
            candidates.append(round(s, 2))
            s -= FIT_STEP
    for s in candidates:
        pdf, marks, total = _compile(model, prof, s)
        labels, overflow = _labels(marks, total, prof["per_page"])
        share = len(overflow) / len(marks) if marks else 0.0
        tried.append((s, share))
        # One page may always run over: that is what a/b is for, and in a
        # short article one page is already more than the share.
        if len(overflow) <= max(1, int(FIT_SHARE * len(marks))):
            break

    reader = pypdf.PdfReader(io.BytesIO(pdf))
    writer = pypdf.PdfWriter(clone_from=reader)
    front = 0
    for i, label in enumerate(labels):
        if label:
            writer.set_page_label(i, i, prefix=label)
        else:
            front += 1
            writer.set_page_label(i, i, prefix=f"T{front}")
    if prof["per_page"] == 2:
        writer.page_layout = "/TwoPageLeft"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as fh:
        writer.write(fh)
    return Report(pdf=out, pages=total, source_pages=len(marks), overflow=overflow,
                  profile=profile, size=tried[-1][0], tried=tried)


def main(src: Path, out: Path | None, profile: str, size: float | None,
         title_page: bool, lang: str | None) -> int:
    try:
        import pypdf  # noqa: F401
        import typst  # noqa: F401
    except ImportError:
        print("scriptor typeset needs the optional dependencies: "
              "pip install 'archilles-scriptor[pdf]' (typst, pypdf)")
        return 2
    out = out or Path.cwd() / f"{src.stem}.{profile}.pdf"
    report = typeset(src, out, profile, size=size, title_page=title_page, lang=lang)
    print(report.text())
    return 0
