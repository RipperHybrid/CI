# Using CI and release.json

If you just want a repo to build and post releases to GitHub and Telegram, you only need one optional file in your source repo: `.github/resources/release.json`.

You do not have to touch it when versions change (like `10.0` to `10.1`). Placeholders fill in automatically on every run.

## What each piece is

- `.github/resources/release.json` (optional, in your repo): defaults for title, tag, version source, Telegram layout, and buttons. If you pass flags in the workflow instead, you can skip this file.
- `metadata.json` (automatic, temporary): created by `release.py metadata` during the build. It holds the resolved version, tag, filename, notes, and asset list so `publish` knows what to upload. You never create or commit this file.
- `release.py publish`: creates the GitHub release, uploads the assets, and sends the Telegram post. Runs at the end of the build when `run_cleanup=false`, or inside `cleanup.yml` when `run_cleanup=true`.

If the same setting is in more than one place, the winner is:

`publish` flags > `metadata` flags > `release.json` mode block (`release` / `dev`) > `release.json` top level > defaults

## Separate settings for release and dev builds

If a repo wants different Telegram formatting, buttons, meta fields, or body text for `release` vs `dev` builds, add `"release"` and/or `"dev"` blocks inside `.github/resources/release.json`:

```json
{
  "name": "My Project",
  "banner": ".github/resources/banner.png",
  "release": {
    "telegram": "photo",
    "body": "file:CHANGELOG.md",
    "meta": { "Build Time": "{runtime}" },
    "buttons": [
      ["Download={release_url}"],
      ["Logs={logs_url}", "Repo={repo_url}"]
    ]
  },
  "dev": {
    "telegram": "document",
    "body": "- Artifact build completed on `{branch}`.",
    "meta": { "Branch": "{branch}", "Build Time": "{runtime}" },
    "buttons": [
      ["Logs={logs_url}", "Repo={repo_url}"]
    ]
  }
}
```

Whichever `--tag` is passed (`release` or `dev`) merges that block on top of the top-level fields. Any key supported at the top level works inside `"release"` and `"dev"`.

## Minimal release.json

Put this at `.github/resources/release.json` in your source repo and delete any lines you do not need:

```json
{
  "name": "My Module",
  "version": "git",
  "patch_prop": true,
  "title": "{name} - {version}",
  "tag": "v{version}",
  "filename": "{slug}_{version}_{version_code}.zip",
  "body": "changelog",
  "changelog": "changelog.md",
  "telegram": "document",
  "chat": "test",
  "meta": {
    "Repo": "{repo_name} [{branch}]",
    "Version": "{version}",
    "Build": "{build_label}",
    "Build Time": "{runtime}"
  },
  "buttons": [
    ["Download={release_url}"],
    ["Changelog={changelog_url}", "Logs={logs_url}"],
    ["GitHub={repo_url}", "GitLab={gitlab_url}"]
  ]
}
```

Any button whose URL ends up empty is hidden automatically.

## Common trap: version stuck on v0 or v1

If your repo's `module.prop` has placeholder values like `version=0` and `versionCode=0`, do not set `"version": "module.prop"`. Every build will come out as `v0` and overwrite the same tag.

Use:

```json
"version": "git",
"patch_prop": true
```

That generates `C<commit count>` (or `P<count>` for pinned commits) plus an IST `versionCode`, and writes both into `module.prop` before packaging.

Only use `"version": "module.prop"` if you actually bump `version` and `versionCode` in `module.prop` yourself. For Gradle/template repos where `module.prop` uses `${versionName}` placeholders, use `"version": "git"` with `"patch_prop": false`.

## Keys you actually use

