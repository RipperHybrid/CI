# CI

A public GitHub Actions runner that builds private repositories, publishes releases back to their source repos, sends Telegram notifications, and optionally wipes finished runs so the Actions tab stays clean.

## How it works

1. A build workflow checks out the private source repo using `GHTOKEN`.
2. It runs `release.py metadata` to collect version info, notes, assets, and settings into a temporary `metadata.json` (plus `release-bundle/`).
3. It runs `release.py publish` to create the GitHub release, upload assets, and send the Telegram post. Based on `run_cleanup` (`auto`, `true`, or `false`):
   - `false`: runs `publish` directly in the build job and keeps the Actions run intact (no log zip attached).
   - `true`: uploads `build-output` and dispatches `cleanup.yml`, which waits for the build to finish, downloads the run log zip, runs `publish`, and purges old workflow runs.

### What is what

| Piece | Required? | What it does |
| --- | --- | --- |
| `.github/resources/release.json` | Optional | Default settings stored in your source repo (templates, buttons, Telegram mode, etc.). Skip it if you pass flags in the workflow. |
| `release.py metadata` / `metadata.json` | Required (in CI) | Temporary per-run snapshot passed from the build job to `publish`. Created during CI, not stored in your repo. |
| `release.py publish` | Required (in CI) | Reads `metadata.json` and built files, publishes the GitHub release, and posts to Telegram. |

Settings precedence: `publish` flags > `metadata` flags > `.github/resources/release.json` > built-in defaults.

When `telegram_mode` is `document` (or `auto` on failure), Telegram sends the build zip on success, or falls back to the zipped run log if the run failed or no build zip was produced.

## Workflows

| Workflow | Purpose |
| --- | --- |
| **Unified CI** | Builds any module repo/branch using `.github/pack.txt`, `.github/build.sh`, or fallback entries. |
| **Overlayfsx CI** | Rust Android build for `Meta-Overlayfsx` (`ExFsx`). |
| **ZCleaner** | Gradle build (`debug` or `release`) for `Zygisk-Cleaner`. |
| **Toolkit Static Builder** | Compiles static `aarch64` binaries (`weaponx`, `inotifywait`, `inotifywatch`, `jq`, `zip`, `abx`), mirrors/releases to GitLab, and publishes to GitHub and Telegram. |
| **Deploy Pages** | Deploys static sites to Cloudflare Pages, keeps the latest 2 deployments, and optionally dispatches cleanup. |
| **Cleanup** | Publishes deferred releases and/or purges old workflow runs and GitHub releases. |

## Usage

Everything works directly with CLI flags on `release.py` (no `release.json` needed). Flags passed to `metadata` are saved into `metadata.json`, so deferred publishing works without any config file in the source repo.

<details>
<summary><b>CLI flags and direct example</b></summary>

```bash
python3 release.py publish \
  --source-repo RipperHybrid/AshLooper \
  --branch Master \
  --status success \
  --body-source changelog \
  --changelog-file changelog.md \
  --no-meta \
  --truncate-mode char \
  --footer-label "Full Changelog" \
  --footer-url "{changelog_url}" \
  --gitlab-repo RipperHybrid/AshLooper \
  --edit-footer "- Edited: {date} {time}" \
  --on-tag-exists skip \
  --button "Manual Run={run_url}|Changelog={changelog_url}" \
  --button "GitHub={repo_url}|GitLab={gitlab_url}" \
  --zip AshReXcue_10.2_202.zip \
  --telegram-mode document \
  --chat-env MAIN_BUILDS
```

- **Identity and version:** `--title-template`, `--tag-template`, `--filename-template`, `--version-source` (`git` / `module.prop` / `json:<path>`), `--patch-module-prop` / `--no-patch-module-prop`, `--build-label`, `--gitlab-repo`, `--var key=val`
- **Content and layout:** `--body-source`, `--notes-source`, `--changelog-file`, `--changelog-latest` / `--full-changelog`, `--notes-template`, `--tg-template`, `--show-title` / `--no-title`, `--no-meta`, `--meta-field "Label=Value"`, `--meta-fields-json`, `--truncate-mode` (`smart` / `char`), `--footer-label`, `--footer-url`, `--edit-footer`
- **Delivery and buttons:** `--telegram-mode`, `--banner`, `--chat-env`, `--on-tag-exists`, `--notify-on-skip`, `--skip-release`, `--button "Text=URL|Text2=URL2"` (one row per flag), `--buttons` (JSON with `when` conditions)
- **Cleanup control (`metadata`):** `--run-cleanup` (`auto` / `true` / `false`)

</details>

<details>
<summary><b>Optional .github/resources/release.json</b></summary>

Keep only the fields you want to change. Set it once and leave it alone: `{version}`, `{version_code}`, and `filename` (like `"{slug}_{version}.zip"`) update automatically on version bumps (`10.0` to `10.1`), and `"telegram"` is just the send mode (`auto`, `document`, `photo`, `photo_and_document`, `message`, `none`), not a filename. Buttons with empty URLs are hidden automatically.

