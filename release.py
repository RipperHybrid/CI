#!/usr/bin/env python3
import argparse
import asyncio
import html
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone


TELEGRAM_DOC_LIMIT = 49 * 1024 * 1024
TELEGRAM_CAPTION_LIMIT = 1024
TELEGRAM_MESSAGE_LIMIT = 4096

DEFAULT_CONFIG_PATHS = (
    ".github/resources/release.json",
)
DEFAULT_BANNER_PATHS = (
    ".github/resources/banner.png",
    ".github/resources/banner.jpg",
    ".github/resources/banner.jpeg",
    ".github/resources/banner.webp",
)
DEFAULT_CHANGELOG_PATHS = (
    "CHANGELOG.md",
    "changelog.md",
)

DEFAULT_BUTTONS = [
    [
        {"text": "Release", "url": "{release_url}", "when": "has_release"},
        {"text": "Logs", "url": "{logs_url}", "when": "has_logs"},
    ],
    [
        {"text": "Commit", "url": "{commit_url}", "when": "has_commit"},
        {"text": "Repo", "url": "{repo_url}"},
    ],
]

DEFAULT_META_FIELDS = [
    {"label": "Repo", "value": "{repo_name} [{branch}]"},
    {"label": "Version", "value": "{version}"},
    {"label": "Build", "value": "{build_label}"},
    {"label": "Commit", "value": "{commit_short} (#{commit_no})"},
    {"label": "Build Time", "value": "{runtime}"},
]

DEFAULT_NOTES_TEMPLATE = (
    "{body}\n\n"
    "---\n"
    "- **Repo:** {source_repo} (`{branch}`)\n"
    "- **Build:** {build_label}\n"
    "- **Version:** `{version}`\n"
    "- **Commit:** `{commit_short}` (#{commit_no})\n"
    "- **Build Time:** {runtime}\n"
)


