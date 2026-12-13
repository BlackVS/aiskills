# Updating a hands site after an aiskills release

Operator checklist for whoever runs a `hands` review deployment (site A,
site B, or a new site). The receiver code never changes for a skill release;
only the rendered prompt does, and sometimes the agent-facing gates block.

## Every release

```sh
cd aiskills && git fetch --tags && git checkout vX.Y.Z             # the release; or refresh the local copy on hosts that cannot reach the repo
python3 consumers/openhands-review-hook/render.py --check          # every example site must print OK
python3 consumers/openhands-review-hook/render.py \
        <site file> > <PROMPT_FILE>   # per prompt the receiver uses
```

- The copy is checked out at the release tag, so that the prompt is rendered
  from the release's template and the installer takes the release's skills
  and block. `git pull` on the default branch instead gives whatever has been
  merged since, released or not.
- `<PROMPT_FILE>` is the receiver's `PROMPT_FILE` (site A: `review_prompt.txt`
  and, for the GitHub poller, `github_review_prompt.txt`; site B:
  `/opt/openhands/hooks/review_prompt.txt`). The new `runtime/` receiver reads
  it per trigger; no restart. Legacy receivers load it at module startup:
  restart those services while idle after replacing their prompt files.
- Hosts that read the skill from a local copy (site B) also refresh that copy
  (`skills/oh-code-review`, `skills/oh-technical-writing`). A site whose
  `SKILL_SOURCE` names a release tag changes the tag in its site file before
  it renders ("The skill the reviewer follows" below).
- Re-apply the review-gates managed block wherever the site's agents read it,
  and refresh the skills installed beside it: `./install.sh --user --agents-md`
  with the options of the site's first install ("The block and the installed
  skills" below), or `--agents-md <repo>`. The block tells the agent that
  *receives* a review what the verdict and dispositions mean.
- Read which release each part of the site is at now (the next section).
- Verify with one `review-this` on a small PR: the comment starts with the
  marker line, then the skill's first section, and ends with a verdict the skill
  defines. Watch the receiver journal for `review done`.

## Which release each part of a site is at

Different steps update the parts of a site, so one part can stay behind
without an error anywhere: one site had current prompts while its managed
block and its installed skills were those of a release six weeks older. After
an update, read each part from the copy of the repository the update ran
from:

```sh
git describe --tags; cat VERSION            # the copy itself: `vX.Y.Z` alone when it is the release
python3 consumers/openhands-review-hook/render.py <site file> | cmp - <PROMPT_FILE>   # each prompt
head -4 <PROMPT_FILE>                       # step 1: where the reviewer reads the skill from
for s in oh-code-review oh-technical-writing; do diff -rq skills/$s <local copy>/skills/$s; done   # a site that reads it from a local copy
cat <skills dir>/.ai-skills.json            # the installed skills: "version" and "skills"
for s in $(ls skills); do diff -rq skills/$s <skills dir>/$s; done
sed -n '/aiskills:review-gates start/,/aiskills:review-gates end/p' ~/.claude/CLAUDE.md |
  sed '1d;$d' | cmp - agents/review-gates.md           # each file that carries the block
```

- `cmp` prints nothing when the two are equal: the prompt is this copy's
  render of the site file, and the block is this release's. Run the last
  command for every instructions file the site's agents read
  (`~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, a repository's `AGENTS.md`).
- `diff -rq` prints nothing for a skill that equals this release, and names
  one that differs or is absent. Read what the loops print: a loop's exit
  status is that of its last skill alone.
- `<local copy>` is the directory step 1 of the prompt names, for a site that
  reads the skill from a local copy (site B: `/opt/openhands/hooks/aiskills`).
  Step 1 prints the same path whether that copy is this release or an older
  one, so the copy is compared.
- `<skills dir>` is a directory the installer wrote skills into:
  `~/.claude/skills` (Claude Code), `~/.agents/skills` (Codex),
  `${XDG_CONFIG_HOME:-$HOME/.config}/opencode/skills` (OpenCode, which reads
  `$XDG_CONFIG_HOME` when it is set), `~/.openhands/skills` (OpenHands). Run
  both commands for every one the site uses. Each has its own manifest, and an install run
  refreshes only the directories its `--tool` names, so one can be this
  release while another is not.
- The manifest's `version` is the release of the last install run into that
  directory and holds only for the skills in its `skills` list: a skill that
  run did not select keeps the content it had.
- `~` is the home of the user the installer ran as. Where the agents run in a
  container as another user, their home is a directory of the host mounted
  into it, and the installer's home has to resolve to that directory.
- The runtime modules and the app are compared file by file, as "Runtime
  code and the Canvas app" below describes.

### The block and the installed skills

`./install.sh --user --agents-md` without another option replaces the three
core skills (`architecture-review`, `oh-code-review`, `oh-technical-writing`)
in `~/.claude/skills` and in `~/.agents/skills`, creates either directory
when it is absent, and writes a manifest into each. It then writes the block
for four clients: always into `~/.claude/CLAUDE.md` (Claude Code), and into
the instructions file of each of the other three whose directory exists:
`${XDG_CONFIG_HOME:-$HOME/.config}/opencode/AGENTS.md` (OpenCode),
`~/.codex/AGENTS.md` (Codex) and `~/.gemini/GEMINI.md` (Gemini CLI).
OpenHands gets no block. A site that was installed with other options
repeats them at every update, or the run leaves it mixed: after a first
install with `--skills all`, a run without it refreshes three skills, leaves
the others at the old release and writes a manifest that lists only the
three. In the same way a site that holds skills
for two clients names both at every update (`--tool claude --tool codex`), or
the directory of the one left out stays at the old release. For a site that
holds every skill, for Claude Code only:

```sh
./install.sh --user --agents-md --skills all --tool claude --dry-run   # what the run would write
./install.sh --user --agents-md --skills all --tool claude
```

`--tool` chooses where the skills go. The block goes into
`~/.claude/CLAUDE.md` and into the instructions file of each other client
whose directory exists when the block is written, whatever `--tool` says.
One case follows from that: a first install with `--tool opencode` creates
OpenCode's directory for its skills, so the same run also writes the block
into OpenCode's `AGENTS.md`, and the dry run before it does not list that
file.

The installer writes each instructions file anew, so the file then belongs
to the user that ran it. Where a client runs as another user and writes to
its own instructions file, give the file back to that user after the run
(`chown`), and check that this user can read the installed skills.

### The skill the reviewer follows

`SKILL_SOURCE` in the site file becomes step 1 of the prompt: where the
reviewer reads the skill at every run. It takes one of three forms:

- A clone with no branch named (the `site-a` examples). The reviewer follows
  the default branch as it is at the moment of the review, so the skill
  changes with every merge here, released or not, while the prompt stays the
  one last rendered. The skill can then name a step that the installed prompt
  does not yet ask for.
- A clone of a release tag:
  `git clone --branch vX.Y.Z --depth 1 https://github.com/BlackVS/aiskills.git`.
  The skill and the prompt are then the same release, and the skill changes
  only when the operator changes the tag in the site file and renders again.
  A site that misses a release stays whole on the release before it.
- A local copy (site B): the release that copy was last refreshed to.

Name the release tag unless the site is meant to follow unreleased work.

## If the site's plumbing changes

tea/gh syntax, credential model, where the skill is read from, forge or hands
URL: edit the site's own site file (start from the closest example in `sites/`;
all six variables are documented in README.md), run `--check`, re-render. Never edit the template for a site
difference, and never hand-edit a rendered prompt — the next render overwrites it.

