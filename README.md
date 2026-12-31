# CI

A public GitHub Actions runner that builds private repositories, publishes releases back to their source repos, sends Telegram notifications, and optionally wipes finished runs so the Actions tab stays clean.

## How it works

1. A build workflow checks out the private source repo using `GHTOKEN`.
2. It runs `release.py metadata` to resolve version info, optionally patch `module.prop`, write `metadata.json`, and bundle optional config, banner, and changelog files.
3. Based on `run_cleanup` (`auto`, `true`, or `false`):
   - `false`: publishes the GitHub release and Telegram post directly in the build job and keeps the Actions run intact.
   - `true`: uploads `build-output` and dispatches `cleanup.yml` to publish deferred with zipped run logs attached, then purges old workflow runs.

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

Everything works directly with CLI flags on `release.py` (no config file required in your repo). Flags passed to `metadata` are stored in `metadata.json`, so deferred publishing works with zero config files too. Precedence: `publish flags > metadata flags > .github/resources/release.json > defaults`.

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

If a repository prefers keeping defaults in git, `.github/resources/release.json` is picked up automatically when present:

```json
{
  "name": "My Module",
  "cleanup": false,
  "version_source": "json:update.json",
  "patch_module_prop": false,
  "title_template": "{name} - {version}",
  "filename_template": "{slug}_{version}_{version_code}.zip",
  "tag_template": "v{version}",
  "on_tag_exists": "skip",
  "edit_footer": "- Edited: {date} {time}",
  "notify_on_skip": false,
  "body_source": "changelog",
  "changelog_file": "changelog.md",
  "changelog_latest": true,
  "notes_source": "changelog",
  "banner": ".github/resources/banner.png",
  "telegram_mode": "document",
  "chat_env": "MAIN_BUILDS",
  "show_title": true,
  "truncate_mode": "smart",
  "footer_label": "Full Changelog",
  "footer_url": "{changelog_url}",
  "gitlab_repo": "RipperHybrid/MyModule",
  "meta_fields": [
    {"label": "Repo", "value": "{repo_name} [{branch}]"},
    {"label": "Version", "value": "{version}"},
    {"label": "Build", "value": "{build_label}"},
    {"label": "Build Time", "value": "{runtime}"}
  ],
  "buttons": [
    [{"text": "Download", "url": "{release_url}", "when": "has_release"}],
    [
      {"text": "Changelog", "url": "{changelog_url}", "when": "has_changelog"},
      {"text": "Logs", "url": "{logs_url}", "when": "has_logs"}
    ],
    [
      {"text": "GitHub", "url": "{repo_url}"},
      {"text": "GitLab", "url": "{gitlab_url}", "when": "has_gitlab"}
    ]
  ],
  "vars": {}
}
```

Set `"meta_fields": []` or `"show_title": false` to omit those parts from the Telegram post. Set `"truncate_mode": "char"` for character-boundary truncation instead of section-aware `"smart"` truncation.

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
