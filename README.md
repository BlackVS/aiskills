# Review skills — portable copies for architecture and code review

Skills taken from `OpenHands/extensions` (see `UPSTREAM.txt` for the commit),
plus skills written here. The upstream skills carry an `oh-` prefix so they
never shadow built-in skills of the same name (Claude Code ships its own
`/code-review`, and the OpenHands public catalog has `code-review`,
`code-simplifier`, ...). `architecture-review`, `verify-delivery`, `forge-gates`
and `aiforge-export` are local and unprefixed.
All use the common `SKILL.md` format (YAML
frontmatter with `name` and `description`, then instructions), so the same folder
works in Claude Code, OpenHands and any other agent that reads `SKILL.md`.

| Skill | Source | Use it for |
| --- | --- | --- |
| `architecture-review` | written here | Reviewing a system across repositories: goals, artifacts, data flow, consumer contracts, risk. Builds on the two below. |
| `oh-code-review` | extensions (`code-review`) | Rigorous review of a change: data structures, complexity, breaking changes, real security, test quality. Ships `references/risk-evaluation.md` and `references/supply-chain-security.md`. |
| `oh-technical-writing` | extensions (`technical-writing`) | Report style: answer first, complete arguments, prose over fragments. Named for architecture analysis. |
| `oh-code-simplifier` | extensions (`code-simplifier`) | Three checklists (`references/`) for reuse, quality and efficiency over a chosen scope. |
| `oh-agent-readiness-report` | extensions (onboarding plugin, `agent-readiness-report`) | Whole-repository assessment across five pillars, with five shell scanners. |
| `oh-improve-agent-readiness` | extensions (onboarding plugin, `improve-agent-readiness`) | Turns a readiness report's gaps into 5–10 ranked, repo-specific fixes and implements the approved ones. |
| `oh-qa-changes` | extensions (`qa-changes`) | QA a PR by RUNNING the software: env setup, exercise changed behavior as a user, PASS/FAIL report with before/after evidence. Not tests (CI's job), not reading code (review's job). |
| `oh-learn-from-code-review` | extensions (`learn-from-code-review`) | Distill merged-PR review feedback into repo skills and the `custom-codereview-guide` the reviewer reads; Gitea+GitHub; AI-reviewer comments included as signal. |
| `verify-delivery` | written here | Confirm from the forge (GitHub, Gitea or GitLab) that a PR was delivered: reviews READY at the final head, merged by a person, merged tree equal to the reviewed one, CI green on the merge commit. Read-only helper, JSON verdict and evidence. |
| `forge-gates` | written here | The review gates before the merge, read from the forge: wait for the external reviewer's answer for a head (`wait-review`), whether the current head is ready for a person to merge (`gates`), `verify-delivery`'s verdict (`merge-check`), the local review posted only in the form the delivery check reads (`post-review`), and the external review requested for a head (`request-review`). Read-only except `post-review`, which creates one comment, and `request-review`, which adds one existing label; needs `verify-delivery` next to it, which the installers add. |
| `aiforge-export` | written here | On a connected machine, write the one directory a closed network installs aimem, aicrew and aiskills from: each release's files and `SHA256SUMS`, checked as they download, the chosen platforms' binaries, `MANIFEST` and a `README.txt` with the install commands. The format is `docs/aiforge-export.md`. |

`prompts/` holds ready-to-fill prompts for each skill. The command stubs the
upstream ships were only "read SKILL.md, then `$ARGUMENTS`", so they were replaced
with real prompts.

The set is versioned as a whole: the current version is in `VERSION`, the
history in `CHANGELOG.md` (major = breaking rename/removal or installer flag
change, minor = new skill/prompt/installer feature, patch = content fix).
Bump both in the same change.

## Consumers

`consumers/openhands-review-hook/` holds the prompt template the hands review
receivers hand to each review conversation, versioned with the skill it
depends on, plus example site files; each deployment renders it from its own
site file. See its README for the receiver contract and the site variables.

## Quick install

No checkout needed. Linux and macOS:

```bash
curl -fsSL https://raw.githubusercontent.com/BlackVS/aiskills/main/boot.sh | bash
```

Windows, in a PowerShell window:

```powershell
irm https://raw.githubusercontent.com/BlackVS/aiskills/main/boot.ps1 | iex
```

From `cmd.exe` or a script, wrap the same line:

```bat
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/BlackVS/aiskills/main/boot.ps1 | iex"
```

