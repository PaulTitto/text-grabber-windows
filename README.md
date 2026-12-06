# Text Grabber

A minimalist, powerful Windows desktop application for extracting text from images, videos, PDFs, and non-selectable UI elements — using the built-in local Windows OCR engine (`Windows.Media.Ocr.OcrEngine`) with an **optional user-configured AI Assistant** for answering grabbed questions.

- **Local & offline OCR by default** — zero cloud dependency required for OCR
- **Optional AI Q&A Assistant** — configure your own OpenAI-compatible **Base API URL**, **API Key**, and **Model** in Settings (`⚙`) to automatically answer grabbed questions (including multiple-choice options) or ask follow-up prompts
- **Minimalist Light & Dark UI** — slim single-row command bar, collapsible preview & AI panes, and Windows 11 DWM titlebar sync
- **Privacy-first** — screenshots/images are never saved permanently; API keys and history stay strictly local in `data/store.json` (git-ignored)

---

## Key Features

### 1. Capture Modes
- **Grab Screen (`Ctrl + Alt + G`, `Ctrl + Shift + G`, `Ctrl + N`, or `Ctrl + G`)**: Drag-to-select screen capture overlay. When triggered via hotkey while minimized to tray, stays hidden and copies straight to clipboard with a toast notification.
- **Grab Frame (`Ctrl + Alt + F` or `Ctrl + Shift + F`)**: Floating always-on-top frame with manual **Grab** and **Live Watch (`○ Watch 1.5s`)** auto-append mode.
- **Open File**: Supports images (`.png`, `.jpg`, `.jpeg`, `.bmp`, `.webp`, `.tiff`, `.tif`, `.gif`) and `.pdf` documents (with page navigation and **OCR All**).
- **Paste (`Ctrl + V`)**: Run OCR directly on a clipboard image.
- **Preview Region Selection (`Ctrl + P`)**: Toggle the collapsible Source Preview pane to drag-OCR sub-regions or apply **Invert** / **High Contrast** enhancement.

### 2. Optional AI Assistant & Question Detection (`✦ AI`)
- **Automatic Question Detection**: Detects questions (English & Indonesian) and multiple-choice options (`A/B/C/D`), surfacing a 1-click **`✦ Answer Question`** smart action or automatically answering when enabled.
- **Docked AI Panel**: Clean formatted Markdown output, quick action buttons (**Answer**, **Explain**, **Summarize**, **Translate**), **`Copy Answer`**, **`← Editor`**, **`+ Append`**, and a **Follow-up** prompt input.
- **Bring Your Own API (`⚙ Settings` / `Ctrl + ,`)**:
  - Works with any OpenAI-compatible `/chat/completions` endpoint.
  - Built-in provider presets: **OpenAI**, **Gemini (OpenAI-compat)**, **Groq**, **OpenRouter**, **DeepSeek**, **Ollama (Local)**, and **Custom**.
  - Set custom **Base API URL**, **API Key** (masked with Show/Hide), **Model** (with **`↻ Fetch`** model discovery), **Temperature**, and **System Prompt**.
  - Built-in **`⚡ Test Connection`** verifier.
  - When disabled or unconfigured, Text Grabber makes zero network requests.

### 3. Output Modes
- **Text (`Standard`)**: Clean multi-line extraction.
- **1-Line**: Joins extracted text into a single clean line.
- **Table**: Reconstructs OCR word bounding boxes into an editable spreadsheet grid.
- **Words**: Interactive word-select overlay — click or drag specific words, or double-click a word to copy immediately.

### 4. Editor, Smart Quick-Actions & Cleanup Tools
- **Smart Action Strip**: Auto-detects questions, URLs, emails, phone numbers, and JSON (`✦ Answer`, `↗ Open URL`, `✉ Copy Email`, `☎ Copy Phone`, `{ } Format JSON`).
- **Collapsible Tools Drawer (`Tools ▾`)**: Built-in & custom presets (*Clean PDF Paragraph*, *Single Clean Line*, *Extract Emails/URLs/Numbers/UUIDs/IPv4/Timestamps*, *Filter Error Lines*), cleanup checkboxes, quick transforms (`1-Line`, `Unwrap`, `Dedup`, `Sort`, `UPPER`, `lower`), and Regex Find & Replace.

### 5. Table Editor & Data Engineer Exports
- Inline double-click cell editing, `+ Row`, `+ Col`, `Del Row`, **Copy TSV**, and **Export CSV**.
- One-click Data Engineer exports: **SQL CTE**, **`CREATE TABLE` DDL** (with inferred types), **Pandas**, **Polars**, **JSON Records**, and **Markdown Table**.
- Editor quick tools: **`SQL IN`** (deduplicated SQL `IN (...)` list) and **`→ Table`** (auto-parses JSON/NDJSON/delimited/terminal tables).

### 6. History, Snippets & System Tray
- Filterable **History & Snippets** tab persisted locally in `data/store.json`.
- Closing the window minimizes to the Windows System Tray. Enable **Silent Mode** (`◔ Silent`) for background grab-to-clipboard + toast workflow.

---

## Keyboard Shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl + Alt + T` | Launch Text Grabber from anywhere (after running `Install.bat`) |
| `Ctrl + Alt + G` | Global Grab Screen (works from any app / tray) |
| `Ctrl + Alt + F` | Global Grab Frame |
| `Ctrl + N` / `Ctrl + G` | Grab Screen (when app focused) |
| `Ctrl + Shift + A` | Ask AI on current editor text |
| `Ctrl + P` | Toggle Source Preview pane |
| `Ctrl + V` | Paste clipboard image & OCR |
| `Ctrl + ,` | Open Settings |

---

## Project Structure

| File | Description |
| --- | --- |
| `ocr_engine.cs` / `ocr_engine.exe` | Native C# helper calling local `Windows.Media.Ocr.OcrEngine` and outputting JSON with text and word coordinates. |
| `text_grabber_core.py` | Core module: local OCR, cleanup, presets, smart action & question detection, OpenAI-compatible AI client, table reconstruction/exports, PDF rendering (`fitz`), and local storage (`LocalStore`). |
| `text_grabber_app.py` | Minimalist Light/Dark Windows desktop UI (Tkinter, DPI-aware, docked AI panel, Settings modal, interactive word selector, Live Watch). |
| `win_tray.py` | Native Windows System Tray icon and toast notifications via pure Win32 `ctypes`. |
| `TextGrabber.bat` / `GrabScreen.bat` | Windowless launchers (`pythonw.exe`). |
| `Install_Shortcut.ps1` / `Install.bat` | Desktop & Start Menu shortcut installer (`Ctrl + Alt + T`). |
| `build_exe.bat` | PyInstaller script to bundle a standalone `dist\TextGrabber.exe`. |
| `test_text_grabber.py` | Automated test suite (`unittest`). |

---

## Running Tests

```powershell
python -m unittest test_text_grabber.py -v
```
