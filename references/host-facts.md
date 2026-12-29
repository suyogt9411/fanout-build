# Host facts — skill locations and headless control primitives

captured 2026-12-29. Sources are vendor pages unless the row says changelog or third-party.
Cursor's CLI/editor docs moved to the Grok Build brand: `cursor.com/docs/cli*` and
`docs.cursor.com/en/cli/*` no longer serve their own content (see Verification status).
Nothing here was executed against a live binary — `claude`, `grok`, `agent` and `cursor-agent`
are not installed on the build box, so every flag is documentary, not observed.

Read this file before editing `scripts/hosts.py`; the adapter may only use a flag that appears
here with a citation, and must still probe `<bin> --help` at runtime.

| Host | Skill folder | Project skill folder | Packaging | Headless dispatch | Follow-up turn | Stop | Cleanup | Evidence |
|---|---|---|---|---|---|---|---|---|
| Claude Code CLI | `~/.claude/skills/<name>/SKILL.md` (personal) | `.claude/skills/<name>/SKILL.md` (also `<subdir>/.claude/skills/` and a `--add-dir` directory) | `claude plugin marketplace add <source>`; `claude plugin install <name>@<marketplace> [--scope user\|project\|local]`; `claude plugin validate <path> [--strict]`; manifest `.claude-plugin/plugin.json`; a skill folder holding its own `.claude-plugin/plugin.json` loads as `<name>@skills-dir` | `claude -p "<prompt>" --output-format json`; `--bare`, `--permission-mode`, `--allowedTools`, `--model`, `--add-dir`, `--max-turns`, `--permission-prompts none`; result keys `result`, `session_id`, `is_error`, `subtype`, `total_cost_usd` | `claude -p "next" --resume <session_id>`; `--continue`, `--fork-session`, `-n/--name` | SIGINT ends the turn and still records a result; SIGTERM exits 143, leaves the turn unfinished with no result, kills the Bash process tree, runs `SessionEnd` hooks | Delete `~/.claude/skills/<name>/` or `.claude/skills/<name>/` (live-detected); `claude plugin uninstall <name>@<marketplace>`; `claude rm <bg-session>` | https://code.claude.com/docs/en/skills.md <br> https://code.claude.com/docs/en/headless.md |
| Claude desktop app | `~/.claude/skills/` for local sessions; an SSH session reads `~/.claude/skills/` on the remote host; cloud/Cowork sessions load claude.ai account skills *instead of* `~/.claude/skills/` | "project skills from your codebase" (the desktop page does not restate the path — `unverified`) | Same settings files as the CLI: "The terminal, the desktop app's local sessions, and the VS Code extension on one computer read the same settings files". UI plugin browser (`+` → Add plugins / Plugins → Browse plugins), scopes user/project/local. User- and local-scope plugins are not available in cloud sessions; no plugins in WSL | no — GUI only. `claude --desktop` opens the app on a directory but "Takes no prompt and no other flags except `--verbose` and the `--debug` flags" | `unverified` — no documented call-in API. Desktop scheduled tasks run locally and do load `~/.claude/skills/` | `unverified` — UI only, no signal documented | `Plugins > Manage plugins` (UI). No CLI uninstall path documented for the app itself | https://code.claude.com/docs/en/desktop.md <br> https://code.claude.com/docs/en/plugins/install.md |
| Cursor editor agent (Agents Window) | `~/.agents/skills/` and `~/.cursor/skills/`. "`~/.agents/skills/` is the only directory both surfaces read, so put a skill there when you want it in both." Only `~/.cursor/skills/` can be synced to Cloud Agents | `.agents/skills/` and `.cursor/skills/`; a skills folder anywhere inside the repo is discovered and auto-scoped to that subdirectory | "Skills aren't imported on their own" — package them in a plugin and publish it through a marketplace; GitHub import needs `.cursor-plugin/marketplace.json`; also team marketplaces | `unverified` for a local programmatic dispatch — the documented surfaces are the `/` menu in Agent chat, Custom Modes, and Cloud Agents | in-session chat only; no documented CLI equivalent for the editor (`unverified`) | `unverified` — UI | Personal skills move only through the Sync Skills action; project skills are deleted from the repo | https://docs.grok.com/build/agents-window/skills |
| Cursor CLI (Terminal UI, shipped as `grok`) | `~/.grok/skills/` and `~/.agents/skills/`; for compatibility it also loads `~/.claude/skills/` and `~/.codex/skills/` | `./.grok/skills/` (walked up to the repo root), every enabled plugin's `skills/`, and `[skills] paths` in `~/.grok/config.toml`; reads `.claude/skills/`, `.claude/rules/`, `CLAUDE.md` and the `AGENTS.md` family too | `grok plugin <list\|install\|uninstall\|update\|enable\|disable\|details\|validate>`; `grok plugin marketplace <list\|add\|remove\|update>`; plugin roots `./.grok/plugins/`, `~/.grok/plugins/`, sources in `~/.grok/plugins/known_marketplaces.json` | `grok -p "<prompt>" --output-format json\|streaming-json`; `--always-approve` (alias `--yolo`), `--allow`/`--deny`, `--sandbox`, `--max-turns`, `--tools`/`--disallowed-tools`, `-m/--model`, `grok models`, `--no-auto-update`, `--no-alt-screen`, `--cwd`; ACP: `grok agent stdio`. Install: `curl -fsSL https://x.ai/cli/unified/install.sh \| bash`, `irm https://x.ai/cli/unified/install.ps1 \| iex` | `grok -r <sessionId>` / `grok --resume` / `grok -c` / `--fork-session`; the id comes back as **`sessionId`** (camelCase), not `session_id`: `grok -p "…" --output-format json \| jq -r '.sessionId'` | `unverified` for headless signals. Vendor changelog records "Improved `Ctrl+C` detection prevents accidental exits when canceling agent runs in CLI" | `grok sessions delete <id>`, `grok export <id> [file]`, `grok memory clear [--workspace\|--global\|--all]`, `grok worktree <list\|show\|rm\|gc>`; `grok inspect [--json]` shows what was discovered | https://docs.grok.com/build/cli/headless-scripting.md <br> https://docs.grok.com/build/cli/reference.md <br> https://docs.grok.com/build/features/skills-plugins-marketplaces.md |
| Qoder (Desktop app + `qoder` CLI) | `~/.qoder/skills/<folder>/SKILL.md` — folder name must equal the frontmatter `name` (repo `README.md`; vendor CLI page calls it "User-level") | `.qoder/skills/<folder>/SKILL.md` ("Project-level", current project only) | No manifest needed: copy `SKILL.md references scripts` into the folder, or `npx skills add <owner>/<repo> -a qoder` (vendor doc). A `.claude-plugin/` placed inside `~/.qoder/skills/` gets that folder registered twice under two ids — repo `README.md` lines 42-44, `AGENTS.md` rule 5 | Desktop: no subprocess — the agent calls the built-in MCP tool `create_chat_session`. CLI: `qoder -p "<prompt>" -o json`; `--permission-mode default\|plan\|auto\|bypass_permissions\|accept_edits\|dont_ask`, `--yolo`, `--allowed-tools`, `--tools`, `--model`/`-m`, `--list-models`, `--add-dir`, `--max-turns`, `--no-session-persistence`, `--cwd`/`-w`, `--acp` | CLI: `qoder -p "next" --resume <id>` or `--session-id <id>`, `-c/--continue`, `--fork-session`. Desktop: `send_message_to_chat_session` | CLI: no documented signal contract (`unverified`). Desktop: `stop_chat_session` | CLI: `qoder --delete-session <index>`, `rm -rf ~/.qoder/skills/<name>`, subcommand `qoder skills`; Desktop: permanent session delete stays a human action in Settings | https://docs.qoder.com/cli/Skills <br> https://docs.qoder.com/extensions/skills <br> https://docs.qoder.com/cli/cli-reference |