| Key | Full name | Values / example |
| --- | --- | --- |
| `name` | `name` | Display name used in titles and zip `{slug}` |
| `version` | `version_source` | `git`, `module.prop`, or `json:update.json` |
| `patch_prop` | `patch_module_prop` | `true` or `false` |
| `title` | `title_template` | `"{name} - {version}"` |
| `tag` | `tag_template` | `"v{version}"` |
| `filename` | `filename_template` | `"{slug}_{version}_{version_code}.zip"` |
| `body` | `body_source` | `commit`, `changelog`, `both`, `file:<path>`, `template`, or `none` |
| `changelog` | `changelog_file` | Path like `changelog.md` or `update_metadata/CHANGELOG.md` |
| `changelog_latest` | `changelog_latest` | `true` (top section only) or `false` (whole file) |
| `telegram` | `telegram_mode` | `auto`, `document`, `photo`, `photo_and_document`, `message`, `none` |
| `chat` | `chat_env` | `test`, `main`, `TEST_BUILDS`, or `MAIN_BUILDS` |
| `gitlab` | `gitlab_repo` | `"owner/repo"` |
| `cleanup` | `cleanup` | `true` (deferred publish + delete old runs) or `false` (direct publish) |
| `on_tag_exists` | `on_tag_exists` | `overwrite`, `skip`, or `suffix` |
| `banner` | `banner` | Path to image (`.github/resources/banner.png` is picked up automatically) |
| `footer_label` | `footer_label` | Link label at the bottom of the Telegram post |
| `footer_url` | `footer_url` | `"{changelog_url}"` or any URL template |
| `show_title` | `show_title` | `true` or `false` |
| `truncate_mode` | `truncate_mode` | `smart` (by section) or `char` (cut by length) |
| `meta` | `meta_fields` | Object `{"Label": "Value"}`, list `["Label=Value"]`, or `{}` to hide |
| `buttons` | `buttons` | `["Text=URL|Text2=URL2"]`, `[["Text=URL", "Text2=URL2"]]`, or objects with `when` |

`telegram` is the send mode, not a filename. Picking `document` tells Telegram to attach whatever zip the build made.

Full key names and button objects with `"when"` conditions (`always`, `success`, `failure`, `release`, `dev`, `has_release`, `has_logs`, `has_commit`, `has_gitlab`, `has_changelog`, `var:<key>`) still work.

## How zip selection works

You do not need to hardcode a zip name. On a successful build, `publish` looks for the zip in this order:

1. `--zip` flag
2. `ZIP_PATH` or `BUNDLE_ZIP` env var
3. `filename` saved in `metadata.json` (if it ends in `.zip`)
4. First `.zip` in the release assets that is not the run log archive

If the build fails (or `telegram` is `document` and no build zip was created), Telegram sends the zipped run log instead. Note that run logs are only attached when `cleanup.yml` runs (`run_cleanup=true`).

## Passing custom values from a build step

If a workflow step computes something during the build (like a GitLab release URL):

1. Save it to `$GITHUB_ENV`: `echo "MY_URL=https://..." >> "$GITHUB_ENV"`
2. Pass it to `release.py metadata` with `--var my_url="$MY_URL"`
3. Use `{my_url}` in `release.json` (title, meta, buttons, templates)

## Template variables

`{name}`, `{slug}`, `{repo_name}`, `{source_repo}`, `{branch}`, `{version}`, `{version_code}`, `{tag}`, `{release_tag}`, `{build_label}`, `{status}`, `{runtime}`, `{date}`, `{time}`, `{trigger}`, `{commit_msg}`, `{commit_hash}`, `{commit_short}`, `{commit_no}`, `{run_number}`, `{run_id}`, `{repo_url}`, `{commit_url}`, `{run_url}`, `{release_url}`, `{changelog_url}`, `{gitlab_url}`, `{gitlab_release_url}`, `{log_archive_url}`, `{logs_url}`, plus any custom `vars` / `--var` keys.

## Running without release.json

Every option also has a CLI flag on `release.py`, so a workflow can skip `release.json` completely. Flags passed to `metadata` get stored inside `metadata.json` automatically for deferred publishing in `cleanup.yml`.