Each of these lines downloads the latest
[release](https://github.com/BlackVS/aiskills/releases)'s archive
(`aiskills-X.Y.Z.tar.gz`) and its `SHA256SUMS` into a temporary directory. It
checks the archive's SHA-256 against `SHA256SUMS`, runs the real installer
from it, prints the installed version and cleans up. A missing `SHA256SUMS` or
a mismatch stops before anything is installed. The archive's digest is
recorded in the installed manifest (`archive_sha256`). Run it again to upgrade to a newer release. With no flags it installs user-wide with `--user -s all -p
-a`: every skill and the prompts for Claude Code (`~/.claude`) and Codex
(`~/.agents`), plus the review-gates block in the agent instructions. Any
other combination is the installer's own flags, passed with `bash -s --` on
Linux and macOS and with `AI_SKILLS_ARGS` on Windows:

```bash
B=https://raw.githubusercontent.com/BlackVS/aiskills/main/boot.sh
curl -fsSL $B | bash                                         # user level, everything (the default)
curl -fsSL $B | bash -s -- --user -s core                    # user level, the three core skills only
curl -fsSL $B | bash -s -- /path/to/project --agents-md      # project level: <project>/.claude/skills,
                                                             #   <project>/.agents/skills, gates block in AGENTS.md
curl -fsSL $B | bash -s -- /path/to/project -t codex -s all  # project level, Codex only, every skill
```

```powershell
$B = 'https://raw.githubusercontent.com/BlackVS/aiskills/main/boot.ps1'
irm $B | iex                                                               # user level, everything (the default)
$env:AI_SKILLS_ARGS = '-User -Skills core'; irm $B | iex                   # user level, core skills only
$env:AI_SKILLS_ARGS = 'C:\path\to\project -AgentsMd'; irm $B | iex        # project level, both clients, gates block
$env:AI_SKILLS_ARGS = 'C:\path\to\project -Tool codex -Skills all'; irm $B | iex   # project level, Codex only
```

(These lines run as typed in a PowerShell window, also on a fresh Windows
machine whose execution policy is `Restricted`: `boot.ps1` allows scripts for
its own process while the installer runs and puts the setting back. Only a
policy that a process cannot lift, such as one set by Group Policy, stops
it. The message then names the policy, its scope and the two ways out: a
policy that runs local script files (`RemoteSigned` is enough), or the bash
one-liner in Git Bash, which runs no PowerShell script. Quote a project path
that contains spaces inside `AI_SKILLS_ARGS`.) Project-level installs are
committed with the project, so every clone and every client on it sees the
same skills; user-level installs follow the person across projects.

- **Pinning:** `AI_SKILLS_REF=vX.Y.Z` pins a release, verified the same way.
- **Unverified refs:** any other ref (`main`, a branch, a commit) has no
  `SHA256SUMS` to check against. It is refused unless `AI_SKILLS_UNVERIFIED=1`
  is set as well. It is then installed from the source archive and reported as
  unverified. The same applies while a repository has no release yet.
- **Forks:** `AI_SKILLS_REPO=<owner/name>` installs from a fork, with
  `AI_SKILLS_TOKEN` for a private one. Its release assets are then downloaded
  through the API.
- **Gitea mirror:** `AI_SKILLS_BASE=<url>` downloads from a Gitea mirror instead
  of GitHub. A release ref fetches that release's attachments
  (`<url>/<owner>/<name>/releases/download/<tag>/...`). Without `AI_SKILLS_REF`
  it installs `main`, which needs `AI_SKILLS_UNVERIFIED=1`.
- **Local archive:** `AI_SKILLS_ARCHIVE=<path>` installs from a local
  `.tar.gz`, your own file, with no release check.

### Closed network: install from an aiforge export

The flow has three steps:

1. On a connected machine, write the export with the `aiforge-export`
   skill's helper. It takes the latest releases of aimem, aicrew and
   aiskills (or the tags you name), checks every file against its release's
   `SHA256SUMS`, and writes `MANIFEST`, `README.txt` and `<product>/<tag>/`:

   ```bash
   python3 skills/aiforge-export/aiforge-export --out /media/aiforge-export --platforms linux-amd64,windows-amd64
   ```

   The forge API allows 60 unauthenticated calls an hour per address. On a
   shared address, set `GH_TOKEN` or `GITHUB_TOKEN`: the helper sends it to
   `https://api.github.com` only, never to a download host or after a
   redirect, and an export pointed at another API host with `--api-base`
   runs unauthenticated.

2. Carry the directory into the closed network, or serve it from an
   internal https server.
3. Install each product from it with its own variable: `AIMEM_BASE` for
   aimem, `AICREW_BASE` for aicrew, and `AI_SKILLS_EXPORT` for aiskills as
   below. The export's `README.txt` has the commands with its tags filled in.

[docs/aiforge-export.md](docs/aiforge-export.md) defines the format.

A network with no access to GitHub installs from an aiforge export: a
directory, or an internal https server, that holds `MANIFEST` and
`aiskills/<tag>/` with that release's files (the archives, `boot.sh`,
`boot.ps1`) and its `SHA256SUMS`. Run the boot script the export carries
and point `AI_SKILLS_EXPORT` at the export's root:

```bash
AI_SKILLS_EXPORT=/media/aiforge-export bash /media/aiforge-export/aiskills/<tag>/boot.sh
AI_SKILLS_EXPORT=/media/aiforge-export bash /media/aiforge-export/aiskills/<tag>/boot.sh --user -s core
```