```json
{
  "name": "My Module",
  "title": "{name} - {version}",
  "tag": "v{version}",
  "body": "changelog",
  "telegram": "document",
  "chat": "main",
  "gitlab": "RipperHybrid/MyModule",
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

Short aliases supported in `release.json`:
- `title` (`title_template`), `tag` (`tag_template`), `filename` (`filename_template`)
- `notes` (`notes_template`), `tg` (`tg_template`), `body` (`body_source`), `changelog` (`changelog_file`)
- `telegram` (`telegram_mode`), `chat` (`chat_env`, accepts `test`/`main` or `TEST_BUILDS`/`MAIN_BUILDS`)
- `gitlab` (`gitlab_repo`), `version` (`version_source`), `patch_prop` (`patch_module_prop`)
- `meta` (`meta_fields`): object (`{"Label": "Value"}`), list of `"Label=Value"`, or list of `{"label", "value", "when"}` objects (`{}` or `[]` hides metadata)
- `buttons`: list of `"Text=URL|Text2=URL2"`, list of `["Text=URL", "Text2=URL2"]`, or full objects with `when` conditions

Full keys (`cleanup`, `on_tag_exists`, `edit_footer`, `notify_on_skip`, `changelog_latest`, `notes_source`, `banner`, `show_title`, `truncate_mode`, `footer_label`, `footer_url`, `vars`) continue to work as well.

</details>

<details>
<summary><b>Body sources, Telegram modes, variables, and button conditions</b></summary>

#### Body sources
- `commit`: latest commit message (default)
- `changelog`: `CHANGELOG.md` / `changelog.md` (or `--changelog-file`), taking only the latest section when `--changelog-latest` is enabled
- `both`: changelog followed by the commit message
- `file:<path>`: any markdown or text file
- `template`: custom `--notes-template` / `--tg-template`
- `none`: metadata only

#### Telegram modes
- `auto` (default): sends `banner` via `sendPhoto` if found, otherwise the zip via `sendDocument`, otherwise `sendMessage`
- `photo`: banner image with caption and buttons
- `document`: zip attachment (uses optional Telethon fallback if over 49 MB and `API_ID`/`API_HASH` are configured)
- `photo_and_document`: banner post followed by the zip document
- `message`: HTML message only (4096-char limit)
- `none`: skip Telegram

Markdown headings, bullets, inline code, links, bold text, and fenced code blocks render into Telegram HTML with `<blockquote>` sections and trim automatically to fit Telegram's 1024-char visible caption limit.

#### Template variables
`{name}`, `{slug}`, `{repo_name}`, `{source_repo}`, `{branch}`, `{version}`, `{version_code}`, `{tag}`, `{release_tag}`, `{build_label}`, `{status}`, `{runtime}`, `{date}`, `{time}`, `{trigger}`, `{commit_msg}`, `{commit_hash}`, `{commit_short}`, `{commit_no}`, `{run_number}`, `{run_id}`, `{ci_name}`, `{repo_url}`, `{commit_url}`, `{run_url}`, `{release_url}`, `{changelog_url}`, `{gitlab_url}`, `{gitlab_release_url}`, `{log_archive_url}`, `{logs_url}`, plus any keys in `vars` / `--var`.

#### Button conditions (`when`)
`always`, `success`, `failure`, `release`, `dev`, `has_release`, `has_logs`, `has_commit`, `has_gitlab`, `has_changelog`, or `var:<key>`. Buttons whose URL resolves to empty are skipped automatically.

</details>

<details>
<summary><b>Workflow inputs</b></summary>

#### Common build inputs
| Input | Default | Description |
| --- | --- | --- |
| `tag` | `dev` | Build tag (`dev` or `release`). |
| `chat` | `auto` | Telegram target chat (`auto`, `test`, or `main`). |
| `on_tag_exists` | `auto` | Handling for existing release tags (`auto`, `overwrite`, `skip`, `suffix`). |
| `body_source` | *(config/commit)* | Optional override for Telegram body text (`Unified CI`, `Cleanup`). |
| `telegram_mode` | *(config/auto)* | Optional override for Telegram delivery mode (`Unified CI`, `Cleanup`). |
| `run_cleanup` | `auto` | `auto` follows repo config (default `true`), `true` runs deferred publish + cleanup, `false` publishes directly with no cleanup. |
| `cleanup_keep` | `0` | Completed runs to keep when cleanup runs. |

#### Cleanup inputs
| Input | Default | Description |
| --- | --- | --- |
| `cleanup` | `actions` | What to clean (`actions`, `releases`, `both`, or `none`). |
| `repo` | `RipperHybrid/CI` | Target repository. |
| `run_id` | *(latest)* | Run to wait for (and publish from when `release=true`). |
| `branch` | `Master` | Branch filter for workflow runs (empty = all branches). |
| `keep` | `2` | Completed runs to keep per workflow. |
| `clean_failed` | `true` | Whether to delete failed Cleanup runs. |
| `releases_to_delete` | *(empty)* | `X` = oldest, `+X` = newest, `-1` = all. |
| `delete_tags` | `true` | Also delete git tags when deleting releases. |
| `release` | `false` | Publish a deferred release from `build-output`. |
| `chat` | `auto` | Telegram target chat (`auto`, `test`, or `main`). |
| `on_tag_exists` | `auto` | Handling for existing release tags (`auto`, `overwrite`, `skip`, `suffix`). |

</details>

<details>
<summary><b>Secrets</b></summary>

- `GHTOKEN`: checkout private repos, publish releases, download logs, dispatch/clean runs
- `BOT_TOKEN`: Telegram Bot API token
- `TEST_BUILDS`: default Telegram chat ID
- `MAIN_BUILDS`: optional Telegram chat ID used when `chat=main` or `chat_env=MAIN_BUILDS`
- `API_ID`, `API_HASH`: optional, only needed for Telethon uploads larger than 49 MB
- `GITLAB_TOKEN`: ToolKit GitLab mirror and release
- `CLOUDFLARE_TOKEN`, `CLOUDFLARE_ID`: Cloudflare Pages deploys

</details>
