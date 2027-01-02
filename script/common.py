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


def apply_mode_config(config, mode):
    if not isinstance(config, dict):
        return {}
    mode_key = str(mode or "").strip().lower()
    if mode_key and isinstance(config.get(mode_key), dict):
        merged = dict(config)
        merged.update(normalize_config(config[mode_key]))
        return merged
    return config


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


