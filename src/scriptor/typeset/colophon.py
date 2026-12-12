"""The colophon: what a setting says about itself, on the verso of its title
page in a PDF or a Word document and in the imprint of an EPUB. How the
original is cited (``citation``), where the setting comes from, how its
pages stand to the original's, and what became of the enrichments
(``typeset.enrichments``).

It is written in the language of the volume: German for a German text,
English for every other, so that a reader finds it in the language of the
book.
"""
from __future__ import annotations

import re
from datetime import date

from scriptor.typeset.enrichments import kinds

# How a setting that keeps the source's pages sets each of them, by profile,
# and for the parallel text by its overrun form (``extended`` or ``extra``).
_PAGES = {
    "page_for_page": ("Jede Seite des Originals steht auf einer eigenen Seite; reicht eine nicht, "
                  "folgen 50a, 50b.",
                  "Every page of the original stands on a page of its own; where one is not "
                  "enough, 50a and 50b follow."),
    "tablet": ("Jede Seite des Originals steht auf zwei Seiten (a links, b rechts).",
               "Every page of the original stands on two pages, a on the left and b on the right."),
    "extended": ("Jede Seite des Originals steht auf genau einer Seite in seiner Größe, zum "
                 "Lesen daneben; reicht sie nicht, ist sie nach unten verlängert.",
                 "Every page of the original stands on exactly one page of its size, to be read "
                 "beside it; where that is not enough, the page runs on downwards."),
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


# What a title may carry behind it to say which version of the text a file
# is; the original was printed without it.
_VERSION_SUFFIX = re.compile(
    r"\s*\((?:Studienfassung|Lesefassung|Studienausgabe|Leseausgabe|mit Übersetzungen|"
    r"study edition|reading edition|study version|reading version|with translations)\)\s*$", re.I)
_YEAR = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")


# The language a text was translated from, as the colophon names it: German
# after "aus dem", English after "from".
_LANGUAGES = {
    "en": ("Englischen", "English"), "de": ("Deutschen", "German"), "fr": ("Französischen", "French"),
    "it": ("Italienischen", "Italian"), "es": ("Spanischen", "Spanish"),
    "pt": ("Portugiesischen", "Portuguese"), "nl": ("Niederländischen", "Dutch"),
    "la": ("Lateinischen", "Latin"), "grc": ("Altgriechischen", "Ancient Greek"),
    "el": ("Griechischen", "Greek"), "he": ("Hebräischen", "Hebrew"), "hbo": ("Hebräischen", "Hebrew"),
    "arc": ("Aramäischen", "Aramaic"), "syr": ("Syrischen", "Syriac"), "ar": ("Arabischen", "Arabic"),
    "cop": ("Koptischen", "Coptic"), "hy": ("Armenischen", "Armenian"), "ka": ("Georgischen", "Georgian"),
    "fa": ("Persischen", "Persian"), "sa": ("Sanskrit", "Sanskrit"), "ru": ("Russischen", "Russian"),
    "uk": ("Ukrainischen", "Ukrainian"), "pl": ("Polnischen", "Polish"), "cs": ("Tschechischen", "Czech"),
    "hu": ("Ungarischen", "Hungarian"), "ro": ("Rumänischen", "Romanian"), "sv": ("Schwedischen", "Swedish"),
    "da": ("Dänischen", "Danish"), "no": ("Norwegischen", "Norwegian"), "nb": ("Norwegischen", "Norwegian"),
    "fi": ("Finnischen", "Finnish"), "tr": ("Türkischen", "Turkish"), "ja": ("Japanischen", "Japanese"),
    "zh": ("Chinesischen", "Chinese"),
}


def translation(original: dict | None, lang: str | None) -> str:
    """That the text is a translation, from which language, by whom and with
    what: from the header's ``original_language``, ``translator`` (a person)
    and ``translated_with`` (a tool or model; its presence says the
    translation was made with the help of AI). '' for a text in the
    language it was written in."""
    o = original or {}
    source = (o.get("language") or "").strip().lower()
    volume = (lang or "").split("-")[0].lower()
    person = (o.get("translator") or "").strip()
    tool = (o.get("translated_with") or "").strip()
    if not person and not tool and (not source or source.split("-")[0] == volume):
        return ""
    de = language(lang) == "de"
    name = _LANGUAGES.get(source) or _LANGUAGES.get(source.split("-")[0])
    if de:
        words = ["Übersetzung"]
        if source:
            words.append(f"aus dem {name[0]}" if name else f"aus der Sprache „{source}“")
        sentence = " ".join(words) + (f" von {person}" if person else "")
        sentence += f", KI-gestützt ({tool})" if tool else ""
        return sentence + "."
    sentence = "Translated" + (f" from {name[1] if name else source}" if source else "")
    sentence += f" by {person}" if person else ""
    sentence += f", with the help of AI ({tool})" if tool else ""
    return sentence + "."


def citation(original: dict | None, lang: str | None) -> str:
    """The original as it is cited, from the master's metadata: author, title,
    and the journal it appeared in or the publisher that printed it, with
    place, year and DOI where they are given. German in the manner of the
    German humanities ("Autor, Titel, in: Zeitschrift 50 (1915), 395–415"),
    English in Chicago's ("Author, “Title,” Journal 50 (1915)"). Without a
    title it cites nothing. A translation says so behind it
    (``translation``)."""
    o = original or {}
    title = _VERSION_SUFFIX.sub("", o.get("title") or "").strip().rstrip(".")
    translated = translation(o, lang)
    if not title:
        return translated
    de = language(lang) == "de"
    names = [n.strip().rstrip(".") for n in o.get("authors") or [] if n.strip()]
    author = ("/".join(names) if de else
              " and ".join(names) if len(names) < 3 else ", ".join(names[:-1]) + ", and " + names[-1])
    journal = (o.get("journal") or "").strip().rstrip(".")
    publisher = (o.get("publisher") or "").strip().rstrip(".")
    place = (o.get("place") or "").strip()
    found = _YEAR.search(o.get("year") or o.get("published") or o.get("date") or "")
    year = found.group(1) if found else ""
    if journal:
        when = f" ({year})" if year and year not in journal else ""
        cited = (f"{title}, in: {journal}{when}" if de else f"“{title},” {journal}{when}")
    else:
        where = ": ".join(x for x in (place, publisher) if x)
        if year and year not in where:
            where = f"{where} {year}".strip() if de else ", ".join(x for x in (where, year) if x)
        cited = (f"{title}, {where}" if de and where else
                 f"{title} ({where})" if where else title)
    doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", (o.get("doi") or "").strip(), flags=re.I)
    if doi:
        cited += f", https://doi.org/{doi}"
    return ("Original: " + (f"{author}, " if author else "") + cited + "."
            + (f" {translated}" if translated else ""))


def enrichments(meta: dict, lang: str | None, notes: str = "footnotes") -> str:
    """What became of the enrichments; '' where the text carries none, or
    where they stand in the text as the master has them. ``notes`` is what
    the lettered notes are in this file: ``footnotes`` at the foot of the
    page, or ``notes`` that open where they are cited."""
    de = language(lang) == "de"
    what = kinds(meta, "de" if de else "en")
    e = meta.get("enrichments") or {}
    if not what:
        return ""
    if e.get("mode") == "none":
        if de:
            return (f" Leseausgabe: Die {what}, die die Studienausgabe dem Text hinzufügt, "
                    "sind weggelassen." + (" Wo der Text verbessert ist, steht die verbesserte "
                                           "Lesart ohne Kennzeichnung." if e.get("other") else ""))
        return (f" Reading edition: the {what} the study edition adds to the text are left out."
                + (" Where the text is corrected, the corrected reading stands unmarked."
                   if e.get("other") else ""))
    if not meta.get("lettered"):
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
    """The colophon of a PDF, and the face it is set in (``_face``)."""
    return _pdf(model, pages, marks) + _face(model["meta"])


def _face(meta: dict) -> str:
    """Which face the setting is set in, where it names one."""
    font = meta.get("font")
    if not font:
        return ""
    return f" Gesetzt aus der {font}." if language(meta.get("lang")) == "de" else f" Set in {font}."


def _pdf(model: dict, pages: str, marks: str = "inline") -> str:
    """The colophon of a PDF. ``pages`` says how the source's pages are set
    (a profile, or for the parallel text its overrun form); ``marks`` where a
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
