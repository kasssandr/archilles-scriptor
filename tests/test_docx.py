"""scriptor docx: the master as a Word document with real footnotes."""
import json
import re
import zipfile

from lxml import etree

from scriptor.typeset.docx import write_docx

HEAD = "---\nformat_version: 0.7.0\nchunking_strategy: scientific\ntitle: Das Buch\n{extra}---\n\n"


def _master(tmp_path, body, *, extra="", notes=None):
    master = tmp_path / "book.md"
    master.write_text(HEAD.format(extra=extra) + body, encoding="utf-8")
    if notes is not None:
        (tmp_path / "book.md.notes.json").write_text(json.dumps(
            {"version": 1, "notes": [{"id": i, "number": n} for i, n in notes.items()]}),
            encoding="utf-8")
    return master


def _parts(path):
    with zipfile.ZipFile(path) as z:
        parts = {n: z.read(n).decode("utf-8") for n in z.namelist()}
    for name, xml in parts.items():
        if name.endswith((".xml", ".rels")):
            etree.fromstring(xml.encode("utf-8"))  # every part is well-formed
    return parts


def test_the_notes_are_footnotes_counted_anew_where_the_original_begins_again(tmp_path):
    body = ("# Erstes Kapitel\n\n[p. 1]\n\nEins.[^1] Zwei.[^2]\n\n"
            "# Zweites Kapitel\n\n[p. 2]\n\nDrei.[^3] Vier.[^4] Stern.[^5]\n\n"
            "[^1]: Note eins.\n[^2]: Note zwei.\n[^3]: Wieder eins.\n[^4]: Wieder zwei.\n"
            "[^5]: Die Sternnote.\n")
    master = _master(tmp_path, body, notes={1: 1, 2: 2, 3: 1, 4: 2, 5: 0})
    report = write_docx(master, tmp_path / "book.docx")
    parts = _parts(tmp_path / "book.docx")
    doc, notes = parts["word/document.xml"], parts["word/footnotes.xml"]

    assert report.notes == 5 and report.sections == 2 and report.marked == 1
    assert doc.count("<w:footnoteReference ") == 5
    # Word counts four of them; the section before the second chapter begins them again.
    assert doc.count('<w:numRestart w:val="eachSect"/>') == 2
    restart = doc.index('<w:numRestart w:val="eachSect"/>')
    assert restart < doc.index("Zweites Kapitel") and restart > doc.index("Zwei.")
    # The asterisk note keeps its printed mark, in the text and in the note.
    assert re.search(r'customMarkFollows="1" w:id="5"/><w:t xml:space="preserve">\*</w:t>', doc)
    assert notes.count("<w:footnoteRef/>") == 4
    # Headings in Word's own styles; the source's pages in brackets and as bookmarks.
    assert '<w:pStyle w:val="Heading1"/>' in doc
    assert 'w:name="p_1"' in doc and 'w:name="p_2"' in doc
    # The bookmark marks the point where the page begins, not its number.
    assert re.search(r'w:name="p_2"/><w:bookmarkEnd w:id="\d+"/><w:r><w:rPr><w:rStyle w:val="OriginalPage"/>', doc)
    assert '<w:rStyle w:val="OriginalPage"/></w:rPr><w:t xml:space="preserve">[2]</w:t>' in doc
    assert 'w:styleId="Heading1"><w:name w:val="heading 1"/>' in parts["word/styles.xml"]


def test_a_source_that_counts_on_needs_no_section(tmp_path):
    body = "[p. 1]\n\nEins.[^1] Zwei.[^2]\n\n[^1]: A.\n[^2]: B.\n"
    report = write_docx(_master(tmp_path, body), tmp_path / "book.docx")
    doc = _parts(tmp_path / "book.docx")["word/document.xml"]
    assert report.sections == 1 and report.marked == 0
    assert "numRestart" not in doc and doc.count("<w:sectPr>") == 1


def test_the_enrichments_are_lettered_footnotes_in_the_study_edition(tmp_path):
    body = ("[p. 1]\n\nEr war in Asien *patre genito et alio genere nato* "
            "[Transl.: “born of a father and of another kind”] und sprach.[^1] "
            "Die kilikische [1912: makedonische Statthalterschaft des Vaters hier] Provinz.\n\n"
            "[^1]: Eine Note.\n")
    master = _master(tmp_path, body, extra="enrichments: 1912\n")
    report = write_docx(master, tmp_path / "study.docx")
    parts = _parts(tmp_path / "study.docx")
    doc, notes = parts["word/document.xml"], parts["word/footnotes.xml"]
    assert report.lettered == 2 and report.notes == 1
    for letter in "ab":
        # The letter after the reference in the text, and again at the head of the note.
        assert re.search(rf'customMarkFollows="1" w:id="\d+"/><w:t xml:space="preserve">{letter}<', doc)
        assert f'<w:t xml:space="preserve">{letter}</w:t></w:r><w:r><w:t xml:space="preserve"> </w:t>' in notes
    assert "1912: makedonische" in notes and "[1912:" not in doc
    assert "als Fußnoten mit Buchstaben" in doc

    report = write_docx(master, tmp_path / "reading.docx", enrichments="none")
    doc = _parts(tmp_path / "reading.docx")["word/document.xml"]
    assert report.lettered == 0 and "Transl." not in doc and "makedonische" not in doc
    assert "Leseausgabe" in doc


def test_a_contents_page_becomes_a_table_of_contents(tmp_path):
    body = ("[region: contents]\n\n# Inhalt\n\nErstes Kapitel 1\n\n[region: main]\n\n"
            "[p. 1]\n\n# Erstes Kapitel\n\nText.\n\n## Ein Abschnitt\n\nMehr.\n")
    write_docx(_master(tmp_path, body), tmp_path / "book.docx")
    doc = _parts(tmp_path / "book.docx")["word/document.xml"]
    assert '<w:pStyle w:val="TOCHeading"/>' in doc
    assert 'TOC \\o "1-2" \\h \\n' in doc
    assert len(re.findall(r'<w:hyperlink w:anchor="_Toc\d+"', doc)) == 2
    assert doc.index("TOCHeading") < doc.index("Erstes Kapitel</w:t>")


def test_a_bibliography_entry_hangs(tmp_path):
    body = "[p. 1]\n\n# Kapitel\n\nText.\n\n[region: bibliography]\n\n# Literatur\n\nAbel, A., Ein Buch.\n"
    write_docx(_master(tmp_path, body), tmp_path / "book.docx")
    parts = _parts(tmp_path / "book.docx")
    assert re.search(r'<w:pStyle w:val="Entry"/></w:pPr><w:r>.*?Abel, A\., Ein Buch\.', parts["word/document.xml"])
    assert 'w:styleId="Entry"' in parts["word/styles.xml"]


def test_the_command_is_there():
    from scriptor.cli import build_parser

    args = build_parser().parse_args(["docx", "a.md", "--enrichments", "none"])
    assert args.cmd == "docx" and args.enrichments == "none"
