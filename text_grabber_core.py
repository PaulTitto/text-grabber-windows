"""Core local OCR, post-grab cleanup, table extraction, PDF rendering, and storage for Text Grabber."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import fitz  # PyMuPDF
from PIL import Image, ImageEnhance, ImageOps


def get_resource_path(filename: str) -> str:
    """Resolve bundled resource path for both source runs and PyInstaller .exe."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, filename)


APP_DIR = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(os.path.abspath(__file__))
OCR_EXE = get_resource_path("ocr_engine.exe")
DATA_DIR = os.path.join(APP_DIR, "data")
STORE_PATH = os.path.join(DATA_DIR, "store.json")

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tiff", ".tif", ".gif"}
SUPPORTED_EXTENSIONS = IMAGE_EXTENSIONS | {".pdf"}

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class CleanupOptions:
    """Options for post-grab text cleanup."""

    trim_lines: bool = True
    remove_blank_lines: bool = False
    unwrap_paragraphs: bool = False
    single_line: bool = False
    remove_non_ascii: bool = False


def list_ocr_languages() -> list[dict[str, str]]:
    """Return installed Windows OCR languages from the local ocr_engine.exe."""
    if not os.path.exists(OCR_EXE):
        return []
    proc = subprocess.run(
        [OCR_EXE, "--list-langs"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        creationflags=_CREATE_NO_WINDOW,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    try:
        data = json.loads(proc.stdout)
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def run_ocr(image_or_path: Image.Image | str, lang_tag: str | None = None) -> dict[str, Any]:
    """Run local Windows OCR on a PIL Image or image file path.

    Returns a dict with keys: language, width, height, text, lines.
    """
    if not os.path.exists(OCR_EXE):
        raise FileNotFoundError(f"Local OCR engine not found: {OCR_EXE}")

    temp_path: str | None = None
    try:
        if isinstance(image_or_path, str):
            img = Image.open(image_or_path)
        else:
            img = image_or_path

        # Upscale very small crops slightly so Windows OCR recognizes small UI text reliably.
        w, h = img.size
        scale = 1.0
        if w < 120 or h < 40:
            scale = 2.0
            img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)

        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGB")

        fd, temp_path = tempfile.mkstemp(suffix=".png", prefix="tg_ocr_")
        os.close(fd)
        img.save(temp_path, format="PNG")

        cmd = [OCR_EXE, temp_path]
        if lang_tag:
            cmd.append(lang_tag)

        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            creationflags=_CREATE_NO_WINDOW,
            check=False,
        )
        if proc.returncode != 0:
            err = proc.stderr.strip() or f"OCR exited with code {proc.returncode}"
            raise RuntimeError(err)

        result = json.loads(proc.stdout)
        if scale != 1.0 and "lines" in result:
            for line in result["lines"]:
                for word in line.get("words", []):
                    word["x"] = round(word["x"] / scale, 1)
                    word["y"] = round(word["y"] / scale, 1)
                    word["w"] = round(word["w"] / scale, 1)
                    word["h"] = round(word["h"] / scale, 1)
        return result
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def clean_text(text: str, opts: CleanupOptions) -> str:
    """Apply post-grab cleanup options to extracted text."""
    if not text:
        return ""

    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")

    if opts.trim_lines:
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in lines]

    if opts.remove_blank_lines:
        lines = [ln for ln in lines if ln.strip() != ""]

    if opts.single_line:
        result = " ".join(ln.strip() for ln in lines if ln.strip())
    elif opts.unwrap_paragraphs:
        paragraphs: list[str] = []
        current: list[str] = []
        for ln in lines:
            if ln.strip() == "":
                if current:
                    paragraphs.append(" ".join(current))
                    current = []
            else:
                current.append(ln.strip())
        if current:
            paragraphs.append(" ".join(current))
        result = "\n\n".join(paragraphs)
    else:
        result = "\n".join(lines)

    if opts.remove_non_ascii:
        result = result.encode("ascii", errors="ignore").decode("ascii")

    return result


def deduplicate_lines(text: str) -> str:
    """Remove duplicate lines while preserving first-seen order."""
    seen: set[str] = set()
    out: list[str] = []
    for ln in text.replace("\r\n", "\n").split("\n"):
        if ln not in seen:
            seen.add(ln)
            out.append(ln)
    return "\n".join(out)


