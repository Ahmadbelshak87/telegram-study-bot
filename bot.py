import os
import re
import time
import shutil
import tempfile
import threading
import urllib.request
from http.server import HTTPServer, BaseHTTPRequestHandler
import telebot
import gdown
from google import genai
from google.genai import types
from fpdf import FPDF
import arabic_reshaper
from bidi.algorithm import get_display

BOT_TOKEN = os.environ["BOT_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

bot = telebot.TeleBot(BOT_TOKEN)
client = genai.Client(api_key=GEMINI_API_KEY)

# Stores queued files/links and temporary bot status message IDs per (chat_id, thread_id)
session_queues = {}
status_message_ids = {}

GDRIVE_URL_PATTERN = re.compile(r"https?://(?:drive|docs)\.google\.com/[^\s]+")
NUMBERED_HEADING_PATTERN = re.compile(r"^[0-9\u06f0-\u06f9]+[\.\-\)]\s+")

FONT_DIR = tempfile.gettempdir()
FONT_REGULAR_PATH = os.path.join(FONT_DIR, "Vazirmatn-Regular.ttf")
FONT_BOLD_PATH = os.path.join(FONT_DIR, "Vazirmatn-Bold.ttf")

FONT_URLS = {
    FONT_REGULAR_PATH: [
        "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Regular.ttf",
        "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/fonts/ttf/Vazirmatn-Regular.ttf",
    ],
    FONT_BOLD_PATH: [
        "https://github.com/rastikerdar/vazirmatn/raw/master/fonts/ttf/Vazirmatn-Bold.ttf",
        "https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/fonts/ttf/Vazirmatn-Bold.ttf",
    ],
}

COMMON_FORMATTING_RULES = (
    "5. Keep technical English terms alongside their Persian translations where appropriate.\n"
    "6. CRITICAL FORMATTING RULE: Never use LaTeX dollar delimiters ($ or $$) and never use "
    "LaTeX commands (such as \\theta, \\frac, \\sqrt, \\cos, \\sin). Write all math formulas "
    "and variables in clean plain Unicode text (for example: θ, α, β, π, √(x² + y²), "
    "y / x, x², ≤, ≥, ≠, →, ×, ÷) so they render cleanly in Telegram without any $ signs."
)

STUDY_NOTE_PROMPT = (
    "You are an expert academic transcriber and lecture editor. Based strictly on the "
    "attached lecture audio, PDF, and/or handwritten note images for this single class "
    "session, produce a complete, faithful, word-for-word structured lecture note in "
    "standard Persian (Farsi).\n"
    "Follow these rules strictly:\n"
    "1. COMPLETE & FAITHFUL TEXT (DO NOT SUMMARIZE OR CONDENSE): Include 100% of the "
    "instructor's spoken words, explanations, introductions, transitions, and examples in "
    "full detail. Do NOT summarize, shorten, paraphrase, or omit any sentence. Only add "
    "proper punctuation and remove meaningless verbal hesitations (such as repeated 'آآآ' "
    "or false starts).\n"
    "2. NUMBERED SECTIONS & FLOWING PARAGRAPHS (MANDATORY): Start with a clear main session "
    "title prefixed with '# '. Divide the full lecture text into logical, sequential "
    "numbered sections ('## 1. ...', '## 2. ...', '## 3. ...' using Persian digits) "
    "separated by '---'. Write the content under each numbered heading as full, cohesive, "
    "flowing paragraphs—do NOT turn regular sentences into bullet-point lists ('* '). "
    "Only use bullet points when the instructor explicitly enumerates short distinct "
    "items (such as listing the four quadrants).\n"
    "3. When written notes/PDF are also attached, align section headings with them and "
    "integrate the full spoken explanation beneath each section.\n"
    "4. If the audio includes extra explanations not present in attached written notes, "
    "label them with [\u0646\u06a9\u062a\u0647 \u062a\u06a9\u0645\u06cc\u0644\u06cc]. "
    "Mark anything the instructor emphasized for exams with [\u062a\u0623\u06a9\u06cc\u062f \u0627\u0633\u062a\u0627\u062f]. "
    "If any word in the audio is unintelligible, do not guess—mark it as [\u0646\u0627\u0645\u0641\u0647\u0648\u0645].\n"
    + COMMON_FORMATTING_RULES
)

EXAM_SUMMARY_PROMPT = (
    "You are an expert academic tutor preparing a high-yield night-before-exam review sheet. "
    "Based strictly on the attached lecture audio, PDF, and/or note images for this class "
    "session, write a concise, structured exam summary in standard Persian (Farsi).\n"
    "Follow these rules strictly:\n"
    "1. STRUCTURE & NUMBERED SECTIONS (MANDATORY): Start with a main title prefixed with '# ' "
    "(including the session topic). Divide the summary into clear numbered sections "
    "('## 1. ...', '## 2. ...' using Persian digits) separated by '---', covering: "
    "(a) Core Definitions & Concepts, (b) Essential Formulas, Rules & Conditions, "
    "(c) Key Problem-Solving Steps & Examples, and (d) Exam Traps & Instructor Emphases.\n"
    "2. Keep every point brief, scannable, and bullet-pointed ('* ') so a student can review "
    "the entire session in 10 minutes before an exam.\n"
    "3. Highlight every point the instructor emphasized for exams with [\u062a\u0623\u06a9\u06cc\u062f \u0627\u0633\u062a\u0627\u062f] "
    "and extra audio-only insights with [\u0646\u06a9\u062a\u0647 \u062a\u06a9\u0645\u06cc\u0644\u06cc].\n"
    "4. Do not invent information outside the provided materials.\n"
    + COMMON_FORMATTING_RULES
)

PRACTICE_QUIZ_PROMPT = (
    "You are an expert university examiner. Based strictly on the attached lecture audio, "
    "PDF, and/or note images for this class session, design a comprehensive practice exam "
    "with a complete answer key in standard Persian (Farsi).\n"
    "Follow these rules strictly:\n"
    "1. STRUCTURE & NUMBERED SECTIONS (MANDATORY): Start with a main title prefixed with '# '. "
    "Divide the output into three clearly numbered sections separated by '---':\n"
    "   - '## 1. ...' Multiple-Choice Questions (8 to 10 conceptual and problem-solving "
    "questions numbered 1 to 10, each with 4 options labeled with Persian letters).\n"
    "   - '## 2. ...' Descriptive & Problem-Solving Questions (3 to 4 exam-style open "
    "questions testing deeper understanding and derivations).\n"
    "   - '## 3. ...' Complete Answer Key & Step-by-Step Explanations (provide the exact "
    "correct choice and a brief, clear explanation for every single question in sections 1 and 2).\n"
    "2. Prioritize topics marked or emphasized by the instructor during the lecture.\n"
    "3. Ensure every question is solvable strictly from the provided session materials.\n"
    "4. Keep explanations clear and instructional.\n"
    + COMMON_FORMATTING_RULES
)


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


def get_topic_key(message):
    return (message.chat.id, message.message_thread_id)


def delete_message_safe(chat_id, message_id):
    try:
        bot.delete_message(chat_id, message_id)
    except Exception:
        pass


def schedule_delete(chat_id, message_id, delay=15):
    timer = threading.Timer(delay, delete_message_safe, args=(chat_id, message_id))
    timer.daemon = True
    timer.start()


def cleanup_status_messages(key):
    chat_id, _ = key
    msg_ids = status_message_ids.pop(key, [])
    for mid in msg_ids:
        delete_message_safe(chat_id, mid)


def send_status(chat_id, thread_id, text, auto_delete_seconds=None):
    key = (chat_id, thread_id)
    cleanup_status_messages(key)
    kwargs = {"message_thread_id": thread_id} if thread_id else {}
    sent = bot.send_message(chat_id, text, **kwargs)
    if auto_delete_seconds:
        schedule_delete(chat_id, sent.message_id, delay=auto_delete_seconds)
    else:
        status_message_ids.setdefault(key, []).append(sent.message_id)
    return sent


def send_permanent_to_topic(chat_id, thread_id, text):
    kwargs = {"message_thread_id": thread_id} if thread_id else {}
    max_len = 4000
    for i in range(0, len(text), max_len):
        bot.send_message(chat_id, text[i : i + max_len], **kwargs)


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


def generate_content_with_retry(contents, max_retries=4):
    retry_delays = [5, 10, 15, 25]
    last_exc = None
    for attempt in range(max_retries):
        try:
            return client.models.generate_content(
                model=GEMINI_MODEL,
                contents=contents,
                config=types.GenerateContentConfig(temperature=0.0),
            )
        except Exception as exc:
            last_exc = exc
            if attempt < max_retries - 1 and is_transient_api_error(exc):
                time.sleep(retry_delays[attempt])
                continue
            raise
    raise last_exc


def clean_math_and_markdown(text):
    # Replace \frac{a}{b} with (a)/(b)
    for _ in range(3):
        text = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1)/(\2)", text)

    # Replace \sqrt{x} with √(x)
    for _ in range(3):
        text = re.sub(r"\\sqrt\{([^{}]+)\}", r"√(\1)", text)

    # Unwrap \text{...}, \mathrm{...}, \mathbf{...}
    text = re.sub(r"\\(?:text|mathrm|mathbf|mathit)\{([^{}]+)\}", r"\1", text)

    latex_map = {
        r"\theta": "θ",
        r"\Theta": "Θ",
        r"\alpha": "α",
        r"\beta": "β",
        r"\gamma": "γ",
        r"\Gamma": "Γ",
        r"\delta": "δ",
        r"\Delta": "Δ",
        r"\epsilon": "ε",
        r"\varepsilon": "ε",
        r"\pi": "π",
        r"\Pi": "Π",
        r"\sigma": "σ",
        r"\Sigma": "Σ",
        r"\omega": "ω",
        r"\Omega": "Ω",
        r"\lambda": "λ",
        r"\mu": "μ",
        r"\phi": "φ",
        r"\varphi": "φ",
        r"\rho": "ρ",
        r"\tau": "τ",
        r"\leq": "≤",
        r"\le": "≤",
        r"\geq": "≥",
        r"\ge": "≥",
        r"\neq": "≠",
        r"\ne": "≠",
        r"\approx": "≈",
        r"\equiv": "≡",
        r"\times": "×",
        r"\div": "÷",
        r"\pm": "±",
        r"\mp": "∓",
        r"\cdot": "·",
        r"\infty": "∞",
        r"\rightarrow": "→",
        r"\to": "→",
        r"\leftarrow": "←",
        r"\leftrightarrow": "↔",
        r"\Rightarrow": "⇒",
        r"\Leftrightarrow": "⇔",
        r"\in": "∈",
        r"\notin": "∉",
        r"\subset": "⊂",
        r"\subseteq": "⊆",
        r"\cup": "∪",
        r"\cap": "∩",
        r"\emptyset": "∅",
        r"\forall": "∀",
        r"\exists": "∃",
        r"\partial": "∂",
        r"\nabla": "∇",
        r"\sum": "∑",
        r"\prod": "∏",
        r"\int": "∫",
        r"\left": "",
        r"\right": "",
    }
    for k, v in latex_map.items():
        text = text.replace(k, v)

    # Strip backslash from trig/log functions
    text = re.sub(
        r"\\(sin|cos|tan|cot|sec|csc|arcsin|arccos|arctan|sinh|cosh|tanh|log|ln|lim|exp)\b",
        r"\1",
        text,
    )

    # Convert common superscripts to Unicode
    sup_map = {
        "^{0}": "⁰",
        "^0": "⁰",
        "^{1}": "¹",
        "^1": "¹",
        "^{2}": "²",
        "^2": "²",
        "^{3}": "³",
        "^3": "³",
        "^{n}": "ⁿ",
        "^n": "ⁿ",
        "^{-1}": "⁻¹",
    }
    for k, v in sup_map.items():
        text = text.replace(k, v)

    # Remove all $ and $$ math delimiters
    text = text.replace("$$", "").replace("$", "")

    # Clean markdown bold/header markers so Telegram shows clean numbered sections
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

    return "\n".join(cleaned_lines)


