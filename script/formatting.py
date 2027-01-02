from script.common import *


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
    return format_template(mode, values)