def sort_lines(text: str, reverse: bool = False) -> str:
    """Sort non-empty lines alphabetically."""
    lines = [ln for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
    return "\n".join(sorted(lines, key=str.casefold, reverse=reverse))


def transform_case(text: str, mode: str) -> str:
    """Transform text case: upper, lower, title, or sentence."""
    if mode == "upper":
        return text.upper()
    if mode == "lower":
        return text.lower()
    if mode == "title":
        return text.title()
    if mode == "sentence":
        return re.sub(
            r"(^|[.!?]\s+)([a-z])",
            lambda m: m.group(1) + m.group(2).upper(),
            text.lower(),
        )
    return text


def find_replace(
    text: str,
    pattern: str,
    replacement: str,
    use_regex: bool = False,
    case_sensitive: bool = False,
) -> tuple[str, int]:
    """Replace occurrences in text; returns (new_text, count)."""
    if not pattern:
        return text, 0
    flags = 0 if case_sensitive else re.IGNORECASE
    if use_regex:
        compiled = re.compile(pattern, flags)
        return compiled.subn(replacement, text)
    compiled = re.compile(re.escape(pattern), flags)
    return compiled.subn(lambda _m: replacement, text)


def ocr_to_table(ocr_data: dict[str, Any]) -> list[list[str]]:
    """Reconstruct a 2D spreadsheet table from OCR word bounding boxes.

    Uses Y-coordinate clustering for rows and X-gap analysis for columns.
    """
    words: list[dict[str, Any]] = []
    for line in ocr_data.get("lines", []):
        for w in line.get("words", []):
            if w.get("text", "").strip():
                words.append(w)

    if not words:
        raw_text = (ocr_data.get("text") or "").strip()
        if not raw_text:
            return []
        return [[ln] for ln in raw_text.splitlines() if ln.strip()]

    heights = [max(1.0, float(w["h"])) for w in words]
    median_h = statistics.median(heights)
    row_tol = max(4.0, median_h * 0.55)

    # Sort top-to-bottom, then cluster into rows by vertical center.
    sorted_by_y = sorted(words, key=lambda w: w["y"] + w["h"] / 2.0)
    rows_raw: list[list[dict[str, Any]]] = []
    row_centers: list[float] = []

    for w in sorted_by_y:
        cy = w["y"] + w["h"] / 2.0
        placed = False
        for idx, rc in enumerate(row_centers):
            if abs(cy - rc) <= row_tol:
                rows_raw[idx].append(w)
                row_centers[idx] = sum(x["y"] + x["h"] / 2.0 for x in rows_raw[idx]) / len(rows_raw[idx])
                placed = True
                break
        if not placed:
            rows_raw.append([w])
            row_centers.append(cy)

    # Sort each row left-to-right and measure horizontal gaps to separate cells vs spaces.
    gaps: list[float] = []
    for row in rows_raw:
        row.sort(key=lambda w: w["x"])
        for i in range(len(row) - 1):
            gap = row[i + 1]["x"] - (row[i]["x"] + row[i]["w"])
            if gap > 0:
                gaps.append(gap)

    # Estimate column split threshold: larger than normal word spacing.
    char_widths = [w["w"] / max(1, len(w["text"])) for w in words]
    median_char_w = statistics.median(char_widths) if char_widths else 8.0
    cell_gap_threshold = max(median_char_w * 2.2, median_h * 0.9)

    # Build cell segments per row.
    row_cells: list[list[tuple[float, str]]] = []
    all_cell_starts: list[float] = []

    for row in rows_raw:
        cells: list[tuple[float, str]] = []
        cur_words = [row[0]["text"]]
        cur_x = row[0]["x"]
        prev_end = row[0]["x"] + row[0]["w"]
        for w in row[1:]:
            gap = w["x"] - prev_end
            if gap > cell_gap_threshold:
                cells.append((cur_x, " ".join(cur_words)))
                all_cell_starts.append(cur_x)
                cur_words = [w["text"]]
                cur_x = w["x"]
            else:
                cur_words.append(w["text"])
            prev_end = max(prev_end, w["x"] + w["w"])
        cells.append((cur_x, " ".join(cur_words)))
        all_cell_starts.append(cur_x)
        row_cells.append(cells)

    # Cluster cell X-starts into global column anchors.
    col_tol = max(12.0, median_char_w * 3.0)
    col_anchors: list[float] = []
    for x in sorted(all_cell_starts):
        if not col_anchors or abs(x - col_anchors[-1]) > col_tol:
            col_anchors.append(x)
        else:
            col_anchors[-1] = (col_anchors[-1] + x) / 2.0

    num_cols = max(1, len(col_anchors))
    table: list[list[str]] = []
    for cells in row_cells:
        grid_row = [""] * num_cols
        for cx, text in cells:
            col_idx = min(range(num_cols), key=lambda i: abs(col_anchors[i] - cx))
            if grid_row[col_idx]:
                grid_row[col_idx] += " " + text
            else:
                grid_row[col_idx] = text
        table.append(grid_row)

    return table


def table_to_tsv(table: list[list[str]]) -> str:
    """Format a 2D table as tab-separated values for Excel / Google Sheets paste."""
    return "\n".join("\t".join(cell.replace("\t", " ") for cell in row) for row in table)


def table_to_csv(table: list[list[str]]) -> str:
    """Format a 2D table as RFC-4180 CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerows(table)
    return buf.getvalue()


def _sanitize_sql_col(name: str, fallback_idx: int) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]+", "_", name.strip()).strip("_").lower()
    if not cleaned or cleaned[0].isdigit():
        return f"col_{fallback_idx + 1}"
    return cleaned


def _sql_literal(val: str) -> str:
    v = val.strip()
    if v == "" or v.upper() == "NULL":
        return "NULL"
    if re.fullmatch(r"-?\d+(?:\.\d+)?", v):
        return v
    return "'" + v.replace("'", "''") + "'"


def table_to_sql_cte(table: list[list[str]], cte_name: str = "grabbed_data") -> str:
    """Format a 2D table as a SQL CTE (WITH ... AS (SELECT ... UNION ALL ...))."""
    if not table:
        return ""
    headers = [_sanitize_sql_col(h, i) for i, h in enumerate(table[0])]
    data_rows = table[1:] if len(table) > 1 else [[""] * len(headers)]
    selects: list[str] = []
    for row in data_rows:
        cols = [f"{_sql_literal(row[i] if i < len(row) else '')} AS {headers[i]}" for i in range(len(headers))]
        selects.append("  SELECT " + ", ".join(cols))
    return f"WITH {cte_name} AS (\n" + "\n  UNION ALL\n".join(selects) + f"\n)\nSELECT * FROM {cte_name};"


def table_to_json_records(table: list[list[str]]) -> str:
    """Format a 2D table (first row as headers) as pretty JSON records."""
    if not table:
        return "[]"
    headers = [h.strip() or f"col_{i + 1}" for i, h in enumerate(table[0])]
    records = [
        {headers[i]: (row[i] if i < len(row) else "") for i in range(len(headers))}
        for row in table[1:]
    ]
    return json.dumps(records, indent=2, ensure_ascii=False)


def table_to_markdown(table: list[list[str]]) -> str:
    """Format a 2D table as a Markdown table."""
    if not table:
        return ""
    num_cols = max(len(r) for r in table)
    norm = [r + [""] * (num_cols - len(r)) for r in table]
    header = "| " + " | ".join(c.replace("|", "\\|") for c in norm[0]) + " |"
    sep = "| " + " | ".join("---" for _ in range(num_cols)) + " |"
    body = ["| " + " | ".join(c.replace("|", "\\|") for c in row) + " |" for row in norm[1:]]
    return "\n".join([header, sep, *body])


def text_to_sql_in(text: str) -> str:
    """Convert grabbed IDs/lines/values into a deduplicated SQL IN (...) list."""
    tokens: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        for part in re.split(r"[,\t;]+", line):
            val = part.strip().strip("'\"")
            if val:
                tokens.append(val)
    unique = list(dict.fromkeys(tokens))
    if not unique:
        return "()"
    all_numeric = all(re.fullmatch(r"-?\d+(?:\.\d+)?", t) for t in unique)
    if all_numeric:
        return "(" + ", ".join(unique) + ")"
    escaped = ["'" + t.replace("'", "''") + "'" for t in unique]
    return "(" + ", ".join(escaped) + ")"


def parse_text_to_table(text: str) -> list[list[str]]:
    """Parse delimited or terminal-aligned text (|, tab, comma, multi-space) into a 2D table."""
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
    # Drop ASCII box-drawing / markdown separator lines like +---+---+ or |---|---|
    lines = [ln for ln in lines if not re.fullmatch(r"[\s|+\-=:]+", ln)]
    if not lines:
        return []

    sample = "\n".join(lines[:10])
    if "|" in sample:
        rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in lines]
    elif "\t" in sample:
        rows = [[c.strip() for c in ln.split("\t")] for ln in lines]
    elif "," in sample:
        rows = [[c.strip() for c in row] for row in csv.reader(lines)]
    elif ";" in sample:
        rows = [[c.strip() for c in ln.split(";")] for ln in lines]
    else:
        rows = [[c.strip() for c in re.split(r"\s{2,}", ln.strip())] for ln in lines]

    num_cols = max((len(r) for r in rows), default=1)
    return [r + [""] * (num_cols - len(r)) for r in rows]


def _infer_sql_type(values: list[str]) -> str:
    non_empty = [v.strip() for v in values if v.strip() and v.strip().upper() != "NULL"]
    if not non_empty:
        return "VARCHAR(255)"
    if all(v.lower() in ("true", "false") for v in non_empty):
        return "BOOLEAN"
    if all(re.fullmatch(r"-?\d+", v) for v in non_empty):
        return "BIGINT"
    if all(re.fullmatch(r"-?\d+(?:\.\d+)?", v) for v in non_empty):
        return "DOUBLE PRECISION"
    if all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) for v in non_empty):
        return "DATE"
    if all(re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?", v) for v in non_empty):
        return "TIMESTAMP"
    return "VARCHAR(255)"


def table_to_create_table_ddl(table: list[list[str]], table_name: str = "grabbed_data") -> str:
    """Infer column types from table rows and generate a CREATE TABLE DDL statement."""
    if not table:
        return ""
    headers = [_sanitize_sql_col(h, i) for i, h in enumerate(table[0])]
    data_rows = table[1:]
    col_defs: list[str] = []
    for i, col_name in enumerate(headers):
        col_vals = [r[i] if i < len(r) else "" for r in data_rows]
        sql_type = _infer_sql_type(col_vals)
        col_defs.append(f"  {col_name} {sql_type}")
    return f"CREATE TABLE {table_name} (\n" + ",\n".join(col_defs) + "\n);"


def _py_literal(val: str) -> Any:
    v = val.strip()
    if v == "" or v.upper() == "NULL":
        return None
    if v.lower() == "true":
        return True
    if v.lower() == "false":
        return False
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    if re.fullmatch(r"-?\d+\.\d+", v):
        return float(v)
    return v


def table_to_pandas_code(table: list[list[str]]) -> str:
    """Format a 2D table as a Python pandas DataFrame snippet."""
    if not table:
        return "import pandas as pd\ndf = pd.DataFrame([])"
    headers = [h.strip() or f"col_{i + 1}" for i, h in enumerate(table[0])]
    records = [
        {headers[i]: _py_literal(row[i] if i < len(row) else "") for i in range(len(headers))}
        for row in table[1:]
    ]
    return "import pandas as pd\n\ndf = pd.DataFrame(" + repr(records) + ")"


def table_to_polars_code(table: list[list[str]]) -> str:
    """Format a 2D table as a Python polars DataFrame snippet."""
    if not table:
        return "import polars as pl\ndf = pl.DataFrame({})"
    headers = [h.strip() or f"col_{i + 1}" for i, h in enumerate(table[0])]
    columns = {
        headers[i]: [_py_literal(row[i] if i < len(row) else "") for row in table[1:]]
        for i in range(len(headers))
    }
    return "import polars as pl\n\ndf = pl.DataFrame(" + repr(columns) + ")"


def json_to_table(text: str) -> list[list[str]]:
    """Convert JSON array, single JSON object, or NDJSON lines into a 2D table."""
    stripped = text.strip()
    if not stripped:
        return []

    records: list[dict[str, Any]] = []
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            records = [parsed]
        elif isinstance(parsed, list):
            records = [item if isinstance(item, dict) else {"value": item} for item in parsed]
    except json.JSONDecodeError:
        # Try NDJSON (one JSON object per line)
        for line in stripped.splitlines():
            ln = line.strip()
            if not ln:
                continue
            obj = json.loads(ln)
            records.append(obj if isinstance(obj, dict) else {"value": obj})

    if not records:
        return []

    headers: list[str] = []
    for rec in records:
        for k in rec.keys():
            ks = str(k)
            if ks not in headers:
                headers.append(ks)

    rows: list[list[str]] = [headers]
    for rec in records:
        row: list[str] = []
        for h in headers:
            val = rec.get(h, "")
            if isinstance(val, (dict, list)):
                row.append(json.dumps(val, ensure_ascii=False))
            elif val is None:
                row.append("")
            else:
                row.append(str(val))
        rows.append(row)
    return rows


def enhance_image_for_ocr(img: Image.Image, invert: bool = False, high_contrast: bool = False) -> Image.Image:
    """Apply optional inversion and contrast/sharpness boost for dark or blurry screenshots."""
    out = img.convert("RGB")
    if invert:
        out = ImageOps.invert(out)
    if high_contrast:
        out = ImageEnhance.Contrast(out).enhance(1.6)
        out = ImageEnhance.Sharpness(out).enhance(1.4)
    return out


class PdfDocument:
    """Local PDF renderer using PyMuPDF (fitz)."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._doc = fitz.open(path)

    @property
    def page_count(self) -> int:
        return len(self._doc)

    def render_page(self, page_index: int, dpi: int = 200) -> Image.Image:
        if page_index < 0 or page_index >= len(self._doc):
            raise IndexError(f"Page {page_index} out of range (0..{len(self._doc) - 1})")
        page = self._doc[page_index]
        zoom = dpi / 72.0
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        return Image.frombytes("RGB", [pix.width, pix.height], pix.samples)

    def close(self) -> None:
        self._doc.close()


_URL_RE = re.compile(r"https?://[^\s<>\"'\]\)]+")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-\(\)]{7,}\d)")

