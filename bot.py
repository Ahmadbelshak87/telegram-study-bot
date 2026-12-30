import os
import re
import json
import time
import shutil
import hashlib
import tempfile
import threading
import subprocess
import urllib.request
from datetime import datetime
from urllib.parse import urlparse
from collections import OrderedDict
from http.server import HTTPServer, BaseHTTPRequestHandler
import requests
import telebot
from telebot import types as tg_types
import gdown
from google import genai
from google.genai import types
from fpdf import FPDF
import arabic_reshaper
from bidi.algorithm import get_display

import config_manager as cfg
import admin_bot

BOT_TOKEN = os.environ["BOT_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]

bot = telebot.TeleBot(BOT_TOKEN, threaded=True, num_threads=8)
client = genai.Client(api_key=GEMINI_API_KEY)

# Per-topic state stores keyed by (chat_id, thread_id)
session_queues = {}
active_task = {}
status_message_ids = {}
processing_topics = set()
ask_mode_topics = set()
topic_run_id = {}
bot_message_history = {}
user_message_history = {}
last_generated_notes = {}

# Bounded deterministic cache
PROMPT_VERSION = "v16_chunked_transcription"
MAX_CACHE_ENTRIES = 20
result_cache = OrderedDict()

END_MARKER = "[[END_OF_LECTURE]]"

URL_PATTERN = re.compile(r"https?://[^\s]+")
FARYAN_PLAY_PATTERN = re.compile(
    r"https?://(?:www\.)?faryan\.cloud/play/([a-zA-Z0-9\-_]+)"
)
DIRECT_MEDIA_EXTS = (".mp4", ".mp3", ".ogg", ".wav", ".m4a", ".webm", ".pdf")
VIDEO_EXTS = (".mp4", ".webm", ".mkv", ".mov", ".avi")
NUMBERED_HEADING_PATTERN = re.compile(r"^[0-9\u06f0-\u06f9]+[\.\-\)]\s+")
LTR_MATH_RUN_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])[\(\[]?[A-Za-z0-9\u221a\u03b8\u03b1\u03b2\u03c0\u221e\u00b1\u00b2\u00b3]"
    r"[A-Za-z0-9\s\+\-\*/=<>≤≥≠≈×÷→,\.\^\(\)\[\]\u00b2\u00b3\u221a\u03b8\u03b1\u03b2\u03c0\u221e\u00b1\|]*"
    r"[\+\-\*/=<>≤≥≠≈×÷→\^\(\)\[\]\u00b2\u00b3\u221a]"
    r"[A-Za-z0-9\s\+\-\*/=<>≤≥≠≈×÷→,\.\^\(\)\[\]\u00b2\u00b3\u221a\u03b8\u03b1\u03b2\u03c0\u221e\u00b1\|]*"
)
BIDI_CONTROL_STRIP = re.compile(r"[\u202a-\u202e\u2066-\u2069]")
FILENAME_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\n\r\t]+')

FONT_DIR = tempfile.gettempdir()
FONT_REGULAR_PATH = os.path.join(FONT_DIR, "Vazirmatn-Regular.ttf")
FONT_BOLD_PATH = os.path.join(FONT_DIR, "Vazirmatn-Bold.ttf")
FONT_DEJAVU_PATH = os.path.join(FONT_DIR, "DejaVuSans.ttf")

SYSTEM_DEJAVU_PATHS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
)

FONT_URLS = {
    FONT_REGULAR_PATH: [
        "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Regular.ttf",
        "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/fonts/ttf/Vazirmatn-Regular.ttf",
    ],
    FONT_BOLD_PATH: [
        "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Bold.ttf",
        "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/fonts/ttf/Vazirmatn-Bold.ttf",
    ],
    FONT_DEJAVU_PATH: [
        "https://cdn.jsdelivr.net/npm/dejavu-fonts-ttf@2.37.3/ttf/DejaVuSans.ttf",
        "https://github.com/dejavu-fonts/dejavu-fonts/raw/master/ttf/DejaVuSans.ttf",
    ],
}

# Exact Persian bracket tags encoded via Unicode escapes
TAG_EMPHASIS = "[\u062a\u0623\u06a9\u06cc\u062f \u0627\u0633\u062a\u0627\u062f]"
TAG_IMPORTANT = "[\u0646\u06a9\u062a\u0647 \u0645\u0647\u0645]"
TAG_EXTRA = "[\u0646\u06a9\u062a\u0647 \u062a\u06a9\u0645\u06cc\u0644\u06cc]"
TAG_UNCLEAR = "[\u0646\u0627\u0645\u0641\u0647\u0648\u0645]"
TAG_BOARD = "[\u062a\u062e\u062a\u0647]"

CONFIG_CANDIDATES = [
    {"temperature": 0.0, "seed": 42, "max_output_tokens": 65536},
    {"temperature": 0.0, "max_output_tokens": 65536},
    {"temperature": 0.0, "max_output_tokens": 16384},
    {"temperature": 0.0, "max_output_tokens": 8192},
    {"temperature": 0.0},
]

MATH_AND_SYMBOL_RULES = (
    "CRITICAL MATH & ALGEBRAIC NOTATION RULES:\n"
    "- NEVER spell out mathematical expressions, algebraic terms, variables, equations, "
    "inequalities, coordinates, powers, fractions, or operators in Persian words.\n"
    "- ALWAYS convert every spoken mathematical or algebraic phrase into clean symbolic "
    "mathematical notation using Latin letters, Western digits, and Unicode math symbols.\n"
    "- Examples of required conversions:\n"
    "  * spoken '2 x minus 3 y equals 5' -> 2x - 3y = 5\n"
    "  * spoken 'y equals x' -> y = x\n"
    "  * spoken 'y equals minus x' -> y = -x\n"
    "  * spoken 'x squared plus y squared equals r squared' -> x\u00b2 + y\u00b2 = r\u00b2\n"
    "  * spoken 'square root of x squared plus y squared' -> \u221a(x\u00b2 + y\u00b2)\n"
    "  * spoken 'y divided by x' -> y / x\n"
    "  * spoken 'x greater than 0 and y less than 0' -> x > 0, y < 0\n"
    "  * spoken 'R two' -> R\u00b2\n"
    "  * spoken 'point x and y' -> (x, y)\n"
    "  * spoken 'f of x' -> f(x)\n"
    "- NEVER use LaTeX dollar delimiters ($ or $$) and NEVER use LaTeX commands "
    "(such as \\theta, \\frac, \\sqrt, \\cos, \\sin). Use clean Unicode symbols directly: "
    "\u03b8, \u03b1, \u03b2, \u03c0, \u221a(...), x\u00b2, x\u00b3, \u2264, \u2265, \u2260, \u2248, \u00b1, \u00d7, \u00f7, \u2192, \u221e.\n"
)

TAGGING_RULES = (
    "MANDATORY BRACKET TAGS & BOARD SEPARATION:\n"
    f"- Whenever the instructor emphasizes an exam point, warns students to pay attention, "
    f"or repeats a key exam concept, place {TAG_EMPHASIS} immediately next to that sentence.\n"
    f"- Whenever a crucial rule, theorem, formula, or key takeaway appears, mark it with {TAG_IMPORTANT}.\n"
    f"- When written notes/PDF are also provided, label any extra spoken point missing from "
    f"the written notes with {TAG_EXTRA}.\n"
    f"- If a spoken word is genuinely unintelligible, do not guess—mark it as {TAG_UNCLEAR}.\n"
    f"- BOARD / SCREEN WRITING (CRITICAL FOR VIDEO & IMAGES): Whenever a video or slide/board "
    f"image shows the instructor writing formulas, equations, steps, or text on the board/screen, "
    f"ALWAYS separate it cleanly from the spoken explanation into its own block:\n"
    f"  1) Leave a blank line before it.\n"
    f"  2) Start the block on a new line with {TAG_BOARD} followed by the exact written text/formulas "
    f"(using clean Unicode math notation).\n"
    f"  3) Leave a blank line after the board block, then continue the instructor's spoken explanation.\n"
)


def _serialize_key(key):
    chat_id, thread_id = key
    return f"{chat_id}:{thread_id if thread_id is not None else 0}"


def _deserialize_key(raw_key):
    chat_s, thread_s = raw_key.split(":", 1)
    tid = int(thread_s)
    return (int(chat_s), tid if tid != 0 else None)


def restore_runtime_state():
    data = cfg.load_runtime_state()
    if not data:
        return
    try:
        for rk, q in (data.get("queues") or {}).items():
            if isinstance(q, list) and q:
                session_queues[_deserialize_key(rk)] = q
        for rk, ids in (data.get("bot_history") or {}).items():
            if isinstance(ids, list) and ids:
                bot_message_history[_deserialize_key(rk)] = set(int(x) for x in ids[-150:])
        for rk, ids in (data.get("user_history") or {}).items():
            if isinstance(ids, list) and ids:
                user_message_history[_deserialize_key(rk)] = set(int(x) for x in ids[-150:])
        for rk, note in (data.get("last_notes") or {}).items():
            if isinstance(note, str) and note:
                last_generated_notes[_deserialize_key(rk)] = note
        print(f"[State] Restored {len(session_queues)} topic queues from Gist.")
    except Exception as exc:
        cfg.record_error("restore_runtime_state", exc)


def persist_runtime_state():
    note_items = list(last_generated_notes.items())[-10:]
    snapshot = {
        "queues": {_serialize_key(k): v for k, v in session_queues.items() if v},
        "bot_history": {
            _serialize_key(k): sorted(list(v))[-150:]
            for k, v in bot_message_history.items()
            if v
        },
        "user_history": {
            _serialize_key(k): sorted(list(v))[-150:]
            for k, v in user_message_history.items()
            if v
        },
        "last_notes": {_serialize_key(k): v[:30000] for k, v in note_items if v},
    }
    cfg.schedule_save_runtime_state(snapshot)


