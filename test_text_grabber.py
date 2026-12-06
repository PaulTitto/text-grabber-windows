"""Automated tests for Text Grabber local OCR, cleanup, table parser, PDF, and storage."""

from __future__ import annotations

import http.server
import json
import os
import tempfile
import threading
import unittest

import fitz
from PIL import Image, ImageDraw, ImageFont

from text_grabber_core import (
    CleanupOptions,
    DEFAULT_PRESETS,
    LocalStore,
    PdfDocument,
    apply_preset,
    ask_ai,
    clean_text,
    deduplicate_lines,
    detect_question,
    detect_smart_actions,
    enhance_image_for_ocr,
    extract_new_lines,
    fetch_ai_models,
    find_replace,
    is_ai_configured,
    is_local_base_url,
    json_to_table,
    list_ocr_languages,
    normalize_chat_completions_url,
    normalize_models_url,
    ocr_to_table,
    parse_text_to_table,
    run_ocr,
    sort_lines,
    table_to_create_table_ddl,
    table_to_csv,
    table_to_json_records,
    table_to_markdown,
    table_to_pandas_code,
    table_to_polars_code,
    table_to_sql_cte,
    table_to_tsv,
    test_ai_connection,
    text_to_sql_in,
    transform_case,
)


def _make_text_image(lines: list[tuple[int, int, str]], size: tuple[int, int] = (700, 260)) -> Image.Image:
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("arial.ttf", 26)
    except OSError:
        font = ImageFont.load_default()
    for x, y, txt in lines:
        draw.text((x, y), txt, fill="black", font=font)
    return img