_CHOICE_LINE_RE = re.compile(r"^\s*(?:[\(\[]?([A-Ea-e])[\)\]\.:])\s+(\S.*)$")
_INLINE_CHOICES_RE = re.compile(r"(?:^|\s)([A-Ea-e])[\.\)]\s+\S+.*?(?:\s)([B-Eb-e])[\.\)]\s+\S+")
_QUESTION_STARTERS_RE = re.compile(
    r"(?:^|\n|\.\s+)(?:"
    r"what|which|who|whom|whose|where|when|why|how|"
    r"apa|apakah|siapa|dimana|di mana|kapan|mengapa|kenapa|bagaimana|berapa|berapakah|manakah"
    r")\b",
    re.IGNORECASE,
)
_EXPLICIT_PROMPT_RE = re.compile(
    r"\b(?:"
    r"which of the following|choose the|select the|true or false|fill in the blank|"
    r"solve for|calculate the|compute the|determine the|explain why|explain how|"
    r"manakah yang|pilihlah|berapakah|apakah yang|benar atau salah|hitunglah|jelaskan|tentukan nilai"
    r")\b",
    re.IGNORECASE,
)

DEFAULT_AI_SYSTEM_PROMPT = (
    "You are a concise, accurate assistant integrated into a desktop OCR tool. "
    "When given text containing a question or multiple-choice options, "
    "state the correct answer clearly on the first line, followed by a brief, clear explanation. "
    "If the text is code, an error, or a technical excerpt, explain or help directly. "
    "Always reply in the same language as the input text unless asked otherwise."
)