def get_runtime_stats():
    total_queued = sum(len(v) for v in session_queues.values())
    return {
        "پردازش‌های فعال هم‌زمان": len(processing_topics),
        "تاپیک‌های دارای صف": f"{len(session_queues)} ({total_queued} فایل/لینک)",
        "حافظه کش پرشده": f"{len(result_cache)} / {MAX_CACHE_ENTRIES}",
        "جزوه‌های آماده پرسش‌وپاسخ": len(last_generated_notes),
    }


def get_task_info(task_key):
    if task_key == "build":
        prompt = (
            cfg.get_prompt("build")
            + "\n"
            + TAGGING_RULES
            + MATH_AND_SYMBOL_RULES
            + f"COMPLETION MARKER: ONLY after you have covered the entire lecture up to the "
            f"very last second of the audio/video/materials, put {END_MARKER} on a separate final line.\n"
        )
        return {
            "prompt": prompt,
            "task_label": cfg.get_btn_label("build"),
            "pdf_prefix": "Session_Note",
            "use_continuation": True,
        }
    if task_key == "summary":
        prompt = cfg.get_prompt("summary") + "\n" + TAGGING_RULES + MATH_AND_SYMBOL_RULES
        return {
            "prompt": prompt,
            "task_label": cfg.get_btn_label("summary"),
            "pdf_prefix": "Exam_Summary",
            "use_continuation": False,
        }
    if task_key == "quiz":
        prompt = cfg.get_prompt("quiz") + "\n" + MATH_AND_SYMBOL_RULES
        return {
            "prompt": prompt,
            "task_label": cfg.get_btn_label("quiz"),
            "pdf_prefix": "Practice_Quiz",
            "use_continuation": False,
        }

    custom_cb = cfg.get_custom_button_by_id(task_key)
    if custom_cb and custom_cb.get("type") == "ai":
        prompt = (
            custom_cb["content"]
            + "\n\nRespond clearly in standard Persian (Farsi) unless the instruction specifies otherwise.\n"
            + TAGGING_RULES
            + MATH_AND_SYMBOL_RULES
        )
        return {
            "prompt": prompt,
            "task_label": custom_cb["label"],
            "pdf_prefix": custom_cb["id"],
            "use_continuation": False,
        }

    return get_task_info("build")


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running.")

    def log_message(self, format, *args):
        return


def run_health_server():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    server.serve_forever()


def get_model_chain():
    cfg_models = cfg.get_models()
    if cfg_models:
        return cfg_models
    raw = os.environ.get("GEMINI_MODELS", "").strip()
    if raw:
        models = [m.strip() for m in raw.split(",") if m.strip()]
        if models:
            return models
    return list(cfg.DEFAULT_MODELS)


def cancel_active_job(key):
    topic_run_id[key] = topic_run_id.get(key, 0) + 1
    processing_topics.discard(key)


def is_job_cancelled(key, run_id):
    return topic_run_id.get(key) != run_id


def check_access(message):
    uid = message.from_user.id if message.from_user else None
    return cfg.is_chat_allowed(message.chat.id, uid)


def classify_and_normalize_url(raw_url):
    clean_url = raw_url.rstrip(".,;:!?)\"'")
    parsed = urlparse(clean_url)
    host = (parsed.netloc or "").lower()
    path_lower = (parsed.path or "").lower()

    if "drive.google.com" in host or "docs.google.com" in host:
        return {
            "type": "gdrive",
            "url": clean_url,
            "label": "Google Drive link",
        }

    match = FARYAN_PLAY_PATTERN.match(clean_url)
    if match:
        meeting_id = match.group(1)
        return {
            "type": "faryan",
            "meeting_id": meeting_id,
            "url": f"https://faryan.cloud/presentation/{meeting_id}/video/webcams.mp4",
            "deskshare_url": f"https://faryan.cloud/presentation/{meeting_id}/deskshare/deskshare.mp4",
            "ext": ".mp4",
            "label": f"Faryan Class ({meeting_id[:10]}...)",
        }

    if any(path_lower.endswith(ext) for ext in DIRECT_MEDIA_EXTS):
        ext = os.path.splitext(path_lower)[1] or ".mp4"
        return {
            "type": "direct_url",
            "url": clean_url,
            "ext": ext,
            "label": "Direct Media Link",
        }

    return None


def download_direct_stream_to_temp(url, ext, key=None, run_id=None, min_bytes=5000):
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        ),
        "Referer": "https://faryan.cloud/",
    }
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext)
    tmp_path = tmp.name
    tmp.close()

    try:
        with requests.get(url, headers=headers, stream=True, timeout=(15, 180)) as resp:
            resp.raise_for_status()
            content_type = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in content_type:
                raise ValueError("Server returned an HTML login/error page instead of media.")

            total_bytes = 0
            with open(tmp_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=131072):
                    if key is not None and run_id is not None and is_job_cancelled(key, run_id):
                        raise InterruptedError("Cancelled by user.")
                    if chunk:
                        f.write(chunk)
                        total_bytes += len(chunk)

        if total_bytes < min_bytes:
            raise ValueError("Downloaded file is empty or too small.")

        return tmp_path
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def maybe_extract_audio_only(file_path, local_paths):
    if cfg.get_setting("video_mode", "full") != "audio_only":
        return file_path
    ext = os.path.splitext(file_path)[1].lower()
    if ext not in VIDEO_EXTS:
        return file_path
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return file_path

    audio_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
    audio_path = audio_tmp.name
    audio_tmp.close()
    try:
        res = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-i",
                file_path,
                "-vn",
                "-ac",
                "1",
                "-b:a",
                "64k",
                audio_path,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=120,
        )
        if res.returncode == 0 and os.path.exists(audio_path) and os.path.getsize(audio_path) > 3000:
            local_paths.append(audio_path)
            return audio_path
    except Exception:
        pass

    if os.path.exists(audio_path):
        os.remove(audio_path)
    return file_path


AUDIO_EXTS = (".mp3", ".ogg", ".oga", ".opus", ".wav", ".m4a", ".aac", ".flac")
TRANSCRIBE_CHUNK_SECONDS = 360
TRANSCRIBE_OVERLAP_SECONDS = 4

TRANSCRIBE_PROMPT_TEMPLATE = (
    "You are a precise verbatim transcriber of university lectures.\n"
    "This audio file is segment {idx} of {total} of a longer lecture recording "
    "(from {start} to {end} of the lecture).\n"
    "Transcribe ALL speech in this segment exactly as spoken, in the language that is "
    "spoken (keep English technical terms, names, numbers, and formulas in their "
    "original form).\n"
    "Follow these rules strictly:\n"
    "1. Write ONLY the plain transcript text. Do not add headings, notes, summaries, "
    "translations, or explanations. Do not use markdown or bullet points.\n"
    "2. Do NOT summarize, shorten, skip, or paraphrase. Every spoken content word must "
    "appear in your output.\n"
    "3. Do NOT repeat any sentence, phrase, or paragraph. Never loop. After the last "
    "spoken word of this segment, stop immediately.\n"
    "4. If a word is genuinely unclear, write [\u0646\u0627\u0645\u0641\u0647\u0648\u0645] instead of guessing or skipping it.\n"
    "5. Keep the instructor's order. Put a blank line between paragraphs when the topic "
    "changes.\n"
    "6. Ignore any silence, music, or noise at the start and end of the segment.\n"
)


def is_audio_file(file_path):
    return os.path.splitext(file_path)[1].lower() in AUDIO_EXTS