def ensure_persian_fonts():
    for path, urls in FONT_URLS.items():
        if os.path.exists(path) and os.path.getsize(path) > 10000:
            continue
        for url in urls:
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
    reshaped = arabic_reshaper.reshape(text)
    return get_display(reshaped)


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
        if idx == 0 or stripped.startswith("📌"):
            is_heading = True
            clean_line = stripped.lstrip("📌").strip()
        elif (
            NUMBERED_HEADING_PATTERN.match(stripped)
            and len(stripped) <= 95
            and not stripped.endswith(".")
        ):
            is_heading = True
            clean_line = stripped
        elif stripped.startswith(("* ", "- ")):
            clean_line = "• " + stripped[2:].strip()
        else:
            clean_line = stripped

        if is_heading:
            pdf.ln(2.5)
            pdf.set_font("Vazir", "B", size=13 if idx > 0 else 15)
            pdf.set_text_color(20, 55, 110)
            line_h = 8.5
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

        if is_heading:
            pdf.ln(1.5)

    pdf.output(output_pdf_path)


def wait_until_file_active(uploaded_file):
    while getattr(getattr(uploaded_file, "state", None), "name", "") == "PROCESSING":
        time.sleep(3)
        uploaded_file = client.files.get(name=uploaded_file.name)
    return uploaded_file