AI_PROVIDER_PRESETS: list[dict[str, Any]] = [
    {
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "requires_key": True,
    },
    {
        "name": "Gemini (OpenAI-compat)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "default_model": "gemini-2.5-flash",
        "requires_key": True,
    },
    {
        "name": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "llama-3.3-70b-versatile",
        "requires_key": True,
    },
    {
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "openai/gpt-4o-mini",
        "requires_key": True,
    },
    {
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "requires_key": True,
    },
    {
        "name": "Ollama (Local)",
        "base_url": "http://localhost:11434/v1",
        "default_model": "llama3.2",
        "requires_key": False,
    },
    {
        "name": "Custom",
        "base_url": "",
        "default_model": "",
        "requires_key": False,
    },
]

DEFAULT_SETTINGS: dict[str, Any] = {
    "theme": "light",
    "auto_copy": True,
    "ocr_language": "",
    "ai_enabled": False,
    "ai_base_url": "https://api.openai.com/v1",
    "ai_api_key": "",
    "ai_model": "gpt-4o-mini",
    "ai_auto_answer": True,
    "ai_copy_answer": False,
    "ai_temperature": 0.2,
    "ai_system_prompt": DEFAULT_AI_SYSTEM_PROMPT,
}

DEFAULT_PRESETS: list[dict[str, Any]] = [
    {
        "name": "Clean PDF Paragraph",
        "trim_lines": True,
        "remove_blank_lines": False,
        "unwrap_paragraphs": True,
        "single_line": False,
        "remove_non_ascii": False,
        "extract_pattern": "",
    },
    {
        "name": "Single Clean Line",
        "trim_lines": True,
        "remove_blank_lines": True,
        "unwrap_paragraphs": False,
        "single_line": True,
        "remove_non_ascii": False,
        "extract_pattern": "",
    },
    {
        "name": "Extract Emails",
        "trim_lines": True,
        "remove_blank_lines": True,
        "unwrap_paragraphs": False,
        "single_line": False,
        "remove_non_ascii": False,
        "extract_pattern": r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
    },
    {
        "name": "Extract URLs",
        "trim_lines": True,
        "remove_blank_lines": True,
        "unwrap_paragraphs": False,
        "single_line": False,
        "remove_non_ascii": False,
        "extract_pattern": r"https?://[^\s<>\"'\]\)]+",
    },
    {
        "name": "Extract Numbers",
        "trim_lines": True,
        "remove_blank_lines": True,
        "unwrap_paragraphs": False,
        "single_line": False,
        "remove_non_ascii": False,
        "extract_pattern": r"-?\d+(?:[.,]\d+)?",
    },
    {
        "name": "Extract UUIDs",
        "trim_lines": True,
        "remove_blank_lines": True,
        "unwrap_paragraphs": False,
        "single_line": False,
        "remove_non_ascii": False,
        "extract_pattern": r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b",
    },
    {
        "name": "Extract IPv4",
        "trim_lines": True,
        "remove_blank_lines": True,
        "unwrap_paragraphs": False,
        "single_line": False,
        "remove_non_ascii": False,
        "extract_pattern": r"\b(?:\d{1,3}\.){3}\d{1,3}\b",
    },
    {
        "name": "Extract Timestamps",
        "trim_lines": True,
        "remove_blank_lines": True,
        "unwrap_paragraphs": False,
        "single_line": False,
        "remove_non_ascii": False,
        "extract_pattern": r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?)?\b",
    },
    {
        "name": "Filter Error Lines",
        "trim_lines": True,
        "remove_blank_lines": True,
        "unwrap_paragraphs": False,
        "single_line": False,
        "remove_non_ascii": False,
        "extract_pattern": r"^.*(?:ERROR|FATAL|CRITICAL|Exception|Traceback).*$",
        "regex_flags": "IM",
    },
]