def _fmt_timestamp(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def get_media_duration(file_path):
    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin:
        try:
            res = subprocess.run(
                [
                    ffprobe_bin,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    file_path,
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            val = (res.stdout or "").strip()
            if val:
                return float(val)
        except Exception:
            pass
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        try:
            res = subprocess.run(
                [ffmpeg_bin, "-hide_banner", "-i", file_path],
                capture_output=True,
                text=True,
                timeout=60,
            )
            m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr or "")
            if m:
                return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        except Exception:
            pass
    return 0.0


def split_audio_into_chunks(
    file_path,
    tmp_dir,
    segment_seconds=TRANSCRIBE_CHUNK_SECONDS,
    overlap_seconds=TRANSCRIBE_OVERLAP_SECONDS,
):
    """Split a long audio file into overlapping short MP3 chunks.
    Returns a list of (chunk_path, start_sec, end_sec), or None if ffmpeg fails.
    """
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return None
    duration = get_media_duration(file_path)
    if duration and duration <= segment_seconds + overlap_seconds:
        return [(file_path, 0.0, duration)]

    chunks = []
    start = 0.0
    idx = 1
    while True:
        if duration and start >= duration - 1:
            break
        length = segment_seconds + overlap_seconds
        if duration:
            length = min(length, duration - start)
        out_path = os.path.join(tmp_dir, f"chunk_{idx:03d}.mp3")
        try:
            res = subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-ss",
                    f"{start:.2f}",
                    "-t",
                    f"{length:.2f}",
                    "-i",
                    file_path,
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-c:a",
                    "libmp3lame",
                    "-b:a",
                    "96k",
                    out_path,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=300,
            )
        except Exception:
            res = None

        if res is not None and res.returncode == 0 and os.path.exists(out_path) and os.path.getsize(out_path) > 2000:
            chunks.append((out_path, start, start + length))
        elif duration and start > 0:
            break

        if not duration:
            # Unknown duration: stop when ffmpeg produces no more audio.
            if not chunks or (res is not None and res.returncode != 0):
                break
        start += segment_seconds
        idx += 1
        if idx > 200:
            break

    return chunks or None


def _norm_transcript_word(word):
    return re.sub(r"[^\w\u0600-\u06FF]", "", word).lower()


def drop_repeated_sentence_tail(text):
    """Cut the text at the first exact repeated long sentence (model looping)."""
    if not text:
        return text
    sentences = re.split(r"(?<=[.!?\u061f\u06d4])\s+|\n+", text)
    seen = set()
    kept = []
    for sentence in sentences:
        norm = re.sub(r"\s+", " ", sentence).strip()
        if len(norm) >= 25:
            if norm in seen:
                break
            seen.add(norm)
        if norm:
            kept.append(norm)
    return " ".join(kept)


def merge_overlapping_transcripts(existing, new_text, max_overlap_words=100):
    """Append a new transcript chunk to the accumulated text and remove the
    overlapping words that appear at the end of the old text."""
    new_text = (new_text or "").strip()
    if not existing:
        return new_text
    if not new_text:
        return existing

    a_words = existing.split()
    b_words = new_text.split()
    limit = min(max_overlap_words, len(a_words), len(b_words))
    overlap = 0
    for k in range(limit, 2, -1):
        if [_norm_transcript_word(w) for w in a_words[-k:]] == [
            _norm_transcript_word(w) for w in b_words[:k]
        ]:
            overlap = k
            break
    if overlap:
        b_words = b_words[overlap:]
    if not b_words:
        return existing
    return existing.rstrip() + " " + " ".join(b_words)


def remove_duplicate_blocks(text):
    """Remove paragraphs that appear more than once (model repetition)."""
    blocks = re.split(r"\n{2,}", text or "")
    seen = set()
    result = []
    for block in blocks:
        norm = re.sub(r"\s+", " ", block).strip()
        if len(norm) >= 120:
            if norm in seen:
                continue
            seen.add(norm)
        result.append(block)
    return "\n\n".join(result)


def transcribe_chunk_with_ai(chunk_path, idx, total, start_sec, end_sec, key, run_id):
    uploaded = upload_file_with_retry(chunk_path)
    try:
        if is_job_cancelled(key, run_id):
            raise InterruptedError("Cancelled by user.")
        prompt = TRANSCRIBE_PROMPT_TEMPLATE.format(
            idx=idx,
            total=total,
            start=_fmt_timestamp(start_sec),
            end=_fmt_timestamp(end_sec),
        )
        resp = generate_content_with_retry([uploaded, prompt])
        text = (resp.text or "").strip()
        return drop_repeated_sentence_tail(text)
    finally:
        try:
            client.files.delete(name=uploaded.name)
        except Exception:
            pass


def transcribe_audio_files_chunked(
    audio_paths, chat_id, thread_id, key, run_id, temp_dirs
):
    """Split each audio file into short chunks, transcribe chunk by chunk, and
    merge the parts into one transcript without duplicated overlap."""
    transcript_parts = []
    for file_idx, path in enumerate(audio_paths, 1):
        if is_job_cancelled(key, run_id):
            raise InterruptedError("Cancelled by user.")
        tmp_dir = tempfile.mkdtemp()
        temp_dirs.append(tmp_dir)
        chunks = split_audio_into_chunks(path, tmp_dir)
        if not chunks:
            chunks = [(path, 0.0, get_media_duration(path))]
        total_chunks = len(chunks)
        for c_idx, (chunk_path, start_sec, end_sec) in enumerate(chunks, 1):
            if is_job_cancelled(key, run_id):
                raise InterruptedError("Cancelled by user.")
            send_status(
                chat_id,
                thread_id,
                f"در حال تبدیل صوت به متن... بخش {c_idx} از {total_chunks}"
                + (f" (فایل {file_idx} از {len(audio_paths)})" if len(audio_paths) > 1 else ""),
                markup_builder=build_format_menu_markup,
            )
            part_text = transcribe_chunk_with_ai(
                chunk_path, c_idx, total_chunks, start_sec, end_sec, key, run_id
            )
            if part_text:
                transcript_parts.append(part_text)

    transcript = ""
    for part in transcript_parts:
        transcript = merge_overlapping_transcripts(transcript, part)
    return transcript.strip()


def build_transcript_context(transcript):
    return (
        "IMPORTANT: The audio of this lecture was split into short segments and fully "
        "transcribed below. This transcript is the complete and faithful record of the "
        "entire lecture from the first second to the last second. Where the rules above "
        "mention an 'attached lecture video, audio, PDF, or images', your source material "
        "is this full transcript text instead.\n"
        "=== FULL LECTURE TRANSCRIPT (START) ===\n"
        f"{transcript}\n"
        "=== FULL LECTURE TRANSCRIPT (END) ==="
    )


def generate_from_transcript(
    transcript, prompt, use_continuation, chat_id, thread_id, key, run_id, max_continuations=4
):
    transcript_context = build_transcript_context(transcript)
    first_resp = generate_content_with_retry([prompt + "\n\n" + transcript_context])
    if is_job_cancelled(key, run_id):
        raise InterruptedError("Cancelled by user.")

    first_text = (first_resp.text or "").strip()
    if not use_continuation:
        return first_text, bool(first_text)
    if END_MARKER in first_text:
        return first_text.replace(END_MARKER, "").strip(), True

    accumulated = first_text
    is_complete = False

    for part_num in range(2, max_continuations + 2):
        if is_job_cancelled(key, run_id):
            raise InterruptedError("Cancelled by user.")
        send_status(
            chat_id,
            thread_id,
            f"در حال تکمیل پایش بخش {part_num}...",
            markup_builder=build_format_menu_markup,
        )
        tail_excerpt = accumulated[-900:] if len(accumulated) > 900 else accumulated
        continuation_prompt = (
            prompt
            + "\n\n"
            + transcript_context
            + "\n\n=== END OF YOUR PREVIOUS OUTPUT ===\n"
            + tail_excerpt
            + "\n=== END OF EXCERPT ===\n\n"
            "You are continuing the SAME output for the SAME transcript above. "
            "Your previous output ended at the excerpt above.\n"
            "INSTRUCTIONS:\n"
            "1. Continue immediately from the VERY NEXT sentence of the transcript after that excerpt.\n"
            "2. Do NOT repeat any earlier heading or paragraph. Do not restart the document.\n"
            "3. Keep the same format rules (numbered Persian sections, flowing paragraphs, zero summarizing).\n"
            f"4. If the transcript has NO remaining content after the excerpt, reply ONLY with {END_MARKER}.\n"
            f"5. Otherwise write the rest in full and put {END_MARKER} on a separate final line after the last second.\n"
            + TAGGING_RULES
            + MATH_AND_SYMBOL_RULES
        )
        cont_resp = generate_content_with_retry([continuation_prompt])
        if is_job_cancelled(key, run_id):
            raise InterruptedError("Cancelled by user.")

        cont_text = (cont_resp.text or "").strip()
        has_end = END_MARKER in cont_text
        cleaned_chunk = cont_text.replace(END_MARKER, "").strip()

        if not cleaned_chunk:
            if has_end:
                is_complete = True
            break

        probe = cleaned_chunk[:120]
        if len(probe) >= 60 and probe in accumulated:
            if has_end:
                is_complete = True
            break

        accumulated = f"{accumulated}\n\n{cleaned_chunk}" if accumulated else cleaned_chunk
        if has_end:
            is_complete = True
            break

    return accumulated.strip(), is_complete


def _make_btn_obj(label, style="", styled=True):
    if styled and style:
        return {"text": label, "style": style}
    return {"text": label}


def _build_row(keys, styled=True):
    row = []
    for k in keys:
        if cfg.is_btn_visible(k):
            row.append(_make_btn_obj(cfg.get_btn_label(k), cfg.get_btn_style(k), styled))
    return row


def build_main_menu_markup(styled=True):
    rows = []
    for key_group in (["build"], ["summary", "quiz"], ["clear", "help"]):
        r = _build_row(key_group, styled)
        if r:
            rows.append(r)

    visible_customs = [cb for cb in cfg.get_custom_buttons() if cb.get("visible", True)]
    for i in range(0, len(visible_customs), 2):
        pair = visible_customs[i : i + 2]
        rows.append([_make_btn_obj(cb["label"], cb.get("style", ""), styled) for cb in pair])

    if not rows:
        rows.append([_make_btn_obj(cfg.get_btn_label("help"), "", styled)])

    payload = {
        "keyboard": rows,
        "resize_keyboard": True,
        "is_persistent": True,
    }
    return json.dumps(payload, ensure_ascii=False)


def build_clear_menu_markup(styled=True):
    rows = []
    for key_group in (["clear_queue", "clear_all"], ["clear_msgs"], ["back"]):
        r = _build_row(key_group, styled)
        if r:
            rows.append(r)

    payload = {
        "keyboard": rows,
        "resize_keyboard": True,
        "is_persistent": True,
    }
    return json.dumps(payload, ensure_ascii=False)


def build_format_menu_markup(styled=True):
    rows = []
    for key_group in (
        ["format_text", "format_pdf"],
        ["manage_queue", "ask_note"],
        ["new_note"],
        ["back"],
    ):
        r = _build_row(key_group, styled)
        if r:
            rows.append(r)

    payload = {
        "keyboard": rows,
        "resize_keyboard": True,
        "is_persistent": True,
    }
    return json.dumps(payload, ensure_ascii=False)


def get_active_markup_builder(key):
    return build_format_menu_markup if key in active_task else build_main_menu_markup


def record_bot_message_id(key, message_obj):
    if not message_obj:
        return
    bot_message_history.setdefault(key, set()).add(message_obj.message_id)
    persist_runtime_state()


def record_user_message_id(key, message_obj):
    if not message_obj:
        return
    user_message_history.setdefault(key, set()).add(message_obj.message_id)
    persist_runtime_state()


def send_message_with_menu(
    chat_id, thread_id, text, markup_builder=build_main_menu_markup, record_history=True
):
    kwargs = {"message_thread_id": thread_id} if thread_id else {}
    try:
        sent = bot.send_message(
            chat_id, text, reply_markup=markup_builder(styled=True), **kwargs
        )
    except Exception:
        sent = bot.send_message(
            chat_id, text, reply_markup=markup_builder(styled=False), **kwargs
        )
    if record_history and sent:
        record_bot_message_id((chat_id, thread_id), sent)
    return sent


def send_document_with_menu(
    chat_id,
    thread_id,
    pdf_path,
    visible_name,
    caption,
    markup_builder=build_format_menu_markup,
    record_history=True,
):
    kwargs = {"message_thread_id": thread_id} if thread_id else {}
    try:
        with open(pdf_path, "rb") as pdf_doc:
            sent = bot.send_document(
                chat_id,
                pdf_doc,
                visible_file_name=visible_name,
                caption=caption,
                reply_markup=markup_builder(styled=True),
                **kwargs,
            )
    except Exception:
        with open(pdf_path, "rb") as pdf_doc:
            sent = bot.send_document(
                chat_id,
                pdf_doc,
                visible_file_name=visible_name,
                caption=caption,
                reply_markup=markup_builder(styled=False),
                **kwargs,
            )
    if record_history and sent:
        record_bot_message_id((chat_id, thread_id), sent)
    return sent


def get_topic_key(message):
    return (message.chat.id, message.message_thread_id)


def compute_file_sha256(file_path):
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def compute_text_sha256(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def cache_get(cache_key):
    if cache_key in result_cache:
        result_cache.move_to_end(cache_key)
        return result_cache[cache_key]
    return None


def cache_set(cache_key, value):
    result_cache[cache_key] = value
    result_cache.move_to_end(cache_key)
    while len(result_cache) > MAX_CACHE_ENTRIES:
        result_cache.popitem(last=False)


def delete_message_safe(chat_id, message_id):
    try:
        bot.delete_message(chat_id, message_id)
        return True
    except Exception:
        return False


def schedule_delete(chat_id, message_id, delay=15):
    timer = threading.Timer(delay, delete_message_safe, args=(chat_id, message_id))
    timer.daemon = True
    timer.start()


def cleanup_status_messages(key):
    chat_id, _ = key
    msg_ids = status_message_ids.pop(key, [])
    bot_hist = bot_message_history.get(key)
    for mid in msg_ids:
        delete_message_safe(chat_id, mid)
        if bot_hist:
            bot_hist.discard(mid)


def send_status(
    chat_id,
    thread_id,
    text,
    auto_delete_seconds=None,
    markup_builder=None,
    record_history=True,
):
    key = (chat_id, thread_id)
    if not auto_delete_seconds:
        cleanup_status_messages(key)
    builder = markup_builder or get_active_markup_builder(key)
    sent = send_message_with_menu(
        chat_id,
        thread_id,
        text,
        markup_builder=builder,
        record_history=record_history and not auto_delete_seconds,
    )
    if auto_delete_seconds:
        schedule_delete(chat_id, sent.message_id, delay=auto_delete_seconds)
    else:
        status_message_ids.setdefault(key, []).append(sent.message_id)
    return sent


def send_permanent_to_topic(chat_id, thread_id, text, markup_builder=None):
    kwargs = {"message_thread_id": thread_id} if thread_id else {}
    safe_text = text or "خروجی تولید نشد."
    max_len = 4000
    chunks = [safe_text[i : i + max_len] for i in range(0, len(safe_text), max_len)]
    key = (chat_id, thread_id)
    for idx, chunk in enumerate(chunks):
        if markup_builder and idx == len(chunks) - 1:
            sent = send_message_with_menu(chat_id, thread_id, chunk, markup_builder=markup_builder)
        else:
            sent = bot.send_message(chat_id, chunk, **kwargs)
        if sent:
            record_bot_message_id(key, sent)


def is_transient_api_error(exc):
    err_str = str(exc).upper()
    transient_markers = (
        "503",
        "429",
        "500",
        "502",
        "504",
        "UNAVAILABLE",
        "RESOURCE_EXHAUSTED",
        "HIGH DEMAND",
        "OVERLOADED",
        "DEADLINE_EXCEEDED",
        "INTERNAL",
    )
    return any(marker in err_str for marker in transient_markers)


def is_quota_or_unavailable_model_error(exc):
    err_str = str(exc).upper()
    markers = ("429", "RESOURCE_EXHAUSTED", "403", "404", "NOT_FOUND", "PERMISSION_DENIED")
    return any(marker in err_str for marker in markers)


def upload_file_with_retry(file_path, max_retries=3):
    last_exc = None
    for attempt in range(max_retries):
        try:
            uploaded = client.files.upload(file=file_path)
            return wait_until_file_active(uploaded)
        except Exception as exc:
            last_exc = exc
            if attempt < max_retries - 1 and is_transient_api_error(exc):
                time.sleep(5 * (attempt + 1))
                continue
            raise
    raise last_exc


def generate_content_with_retry(contents):
    models = get_model_chain()
    last_exc = None

    for idx, model_name in enumerate(models):
        is_last_model = idx == len(models) - 1
        retry_delays = [5, 10, 15] if is_last_model else [3]
        config_idx = 0
        transient_attempts = 0

        while config_idx < len(CONFIG_CANDIDATES):
            cfg_kwargs = CONFIG_CANDIDATES[config_idx]
            try:
                gen_cfg = types.GenerateContentConfig(**cfg_kwargs)
            except Exception:
                config_idx += 1
                continue

            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=gen_cfg,
                )
                cfg.record_model_stat(model_name, success=True)
                print(f"[StudyBot] Generated successfully with model: {model_name}")
                return resp
            except Exception as exc:
                last_exc = exc
                err_upper = str(exc).upper()

                if (
                    ("INVALID_ARGUMENT" in err_upper or "400" in err_upper)
                    and config_idx < len(CONFIG_CANDIDATES) - 1
                ):
                    config_idx += 1
                    continue

                if not is_last_model and is_quota_or_unavailable_model_error(exc):
                    cfg.record_model_stat(model_name, success=False)
                    print(f"[StudyBot] Switching from {model_name} to next backup model...")
                    break

                if transient_attempts < len(retry_delays) and is_transient_api_error(exc):
                    time.sleep(retry_delays[transient_attempts])
                    transient_attempts += 1
                    continue

                cfg.record_model_stat(model_name, success=False)
                cfg.record_error(f"model:{model_name}", exc)
                print(f"[StudyBot] Model {model_name} failed, trying next backup...")
                break

    raise last_exc


def generate_complete_note(
    uploaded_files, prompt, chat_id, thread_id, key, run_id, max_continuations=3
):
    first_resp = generate_content_with_retry([*uploaded_files, prompt])
    if is_job_cancelled(key, run_id):
        raise InterruptedError("Cancelled by user.")

    first_text = (first_resp.text or "").strip()
    if END_MARKER in first_text:
        return first_text.replace(END_MARKER, "").strip(), True

    accumulated = first_text
    is_complete = False

    for part_num in range(2, max_continuations + 2):
        if is_job_cancelled(key, run_id):
            raise InterruptedError("Cancelled by user.")

        send_status(
            chat_id,
            thread_id,
            f"در حال تکمیل پایش بخش {part_num} فایل...",
            markup_builder=build_format_menu_markup,
        )
        tail_excerpt = accumulated[-700:] if len(accumulated) > 700 else accumulated
        continuation_prompt = (
            "You are continuing a complete chronological Persian lecture note for the "
            "attached lecture video, audio, and/or materials.\n"
            "Your previous output ended at the following excerpt:\n"
            "=== LAST EXCERPT ===\n"
            f"{tail_excerpt}\n"
            "=== END OF EXCERPT ===\n\n"
            "INSTRUCTIONS:\n"
            "1. Locate that exact point in the attached audio/video/materials and continue "
            "immediately from the VERY NEXT spoken sentence through the end of the lecture.\n"
            "2. Do NOT repeat any earlier heading or paragraph.\n"
            "3. Continue the sequential Persian numbered sections ('## ...') separated by "
            "'---', keeping full flowing paragraphs with zero summarizing.\n"
            f"4. If the attached lecture actually has NO remaining content after the "
            f"excerpt above, reply ONLY with {END_MARKER}.\n"
            f"5. Otherwise write the remaining part in full and place {END_MARKER} on "
            f"a separate final line once you reach the very last second of the lecture.\n"
            + TAGGING_RULES
            + MATH_AND_SYMBOL_RULES
        )

        cont_resp = generate_content_with_retry([*uploaded_files, continuation_prompt])
        if is_job_cancelled(key, run_id):
            raise InterruptedError("Cancelled by user.")

        cont_text = (cont_resp.text or "").strip()
        has_end = END_MARKER in cont_text
        cleaned_chunk = cont_text.replace(END_MARKER, "").strip()

        if not cleaned_chunk:
            if has_end:
                is_complete = True
            break

        probe = cleaned_chunk[:80]
        if len(probe) >= 60 and probe in accumulated:
            if has_end:
                is_complete = True
            break

        accumulated = f"{accumulated}\n\n{cleaned_chunk}" if accumulated else cleaned_chunk
        if has_end:
            is_complete = True
            break

    return accumulated.strip(), is_complete


def clean_math_and_markdown(text):
    text = text.replace(END_MARKER, "")

    for _ in range(3):
        text = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", text)

    for _ in range(3):
        text = re.sub(r"\\sqrt\{([^{}]+)\}", "\u221a(\\1)", text)

    text = re.sub(r"\\(?:text|mathrm|mathbf|mathit)\{([^{}]+)\}", r"\1", text)

    latex_map = {
        r"\theta": "\u03b8",
        r"\Theta": "\u0398",
        r"\alpha": "\u03b1",
        r"\beta": "\u03b2",
        r"\gamma": "\u03b3",
        r"\Gamma": "\u0393",
        r"\delta": "\u03b4",
        r"\Delta": "\u0394",
        r"\epsilon": "\u03b5",
        r"\varepsilon": "\u03b5",
        r"\pi": "\u03c0",
        r"\Pi": "\u03a0",
        r"\sigma": "\u03c3",
        r"\Sigma": "\u03a3",
        r"\omega": "\u03c9",
        r"\Omega": "\u03a9",
        r"\lambda": "\u03bb",
        r"\mu": "\u03bc",
        r"\phi": "\u03c6",
        r"\varphi": "\u03c6",
        r"\rho": "\u03c1",
        r"\tau": "\u03c4",
        r"\leq": "\u2264",
        r"\le": "\u2264",
        r"\geq": "\u2265",
        r"\ge": "\u2265",
        r"\neq": "\u2260",
        r"\ne": "\u2260",
        r"\approx": "\u2248",
        r"\equiv": "\u2261",
        r"\times": "\u00d7",
        r"\div": "\u00f7",
        r"\pm": "\u00b1",
        r"\mp": "\u2213",
        r"\cdot": "\u00b7",
        r"\infty": "\u221e",
        r"\rightarrow": "\u2192",
        r"\to": "\u2192",
        r"\leftarrow": "\u2190",
        r"\leftrightarrow": "\u2194",
        r"\Rightarrow": "\u21d2",
        r"\Leftrightarrow": "\u21d4",
        r"\in": "\u2208",
        r"\notin": "\u2209",
        r"\subset": "\u2282",
        r"\subseteq": "\u2286",
        r"\cup": "\u222a",
        r"\cap": "\u2229",
        r"\emptyset": "\u2205",
        r"\forall": "\u2200",
        r"\exists": "\u2203",
        r"\partial": "\u2202",
        r"\nabla": "\u2207",
        r"\sum": "\u2211",
        r"\prod": "\u220f",
        r"\int": "\u222b",
        r"\left": "",
        r"\right": "",
    }
    for k, v in latex_map.items():
        text = text.replace(k, v)

    text = re.sub(
        r"\\(sin|cos|tan|cot|sec|csc|arcsin|arccos|arctan|sinh|cosh|tanh|log|ln|lim|exp)\b",
        r"\1",
        text,
    )

    sup_map = {
        "^{0}": "\u2070",
        "^0": "\u2070",
        "^{1}": "\u00b9",
        "^1": "\u00b9",
        "^{2}": "\u00b2",
        "^2": "\u00b2",
        "^{3}": "\u00b3",
        "^3": "\u00b3",
        "^{n}": "\u207f",
        "^n": "\u207f",
        "^{-1}": "\u207b\u00b9",
    }
    for k, v in sup_map.items():
        text = text.replace(k, v)

    text = text.replace("$$", "").replace("$", "")

    cleaned_lines = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#"):
            title = stripped.lstrip("#").strip().replace("**", "")
            cleaned_lines.append(f"📌 {title}" if title else "")
        else:
            line = line.replace("**", "")
            if (
                NUMBERED_HEADING_PATTERN.match(stripped)
                and len(stripped) <= 95
                and not stripped.endswith(".")
            ):
                cleaned_lines.append(f"📌 {stripped}")
            else:
                cleaned_lines.append(line)

    return "\n".join(cleaned_lines).strip()


def build_smart_pdf_filename(final_output, fallback_prefix):
    date_tag = datetime.now().strftime("%Y-%m-%d")
    first_line = next(
        (
            ln.lstrip("📌# ").strip()
            for ln in (final_output or "").splitlines()
            if ln.strip()
        ),
        "",
    )
    safe_title = FILENAME_INVALID_CHARS.sub("", first_line).strip()
    safe_title = re.sub(r"\s+", "_", safe_title)[:45].strip("_.")
    if not safe_title:
        safe_title = fallback_prefix
    return f"{safe_title}_{date_tag}.pdf"


def resolve_dejavu_font():
    for sys_path in SYSTEM_DEJAVU_PATHS:
        if os.path.exists(sys_path) and os.path.getsize(sys_path) > 10000:
            return sys_path
    if os.path.exists(FONT_DEJAVU_PATH) and os.path.getsize(FONT_DEJAVU_PATH) > 10000:
        return FONT_DEJAVU_PATH
    for url in FONT_URLS[FONT_DEJAVU_PATH]:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=20) as resp, open(FONT_DEJAVU_PATH, "wb") as out:
                out.write(resp.read())
            if os.path.exists(FONT_DEJAVU_PATH) and os.path.getsize(FONT_DEJAVU_PATH) > 10000:
                return FONT_DEJAVU_PATH
        except Exception:
            continue
    return None


