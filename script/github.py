from script.common import *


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