class SafeFormatDict(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def run_git(args, cwd=None):
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return ""


def slugify(value):
    out = []
    prev_dash = False
    for ch in str(value):
        if ch.isalnum():
            out.append(ch)
            prev_dash = False
        elif not prev_dash:
            out.append("-")
            prev_dash = True
    return "".join(out).strip("-") or "build"


def tag_safe(value):
    out = []
    for ch in str(value):
        if ch.isalnum() or ch in "._-":
            out.append(ch)
        else:
            out.append("-")
    return "".join(out).strip("-.")


def html_escape(value, quote=False):
    return html.escape(str(value), quote=quote)


def ist_now():
    return datetime.now(timezone(timedelta(hours=5, minutes=30)))


def ist_version_code():
    now = ist_now()
    hour12 = now.hour % 12 or 12
    return f"{hour12:02d}{now.minute:02d}{now.day:02d}"


def gh_output(key, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if not path:
        return
    text = str(value).replace("\r", " ").replace("\n", " ")
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(f"{key}={text}\n")


CONFIG_ALIASES = (
    ("title", "title_template"),
    ("tag", "tag_template"),
    ("filename", "filename_template"),
    ("notes", "notes_template"),
    ("tg", "tg_template"),
    ("body", "body_source"),
    ("changelog", "changelog_file"),
    ("telegram", "telegram_mode"),
    ("chat", "chat_env"),
    ("gitlab", "gitlab_repo"),
    ("meta", "meta_fields"),
    ("version", "version_source"),
    ("patch_prop", "patch_module_prop"),
)


def normalize_meta_fields(raw):
    if isinstance(raw, dict):
        return [{"label": str(k).strip(), "value": str(v).strip()} for k, v in raw.items() if str(k).strip()]
    if not isinstance(raw, list):
        return raw
    normalized = []
    for entry in raw:
        if isinstance(entry, dict):
            normalized.append(entry)
        elif isinstance(entry, str) and "=" in entry:
            label, value = entry.split("=", 1)
            if label.strip():
                normalized.append({"label": label.strip(), "value": value.strip()})
    return normalized


def normalize_buttons(raw):
    if not isinstance(raw, list):
        return raw
    rows = []
    for entry in raw:
        if isinstance(entry, str):
            row = []
            for part in entry.split("|"):
                part = part.strip()
                if "=" not in part:
                    continue
                text, url = part.split("=", 1)
                if text.strip() and url.strip():
                    row.append({"text": text.strip(), "url": url.strip()})
            if row:
                rows.append(row)
        elif isinstance(entry, list):
            row = []
            for btn in entry:
                if isinstance(btn, dict):
                    row.append(btn)
                elif isinstance(btn, str) and "=" in btn:
                    text, url = btn.split("=", 1)
                    if text.strip() and url.strip():
                        row.append({"text": text.strip(), "url": url.strip()})
            if row:
                rows.append(row)
    return rows


def normalize_config(raw):
    if not isinstance(raw, dict):
        return {}
    cfg = dict(raw)
    for short_key, full_key in CONFIG_ALIASES:
        if short_key in cfg and full_key not in cfg:
            cfg[full_key] = cfg[short_key]
    if "meta_fields" in cfg:
        cfg["meta_fields"] = normalize_meta_fields(cfg["meta_fields"])
    if "buttons" in cfg:
        cfg["buttons"] = normalize_buttons(cfg["buttons"])
    return cfg


def load_json(path):
    if not path or not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        print(f"warning: failed to parse JSON {path}: {exc}", file=sys.stderr)
        return {}


def read_text(path):
    if not path or not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return handle.read()
    except Exception as exc:
        print(f"warning: failed to read {path}: {exc}", file=sys.stderr)
        return ""


def read_module_name(prop_path):
    for line in read_text(prop_path).splitlines():
        if line.startswith("name="):
            return line.split("=", 1)[1].strip()
    return ""


def patch_module_prop(prop_path, version, version_code):
    content = read_text(prop_path)
    if not content:
        return
    out = []
    saw_version = False
    saw_code = False
    for line in content.splitlines():
        if line.startswith("version="):
            out.append(f"version={version}")
            saw_version = True
        elif line.startswith("versionCode="):
            out.append(f"versionCode={version_code}")
            saw_code = True
        else:
            out.append(line)
    if not saw_version:
        out.append(f"version={version}")
    if not saw_code:
        out.append(f"versionCode={version_code}")
    with open(prop_path, "w", encoding="utf-8") as handle:
        handle.write("\n".join(out) + "\n")


def find_first_existing(candidates, base_dir="."):
    for item in candidates:
        if not item:
            continue
        path = item if os.path.isabs(item) else os.path.join(base_dir, item)
        if os.path.isfile(path):
            return path
    return ""


def resolve_file_candidate(path, search_dirs):
    if not path:
        return ""
    if os.path.isfile(path):
        return path
    base = os.path.basename(path)
    for directory in search_dirs:
        if not directory:
            continue
        direct = os.path.join(directory, path)
        if os.path.isfile(direct):
            return direct
        flat = os.path.join(directory, base)
        if os.path.isfile(flat):
            return flat
    return ""


def copy_to_bundle(src_path, bundle_dir, target_name=None):
    if not src_path or not os.path.isfile(src_path) or not bundle_dir:
        return ""
    os.makedirs(bundle_dir, exist_ok=True)
    name = target_name or os.path.basename(src_path)
    dst_path = os.path.join(bundle_dir, name)
    if os.path.abspath(src_path) != os.path.abspath(dst_path):
        shutil.copy2(src_path, dst_path)
    return name


def redact_text(text):
    value = str(text or "")
    value = re.sub(r"api\.telegram\.org/bot[^/\s\"']+", "api.telegram.org/bot<redacted>", value)
    for env_key in ("BOT_TOKEN", "CHAT_ID", "API_ID", "API_HASH", "GH_TOKEN"):
        secret = os.environ.get(env_key, "").strip()
        if secret and len(secret) >= 4:
            value = value.replace(secret, "<redacted>")
    return value


def redact_command(cmd):
    return " ".join(redact_text(part) for part in cmd)


def run_report(cmd, label):
    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
    except Exception as exc:
        print(f"{label} raised: {redact_text(exc)}", file=sys.stderr)
        return subprocess.CompletedProcess(cmd, 1, "", str(exc))
    if result.returncode != 0:
        print(f"{label} failed: {redact_command(cmd)}", file=sys.stderr)
        if result.stderr:
            print(redact_text(result.stderr.strip()), file=sys.stderr)
    return result


def retry_command(cmd, label, attempts=3, delay=5):
    result = None
    for attempt in range(1, attempts + 1):
        result = run_report(cmd, f"{label} attempt {attempt}/{attempts}")
        if result.returncode == 0:
            return result
        if attempt < attempts:
            time.sleep(delay)
    return result


def build_label(tag, config=None):
    override = str((config or {}).get("build_label_override") or "").strip()
    if override:
        return override
    key = (tag or "dev").strip().lower()
    labels = (config or {}).get("build_labels")
    if isinstance(labels, dict) and key in labels:
        return str(labels[key])
    if key == "release":
        return "Release"
    if key == "dev":
        return "Dev"
    return (tag or "Dev").strip()


def format_template(template, values, escape_html=False):
    if not template:
        return ""
    if escape_html:
        safe_values = {
            key: html_escape(val) if isinstance(val, str) else val
            for key, val in values.items()
        }
    else:
        safe_values = values
    return str(template).format_map(SafeFormatDict(safe_values))


def extract_latest_changelog(raw_text):
    lines = raw_text.splitlines()
    if not lines:
        return ""
    heading_indices = []
    in_code = False
    for idx, line in enumerate(lines):
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        match = re.match(r"^(#{1,3})\s+(.+)$", line.strip())
        if match:
            heading_indices.append((idx, len(match.group(1)), match.group(2).strip()))

    top_level = None
    for idx, level, text in heading_indices:
        if level == 2 or (level == 1 and re.search(r"v?\d+\.\d+|release|version|unreleased", text, re.I)):
            top_level = (idx, level)
            break
    if top_level is None:
        return raw_text.strip()

    start_idx, start_level = top_level
    end_idx = len(lines)
    for idx, level, _ in heading_indices:
        if idx <= start_idx:
            continue
        if level <= start_level:
            end_idx = idx
            break
    chunk = lines[start_idx:end_idx]
    return "\n".join(chunk).strip()


def normalize_bullet(line):
    match = re.match(r"^([ \t]*)[-*+]\s+(.*)$", line.rstrip())
    if not match:
        return line.rstrip()
    indent = "  " if len(match.group(1).expandtabs(2)) >= 2 else ""
    return f"{indent}\u2022 {match.group(2)}"


def parse_markdown_line(raw_line):
    stripped = raw_line.rstrip()
    heading = re.match(r"^(#{1,6})\s+(.*)$", stripped)
    if heading:
        text = heading.group(2).strip()
        return html_escape(text), text, len(heading.group(1))
    line = normalize_bullet(stripped)
    plain = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1", line)
    plain = re.sub(r"\*\*([^*]+)\*\*", r"\1", plain).replace("`", "")
    parts = re.split(r"(`[^`]+`|\[[^\]]+\]\(https?://[^)]+\))", line)
    rendered = []
    for part in parts:
        if part.startswith("`") and part.endswith("`") and len(part) >= 2:
            rendered.append(f"<code>{html_escape(part[1:-1])}</code>")
            continue
        link_match = re.fullmatch(r"\[([^\]]+)\]\((https?://[^)]+)\)", part)
        if link_match:
            label = html_escape(link_match.group(1))
            href = html_escape(link_match.group(2), quote=True)
            rendered.append(f'<a href="{href}">{label}</a>')
            continue
        escaped = html_escape(part)
        escaped = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", escaped)
        rendered.append(escaped)
    return "".join(rendered), plain, 0


def parse_markdown_sections(title, raw_lines):
    intro = []
    sections = []
    current_heading = None
    current_items = []
    started = False
    in_code = False
    code_lines = []

    def flush_section():
        if current_heading is not None and current_items:
            sections.append((current_heading, list(current_items)))

    def append_item(item):
        if current_heading is None:
            intro.append(item)
        else:
            current_items.append(item)

    for raw in raw_lines:
        stripped = raw.strip()
        if stripped.startswith("```"):
            if in_code:
                code_text = "\n".join(code_lines)
                if code_text.strip():
                    append_item((f"<pre>{html_escape(code_text)}</pre>", code_text, True))
                code_lines = []
                in_code = False
            else:
                in_code = True
                started = True
            continue
        if in_code:
            code_lines.append(raw.rstrip())
            continue
        if re.fullmatch(r"[-*_]{3,}", stripped):
            if started and (intro or sections or current_items):
                break
            continue

        html_line, plain_line, level = parse_markdown_line(raw)
        if not started:
            if not plain_line.strip():
                continue
            if level > 0 and (level == 1 or plain_line.strip() == title):
                started = True
                continue
        started = True

        if level > 0:
            flush_section()
            current_heading = plain_line.strip()
            current_items = []
            continue
        if not plain_line.strip():
            continue
        append_item((html_line, plain_line, False))

    if in_code and code_lines:
        code_text = "\n".join(code_lines)
        if code_text.strip():
            append_item((f"<pre>{html_escape(code_text)}</pre>", code_text, True))

    flush_section()
    return intro, sections


def visible_text_length(markup):
    stripped = re.sub(r"<[^>]+>", "", markup)
    return len(html.unescape(stripped))


def render_telegram_html(
    title,
    meta_pairs,
    body_text,
    footer_label="",
    footer_url="",
    limit=TELEGRAM_CAPTION_LIMIT,
    show_title=True,
    truncate_mode="smart",
):
    meta_html = []
    meta_plain = []
    for label, value in meta_pairs:
        clean_label = str(label).strip()
        clean_value = str(value).strip()
        if not clean_label or not clean_value:
            continue
        meta_plain.append(f"\u2022 {clean_label}: {clean_value}")
        meta_html.append(f"\u2022 {html_escape(clean_label)}: <code>{html_escape(clean_value)}</code>")

    header_parts_html = []
    header_parts_plain = []
    if show_title and str(title).strip():
        header_parts_html.append(f"<b>{html_escape(title)}</b>")
        header_parts_plain.append(str(title))
    if meta_html:
        header_parts_html.append("<blockquote>" + "\n".join(meta_html) + "</blockquote>")
        header_parts_plain.append("\n".join(meta_plain))
    header_html = "\n".join(header_parts_html)
    header_plain = "\n".join(header_parts_plain)

    footer_html = ""
    footer_plain = ""
    if footer_label:
        if footer_url:
            footer_html = f'\n\n<a href="{html_escape(footer_url, quote=True)}">{html_escape(footer_label)}</a>'
        else:
            footer_html = f"\n\n{html_escape(footer_label)}"
        footer_plain = f"\n\n{footer_label}"

    budget = max(0, limit - len(footer_plain))
    blocks = [header_html] if header_html else []
    total_plain = len(header_plain)
    truncated = False

    if truncate_mode == "char" and body_text:
        clean_body = body_text.strip()
        sep_cost = 2 if header_plain else 0
        avail = budget - total_plain - sep_cost
        if avail > 0:
            if len(clean_body) > avail:
                cut = clean_body[: max(0, avail - 3)].rstrip(" \t\n\r#.,*-:")
                blocks.append(html_escape(cut + "..."))
                truncated = True
            else:
                blocks.append(html_escape(clean_body))
        elif clean_body:
            truncated = True
    else:
        raw_lines = (body_text or "").splitlines()
        intro, sections = parse_markdown_sections(title, raw_lines)

        if intro:
            has_bullet = any(plain.lstrip().startswith("\u2022 ") for _, plain, is_code in intro if not is_code)
            all_plain = all(not is_code for _, _, is_code in intro)
            wrap_intro = all_plain and (has_bullet or len(intro) >= 1) and not sections
            intro_parts = []
            intro_count = 0
            for html_line, plain_line, is_code in intro:
                if intro_count:
                    add = len(plain_line) + 1
                else:
                    add = len(plain_line) + (2 if header_plain else 0)
                if total_plain + add > budget:
                    truncated = True
                    break
                intro_parts.append((html_line, is_code))
                total_plain += add
                intro_count += 1
            if intro_parts:
                if wrap_intro:
                    blocks.append("<blockquote>" + "\n".join(item for item, _ in intro_parts) + "</blockquote>")
                else:
                    rendered = []
                    quote_buf = []
                    for html_line, is_code in intro_parts:
                        if is_code:
                            if quote_buf:
                                rendered.append("<blockquote>" + "\n".join(quote_buf) + "</blockquote>")
                                quote_buf = []
                            rendered.append(html_line)
                        else:
                            quote_buf.append(html_line)
                    if quote_buf:
                        rendered.append("<blockquote>" + "\n".join(quote_buf) + "</blockquote>")
                    blocks.append("\n".join(rendered))

        if not truncated:
            for heading, items in sections:
                head_cost = len(heading) + (3 if blocks else 1)
                fitted = []
                for html_line, plain_line, is_code in items:
                    line_cost = len(plain_line) + 1
                    cost = (head_cost + line_cost) if not fitted else line_cost
                    if total_plain + cost > budget:
                        truncated = True
                        break
                    fitted.append((html_line, is_code))
                    total_plain += cost
                if fitted:
                    parts = [f"<b>{html_escape(heading)}</b>"]
                    quote_buf = []
                    for html_line, is_code in fitted:
                        if is_code:
                            if quote_buf:
                                parts.append("<blockquote>" + "\n".join(quote_buf) + "</blockquote>")
                                quote_buf = []
                            parts.append(html_line)
                        else:
                            quote_buf.append(html_line)
                    if quote_buf:
                        parts.append("<blockquote>" + "\n".join(quote_buf) + "</blockquote>")
                    blocks.append("\n".join(parts))
                if truncated:
                    break

    caption = "\n\n".join(blocks).rstrip()
    if truncated and footer_html:
        if visible_text_length(caption + footer_html) <= limit:
            caption += footer_html
    elif visible_text_length(caption) > limit:
        plain_base = (header_plain or body_text or "")[: max(0, limit - 3)] + "..."
        caption = html_escape(plain_base)
    return caption


def check_condition(when, context):
    if not when:
        return True
    cond = str(when).strip().lower()
    if cond == "always":
        return True
    if cond == "success":
        return context.get("status") == "success"
    if cond == "failure":
        return context.get("status") != "success"
    if cond == "release":
        return context.get("tag", "").lower() == "release"
    if cond == "dev":
        return context.get("tag", "").lower() != "release"
    if cond == "has_release":
        return bool(context.get("release_url"))
    if cond == "has_logs":
        return bool(context.get("logs_url"))
    if cond == "has_commit":
        return bool(context.get("commit_url"))
    if cond == "has_gitlab":
        return bool(context.get("gitlab_release_url") or context.get("gitlab_url"))
    if cond == "has_changelog":
        return bool(context.get("changelog_url"))
    if cond.startswith("var:"):
        key = cond.split(":", 1)[1].strip()
        return bool(context.get(key))
    return bool(context.get(cond))


def resolve_meta_fields(config, values):
    raw_fields = config.get("meta_fields")
    if not isinstance(raw_fields, list):
        raw_fields = DEFAULT_META_FIELDS
    pairs = []
    for entry in raw_fields:
        if not isinstance(entry, dict):
            continue
        if not check_condition(entry.get("when"), values):
            continue
        label = format_template(entry.get("label", ""), values)
        val = format_template(entry.get("value", ""), values)
        if label.strip() and val.strip():
            pairs.append((label.strip(), val.strip()))
    return pairs


def resolve_buttons(button_spec, values):
    rows_raw = []
    if isinstance(button_spec, dict):
        rows_raw = button_spec.get("inline_keyboard") or []
    elif isinstance(button_spec, list):
        rows_raw = button_spec
    if not rows_raw:
        rows_raw = DEFAULT_BUTTONS

    rows = []
    for row in rows_raw:
        if not isinstance(row, list):
            continue
        built_row = []
        for btn in row:
            if not isinstance(btn, dict):
                continue
            if not check_condition(btn.get("when"), values):
                continue
            url = format_template(btn.get("url", ""), values).strip()
            text = format_template(btn.get("text", ""), values).strip()
            if not url or not text:
                continue
            if "{" in url and "}" in url:
                continue
            built_row.append({"text": text, "url": url})
        if built_row:
            rows.append(built_row)
    return {"inline_keyboard": rows} if rows else None


def resolve_body_source(source, config, values, search_dirs, prefer_notes=False):
    mode = (source or "").strip()
    if not mode:
        mode = "commit"

    lower = mode.lower()
    if lower == "none":
        return ""

    changelog_latest = bool(config.get("changelog_latest", True))
    commit_msg = str(values.get("commit_msg") or "").strip()

    def load_changelog():
        cfg_file = config.get("changelog_file") or ""
        candidates = [cfg_file] if cfg_file else list(DEFAULT_CHANGELOG_PATHS)
        for cand in candidates:
            path = resolve_file_candidate(cand, search_dirs)
            if path:
                text = read_text(path).strip()
                if text:
                    return extract_latest_changelog(text) if changelog_latest else text
        return ""

    def load_named_file(file_ref):
        path = resolve_file_candidate(file_ref, search_dirs)
        if not path:
            print(f"warning: body source file not found: {file_ref}", file=sys.stderr)
            return ""
        return read_text(path).strip()

    if lower == "commit":
        return commit_msg
    if lower == "changelog":
        return load_changelog() or commit_msg
    if lower == "both":
        changelog = load_changelog()
        parts = []
        if changelog:
            parts.append(changelog)
        if commit_msg:
            parts.append(f"## Commit\n{commit_msg}")
        return "\n\n".join(parts)
    if lower.startswith("file:"):
        file_ref = mode.split(":", 1)[1].strip()
        return load_named_file(file_ref) or commit_msg
    if lower == "template":
        tpl = config.get("notes_template" if prefer_notes else "tg_template") or ""
        return format_template(tpl, values).strip()
    return mode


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


def inspect_release(tag, source_repo):
    cmd = ["gh", "release", "view", tag, "--repo", source_repo, "--json", "name,tagName"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
    except Exception as exc:
        print(f"release view raised: {redact_text(exc)}", file=sys.stderr)
        return {}
    if result.returncode == 0:
        try:
            return json.loads(result.stdout or "{}")
        except Exception as exc:
            print(f"release view parse failed: {exc}", file=sys.stderr)
            return {}
    detail = (result.stderr or result.stdout or "").strip()
    lower = detail.lower()
    if "not found" in lower or "could not resolve" in lower or "no release" in lower:
        return None
    print(f"release view failed: {redact_command(cmd)}", file=sys.stderr)
    if detail:
        print(redact_text(detail), file=sys.stderr)
    return {}


def parse_kv_pairs(items):
    parsed = {}
    for entry in items or []:
        if "=" not in entry:
            continue
        key, val = entry.split("=", 1)
        key = key.strip()
        if key:
            parsed[key] = val.strip()
    return parsed


def parse_meta_fields_flags(items):
    fields = []
    for entry in items or []:
        if "=" not in entry:
            continue
        label, value = entry.split("=", 1)
        label = label.strip()
        value = value.strip()
        if label:
            fields.append({"label": label, "value": value})
    return fields


def parse_button_row_flags(items):
    rows = []
    for row_str in items or []:
        row = []
        for part in row_str.split("|"):
            part = part.strip()
            if "=" not in part:
                continue
            text, url = part.split("=", 1)
            text = text.strip()
            url = url.strip()
            if text and url:
                row.append({"text": text, "url": url})
        if row:
            rows.append(row)
    return rows


def collect_cli_overrides(args):
    overrides = {}
    mapping = (
        ("title_template", "title_template"),
        ("tag_template", "tag_template"),
        ("filename_template", "filename_template"),
        ("notes_template", "notes_template"),
        ("tg_template", "tg_template"),
        ("changelog_file", "changelog_file"),
        ("edit_footer", "edit_footer"),
        ("truncate_mode", "truncate_mode"),
        ("footer_label", "footer_label"),
        ("footer_url", "footer_url"),
        ("gitlab_repo", "gitlab_repo"),
        ("chat_env", "chat_env"),
        ("body_source", "tg_source"),
        ("notes_source", "notes_source"),
        ("telegram_mode", "telegram_mode"),
        ("on_tag_exists", "on_tag_exists"),
        ("banner", "banner"),
    )
    for attr, key in mapping:
        val = getattr(args, attr, None)
        if val is not None and val != "":
            if key == "on_tag_exists" and str(val).strip().lower() == "auto":
                continue
            overrides[key] = val

    if getattr(args, "changelog_latest", None) is not None:
        overrides["changelog_latest"] = bool(args.changelog_latest)
    if getattr(args, "show_title", None) is not None:
        overrides["show_title"] = bool(args.show_title)
    if getattr(args, "notify_on_skip", None) is not None:
        overrides["notify_on_skip"] = bool(args.notify_on_skip)
    if getattr(args, "skip_release", False):
        overrides["github_release"] = False
    if getattr(args, "no_meta", False):
        overrides["meta_fields"] = []
    elif getattr(args, "meta_fields_json", ""):
        try:
            parsed = json.loads(args.meta_fields_json)
            if isinstance(parsed, list):
                overrides["meta_fields"] = parsed
        except Exception as exc:
            print(f"warning: invalid --meta-fields-json: {exc}", file=sys.stderr)
    elif getattr(args, "meta_field", None):
        parsed_fields = parse_meta_fields_flags(args.meta_field)
        if parsed_fields:
            overrides["meta_fields"] = parsed_fields

    if getattr(args, "buttons", ""):
        try:
            overrides["buttons"] = json.loads(args.buttons)
        except Exception as exc:
            print(f"warning: invalid --buttons JSON: {exc}", file=sys.stderr)
    elif getattr(args, "button", None):
        parsed_rows = parse_button_row_flags(args.button)
        if parsed_rows:
            overrides["buttons"] = parsed_rows

    if getattr(args, "build_label", ""):
        overrides["build_label_override"] = args.build_label.strip()
    return overrides


def resolve_chat_id(config):
    direct = os.environ.get("CHAT_ID", "").strip()
    if direct:
        return direct
    test_id = os.environ.get("TEST_CHAT_ID", "").strip() or os.environ.get("TEST_BUILDS", "").strip()
    main_id = os.environ.get("MAIN_CHAT_ID", "").strip() or os.environ.get("MAIN_BUILDS", "").strip()
    target = os.environ.get("CHAT_TARGET", "auto").strip().lower()
    if target == "main":
        if main_id:
            return main_id
        if test_id:
            print("warning: MAIN_BUILDS is empty; falling back to TEST_BUILDS", file=sys.stderr)
        return test_id
    if target == "test":
        return test_id
    cfg_env = str((config or {}).get("chat_env") or "TEST_BUILDS").strip().lower()
    if cfg_env in ("main", "main_builds") and main_id:
        return main_id
    return test_id or main_id


def resolve_version_from_source(version_source, module_prop):
    source = (version_source or "git").strip()
    if not source or source.lower() == "git":
        return "", ""
    if source.lower() == "module.prop":
        if not module_prop or not os.path.isfile(module_prop):
            return "", ""
        ver = ""
        code = ""
        for line in read_text(module_prop).splitlines():
            if line.startswith("version="):
                ver = line.split("=", 1)[1].strip()
            elif line.startswith("versionCode="):
                code = line.split("=", 1)[1].strip()
        return ver, code
    if source.lower().startswith("json:"):
        json_path = source.split(":", 1)[1].strip()
        data = load_json(json_path)
        ver = str(data.get("version") or "").strip()
        code = str(data.get("versionCode") or data.get("version_code") or "").strip()
        return ver, code
    return "", ""


def cmd_metadata(args):
    run_number = os.environ.get("GITHUB_RUN_NUMBER", "0")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
    commit_hash = run_git(["rev-parse", "HEAD"])
    commit_short = run_git(["rev-parse", "--short", "HEAD"])
    commit_count = run_git(["rev-list", "--count", "HEAD"])
    if not commit_count.isdigit():
        commit_count = run_number
    commit_msg = run_git(["log", "-1", "--pretty=%B"])

    config_path = args.config or find_first_existing(DEFAULT_CONFIG_PATHS)
    config = normalize_config(load_json(config_path))
    meta_overrides = collect_cli_overrides(args)
    if meta_overrides:
        config = dict(config)
        config.update(meta_overrides)

    branch = (args.branch or os.environ.get("TARGET_BRANCH", "")).strip()
    branch_tip = ""
    if branch:
        ls_out = run_git(["ls-remote", "origin", f"refs/heads/{branch}"])
        if ls_out:
            branch_tip = ls_out.split()[0]

    target_commit = (args.target_commit or os.environ.get("TARGET_COMMIT", "")).strip()
    is_sha_build = bool(
        (branch_tip and commit_hash and branch_tip != commit_hash)
        or (target_commit and commit_hash and target_commit != commit_hash and not commit_hash.startswith(target_commit))
    )

    version_source = (args.version_source or str(config.get("version_source") or "git")).strip()
    src_ver, src_code = resolve_version_from_source(version_source, args.module_prop)

    if args.version:
        version = args.version.strip()
    elif src_ver:
        version = src_ver
    elif is_sha_build:
        version = f"P{max(0, int(commit_count) - 1)}"
    else:
        version = f"C{commit_count}"

    version_code = src_code or ist_version_code()

    prefix = args.prefix.strip() or str(config.get("name") or "").strip()
    if not prefix and args.module_prop and os.path.isfile(args.module_prop):
        module_name = read_module_name(args.module_prop)
        prefix = slugify(module_name) if module_name else ""
    source_repo = (args.source_repo or os.environ.get("SOURCE_REPO", "")).strip()
    if not prefix and source_repo:
        prefix = source_repo.split("/", 1)[-1]
    if not prefix:
        prefix = "build"

    if args.patch_module_prop is not None:
        should_patch_prop = bool(args.module_prop and os.path.isfile(args.module_prop) and args.patch_module_prop)
    else:
        should_patch_prop = bool(
            args.module_prop
            and os.path.isfile(args.module_prop)
            and config.get("patch_module_prop", version_source.lower() == "git")
        )
    if should_patch_prop:
        patch_module_prop(args.module_prop, version, version_code)

    filename = ""
    if not args.no_filename:
        if args.filename:
            filename = args.filename.strip()
        elif config.get("filename_template"):
            filename = format_template(str(config["filename_template"]), {
                "name": prefix,
                "slug": slugify(prefix),
                "version": version,
                "version_code": version_code,
                "commit_short": commit_short or "head",
                "owner": owner,
                "branch": branch,
                "tag": args.tag,
                "date": ist_now().strftime("%Y%m%d"),
            }).strip()
        else:
            owner_part = f"_by_{owner}" if owner else ""
            filename = f"{slugify(prefix)}_{version}_{commit_short or 'head'}{owner_part}.zip"

    tag_name = args.tag_name.strip()
    if not tag_name:
        tag_tpl = str(config.get("tag_template") or "").strip()
        if tag_tpl:
            tag_name = tag_safe(format_template(tag_tpl, {
                "name": prefix,
                "slug": slugify(prefix),
                "version": version,
                "version_code": version_code,
                "commit_short": commit_short,
                "run_number": run_number,
                "branch": branch,
                "tag": args.tag,
                "date": ist_now().strftime("%Y%m%d"),
            }))
        else:
            tag_name = tag_safe(version) or f"{slugify(prefix)}-{run_number}"

    changelog_src = args.changelog or str(config.get("changelog_file") or "").strip()
    if not changelog_src:
        changelog_src = find_first_existing(DEFAULT_CHANGELOG_PATHS)
    changelog_rel = ""
    if changelog_src and os.path.isfile(changelog_src):
        changelog_rel = os.path.relpath(changelog_src, ".").replace("\\", "/")

    bundle_dir = args.bundle_dir.strip()
    bundled_config = ""
    bundled_banner = ""
    bundled_changelog = ""
    bundled_notes = ""
    bundled_tg_notes = ""

    if bundle_dir:
        os.makedirs(bundle_dir, exist_ok=True)
        if config_path and os.path.isfile(config_path):
            bundled_config = copy_to_bundle(config_path, bundle_dir, "release.json")
        banner_src = args.banner or str(config.get("banner") or "").strip()
        if not banner_src:
            banner_src = find_first_existing(DEFAULT_BANNER_PATHS)
        if banner_src and os.path.isfile(banner_src):
            ext = os.path.splitext(banner_src)[1] or ".png"
            bundled_banner = copy_to_bundle(banner_src, bundle_dir, f"banner{ext}")

        if changelog_src and os.path.isfile(changelog_src):
            bundled_changelog = copy_to_bundle(changelog_src, bundle_dir)

        notes_src = args.notes_file or str(config.get("notes_file") or "").strip()
        if notes_src and os.path.isfile(notes_src):
            bundled_notes = copy_to_bundle(notes_src, bundle_dir)

        tg_notes_src = args.tg_notes_file.strip()
        if tg_notes_src and os.path.isfile(tg_notes_src):
            bundled_tg_notes = copy_to_bundle(tg_notes_src, bundle_dir)

    assets = [item.strip() for item in (args.asset or []) if item.strip()]
    if not assets and filename:
        assets = [filename]

    extra_vars = {}
    if isinstance(config.get("vars"), dict):
        extra_vars.update(config["vars"])
    extra_vars.update(parse_kv_pairs(args.var))

    cleanup_pref = (args.run_cleanup or "auto").strip().lower()
    if cleanup_pref == "auto":
        run_cleanup = bool(config.get("cleanup", True))
    else:
        run_cleanup = cleanup_pref not in ("false", "0", "no", "off")

    metadata = {
        "name": prefix,
        "version": version,
        "version_code": version_code,
        "tag_name": tag_name,
        "filename": filename,
        "assets": assets,
        "commit_msg": commit_msg,
        "commit_hash": commit_hash,
        "commit_short": commit_short,
        "commit_no": commit_count,
        "run_number": run_number,
        "run_id": run_id,
        "tag": args.tag,
        "branch": branch,
        "source_repo": source_repo,
        "trigger": args.trigger or os.environ.get("GITHUB_EVENT_NAME", ""),
        "date": ist_now().strftime("%Y-%m-%d"),
        "time": ist_now().strftime("%I:%M %p IST"),
        "config_file": bundled_config,
        "banner_file": bundled_banner,
        "changelog_file": bundled_changelog,
        "changelog_rel": changelog_rel,
        "notes_file": bundled_notes,
        "tg_notes_file": bundled_tg_notes,
        "run_cleanup": run_cleanup,
        "overrides": meta_overrides,
        "vars": extra_vars,
    }

    if args.write_json:
        parent = os.path.dirname(os.path.abspath(args.write_json))
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(args.write_json, "w", encoding="utf-8") as handle:
            json.dump(metadata, handle, indent=2)

    gh_output("name", prefix)
    gh_output("version", version)
    gh_output("version_code", version_code)
    gh_output("tag_name", tag_name)
    gh_output("filename", filename)
    gh_output("commit_hash", commit_hash)
    gh_output("commit_short", commit_short)
    gh_output("commit_no", commit_count)
    gh_output("run_cleanup", "true" if run_cleanup else "false")


def collect_release_files(args, meta, meta_dir):
    files = []
    seen = set()

    def add_file(path):
        if not path:
            return
        resolved = path if os.path.isfile(path) else resolve_file_candidate(path, [meta_dir, "."])
        if not resolved or not os.path.isfile(resolved):
            return
        abs_path = os.path.abspath(resolved)
        if abs_path in seen:
            return
        seen.add(abs_path)
        files.append(resolved)

    if args.zip:
        add_file(args.zip)
    for item in args.assets or []:
        add_file(item)
    if args.log_archive:
        add_file(args.log_archive)
    if not args.zip and not args.assets:
        for item in meta.get("assets") or []:
            add_file(item)
    return files


def publish_github_release(args, tag, sha, title, notes_path, release_files, config, values):
    raw_on_exists = (args.on_tag_exists or "").strip().lower()
    if not raw_on_exists or raw_on_exists == "auto":
        raw_on_exists = str(config.get("on_tag_exists") or "overwrite").strip().lower()
    on_exists = raw_on_exists
    existing = inspect_release(tag, args.source_repo)
    was_edited = False

    if args.status != "success" and existing is not None:
        existing_title = str(existing.get("name") or "")
        if not existing_title.startswith("[FAILED]"):
            tag = f"{tag}-failed-{args.run_number}"
            existing = inspect_release(tag, args.source_repo)

    if existing is not None:
        if on_exists == "skip":
            print(f"release {tag} already exists and on_tag_exists=skip; skipping")
            return True, tag, [], True
        if on_exists == "suffix":
            tag = f"{tag}-{args.run_number}"
        else:
            was_edited = True
            delete_cmd = [
                "gh", "release", "delete", tag,
                "--repo", args.source_repo,
                "--cleanup-tag", "-y",
            ]
            deleted = subprocess.run(delete_cmd, capture_output=True, text=True)
            if deleted.returncode != 0:
                detail = (deleted.stderr or deleted.stdout or "").strip()
                if "not found" not in detail.lower() and "could not resolve" not in detail.lower():
                    print(f"release delete failed: {redact_command(delete_cmd)}", file=sys.stderr)
                    if detail:
                        print(redact_text(detail), file=sys.stderr)

    edit_footer = config.get("edit_footer")
    if was_edited and edit_footer:
        if isinstance(edit_footer, str):
            footer_text = format_template(edit_footer, values).strip()
        else:
            footer_text = f"- Edited: {values.get('date', '')} {values.get('time', '')}".strip()
        if footer_text:
            with open(notes_path, "a", encoding="utf-8") as handle:
                handle.write(f"\n\n{footer_text}\n")

    create_cmd = [
        "gh", "release", "create", tag,
        "--repo", args.source_repo,
        "--target", sha,
        "--title", title,
        "--notes-file", notes_path,
    ]
    if bool(config.get("draft", False)) or args.draft:
        create_cmd.append("--draft")
    if bool(config.get("prerelease", False)) or args.prerelease:
        create_cmd.append("--prerelease")

    created = retry_command(create_cmd, "release create")
    if created.returncode != 0:
        return False, tag, [], False

    expected_assets = []
    for path in release_files:
        name = os.path.basename(path)
        expected_assets.append(name)
        upload_cmd = [
            "gh", "release", "upload", tag, path,
            "--repo", args.source_repo, "--clobber",
        ]
        uploaded = retry_command(upload_cmd, f"release upload {name}")
        if uploaded.returncode != 0:
            print(f"publish: upload failed for {name}", file=sys.stderr)

    if not expected_assets:
        return True, tag, [], False

    view = run_report(
        ["gh", "release", "view", tag, "--repo", args.source_repo, "--json", "assets"],
        "release view",
    )
    if view.returncode != 0:
        return False, tag, [], False
    try:
        assets = json.loads(view.stdout or "{}").get("assets") or []
        present = {str(asset.get("name") or "") for asset in assets}
    except Exception as exc:
        print(f"release view parse failed: {exc}", file=sys.stderr)
        return False, tag, [], False

    missing = [name for name in expected_assets if name not in present]
    if missing:
        print(f"publish: missing release assets: {', '.join(missing)}", file=sys.stderr)
        return False, tag, [name for name in expected_assets if name in present], False
    return True, tag, expected_assets, False


def cmd_publish(args):
    meta = {}
    meta_dir = "."
    if args.metadata_file:
        if not os.path.isfile(args.metadata_file):
            print(f"publish: metadata file not found: {args.metadata_file}", file=sys.stderr)
            sys.exit(1)
        meta_dir = os.path.dirname(os.path.abspath(args.metadata_file))
        meta = load_json(args.metadata_file)
        if not meta:
            print(f"publish: cannot parse metadata file: {args.metadata_file}", file=sys.stderr)
            sys.exit(1)

    bundle_dir = args.bundle_dir or os.path.join(meta_dir, "release-bundle")
    search_dirs = [bundle_dir, meta_dir, "."]

    config_path = args.config
    if not config_path and meta.get("config_file"):
        config_path = resolve_file_candidate(meta["config_file"], search_dirs)
    if not config_path:
        for cand in DEFAULT_CONFIG_PATHS:
            found = resolve_file_candidate(cand, search_dirs)
            if found:
                config_path = found
                break
    config = normalize_config(load_json(config_path))
    if isinstance(meta.get("overrides"), dict) and meta["overrides"]:
        merged = dict(config)
        merged.update(normalize_config(meta["overrides"]))
        config = merged
    cli_overrides = collect_cli_overrides(args)
    if cli_overrides:
        merged = dict(config)
        merged.update(cli_overrides)
        config = merged

    source_repo = (args.source_repo or meta.get("source_repo") or "").strip()
    if not source_repo:
        print("publish: source_repo is required", file=sys.stderr)
        sys.exit(1)
    args.source_repo = source_repo
    branch = (args.branch or meta.get("branch") or "").strip()
    sha = str(meta.get("commit_hash") or run_git(["rev-parse", "HEAD"])).strip()
    if not sha:
        print("publish: commit_hash is empty", file=sys.stderr)
        sys.exit(1)

    commit_short = str(meta.get("commit_short") or sha[:7])
    commit_no = str(meta.get("commit_no") or run_git(["rev-list", "--count", "HEAD"]) or "n/a")
    commit_msg = str(meta.get("commit_msg") if meta.get("commit_msg") is not None else run_git(["log", "-1", "--pretty=%B"]))
    run_number = str(meta.get("run_number") or os.environ.get("GITHUB_RUN_NUMBER", "0"))
    run_id = str(meta.get("run_id") or os.environ.get("GITHUB_RUN_ID", ""))
    args.run_number = run_number

    display_name = (args.name or meta.get("name") or config.get("name") or source_repo.split("/", 1)[-1] or "build").strip()
    version = (args.version or meta.get("version") or "").strip()
    version_code = str(meta.get("version_code") or ist_version_code())
    build_tag = (args.tag or meta.get("tag") or "dev").strip()
    runtime = (args.runtime or "").strip()
    if not runtime and args.start_ts_file and os.path.isfile(args.start_ts_file):
        try:
            elapsed = max(0, int(time.time()) - int(read_text(args.start_ts_file).strip()))
            runtime = f"{elapsed // 60}m {elapsed % 60}s"
        except Exception:
            runtime = "n/a"
    if not runtime:
        runtime = "n/a"

    server_url = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    repo_url = f"{server_url}/{source_repo}"
    commit_url = f"{repo_url}/commit/{sha}" if sha else ""
    run_url = (args.run_url or "").strip()
    if not run_url and os.environ.get("GITHUB_REPOSITORY") and run_id:
        run_url = f"{server_url}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{run_id}"

    release_files = collect_release_files(args, meta, meta_dir)
    for path in release_files:
        if " " in os.path.basename(path):
            print(f"publish: asset name contains a space: {path}", file=sys.stderr)
            sys.exit(1)

    log_archive_path = ""
    if args.log_archive and os.path.isfile(args.log_archive):
        log_archive_path = args.log_archive
    log_archive_name = os.path.basename(log_archive_path) if log_archive_path else ""

    raw_tag = args.tag_name or meta.get("tag_name") or ""
    if not raw_tag:
        tag_tpl = str(config.get("tag_template") or "").strip()
        if tag_tpl:
            raw_tag = format_template(tag_tpl, {
                "name": display_name,
                "slug": slugify(display_name),
                "version": version,
                "version_code": version_code,
                "commit_short": commit_short,
                "run_number": run_number,
                "branch": branch,
                "tag": build_tag,
                "date": meta.get("date") or ist_now().strftime("%Y%m%d"),
            })
        else:
            raw_tag = version or f"{slugify(display_name)}-{run_number}"
    tag = tag_safe(raw_tag) or f"{slugify(display_name)}-{run_number}"

    changelog_rel = str(meta.get("changelog_rel") or config.get("changelog_file") or "").strip().lstrip("/")
    changelog_url = f"{repo_url}/blob/{branch}/{changelog_rel}" if (branch and changelog_rel) else ""
    gitlab_repo = str(config.get("gitlab_repo") or "").strip().strip("/")
    gitlab_url = f"https://gitlab.com/{gitlab_repo}" if gitlab_repo else ""

    ci_name = os.environ.get("GITHUB_REPOSITORY", source_repo).split("/", 1)[-1]
    now = ist_now()
    values = {
        "name": display_name,
        "slug": slugify(display_name),
        "repo_name": source_repo.split("/", 1)[-1],
        "source_repo": source_repo,
        "branch": branch,
        "ci_name": ci_name,
        "run_number": run_number,
        "run_id": run_id,
        "version": version or "n/a",
        "version_code": version_code,
        "tag": build_tag,
        "release_tag": tag,
        "build_label": build_label(build_tag, config),
        "status": args.status,
        "runtime": runtime,
        "date": str(meta.get("date") or now.strftime("%Y-%m-%d")),
        "time": str(meta.get("time") or now.strftime("%I:%M %p IST")),
        "trigger": str(meta.get("trigger") or os.environ.get("GITHUB_EVENT_NAME", "")),
        "commit_msg": commit_msg,
        "commit_hash": sha,
        "commit_short": commit_short,
        "commit_no": commit_no,
        "repo_url": repo_url,
        "commit_url": commit_url,
        "run_url": run_url,
        "release_url": "" if args.skip_release else f"{repo_url}/releases/tag/{tag}",
        "changelog_url": changelog_url,
        "gitlab_url": gitlab_url,
        "gitlab_release_url": "",
        "log_archive_url": "",
        "logs_url": run_url,
    }
    if isinstance(config.get("vars"), dict):
        values.update({str(k): str(v) for k, v in config["vars"].items()})
    if isinstance(meta.get("vars"), dict):
        values.update({str(k): str(v) for k, v in meta["vars"].items()})
    values.update(parse_kv_pairs(args.var))

    title_tpl = str(config.get("title_template") or "").strip()
    if title_tpl:
        title = format_template(title_tpl, values).strip()
    elif version:
        title = f"{display_name} - {version}"
    else:
        title = display_name
    if args.status != "success" and not title.startswith("[FAILED]"):
        title = f"[FAILED] {title}"
    values["title"] = title

    notes_source = (args.notes_source or os.environ.get("NOTES_SOURCE", "") or str(config.get("notes_source") or "")).strip()
    if args.notes_file and os.path.isfile(args.notes_file):
        notes_source = f"file:{args.notes_file}"
    elif meta.get("notes_file") and not notes_source:
        notes_source = f"file:{meta['notes_file']}"
    elif not notes_source:
        notes_source = str(config.get("body_source") or "commit")

    notes_body = args.notes if args.notes else resolve_body_source(notes_source, config, values, search_dirs, prefer_notes=True)
    if args.notes_file and os.path.isfile(args.notes_file):
        notes_text = notes_body
    else:
        notes_tpl = str(config.get("notes_template") or DEFAULT_NOTES_TEMPLATE)
        notes_values = dict(values)
        notes_values["body"] = notes_body
        notes_text = format_template(notes_tpl, notes_values)

    notes_path = "/tmp/release_notes_rendered.md"
    with open(notes_path, "w", encoding="utf-8") as handle:
        handle.write(notes_text.strip() + "\n")

    skip_release = args.skip_release or (config.get("github_release") is False)
    release_ok = True
    release_skipped = False
    released_assets = []
    if not skip_release:
        release_ok, tag, released_assets, release_skipped = publish_github_release(
            args, tag, sha, title, notes_path, release_files, config, values,
        )
        values["release_tag"] = tag
        values["release_url"] = f"{repo_url}/releases/tag/{tag}" if release_ok else ""
        if release_ok and log_archive_name and log_archive_name in released_assets:
            values["log_archive_url"] = f"{repo_url}/releases/download/{tag}/{log_archive_name}"
            values["logs_url"] = values["log_archive_url"]
        elif run_url:
            values["logs_url"] = run_url

    tg_mode = (args.telegram_mode or str(config.get("telegram_mode") or "auto")).strip().lower()
    bot_token = os.environ.get("BOT_TOKEN", "").strip()
    chat_id = resolve_chat_id(config)
    telegram_ok = False
    telegram_description = ""

    if release_skipped and not bool(config.get("notify_on_skip", False)):
        telegram_ok = True
        telegram_description = "skipped because release tag already exists"
    elif tg_mode == "none":
        telegram_ok = True
        telegram_description = "telegram disabled"
    elif not bot_token or not chat_id:
        telegram_description = "BOT_TOKEN or CHAT_ID is missing"
        print(f"publish: {telegram_description}", file=sys.stderr)
    else:
        banner_path = ""
        if args.banner:
            banner_path = resolve_file_candidate(args.banner, search_dirs)
        elif meta.get("banner_file"):
            banner_path = resolve_file_candidate(meta["banner_file"], search_dirs)
        elif config.get("banner"):
            banner_path = resolve_file_candidate(str(config["banner"]), search_dirs)
        else:
            for cand in DEFAULT_BANNER_PATHS:
                found = resolve_file_candidate(cand, search_dirs)
                if found:
                    banner_path = found
                    break

        zip_path = ""
        if args.status == "success":
            zip_candidates = []
            if args.zip:
                zip_candidates.append(args.zip)
            for env_key in ("ZIP_PATH", "BUNDLE_ZIP"):
                env_val = os.environ.get(env_key, "").strip()
                if env_val:
                    zip_candidates.append(env_val)
            meta_filename = str(meta.get("filename") or "").strip()
            if meta_filename and meta_filename.lower().endswith(".zip"):
                zip_candidates.append(meta_filename)

            for cand in zip_candidates:
                if os.path.isfile(cand):
                    zip_path = cand
                    break
                matched = next(
                    (p for p in release_files if os.path.basename(p) == os.path.basename(cand) and os.path.isfile(p)),
                    "",
                )
                if matched:
                    zip_path = matched
                    break
                found = resolve_file_candidate(cand, search_dirs)
                if found:
                    zip_path = found
                    break

            if not zip_path:
                for path in release_files:
                    if path.lower().endswith(".zip") and os.path.abspath(path) != os.path.abspath(log_archive_path or ""):
                        zip_path = path
                        break

        doc_path = zip_path
        if not doc_path and log_archive_path and os.path.isfile(log_archive_path):
            if args.status != "success" or tg_mode == "document":
                doc_path = log_archive_path

        tg_source = (args.body_source or os.environ.get("BODY_SOURCE", "") or str(config.get("tg_source") or "")).strip()
        if args.msg_file and os.path.isfile(args.msg_file):
            tg_source = f"file:{args.msg_file}"
        elif meta.get("tg_notes_file") and not tg_source:
            tg_source = f"file:{meta['tg_notes_file']}"
        elif not tg_source:
            tg_source = str(config.get("body_source") or "commit")

        tg_body = args.msg if args.msg else resolve_body_source(tg_source, config, values, search_dirs, prefer_notes=False)
        footer_label = str(config.get("footer_label") or "Full Changelog")
        footer_url = format_template(str(config.get("footer_url") or "{release_url}"), values).strip()
        if not footer_url:
            footer_url = values.get("commit_url") or values.get("logs_url") or ""

        button_spec = None
        if args.buttons_file and os.path.isfile(args.buttons_file):
            with open(args.buttons_file, "r", encoding="utf-8") as handle:
                button_spec = json.load(handle)
        elif config.get("buttons"):
            button_spec = config["buttons"]
        keyboard = resolve_buttons(button_spec, values)

        meta_pairs = resolve_meta_fields(config, values)
        show_title = config.get("show_title", True) is not False
        truncate_mode = str(config.get("truncate_mode") or "smart").strip().lower()

        effective_mode = tg_mode
        if effective_mode == "auto":
            if banner_path:
                effective_mode = "photo"
            elif doc_path:
                effective_mode = "document"
            else:
                effective_mode = "message"

        limit = TELEGRAM_MESSAGE_LIMIT if effective_mode == "message" else TELEGRAM_CAPTION_LIMIT
        custom_tg_tpl = str(config.get("tg_template") or "").strip()
        if custom_tg_tpl:
            tpl_values = dict(values)
            tpl_values["body"] = tg_body
            caption = format_template(custom_tg_tpl, tpl_values, escape_html=True)
            if visible_text_length(caption) > limit:
                caption = render_telegram_html(
                    title, meta_pairs, tg_body, footer_label, footer_url,
                    limit=limit, show_title=show_title, truncate_mode=truncate_mode,
                )
        else:
            caption = render_telegram_html(
                title, meta_pairs, tg_body, footer_label, footer_url,
                limit=limit, show_title=show_title, truncate_mode=truncate_mode,
            )

        if effective_mode == "photo" and banner_path:
            telegram_ok, telegram_description = telegram_send_photo(
                bot_token, chat_id, banner_path, caption, keyboard,
            )
            if not telegram_ok:
                telegram_ok, telegram_description = telegram_send_message(
                    bot_token, chat_id, caption, keyboard,
                )
        elif effective_mode == "photo_and_document" and banner_path:
            photo_ok, photo_detail = telegram_send_photo(
                bot_token, chat_id, banner_path, caption, None if zip_path else keyboard,
            )
            if not photo_ok:
                photo_ok, photo_detail = telegram_send_message(
                    bot_token, chat_id, caption, None if zip_path else keyboard,
                )
            if zip_path:
                short_caption = render_telegram_html(
                    title,
                    [("Version", values["version"]), ("Build", values["build_label"])],
                    "",
                    limit=TELEGRAM_CAPTION_LIMIT,
                )
                if os.path.getsize(zip_path) > TELEGRAM_DOC_LIMIT:
                    doc_ok, doc_detail = telegram_send_large_document_telethon(
                        bot_token, chat_id, zip_path, short_caption, keyboard,
                    )
                    if not doc_ok:
                        doc_ok, doc_detail = telegram_send_message(
                            bot_token, chat_id, f"{short_caption}\n{html_escape(doc_detail)}", keyboard,
                        )
                else:
                    doc_ok, doc_detail = telegram_send_document(
                        bot_token, chat_id, zip_path, short_caption, keyboard,
                    )
                    if not doc_ok:
                        doc_ok, doc_detail = telegram_send_message(
                            bot_token, chat_id, short_caption, keyboard,
                        )
                telegram_ok = photo_ok and doc_ok
                telegram_description = doc_detail or photo_detail
            else:
                telegram_ok = photo_ok
                telegram_description = photo_detail
        elif effective_mode == "document" and doc_path:
            if os.path.getsize(doc_path) > TELEGRAM_DOC_LIMIT:
                telethon_ok, telethon_detail = telegram_send_large_document_telethon(
                    bot_token, chat_id, doc_path, caption, keyboard,
                )
                if telethon_ok:
                    telegram_ok, telegram_description = True, ""
                else:
                    note = f"\n{html_escape(telethon_detail)}"
                    msg_text = render_telegram_html(
                        title, meta_pairs, tg_body, footer_label, footer_url,
                        limit=TELEGRAM_MESSAGE_LIMIT,
                    )
                    telegram_ok, msg_detail = telegram_send_message(
                        bot_token, chat_id, msg_text + note, keyboard,
                    )
                    telegram_description = " ".join(p for p in (telethon_detail, msg_detail) if p)
            else:
                telegram_ok, telegram_description = telegram_send_document(
                    bot_token, chat_id, doc_path, caption, keyboard,
                )
                if not telegram_ok:
                    telegram_ok, telegram_description = telegram_send_message(
                        bot_token, chat_id, caption, keyboard,
                    )
        else:
            telegram_ok, telegram_description = telegram_send_message(
                bot_token, chat_id, caption, keyboard,
            )

    gh_output("release_ok", "true" if release_ok else "false")
    gh_output("release_skipped", "true" if release_skipped else "false")
    gh_output("release_tag", tag)
    gh_output("release_url", values.get("release_url", ""))
    gh_output("released_assets", ",".join(released_assets))
    gh_output("telegram_ok", "true" if telegram_ok else "false")
    gh_output("telegram_description", telegram_description)
    sys.exit(0 if release_ok and telegram_ok else 1)


def add_shared_style_args(parser):
    parser.add_argument("--title-template", default="")
    parser.add_argument("--tag-template", default="")
    parser.add_argument("--filename-template", default="")
    parser.add_argument("--notes-template", default="")
    parser.add_argument("--tg-template", default="")
    parser.add_argument("--changelog-file", default="")
    parser.add_argument("--changelog-latest", dest="changelog_latest", action="store_true", default=None)
    parser.add_argument("--full-changelog", dest="changelog_latest", action="store_false")
    parser.add_argument("--edit-footer", default="")
    parser.add_argument("--notify-on-skip", dest="notify_on_skip", action="store_true", default=None)
    parser.add_argument("--show-title", dest="show_title", action="store_true", default=None)
    parser.add_argument("--no-title", dest="show_title", action="store_false")
    parser.add_argument("--no-meta", action="store_true")
    parser.add_argument("--meta-field", action="append", default=[])
    parser.add_argument("--meta-fields-json", default="")
    parser.add_argument("--truncate-mode", default="")
    parser.add_argument("--footer-label", default="")
    parser.add_argument("--footer-url", default="")
    parser.add_argument("--gitlab-repo", default="")
    parser.add_argument("--chat-env", default="")
    parser.add_argument("--build-label", default="")
    parser.add_argument("--button", action="append", default=[])
    parser.add_argument("--buttons", default="")
    parser.add_argument("--body-source", default="")
    parser.add_argument("--notes-source", default="")
    parser.add_argument("--telegram-mode", default="")
    parser.add_argument("--on-tag-exists", default="")
    parser.add_argument("--skip-release", action="store_true")
    parser.add_argument("--banner", default="")


def main():
    parser = argparse.ArgumentParser(description="Dynamic release and Telegram publisher")
    sub = parser.add_subparsers(dest="command", required=True)

    p_meta = sub.add_parser("metadata")
    p_meta.add_argument("--module-prop", default="")
    p_meta.add_argument("--patch-module-prop", dest="patch_module_prop", action="store_true", default=None)
    p_meta.add_argument("--no-patch-module-prop", dest="patch_module_prop", action="store_false")
    p_meta.add_argument("--prefix", default="")
    p_meta.add_argument("--source-repo", default="")
    p_meta.add_argument("--branch", default="")
    p_meta.add_argument("--target-commit", default="")
    p_meta.add_argument("--version", default="")
    p_meta.add_argument("--version-source", default="")
    p_meta.add_argument("--tag", default="dev")
    p_meta.add_argument("--tag-name", default="")
    p_meta.add_argument("--filename", default="")
    p_meta.add_argument("--no-filename", action="store_true")
    p_meta.add_argument("--asset", action="append", default=[])
    p_meta.add_argument("--config", default="")
    p_meta.add_argument("--changelog", default="")
    p_meta.add_argument("--notes-file", default="")
    p_meta.add_argument("--tg-notes-file", default="")
    p_meta.add_argument("--trigger", default="")
    p_meta.add_argument("--run-cleanup", default="auto")
    p_meta.add_argument("--var", action="append", default=[])
    p_meta.add_argument("--bundle-dir", default="")
    p_meta.add_argument("--write-json", default="")
    add_shared_style_args(p_meta)
    p_meta.set_defaults(func=cmd_metadata)

    p_pub = sub.add_parser("publish")
    p_pub.add_argument("--source-repo", default="")
    p_pub.add_argument("--branch", default="")
    p_pub.add_argument("--name", default="")
    p_pub.add_argument("--version", default="")
    p_pub.add_argument("--tag-name", default="")
    p_pub.add_argument("--status", required=True)
    p_pub.add_argument("--tag", default="")
    p_pub.add_argument("--zip", default="")
    p_pub.add_argument("--assets", action="append", default=[])
    p_pub.add_argument("--log-archive", default="")
    p_pub.add_argument("--runtime", default="")
    p_pub.add_argument("--run-url", default="")
    p_pub.add_argument("--start-ts-file", default="")
    p_pub.add_argument("--metadata-file", default="")
    p_pub.add_argument("--bundle-dir", default="")
    p_pub.add_argument("--config", default="")
    p_pub.add_argument("--msg", default="")
    p_pub.add_argument("--msg-file", default="")
    p_pub.add_argument("--notes", default="")
    p_pub.add_argument("--notes-file", default="")
    p_pub.add_argument("--buttons-file", default="")
    p_pub.add_argument("--draft", action="store_true")
    p_pub.add_argument("--prerelease", action="store_true")
    p_pub.add_argument("--var", action="append", default=[])
    p_pub.add_argument("--deferred", action="store_true")
    add_shared_style_args(p_pub)
    p_pub.set_defaults(func=cmd_publish)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