def ensure_persian_fonts():
    for path in (FONT_REGULAR_PATH, FONT_BOLD_PATH):
        if os.path.exists(path) and os.path.getsize(path) > 10000:
            continue
        for url in FONT_URLS[path]:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=20) as resp, open(path, "wb") as out:
                    out.write(resp.read())
                if os.path.exists(path) and os.path.getsize(path) > 10000:
                    break
            except Exception:
                continue
    return os.path.exists(FONT_REGULAR_PATH) and os.path.exists(FONT_BOLD_PATH)


def to_rtl_visual(text):
    isolated = LTR_MATH_RUN_PATTERN.sub(lambda m: f"\u202a{m.group(0)}\u202c", text)
    reshaped = arabic_reshaper.reshape(isolated)
    visual = get_display(reshaped, base_dir="R")
    return BIDI_CONTROL_STRIP.sub("", visual)


def wrap_rtl_line(pdf, logical_text, max_width):
    if not logical_text.strip():
        return [""]

    words = logical_text.split(" ")
    lines = []
    current_words = []

    for word in words:
        candidate_words = current_words + [word]
        candidate_str = " ".join(candidate_words)
        if pdf.get_string_width(to_rtl_visual(candidate_str)) <= max_width:
            current_words = candidate_words
        else:
            if current_words:
                lines.append(" ".join(current_words))
                current_words = []
            if pdf.get_string_width(to_rtl_visual(word)) <= max_width:
                current_words = [word]
            else:
                chunk = ""
                for ch in word:
                    if pdf.get_string_width(to_rtl_visual(chunk + ch)) <= max_width:
                        chunk += ch
                    else:
                        if chunk:
                            lines.append(chunk)
                        chunk = ch
                if chunk:
                    current_words = [chunk]

    if current_words:
        lines.append(" ".join(current_words))

    return lines