```powershell
$env:AI_SKILLS_EXPORT = 'D:\aiforge-export'      # or \\host\share\aiforge-export
$boot = Join-Path $env:TEMP 'aiskills-boot.ps1'
try {
    Copy-Item -LiteralPath "$env:AI_SKILLS_EXPORT\aiskills\<tag>\boot.ps1" -Destination $boot -ErrorAction Stop
    powershell -NoProfile -ExecutionPolicy Bypass -File $boot
} finally { Remove-Item Env:AI_SKILLS_EXPORT; Remove-Item -LiteralPath $boot -ErrorAction SilentlyContinue }
```

On Windows the boot script is copied to a local folder and the copy runs:
Windows PowerShell refuses an unsigned script read straight from a share
named by a dotted host name or an address under `RemoteSigned`, and a copy
runs under any policy. A failed copy stops the block, so a copy an
interrupted earlier run left behind never runs, and the variable and the
copy are removed either way. From an https export, set the variable to the
URL and run `irm <url>/aiskills/<tag>/boot.ps1 | iex`, as the export's
`README.txt` shows.

`<tag>` is the release the export's `MANIFEST` names, and the one the boot
script installs unless `AI_SKILLS_REF` names another release in the export.
The archive is checked against that release's `SHA256SUMS` as in the
connected form, no other host is contacted, and the output names no GitHub
URL. A missing `MANIFEST` (with no `AI_SKILLS_REF`), a format other than
`aiforge-export 1`, a `MANIFEST` with no `aiskills` line, a missing file or a
checksum mismatch stops before anything is installed, and the message names
the path. Plain http is refused. `AI_SKILLS_BASE` keeps its meaning, a Gitea
mirror, and cannot be set together with `AI_SKILLS_EXPORT`. Releases publish
`boot.sh` and `boot.ps1` as assets listed in `SHA256SUMS`, so an export
holds every file the install reads.

If the Windows form fails with an empty-string error for `Command`, the download
returned an empty body: retry, or install from a checkout as below.

From a checkout:

```bash
git clone https://github.com/BlackVS/aiskills.git && cd aiskills
./install.sh /path/to/project                 # core skills -> <project>/.claude/skills (Claude Code, OpenCode)
                                              #             and <project>/.agents/skills (Codex, Gemini CLI)
./install.sh /path/to/project -t claude       # one client only
./install.sh /path/to/project -t openhands    # -> <project>/.openhands/skills
./install.sh /path/to/project -t all -s all -p   # every tool dir, every skill, plus prompts/
./install.sh --user                           # ~/.claude/skills and ~/.agents/skills for all projects
./install.sh /path/to/project --agents-md     # + "Code review gates" block into <project>/AGENTS.md
./install.sh --user --agents-md               # + the block into ~/.claude/CLAUDE.md (global, both tools)
./install.sh --help
```

On Windows, `install.ps1` is the same installer for PowerShell:

```powershell
git clone https://github.com/BlackVS/aiskills.git; cd aiskills
.\install.ps1 C:\path\to\project                    # core skills -> <project>\.claude\skills and <project>\.agents\skills
.\install.ps1 C:\path\to\project -Tool openhands    # -> <project>\.openhands\skills
.\install.ps1 C:\path\to\project -Tool all -Skills all -Prompts
.\install.ps1 -User                                 # ~\.claude\skills and ~\.agents\skills for all projects
Get-Help .\install.ps1 -Detailed
```

The default tool set is `claude,codex`: Claude Code reads `.claude/skills`,
Codex reads `.agents/skills`, and neither reads the other's directory, so a
skill is copied to both. `-t agents` is the older name for `codex` and still
works. Re-running replaces the selected skills, supporting files included, and
leaves anything else alone; an upgrade is the same command again after `git
pull`. Selecting `architecture-review` automatically adds the two skills it
links to.

Each run also writes a manifest into every skills directory it installs to,
`<dest>/.ai-skills.json`, so a tool can tell which version a client sees:

```json
{
  "version": "1.28.0",
  "commit": "0123456789abcdef0123456789abcdef01234567",
  "skills": ["architecture-review", "oh-code-review", "oh-technical-writing"],
  "archive_sha256": null,
  "installed_at": "2026-10-01T12:00:00Z"
}
```

- `version`: the set's `VERSION`.
- `commit`: the commit installed from. That is the source checkout's `HEAD`, or
  `AI_SKILLS_COMMIT` when the source is not a checkout; otherwise `null`.
- `skills`: the skills this run installed into that directory, sorted. A
  subset install names only its subset, and skills left there by an earlier
  run are not claimed.
- `archive_sha256`: the SHA-256 of the archive installed from, passed in
  `AI_SKILLS_ARCHIVE_SHA256`; otherwise `null`. The one-liners always set it,
  for unverified and local archives too. A digest says what was installed, not
  that it was verified: compare it with the release's `SHA256SUMS` entry for
  `aiskills-<version>.tar.gz`.
- `installed_at`: UTC, ISO 8601.

