import zipfile

import pytest

from scriptor.typeset import idml


def test_setting_follows_the_flowing_pdf():
    s = idml._setting("octavo", "garamond", "ornamented")
    assert (s.width, s.height, s.inside, s.outside) == (150, 225, 22, 18)
    assert s.size == pytest.approx(10.5 * 1.05, abs=0.01) and s.family == "EB Garamond" and s.ornate
    a4 = idml._setting("a4", "noto", "plain")
    assert (a4.width, a4.outside) == (210, 68) and a4.family == "Noto Serif" and not a4.ornate


def test_template_names_its_styles_as_the_word_document():
    cmds = idml.template_commands(idml._setting("octavo", "garamond", "ornamented"), "de")
    made = {c["params"]["name"] for c in cmds if c["command"] == "style.paragraph.create"}
    assert {"Normal", "First Paragraph", "Heading 1", "Heading 2", "Heading 3", "Title", "Subtitle",
            "Imprint", "Colophon", "Entry", "List Paragraph", "Dedication", "Footnote Text"} <= made
    assert cmds[0]["params"]["units"] == "points"
    # two parents' folios, and running heads on parent A only
    folios = [c for c in cmds if c["command"] == "text.insert" and c["params"]["text"] == idml.PAGE_NUMBER]
    heads = [c for c in cmds if c["command"] == "variables.insert"]
    assert len(folios) == 4 and len(heads) == 2


def test_plain_sets_heads_flush_with_the_outer_edge():
    cmds = idml.template_commands(idml._setting("octavo", "noto", "plain"), "en")
    h1 = next(c for c in cmds if c["command"] == "style.paragraph.create" and c["params"]["name"] == "Heading 1")
    assert h1["params"]["para"]["align"] == "left"
    first = next(c for c in cmds if c["command"] == "style.paragraph.create"
                 and c["params"]["name"] == "First Paragraph")
    assert "grepStyles" not in first["params"]["para"]


def test_marks_with_nothing_between_them_stand_in_the_margin_as_one():
    text = "Kapitel [26]\n[27] [28]\n\nEs war [30] üblich".encode("utf-8")
    def at(label):
        i = text.index(label.encode())
        return {"story": 8, "start": i, "end": i + len(label), "text": label}
    groups = idml._mark_groups([at("[30]"), at("[26]"), at("[27]"), at("[28]")], {8: text})
    assert [g["label"] for g in groups] == ["26–28", "30"]
    assert (groups[0]["start"], groups[0]["end"]) == (at("[26]")["start"], at("[28]")["end"])


def test_the_margin_number_has_a_style_of_its_own():
    cmds = idml.template_commands(idml._setting("octavo", "garamond", "ornamented"), "de")
    m = next(c for c in cmds if c["command"] == "style.paragraph.create" and c["params"]["name"] == "Margin page")
    assert m["params"]["para"]["align"] == "towardsSpine"


def _cli():
    try:
        return idml.find_cli()
    except RuntimeError:
        return None


@pytest.mark.skipif(_cli() is None, reason="DesignCraft is not installed")
def test_writes_an_idml_with_its_face_beside_it(tmp_path):
    master = tmp_path / "book.md"
    chapter = " ".join(["Ein Satz, der den Absatz füllt."] * 40)
    master.write_text(
        "---\nformat_version: 0.8.0\ntitle: Ein Buch\n---\n\n[region: front-matter]\n\n[p. i]\n\n# Ein Buch\n\n"
        "[region: main]\n\n[p. 1]\n\n# Erstes Kapitel\n\n" + chapter + "[^1]\n\n[p. 2]\n\n" + chapter
        + "\n\n# Zweites Kapitel\n\n" + chapter + "\n\n[^1]: Eine Note.\n", encoding="utf-8")
    out = tmp_path / "out" / "book.idml"
    out.parent.mkdir()
    report = idml.write_idml(master, out, enrichments="none")
    assert out.is_file() and zipfile.is_zipfile(out)
    assert (out.parent / idml.FONTS_FOLDER / "EBGaramond-Regular.ttf").is_file()
    assert report.chapters == 2 and report.pages >= 2
    assert report.margin == 2