**One layout for all hosts (decides the T04 installer).** No single directory is read by all five
rows. The overlap is: Claude Code needs `.claude/skills/`; the Cursor editor reads
`.cursor/skills/` and also `.claude/skills/`; the Cursor/Grok terminal reads `.grok/skills/` plus
`.agents/skills/`, `.claude/skills/` and `.codex/skills/`; Qoder reads `.qoder/skills/` only.
`.claude/skills/` therefore covers three of the four CLI/editor surfaces, `.agents/skills/` is the
one pair both Cursor surfaces share, and Qoder always needs its own copy. Ship the skill once at
the repo root as `SKILL.md` + `references/` + `scripts/` (the agentskills.io layout, and what
`npx skills add` walks) and have the installer copy that directory into each host's folder rather
than trying to symlink one root.

## Claude Code

- Locations and precedence are a table on the skills page: Enterprise / Personal
  (`~/.claude/skills/<skill-name>/SKILL.md`) / Project (`.claude/skills/<skill-name>/SKILL.md`) /
  Nested (`<subdir>/.claude/skills/…`) / Additional directory (`--add-dir`) / Plugin
  (`<plugin>/skills/<skill-name>/SKILL.md`, namespaced `/plugin-name:skill-name`). Enterprise beats
  personal beats project; a plugin skill never collides because it is namespaced.
