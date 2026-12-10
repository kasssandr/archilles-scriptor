"""scriptor epub: an EPUB 3 that flows and keeps the source's pages and notes."""
import json
import re
import zipfile
import xml.etree.ElementTree as ET

from scriptor.typeset.epub import write_epub

HEAD = "---\nformat_version: 0.7.0\nchunking_strategy: scientific\ntitle: Ein Buch\nauthor: A. Autor\n---\n\n"
BODY = ("[p. ix]\n\n# Vorwort\n\nDank.\n\n[p. 1]\n\n# Erstes Kapitel\n\nText mit Note [^1] läuft "
        "[p. 2] weiter.\n\n>Erste Zeile,\n>zweite Zeile.\n>\n>Neue Strophe.\n>>Ps 1,1\n\n"
        "| Kopf | Spalte |\n| --- | --- |\n| a | b |\n\n# Zweites Kapitel\n\nNoch einmal [^1].\n\n"
        "[^1]: Die Note.\n")


def _book(tmp_path):
    master = tmp_path / "Autor - Ein Buch.md"
    master.write_text(HEAD + BODY, encoding="utf-8")
    (tmp_path / "Autor - Ein Buch.md.notes.json").write_text(json.dumps(
        {"version": 1, "notes": [{"id": 1, "number": "7"}]}), encoding="utf-8")
    out = tmp_path / "book.epub"
    report = write_epub(master, out)
    z = zipfile.ZipFile(out)
    texts = {n: z.read(n).decode("utf-8") for n in z.namelist() if n.endswith((".xhtml", ".opf", ".xml"))}
    return report, z, texts


def test_an_epub_is_a_well_formed_epub_3(tmp_path):
    _, z, texts = _book(tmp_path)
    assert z.namelist()[0] == "mimetype" and z.read("mimetype") == b"application/epub+zip"
    assert z.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
    for text in texts.values():
        ET.fromstring(text.encode("utf-8"))
    assert 'version="3.0"' in texts["OEBPS/content.opf"]
    assert "<dc:creator>A. Autor</dc:creator>" in texts["OEBPS/content.opf"]


def test_the_page_list_holds_every_page_of_the_source(tmp_path):
    report, _, texts = _book(tmp_path)
    nav = texts["OEBPS/nav.xhtml"]
    page_list = nav[nav.index('epub:type="page-list"'):]
    assert re.findall(r">([^<>]+)</a></li>", page_list)[:3] == ["ix", "1", "2"]
    assert report.pages == 3
    body = "".join(texts.values())
    assert 'epub:type="pagebreak"' in body and '<span class="pg">[2]</span>' in body


def test_notes_are_pop_ups_with_their_printed_number_and_lead_back(tmp_path):
    report, _, texts = _book(tmp_path)
    body = "".join(t for n, t in texts.items() if n.endswith(".xhtml") and "nav" not in n)
    refs = re.findall(r'<a epub:type="noteref"[^>]*>([^<]+)</a>', body)
    assert refs == ["7", "7"] and report.notes == 1
    assert body.count('epub:type="footnote"') == 1
    assert 'id="fnref-1"' in body and 'href="#fnref-1" role="doc-backlink"' in body


def test_a_cover_image_given_becomes_the_cover(tmp_path):
    master = tmp_path / "Autor - Ein Buch.md"
    master.write_text(HEAD + BODY, encoding="utf-8")
    (tmp_path / "cover.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    write_epub(master, tmp_path / "b.epub", cover=tmp_path / "cover.jpg")
    z = zipfile.ZipFile(tmp_path / "b.epub")
    opf = z.read("OEBPS/content.opf").decode("utf-8")
    assert 'href="img/cover.jpg" media-type="image/jpeg" properties="cover-image"' in opf
    assert z.read("OEBPS/img/cover.jpg") == b"\xff\xd8\xff\xd9"


def test_verse_and_tables_keep_their_form(tmp_path):
    _, _, texts = _book(tmp_path)
    body = "".join(texts.values())
    assert '<blockquote class="verse"><p>Erste Zeile,</p><p>zweite Zeile.</p>' in body
    assert '<p class="stanza">Neue Strophe.</p><p class="attribution">Ps 1,1</p>' in body
    assert "<thead><tr><th>Kopf</th><th>Spalte</th></tr></thead>" in body


def test_a_bibliography_entry_hangs(tmp_path):
    master = tmp_path / "b.md"
    master.write_text(HEAD + "[p. 1]\n\n# Kapitel\n\nText.\n\n[region: bibliography]\n\n"
                      "# Literatur\n\nAbel, A., Ein Buch, 1900.\n", encoding="utf-8")
    write_epub(master, tmp_path / "b.epub")
    z = zipfile.ZipFile(tmp_path / "b.epub")
    text = "".join(z.read(n).decode("utf-8") for n in z.namelist() if n.endswith((".xhtml", ".css")))
    assert '<p class="entry">Abel, A., Ein Buch, 1900.</p>' in text
    assert "p.entry {" in text
