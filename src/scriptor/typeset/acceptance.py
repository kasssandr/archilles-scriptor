"""The acceptance of a set PDF by a checker that is not ours.

A setting is checked by PdfCraft's Accessibility Checker (the full check of
Acrobat's, 32 rules: tagging, language, title, bookmarks, reading order,
headings, lists ...), run headless through ``pdfcraft-cli``. A checker
written by others finds what our own tests are blind to, because they were
written by the same hand as the code.

PdfCraft is not a dependency. Its command line is found as ``PDFCRAFT_CLI``
in the environment or as ``pdfcraft-cli`` on the PATH; without it the
acceptance says so and passes nothing.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

# Rules a setting fails by Typst's tagging, not by anything the typesetter
# decides. Reported, but they do not fail the acceptance.
KNOWN = {
    "lbl-lbody": "Typst tags note numbers as Lbl in paragraphs and notes; "
                 "the checker accepts Lbl only inside a list item",
    "table-summary": "Typst sets a table's summary only as alternative text, which would hide "
                     "the note anchors in it; such a table goes without",
}


@dataclass
class Acceptance:
    pdf: Path
    checked: bool = False                # False: no checker found
    passed: int = 0
    manual: int = 0
    failed: list[tuple[str, list[str]]] = field(default_factory=list)   # (rule, findings)
    known: list[tuple[str, int]] = field(default_factory=list)          # (rule, findings)
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.checked and not self.failed and not self.error

    def text(self) -> str:
        if not self.checked:
            return f"Acceptance: not checked ({self.error})"
        if self.error:
            return f"Acceptance: ERROR {self.error}"
        lines = [f"Acceptance (PdfCraft accessibility check): "
                 f"{'passed' if self.ok else 'FAILED'} -- {self.passed} rules passed, "
                 f"{len(self.failed)} failed, {self.manual} for a person to check"]
        for rule, findings in self.failed:
            lines.append(f"  FAILED {rule}: " + "; ".join(findings[:3])
                         + (f" (+{len(findings) - 3})" if len(findings) > 3 else ""))
        for rule, n in self.known:
            lines.append(f"  known  {rule} ({n} findings): {KNOWN[rule]}")
        return "\n".join(lines)


def checker() -> str | None:
    """The path of ``pdfcraft-cli``, or None."""
    return os.environ.get("PDFCRAFT_CLI") or shutil.which("pdfcraft-cli")


def accept(pdf: str | Path, *, timeout: int = 300) -> Acceptance:
    """Run the accessibility check on ``pdf``."""
    pdf = Path(pdf).resolve()
    result = Acceptance(pdf=pdf)
    exe = checker()
    if not exe:
        result.error = "pdfcraft-cli not found; set PDFCRAFT_CLI"
        return result
    result.checked = True
    steps = [{"tool": "doc_open", "args": {"path": str(pdf)}},
             {"tool": "accessibility_check", "args": {"doc": 1}}]
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "steps.json"
        script.write_text(json.dumps(steps), encoding="utf-8")
        try:
            run = subprocess.run([exe, "run", "--script", str(script), "--report"],
                                 capture_output=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            result.error = f"pdfcraft-cli: {exc}"
            return result
    try:
        report = json.loads(run.stdout.decode("utf-8"))
        check = report["steps"][1]["result"][0]
    except (ValueError, KeyError, IndexError, TypeError):
        result.error = (f"pdfcraft-cli gave no report (exit {run.returncode}): "
                        f"{run.stderr.decode('utf-8', 'replace')[:200]}")
        return result
    for rule in check.get("results", []):
        status = rule.get("status")
        if status == "passed":
            result.passed += 1
        elif status == "manual":
            result.manual += 1
        elif status == "failed":
            findings = [f"{f.get('message', '')}" + (f" (p. {f['page']})" if f.get("page") else "")
                        for f in rule.get("findings", [])]
            if rule["rule"] in KNOWN:
                result.known.append((rule["rule"], len(findings)))
            else:
                result.failed.append((rule["rule"], findings))
    return result