The file is UTF-8 without a BOM and has LF line endings. It is replaced
whole on every run, and a dry run leaves it alone. Clients ignore it, since it
is not a skill directory. A consumer must treat a missing manifest, or a
`null` field, as unknown, never as a version: installs made before 1.28.0
have no manifest.

| Platform | Installer | User-level destinations | Status |
| --- | --- | --- | --- |
| Linux | `install.sh` | `~/.claude/skills`, `~/.agents/skills` | exercised (tests in `tests/test_install.py`, CI on `ubuntu-latest`) |
| Windows | `install.ps1` (PowerShell 5.1+) or `install.sh` under Git Bash | `%USERPROFILE%\.claude\skills`, `%USERPROFILE%\.agents\skills` | exercised (CI on `windows-latest`, one-liner under Windows PowerShell 5.1); Codex 0.156 lists the installed skills |
| macOS | `install.sh` | same as Linux | exercised before every release (tests and the one-liner on `macos-latest` in the release workflow) |

Clients, checked by `.github/check-clients.py` (the Clients workflow): each
client lists what it discovered, without a model call, after a user-level
install, a Claude Code only install, a user-level install with
`XDG_CONFIG_HOME` set, and a project install.

| Client | Version checked | Skills | Review-gates block |
| --- | --- | --- | --- |
| Claude Code | 2.1.322 | `~/.claude/skills`, `<repo>/.claude/skills` | `~/.claude/CLAUDE.md`; `CLAUDE.md` → `@AGENTS.md` |
| Codex | 0.167.0 | `~/.agents/skills`, `<repo>/.agents/skills` | `~/.codex/AGENTS.md`; `AGENTS.md` |
| OpenCode 1.x | 1.19.5 | all of the above; prompts as `/` commands | `~/.config/opencode/AGENTS.md`; `AGENTS.md` |
| OpenCode v2 | 2.2.6 | all of the above; prompts as `/` commands | `~/.config/opencode/AGENTS.md`; `AGENTS.md` |
| Gemini CLI | 0.67.0 | `~/.agents/skills`, `<repo>/.agents/skills` (project skills in trusted folders only) | `~/.gemini/GEMINI.md`; `GEMINI.md` → `@AGENTS.md` |

Here and below, `~/.config/opencode` stands for OpenCode's config directory:
`$XDG_CONFIG_HOME/opencode` when `XDG_CONFIG_HOME` is set, `~/.config/opencode`
otherwise. OpenCode reads it there, and the installers write there too.

### Cloud agents (Claude Code on the web, other hosted sessions)

A cloud session starts from a fresh container, so a user-level install from
an earlier session is gone. Put the one-liner in the environment's setup
script (for Claude Code on the web: the environment's settings, *Setup
script*), which runs before the session starts, so the skills are in
`~/.claude/skills` and `~/.agents/skills` when the agent loads them:

```bash
curl -fsSL https://raw.githubusercontent.com/BlackVS/aiskills/main/boot.sh | bash
```

Every session in that environment then has the skills, whichever repository it
works on. The alternative is a project-level install committed to the
repository (`curl -fsSL $B | bash -s -- . --agents-md` from its root), which also serves
everyone who clones it.

### Releases

`main` only changes through reviewed pull requests, and a release is a
`vX.Y.Z` tag on a commit of `main`. A release starts as a PR that rolls
`## [Unreleased]` into the new version and bumps `VERSION`. After it merges,
run **Actions → Release → Run workflow** on `main` with the version (for
example `1.22.1`). The workflow checks that `VERSION` and a `CHANGELOG.md`
section match, runs the checks, tags the tip of `main`, and publishes the
GitHub release with that section as its notes and the tree as `.tar.gz` and
`.zip` with `SHA256SUMS`. Pushing the tag yourself does the same:

```bash
git fetch origin && git tag -a v1.22.1 origin/main -m "aiskills 1.22.1" && git push origin v1.22.1
```

Releases run one at a time, and only the highest version is marked latest,
so a patch for an older line never becomes what the one-liners install. To
publish an existing tag again after a failed or cancelled run, run the
workflow with its version.

The sections below explain what each tool does with the files.

## Review gates

`agents/review-gates.md` says which review level each gate uses (pre-push
medium; pre-merge high by the implementer, with a second local reader for a
change of size M or more or on a sensitive surface; docs-only high), how
finely work is split into pull requests, and the rules around it. `--agents-md` / `-AgentsMd` writes it into the agent instructions as
a managed block between `<!-- aiskills:review-gates start -->` and `end`
markers; re-running replaces the block and leaves the rest of the file alone.
A block written before 1.27.0, when the set was named `ai-skills`, carries the
`<!-- ai-skills:review-gates start -->` marker and is replaced the same way.

Where it goes, and why:

- **Project**: `<repo>/AGENTS.md`. OpenCode and Codex read `AGENTS.md`
  (OpenCode v2 reads nothing else; v1 fell back to `CLAUDE.md`). Claude Code
  reads `CLAUDE.md` and Gemini CLI `GEMINI.md`, and both resolve `@file`
  imports, so the installer also makes sure `<repo>/CLAUDE.md` and
  `<repo>/GEMINI.md` each contain an `@AGENTS.md` import, creating a one-line
  file where there is none.
