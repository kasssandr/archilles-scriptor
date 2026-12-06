"""End-to-end orchestration: PDF -> per-page TXT -> Markdown/TXT."""

from __future__ import annotations

from pathlib import Path

from scriptor._text import plural
from scriptor.extract import pymupdf_backend
from scriptor.reflow.core import main as reflow_main


def extract(
    pdf_path: str | Path,
    out_dir: str | Path,
    *,
    emit_txt: bool = False,
    ocr_lang: str | None = None,
) -> list[Path]:
    """The text layer, or -- with ``ocr_lang`` ("deu", "deu+lat") -- the page
    images read by Tesseract. Which one is the caller's decision."""
    if ocr_lang:
        from scriptor.extract import ocr_backend
        return ocr_backend.extract(pdf_path, out_dir, lang=ocr_lang)
    return pymupdf_backend.extract(pdf_path, out_dir, emit_txt=emit_txt)


def reflow(
    src_dir: str | Path,
    out_path: str | Path,
    fmt: str | None = None,
    decisions: str | Path | None = None,
    ocr_profile: str | Path | None = None,
    chunking_strategy: str = "scientific",
) -> list[tuple[int, int, str]]:
    """Returns (physical page, printed number, class) of every footnote still
    uncertain (``Annotator.open_notes``)."""
    return reflow_main(
        str(src_dir),
        str(out_path),
        fmt,
        str(decisions) if decisions else None,
        str(ocr_profile) if ocr_profile else None,
        chunking_strategy,
    )


def run_all(
    pdf_path: str | Path,
    out_path: str | Path,
    fmt: str | None = None,
    pages_dir: str | Path | None = None,
    decisions: str | Path | None = None,
    ocr_profile: str | Path | None = None,
    chunking_strategy: str = "scientific",
    ocr_lang: str | None = None,
    witness_lang: str | None = "eng",
    ask: str | None = None,
) -> None:
    """``witness_lang`` is the Tesseract language for a second reading of the
    pages that hold an orphaned footnote (the book's language reads its words
    best; ``None`` reads nothing). Where that reading finds markers, the reflow
    runs once more with it.

    ``ask`` ("gemini") then asks a vision model, in one request, about the
    footnotes still orphaned or placed only by the image, and reflows once more
    with its answers (``extract/ask.py``). Off unless asked for: it spends the
    user's quota."""
    pdf_path = Path(pdf_path)
    out_path = Path(out_path)
    if pages_dir is None:
        pages_dir = out_path.parent / f"{out_path.stem}_pages"
    from scriptor._runlog import run_log

    # One log for both stages, so the backend's messages (white ink, pages
    # without a text layer) stand in it beside the reflow's.
    with run_log(out_path):
        extract(pdf_path, pages_dir, ocr_lang=ocr_lang)
        open_notes = reflow(pages_dir, out_path, fmt, decisions, ocr_profile, chunking_strategy)
        orphans = sorted({page for page, _num, cls in open_notes if cls == "orphan"})
        if witness_lang and orphans and not ocr_lang:
            # A page read by OCR already is the image; reading it again says nothing new.
            if read_witness_pages(pdf_path, pages_dir, orphans, witness_lang):
                open_notes = reflow(pages_dir, out_path, fmt, decisions, ocr_profile,
                                    chunking_strategy)
        if ask:
            questions = [(page, num) for page, num, cls in open_notes
                         if cls in ("orphan", "image")]
            if ask_model(pdf_path, pages_dir, questions):
                reflow(pages_dir, out_path, fmt, decisions, ocr_profile, chunking_strategy)


def ask_model(pdf_path: str | Path, pages_dir: str | Path,
              questions: list[tuple[int, int]]) -> int:
    """Ask a vision model about ``questions`` (physical page, printed number);
    how many answers came back. A missing key or a spent quota is reported, not
    raised: the book is finished without the answers."""
    import sys

    from scriptor.extract import ask

    try:
        return ask.ask(pdf_path, pages_dir, questions)
    except ask.AskUnavailable as err:
        print(f"Page image: the vision model was not asked -- {err}", file=sys.stderr)
        return 0


