from script.common import *
from script.formatting import *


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
    config = apply_mode_config(normalize_config(load_json(config_path)), args.tag)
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