def generate_rtl_pdf(note_text, output_pdf_path):
    if not ensure_persian_fonts():
        raise RuntimeError("Failed to download Persian PDF font.")

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_margins(left=16, top=16, right=16)
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_font("Vazir", "", FONT_REGULAR_PATH)
    pdf.add_font("Vazir", "B", FONT_BOLD_PATH)

    dejavu_path = resolve_dejavu_font()
    if dejavu_path:
        try:
            pdf.add_font("DejaVu", "", dejavu_path)
            pdf.set_fallback_fonts(["DejaVu"])
        except Exception:
            pass

    pdf.add_page()

    max_width = pdf.w - pdf.l_margin - pdf.r_margin
    raw_lines = note_text.splitlines()

    for idx, raw_line in enumerate(raw_lines):
        stripped = raw_line.strip()

        if not stripped:
            pdf.ln(3)
            continue

        if stripped in ("---", "***", "___"):
            pdf.ln(2.5)
            y = pdf.get_y()
            pdf.set_draw_color(180, 185, 195)
            pdf.line(pdf.l_margin, y, pdf.w - pdf.r_margin, y)
            pdf.ln(4.5)
            continue

        is_heading = False
        is_board = False
        if idx == 0 or stripped.startswith("📌"):
            is_heading = True
            clean_line = stripped.lstrip("📌").strip()
        elif stripped.startswith(TAG_BOARD):
            is_board = True
            clean_line = stripped
        elif (
            NUMBERED_HEADING_PATTERN.match(stripped)
            and len(stripped) <= 95
            and not stripped.endswith(".")
        ):
            is_heading = True
            clean_line = stripped
        elif stripped.startswith(("* ", "- ")):
            clean_line = "\u2022 " + stripped[2:].strip()
        else:
            clean_line = stripped

        if is_heading:
            pdf.ln(2.5)
            pdf.set_font("Vazir", "B", size=13 if idx > 0 else 15)
            pdf.set_text_color(20, 55, 110)
            line_h = 8.5
        elif is_board:
            pdf.ln(1.5)
            pdf.set_font("Vazir", "B", size=11)
            pdf.set_text_color(15, 100, 75)
            line_h = 7.5
        else:
            pdf.set_font("Vazir", "", size=11)
            pdf.set_text_color(30, 30, 35)
            line_h = 7

        wrapped = wrap_rtl_line(pdf, clean_line, max_width)
        for seg in wrapped:
            visual_seg = to_rtl_visual(seg)
            pdf.cell(
                w=max_width,
                h=line_h,
                text=visual_seg,
                align="R",
                new_x="LMARGIN",
                new_y="NEXT",
            )

        if is_heading or is_board:
            pdf.ln(1.5)

    pdf.output(output_pdf_path)


def wait_until_file_active(uploaded_file):
    while getattr(getattr(uploaded_file, "state", None), "name", "") == "PROCESSING":
        time.sleep(3)
        uploaded_file = client.files.get(name=uploaded_file.name)
    return uploaded_file