def read_witness_pages(pdf_path: str | Path, pages_dir: str | Path, pages: list[int],
                       lang: str) -> int:
    """Read ``pages`` (physical, 1-based) from their image into
    ``<pages_dir>/image/``, where the reflow finds them. A page read before is
    not read again. Returns how many pages were read now."""
    import sys

    import pymupdf

    from scriptor.extract import ocr_backend
    from scriptor.page import dumps
    from scriptor.reflow.witness import IMAGE_DIR

    folder = Path(pages_dir) / IMAGE_DIR
    todo = [n for n in pages if not (folder / f"{n:08d}.json").exists()]
    if not todo:
        return 0
    try:
        exe = ocr_backend.require(lang)
    except ocr_backend.OcrUnavailable as err:
        print(f"Page image: {plural(len(pages), 'page')} with orphaned footnotes "
              f"not read again -- {err}", file=sys.stderr)
        return 0
    folder.mkdir(parents=True, exist_ok=True)
    with pymupdf.open(pdf_path) as doc:
        for n in todo:
            if not 1 <= n <= len(doc):
                continue
            page = ocr_backend.read_page(doc[n - 1], n, lang=lang, glyphs=True, exe=exe)
            (folder / f"{n:08d}.json").write_text(dumps(page), encoding="utf-8")
    print(f"Page image: {plural(len(todo), 'page')} with orphaned footnotes read again "
          f"({lang})", file=sys.stderr)
    return len(todo)


def headings(master_path: str | Path, *, dry_run: bool = False):
    """Write the volume's own division into an already edited master.

    The second entrance (Gliederungsmodell §4.5): the reflow places headings
    while it still has the pages, this places them out of the finished
    document. The user's tool -- ``scriptor_prepare.py`` never calls it.
    Returns the Report.
    """
    from scriptor.headings import run

    return run(master_path, dry_run=dry_run)


def bind_footnotes(in_path: str | Path, out_path: str | Path):
    """DOCX -> DOCX with attached footnotes + report sidecar.
    Returns the BindReport."""
    from scriptor.docx.document import Document
    from scriptor.docx.footnotes import bind

    in_path = Path(in_path)
    out_path = Path(out_path)
    doc = Document.load(in_path)
    report = bind(doc)
    doc.save(out_path)

    # A single list sorted by running paragraph number, so the document can be
    # walked linearly front to back in LibreOffice/Word. Each line carries a
    # searchable text snippet, since the paragraph number itself isn't visible
    # there. Follow-up cases (⚠) can be filtered out via full-text search.
    entries: list[tuple[int, int, str, str]] = (
        [(idx, n, "attached", s) for idx, n, s in report.attached]
        + [(idx, n, "! ORPHANED DEFINITION", s) for idx, n, s in report.orphan_defs]
        + [(idx, n, "! REFERENCE WITHOUT DEFINITION", s) for idx, n, s in report.orphan_refs]
    )
    entries.sort()
    lines = [
        f"# Footnote binding report for {out_path.name}",
        f"# {len(report.attached)} attached, "
        f"{plural(len(report.orphan_defs), 'orphaned definition')}, "
        f"{plural(len(report.orphan_refs), 'reference without a definition', 'references without a definition')}.",
        "# Sorted by paragraph number. Search for the snippet in »…« to find the passage.",
        "",
    ]
    for idx, n, label, snip in entries:
        lines.append(f"Paragraph {idx:>4} · FN {n:>3} · {label} · »{snip}«")
    log_path = out_path.with_name(out_path.name + ".bind-log.txt")
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def translate_prep(master_path: str | Path, out_path: str | Path) -> Path:
    """Master Markdown -> translation-ready MD + briefing sidecar.
    Returns the path of the briefing sidecar."""
    from scriptor.reflow.translation import prepare_translation, BRIEFING

    master_path = Path(master_path)
    out_path = Path(out_path)
    md = master_path.read_text(encoding="utf-8")
    out_path.write_text(prepare_translation(md), encoding="utf-8")
    briefing_path = out_path.with_name(out_path.stem + ".briefing.txt")
    briefing_path.write_text(BRIEFING, encoding="utf-8")
    return briefing_path


def learn(decision_paths: list[Path], out_path: str | Path):
    """Build an OCR profile from decision sidecars. Pure: same files, same profile."""
    from scriptor.reflow import profile as profile_mod

    sources = [(p.name, Path(p).read_text(encoding="utf-8")) for p in decision_paths]
    prof = profile_mod.learn(sources)
    profile_mod.save(prof, out_path)
    return prof