def detect_question(text: str) -> dict[str, Any]:
    """Detect whether grabbed text appears to be a question and/or has answer choices."""
    stripped = (text or "").strip()
    if len(stripped) < 4:
        return {
            "is_question": False,
            "has_choices": False,
            "choices": [],
            "confidence": "low",
            "reason": "",
        }

    # Remove URLs so query parameters like ?id=1 don't trigger false positives.
    text_no_urls = _URL_RE.sub(" ", stripped)
    lines = [ln.strip() for ln in text_no_urls.replace("\r\n", "\n").split("\n") if ln.strip()]

    # Detect multiple-choice option lines (e.g. A. ..., B. ..., C. ..., D. ...)
    choices: list[str] = []
    choice_letters: list[str] = []
    for ln in lines:
        m = _CHOICE_LINE_RE.match(ln)
        if m:
            letter = m.group(1).upper()
            if letter not in choice_letters:
                choice_letters.append(letter)
                choices.append(ln)

    has_choices = len(choice_letters) >= 2 and ("A" in choice_letters and "B" in choice_letters)
    if not has_choices and _INLINE_CHOICES_RE.search(text_no_urls) and "?" in text_no_urls:
        has_choices = True

    has_qmark = "?" in text_no_urls
    has_starter = bool(_QUESTION_STARTERS_RE.search(text_no_urls))
    has_explicit_prompt = bool(_EXPLICIT_PROMPT_RE.search(text_no_urls))
    word_count = len(re.findall(r"[A-Za-z]{2,}", text_no_urls))

    if has_choices and (has_qmark or has_starter or has_explicit_prompt or len(lines) >= 3):
        return {
            "is_question": True,
            "has_choices": True,
            "choices": choices,
            "confidence": "high",
            "reason": f"Multiple-choice question ({len(choices) or '2+'} options)",
        }

    if has_qmark and word_count >= 2:
        conf = "high" if (has_starter or has_explicit_prompt) else "medium"
        return {
            "is_question": True,
            "has_choices": has_choices,
            "choices": choices,
            "confidence": conf,
            "reason": "Question mark detected",
        }

    if has_explicit_prompt and word_count >= 3:
        return {
            "is_question": True,
            "has_choices": has_choices,
            "choices": choices,
            "confidence": "medium",
            "reason": "Question prompt phrase detected",
        }

    return {
        "is_question": False,
        "has_choices": False,
        "choices": [],
        "confidence": "low",
        "reason": "",
    }