- **User (`--user`)**: `~/.claude/CLAUDE.md` for Claude Code, always. Each
  other client gets its own global file when its directory exists (that is,
  the client has run on this machine), created if absent, and nothing is
  created for a client that is not there:
  - OpenCode: `~/.config/opencode/AGENTS.md`. OpenCode v2 reads only
    `AGENTS.md`, the global one first and then every `AGENTS.md` from the
    working directory up to home, and no longer falls back to
    `~/.claude/CLAUDE.md` as v1 did.
  - Codex: `~/.codex/AGENTS.md`, its global instructions, with no fallback to
    the Claude or OpenCode files.
  - Gemini CLI: `~/.gemini/GEMINI.md`, its global context file.

Edit the text in `agents/review-gates.md` and re-run the installer; never edit
inside the markers.

The external-reviewer label protocol (`review-this` → `hands-reviewing` →
`hands-reviewed`, re-triggering, and per-PR model selection with
`review-this:<profile>` on sites that support it) is documented once, in
`skills/oh-code-review/references/external-review-labels.md`; the managed
block only carries the short rules and points there. The reference includes
the rule for telling a selection-capable site from a fixed-reviewer one (the
site's label list decides) and a known-sites table — update that table when a
deployment changes.

### No session links in git artifacts

No commit message, pull request description, comment or review carries a
link into an agent's session or conversation, on any remote. The rule is in
`agents/review-gates.md`, and the pre-push review checks it, with
`forge_gates.py check-links` where `forge-gates` is installed. Claude Code's
own attribution adds such a link: a `Claude-Session:` trailer to commit
messages and a session link under a pull request's footer. Turn that off in
the client, once per machine, in `~/.claude/settings.json`:

```json
{
  "attribution": {
    "sessionUrl": false
  }
}
```

After that, the client's attribution guidance names only the
`Co-Authored-By:` line, from the next request of a running session on. The
setting covers Claude Code's own attribution and nothing else: not other
clients, and not a link an agent writes into a text on its own, which the
rule and the pre-push check cover. The installers do not set it, because
they do not edit a client's settings.

## Enabling in a Claude Code project

Project-scoped (only this repo sees them):

```bash
mkdir -p /path/to/project/.claude/skills
cp -r skills/architecture-review skills/oh-code-review skills/oh-technical-writing /path/to/project/.claude/skills/
```

User-scoped (every project on this machine):

```bash
mkdir -p ~/.claude/skills
cp -r skills/* ~/.claude/skills/
```

Claude Code lists them as `/architecture-review`, `/oh-code-review`, and so on, and
also loads a skill on its own when the request matches the `description`.
The same `.claude/skills` and `~/.claude/skills` paths are also read by
OpenCode, see below. The
`triggers:` key in the frontmatter is OpenHands-specific and is ignored here.
The `oh-` prefix keeps the built-in `/code-review` available alongside.

Keep `references/` and `scripts/` next to each `SKILL.md`: the skills refer to
them by relative path. `architecture-review` refers to its siblings as
`../oh-code-review/...` and `../oh-technical-writing/...`, so install those three
together. `forge-gates` imports `../verify-delivery/verify_delivery.py`, so it
needs `verify-delivery` next to it. The installers add these siblings when
they are not selected.

## Enabling in OpenHands (Agent Canvas / agent-server)

Project skills, loaded for conversations whose workspace is that repository:

```bash
mkdir -p /path/to/repo/.openhands/skills
cp -r skills/architecture-review skills/oh-code-review skills/oh-technical-writing /path/to/repo/.openhands/skills/
```

User skills on the OpenHands host, loaded for every conversation:

```bash
mkdir -p ~/.openhands/skills
cp -r skills/* ~/.openhands/skills/
```

In the agent profile the corresponding loader must be on: `load_project_skills`
or `load_user_skills` in Settings → Agent (both were `false` on a test host on
2026-09-05; the public catalog was still reaching conversations through the GUI).
Because of the prefix these do not override the public catalog copies; both
stay available. The `triggers:` lines make `/archreview`, `/oh-codereview`,
`/oh-simplify` work as slash commands in the chat.

## Enabling in OpenCode

OpenCode (v1 and v2) discovers skills from several directories, and two of them
are the Claude Code and Codex paths, so the default install already serves it.

Project-level, any of:

```
.opencode/skills/<name>/SKILL.md
.claude/skills/<name>/SKILL.md      # shared with Claude Code
.agents/skills/<name>/SKILL.md      # shared with Codex / Gemini CLI
```

User-level, any of:

```
~/.config/opencode/skills/<name>/SKILL.md
~/.claude/skills/<name>/SKILL.md    # shared with Claude Code
~/.agents/skills/<name>/SKILL.md
```

So for a project that is used with both Claude Code and OpenCode, the Claude
Code install above is enough. For OpenCode only:

```bash
mkdir -p /path/to/project/.opencode/skills
cp -r skills/architecture-review skills/oh-code-review skills/oh-technical-writing /path/to/project/.opencode/skills/
```

Rules that matter here:

- The directory name is the skill's ID. v1 requires it to match
  `^[a-z0-9]+(-[a-z0-9]+)*$` and equal the frontmatter `name`, with a
  `description` of 1 to 1024 characters; v2 recommends the same pattern at 1 to
  64 characters for portable skills, treats `name` as a display label and
  enforces neither the pattern nor a description length. Every skill here
  satisfies the stricter v1 rules. `triggers:` is ignored, as in Claude Code.
- The agent loads a skill on demand through its native `skill` tool, choosing
  it from the `description`: v1 takes `skill({ name: "oh-code-review" })`, v2
  `skill({ id: "oh-code-review" })`.
  In v2 the same skills also appear in the slash-command catalog, so
  `/oh-code-review` works as a user command (frontmatter `slash: false` hides
  one; `metadata: {opencode/autoinvoke: false}` keeps it out of the model's
  list). v1 has no slash form: just ask, or name the skill in the prompt.
- When two sources define the same ID, the later-registered one wins: v2
  registers `.claude/skills` first, then `.agents/skills`, then
  `~/.config/opencode/skills`, then the project's `.opencode/skills`. Installing
  the same skill in more than one of them is harmless; they are identical
  copies.
- **Prompts as commands**: with `-p`, the `opencode` tool copies `prompts/*.md`
  into `.opencode/commands/` (project) or `~/.config/opencode/commands/`
  (user), where each file is a `/<name>` command (`/code-review`, ...). A
  user-level `-p` run also does this without `-t opencode` whenever
  `~/.config/opencode` exists. v2's preferred directory is `commands/`; both
  versions read it (v1 also read the singular `command/`).
- **Instructions**: v2 reads `AGENTS.md` only (global
  `~/.config/opencode/AGENTS.md`, then every `AGENTS.md` from the working
  directory up to home); the `--agents-md` rules above put the gates block
  there.
- Skills can be gated per name in `opencode.json`:

  ```json
  {
    "permission": {
      "skill": { "*": "allow", "oh-agent-readiness-report": "ask" }
    }
  }
  ```

  Built-in agents can override this under `agent.<name>.permission.skill`, or
  turn skills off entirely with `"tools": { "skill": false }`.
- Only `SKILL.md` is injected when loaded. `references/` and `scripts/` are read
  by the agent with its normal file tools, so keep them in place next to
  `SKILL.md` and keep the three sibling skills together as noted above.

Docs: https://opencode.ai/v2/docs/skills/, https://opencode.ai/v2/docs/instructions/,
https://opencode.ai/v2/docs/commands/ and https://opencode.ai/v2/docs/migrate-v1/
(checked 2026-09-24); v1: https://opencode.ai/docs/skills/ (checked 2026-09-05).
Exercised with OpenCode 1.18.3 on Windows (`opencode debug skill` lists the
skills from all three project directories and from the user-level ones), and
on Linux by the Clients workflow with 1.19.5 and v2.2.6: both list the
skills from `.agents/skills` and, when that is the only copy, from
`~/.claude/skills`, and both register the prompts in
`~/.config/opencode/commands` as `/` commands. v2 installs separately from
1.x (`npm install -g @opencode/cli`, or `curl -fsSL https://opencode.ai/v2/install | bash`;
see https://opencode.ai/download). Its server API lists skills (`/api/skill`)
and commands (`/api/command`) as separate catalogs, so whether skills also
appear among the `/` commands is taken from the v2 documentation, not
observed. 1.x and v2 keep their data in the same place, and 1.x refuses to
start on data v2 has written ("Database is not empty and has no session
table"): use one version per home directory. Both read their config from
`$XDG_CONFIG_HOME/opencode` when `XDG_CONFIG_HOME` is set, and the installers
write there too, as the note under the clients table says.

## Enabling in Codex CLI

Codex discovers skills, in this order, from `.agents/skills/` in the working
directory, its parent folders and the repository root, then `$HOME/.agents/skills/`
(`%USERPROFILE%\.agents\skills` on Windows), then `/etc/codex/skills`, then its
own built-ins (`~/.codex/skills/.system`, not a place for ours). The `codex`
tool, part of the default set, installs there:

```bash
./install.sh /path/to/project                # default set: Claude Code and Codex
./install.sh --user -t codex                 # Codex only, every repo on this machine
```

Docs: https://developers.openai.com/codex/skills (checked 2026-09-24). Verify
after installing: restart Codex, type `/skills`; headless,
`codex exec --skip-git-repo-check "List the skills available to you, one per line"`
names them. A skill whose frontmatter is not strict YAML (an unquoted `: ` in
`description`, say) is silently skipped by Codex while Claude Code still loads
it; `tests/test_skill_frontmatter.py` catches that.

How the pieces land in Codex:

- **Skills**: picked implicitly from the `description`, or explicitly — type
  `$` to mention a skill by name, `/skills` to list what's loaded. Frontmatter
  needs `name` + `description`, which every skill here has; `triggers:` is
  ignored. Skills load at session start, so restart Codex after installing.
- **Review gates block**: project-level, Codex natively reads `<repo>/AGENTS.md`,
  which `--agents-md` writes — nothing extra needed. User-level it reads only
  `~/.codex/AGENTS.md`; `--user --agents-md` writes the block there, creating
  the file, whenever `~/.codex` exists (see "Review gates" above).
- **Prompts**: `--user --prompts` also copies `prompts/` to `~/.codex/prompts/`
  when `~/.codex` exists; each file becomes a `/prompts:<name>` command in the
  CLI. Codex has deprecated custom prompts in favor of skills, but they still
  work and are the closest match for our fill-in prompt texts.

Docs: https://developers.openai.com/codex/skills (checked 2026-09-11).

## Other agents

Gemini CLI reads the same `SKILL.md` layout from `.agents/skills/` (repository)
and `~/.agents/skills/` (user), which the default tool set already fills; list
them with `gemini skills list`. It loads project skills and project context
only in a folder you have trusted. Its instructions file is `GEMINI.md`, not
`AGENTS.md`: `--agents-md` gives `<repo>/GEMINI.md` an `@AGENTS.md` import,
and with `--user` writes the block into `~/.gemini/GEMINI.md` when `~/.gemini`
exists. Anything else: paste the `SKILL.md` body into the system prompt or
`AGENTS.md`.

## Verifying delivery

`verify-delivery` is for an agent that has to record a pull request as
delivered, typically a team coordinator writing evidence into its team
system. It asks the forge, read-only, and confirms four things: the required
reviews are `READY_FOR_HUMAN_MERGE` at exactly the final head (by default the
local `oh-code-review` pre-merge review and an external reviewer's, in the
`[<reviewer> review] reviewed at head <full-sha>` format, posted by an author the
repository trusts: a listed account, or on GitHub an owner, member or
collaborator), the PR was merged by a
person, the merged content is the reviewed content (the same tree, or after a
base-only update the same patch identity), and CI on the merge commit is green. Its helper, `skills/verify-delivery/verify_delivery.py`,
uses only the Python standard library and works against GitHub, Gitea and GitLab (merge requests):

```bash
python3 skills/verify-delivery/verify_delivery.py --pr https://github.com/OWNER/REPO/pull/123
```

It prints one JSON document (`verdict`, `checks`, and `evidence` only when
confirmed) and exits 0 confirmed, 3 not confirmed, 4 pending or retryable, 2
usage error. The token is read from Git's credential helper (the store
`git push` over https uses), or from the file an environment variable names
when one is set; never from the command line, and it never appears in the
output. Review patterns,
review author allowlists, the required count, a merger allowlist, bot accounts and known-flaky checks are
options; `SKILL.md` documents them and how to read the result. The helper is
tested offline against recorded API responses for all three forges
(`tests/test_verify_delivery.py`).

`forge-gates` covers the steps before delivery from the same code. Its
helper, `skills/forge-gates/scripts/forge_gates.py`, imports
`verify_delivery.py` from the sibling skill (the installers install
`verify-delivery` whenever `forge-gates` is selected):

```bash
python3 skills/forge-gates/scripts/forge_gates.py request-review --pr https://github.com/OWNER/REPO/pull/123 --head <full SHA>
python3 skills/forge-gates/scripts/forge_gates.py wait-review --pr https://github.com/OWNER/REPO/pull/123 --head <full SHA>
python3 skills/forge-gates/scripts/forge_gates.py gates --pr https://github.com/OWNER/REPO/pull/123
python3 skills/forge-gates/scripts/forge_gates.py post-review --pr https://github.com/OWNER/REPO/pull/123 --body-file review.md --dry-run
python3 skills/forge-gates/scripts/forge_gates.py install-hook
python3 skills/forge-gates/scripts/forge_gates.py record-review --head <full SHA> --level medium --verdict clean --review-file review.md
```

`request-review` adds the existing request label for the pushed head, only
when the pull request is open at that head, no request or working label is on,
no review of the head exists and the label is defined on the forge (it never
creates one), and then waits as `wait-review` does.
`wait-review` waits for the external reviewer's comment for the pushed head
(any abbreviation of 7 to 40 digits, trusted authors only; a failure comment
correlated with the latest request label ends it too). `gates` says whether
the head is ready: open, not a draft, the required reviews READY at the head
(or carried from an older head whose change is the same), CI green at the
head. `merge-check` prints `verify-delivery`'s document. `post-review` posts
a review file as one new comment only when its header names the current head
by its full SHA, `VERDICT` and the verdict stand on lines of their own, the
attribution line is there and no session link or `--deny-file` entry
appears; it never edits a comment. `check-links` reads commit messages
(`--commits origin/main..HEAD`) and files such as a pull request description
(`--file`) for a session link before a push, without a forge. `install-hook`
writes a git `pre-push` hook into the repository (never over a hook it did
not write, and into a hooks directory from the global or system git
configuration only with `--shared-hooks-path`). From then on git refuses a
push whose head has no clean review at medium or above recorded by
`record-review`, the last step of the pre-push review. It takes the written
review as `--review-file`, refuses a file that is not a review of that
commit, and is run on its own after the review's result is written out.
`uninstall-hook` removes the hook. The installers do not install the hook: a
repository opts in with that command. A person skips it for one push with
`AISKILLS_PRE_PUSH_SKIP="<reason>" git push ...`, which is printed and
named by the next review. Without a token
file, the token comes on GitHub from `gh auth token --hostname` for the API's
own host, with the CLI's global token variables removed, and on Gitea and
GitLab from Git's credential helper, as `verify-delivery` reads it. Tests:
`tests/test_forge_gates.py`, `tests/test_check_links.py` and
`tests/test_pre_push.py`.

In an aimem project, `request-review`, `wait-review`, `gates` and
`merge-check` take the external review policy from the project's review
gates record, read with `aimem project gates show --json` in the checkout.
What a host needs before it takes the skill set is an aimem client of v0.20.0
or later; an older one stops these commands with exit 7 and a line that says
to upgrade it. A project whose record is not set keeps the rule before
1.51.0 (the external review is required, from the accounts trusted as
before), and the summary line names `aimem project gates set`, the command a
person runs on the hub host to set it. Any other failure to read the record
stops the command with exit 7: ask a person (`skills/forge-gates/SKILL.md`).

## Compatibility rules

The set is used from Linux, Windows and macOS (all three in CI), in
Claude Code, OpenCode and Codex. Every change must keep working in all
combinations (`python3 -m unittest discover tests` runs the checks):

- **No symlinks.** Copy shared files instead (see the criteria.md note below).
  Symlinks do not survive a Windows checkout or `cp` on some filesystems.
- **LF line endings** for `*.sh` and every `*.md`, enforced by `.gitattributes`.
  Bash will not run a CRLF script.
- **Executable bit** on `install.sh` and every `scripts/*.sh`, committed with
  `git update-index --chmod=+x <file>` so it survives a fresh clone.
- **Two installers, one feature set.** Any flag added to `install.sh` is added to
  `install.ps1` in the same change, and both are tried on a scratch repo.
- **Scripts shipped inside a skill** are bash today; the skill text must say
  how to run them on Windows (Git Bash or WSL) until a PowerShell port exists.
- **Tool-neutral frontmatter.** `name` matches `^[a-z0-9]+(-[a-z0-9]+)*$` and
  equals the directory name, `description` is 1 to 1024 characters. Those are
  OpenCode's documented limits, and every skill here stays within them, which
  Claude Code loads without complaint. `triggers:` is OpenHands-only and
  ignored elsewhere, so nothing may depend on it. The frontmatter must be
  strict YAML: a `description` containing `: ` is quoted, because Codex drops a
  skill it cannot parse while Claude Code loads it anyway.
- **Relative paths only** inside skills; cross-skill references use `../<name>/`.
- **Trigger by description, not by slash command.** OpenCode has no slash
  commands, so each `description` must be enough for the agent to pick the
  skill on its own.

## Keeping in sync with upstream

```bash
git clone --depth 1 https://github.com/OpenHands/extensions /tmp/ext
diff -ru /tmp/ext/skills/code-review skills/oh-code-review
```

Upstream locations: `skills/code-review`, `skills/code-simplifier` and
`skills/technical-writing` at the repo root; `agent-readiness-report` and
`improve-agent-readiness` under `plugins/onboarding/skills/`. In those two,
upstream's `references/criteria.md` is a symlink to the shared
`plugins/onboarding/references/criteria.md`; this repo stores it as a real file
in each skill (symlinks do not survive on Windows), so diff against the shared
file. Expect small diffs from the `oh-` renames and cross-reference updates.

`architecture-review` and `prompts/` are local and have no upstream.

## Process sets

[The aimem process set](https://github.com/BlackVS/aimem/tree/master/processes/aimem),
a Git-pinned handbook, READY/DONE checklists and task templates for aimem
session bootstrap, lives in the aimem repository and is selected from there
(`aimem process select https://github.com/BlackVS/aimem.git <release tag> -p <project>`).
ai-skills carried a copy up to 1.34.0 and a pointer in 1.35.0 and 1.36.0.
Selections pinned to one of those ai-skills commits keep working, since a hub
stores the files of the commit it selected. Selecting a process does not
install or update skills.

## License

Two licenses apply. The upstream-derived skills under `skills/oh-*/` keep the
MIT license of [OpenHands/extensions](https://github.com/OpenHands/extensions)
for their upstream portions; everything else, including the changes made here,
is under the [PolyForm Noncommercial License 1.0.0](LICENSE). See
[`NOTICE.md`](NOTICE.md) for which license covers which files, and
[`LICENSES/MIT-OpenHands.txt`](LICENSES/MIT-OpenHands.txt) for the upstream
notice.
