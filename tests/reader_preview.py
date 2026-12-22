"""Loopback-only browser fixture; never imports the bot or Supabase."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit


class Preview(BaseHTTPRequestHandler):
    def do_GET(self):
        url = urlsplit(self.path)
        if url.path == "/reader":
            data = (Path(__file__).resolve().parents[1] / "app/reader.html").read_bytes()
            kind = "text/html"
        elif url.path == "/api/reader/channels":
            data = [{"id": "-1001", "name": "ערוץ דמה א"},
                    {"id": "-1002", "name": "ערוץ דמה ב"}]
            kind = "application/json"
        elif url.path == "/api/reader/messages":
            channel = parse_qs(url.query).get("channel", [""])[0]
            pairs = {"-1001": ("افتتحت المكتبة صباح اليوم", "הספרייה נפתחה הבוקר"),
                     "-1002": ("وصل القطار إلى المحطة", "הרכבת הגיעה לתחנה")}
            data = {"messages": [], "before": None}
            selected = pairs if channel == "all" else (
                {"-1002": pairs["-1002"]} if channel == "important" else
                {channel: pairs[channel]} if channel in pairs else {}
            )
            for source, (original, translated) in reversed(list(selected.items())):
                data["messages"].append(dict(original_text=original,
                    source_chat_id=source,
                    matched_keywords=["רכבת"] if source == "-1002" else [],
                    translated_text=translated,
                    sent_at="2026-01-01T09:00:00Z" if source == "-1002" else "2026-01-01T08:00:00Z",
                    translation_status="translated"))
            kind = "application/json"
        else:
            self.send_error(404)
            return
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 8765), Preview).serve_forever()