def detect_smart_actions(text: str) -> dict[str, Any]:
    """Detect actionable entities (URLs, emails, phones, JSON, questions) in grabbed text."""
    stripped = text.strip()
    urls = list(dict.fromkeys(_URL_RE.findall(text)))
    emails = list(dict.fromkeys(_EMAIL_RE.findall(text)))
    phones = list(dict.fromkeys(p.strip() for p in _PHONE_RE.findall(text) if sum(c.isdigit() for c in p) >= 8))

    formatted_json: str | None = None
    if stripped.startswith(("{", "[")) and stripped.endswith(("}", "]")):
        try:
            parsed = json.loads(stripped)
            formatted_json = json.dumps(parsed, indent=2, ensure_ascii=False)
        except json.JSONDecodeError:
            formatted_json = None

    return {
        "urls": urls,
        "emails": emails,
        "phones": phones,
        "formatted_json": formatted_json,
        "question": detect_question(text),
    }


def is_local_base_url(base_url: str) -> bool:
    """Return True if base_url points to localhost or a local loopback address."""
    try:
        host = (urllib.parse.urlparse(base_url.strip()).hostname or "").lower()
    except ValueError:
        return False
    return host in ("localhost", "127.0.0.1", "::1", "0.0.0.0")


def normalize_chat_completions_url(base_url: str) -> str:
    """Normalize an OpenAI-compatible Base API URL to its /chat/completions endpoint."""
    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise ValueError("AI Base API URL is empty. Configure it in Settings.")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if url.endswith("/chat/completions"):
        return url
    return url + "/chat/completions"


