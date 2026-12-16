"""``scriptor`` CLI — subcommands ``extract``, ``reflow``, ``all``."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from scriptor import pipeline
from scriptor._text import plural


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="scriptor",
        description="PDF -> Markdown converter for scholarly prose.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("extract", help="PDF -> per-page JSON page model")
    e.add_argument("pdf", type=Path)
    e.add_argument("--out", type=Path, required=True, help="output directory for page JSON")
    e.add_argument(
        "--emit-txt",
        action="store_true",
        help="also write the plain text channel to <out>/txt/ (derived, never read)",
    )
    e.add_argument(
        "--ocr",
        metavar="LANG",
        default=None,
        help="read the page images with Tesseract instead of the text layer, "
             "in these languages (Tesseract codes: deu, eng, deu+lat)",
    )

    r = sub.add_parser("reflow", help="per-page JSON/TXT -> Markdown/TXT")
    r.add_argument("src", type=Path, help="directory with page JSON (or legacy TXT) files")
    r.add_argument("--out", type=Path, required=True, help="output .md or .txt file")
    r.add_argument("--format", choices=["md", "txt"], default=None)
    r.add_argument(
        "--decisions",
        type=Path,
        default=None,
        help="decision sidecar: place the footnote markers accepted in it",
    )
    r.add_argument(
        "--ocr-profile",
        type=Path,
        default=None,
        help="OCR profile from `scriptor learn`: what a corrected corpus says the glyphs are",
    )
    r.add_argument(
        "--chunking",
        choices=["basic", "scientific"],
        default="scientific",
        help="declared for retrieval consumers (spec §4.1): 'scientific' keeps a "
             "footnote and its anchor in one chunk, 'basic' cuts semantically",
    )

    a = sub.add_parser("all", help="PDF -> Markdown in one shot")
    a.add_argument("pdf", type=Path)
    a.add_argument(
        "--ocr",
        metavar="LANG",
        default=None,
        help="read the page images with Tesseract instead of the text layer, "
             "in these languages (Tesseract codes: deu, eng, deu+lat)",
    )
    a.add_argument("--out", type=Path, required=True)
    a.add_argument("--format", choices=["md", "txt"], default=None)
    a.add_argument(
        "--pages-dir",
        type=Path,
        default=None,
        help="directory for intermediate page TXTs (default: <out>_pages next to output)",
    )
    a.add_argument(
        "--witness-lang",
        metavar="LANG",
        default="eng",
        help="Tesseract language for reading again, from the page image, the pages "
             "that hold an orphaned footnote (default eng; 'none' reads nothing)",
    )
    a.add_argument(
        "--ask",
        choices=["gemini"],
        default=None,
        help="ask a vision model, in one request, where the markers of the footnotes "
             "still uncertain stand (key in GEMINI_API_KEY; spends quota)",
    )
    a.add_argument(
        "--decisions",
        type=Path,
        default=None,
        help="decision sidecar: place the footnote markers accepted in it",
    )
    a.add_argument(
        "--ocr-profile",
        type=Path,
        default=None,
        help="OCR profile from `scriptor learn`: what a corrected corpus says the glyphs are",
    )
    a.add_argument(
        "--chunking",
        choices=["basic", "scientific"],
        default="scientific",
        help="declared for retrieval consumers (spec §4.1): 'scientific' keeps a "
             "footnote and its anchor in one chunk, 'basic' cuts semantically",
    )

    pr = sub.add_parser(
        "prepared",
        help="single prepared TXT (---/-- separators, (N) footnote markers) -> Markdown",
    )
    pr.add_argument("src", type=Path, help="prepared TXT file")
    pr.add_argument("--out", type=Path, required=True, help="output .md file")

    cl = sub.add_parser(
        "clippings",
        help=(
            "Cambridge-Core / JSTOR / Traditio Markdown clipping (inline number markers + "
            "<sup>N</sup> defs) -> Pandoc-footnote Markdown sidecar"
        ),
    )
    cl.add_argument("src", type=Path, help="clipping .md file")
    cl.add_argument(
        "--out",
        type=Path,
        default=None,
        help="output .md file (default: <src-stem>.pandoc.md alongside the input)",
    )
    cl.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would change (counts, missing/extra markers) without writing",
    )

    pz = sub.add_parser(
        "pages-zip",
        help="ZIP/directory of per-page TXT (Internet Archive and similar) -> per-page TXT, optionally reflowed",
    )
    pz.add_argument("src", type=Path, help="ZIP archive or directory of page TXT files")
    pz.add_argument(
        "--out",
        type=Path,
        default=None,
        help="reflowed output (.md/.txt). Without --out only the per-page TXT directory is written",
    )
    pz.add_argument(
        "--pages-dir",
        type=Path,
        default=None,
        help="target directory for the renumbered page TXTs (default: <out|src>_pages)",
    )
    pz.add_argument("--format", choices=["md", "txt"], default=None)
    pz.add_argument(
        "--dry-run",
        action="store_true",
        help="report the file classification (kept/skipped) without writing",
    )

    tp = sub.add_parser(
        "translate-prep",
        help="Markdown master -> translation-ready MD (<dnt> protection) + briefing",
    )
    tp.add_argument("src", type=Path, help="Markdown master (e.g. book.md)")
    tp.add_argument("--out", type=Path, required=True, help="translation-ready .md")

    hd = sub.add_parser(
        "headings",
        help="write a volume's own division into an already edited master "
             "(reads its contents list; writes '#' lines and the structure sidecar)",
    )
    hd.add_argument("src", type=Path, help="prepared Markdown master (e.g. book.md)")
    hd.add_argument(
        "--dry-run",
        action="store_true",
        help="report what would be written without touching the master",
    )

    ts = sub.add_parser(
        "typeset",
        help="prepared Markdown -> PDF set page for page, the original's page numbers kept "
             "(needs the optional dependencies typst and pypdf)",
    )
    ts.add_argument("src", type=Path, help="prepared Markdown master or translation (e.g. book.md)")
    ts.add_argument("--out", type=Path, default=None,
                    help="output PDF (default: <src stem>.<profile>.pdf in the current directory)")
    ts.add_argument("--profile", choices=("page_for_page", "tablet", "parallel"),
                    default="page_for_page",
                    type=lambda v: {"reference": "page_for_page", "synopse": "parallel"}.get(v, v),
                    help="page_for_page: one page per page of the original, 50a/50b where one "
                         "is not enough; tablet: two pages per page of the original, a left and "
                         "b right; parallel: a parallel text, one page per page of the original, "
                         "as long as it needs, to read beside the original on a screen")
    ts.add_argument("--pagination", "--source-pages", dest="pagination", type=Path, default=None,
                    help="pagination sidecar saying which page of the original's PDF carries which "
                         "label (default: the master's own); a translation names its original's")
    ts.add_argument("--original", type=Path, default=None,
                    help="with --profile parallel: the original's PDF, set in front of every page "
                         "so that a viewer showing two pages shows original and translation side "
                         "by side (one file, readable offline)")
    ts.add_argument("--overrun", choices=("extended", "extra"), default="extended",
                    help="with --profile parallel, a page that needs more room than the "
                         "original's: extended runs as long as it needs; extra keeps the "
                         "original's proportions and runs on to an extra page (50a, 50b), "
                         "beside which the original's page stands again")
    ts.add_argument("--size", type=float, default=None,
                    help="type size in pt for the whole volume (default: fitted, see --help of the module)")
    ts.add_argument("--lang", default=None,
                    help="language for hyphenation (default: what the text speaks)")
    ts.add_argument("--no-title-page", action="store_true",
                    help="leave out the title page with its provenance note")
    ts.add_argument("--flow", action="store_true",
                    help="let the text run on without the original's pages: footnotes where "
                         "cited, the original's page breaks marked in the text, pages counted "
                         "from 1 (cite by the original)")
    ts.add_argument("--marks", choices=("inline", "margin"), default="inline",
                    help="with --flow, where the original's page numbers stand: inline in "
                         "brackets, or in the outer margin with a stroke in the text")
    ts.add_argument("--design", choices=("ornamented", "plain"), default=None,
                    help="ornamented: centred heads in small capitals, a chapter's opening words "
                         "in small capitals, a vignette at the end, as a book is set; plain: heads "
                         "flush left in semibold, nothing added, as a journal sets an essay "
                         "(default: plain for an essay, ornamented for a book)")
    ts.add_argument("--font", choices=("garamond", "libertinus", "noto", "gentium"), default=None,
                    help="EB Garamond, Libertinus Serif, Noto Serif or Gentium Book Plus "
                         "(default: Garamond when ornamented, Noto Serif when plain)")
    ts.add_argument("--paper", choices=("octavo", "a5", "a4", "letter"), default="octavo",
                    help="with --flow, the page: octavo 150 x 225 mm, A5, or a working copy on "
                         "A4 or US Letter with a wide outer margin for notes")
    ep = sub.add_parser(
        "epub",
        help="prepared Markdown -> EPUB 3 that flows and keeps the original's pages "
             "(page list, numbers in brackets) and notes as pop-ups with their printed numbers",
    )
    ep.add_argument("src", type=Path, help="prepared Markdown master or translation (e.g. book.md)")
    ep.add_argument("--out", type=Path, default=None,
                    help="output EPUB (default: <src stem>.epub in the current directory)")
    ep.add_argument("--lang", default=None,
                    help="language of the book (default: what the text speaks)")
    dx = sub.add_parser(
        "docx",
        help="prepared Markdown -> Word document for further work: the text runs on, the "
             "original's pages in brackets and as bookmarks, the notes as real footnotes "
             "with their printed numbers",
    )
    dx.add_argument("src", type=Path, help="prepared Markdown master or translation (e.g. book.md)")
    dx.add_argument("--out", type=Path, default=None,
                    help="output document (default: <src stem>.docx in the current directory)")
    dx.add_argument("--lang", default=None,
                    help="language of the text (default: what the text speaks)")

    ix = sub.add_parser(
        "idml",
        help="prepared Markdown -> InDesign document (IDML) for further work in a layout "
             "program, set as the flowing PDF sets a book (needs DesignCraft)",
    )
    ix.add_argument("src", type=Path, help="prepared Markdown master or translation (e.g. book.md)")
    ix.add_argument("--out", type=Path, default=None,
                    help="output document (default: <src stem>.idml in the current directory); "
                         "the face goes beside it in 'Document Fonts'")
    ix.add_argument("--lang", default=None,
                    help="language of the text (default: what the text speaks)")
    ix.add_argument("--design", choices=("ornamented", "plain"), default=None,
                    help="as for typeset (default: plain for an essay, ornamented for a book)")
    ix.add_argument("--font", choices=("garamond", "libertinus", "noto", "gentium"), default=None,
                    help="as for typeset; Libertinus is set in Garamond, as it has no font files here")
    ix.add_argument("--paper", choices=("octavo", "a5", "a4", "letter"), default="octavo",
                    help="the page, as for typeset --flow")
    ix.add_argument("--marks", choices=("margin", "inline"), default="margin",
                    help="where the original's page numbers stand: in the outer margin, anchored "
                         "to the place in the text so that they move with it, or in the text "
                         "in brackets")

    for parser in (ts, ep, dx, ix):
        parser.add_argument(
            "--colophon-note", type=Path, default=None,
            help="a text file whose words are added to the colophon behind the citation of "
                 "the original: a note on this edition. A blank line divides paragraphs, a "
                 "line break stays one; *emphasis* as in Markdown")
        parser.add_argument(
            "--enrichments", "--additions", dest="enrichments",
            choices=("notes", "inline", "none"), default="notes",
            help="what is added to the text beyond the author's: translations ([Transl.: …]) "
                 "and the corrigenda and addenda whose labels the master declares in its "
                 "'enrichments' field ([1912: …], [Engl. Ausg.: …]). notes (the study edition) "
                 "sets them as a series of notes of their own, lettered a, b, c through the "
                 "volume (after z from a again; Russian letters in a Russian text), one of up "
                 "to four words and a line of its own staying in the text; inline leaves them "
                 "all in the text, as the master has them; none leaves them out (the reading "
                 "edition)")
        parser.add_argument(
            "--note-style", choices=("auto", "original", "target", "after", "before"),
            default="auto",
            help="on which side of the punctuation the note numbers stand. auto: the "
                 "original's, unless the language the volume is set in forbids it (a "
                 "translation into English or Portuguese sets them after, into French or Russian before; "
                 "German, Dutch, Spanish and Italian allow both); original: as the master has them; target: the norm of the "
                 "language set in; after / before: that, throughout")
        parser.add_argument(
            "--note-form", choices=("auto", "superscript", "parenthesis"), default="auto",
            help="how the note numbers are printed. auto: as the original prints them "
                 "(the master's note_form; raised where it names none); superscript: "
                 "raised, ¹; parenthesis: raised with a bracket, ¹), the older German form")
    ts.add_argument("--no-running-heads", action="store_true",
                    help="leave the head of the page empty (by default the volume's title "
                         "stands on the left-hand page, the chapter on the right; not in the "
                         "parallel profile)")
    ts.add_argument("--check", action="store_true",
                    help="accept the PDF by PdfCraft's accessibility check (pdfcraft-cli on the "
                         "PATH or in PDFCRAFT_CLI); exit 1 if it fails")

    ln = sub.add_parser(
        "learn",
        help="decision sidecars -> OCR profile (which glyph a corrected corpus calls which digit)",
    )
    ln.add_argument("src", type=Path, nargs="+", help="one or more *.decisions.txt files")
    ln.add_argument("--out", type=Path, required=True, help="output profile .json")

    bf = sub.add_parser(
        "bind-footnotes",
        help="DOCX: attach loose N.) footnotes to the paragraph holding their superscript reference",
    )
    bf.add_argument("src", type=Path, help="input DOCX")
    bf.add_argument("--out", type=Path, required=True, help="output DOCX")

    ev = sub.add_parser("eval", help="evaluate candidate outputs against golden-file ground truth")
    evsub = ev.add_subparsers(dest="eval_cmd", required=True)
    evr = evsub.add_parser("run", help="one truth file against one candidate output")
    evr.add_argument("--truth", type=Path, required=True)
    evr.add_argument("--candidate", type=Path, required=True)
    evr.add_argument("--adapter", choices=("prepared", "plain"), default="prepared")
    evr.add_argument("--json", type=Path, default=None)
    evs = evsub.add_parser("suite", help="all golden volumes against captured outputs")
    evs.add_argument("--golden-dir", type=Path, action="append", required=True)
    evs.add_argument("--outputs-dir", type=Path, required=True)
    evs.add_argument("--out", type=Path, required=True)

    evf = evsub.add_parser("fetch", help="download a band's PDF and verify its checksum")
    evf.add_argument("--band", type=Path, required=True, help="band directory holding source.json")

    eva = evsub.add_parser("author", help="prepare page images, raw text and a truth skeleton")
    eva.add_argument("--band", type=Path, required=True)
    eva.add_argument("--sample", type=int, default=None,
                     help="draw N body pages at random (writes selection.json once)")
    eva.add_argument("--seed", type=int, default=42)
    eva.add_argument("--dpi", type=int, default=150)

    evc = evsub.add_parser("check", help="accept an authored band against its selection")
    evc.add_argument("--band", type=Path, required=True)

    evab = evsub.add_parser(
        "ab", help="reflow a test stock with two frozen trees and compare, with set values")
    evab.add_argument("--a", type=Path, required=True, help="work tree of side A")
    evab.add_argument("--b", type=Path, required=True, help="work tree of side B")
    evab.add_argument("--manifest", type=Path, default=None,
                      help="default: eval/golden-local/ab.toml in this repository")
    evab.add_argument("--out", type=Path, default=None,
                      help="default: eval/outputs/ab/<a>-<b> in this repository")
    evab.add_argument("--only", default=None, help="comma-separated band names")
    evab.add_argument("--random", type=int, default=0,
                      help="add N page models drawn from the manifest's pool")
    evab.add_argument("--seed", type=int, default=0)
    evab.add_argument("--force", action="store_true", help="recompute existing outputs")
    evab.add_argument("--jobs", type=int, default=1, help="reflow N bands at once")
    return p


def main(argv: list[str] | None = None) -> int:
    from scriptor.reflow.decisions import AmbiguousDecision

    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        return _dispatch(args, parser)
    except AmbiguousDecision as exc:
        # A refusal, not a crash: the user has to say which candidate they mean.
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"error: {exc.filename}: file not found", file=sys.stderr)
        return 2


def _dispatch(args, parser) -> int:
    if args.cmd == "extract":
        written = pipeline.extract(args.pdf, args.out, emit_txt=args.emit_txt, ocr_lang=args.ocr)
        print(f"{plural(len(written), 'page')} -> {args.out}", file=sys.stderr)
    elif args.cmd == "reflow":
        pipeline.reflow(
            args.src, args.out, args.format, args.decisions, args.ocr_profile,
            args.chunking,
        )
    elif args.cmd == "all":
        pipeline.run_all(
            args.pdf, args.out, args.format, args.pages_dir, args.decisions,
            args.ocr_profile, args.chunking, ocr_lang=args.ocr,
            witness_lang=None if args.witness_lang == "none" else args.witness_lang,
            ask=args.ask,
        )
    elif args.cmd == "prepared":
        from scriptor.reflow.prepared import convert_file
        audit = convert_file(args.src, args.out)
        print(f"Written: {args.out}", file=sys.stderr)
        audit_path = args.out.with_suffix(args.out.suffix + ".audit.txt")
        if not audit and audit_path.exists():
            audit_path.unlink()
        if audit:
            total = sum(len(v) for v in audit.values())
            lines = [
                f"# Footnote audit for {args.out}",
                f"# {plural(total, 'footnote definition')} without a marker in "
                f"the body, on {plural(len(audit), 'page')};",
                "# each appended to the last visible page as a hanging reference.",
                "",
            ]
            for pn in sorted(audit):
                lines.append(f"p. {pn}: FN {', '.join(audit[pn])}")
            audit_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
            print(f"Audit: {plural(total, 'unanchored footnote')} -> {audit_path}", file=sys.stderr)
    elif args.cmd == "clippings":
        from scriptor.clippings import convert_file as clippings_convert
        result = clippings_convert(args.src, args.out, dry_run=args.dry_run)
        verb = "Would write" if args.dry_run else "Written"
        out_target = args.out or args.src.with_suffix(".pandoc.md")
        print(
            f"{verb}: {out_target}  "
            f"({result.converted_in_body}/{result.total_fn_defs} footnote markers linked in the body)",
            file=sys.stderr,
        )
        if result.missing_in_body:
            joined = ", ".join(str(n) for n in result.missing_in_body)
            print(
                f"  ! Markers missing from the body: {joined}",
                file=sys.stderr,
            )
        if result.extra_in_body:
            joined = ", ".join(str(n) for n in result.extra_in_body)
            print(
                f"  ! Surplus markers (>{result.total_fn_defs}): {joined}",
                file=sys.stderr,
            )
        if result.ok:
            print("  OK: every footnote definition is linked once in the body.", file=sys.stderr)
    elif args.cmd == "pages-zip":
        from scriptor.pages_zip import convert as pages_zip_convert

        if args.dry_run:
            result = pages_zip_convert(args.src, None, dry_run=True)
            print(
                f"Would keep {plural(len(result.kept), 'page')}, skip {len(result.skipped)}.",
                file=sys.stderr,
            )
            if result.skipped:
                shown = ", ".join(result.skipped[:10])
                more = " …" if len(result.skipped) > 10 else ""
                print(f"  Skipped: {shown}{more}", file=sys.stderr)
            return 0

        pages_dir = args.pages_dir
        if pages_dir is None:
            base = args.out if args.out is not None else args.src
            pages_dir = base.parent / f"{base.stem}_pages"
        result = pages_zip_convert(args.src, pages_dir, dry_run=False)
        print(
            f"{plural(len(result.kept), 'page')} -> {pages_dir}  "
            f"({len(result.skipped)} skipped, "
            f"{plural(result.encoding_fallbacks, 'encoding fallback')})",
            file=sys.stderr,
        )
        if args.out is not None:
            pipeline.reflow(pages_dir, args.out, args.format)
            print(f"Reflow written: {args.out}", file=sys.stderr)
    elif args.cmd == "translate-prep":
        briefing_path = pipeline.translate_prep(args.src, args.out)
        print(f"Translation-ready file written: {args.out}", file=sys.stderr)
        print(f"Briefing: {briefing_path}", file=sys.stderr)
    elif args.cmd == "headings":
        pipeline.headings(args.src, dry_run=args.dry_run)
    elif args.cmd == "typeset":
        from scriptor import typeset
        return typeset.main(args.src, args.out, args.profile, args.size,
                            not args.no_title_page, args.lang, flow=args.flow,
                            marks=args.marks, check=args.check,
                            pagination=args.pagination, original=args.original,
                            note_style=args.note_style, enrichments=args.enrichments,
                            running_heads=not args.no_running_heads,
                            note_form=args.note_form, overrun=args.overrun,
                            design=args.design, font=args.font, paper=args.paper,
                            colophon_note=_read_note(args.colophon_note))
    elif args.cmd == "epub":
        from scriptor.typeset import epub
        return epub.main(args.src, args.out, args.lang, args.note_style, args.enrichments,
                         args.note_form, _read_note(args.colophon_note))
    elif args.cmd == "docx":
        from scriptor.typeset import docx
        return docx.main(args.src, args.out, args.lang, args.note_style, args.enrichments,
                         args.note_form, _read_note(args.colophon_note))
    elif args.cmd == "idml":
        from scriptor.typeset import idml
        return idml.main(args.src, args.out, args.lang, args.note_style, args.enrichments,
                         args.note_form, _read_note(args.colophon_note), design=args.design,
                         font=args.font, paper=args.paper, marks=args.marks)
    elif args.cmd == "learn":
        prof = pipeline.learn(args.src, args.out)
        print(f"Written: {args.out}", file=sys.stderr)
        if not prof:
            print("  ! no candidate was marked in any file; the profile is empty",
                  file=sys.stderr)
        for digit in prof.digits():
            shown = ", ".join(
                f"{g!r} {r.accepted}+/{r.rejected}-"
                for g, r in sorted(prof.glyphs[digit].items(), key=lambda kv: -kv[1].accepted)
            )
            print(f"  footnote {digit}: {shown}", file=sys.stderr)
    elif args.cmd == "bind-footnotes":
        report = pipeline.bind_footnotes(args.src, args.out)
        print(f"Written: {args.out}", file=sys.stderr)
        print(
            f"  {len(report.attached)} attached, "
            f"{plural(len(report.orphan_defs), 'orphaned definition')}, "
            f"{plural(len(report.orphan_refs), 'reference without a definition', 'references without a definition')}",
            file=sys.stderr,
        )
    elif args.cmd == "eval" and args.eval_cmd == "ab":
        return _dispatch_ab(args)
    elif args.cmd == "eval":
        from scriptor.eval.report import render_json, render_markdown
        from scriptor.eval.runner import evaluate_file, evaluate_suite
        if args.eval_cmd == "run":
            rep = evaluate_file(args.truth, args.candidate, args.adapter)
            print(render_markdown([rep]))
            if args.json:
                args.json.write_text(render_json([rep]), encoding="utf-8")
        elif args.eval_cmd in ("fetch", "author", "check"):
            return _dispatch_authoring(args)
        else:
            reports = evaluate_suite(args.golden_dir, args.outputs_dir)
            args.out.write_text(render_markdown(reports), encoding="utf-8")
            print(f"Wrote {args.out} ({len(reports)} rows)", file=sys.stderr)
    else:  # pragma: no cover
        parser.error(f"unknown command {args.cmd!r}")
    return 0


def _read_note(path: Path | None) -> str:
    """The words of ``--colophon-note``, '' without one."""
    return path.read_text(encoding="utf-8-sig") if path else ""


def _dispatch_ab(args) -> int:
    from scriptor.eval import ab

    root = ab.repo_root(Path.cwd())
    manifest = args.manifest or root / "eval" / "golden-local" / "ab.toml"
    try:
        commits = [ab.tree_commit(t)[:7] for t in (args.a, args.b)]
        out = args.out or root / "eval" / "outputs" / "ab" / f"{commits[0]}-{commits[1]}"
        only = [n.strip() for n in args.only.split(",")] if args.only else None
        return ab.run_ab(args.a, args.b, manifest, out, only, args.random, args.seed,
                         args.force, jobs=args.jobs)
    except (ab.TreeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _dispatch_authoring(args) -> int:
    """fetch / author / check: the operator's side of the benchmark corpus."""
    import json

    from scriptor.eval import authoring
    from scriptor.eval.corpus import load_selection, load_source
    from scriptor.eval.ground_truth import load_truth

    band = args.band
    meta = load_source(band / "source.json")
    pdf = band / "source.pdf"

    if args.eval_cmd == "fetch":
        authoring.fetch_pdf(meta, pdf)
        print(f"{meta.band_id}: {pdf} verified", file=sys.stderr)
        return 0

    if args.eval_cmd == "check":
        raw = (band / "truth.toml").read_text(encoding="utf-8")
        result = authoring.check_truth(
            load_truth(band / "truth.toml"), load_selection(band / "selection.json"), raw
        )
        if result.ok:
            print(f"{meta.band_id}: accepted", file=sys.stderr)
            return 0
        for problem in result.problems:
            print(f"error: {problem}", file=sys.stderr)
        return 1

    # author
    selection_path = band / "selection.json"
    refs = authoring.read_page_refs(pdf)
    if args.sample is not None and not selection_path.exists():
        chosen = authoring.choose_pages(refs, (1, len(refs)), args.sample, args.seed)
        selection_path.write_text(
            json.dumps({
                "band_id": meta.band_id, "seed": args.seed,
                "body_range": [1, len(refs)],
                "sampled": chosen, "targeted": [],
            }, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(f"{meta.band_id}: wrote {selection_path} "
              f"-- set body_range and targeted pages by hand, then re-run",
              file=sys.stderr)

    selection = load_selection(selection_path)
    authoring.write_page_material(pdf, selection.all_pages, band / "pages", dpi=args.dpi)
    truth_path = band / "truth.toml"
    if truth_path.exists():
        print(f"{meta.band_id}: {truth_path} kept as it is", file=sys.stderr)
    else:
        catalogue = {r.index: r.catalogue_label for r in refs}
        truth_path.write_text(
            authoring.render_skeleton(meta, selection, catalogue), encoding="utf-8"
        )
        print(f"{meta.band_id}: wrote {truth_path}", file=sys.stderr)
    print(f"{meta.band_id}: {len(selection.all_pages)} pages ready in {band / 'pages'}",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
