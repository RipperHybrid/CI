from script.common import *
from script.formatting import *
from script.telegram import *
from script.github import *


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
    config = apply_mode_config(
        normalize_config(load_json(config_path)),
        args.tag or meta.get("tag") or "dev",
    )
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