def normalize_models_url(base_url: str) -> str:
    """Normalize an OpenAI-compatible Base API URL to its /models listing endpoint."""
    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise ValueError("AI Base API URL is empty.")
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    if url.endswith("/chat/completions"):
        url = url[: -len("/chat/completions")]
    if url.endswith("/models"):
        return url
    return url + "/models"


def is_ai_configured(settings: dict[str, Any]) -> bool:
    """Return True if AI is enabled and has a valid Base URL, model, and key (or local URL)."""
    if not settings.get("ai_enabled", False):
        return False
    base_url = str(settings.get("ai_base_url") or "").strip()
    model = str(settings.get("ai_model") or "").strip()
    api_key = str(settings.get("ai_api_key") or "").strip()
    if not base_url or not model:
        return False
    if not api_key and not is_local_base_url(base_url):
        return False
    return True


def _extract_ai_content(payload: dict[str, Any]) -> str:
    """Extract assistant reply text from an OpenAI-compatible chat completion JSON payload."""
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        first = choices[0] or {}
        message = first.get("message") or {}
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
        if isinstance(content, list):
            parts = [
                part.get("text", "")
                for part in content
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            ]
            joined = "".join(parts).strip()
            if joined:
                return joined
        # Fallback for reasoning-only or legacy text completions
        for alt_key in ("reasoning_content", "text"):
            alt = message.get(alt_key) or first.get(alt_key)
            if isinstance(alt, str) and alt.strip():
                return alt.strip()
    if isinstance(payload.get("output_text"), str) and payload["output_text"].strip():
        return payload["output_text"].strip()
    raise RuntimeError("AI API returned an empty response.")


def _parse_http_error(exc: urllib.error.HTTPError) -> str:
    """Format a readable error message from an HTTP error response."""
    code = exc.code
    detail = ""
    try:
        raw = exc.read().decode("utf-8", errors="replace")
        if raw.strip():
            try:
                body = json.loads(raw)
                err = body.get("error")
                if isinstance(err, dict):
                    detail = str(err.get("message") or err.get("code") or "")
                elif isinstance(err, str):
                    detail = err
                elif isinstance(body.get("message"), str):
                    detail = body["message"]
            except json.JSONDecodeError:
                detail = raw.strip()[:220]
    except Exception:
        pass

    hints = {
        401: "Invalid API Key (401 Unauthorized)",
        403: "Access denied (403 Forbidden)",
        404: "Endpoint or model not found (404)",
        429: "Rate limit or quota exceeded (429)",
    }
    prefix = hints.get(code, f"HTTP {code}")
    return f"{prefix}: {detail}" if detail else prefix


def ask_ai(
    prompt_text: str,
    settings: dict[str, Any],
    user_instruction: str = "",
    timeout: int = 45,
) -> dict[str, Any]:
    """Send grabbed text (and optional instruction) to an OpenAI-compatible Chat Completions API.

    Returns a dict with keys: answer, model, usage.
    """
    text = (prompt_text or "").strip()
    if not text:
        raise ValueError("No text provided to send to AI.")

    base_url = str(settings.get("ai_base_url") or "").strip()
    api_key = str(settings.get("ai_api_key") or "").strip()
    model = str(settings.get("ai_model") or "").strip()
    system_prompt = str(settings.get("ai_system_prompt") or DEFAULT_AI_SYSTEM_PROMPT).strip()
    try:
        temperature = float(settings.get("ai_temperature", 0.2))
    except (TypeError, ValueError):
        temperature = 0.2

    endpoint = normalize_chat_completions_url(base_url)
    if not model:
        raise ValueError("AI Model is empty. Set a model name in Settings.")
    if not api_key and not is_local_base_url(base_url):
        raise ValueError("API Key is empty. Add your API Key in Settings (or use a local Ollama Base URL).")

    if user_instruction.strip():
        user_content = f"{user_instruction.strip()}\n\n---\n{text}"
    else:
        user_content = text

    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": user_content})

    body = json.dumps(
        {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
    ).encode("utf-8")

    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "TextGrabber/2.0",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_parse_http_error(exc)) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Connection failed: {exc.reason}") from exc
    except TimeoutError as exc:
        raise RuntimeError("AI request timed out.") from exc

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("AI API returned invalid JSON.") from exc

    return {
        "answer": _extract_ai_content(payload),
        "model": str(payload.get("model") or model),
        "usage": payload.get("usage") if isinstance(payload.get("usage"), dict) else {},
    }