def process_queued_session(
    chat_id, thread_id, prompt, task_label, pdf_prefix, use_continuation=False, output_format="pdf"
):
    key = (chat_id, thread_id)
    items = list(session_queues.get(key, []))

    if key in processing_topics:
        send_status(
            chat_id,
            thread_id,
            f"در حال پردازش درخواست قبلی هستم، لطفاً چند لحظه صبر کن یا برای توقف «{cfg.get_btn_label('back')}» را بزن.",
            auto_delete_seconds=6,
            markup_builder=build_format_menu_markup,
        )
        return

    if not items:
        send_status(
            chat_id,
            thread_id,
            "هیچ فایل یا لینکی در صف این تاپیک نیست. اول ویس، ویدیو، PDF، عکس، لینک Google Drive یا لینک کلاس فاریان بفرست و بعد دوباره دکمه تبدیل را بزن.",
            auto_delete_seconds=12,
            markup_builder=build_format_menu_markup,
        )
        return

    topic_run_id[key] = topic_run_id.get(key, 0) + 1
    run_id = topic_run_id[key]
    processing_topics.add(key)
    format_label = "متن" if output_format == "text" else "فایل PDF"
    video_mode = cfg.get_setting("video_mode", "full")
    prompt_sig = compute_text_sha256(prompt)

    local_paths = []
    temp_dirs = []
    downloaded_file_paths = []
    uploaded_files = []

    try:
        cached_output = None
        if all(item.get("sha256") and item.get("sha256_mode") == video_mode for item in items):
            known_hashes = tuple(item["sha256"] for item in items)
            cache_key = (known_hashes, prompt_sig, tuple(get_model_chain()), video_mode, PROMPT_VERSION)
            cached_output = cache_get(cache_key)

        if cached_output is not None:
            send_status(
                chat_id,
                thread_id,
                f"در حال آماده‌سازی سریع {task_label} ({format_label}) از فایل فعلی...",
                markup_builder=build_format_menu_markup,
            )
            final_output = cached_output
        else:
            mode_note = " (حالت سریع/فقط صدا)" if video_mode == "audio_only" else ""
            send_status(
                chat_id,
                thread_id,
                f"در حال دانلود و آماده‌سازی {len(items)} مورد برای {task_label} ({format_label}){mode_note}...",
                markup_builder=build_format_menu_markup,
            )

            for item in items:
                if is_job_cancelled(key, run_id):
                    return

                item_type = item.get("type")

                if item_type == "gdrive":
                    tmp_dir = tempfile.mkdtemp()
                    temp_dirs.append(tmp_dir)
                    try:
                        downloaded_path = gdown.download(
                            url=item["url"],
                            output=tmp_dir + os.sep,
                            fuzzy=True,
                            quiet=True,
                        )
                    except Exception:
                        downloaded_path = None

                    if is_job_cancelled(key, run_id):
                        return

                    if not downloaded_path or not os.path.exists(downloaded_path):
                        if item in session_queues.get(key, []):
                            session_queues[key].remove(item)
                            persist_runtime_state()
                        send_status(
                            chat_id,
                            thread_id,
                            "خطا در دانلود از Google Drive. مطمئن شو دسترسی فایل روی Anyone with the link باشد و لینک را دوباره بفرست.",
                            auto_delete_seconds=20,
                            markup_builder=build_format_menu_markup,
                        )
                        return

                    ready_path = maybe_extract_audio_only(downloaded_path, local_paths)
                    item["sha256"] = compute_file_sha256(ready_path)
                    item["sha256_mode"] = video_mode
                    downloaded_file_paths.append(ready_path)

                elif item_type == "faryan":
                    try:
                        webcam_path = download_direct_stream_to_temp(
                            item["url"], item.get("ext", ".mp4"), key=key, run_id=run_id
                        )
                    except InterruptedError:
                        return
                    except Exception as dl_err:
                        if is_job_cancelled(key, run_id):
                            return
                        if item in session_queues.get(key, []):
                            session_queues[key].remove(item)
                            persist_runtime_state()
                        send_status(
                            chat_id,
                            thread_id,
                            f"خطا در دانلود فایل کلاس فاریان ({dl_err}). اگر سرور روی آی‌پی ایران قفل بود، فایل را دانلود کن و لینک Google Drive بده.",
                            auto_delete_seconds=25,
                            markup_builder=build_format_menu_markup,
                        )
                        return

                    local_paths.append(webcam_path)
                    ready_main = maybe_extract_audio_only(webcam_path, local_paths)
                    downloaded_file_paths.append(ready_main)
                    combined_hash = compute_file_sha256(ready_main)

                    deskshare_url = item.get("deskshare_url")
                    if video_mode == "full" and deskshare_url:
                        try:
                            desk_path = download_direct_stream_to_temp(
                                deskshare_url, ".mp4", key=key, run_id=run_id, min_bytes=10000
                            )
                            local_paths.append(desk_path)
                            downloaded_file_paths.append(desk_path)
                            combined_hash = compute_text_sha256(
                                combined_hash + compute_file_sha256(desk_path)
                            )
                            print("[StudyBot] Downloaded Faryan deskshare video alongside webcams.")
                        except InterruptedError:
                            return
                        except Exception:
                            pass

                    item["sha256"] = combined_hash
                    item["sha256_mode"] = video_mode

                elif item_type == "direct_url":
                    try:
                        downloaded_path = download_direct_stream_to_temp(
                            item["url"], item.get("ext", ".mp4"), key=key, run_id=run_id
                        )
                    except InterruptedError:
                        return
                    except Exception as dl_err:
                        if is_job_cancelled(key, run_id):
                            return
                        if item in session_queues.get(key, []):
                            session_queues[key].remove(item)
                            persist_runtime_state()
                        send_status(
                            chat_id,
                            thread_id,
                            f"خطا در دانلود مستقیم از لینک سایت ({dl_err}). اگر سرور روی آی‌پی ایران قفل بود، فایل را دانلود کن و لینک Google Drive بده.",
                            auto_delete_seconds=25,
                            markup_builder=build_format_menu_markup,
                        )
                        return

                    local_paths.append(downloaded_path)
                    ready_path = maybe_extract_audio_only(downloaded_path, local_paths)
                    item["sha256"] = compute_file_sha256(ready_path)
                    item["sha256_mode"] = video_mode
                    downloaded_file_paths.append(ready_path)

                else:
                    try:
                        file_info = bot.get_file(item["file_id"])
                        downloaded = bot.download_file(file_info.file_path)
                    except Exception:
                        if is_job_cancelled(key, run_id):
                            return
                        if item in session_queues.get(key, []):
                            session_queues[key].remove(item)
                            persist_runtime_state()
                        send_status(
                            chat_id,
                            thread_id,
                            f"خطا در دانلود {item['label']}. فایل مستقیم تلگرام باید زیر ۲۰ مگابایت باشد، در غیر این صورت لینک Google Drive بفرست.",
                            auto_delete_seconds=20,
                            markup_builder=build_format_menu_markup,
                        )
                        return

                    if is_job_cancelled(key, run_id):
                        return

                    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=item["ext"])
                    tmp.write(downloaded)
                    tmp.close()
                    local_paths.append(tmp.name)
                    ready_path = maybe_extract_audio_only(tmp.name, local_paths)
                    item["sha256"] = compute_file_sha256(ready_path)
                    item["sha256_mode"] = video_mode
                    downloaded_file_paths.append(ready_path)

            if is_job_cancelled(key, run_id):
                return

            file_hashes = tuple(item["sha256"] for item in items)
            cache_key = (file_hashes, prompt_sig, tuple(get_model_chain()), video_mode, PROMPT_VERSION)
            cached_output = cache_get(cache_key)

            if cached_output is not None:
                final_output = cached_output
            else:
                audio_paths_only = (
                    bool(downloaded_file_paths)
                    and all(is_audio_file(p) for p in downloaded_file_paths)
                    and bool(shutil.which("ffmpeg"))
                )

                if audio_paths_only:
                    send_status(
                        chat_id,
                        thread_id,
                        f"در حال تکه‌تکه کردن و تبدیل صوت به متن برای {task_label} ({format_label})...",
                        markup_builder=build_format_menu_markup,
                    )
                    transcript = transcribe_audio_files_chunked(
                        downloaded_file_paths, chat_id, thread_id, key, run_id, temp_dirs
                    )
                    if is_job_cancelled(key, run_id):
                        return
                    if not transcript:
                        raise RuntimeError("متنی از فایل صوتی استخراج نشد.")

                    send_status(
                        chat_id,
                        thread_id,
                        f"در حال نوشتن {task_label} از متن پیاده‌شده ({len(transcript)} کاراکتر)...",
                        markup_builder=build_format_menu_markup,
                    )
                    raw_output, is_complete = generate_from_transcript(
                        transcript,
                        prompt,
                        use_continuation,
                        chat_id,
                        thread_id,
                        key,
                        run_id,
                    )
                else:
                    for file_path in downloaded_file_paths:
                        if is_job_cancelled(key, run_id):
                            return
                        uploaded = upload_file_with_retry(file_path)
                        uploaded_files.append(uploaded)

                    if is_job_cancelled(key, run_id):
                        return

                    send_status(
                        chat_id,
                        thread_id,
                        f"در حال پردازش {len(downloaded_file_paths)} فایل با هوش مصنوعی برای {task_label} ({format_label})...",
                        markup_builder=build_format_menu_markup,
                    )

                    if use_continuation:
                        raw_output, is_complete = generate_complete_note(
                            uploaded_files,
                            prompt,
                            chat_id,
                            thread_id,
                            key,
                            run_id,
                        )
                    else:
                        response = generate_content_with_retry([*uploaded_files, prompt])
                        raw_output = response.text or "No output generated."
                        is_complete = bool(response.text)

                if is_job_cancelled(key, run_id):
                    return

                final_output = clean_math_and_markdown(
                    remove_duplicate_blocks(raw_output or "No output generated.")
                )
                if is_complete and final_output:
                    cache_set(cache_key, final_output)

        if is_job_cancelled(key, run_id):
            return

        last_generated_notes[key] = final_output
        persist_runtime_state()
        cleanup_status_messages(key)

        if output_format == "text":
            send_permanent_to_topic(
                chat_id,
                thread_id,
                final_output,
                markup_builder=build_format_menu_markup,
            )
        else:
            pdf_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
            pdf_tmp.close()
            local_paths.append(pdf_tmp.name)

            generate_rtl_pdf(final_output, pdf_tmp.name)

            if is_job_cancelled(key, run_id):
                return

            first_line = next(
                (
                    ln.lstrip("📌").strip()
                    for ln in final_output.splitlines()
                    if ln.strip()
                ),
                task_label,
            )
            smart_name = build_smart_pdf_filename(final_output, pdf_prefix)
            send_document_with_menu(
                chat_id,
                thread_id,
                pdf_tmp.name,
                smart_name,
                f"📎 {first_line[:180]}",
                markup_builder=build_format_menu_markup,
            )

    except InterruptedError:
        return
    except Exception as exc:
        cfg.record_error("process_queued_session", exc)
        if not is_job_cancelled(key, run_id):
            send_status(
                chat_id,
                thread_id,
                f"خطا در پردازش: {exc}",
                auto_delete_seconds=25,
                markup_builder=build_format_menu_markup,
            )

    finally:
        if topic_run_id.get(key) == run_id:
            processing_topics.discard(key)
        for path in local_paths:
            if os.path.exists(path):
                os.remove(path)
        for d in temp_dirs:
            shutil.rmtree(d, ignore_errors=True)
        for uf in uploaded_files:
            try:
                client.files.delete(name=uf.name)
            except Exception:
                pass