- Project skills load from the start directory and every parent up to the repo root; skills in a
  nested `.claude/skills/` below the start directory load only once Claude reads or edits a file
  there, or sooner via `/add-dir` (v2.1.257+). Deleting the folder is the documented un-install and
  is picked up in the live session.
- A skill folder can double as a plugin: "add a `.claude-plugin/plugin.json` to a personal or
  project skill folder and Claude Code can load it as a plugin named `<name>@skills-dir`". In a
  project's `.claude/skills/` that needs the workspace-trust dialog first.
- Headless: `claude -p "query" --output-format json`, plus `--input-format stream-json` for a
  streamed multi-turn driver. `--bare` skips auto-discovery of hooks, skills, commands, subagents,
  MCP, memory and `CLAUDE.md` (skills from an `--add-dir` directory still load); the docs say bare
  "will become the default for `-p` in a future release", and that omitting it runs a repo's
  `.claude/settings.json` hooks and `.mcp.json` servers even in an untrusted folder.
- Permission control for an unattended child: `--permission-mode`
  (`default`/`acceptEdits`/`plan`/`auto`/`dontAsk`/`bypassPermissions`/`manual`),
  `--allowedTools`/`--allowed-tools`, `--tools`, and `--permission-prompts none` — "Pass `none`
  when nobody can answer, and Claude Code denies them instead." That is the flag `hosts.py` must
  pass to a CLI child, because a child cannot answer a prompt.
- Cost/limits: `--max-turns`, `--max-budget-usd`. `--model`, `--add-dir`, `--fork-session`,
  `-n/--name` (a named session is resumable with `claude --resume <name>`).
- Output contract: with `--output-format json` the payload carries `total_cost_usd` and a per-model
  breakdown (client-side estimates). "To avoid treating an error as Claude's answer, check the
  `is_error` field before you use the `result` field … The `subtype` field is still `\"success\"`"
  on an API error — so `subtype` alone is not a success test.
- Stop semantics, verbatim: "If you stop a `claude -p` run with SIGTERM … Claude Code exits with
  code 143. Claude Code leaves the turn that was in progress unfinished and records no result for
  it. To end the turn instead, send SIGINT, or call the Agent SDK's `interrupt()`, before you stop
  the process." SIGTERM also terminates the process tree of a running Bash command and then runs
  `SessionEnd` hooks. `hosts.py stop` therefore sends SIGINT first, waits, then SIGTERM.

## Cursor

- The Cursor CLI documentation now lives under the Grok Build brand. Both surfaces are documented
  in one tree: **Agents Window** (the editor) and **Terminal UI** (the CLI). The skill-directory
  table above is copied from a single page that lists both columns, which is why the folder sets
  differ per surface.
- Editor: `AGENTS.md`, `.cursor/rules`, and skills load in Agent chat; built-in skills include
  `/create-skill` and `/migrate-to-plugins`-style helpers, and `cursor-blame`. `~/.cursor/skills/`
  is the personal folder that can be synced for Cloud Agents; `~/.agents/skills/` stays local and
  is the only root both surfaces read.
- Terminal UI: "Grok discovers skills from `./.grok/skills/` (walked up to the repo root),
  `~/.grok/skills/`, any enabled plugin's `skills/` directory, [and] extra paths under
  `[skills] paths`", plus `~/.agents/skills/`. "Grok automatically reads Claude Code marketplaces,
  plugins, skills, MCPs, agents, hooks, and instruction files (`CLAUDE.md`, `Claude.md`,
  `CLAUDE.local.md`, and `.claude/rules/`) alongside `.grok/`. No extra setup is needed." Verify
  what a directory actually resolves with `grok inspect [--json]` ("Show the configuration Grok
  discovers for this directory: rules, skills, plugins, hooks, and MCP servers").
- Binary naming is genuinely ambiguous and `hosts.py` must probe it: the changelog for 2.4 says
  "Use `agent` to start working with the upgraded Cursor CLI in your terminal", while the current
  CLI docs say the TUI "runs Grok Build in your terminal as the `grok` command". Legacy
  `cursor-agent` is not named on any first-party page reachable today — `unverified`. Detect order:
  `grok`, then `agent`, then `cursor-agent`.
- Install (vendor): macOS/Linux `curl -fsSL https://x.ai/cli/unified/install.sh | bash`; Windows
  PowerShell `irm https://x.ai/cli/unified/install.ps1 | iex`. Requirements list "macOS … or Linux
  … On Windows, use PowerShell or WSL", so a Windows-native CLI is not asserted by the docs.
- Headless: `grok -p "…" --output-format json` or `streaming-json` (plain text is the third option).
  `--always-approve` is documented as "Auto-approve all tool executions (alias `--yolo`)";
  `--allow`/`--deny` take permission rules; `--sandbox <PROFILE>` is separate from permissions.
  Claude Code flag names are accepted as aliases: `--allowedTools`, `--disallowedTools`,
  `--append-system-prompt`, `--system-prompt`, `--dangerously-skip-permissions`.
- Modes are a TUI cycle, not a headless flag: "`Shift+Tab` cycles Agent → Plan → Ask → Auto (when
  available) → Always-approve"; plan mode is "independent" and its limits hold even under
  always-approve. No `--mode=plan|ask` flag appears on the current reference page — `unverified`.