def process_queued_session(message, prompt, task_label, pdf_filename):
    key = get_topic_key(message)
    thread_id = message.message_thread_id
    items = session_queues.get(key, [])

    if not items:
        send_status(
            message.chat.id,
            thread_id,
            "No files or links in queue for this topic. Send audio, PDF, photos, or a Google Drive link first.",
            auto_delete_seconds=12,
        )
        return

    send_status(
        message.chat.id,
        thread_id,
        f"Processing {len(items)} item(s) for {task_label}. Please wait...",
    )

    local_paths = []
    temp_dirs = []
    uploaded_files = []

    try:
        for item in items:
            if item.get("type") == "gdrive":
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

                if not downloaded_path or not os.path.exists(downloaded_path):
                    send_status(
                        message.chat.id,
                        thread_id,
                        "Error downloading from Google Drive. Make sure sharing is set to 'Anyone with the link'.",
                        auto_delete_seconds=20,
                    )
                    return

                uploaded = upload_file_with_retry(downloaded_path)
                uploaded_files.append(uploaded)

            else:
                try:
                    file_info = bot.get_file(item["file_id"])
                    downloaded = bot.download_file(file_info.file_path)
                except Exception:
                    send_status(
                        message.chat.id,
                        thread_id,
                        f"Error downloading {item['label']}. Make sure direct Telegram files are under 20 MB, or send a Google Drive link instead.",
                        auto_delete_seconds=20,
                    )
                    return

                tmp = tempfile.NamedTemporaryFile(delete=False, suffix=item["ext"])
                tmp.write(downloaded)
                tmp.close()
                local_paths.append(tmp.name)

                uploaded = upload_file_with_retry(tmp.name)
                uploaded_files.append(uploaded)

        response = generate_content_with_retry([*uploaded_files, prompt])

        raw_output = response.text or "No output generated."
        final_output = clean_math_and_markdown(raw_output)

        # Delete temporary bot status messages before posting the final output and PDF
        cleanup_status_messages(key)

        send_permanent_to_topic(message.chat.id, thread_id, final_output)

        pdf_tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
        pdf_tmp.close()
        local_paths.append(pdf_tmp.name)

        generate_rtl_pdf(final_output, pdf_tmp.name)

        first_line = next(
            (ln.lstrip("📌").strip() for ln in final_output.splitlines() if ln.strip()),
            task_label,
        )
        kwargs = {"message_thread_id": thread_id} if thread_id else {}
        with open(pdf_tmp.name, "rb") as pdf_doc:
            bot.send_document(
                message.chat.id,
                pdf_doc,
                visible_file_name=pdf_filename,
                caption=f"📄 {first_line[:180]}",
                **kwargs,
            )

        session_queues.pop(key, None)

    except Exception as exc:
        send_status(
            message.chat.id,
            thread_id,
            f"Processing failed: {exc}",
            auto_delete_seconds=25,
        )

    finally:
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