def answer_followup_question(chat_id, thread_id, question_text):
    key = (chat_id, thread_id)
    note_context = last_generated_notes.get(key)
    if not note_context:
        send_status(
            chat_id,
            thread_id,
            "هنوز جزوه یا خلاصه‌ای در این تاپیک تولید نشده که روی آن سؤال بپرسی. اول یک فایل تبدیل کن.",
            markup_builder=get_active_markup_builder(key),
        )
        return

    send_status(
        chat_id,
        thread_id,
        "در حال بررسی جزوه و آماده کردن پاسخ سؤالت...",
        markup_builder=get_active_markup_builder(key),
    )
    qa_prompt = (
        "You are a helpful Persian academic tutor. Answer the student's question clearly, "
        "accurately, and step-by-step in standard Persian (Farsi), based primarily on the "
        "provided lecture note below. If the student asks for extra examples or simpler "
        "explanation of a concept in the note, provide them clearly.\n"
        + MATH_AND_SYMBOL_RULES
        + "\n=== LECTURE NOTE ===\n"
        + note_context[:30000]
        + "\n=== END OF LECTURE NOTE ===\n\n"
        + f"STUDENT QUESTION:\n{question_text}"
    )
    try:
        resp = generate_content_with_retry([qa_prompt])
        answer = clean_math_and_markdown((resp.text or "").strip() or "پاسخی تولید نشد.")
        cleanup_status_messages(key)
        send_permanent_to_topic(
            chat_id,
            thread_id,
            f"💡 پاسخ سؤال:\n\n{answer}",
            markup_builder=get_active_markup_builder(key),
        )
    except Exception as exc:
        cfg.record_error("answer_followup_question", exc)
        send_status(
            chat_id,
            thread_id,
            f"خطا در پاسخ به سؤال: {exc}",
            auto_delete_seconds=20,
            markup_builder=get_active_markup_builder(key),
        )


def build_queue_manager_payload(key):
    items = session_queues.get(key, [])
    if not items:
        return "📋 صف این تاپیک در حال حاضر خالی است.", None

    lines = [f"📋 فایل‌ها و لینک‌های داخل صف این تاپیک ({len(items)} مورد):\n"]
    kb = tg_types.InlineKeyboardMarkup(row_width=1)
    for idx, item in enumerate(items):
        label = item.get("label", "Item")
        lines.append(f"{idx + 1}. {label}")
        kb.add(
            tg_types.InlineKeyboardButton(
                f"❌ حذف مورد {idx + 1}: {label[:28]}", callback_data=f"q:del:{idx}"
            )
        )
    kb.add(
        tg_types.InlineKeyboardButton("🗑 پاک کردن کل صف", callback_data="q:clear"),
        tg_types.InlineKeyboardButton("✖️ بستن لیست", callback_data="q:close"),
    )
    return "\n".join(lines), kb


def show_queue_manager(message):
    key = get_topic_key(message)
    text, kb = build_queue_manager_payload(key)
    kwargs = {"message_thread_id": message.message_thread_id} if message.message_thread_id else {}
    sent = bot.send_message(message.chat.id, text, reply_markup=kb, **kwargs)
    if sent:
        record_bot_message_id(key, sent)


def open_clear_menu(message):
    key = get_topic_key(message)
    cancel_active_job(key)
    ask_mode_topics.discard(key)
    active_task.pop(key, None)

    send_status(
        message.chat.id,
        message.message_thread_id,
        cfg.get_msg("clear_menu_prompt"),
        markup_builder=build_clear_menu_markup,
    )


def open_format_menu(message, task_key):
    key = get_topic_key(message)
    ask_mode_topics.discard(key)
    task = get_task_info(task_key)
    active_task[key] = task_key

    items = session_queues.get(key, [])
    if items:
        prompt_text = cfg.get_msg(
            "format_queued",
            task_label=task["task_label"],
            count=len(items),
            new_note_btn=cfg.get_btn_label("new_note"),
        )
    else:
        prompt_text = cfg.get_msg("format_empty", task_label=task["task_label"])

    send_status(
        message.chat.id,
        message.message_thread_id,
        prompt_text,
        markup_builder=build_format_menu_markup,
    )


def handle_format_selection(message, output_format):
    key = get_topic_key(message)
    ask_mode_topics.discard(key)
    task_key = active_task.get(key, "build")
    active_task[key] = task_key
    task = get_task_info(task_key)
    items = session_queues.get(key, [])

    if items:
        worker = threading.Thread(
            target=process_queued_session,
            kwargs={
                "chat_id": message.chat.id,
                "thread_id": message.message_thread_id,
                "prompt": task["prompt"],
                "task_label": task["task_label"],
                "pdf_prefix": task["pdf_prefix"],
                "use_continuation": task["use_continuation"],
                "output_format": output_format,
            },
            daemon=True,
        )
        worker.start()
    else:
        format_text = "متن پیام" if output_format == "text" else "فایل PDF"
        send_status(
            message.chat.id,
            message.message_thread_id,
            f"هنوز فایل یا لینکی نفرستادی. اول فایل (ویس، ویدیو، PDF) یا لینک را بفرست و بعد دوباره دکمه تبدیل به {format_text} را بزن 📥",
            markup_builder=build_format_menu_markup,
        )


def handle_new_note(message):
    key = get_topic_key(message)
    cancel_active_job(key)
    ask_mode_topics.discard(key)
    session_queues.pop(key, None)
    persist_runtime_state()

    task_key = active_task.get(key, "build")
    active_task[key] = task_key

    send_status(
        message.chat.id,
        message.message_thread_id,
        cfg.get_msg("new_note_done"),
        markup_builder=build_format_menu_markup,
    )


def reset_to_main_menu(message, text):
    key = get_topic_key(message)
    ask_mode_topics.discard(key)
    active_task.pop(key, None)
    send_status(
        message.chat.id,
        message.message_thread_id,
        text,
        auto_delete_seconds=None,
        markup_builder=build_main_menu_markup,
        record_history=True,
    )


@bot.callback_query_handler(func=lambda call: bool(call.data) and call.data.startswith("q:"))
def handle_queue_callbacks(call):
    uid = call.from_user.id if call.from_user else None
    if not cfg.is_chat_allowed(call.message.chat.id, uid):
        return
    bot.answer_callback_query(call.id)
    key = get_topic_key(call.message)
    data = call.data

    if data == "q:close":
        delete_message_safe(call.message.chat.id, call.message.message_id)
        return

    if data == "q:clear":
        session_queues.pop(key, None)
        persist_runtime_state()
    elif data.startswith("q:del:"):
        try:
            idx = int(data.split(":", 2)[2])
            q = session_queues.get(key, [])
            if 0 <= idx < len(q):
                q.pop(idx)
                if not q:
                    session_queues.pop(key, None)
                persist_runtime_state()
        except Exception:
            pass

    text, kb = build_queue_manager_payload(key)
    try:
        bot.edit_message_text(
            text,
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=kb,
        )
    except Exception:
        pass


@bot.message_handler(commands=["id"])
def handle_id_cmd(message):
    uid = message.from_user.id if message.from_user else None
    if not (cfg.is_admin_user(uid) or cfg.is_chat_allowed(message.chat.id, uid)):
        return
    kwargs = {"message_thread_id": message.message_thread_id} if message.message_thread_id else {}
    info = (
        f"🆔 مشخصات این چت:\n"
        f"• Chat ID (آیدی گروه/چت): `{message.chat.id}`\n"
        f"• User ID (آیدی شما): `{uid}`"
    )
    sent = bot.send_message(message.chat.id, info, parse_mode="Markdown", **kwargs)
    if sent:
        schedule_delete(message.chat.id, sent.message_id, delay=30)


@bot.message_handler(commands=["menu"])
def handle_menu(message):
    if not check_access(message):
        return
    key = get_topic_key(message)
    cancel_active_job(key)
    ask_mode_topics.discard(key)
    active_task.pop(key, None)
    delete_message_safe(message.chat.id, message.message_id)
    send_status(
        message.chat.id,
        message.message_thread_id,
        cfg.get_msg("menu_activated"),
        markup_builder=build_main_menu_markup,
    )


