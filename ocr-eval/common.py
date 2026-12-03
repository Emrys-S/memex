"""Shared bits for the handwriting-OCR bake-off. PROMPT is a verbatim copy of the one in boox_to_obsidian.py's
ocr_with_claude() (plus its default OCR_CONTEXT), so every model reads the same instructions the pipeline gives Claude."""
import json
import re
from pathlib import Path

HERE = Path(__file__).parent
PAGES = HERE / "pages"        # copied page images (personal handwriting; git-ignored)
RESULTS = HERE / "results"    # one folder per model (git-ignored)
VAULT = Path("/Users/emrys/Obsidian Vault")

OCR_CONTEXT = ("These are working notes by a policy researcher on digital governance, "
               "UN processes, AI and standards; use that context to read ambiguous handwriting "
               "sensibly, as a human colleague would.")

PROMPT = (
    "Please transcribe all handwritten text in this image exactly as written. "
    "Output only the transcribed text with no commentary, preamble, or explanation. "
    "Preserve paragraph breaks and list structure where visible. "
    "Use markdown formatting where appropriate (e.g. # for headings, - for lists). "
    "If the handwriting contains a table, reconstruct it as a proper Markdown table "
    "(pipes and a header separator row) rather than plain text. "
    "If it contains mathematical notation or equations, transcribe them as LaTeX "
    "(use $...$ for inline math and $$...$$ for block equations) rather than guessing "
    "at the symbols as plain text. "
    "If part of the page is a diagram, sketch, or drawing with no meaningful handwritten "
    "text to transcribe, do not attempt a literal transcription of it \u2014 instead write a "
    "concise one- or two-sentence caption describing what it shows, prefixed with "
    "'Diagram: '. The original image is embedded separately regardless, so the caption "
    "only needs to describe it, not reproduce it. "
    "Preserve any symbols like @Name, #tag, T:, P:, W:, !!, ?? exactly as written, "
    "character for character. Do not interpret, normalize, or 'correct' ambiguous marks. "
    "Handwritten arrows (->, \u2192) or plain dashes are NOT the T: task symbol \u2014 transcribe "
    "them as arrows or dashes, never as 'T:', even if the handwriting is ambiguous. "
    "Keep the lines in the same order as on the page, and use plain spaces or markdown "
    "indentation for layout -- never HTML entities such as &nbsp;. " + OCR_CONTEXT
)

# the pipeline's routing vocabulary: a missed or invented one of these loses a task / backlink, so it is scored separately
SYMBOLS = {
    "@name": re.compile(r"@[\w\-]+"),
    "T:": re.compile(r"(?m)(?:^|\s)T:\s"),
    "P:": re.compile(r"(?m)(?:^|\s)P:\s"),
    "W:": re.compile(r"(?m)(?:^|\s)W:\s"),
    "!!": re.compile(r"!!"),
    "??": re.compile(r"\?\?"),
    "#tag": re.compile(r"(?<![\w&])#[A-Za-z][\w\-]*"),
}


def load_pages() -> list:
    f = PAGES / "pages.json"
    return json.loads(f.read_text()) if f.exists() else []


def result_path(model: str, page_id: str) -> Path:
    return RESULTS / model.replace(":", "_").replace("/", "_") / f"{page_id}.md"