@bot.message_handler(commands=["start", "help"])
def handle_help(message):
    help_text = (
        "Ready to build your lecture notes, exam summaries, and practice quizzes.\n\n"
        "1. Send session audio, PDF, note photos, or a public Google Drive link inside this lesson topic.\n"
        "2. Send /build for a complete structured Persian lecture note + RTL PDF.\n"
        "3. Send /summary for a concise night-before-exam review + RTL PDF.\n"
        "4. Send /quiz for practice exam questions with answer key + RTL PDF.\n"
        "5. Send /clear to reset the current queue for this topic."
    )
    send_status(message.chat.id, message.message_thread_id, help_text, auto_delete_seconds=20)


@bot.message_handler(commands=["clear"])
def handle_clear(message):
    key = get_topic_key(message)
    session_queues.pop(key, None)
    send_status(
        message.chat.id,
        message.message_thread_id,
        "Queue cleared for this topic.",
        auto_delete_seconds=10,
    )


@bot.message_handler(content_types=["voice", "audio", "document", "photo"])
def handle_file(message):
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
    session_queues.setdefault(key, []).append(
        {"type": "telegram", "file_id": file_id, "ext": ext, "label": label}
    )
    count = len(session_queues[key])
    send_status(
        message.chat.id,
        message.message_thread_id,
        f"Queued: {label} (Total in queue: {count}).\n"
        "Send more files/links or tap /build, /summary, or /quiz.",
    )