- JSON key shape differs from Claude: the vendor's own headless example pipes through
  `jq -r '.sessionId'`. Do not reuse Claude's `session_id` reader on this host. `is_error`,
  `result` and a cost field are not shown on the page — `unverified`.
- Permissions: user/managed config only via `~/.grok/config.toml` (`[ui] permission_mode`,
  `[permission] rules = [{ action = "allow", tool = "bash", pattern = "git *" }, …]`), with the rule
  that "`deny` always wins over `allow`" and supported filters `Bash`, `Edit`, `Read`, `Grep`,
  `MCPTool`, `WebFetch`, `WebSearch`. The legacy Cursor files (`~/.cursor/cli-config.json`,
  `.cursor/cli.json`) and the `Shell(git)` / `Read(src/**)` / `Write(package.json)` /
  `Mcp(server:tool)` token grammar are **third-party only** today — see Verification status.

## Qoder

- Two host surfaces, one skill tree. The IDE page and the CLI page both state User-level
  `~/.qoder/skills/{skill-name}/SKILL.md` and Project-level `.qoder/skills/{skill-name}/SKILL.md`.
- Precedence is stated **the opposite way** on the two vendor pages: the CLI page says "When names
  conflict, user-level Skills override project-level Skills", the IDE page says "the project-level
  skill takes priority". Treat the effective winner as `unverified` and do not rely on a same-named
  skill existing at both levels.
- Frontmatter: `name` (lowercase letters, digits, hyphens, ≤64 chars) and `description` (≤1024
  chars) are required — the same constraints as the agentskills.io spec. Availability is a per-skill
  state (`on`, `name-only`, `user-invocable-only`, `off`) stored in
  `.qoder/settings.local.json`, changeable from `/skills`; `skillOverrides` in settings is the
  shareable form. Reload without a restart via `/skills reload`.
- Install: `npx skills add vercel-labs/agent-browser -a qoder` and
  `npx skills add https://github.com/anthropics/skills --skill skill-creator -a qoder` are the
  vendor-documented forms (the tool itself is `vercel-labs/skills`, a third party). This repo's own
  documented path is a plain copy: `cp -r SKILL.md references scripts ~/.qoder/skills/fanout-build/`
  (`README.md` lines 48-49).
- Repo-local rule, cited from the repository and not from a URL: `README.md` lines 42-44 — "Qoder
  registers `~/.qoder/skills/<folder>/SKILL.md` and the folder name must equal the frontmatter
  `name`, so copy the four pieces — not the whole repo. A `.claude-plugin/` inside
  `~/.qoder/skills/` gets the folder registered twice under two ids." `AGENTS.md` editing rule 5
  repeats the name==folder constraint. Consequence for T04: the packager must never place
  `.claude-plugin/` inside a directory that a Qoder installer also copies, and must not copy the
  repo root (which carries `plugin/`) wholesale.
- Qoder Desktop has no CLI here: the fan-out loop drives it through the built-in MCP tools
  (`create_chat_session`, `send_message_to_chat_session`, `wait_chat_sessions`,
  `read_chat_session`, `stop_chat_session`, `rename_chat_session`), which is why `hosts.py detect`
  reports `kind=mcp` for qoder and prints the call instead of spawning anything.