@bot.message_handler(commands=["start", "help"])
def handle_help(message):
    if not check_access(message):
        return
    key = get_topic_key(message)
    record_user_message_id(key, message)
    help_del = int(cfg.get_setting("help_auto_delete", 0) or 0)
    send_status(
        message.chat.id,
        message.message_thread_id,
        cfg.get_msg("help_text"),
        auto_delete_seconds=help_del if help_del > 0 else None,
        record_history=True,
    )


@bot.message_handler(commands=["queue"])
def handle_queue_cmd(message):
    if not check_access(message):
        return
    record_user_message_id(get_topic_key(message), message)
    show_queue_manager(message)


@bot.message_handler(commands=["ask"])
def handle_ask_cmd(message):
    if not check_access(message):
        return
    key = get_topic_key(message)
    record_user_message_id(key, message)
    parts = (message.text or "").split(None, 1)
    if len(parts) > 1 and parts[1].strip():
        threading.Thread(
            target=answer_followup_question,
            args=(message.chat.id, message.message_thread_id, parts[1].strip()),
            daemon=True,
        ).start()
    else:
        if key not in last_generated_notes:
            send_status(
                message.chat.id,
                message.message_thread_id,
                "هنوز جزوه‌ای در این تاپیک ساخته نشده است. اول یک فایل تبدیل کن و بعد سؤالت را بپرس.",
                markup_builder=get_active_markup_builder(key),
            )
            return
        ask_mode_topics.add(key)
        send_status(
            message.chat.id,
            message.message_thread_id,
            cfg.get_msg("ask_mode_prompt"),
            markup_builder=get_active_markup_builder(key),
        )


@bot.message_handler(commands=["clear"])
def handle_clear_cmd(message):
    if not check_access(message):
        return
    key = get_topic_key(message)
    record_user_message_id(key, message)
    cancel_active_job(key)
    session_queues.pop(key, None)
    persist_runtime_state()
    reset_to_main_menu(message, cfg.get_msg("clear_queue_done"))


@bot.message_handler(commands=["build"])
def handle_build(message):
    if not check_access(message):
        return
    record_user_message_id(get_topic_key(message), message)
    open_format_menu(message, "build")


@bot.message_handler(commands=["summary"])
def handle_summary(message):
    if not check_access(message):
        return
    record_user_message_id(get_topic_key(message), message)
    open_format_menu(message, "summary")


@bot.message_handler(commands=["quiz"])
def handle_quiz(message):
    if not check_access(message):
        return
    record_user_message_id(get_topic_key(message), message)
    open_format_menu(message, "quiz")


@bot.message_handler(
    func=lambda m: bool(m.text) and cfg.match_button(m.text.strip()) is not None,
    content_types=["text"],
)
def handle_menu_button(message):
    if not check_access(message):
        return
    text = message.text.strip()
    key = get_topic_key(message)
    matched = cfg.match_button(text)
    delete_message_safe(message.chat.id, message.message_id)

    if not matched:
        return

    match_type, payload = matched

    if match_type == "custom":
        ask_mode_topics.discard(key)
        if payload.get("type") == "ai":
            open_format_menu(message, payload["id"])
        else:
            send_permanent_to_topic(
                message.chat.id,
                message.message_thread_id,
                payload.get("content", ""),
                markup_builder=get_active_markup_builder(key),
            )
        return

    btn_key = payload

    if btn_key in ("build", "summary", "quiz"):
        open_format_menu(message, btn_key)
    elif btn_key == "clear":
        open_clear_menu(message)
    elif btn_key == "clear_queue":
        cancel_active_job(key)
        session_queues.pop(key, None)
        persist_runtime_state()
        reset_to_main_menu(message, cfg.get_msg("clear_queue_done"))
    elif btn_key == "clear_all":
        cancel_active_job(key)
        cleanup_status_messages(key)
        bot_ids = bot_message_history.pop(key, set())
        for mid in bot_ids:
            delete_message_safe(message.chat.id, mid)
        session_queues.pop(key, None)
        persist_runtime_state()
        reset_to_main_menu(message, cfg.get_msg("clear_all_done"))
    elif btn_key == "clear_msgs":
        cancel_active_job(key)
        cleanup_status_messages(key)
        bot_ids = bot_message_history.pop(key, set())
        user_ids = user_message_history.pop(key, set())
        for mid in bot_ids:
            delete_message_safe(message.chat.id, mid)
        user_delete_failed = False
        for mid in user_ids:
            if not delete_message_safe(message.chat.id, mid):
                user_delete_failed = True
        session_queues.pop(key, None)
        persist_runtime_state()
        status_note = cfg.get_msg("clear_msgs_done")
        if user_delete_failed:
            status_note += "\n⚠️ برخی پیام‌های خودت پاک نشدند؛ مطمئن شو ربات در گروه ادمین با دسترسی «حذف پیام‌ها» باشد."
        reset_to_main_menu(message, status_note)
    elif btn_key == "format_text":
        handle_format_selection(message, "text")
    elif btn_key == "format_pdf":
        handle_format_selection(message, "pdf")
    elif btn_key == "manage_queue":
        show_queue_manager(message)
    elif btn_key == "ask_note":
        if key not in last_generated_notes:
            send_status(
                message.chat.id,
                message.message_thread_id,
                "هنوز جزوه‌ای در این تاپیک تولید نشده است. اول روی «تبدیل به متن» یا «تبدیل به PDF» بزن و بعد سؤالت را بپرس.",
                markup_builder=get_active_markup_builder(key),
            )
        else:
            ask_mode_topics.add(key)
            send_status(
                message.chat.id,
                message.message_thread_id,
                cfg.get_msg("ask_mode_prompt"),
                markup_builder=get_active_markup_builder(key),
            )
    elif btn_key == "new_note":
        handle_new_note(message)
    elif btn_key == "back":
        cancel_active_job(key)
        reset_to_main_menu(message, cfg.get_msg("back_to_main"))
    elif btn_key == "help":
        handle_help(message)


@bot.message_handler(content_types=["voice", "audio", "document", "photo", "video"])
def handle_file(message):
    if not check_access(message):
        return
    file_id = None
    ext = ".bin"
    label = "File"

    if message.voice:
        file_id = message.voice.file_id
        ext = ".ogg"
        label = "Voice"
    elif message.audio:
        file_id = message.audio.file_id
        name = message.audio.file_name or "audio.mp3"
        ext = os.path.splitext(name)[1] or ".mp3"
        label = f"Audio ({name})"
    elif message.video:
        file_id = message.video.file_id
        name = message.video.file_name or "video.mp4"
        ext = os.path.splitext(name)[1] or ".mp4"
        label = f"Video ({name})"
    elif message.document:
        file_id = message.document.file_id
        name = message.document.file_name or "document.pdf"
        ext = os.path.splitext(name)[1] or ".pdf"
        label = f"Document ({name})"
    elif message.photo:
        file_id = message.photo[-1].file_id
        ext = ".jpg"
        label = "Photo"

    if not file_id:
        return

    key = get_topic_key(message)
    ask_mode_topics.discard(key)
    record_user_message_id(key, message)

    session_queues.setdefault(key, []).append(
        {"type": "telegram", "file_id": file_id, "ext": ext, "label": label}
    )
    persist_runtime_state()

    count = len(session_queues[key])
    if key in active_task:
        status_text = (
            f"فایل دریافت شد: {label} (تعداد در صف: {count}) ✅\n"
            f"حالا هر وقت آماده بودی از منوی پایین «{cfg.get_btn_label('format_text')}» یا «{cfg.get_btn_label('format_pdf')}» رو بزن."
        )
    else:
        status_text = (
            f"به صف اضافه شد: {label} (تعداد در صف: {count}).\n"
            "فایل بعدی را بفرست یا از منوی پایین دکمه موردنظرت را بزن."
        )

    send_status(
        message.chat.id,
        message.message_thread_id,
        status_text,
        markup_builder=get_active_markup_builder(key),
    )


@bot.message_handler(
    func=lambda m: bool(m.text) and not m.text.startswith("/"),
    content_types=["text"],
)
def handle_text(message):
    if not check_access(message):
        return
    key = get_topic_key(message)
    record_user_message_id(key, message)

    raw_urls = URL_PATTERN.findall(message.text)
    if raw_urls:
        items_to_add = []
        for raw_url in raw_urls:
            parsed_item = classify_and_normalize_url(raw_url)
            if parsed_item:
                items_to_add.append(parsed_item)

        if items_to_add:
            ask_mode_topics.discard(key)
            session_queues.setdefault(key, []).extend(items_to_add)
            persist_runtime_state()

            count = len(session_queues[key])
            first_label = items_to_add[0]["label"]
            if key in active_task:
                status_text = (
                    f"لینک دریافت شد ({first_label} - تعداد در صف: {count}) ✅\n"
                    f"حالا هر وقت آماده بودی از منوی پایین «{cfg.get_btn_label('format_text')}» یا «{cfg.get_btn_label('format_pdf')}» رو بزن."
                )
            else:
                status_text = (
                    f"به صف اضافه شد: {len(items_to_add)} لینک (تعداد در صف: {count}).\n"
                    "فایل بعدی را بفرست یا از منوی پایین دکمه موردنظرت را بزن."
                )

            send_status(
                message.chat.id,
                message.message_thread_id,
                status_text,
                markup_builder=get_active_markup_builder(key),
            )
            return

    if key in ask_mode_topics:
        question = message.text.strip()
        if question:
            threading.Thread(
                target=answer_followup_question,
                args=(message.chat.id, message.message_thread_id, question),
                daemon=True,
            ).start()


if __name__ == "__main__":
    cfg.load_config()
    restore_runtime_state()
    threading.Thread(target=run_health_server, daemon=True).start()
    admin_bot.start_admin_bot_in_background(stats_provider=get_runtime_stats)
    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=25)
        except Exception as exc:
            cfg.record_error("MainBot.polling", exc)
            time.sleep(5)
