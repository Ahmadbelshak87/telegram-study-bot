import os
import time
import tempfile
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
import telebot
from google import genai

BOT_TOKEN = os.environ["BOT_TOKEN"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

bot = telebot.TeleBot(BOT_TOKEN)
client = genai.Client(api_key=GEMINI_API_KEY)

# Stores queued files per (chat_id, topic_thread_id)
session_queues = {}

STUDY_NOTE_PROMPT = (
    "You are an expert academic assistant. Based strictly on the attached lecture "
    "audio, PDF, and/or handwritten note images for this single class session, write a "
    "complete, well-structured, ready-to-study lecture note in standard Persian (Farsi).\n"
    "Follow these rules strictly:\n"
    "1. Use the written notes/PDF as the primary reference for headings, structure, "
    "formulas, and exact spelling of technical terms.\n"
    "2. Integrate all verbal explanations, examples, and reasoning from the lecture audio "
    "directly under their corresponding sections.\n"
    "3. Do not omit any extra point or example mentioned in the audio that is missing from "
    "the written notes; label such additions with [نکته تکمیلی]. Mark anything the instructor "
    "emphasized for exams with [تأکید استاد].\n"
    "4. Remove filler words, off-topic remarks, and repetitions. If any part of the audio "
    "is unclear, do not guess—mark it as [نامفهوم].\n"
    "5. Keep technical English terms alongside their Persian translations where appropriate."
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


def send_to_topic(chat_id, thread_id, text):
    kwargs = {"message_thread_id": thread_id} if thread_id else {}
    max_len = 4000
    for i in range(0, len(text), max_len):
        bot.send_message(chat_id, text[i : i + max_len], **kwargs)


@bot.message_handler(commands=["start", "help"])
def handle_help(message):
    thread_id = message.message_thread_id
    help_text = (
        "Ready to build your lecture notes.\n\n"
        "1. Send the session audio, PDF, or note photos inside this lesson topic.\n"
        "2. Send /build to combine all queued files into one structured Persian note.\n"
        "3. Send /clear to reset the current queue for this topic."
    )
    send_to_topic(message.chat.id, thread_id, help_text)


@bot.message_handler(commands=["clear"])
def handle_clear(message):
    key = get_topic_key(message)
    session_queues.pop(key, None)
    send_to_topic(message.chat.id, message.message_thread_id, "Queue cleared for this topic.")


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
        {"file_id": file_id, "ext": ext, "label": label}
    )
    count = len(session_queues[key])
    send_to_topic(
        message.chat.id,
        message.message_thread_id,
        f"Queued: {label} (Total in queue: {count}).\nSend more files or tap /build to generate the note.",
    )


@bot.message_handler(commands=["build"])
def handle_build(message):
    key = get_topic_key(message)
    thread_id = message.message_thread_id
    items = session_queues.get(key, [])

    if not items:
        send_to_topic(
            message.chat.id,
            thread_id,
            "No files in queue for this topic. Send audio, PDF, or photos first.",
        )
        return

    send_to_topic(
        message.chat.id,
        thread_id,
        f"Processing {len(items)} file(s) with Gemini. Please wait...",
    )

    local_paths = []
    uploaded_files = []

    try:
        for item in items:
            try:
                file_info = bot.get_file(item["file_id"])
                downloaded = bot.download_file(file_info.file_path)
            except Exception:
                send_to_topic(
                    message.chat.id,
                    thread_id,
                    f"Error downloading {item['label']}. Make sure the file is under 20 MB.",
                )
                return

            tmp = tempfile.NamedTemporaryFile(delete=False, suffix=item["ext"])
            tmp.write(downloaded)
            tmp.close()
            local_paths.append(tmp.name)

            uploaded = client.files.upload(file=tmp.name)
            uploaded_files.append(uploaded)

        response = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=[*uploaded_files, STUDY_NOTE_PROMPT],
        )

        final_note = response.text or "No output generated."
        send_to_topic(message.chat.id, thread_id, final_note)

        # Send downloadable archive file in the same topic
        note_tmp = tempfile.NamedTemporaryFile(
            delete=False, suffix=".txt", mode="w", encoding="utf-8"
        )
        note_tmp.write(final_note)
        note_tmp.close()
        local_paths.append(note_tmp.name)

        kwargs = {"message_thread_id": thread_id} if thread_id else {}
        with open(note_tmp.name, "rb") as doc:
            bot.send_document(
                message.chat.id,
                doc,
                visible_file_name="Session_Note.txt",
                caption="Archived study note file",
                **kwargs,
            )

        session_queues.pop(key, None)

    except Exception as exc:
        send_to_topic(message.chat.id, thread_id, f"Processing failed: {exc}")

    finally:
        for path in local_paths:
            if os.path.exists(path):
                os.remove(path)
        for uf in uploaded_files:
            try:
                client.files.delete(name=uf.name)
            except Exception:
                pass


if __name__ == "__main__":
    threading.Thread(target=run_health_server, daemon=True).start()
    while True:
        try:
            bot.infinity_polling(timeout=30, long_polling_timeout=25)
        except Exception:
            time.sleep(5)
          