## Runtime code and the Canvas app

`runtime/` (the receiver modules and unit files) and `auto-reviews/` are
deployed **from this repository** and never edited in place on a site.
`/opt/openhands/hooks` is not a checkout: an in-place fix has no commit, and
the next deploy from the repo silently reverts it — 1.11.0 exists because
exactly that happened. To change receiver or app code: branch here, run
`python3 -m unittest test_review_control test_adapters test_discovery
test_canvas_integration` from `runtime/` (the integration cases run only
where the SDK is installed, inside the Canvas container or a virtual
environment with the image's SDK versions, with `OH_PERSISTENCE_DIR` set to a
fresh `/tmp/auto-reviews-test-*/state` and a test-only `OH_SECRET_KEY`, as
AUTO-REVIEWS.md "Verify" describes — elsewhere they skip, so a green run
without the SDK has not exercised the SDK store) and the browser fixture in
`tests/test_extension.html`, review, merge, then deploy.

Deploying: back up the current files to
`/opt/openhands/backups/<change>-<UTC timestamp>/`; copy the modules **as
bytes** (`git archive`, `tar`, `scp` — not a Windows text tool: a PowerShell
`Set-Content`/`Out-File` copy turned `⚠️` into `??????` on one site); restart
only the affected idle service, by what each one loads at start:
`review-hook` and `github-review-poller` import their own module plus
`review_policy.py` and `review_runner.py`, so a change to any of those four
needs the matching receiver restarted; `review-control` imports
`review_control.py` and `review_policy.py`; `canvas_discovery.py` is re-read
from disk on every request and the rendered prompt per trigger, so neither
needs a restart. Re-install and enable the app from the repo path. Then verify
per file, not per directory: `cmp` each of the seven runtime modules and the
three unit files against the site's copies, and the two app files against the
installed app. Site-only files in the hooks directory (env files, rendered
prompts, `review-settings.json`) and repo-only files in `runtime/` (tests) are
expected and are not drift; a differing module is.

## Release notes for operators

