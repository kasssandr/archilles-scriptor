"""The colophon: what a setting says about itself, on the verso of its title
page in a PDF or a Word document and in the imprint of an EPUB. Where it
comes from, how its pages stand to the original's, and what became of the
enrichments (``typeset.additions``).

It is written in the language of the volume: German for a German text,
English for every other, so that a reader finds it in the language of the
book.
"""
from __future__ import annotations

from datetime import date

from scriptor.typeset import additions

# How a setting that keeps the source's pages sets each of them, by profile,
# and for the synopse by its overrun form (``extended`` or ``extra``).
_PAGES = {
    "reference": ("Jede Seite des Originals steht auf einer eigenen Seite; reicht eine nicht, "
                  "folgen 50a, 50b.",
                  "Every page of the original stands on a page of its own; where one is not "
                  "enough, 50a and 50b follow."),
    "tablet": ("Jede Seite des Originals steht auf zwei Seiten (a links, b rechts).",
               "Every page of the original stands on two pages, a on the left and b on the right."),
    "extended": ("Jede Seite des Originals steht auf genau einer Seite, so lang wie nötig, "
                 "zum Lesen daneben.",
                 "Every page of the original stands on exactly one page, as long as it needs to "
                 "be, to be read beside it."),
    "extra": ("Jede Seite des Originals steht auf einer Seite, zum Lesen daneben; reicht eine "
              "nicht, folgt eine Zusatzseite (50a, 50b), neben der wieder dieselbe Originalseite "
              "steht.",
              "Every page of the original stands on one page, to be read beside it; where one "
              "is not enough, an extra page follows (50a, 50b), and the same page of the "
              "original stands beside it again."),
}


def language(lang: str | None) -> str:
    """The language a colophon is written in: ``de`` or ``en``."""
    return "de" if (lang or "").split("-")[0].lower() == "de" else "en"


def enrichments(meta: dict, lang: str | None, notes: str = "footnotes") -> str:
    """What became of the enrichments; '' where the text carries none, or
    where they stand in the text as the master has them. ``notes`` is what
    the lettered notes are in this file: ``footnotes`` at the foot of the
    page, or ``notes`` that open where they are cited."""
    de = language(lang) == "de"
    what = additions.kinds(meta, "de" if de else "en")
    e = meta.get("enrichments") or {}
    if not what:
        return ""
    if e.get("mode") == "none":
        if de:
            return (f" Lesefassung: Die {what}, die die Studienfassung dem Text hinzufügt, "
                    "sind weggelassen." + (" Wo der Text verbessert ist, steht die verbesserte "
                                           "Lesart ohne Kennzeichnung." if e.get("other") else ""))
        return (f" Reading version: the {what} the study version adds to the text are left out."
                + (" Where the text is corrected, the corrected reading stands unmarked."
                   if e.get("other") else ""))
    if not meta.get("additions"):
        return ""
    what = what[0].upper() + what[1:]
    if de:
        kind = "Fußnoten" if notes == "footnotes" else "Noten"
        rest = ("Kurzes und ganze Zeilen bleiben in eckigen Klammern im Text." if e.get("other")
                else "kurze Wendungen behalten ihre Übersetzung in eckigen Klammern im Text.")
        return (f" {what}, die dem Text hinzugefügt sind, stehen als {kind} mit Buchstaben "
                f"(a, b, c, durch den Band gezählt); {rest}")
    rest = ("short ones and whole lines stay in brackets in the text." if e.get("other")
            else "short phrases keep theirs in brackets in the text.")
    return (f" {what} added to the text are {notes} lettered a, b, c through the volume; "
            f"{rest}")


def pdf(model: dict, pages: str, marks: str = "inline") -> str:
    """The colophon of a PDF. ``pages`` says how the source's pages are set
    (a profile, or for the synopse its overrun form); ``marks`` where a
    flowing setting puts the source's page numbers."""
    meta = model["meta"]
    lang = meta.get("lang")
    de = language(lang) == "de"
    master, today = meta["master"], date.today().isoformat()
    lettered = enrichments(meta, lang)
    if meta.get("flow"):
        if de:
            where = ("steht ihre Zahl am Rand, und ein Strich im Text zeigt die Stelle"
                     if marks == "margin" else "steht ihre Zahl in eckigen Klammern im Text")
            return (f"Neusatz aus dem Scriptor-Master „{master}“, {today}. Fließend gesetzt: "
                    "Die Seitenzahlen sind die dieses Satzes; wo eine Seite des Originals "
                    f"beginnt, {where}. Zitiert wird nach dem Original." + lettered)
        where = ("its number stands in the margin, and a stroke in the text marks the place"
                 if marks == "margin" else "its number stands in brackets in the text")
        return (f"Set anew from the Scriptor master “{master}”, {today}. Set to run on: the "
                f"page numbers are this setting's own; where a page of the original begins, "
                f"{where}. Cite by the original." + lettered)
    version = meta.get("format_version")
    titled = any(b["t"] == "titleimage" for b in model["blocks"])
    how = _PAGES[pages][0 if de else 1]
    if de:
        return (f"Neusatz aus dem Scriptor-Master „{master}“"
                f"{f', Format {version}' if version else ''}, {today}. Die Seitenzahlen am "
                f"Fuß sind die des Originals. {how}"
                + (" Die Titelseite ist die des Originals, als Bild." if titled else "")
                + lettered)
    return (f"Set anew from the Scriptor master “{master}”"
            f"{f', format {version}' if version else ''}, {today}. The page numbers at the "
            f"foot are the original's. {how}"
            + (" The title page is the original's, as an image." if titled else "")
            + lettered)


def epub(model: dict, lang: str | None) -> str:
    """The colophon of an EPUB."""
    meta = model["meta"]
    master, today = meta["master"], date.today().isoformat()
    if language(lang) == "de":
        return (f"Neusatz als EPUB aus dem Scriptor-Master „{master}“, {today}. Der Text fließt; "
                "wo eine Seite des Originals beginnt, steht ihre Zahl in eckigen Klammern im Text, "
                "und das Lesegerät kennt sie als Seite. Zitiert wird nach dem Original."
                + enrichments(meta, "de", "notes"))
    return (f"Set as an EPUB from the Scriptor master “{master}”, {today}. The text flows; where "
            "a page of the original begins, its number stands in brackets in the text, and the "
            "reading device knows it as a page. Cite by the original."
            + enrichments(meta, "en", "notes"))


def docx(model: dict, lang: str | None) -> str:
    """The colophon of a Word document."""
    meta = model["meta"]
    master, today = meta["master"], date.today().isoformat()
    if language(lang) == "de":
        return (f"Neusatz als Word-Dokument aus dem Scriptor-Master „{master}“, {today}. Der "
                "Text fließt; wo eine Seite des Originals beginnt, steht ihre Zahl in eckigen "
                "Klammern im Text. Zitiert wird nach dem Original."
                + enrichments(meta, "de"))
    return (f"Set as a Word document from the Scriptor master “{master}”, {today}. The text "
            "runs on; where a page of the original begins, its number stands in brackets in the "
            "text. Cite by the original." + enrichments(meta, "en"))