class TestTextGrabber(unittest.TestCase):
    def test_languages_available(self) -> None:
        langs = list_ocr_languages()
        self.assertGreater(len(langs), 0)
        self.assertTrue(any("tag" in l and "name" in l for l in langs))

    def test_local_ocr_on_image(self) -> None:
        img = _make_text_image([(30, 30, "Hello Text Grabber"), (30, 80, "Offline Local OCR")])
        res = run_ocr(img)
        text = res["text"]
        self.assertIn("Hello", text)
        self.assertIn("Offline", text)
        self.assertGreaterEqual(len(res["lines"]), 2)

    def test_table_reconstruction_from_ocr(self) -> None:
        img = _make_text_image(
            [
                (30, 30, "Item"),
                (280, 30, "Qty"),
                (480, 30, "Price"),
                (30, 90, "Apple"),
                (280, 90, "10"),
                (480, 90, "250"),
                (30, 150, "Banana"),
                (280, 150, "20"),
                (480, 150, "400"),
            ],
            size=(720, 240),
        )
        res = run_ocr(img)
        table = ocr_to_table(res)
        self.assertGreaterEqual(len(table), 3)
        self.assertGreaterEqual(len(table[0]), 3)
        tsv = table_to_tsv(table)
        csv_out = table_to_csv(table)
        self.assertIn("\t", tsv)
        self.assertIn(",", csv_out)

    def test_cleanup_and_transforms(self) -> None:
        raw = "  hello   world  \n\n  second line \nhello   world  "
        cleaned = clean_text(raw, CleanupOptions(trim_lines=True, remove_blank_lines=True))
        self.assertEqual(cleaned, "hello world\nsecond line\nhello world")

        dedup = deduplicate_lines(cleaned)
        self.assertEqual(dedup, "hello world\nsecond line")

        unwrapped = clean_text("line one\nline two\n\npara two", CleanupOptions(unwrap_paragraphs=True))
        self.assertEqual(unwrapped, "line one line two\n\npara two")

        single = clean_text("a\nb\nc", CleanupOptions(single_line=True))
        self.assertEqual(single, "a b c")

        self.assertEqual(sort_lines("beta\nalpha"), "alpha\nbeta")
        self.assertEqual(transform_case("hello world", "upper"), "HELLO WORLD")
        self.assertEqual(transform_case("HELLO WORLD", "title"), "Hello World")

        replaced, cnt = find_replace("foo 123 bar 456", r"\d+", "NUM", use_regex=True)
        self.assertEqual(cnt, 2)
        self.assertEqual(replaced, "foo NUM bar NUM")

    def test_pdf_render_and_ocr(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = os.path.join(tmp, "sample.pdf")
            doc = fitz.open()
            page = doc.new_page()
            page.insert_text((72, 100), "Local PDF OCR Test", fontsize=24)
            doc.save(pdf_path)
            doc.close()

            pdf = PdfDocument(pdf_path)
            try:
                self.assertEqual(pdf.page_count, 1)
                img = pdf.render_page(0, dpi=150)
                res = run_ocr(img)
                self.assertIn("PDF", res["text"])
            finally:
                pdf.close()

    def test_local_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store_path = os.path.join(tmp, "store.json")
            s1 = LocalStore(path=store_path)
            s1.add_history("Grabbed text", "Screenshot", "Standard")
            s1.add_snippet("Greeting", "Hello!")

            s2 = LocalStore(path=store_path)
            self.assertEqual(len(s2.history), 1)
            self.assertEqual(s2.history[0]["text"], "Grabbed text")
            self.assertEqual(len(s2.snippets), 1)
            self.assertEqual(s2.snippets[0]["title"], "Greeting")

    def test_app_module_imports(self) -> None:
        import text_grabber_app
        import win_tray

        self.assertTrue(hasattr(text_grabber_app, "TextGrabberApp"))
        self.assertTrue(hasattr(text_grabber_app, "WordSelectOverlay"))
        self.assertTrue(hasattr(text_grabber_app, "SettingsDialog"))
        self.assertTrue(hasattr(text_grabber_app, "THEMES"))
        self.assertTrue(hasattr(win_tray, "WinTrayIcon"))

    def test_smart_actions_and_presets(self) -> None:
        sample = "Contact support@example.com or visit https://example.com/docs and call +62 812-3456-7890"
        detected = detect_smart_actions(sample)
        self.assertEqual(detected["urls"], ["https://example.com/docs"])
        self.assertEqual(detected["emails"], ["support@example.com"])
        self.assertEqual(len(detected["phones"]), 1)

        json_detected = detect_smart_actions('{"name":"TextGrabber","offline":true}')
        self.assertIsNotNone(json_detected["formatted_json"])
        self.assertIn("\n", json_detected["formatted_json"])

        email_preset = next(p for p in DEFAULT_PRESETS if p["name"] == "Extract Emails")
        self.assertEqual(apply_preset(sample, email_preset), "support@example.com")

    def test_extract_new_lines_for_live_watch(self) -> None:
        seen: set[str] = set()
        added1, seen = extract_new_lines(seen, "Line A\nLine B\n")
        self.assertEqual(added1, ["Line A", "Line B"])
        added2, seen = extract_new_lines(seen, "Line B\nLine C\n")
        self.assertEqual(added2, ["Line C"])

    def test_data_engineer_tools_and_presets(self) -> None:
        table = [["User ID", "Name", "Amount"], ["101", "Alice", "250.5"], ["102", "Bob", "NULL"]]
        sql = table_to_sql_cte(table)
        self.assertIn("WITH grabbed_data AS", sql)
        self.assertIn("101 AS user_id", sql)
        self.assertIn("'Alice' AS name", sql)

        js = table_to_json_records(table)
        self.assertIn('"User ID": "101"', js)

        md = table_to_markdown(table)
        self.assertIn("| User ID | Name | Amount |", md)

        self.assertEqual(text_to_sql_in("101\n102, 101\n103"), "(101, 102, 103)")
        self.assertEqual(text_to_sql_in("ord-1\nord-2"), "('ord-1', 'ord-2')")

        psql_out = "+----+-------+\n| id | state |\n+----+-------+\n| 1  | ok    |\n+----+-------+"
        self.assertEqual(parse_text_to_table(psql_out), [["id", "state"], ["1", "ok"]])

        logs = "2026-11-26T09:00:00Z INFO ok\n2026-11-26T09:00:05Z ERROR failed 10.0.0.1 id=550e8400-e29b-41d4-a716-446655440000"
        uuid_p = next(p for p in DEFAULT_PRESETS if p["name"] == "Extract UUIDs")
        ip_p = next(p for p in DEFAULT_PRESETS if p["name"] == "Extract IPv4")
        err_p = next(p for p in DEFAULT_PRESETS if p["name"] == "Filter Error Lines")
        self.assertEqual(apply_preset(logs, uuid_p), "550e8400-e29b-41d4-a716-446655440000")
        self.assertEqual(apply_preset(logs, ip_p), "10.0.0.1")
        self.assertIn("ERROR failed", apply_preset(logs, err_p))

    def test_ddl_dataframe_json_table_and_enhancer(self) -> None:
        table = [
            ["id", "score", "active", "created_at"],
            ["1", "98.5", "true", "2026-11-26"],
            ["2", "87.0", "false", "2026-11-25"],
        ]
        ddl = table_to_create_table_ddl(table)
        self.assertIn("id BIGINT", ddl)
        self.assertIn("score DOUBLE PRECISION", ddl)
        self.assertIn("active BOOLEAN", ddl)
        self.assertIn("created_at DATE", ddl)

        pd_code = table_to_pandas_code(table)
        self.assertIn("pd.DataFrame", pd_code)
        self.assertIn("'id': 1", pd_code)

        pl_code = table_to_polars_code(table)
        self.assertIn("pl.DataFrame", pl_code)
        self.assertIn("'score': [98.5, 87.0]", pl_code)

        ndjson = '{"id": 1, "name": "a"}\n{"id": 2, "name": "b", "tag": "x"}'
        parsed = json_to_table(ndjson)
        self.assertEqual(parsed[0], ["id", "name", "tag"])
        self.assertEqual(parsed[1], ["1", "a", ""])
        self.assertEqual(parsed[2], ["2", "b", "x"])

        dark_img = _make_text_image([(20, 20, "Dark")], size=(200, 80))
        enhanced = enhance_image_for_ocr(dark_img, invert=True, high_contrast=True)
        self.assertEqual(enhanced.size, (200, 80))

    def test_question_detection(self) -> None:
        mcq = (
            "Which SQL clause filters aggregated groups?\n"
            "A. WHERE\n"
            "B. HAVING\n"
            "C. ORDER BY\n"
            "D. LIMIT"
        )
        res_mcq = detect_question(mcq)
        self.assertTrue(res_mcq["is_question"])
        self.assertTrue(res_mcq["has_choices"])
        self.assertEqual(len(res_mcq["choices"]), 4)
        self.assertEqual(res_mcq["confidence"], "high")

        indo_q = "Apakah perbedaan antara INNER JOIN dan LEFT JOIN pada SQL?"
        res_indo = detect_question(indo_q)
        self.assertTrue(res_indo["is_question"])
        self.assertFalse(res_indo["has_choices"])

        # URL with query params should NOT be misclassified as a question
        url_only = "https://api.example.com/v1/items?page=2&limit=50"
        self.assertFalse(detect_question(url_only)["is_question"])

        # Plain log line should NOT be misclassified as a question
        log_line = "2026-12-05T07:00:00Z INFO Pipeline finished successfully in 4.2s"
        self.assertFalse(detect_question(log_line)["is_question"])

    def test_ai_url_normalization_and_settings_store(self) -> None:
        self.assertEqual(
            normalize_chat_completions_url("https://api.openai.com/v1"),
            "https://api.openai.com/v1/chat/completions",
        )
        self.assertEqual(
            normalize_chat_completions_url("https://api.openai.com/v1/"),
            "https://api.openai.com/v1/chat/completions",
        )
        self.assertEqual(
            normalize_chat_completions_url("https://api.openai.com/v1/chat/completions"),
            "https://api.openai.com/v1/chat/completions",
        )
        self.assertEqual(
            normalize_models_url("http://localhost:11434/v1/chat/completions"),
            "http://localhost:11434/v1/models",
        )
        self.assertTrue(is_local_base_url("http://localhost:11434/v1"))
        self.assertFalse(is_local_base_url("https://api.openai.com/v1"))

        self.assertFalse(is_ai_configured({"ai_enabled": True, "ai_base_url": "https://api.openai.com/v1", "ai_model": "gpt-4o-mini", "ai_api_key": ""}))
        self.assertTrue(is_ai_configured({"ai_enabled": True, "ai_base_url": "http://localhost:11434/v1", "ai_model": "llama3.2", "ai_api_key": ""}))
        self.assertTrue(is_ai_configured({"ai_enabled": True, "ai_base_url": "https://api.openai.com/v1", "ai_model": "gpt-4o-mini", "ai_api_key": "sk-test"}))

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "store.json")
            s1 = LocalStore(path=path)
            s1.update_settings({"ai_enabled": True, "ai_base_url": "https://custom.api/v1", "ai_api_key": "sk-123", "theme": "dark"})

            s2 = LocalStore(path=path)
            self.assertTrue(s2.settings["ai_enabled"])
            self.assertEqual(s2.settings["ai_base_url"], "https://custom.api/v1")
            self.assertEqual(s2.settings["ai_api_key"], "sk-123")
            self.assertEqual(s2.settings["theme"], "dark")

    def test_ai_client_against_mock_openai_server(self) -> None:
        captured: dict[str, object] = {}

        class MockAIHandler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                if self.path == "/v1/models":
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"data": [{"id": "model-b"}, {"id": "model-a"}]}).encode("utf-8"))
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                captured["auth"] = self.headers.get("Authorization")
                captured["body"] = json.loads(raw)
                if self.headers.get("Authorization") != "Bearer sk-valid":
                    self.send_response(401)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"error": {"message": "Bad key"}}).encode("utf-8"))
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                reply = {
                    "model": "model-a",
                    "choices": [{"message": {"content": "**B. HAVING** filters grouped rows after GROUP BY."}}],
                    "usage": {"total_tokens": 24},
                }
                self.wfile.write(json.dumps(reply).encode("utf-8"))

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockAIHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{port}/v1"
            models = fetch_ai_models(base_url, "sk-valid")
            self.assertEqual(models, ["model-a", "model-b"])

            cfg = {
                "ai_enabled": True,
                "ai_base_url": base_url,
                "ai_api_key": "sk-valid",
                "ai_model": "model-a",
                "ai_temperature": 0.1,
            }
            res = ask_ai("Which SQL clause filters groups?\nA. WHERE\nB. HAVING", cfg)
            self.assertIn("HAVING", res["answer"])
            self.assertEqual(res["model"], "model-a")
            self.assertEqual(captured["auth"], "Bearer sk-valid")

            ok, msg = test_ai_connection(cfg)
            self.assertTrue(ok)
            self.assertIn("Connected", msg)

            bad_ok, bad_msg = test_ai_connection({**cfg, "ai_api_key": "sk-wrong"})
            self.assertFalse(bad_ok)
            self.assertIn("401", bad_msg)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