| Release | What a site must do |
| --- | --- |
| 1.51.1 | The Auto Reviews page (app 0.2.11) says why Save is unavailable: a line under the buttons names each reason with its role, the select at fault gets a red border, and warnings and advisories are colored. Re-install the Auto Reviews app: copy `auto-reviews/extension.js` and `auto-reviews/canvas-extension.json` over the installed app, then reload the browser tab. For the page alone, no service restarts, and the page needs no runtime change. To see that it took effect: the page's app version is 0.2.11, and with a selection Save cannot take (for example a role's Model left on an entry marked "not advertised") the line "Save is unavailable until:" names that role. The review hook's runtime changed only for its tests (#182): `review_runner.py` gains `longer_wait`, which `review_hook.py` and `github_review_poller.py` now import, and both receivers log `review released: REPO#N` once a run has released its pull request. A site takes one of two paths. Either it deploys the page only and keeps the runtime it has, which reviews as before (1.51.0 changed none of the runtime). Or it deploys the page and the three runtime files together, then restarts `review-hook` and `github-review-poller` while idle. Never deploy `review_hook.py` or `github_review_poller.py` without the 1.51.1 `review_runner.py`: that receiver then stops at start with `ImportError: cannot import name 'longer_wait'`. A real host sets neither `REVIEW_FORGE_READ_SECONDS` nor `REVIEW_OWN_WINDOW_SECONDS`. forge-gates no longer stops with exit 7, as 1.51.0 did, in an aimem project whose review gates record is not set (#184): it applies the rule before 1.51.0, so setting the record is not a precondition of this release; an aimem client of v0.20.0 or later is. Re-apply the block and refresh the installed skills wherever the site's agents read them, as "Every release" says. The prompt template is that of 1.51.0: a site already on 1.51.0's prompt need not re-render it, a site coming from 1.50.x follows the 1.51.0 row first (re-render and install every prompt), and a site that clones a release tag changes it to `v1.51.1` in the site file, renders and installs the prompt, as "Every release" says. |
| 1.51.0 | The review-gates block and the installed skills changed: `oh-code-review` gives a stated, unconfirmed narrowing of a criterion the disposition `SCOPE_CHANGE`, which returns the pull request with a fixed `SCOPE-DECISION:` line after `RETURN_TO_IMPLEMENTATION` and asks for no code, and its `SCOPE-OWNERS:` line names what the guide's "Scope owners" line holds; forge-gates `gates` answers exit 6 (`scope_decision`) for that state, and `request-review` allows a repeat request at the same head after a comment from an account whose disposition binds. forge-gates also reads the project's review gates record from aimem (#180): where the site's agents run these commands in an aimem checkout, set the record on the hub and use aimem v0.20.0 or later, or the commands stop with exit 7. Re-apply the block and refresh the installed skills wherever the site's agents read them, as "Every release" says. The prompt template changed too: it no longer tells the reviewer to compute the verdict from blockers alone, so every site re-renders the prompt and installs it for this release, whatever its clone ("Every release"; a legacy receiver is restarted while idle). The runtime is unchanged: the verdict word stays one the runner reads, and the external reviewer reads the new rule from the skill ("The skill the reviewer follows"). A clone of a release tag: change the tag in the site file before rendering. A local copy (site B): refresh it first. To see that it took effect, `grep -c "SCOPE-DECISION: no code is asked for" <skill copy>/skills/oh-code-review/references/dispositions.md` prints 1 on the copy the reviewer reads; `grep -c "from blockers alone" <PROMPT_FILE>` prints 0 on each installed prompt; the instructions file the block was written into contains `no code is written for it`. |
| 1.50.3 | The Auto Reviews page admits whoever Canvas admits: besides the site's `LOCAL_BACKEND_API_KEY`, a request Canvas's own `GET /api/settings` answers with 2xx for the same `X-Session-API-Key` and `Authorization` headers. Where Canvas checks session keys nothing changes; where it does not (a site that sets `LOCAL_BACKEND_API_KEY` runs without them), the page opens in every browser that can open Canvas, as the rest of Canvas already does. Deploy `review_control.py`, then restart `review-control` while idle; the review receivers do not load it. `OPENHANDS_API` (default `http://127.0.0.1:8000`) must reach Canvas from the service, as it already must for the receivers. To see that it took effect: `curl -s -o /dev/null -w '%{http_code}' <proxy origin>/api/review-control/status` without a key answers what `<proxy origin>/api/settings` answers without one. |
| 1.50.2 | The review settings helper works on agent-canvas 1.48.0 (SDK 1.66), where every helper action failed with "Discovery failed" and the Auto Reviews settings page listed no providers. Deploy `canvas_discovery.py`; no service restarts, because `review-control` reads the file at every helper action and the review receivers do not load it. To see that it took effect: `cmp` of the deployed `canvas_discovery.py` against the release's prints nothing, and the Auto Reviews settings page lists the site's providers. |
| 1.50.1 | The review-gates block and the installed skills changed: the review rule adds five rules for a change to a guard, and `oh-code-review`'s dispositions say the reviewer's part (#172); verify-delivery and forge-gates read an answer of another shape as `malformed`, never a pass, instead of a traceback (#171). Re-apply the block and refresh the installed skills wherever the site's agents read them, as "Every release" says. The prompt template and the runtime are unchanged; the external reviewer reads the new section from the skill ("The skill the reviewer follows"). A clone of a release tag: change the tag to `v1.50.1` in the site file, render the prompt and install it (a legacy receiver is restarted while idle). A local copy (site B): refresh it to 1.50.1. A clone with no branch named: nothing for the reviewer's skill. To see that it took effect, `grep -c "A guard's table" <skill copy>/skills/oh-code-review/references/dispositions.md` prints 1 on the copy the reviewer reads; for a clone of a release tag, the installed prompt file names `v1.50.1`; the instructions file the block was written into contains `A break-it pass before the first external request`. |
| 1.50.0 | The review-gates block and the installed skills changed: forge-gates `gates` answers exit 5 (`person_merge_only`) for a pull request whose counted READY review carries an `OWNER-RISK:` line (#168), and the review rule of `oh-code-review` lets a project's coordinating session merge such a pull request, and write an `OWNER-ROUNDS:` line, on the person's word given in its own conversation (#169). Re-apply the block and refresh the installed skills wherever the site's agents read them, as "Every release" says; an installed forge-gates older than 1.50.0 has no exit 5, so refresh it before relying on that answer. The prompt template and the runtime are unchanged; the external reviewer reads the new rule from the skill ("The skill the reviewer follows"). A clone of a release tag: change the tag to `v1.50.0` in the site file, render the prompt and install it (a legacy receiver is restarted while idle). A local copy (site B): refresh it to 1.50.0. A clone with no branch named: nothing for the reviewer's skill. To see that it took effect, `grep -c "coordinating session may write it" <skill copy>/skills/oh-code-review/references/dispositions.md` prints 1 on the copy the reviewer reads; for a clone of a release tag, the installed prompt file names `v1.50.0`; the instructions file the block was written into contains `it is where the session asks the person`. |
| 1.49.2 | A review that fails because the API key reached its usage limit says so (with the date access returns, when the provider names it) instead of "the model rejected the request as configured". Deploy `review_runner.py`, then restart `review-hook` and `github-review-poller` while idle; `review-control` does not load it. To see that it took effect: `cmp` of the deployed `review_runner.py` against the release's prints nothing. |
| 1.49.1 | Auto Reviews lists every model of an Anthropic API connection, not only the first page of its model list. Deploy `canvas_discovery.py`; `review-control` needs no restart for it: it reads the helper's source at each request, and the functions it imports from the module are unchanged. The prompt template, the skills and the block are those of 1.49.0, so the "Every release" steps change only the release they name: a site whose `SKILL_SOURCE` clones a release tag changes the tag to `v1.49.1`, renders again and installs the prompt (the `runtime/` receiver reads it at its next trigger; a legacy receiver is restarted while idle after its prompt file is replaced). To see that it took effect: `cmp` of the deployed `canvas_discovery.py` against the release's prints nothing, and the Auto Reviews page lists the connection's models as before (a list longer than one page of 1000 models also shows the later ones). |
| 1.49.0 | The review-gates block says where a repository names its scope owners and that an agent asks the operator for them, and forge-gates `request-review` reports the line's state on Gitea and GitLab. The prompt template, the review rules and the runtime are unchanged; inside `oh-code-review` only the guide template's "Scope owners" line changed. Re-apply the block and the installed skills with the options of the site's first install ("The block and the installed skills" above). A site whose `SKILL_SOURCE` clones a release tag changes the tag to `v1.49.0`, renders again and installs the prompt: the `runtime/` receiver reads it at its next trigger, and a legacy receiver is restarted while idle after its prompt file is replaced ("Every release" above). A site that reads the skill from a local copy refreshes that copy, so the comparison in "Which release each part of a site is at" prints nothing. To see that it took effect: each instructions file the site's agents read contains `asks the operator what to write there`, and the installed skills' manifest names `1.49.0`. |
| 1.48.0 | A Canvas provider connection of the Anthropic kind lists its models and passes Test on the Auto Reviews page, and a reviewer chosen from it runs as `anthropic/<model>`. Deploy `canvas_discovery.py` and restart `review-control`; the app is unchanged. Keep the connection's base URL at `https://api.anthropic.com` (no `/v1`): Canvas chats on the same connection add `/v1/messages` themselves. Also read which release each part of the site is at ("Which release each part of a site is at" above): a managed block or installed skills left at an older release are re-applied with the options of the site's first install, and a site that clones the skill without a branch can name the release tag instead. Also, for the skill's rule: the fail-safe test counts only protected data, and a review that does not count a disposition says so in one `SCOPE-OWNERS:` line. The prompt template is unchanged; what a site does depends on the form of its `SKILL_SOURCE` ("Which release each part of a site is at"): a clone with no branch named does nothing, since the next review reads the new text; a clone of a release tag changes the tag in the site file and renders again, then installs the prompt; a local copy is refreshed. **On a forge that reports no owner role (Gitea, GitLab), each reviewed repository names its scope owners in the "Scope owners" line of its `.agents/skills/custom-codereview-guide/SKILL.md` on the base branch before its first disposition**: without it no disposition binds, the owner's own included. To see that it took effect: `head -4 <PROMPT_FILE>` names where the reviewer reads the skill from, and that source's `skills/oh-code-review/references/dispositions.md` contains `SCOPE-OWNERS:` (`grep -c 'SCOPE-OWNERS:' <source>/skills/oh-code-review/references/dispositions.md` prints 1); and on such a repository a disposition by a named account is counted by the next repeat review. |
| 1.47.0 | A repeat review reads every earlier review on the PR and the scope owner's comments disposing their findings, and applies the skill's new "Repeat reviews" rule (`references/dispositions.md`). Re-render the prompt (`render.py`) and install it; no service restart. Check that the site's `CLONE_AND_FETCH` gives the reviewer a way to read the PR's comments: the example sites now name one for each forge (GitHub: `gh pr view --comments`; Gitea: `tea api '/repos/{repo}/issues/{num}/comments'`). A site that reads the skill from a local copy refreshes it. To see that it took effect: the installed prompt contains `OWNER-ROUNDS:`; the comment-reading command, run by hand with the reviewer's credentials, lists a PR's comments; and a second `review-this` on a small PR after a new commit gives a review that refers to the earlier one. |
| 1.45.1 | A save the provider refuses now tells the person which role was refused and whether its model or its effort is no longer offered, in place of the general "discovery or settings unavailable" text. Deploy `canvas_discovery.py` and `review_control.py` together and restart `review-control`; the app is unchanged. Nothing to configure. Also in this row, in the same two files: the service answers a save whose role is no selection (no model, a provider that is no `kind:name`, an unknown field) as 400 before it asks the helper, and takes a `refused` answer for a refused selection only on a save. |
| 1.45.0 | The Auto Reviews page shows how each account connection's login stands (valid until when, ending within a week, ended, missing, unreadable), and a review that fails because its account agent could not authenticate says so on the PR and names the fix. Deploy `canvas_discovery.py` and `review_runner.py`, then restart `review-hook`, `github-review-poller` and `review-control` while idle; re-install the Auto Reviews app (`extension.js`) for the login lines. After the restart, the provider list shows a login line under each account connection. Nothing to configure: the helper reads the adapters' own login files inside the Canvas container, presence and dates only. Also in this row: the Codex account connection offers the efforts `max` and `ultra` beside `low`–`xhigh`, each model only those the adapter lists for it. Deploy `canvas_discovery.py` and `review_control.py`, restart `review-control` and re-install the app (`extension.js`). A save now sends all its roles to the helper in one call, which asks each provider for its models once and checks every role before the first profile is written. `max` and `ultra` need an agent-canvas whose SDK takes them as the suffix of a `model/effort` id (observed with agent-canvas 1.41.0); verify with a no-tools conversation on the saved profile, whose agent state names the effort it ran at. A Codex profile without an effort runs at the adapter default, which can be `low`: check the saved primary. |
| 1.44.0 | The receivers write `forge-status-github.json` and `forge-status-gitea.json` to `REVIEW_RUNS_DIR`, and the Gitea receiver sweeps the org's open PRs every 5 minutes for a request whose webhook was lost (`SWEEP_MINUTES`, `0` turns it off). Deploy `review_runner.py`, `review_hook.py`, `github_review_poller.py` and `review_control.py`, then restart `review-hook`, `github-review-poller` and `review-control` while idle; re-install the Auto Reviews app (`extension.js`) for the status lines. After the restart, the page lists both forges as reachable within one poll interval. The GitHub poller also skips a PR with more than one explicit reviewer label (with one note on it) instead of stopping every poll: it is in the same `github_review_poller.py`. |
| 1.37.0 | A review conversation that the codex ACP agent ends with `exceeded retry limit, last status: 429` now starts the configured fallback (journal: `review ended on a 429 retry limit`) instead of failing as "finished without posting a review", and a review written by the fallback gets a note from the runner naming both profiles (journal: `review done: ... fallback-from=<primary>`). Deploy `review_runner.py`, then restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). Also, on a site that pins a newer Claude account adapter: check that no agent profile carries its own versioned launch command (`acp_command: npx -y @agentclientprotocol/claude-agent-acp@<version>`). Such a profile bypasses the pin and fails on newer models; give it the command `claude-agent-acp` (AUTO-REVIEWS.md, "Account adapter version: one pin per site"). Auto Reviews now warns on such a saved role: deploy `canvas_discovery.py` (re-read on every request, no restart) and re-install the Auto Reviews app from the repo path for the warning text. `review_hook.py` and `review_control.py` no longer make a reverse DNS lookup when they start (no other change): deploy them with the rest and restart `review-hook` and `review-control` while idle. |
| 1.34.0 | The GitHub poller no longer creates a `review-this:default` label for Canvas's `default` agent profile. Deploy `github_review_poller.py` and restart `github-review-poller` (safe mid-run since 1.18.0), then delete the `review-this:default` label from each polled GitHub repository that has one (`gh label delete review-this:default --repo OWNER/REPO --yes`); the poller no longer recreates it. A PR that still carries the label is served as before. |
| 1.33.14 | Auto Reviews works on agent-canvas 1.27 (SDK 1.54), where an agent profile selects the `switch_llm` tool in `tools` instead of the retired `enable_switch_llm_tool` flag. Required before switching a site to agent-canvas 1.27; harmless on 1.20. Deploy `canvas_discovery.py` and `review_policy.py`, then restart `review-control`, `review-hook` and `github-review-poller` while idle. Saved settings and profiles stay as they are. |
| 1.33.13 | Both receivers and the runner put the new state label on before they take the old one off (pickup: `hands-reviewing` first; done: `hands-reviewed` first), so a PR is never seen with no hands label. A start whose first write fails now leaves the request label on: the GitHub poller retries it at the next poll without a comment, and the Gitea receiver's note says the label is still there. Deploy `github_review_poller.py`, `review_hook.py` and `review_runner.py`, then restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.33.10 | The Gitea receiver forgets its own pending label changes on a PR when that PR's run ends, so a re-request from the token's account right after a run is served even if the webhooks of the run's start were lost. Deploy `review_hook.py`, then restart `review-hook` (safe mid-run since 1.18.0). |
| 1.33.9 | The Gitea receiver also ignores the webhooks of the label changes a request's start makes (journal: `own label change ignored`, now also on every normal start), so a start with two request labels that fails is reported once. Deploy `review_hook.py`, then restart `review-hook` (safe mid-run since 1.18.0). |
| 1.33.8 | The Gitea receiver ignores the label webhook caused by its own label change while it reports a failed start (one webhook per change, within a minute; journal: `own label change ignored`). It reads the token's account once from `/api/v1/user`: a scoped token needs `read:user`, otherwise the journal says `token account unreadable, own label changes not skipped` and the receiver behaves as before. Deploy `review_hook.py`, then restart `review-hook` (safe mid-run since 1.18.0). |
| 1.33.7 | The Gitea receiver reports a failed request start on the PR even when the request label is still on, with advice to remove it before adding it again. Deploy `review_hook.py`, then restart `review-hook` (safe mid-run since 1.18.0). |
| 1.33.6 | A request that cannot start after its request label was taken off gets a "could not run" comment on the PR, and the journal line for a failed cleanup is now `failed start not cleaned up` (was `working label not removed`; update any log alert that matched it). Deploy `review_hook.py` and `github_review_poller.py`, then restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.33.5 | A request whose start fails takes `hands-reviewing` off the PR again, so a later restart no longer reports "restarted mid-run" for a run that never started. Deploy `review_hook.py` and `github_review_poller.py`, then restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.33.4 | A request whose start fails on a label change (a forge error) no longer blocks later requests on that PR until a restart. Deploy `review_hook.py` and `github_review_poller.py`, then restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.33.3 | A review posted while the forge was down until its deadline is labelled done at the next receiver start (journal: `review done (posted before the restart)`) instead of being failed by restart recovery, and a run resumed after its deadline starts the fallback after a quota error. Deploy `review_runner.py`, `review_hook.py` and `github_review_poller.py`, then restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.33.2 | A TLS certificate that fails verification ends a review run at once (logged as `review failed … URLError`), instead of the watch polling into it until its deadline; when the forge's own certificate is at fault, the PR keeps `hands-reviewing` and needs a look by hand. Deploy `review_runner.py`, restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.33.1 | A "previous verdict stands" note whose POST got no answer is looked for before a review runs, and a run whose only review comment abbreviates the head says so in its failure. Deploy `review_runner.py`, restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.33.0 | The receiver counts a review only when its marker line names the head by its full 40-digit SHA, and reviews afresh when the newest review names its head by an abbreviated SHA. Re-render and install the prompt first (1.32.1 asks for the full SHA), then deploy `review_runner.py` and restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). With an older prompt, a review that names a short SHA is not recognised and the request fails with "the review conversation finished without posting a review" (or, at the deadline, "no review posted"). |
| 1.32.1 | The prompt asks for the head's full 40-digit SHA in the review marker line (the receiver already appended that ask), so `verify-delivery` can carry a review of an older head over a base-only update on GitHub and Gitea. Re-render the prompt (`render.py`) and install it; no service restart. |
| 1.31.9 | At the watch deadline, the comments are always looked at once more unless a review was already seen, and a posted "previous verdict stands" note always ends the request, even when the label swap after it fails. Deploy `review_runner.py`, restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.31.6 | `review-control` reads the rest of a refused request body (at most 64 KiB or 1 s) before closing, so a client does not lose the refusal to a connection reset (for a body within that bound). Deploy `review_control.py` and restart `review-control` while idle. |
| 1.31.5 | At the watch deadline, a review hidden by a forge outage is looked for once more instead of being reported as missing, and a request never gets a second failure comment. Deploy `review_runner.py`, restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.31.3 | A review that is on the PR is completed at the next poll when the label swap after it hits a forge outage, instead of being reported as failed. Deploy `review_runner.py`, restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.31.2 | Receivers survive a brief forge or Canvas outage. A transient read error while a review runs is retried at the next poll instead of failing the review, and a failure while reporting a failure is logged instead of killing the review thread. Forge reads (GET) are tried up to three times. Deploy `review_runner.py`, `review_hook.py` and `github_review_poller.py`, then restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). A PR left on `hands-reviewing` by the old behaviour is not repaired by this change: swap its label by hand, or restart the receiver while its review comment is inside the watch window. |
| 1.31.1 | Tests and documentation only, plus the `REVIEW_AUTHOR` entry in `github_review_poller.py`'s docstring (set it when the token has no user, as with a GitHub App installation token). Deploy `github_review_poller.py` so the per-file `cmp` stays clean; no restart is needed, nothing runs differently. |
| 1.31.0 | Gitea receiver: a plain `review-this` on an unchanged patch now gets the "previous verdict stands" note too, on Gitea 1.27 or later (an older Gitea keeps reviewing every request). Both receivers trust only the reviewer's own review comments for it: `BOT_NAME` on Gitea; on GitHub the new optional `REVIEW_AUTHOR`, else the token's owner (read once from `GET /user`). If the GitHub review comments are posted by an account other than the poller token's owner, or the token has no user (a GitHub App installation token, for which `GET /user` answers 403), set `REVIEW_AUTHOR` to the posting login in the poller's environment file, or every request is reviewed in full. Deploy `review_runner.py`, `review_hook.py` and `github_review_poller.py`, restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.30.0 | GitHub poller: a plain `review-this` on an unchanged patch (same patch identity as the newest review's head) gets a "previous verdict stands" note instead of a new review. Deploy `review_runner.py` and `github_review_poller.py`, restart `github-review-poller` and `review-hook` (both load the runner; safe mid-run since 1.18.0). The Gitea receiver's behaviour is unchanged. |
| 1.29.8 | Runner: an unreadable run-state file is no longer read as "no record" when the previous attempt's record is cleared, so a transient read failure cannot lead to a second fallback; the fallback is not started and the review fails with the existing run-state message. Deploy `review_runner.py`, restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.29.7 | Auto Reviews app 0.2.10: switching the primary to an account agent clears a deleted secondary's warning along with the secondary, so Save is no longer stuck. Re-install and enable app 0.2.10; no runtime file changes, no restart. |
| 1.29.5 | A save that needs a new generated profile in a full Canvas profile store (50 agent or 50 LLM profiles) is refused before anything is written, with the counts; app 0.2.9 shows that text. Deploy `canvas_discovery.py` and `review_control.py`, restart `review-control` while idle, re-install and enable app 0.2.9; either order works (an older part shows the generic failure). If saves are refused, delete unselected `review-...` profiles in Canvas. |
| 1.29.4 | Discovery helper drops the unused config-path variable; Auto Reviews app 0.2.8 shows the server's own message when a connection test is refused. Deploy `canvas_discovery.py` (re-read on every request, no restart) and re-install and enable app 0.2.8; either order works. |
| 1.29.2 | Auto Reviews app 0.2.7: a refactor of the provider list and editor with no change in behavior. Re-install and enable the app from the repo path (no service restart) to keep the installed copy equal to the repository. |
| 1.29.1 | Inventory rows carry `editable` and `connection_id`, and Auto Reviews app 0.2.6 uses them instead of parsing provider ids. Deploy `canvas_discovery.py` first (re-read on every request, no restart), then re-install and enable app 0.2.6: on an older helper the new app would show no Edit button. The old app keeps working with the new helper. |
| 1.27.6 | Auto Reviews app 0.2.5: the model list tested when adding or editing a provider is kept, even when Canvas stores its URL in another form. Re-install and enable the app from the repo path (no service restart). |
| 1.27.4 | Settings API logs why the discovery helper failed (one stderr line, no secrets) and no longer answers helper output that is not JSON as an invalid request. Deploy `review_control.py`, restart `review-control` while idle. |
| 1.27.3 | Connection test answers in one shape: deploy `review_control.py` and restart `review-control` while idle; re-install and enable Auto Reviews app 0.2.4. Either order works: the new app reads both shapes, and the old app shows the new error messages where it showed nothing before. |
| 1.27.2 | Auto Reviews app 0.2.3: a provider token of spaces only is refused in the form instead of being sent as no token (add) or keeping the saved token (edit). Re-install and enable the app from the repo path (no service restart). |
| 1.26.7 | Backend refactor, no behavior change: the connection-test request shapes are listed once in the discovery helper and the settings API imports them. Deploy `canvas_discovery.py` and `review_control.py` together (the new `review_control.py` imports `probe_shape` from the helper, so it does not start beside an older helper), then restart `review-control` while idle. |
| 1.26.6 | Discovery helper refactor, no behavior change: the entry point is now `main(request, proc_root)`, so a test covers putting the agent server's key in place before an action and failing closed without one. Deploy `canvas_discovery.py` (re-read on every request, no restart) to keep the per-file `cmp` check clean. |
| 1.26.5 | Discovery helper: the account agents (ACP) it starts to list models no longer inherit `OH_SECRET_KEY`, which the helper copies in from the agent server. Deploy `canvas_discovery.py` (re-read on every request, no restart). |
| 1.26.4 | Auto Reviews app 0.2.2: saving a provider edit no longer discards reviewer choices that were not saved yet; they stay selected and marked unsaved. Re-install and enable the app from the repo path (no service restart). |
| 1.26.3 | Runner fixes: restart recovery re-reads the PR head after finding the review comment, and the quota fallback starts only after the previous attempt's run record is removed (otherwise the run fails with that reason, so no second fallback is possible after a restart). Deploy `review_runner.py`, restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.26.2 | Security fix in the discovery helper: when a provider connection is edited, its saved token is now tested only against the saved endpoint's own origin (scheme, host, port). A base URL for another host needs its token entered again; before, the saved token was sent to whatever URL was typed. Deploy `canvas_discovery.py` (re-read on every request, no restart). |
| 1.22.0 | Receivers no longer default the forge and credentials: set `GITEA_API`, `GITEA_TOKEN_FILE` and `REVIEW_ORG` (Gitea receiver) and `GITHUB_TOKEN_FILE` (GitHub poller) in `review.env` before deploying `review_hook.py` / `github_review_poller.py`; a missing one stops the service at start. Render from the site's own site file (the files in `sites/` are examples), and point the skill source at `https://github.com/BlackVS/aiskills`. |
| 1.7.0 | Review model changed to dispositions; the old per-site prompts named the removed output format. Re-render (1.9.0 template) — a 1.6-era prompt contradicts the skill. |
| 1.9.0 | Prompts moved into the skill set as one template + site files. From here on: re-render per release, as above. The site B receiver passes `{label}`; site A already did. |
| 1.12.0 | Template gains the optional `REASONING_PROFILES` block (see README): every site file must define it (`""` to omit). Sites that use it also set `enable_switch_llm_tool: true` on the reviewer agent profile and keep both named LLM profiles saved. Re-render and restart the receiver (it reads the prompt at start). |
| 1.13.0 | Runtime: reasoning effort per reviewer profile and the optional secondary reading profile (combined mode) for sites on the Auto Reviews app. Deploy all seven runtime modules (the new one is `reasoning_profiles.py`, imported by the runner), restart `review-hook`, `github-review-poller` and `review-control` while idle, re-install and enable app 0.2.0. An old settings file reads as `secondary: null` (single-profile, unchanged behavior); the key is written only once a secondary is set, and a pre-1.13 runtime rejects it — clear the secondary before rolling the runtime back. Sites with hand-saved profiles keep their static `REASONING_PROFILES` value. |
| 1.21.0 | Combined mode: post-hoc switch check with a PR note, and the reading/primary pair must match beyond the generated fields. Deploy `review_runner.py`, `review_policy.py`, `review_hook.py`, `github_review_poller.py`; restart both receivers (safe mid-run) and `review-control` (it validates saves). A site with a hand-made pair whose agent settings differ sees the secondary reported as a problem in Auto Reviews and the default request failing with that reason until the pair matches or the secondary is cleared. |
| 1.20.1 | Receivers follow comment pagination (GitHub pages at 30). Deploy `review_runner.py`, `review_hook.py`, `github_review_poller.py`, restart both receivers (safe mid-run since 1.18.0). |
| 1.19.0 | The SDK patch tool is in the repository (`runtime/sdk_patch_files.py`); no service change. Sites that kept a local copy next to the receivers replace it with the repository file (same command line) and confirm `--check` on their current patch directory reports both files already patched. |
| 1.18.1 | Runner fixes only: error events are read without the server-side kind filter that agent-canvas 1.20.0 answers empty (the quota fallback and the config-error reason were inert on that image), a limit that hits the reading profile falls back single-profile, and the previous attempt's run record is cleared before the fallback starts. Deploy `review_runner.py`, restart `review-hook` and `github-review-poller` (safe mid-run since 1.18.0). |
| 1.18.0 | Receivers resume in-progress reviews across a restart. Deploy `review_runner.py`, `review_hook.py`, `github_review_poller.py`; this last restart still follows the idle rule (a run started by the old runtime has no record), after it the rule applies to the Canvas container only. The receivers write `review-runs-gitea.json` / `review-runs-github.json` under `REVIEW_RUNS_DIR` (default `/opt/openhands/hooks`, must be writable by the services; set the variable in `review.env` to move it). Verify: trigger one review, `systemctl restart review-hook` while it runs, watch the journal for `review resume` and `review resumed`, then `review done`. Verified on the reference site on 2026-09-24 with a restart of `review-hook` during a running review. |
| 1.14.9 | Discovery helper: works on SDK 1.49 (agent-canvas 1.19+), where the agent server no longer exports the profile and connection store accessors; the helper constructs the stores under the server's persistence directory itself. Deploy `canvas_discovery.py`, restart `review-control` while idle. Prerequisite for moving the Canvas image from 1.17.0 to 1.20.0 (rehearsed on the site A host: profiles, connections, discovery, app endpoints and a tool call all pass; the SDK patch script recognizes the 1.20.0 files). |
| 1.14.8 | Receivers: restart recovery completes a run whose review comment is already posted for the current head (labels swapped, no failure note) and fails only runs still in progress. Deploy `review_runner.py`, `review_hook.py`, `github_review_poller.py`; restart `review-hook` and `github-review-poller` only when the journal shows no `review attempt` without a later `review done`/`review failed` and no PR carries `hands-reviewing`. |
| 1.14.7 | Runner: a request the model or endpoint rejects as configured (an unsupported effort, a refused parameter) fails the review with that reason instead of the generic error-state message. Deploy `review_runner.py`, restart `review-hook` and `github-review-poller` while idle. |
| 1.14.6 | Runner: a review conversation that finishes without posting fails the request at once, naming the conversation. Deploy `review_runner.py`, restart `review-hook` and `github-review-poller` while idle. |
| 1.14.5 | Generated LLM profiles on a custom endpoint also carry the reasoning effort in litellm's extra body (`litellm_extra_body`): the proxy provider drops the plain field and site A's upstream refused every tool call without an effort (observed 2026-09-21, gpt-6-astra). Deploy `canvas_discovery.py`, restart `review-control` while idle; a 1.14.4 variant without the body is not reused, so re-save once and delete it. Hand-made proxied profiles need the same extra-body entry by hand if their effort matters. |
| 1.14.4 | Generated LLM profiles address custom endpoints as `litellm_proxy/<model>` (OpenAI itself stays `openai/`). Deploy `canvas_discovery.py`, restart `review-control` while idle. A variant saved earlier under `openai/` on a custom endpoint is never reused: re-save each affected selection once (a suffixed variant is built) and delete the old variant in Canvas. Hand-made profiles are untouched; re-point them by hand per the note above. |
| 1.14.0 | Generated reviewer profiles get readable names (`review-<model>[-<effort>][-reading]`); settings that name a deleted or broken profile load with a warning instead of failing. Deploy `canvas_discovery.py`, `review_policy.py`, `review_control.py` and `review_runner.py`, restart the three services while idle, re-install app 0.2.1; existing `auto-review-<hash>` profiles stay in use unchanged. |
| 1.13.2 | Service units only: re-install the three unit files (they gain `Environment=PYTHONUNBUFFERED=1`), `systemctl daemon-reload`, restart the services while idle. No module, prompt or app change. |
| 1.11.0 | Receiver runtime and Canvas app code now live here as the source of truth. Deploy app 0.1.8 plus `review_control.py`/`canvas_discovery.py` where not already live, then `cmp` every module and app file against the repo as above. New precondition: `canvas_discovery.py` now bootstraps the cipher from the running agent server for every action and fails closed, so before deploying confirm the Canvas container runs the server as a process named `openhands-agent-server` with `OH_SECRET_KEY` in its environment (read-only: list `/proc/*/cmdline` inside the container and count matches); a site that starts the server differently must not deploy this file until the helper is adapted. |

Site-specific facts learned the hard way, encoded in the site files so they are
not relearned per run: tea 0.15 takes `--login`/`--repo` as subcommand options;
a host without a git credential helper must pass the token per command or a bare
fetch hangs on a username prompt; the agent must be given the model id rather
than asked to discover it.

**Upgrading the Canvas image.** The runtime talks to the SDK inside the
image through the discovery helper and to the server's HTTP API; both have
moved between releases (SDK 1.49 dropped the agent server's profile-store
accessors, see 1.14.9). A site that mounts patched SDK files over the image
(the tool-message fixes) must regenerate them per image. Procedure, rehearsed
for agent-canvas 1.17.0 to 1.20.0 on 2026-09-21:

1. Pull the new image, extract `openhands/sdk/llm/llm.py` and `message.py`
   from it (`docker run --rm --entrypoint cat <image> <site-packages path>/openhands/sdk/llm/llm.py > llm.py`,
   the same for `message.py`) and run the repository's patch tool on the
   copies: `python3 consumers/openhands-review-hook/runtime/sdk_patch_files.py <dir>`
   (`--check <dir>` only reports). It exits non-zero on an unrecognized shape:
   stop, adapt `PATCHES` and the excerpts in `test_sdk_patch.py` together.
2. Start a throwaway container from the new image on a copy of the state
   directory, unpublished, with the same secret key and the patched files
   mounted. Inside it: load every agent profile, LLM profile and provider
   connection through the stores; run `inventory()` and `selections()` from
   the helper; list, re-install and enable the app; confirm every API path the
   runtime uses (`/api/agent-profiles`, `/api/profiles`, `/api/conversations`
   with `agent_profile_id`, `/api/canvas-extensions/*`) and run the container
   integration test on an isolated persistence directory. One real SDK tool
   call on a generated profile shows what litellm sends.
3. Only then switch: compose image tag and patch mounts, restart Canvas under
   the idle rule above, verify server info, the app, the control service's
   settings and providers, then one review. Keep the old tag and patch files
   for rollback.

**LLM profiles behind a LiteLLM proxy: use the `litellm_proxy/<model>` prefix,
not `openai/<model>`.** With `openai/`, the litellm inside agent-server applies
OpenAI-specific logic, including a chat→Responses bridge
(`responses_api_bridge_check` in `litellm/main.py`) that fires for any model
litellm's public cost map knows when the request carries both `tools` and a
`reasoning_effort` — i.e. every agent step. The call then goes to
`/responses`, which a proxy forwards to an upstream that may only serve chat
completions. Site B hit this on 2026-09-21 with `gpt-6-astra` (known to the
map; every review died in 4 s on a 404) while `gpt-5-6-sol` (unknown to the
map) never did. `litellm_proxy/` passes the request through as chat with all
parameters intact; verified with full SDK agent runs. The Auto Reviews runtime
generates profiles as `litellm_proxy/<model>` for any custom endpoint since
1.14.4 and, since 1.14.5, also writes the effort into `litellm_extra_body`
(`canvas_discovery.py`): the proxy provider drops the plain `reasoning_effort`
field (it does not know the model as a reasoning model and `drop_params` is
on), and site A's upstream refused every tool call that arrived without an
effort. Variants saved earlier under `openai/` or without the body are not
reused, so re-save the selection once after deploying and delete the old
variant in Canvas.
