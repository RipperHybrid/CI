from script.common import *


def encode_multipart(fields, files):
    boundary = f"----ReleasePy{uuid.uuid4().hex}"
    chunks = []
    for name, value in fields:
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")
    for name, file_path in files:
        filename = os.path.basename(file_path)
        ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {ctype}\r\n\r\n".encode("utf-8"))
        with open(file_path, "rb") as handle:
            chunks.append(handle.read())
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(chunks)
    return body, f"multipart/form-data; boundary={boundary}"


def telegram_api_call(bot_token, method, json_payload=None, fields=None, files=None, label=None, timeout=120):
    op = label or method
    url = f"https://api.telegram.org/bot{bot_token}/{method}"
    if json_payload is not None:
        data = json.dumps(json_payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
    else:
        data, content_type = encode_multipart(fields or [], files or [])
        headers = {"Content-Type": content_type}

    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    raw = ""
    http_status = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            http_status = resp.status
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        http_status = exc.code
        raw = exc.read().decode("utf-8", errors="replace")
    except Exception as exc:
        detail = redact_text(exc)
        print(f"{op} request failed: {detail}", file=sys.stderr)
        return False, detail

    try:
        parsed = json.loads(raw)
        ok = parsed.get("ok") is True
        description = redact_text(parsed.get("description") or "")
        error_code = str(parsed.get("error_code") or "")
    except Exception as exc:
        ok = False
        error_code = str(http_status or "n/a")
        description = f"invalid Telegram response: {exc}"
        preview = redact_text(raw)[:120].replace("\r", "\\r").replace("\n", "\\n")
        print(f"{op} invalid response preview: {preview}", file=sys.stderr)

    if ok:
        print(f"{op} ok")
    else:
        print(f"{op} http={http_status} error_code={error_code or 'n/a'}", file=sys.stderr)
        print(f"::warning::{op} description: {description or 'no description'}")
    return ok, description


def telegram_send_message(bot_token, chat_id, text, keyboard=None):
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if keyboard:
        payload["reply_markup"] = keyboard
    return telegram_api_call(bot_token, "sendMessage", json_payload=payload, label="sendMessage")


def telegram_send_photo(bot_token, chat_id, photo_path, caption, keyboard=None):
    fields = [
        ("chat_id", chat_id),
        ("caption", caption),
        ("parse_mode", "HTML"),
    ]
    if keyboard:
        fields.append(("reply_markup", json.dumps(keyboard)))
    return telegram_api_call(
        bot_token,
        "sendPhoto",
        fields=fields,
        files=[("photo", photo_path)],
        label="sendPhoto",
    )


def telegram_send_document(bot_token, chat_id, doc_path, caption, keyboard=None):
    fields = [
        ("chat_id", chat_id),
        ("caption", caption),
        ("parse_mode", "HTML"),
    ]
    if keyboard:
        fields.append(("reply_markup", json.dumps(keyboard)))
    return telegram_api_call(
        bot_token,
        "sendDocument",
        fields=fields,
        files=[("document", doc_path)],
        label="sendDocument",
        timeout=300,
    )


def telegram_send_large_document_telethon(bot_token, chat_id, doc_path, caption, keyboard=None):
    api_id_raw = os.environ.get("API_ID", "").strip()
    api_hash = os.environ.get("API_HASH", "").strip()
    if not api_id_raw or not api_hash:
        return False, "file exceeds 49 MB Bot API limit and API_ID/API_HASH are not set"
    try:
        from telethon import Button, TelegramClient
        from telethon.sessions import MemorySession
    except ImportError:
        return False, "file exceeds 49 MB Bot API limit and telethon is not installed"

    target = int(chat_id) if re.fullmatch(r"-?\d+", str(chat_id).strip()) else str(chat_id).strip()
    buttons = None
    if keyboard and keyboard.get("inline_keyboard"):
        buttons = [
            [Button.url(btn["text"], btn["url"]) for btn in row]
            for row in keyboard["inline_keyboard"]
        ]

    async def runner():
        client = TelegramClient(MemorySession(), int(api_id_raw), api_hash)
        await client.start(bot_token=bot_token)
        try:
            await client.send_file(
                target,
                doc_path,
                caption=caption,
                parse_mode="html",
                force_document=True,
                buttons=buttons,
            )
        finally:
            await client.disconnect()

    try:
        asyncio.run(runner())
        print("sendDocument (telethon) ok")
        return True, ""
    except Exception as exc:
        detail = redact_text(exc)
        print(f"sendDocument (telethon) failed: {detail}", file=sys.stderr)
        return False, detail