def test_ai_connection(settings: dict[str, Any], timeout: int = 15) -> tuple[bool, str]:
    """Verify AI Base URL, API Key, and Model with a tiny test prompt."""
    try:
        res = ask_ai(
            "Reply with the single word OK.",
            {**settings, "ai_system_prompt": "Reply with OK only."},
            timeout=timeout,
        )
        return True, f"Connected ({res['model']})"
    except Exception as exc:
        return False, str(exc)


def fetch_ai_models(base_url: str, api_key: str = "", timeout: int = 12) -> list[str]:
    """Fetch available model IDs from an OpenAI-compatible GET /models endpoint."""
    endpoint = normalize_models_url(base_url)
    headers = {
        "Accept": "application/json",
        "User-Agent": "TextGrabber/2.0",
    }
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    req = urllib.request.Request(endpoint, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_parse_http_error(exc)) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Connection failed: {exc.reason}") from exc

    payload = json.loads(raw)
    data = payload.get("data") if isinstance(payload, dict) else payload
    if not isinstance(data, list):
        return []
    ids = [str(item["id"]) for item in data if isinstance(item, dict) and item.get("id")]
    return sorted(dict.fromkeys(ids))


def extract_new_lines(seen_lines: set[str], new_text: str) -> tuple[list[str], set[str]]:
    """Return newly observed non-empty lines for live Grab Frame watching."""
    added: list[str] = []
    updated = set(seen_lines)
    for raw in new_text.replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if line and line not in updated:
            updated.add(line)
            added.append(line)
    return added, updated


def apply_preset(text: str, preset: dict[str, Any]) -> str:
    """Apply a named cleanup/extraction preset to text."""
    pattern = preset.get("extract_pattern", "").strip()
    if pattern:
        flags = 0
        flag_spec = preset.get("regex_flags", "")
        if "I" in flag_spec:
            flags |= re.IGNORECASE
        if "M" in flag_spec:
            flags |= re.MULTILINE
        matches = re.findall(pattern, text, flags=flags)
        return "\n".join(dict.fromkeys(m if isinstance(m, str) else " ".join(m) for m in matches))

    opts = CleanupOptions(
        trim_lines=bool(preset.get("trim_lines", True)),
        remove_blank_lines=bool(preset.get("remove_blank_lines", False)),
        unwrap_paragraphs=bool(preset.get("unwrap_paragraphs", False)),
        single_line=bool(preset.get("single_line", False)),
        remove_non_ascii=bool(preset.get("remove_non_ascii", False)),
    )
    return clean_text(text, opts)


class LocalStore:
    """Persists grab history, snippets, cleanup presets, and app/AI settings locally."""

    def __init__(self, path: str = STORE_PATH, max_history: int = 50) -> None:
        self.path = path
        self.max_history = max_history
        self.history: list[dict[str, str]] = []
        self.snippets: list[dict[str, str]] = []
        self.presets: list[dict[str, Any]] = [dict(p) for p in DEFAULT_PRESETS]
        self.settings: dict[str, Any] = dict(DEFAULT_SETTINGS)
        self.load()

    def load(self) -> None:
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.history = data.get("history", [])[: self.max_history]
            self.snippets = data.get("snippets", [])
            saved_presets = data.get("presets")
            if isinstance(saved_presets, list) and saved_presets:
                self.presets = saved_presets
            saved_settings = data.get("settings")
            if isinstance(saved_settings, dict):
                merged = dict(DEFAULT_SETTINGS)
                merged.update(saved_settings)
                self.settings = merged
        except (OSError, json.JSONDecodeError):
            self.history = []
            self.snippets = []
            self.settings = dict(DEFAULT_SETTINGS)

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "history": self.history[: self.max_history],
                    "snippets": self.snippets,
                    "presets": self.presets,
                    "settings": self.settings,
                },
                f,
                indent=2,
                ensure_ascii=False,
            )

    def update_settings(self, updates: dict[str, Any]) -> None:
        """Merge updated settings keys and save locally."""
        self.settings.update(updates)
        self.save()

    def add_history(self, text: str, source: str, mode: str) -> None:
        if not text.strip():
            return
        entry = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": source,
            "mode": mode,
            "text": text,
        }
        self.history.insert(0, entry)
        self.history = self.history[: self.max_history]
        self.save()

    def clear_history(self) -> None:
        self.history = []
        self.save()

    def add_snippet(self, title: str, text: str) -> None:
        if not text.strip():
            return
        self.snippets.insert(0, {"title": title.strip() or "Snippet", "text": text})
        self.save()

    def delete_snippet(self, index: int) -> None:
        if 0 <= index < len(self.snippets):
            self.snippets.pop(index)
            self.save()

    def add_preset(self, preset: dict[str, Any]) -> None:
        name = (preset.get("name") or "").strip()
        if not name:
            return
        self.presets = [p for p in self.presets if p.get("name") != name]
        self.presets.insert(0, preset)
        self.save()
