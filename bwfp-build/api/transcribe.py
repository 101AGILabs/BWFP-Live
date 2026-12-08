"""Vercel serverless function: POST /api/transcribe.

Takes a voice recording (raw audio bytes in the body) and returns the
words as text, so the voice lands in the question box.

  POST /api/transcribe   body: raw audio (audio/webm, audio/mp4, ...)
  Returns: {"status": "completed", "text": "..."}
           or {"status": "error", "error": "..."}

The Groq key comes from GROQ_API_KEY only. Transcription runs on
Groq Whisper (whisper-large-v3-turbo). Recordings are capped at 60
seconds on the page, and bodies over 4 MB are refused here.

Upload this file to bwfp-build/api/transcribe.py on GitHub.
"""

import json
import os
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler

GROQ_TRANSCRIBE_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
MODEL = "whisper-large-v3-turbo"
MAX_BYTES = 4 * 1024 * 1024
TIMEOUT_SECONDS = 55

EXT_BY_TYPE = {
    "audio/webm": "webm",
    "audio/mp4": "mp4",
    "audio/ogg": "ogg",
    "audio/wav": "wav",
    "audio/mpeg": "mp3",
    "audio/x-wav": "wav",
}


def _multipart(field_name, filename, content_type, data):
    boundary = "----bwfp-" + uuid.uuid4().hex
    parts = [
        b"--" + boundary.encode(),
        b'Content-Disposition: form-data; name="model"',
        b"",
        MODEL.encode(),
        b"--" + boundary.encode(),
        (
            'Content-Disposition: form-data; name="%s"; filename="%s"'
            % (field_name, filename)
        ).encode(),
        ("Content-Type: %s" % content_type).encode(),
        b"",
        data,
        b"--" + boundary.encode() + b"--",
        b"",
    ]
    return b"\r\n".join(parts), "multipart/form-data; boundary=" + boundary


def transcribe(audio_bytes, content_type):
    key = os.environ.get("GROQ_API_KEY")
    if not key:
        return 503, {
            "status": "error",
            "error": "GROQ_API_KEY is not set — transcription is not configured.",
        }
    ctype = (content_type or "audio/webm").split(";")[0].strip().lower()
    ext = EXT_BY_TYPE.get(ctype, "webm")
    body, mtype = _multipart("file", "voice." + ext, ctype, audio_bytes)
    req = urllib.request.Request(
        GROQ_TRANSCRIBE_URL,
        data=body,
        headers={"Authorization": "Bearer " + key, "Content-Type": mtype, "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        return 502, {"status": "error", "error": "Transcription failed: " + detail}
    except urllib.error.URLError as exc:
        return 502, {"status": "error", "error": "Transcription failed: " + str(exc)}
    text = (data.get("text") or "").strip()
    if not text:
        return 502, {
            "status": "error",
            "error": "No words came back from transcription.",
        }
    return 200, {"status": "completed", "text": text}


class handler(BaseHTTPRequestHandler):
    def _send(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send(
            405,
            {
                "status": "error",
                "error": "GET is closed on /api/transcribe — send POST with raw audio.",
            },
        )

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BYTES:
            self._send(
                413, {"status": "error", "error": "Recording is too large."}
            )
            return
        raw = self.rfile.read(length) if length else b""
        if not raw:
            self._send(
                400, {"status": "error", "error": "No audio was sent."}
            )
            return
        status, payload = transcribe(raw, self.headers.get("Content-Type"))
        self._send(status, payload)

    def log_message(self, *args):
        pass
