"""Asking a vision model where a lost footnote marker stands.

The third witness, after the text layer and Tesseract's reading of the page
image (``reflow/witness.py``). It is asked only about the footnotes the first
two left uncertain, and only when the caller says so: it is a network call, it
spends the user's quota, and its answers are not reproducible.

So the answers are stored, not used directly. They go to
``<pages>/image/asked.json`` beside the readings, and the reflow reads them like
every other input: the same pages and the same file give the same book. A
footnote that was asked once is not asked again, answered or not.

One request per volume, not one per page: free tiers count requests, not images
(about twenty a day per model). Each page with an uncertain footnote is sent as
one numbered picture of its text block, with the numbers to look for; the
answer is a JSON list naming, for each number the model can see, the word it
stands behind and that word's neighbours. Nothing here trusts it: the reflow
places a marker from an answer only where the word stands, with its neighbours,
in the gap between the markers that were found, and places it without a
decision only where Tesseract's pairing names the same place.

Gemini's REST interface through the standard library, so Scriptor gains no
dependency. The key is read from ``GEMINI_API_KEY`` (or ``GOOGLE_API_KEY``).
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

import pymupdf

from scriptor.page import SourcePage, loads
from scriptor.reflow.witness import ASKED_FILE, BODY_SHARE, IMAGE_DIR, _body_size

MODEL = "gemini-3.8-flash"
# Pictures per request. A volume with more pages to ask about takes more
# requests; the free tier's limit is on requests, the size of one is not.
MAX_IMAGES = 40
DPI = 130
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

PROMPT = """\
Each image is the text block of one printed book page. Footnote numbers are
set small and raised behind a word of the text. For each image you are told
which footnote numbers to find on it.

For every listed number you can see raised in the image, give
- "word": the word it stands behind, exactly as printed, with its punctuation;
- "before": the word in front of that word on the same line ("" if none);
- "after": the word that follows the raised number ("" if none).

Leave out a number you cannot see. Do not guess, and do not report a number
that was not listed. Answer with a JSON array of objects
{"image": <image number>, "note": <footnote number>, "before": ..., "word": ..., "after": ...}.
"""

SCHEMA = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "image": {"type": "INTEGER"},
            "note": {"type": "INTEGER"},
            "before": {"type": "STRING"},
            "word": {"type": "STRING"},
            "after": {"type": "STRING"},
        },
        "required": ["image", "note", "before", "word", "after"],
    },
}


class AskUnavailable(RuntimeError):
    """No key, no network, or the quota is spent."""


def api_key() -> str | None:
    return os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or None


def text_block(page: pymupdf.Page, layer: SourcePage, dpi: int = DPI) -> bytes:
    """The page's running text as a grey PNG: the lines set in the body size,
    from the first to the last. The notes below are left out -- they are not
    where the markers are, and they hold numbers that would mislead."""
    body = _body_size(layer.lines)
    boxes = [ln.box for ln in layer.lines if ln.box is not None and (
        body is None or ln.size is None or ln.size >= BODY_SHARE * body)]
    clip = page.rect
    if boxes:
        clip = pymupdf.Rect(min(b.x0 for b in boxes) - 6, min(b.y0 for b in boxes) - 6,
                            max(b.x1 for b in boxes) + 6, max(b.y1 for b in boxes) + 6) & page.rect
    return page.get_pixmap(dpi=dpi, clip=clip, colorspace=pymupdf.csGRAY).tobytes("png")


def _post(url: str, key: str, payload: dict, timeout: float = 300) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json",
                                          "x-goog-api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", "replace")[:300]
        if err.code == 429:
            raise AskUnavailable(f"quota spent for now ({detail})") from err
        raise AskUnavailable(f"HTTP {err.code}: {detail}") from err
    except urllib.error.URLError as err:
        raise AskUnavailable(f"no connection: {err.reason}") from err


def _answer_text(data: dict) -> str:
    try:
        parts = data["candidates"][0]["content"]["parts"]
    except (KeyError, IndexError) as err:
        raise AskUnavailable(f"no answer in the reply: {str(data)[:300]}") from err
    return "".join(p.get("text", "") for p in parts)


def load(pages_dir: str | Path) -> dict:
    path = Path(pages_dir) / IMAGE_DIR / ASKED_FILE
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"questions": [], "answers": []}


def ask(pdf_path: str | Path, pages_dir: str | Path, notes: list[tuple[int, int]], *,
        model: str = MODEL, key: str | None = None, post=_post) -> int:
    """Ask about ``notes`` -- (physical page, printed number) -- that were not
    asked before, store what comes back, and return how many answers name a
    word. Raises ``AskUnavailable`` before sending anything if there is no key."""
    pages_dir = Path(pages_dir)
    store = load(pages_dir)
    done = {(q["page"], q["note"]) for q in store["questions"]}
    todo: dict[int, list[int]] = {}
    for page, num in sorted(set(notes)):
        if (page, num) not in done:
            todo.setdefault(page, []).append(num)
    if not todo:
        return 0
    key = key or api_key()
    if not key:
        raise AskUnavailable("no key: set GEMINI_API_KEY")

    found = 0
    order = sorted(todo)
    with pymupdf.open(pdf_path) as doc:
        for first in range(0, len(order), MAX_IMAGES):
            batch = order[first:first + MAX_IMAGES]
            parts: list[dict] = [{"text": PROMPT}]
            for i, page in enumerate(batch, start=1):
                layer = loads((pages_dir / f"{page:08d}.json").read_text(encoding="utf-8"))
                png = text_block(doc[page - 1], layer)
                nums = ", ".join(map(str, todo[page]))
                parts.append({"text": f"Image {i}: footnote numbers {nums}"})
                parts.append({"inline_data": {"mime_type": "image/png",
                                              "data": base64.b64encode(png).decode("ascii")}})
            payload = {
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"temperature": 0, "responseMimeType": "application/json",
                                     "responseSchema": SCHEMA},
            }
            data = post(URL.format(model=model), key, payload)
            try:
                answers = json.loads(_answer_text(data))
            except json.JSONDecodeError as err:
                raise AskUnavailable(f"the answer is not JSON: {err}") from err
            for a in answers if isinstance(answers, list) else []:
                img, num, word = a.get("image"), a.get("note"), str(a.get("word") or "").strip()
                if not isinstance(img, int) or not 1 <= img <= len(batch):
                    continue
                page = batch[img - 1]
                # Only what was asked; one word, not a sentence.
                if num not in todo[page] or not word or len(word.split()) != 1:
                    continue
                store["answers"].append({
                    "page": page, "note": num, "word": word,
                    "before": str(a.get("before") or "").strip(),
                    "after": str(a.get("after") or "").strip(),
                })
                found += 1
            store["questions"] += [{"page": p, "note": n} for p in batch for n in todo[p]]
            store["model"] = model
            store["asked"] = date.today().isoformat()
            folder = pages_dir / IMAGE_DIR
            folder.mkdir(parents=True, exist_ok=True)
            (folder / ASKED_FILE).write_text(json.dumps(store, ensure_ascii=False, indent=1),
                                             encoding="utf-8")
            print(f"Asked {model} about {len(batch)} pages in one request: "
                  f"{found} answers", file=sys.stderr)
    return found