@bot.message_handler(
    func=lambda m: bool(m.text) and not m.text.startswith("/"),
    content_types=["text"],
)
def handle_text(message):
    urls = GDRIVE_URL_PATTERN.findall(message.text)
    if not urls:
        return

    key = get_topic_key(message)
    for url in urls:
        session_queues.setdefault(key, []).append(
            {"type": "gdrive", "url": url, "label": "Google Drive link"}
        )

    count = len(session_queues[key])
    send_status(
        message.chat.id,
        message.message_thread_id,
        f"Queued: {len(urls)} Google Drive link(s) (Total in queue: {count}).\n"
        "Send more files/links or tap /build, /summary, or /quiz.",
    )


@bot.message_handler(commands=["build"])
def handle_build(message):
    process_queued_session(
        message,
        prompt=STUDY_NOTE_PROMPT,
        task_label="full lecture note",
        pdf_filename="Session_Note.pdf",
    )


@bot.message_handler(commands=["summary"])
def handle_summary(message):
    process_queued_session(
        message,
        prompt=EXAM_SUMMARY_PROMPT,
        task_label="exam summary",
        pdf_filename="Exam_Summary.pdf",
    )


@bot.message_handler(commands=["quiz"])
def handle_quiz(message):
    process_queued_session(
        message,
        prompt=PRACTICE_QUIZ_PROMPT,
        task_label="practice quiz",
        pdf_filename="Practice_Quiz.pdf",
    )


if __name__ == "__main__":
    threading.Thread(target=run_health_server, daemon=True).start()
    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=25)
        except Exception:
            time.sleep(5)