- A `qoder` CLI exists and is documented independently (`https://docs.qoder.com/cli/cli-reference`):
  `qoder [options] [prompt text]`, "Passing a text prompt or `--print` switches to Non-Interactive
  Mode", `-o/--output-format text|json|stream-json`, `-c/--continue`, `-r/--resume [id]`,
  `--session-id`, `--list-sessions`, `--delete-session <index>`, `--max-turns`,
  `--max-output-tokens`, `--no-session-persistence`, `--permission-mode`, `--yolo`,
  `--allowed-tools`/`--disallowed-tools`/`--tools`, `--model`/`--list-models`, `--add-dir`,
  `--settings`, `--setting-sources`, `--plugin-dir`, `--acp`, `--worktree`, `--remote`, and
  subcommands `skills`, `plugins`, `mcp`, `hooks`, `agents`, `commit`, `update`, `status`, `wiki`.
  Install: `curl -fsSL https://qoder.com/install | bash` (macOS/Linux),
  `irm https://qoder.com/install.ps1 | iex` or `curl -fsSL https://qoder.com/install.cmd -o install.cmd && install.cmd`
  (Windows), `npm install -g @qoder-ai/qodercli` (legacy). This is a second, host-neutral way to run
  the same skill and is not what the current port uses.

## Verification status

Redirect behaviour observed on 2026-12-29 (recorded rather than hidden):

- `https://cursor.com/docs/cli/reference/parameterize` → 308 → `https://docs.grok.com/build/overview`.
- `https://docs.cursor.com/en/cli/reference/permissions` → 308 → `https://cursor.com/docs` (no
  per-page equivalent).
- `https://docs.claude.com/en/docs/claude-code/{skills,plugins,headless}` → 301 →
  `https://code.claude.com/docs/en/…`; the final URLs are the ones cited.
- `https://docs.grok.com/build/cli/overview` → 404. The live set is `/build/overview`,
  `/build/cli/reference`, `/build/cli/headless-scripting`, `/build/features/*`.

Provenance split: **vendor page** = every row above except the items listed below; **vendor
changelog** = Cursor 2.4 ("Agent Skills in the editor and CLI", `agent` as the CLI command,
`Ctrl+C` cancellation, `-continue` as shorthand for `--resume=-1`), fetched from
`https://cursor.com/changelog/2-4`; **third-party only** = the legacy Cursor CLI permission files
and token grammar; **repository doc** = the Qoder folder rules and the `.claude-plugin/`
double-registration.

`unverified` items and why:

1. `unverified` — Claude desktop app does load repo skills, but the desktop page never names the
   project path; it only says "project skills from your codebase". Reason: no first-party path
   statement.
2. `unverified` — any programmatic follow-up turn or stop primitive on the Claude desktop app.
   Reason: the app exposes no documented external API; `claude --desktop` explicitly takes no
   prompt.
3. `unverified` — Cursor editor local dispatch/follow-up/stop/cleanup primitives. Reason: the
   Agents Window pages document UI surfaces and Cloud Agents, not a local machine-readable
   entrypoint.
4. `unverified` — CLI binary name for the Cursor host: `grok` (current docs) vs `agent` (2.4
   changelog) vs `cursor-agent` (legacy, absent from any reachable first-party page). Reason:
   vendor sources disagree and nothing was run on this box.
5. `unverified` — Cursor flags `-p/--force`, `--force`, `--stream-partial-output`,
   `--mode=plan|ask`, `--list-models`, `--approve-mcps`, `agent mcp …`, `agent resume`. Reason:
   none appear on `docs.grok.com/build/cli/reference.md`; the equivalents that do exist are
   `-p`, `--always-approve`, `--output-format streaming-json`, the Shift+Tab mode cycle,
   `grok models`, `grok mcp <list|add|remove|doctor>`, `grok --resume`. Modes may have been renamed
   or dropped in the migration; treat each as absent until `<bin> --help` proves otherwise.
6. `unverified` — `~/.cursor/cli-config.json`, `.cursor/cli.json` and the `Shell(git)` /
   `Read(src/**)` / `Write(package.json)` / `Mcp(server:tool)` grammar, including "deny beats allow"
   for that dialect. Reason: found only in third-party references
   (agentscli.com, developersdigest.tech, agentvera.dev); the vendor page states the same
   deny-beats-allow *rule* for the `.grok/config.toml` dialect with a different token set
   (`Bash`, `Edit`, `Read`, `Grep`, `MCPTool`, `WebFetch`, `WebSearch`).
7. `unverified` — Cursor/Grok JSON result keys beyond `sessionId`, and the SIGINT/SIGTERM contract
   for `grok -p`. Reason: the pages show `plain`/`json`/`streaming-json` and one `jq` example, with
   no key table and no signal section.
8. `unverified` — which Qoder folder wins on a name clash (the two vendor pages contradict each
   other, see Qoder above).
9. `unverified` — that any of the above flags actually exist on an installed binary. Reason:
   `claude`, `grok`, `agent`, `cursor-agent` and `qoder` were not run here (invariant 6); the mock
   host is the only end-to-end proof available in this run. `hosts.py verify` must re-probe each
   flag against `<bin> --help` before `launch` uses it.
