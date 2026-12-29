# Changelog

All notable changes to this skill set. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow
[semver](https://semver.org/) for the set as a whole: bump **major** for
breaking changes (a skill renamed or removed, installer flags changed),
**minor** for new skills, prompts, or installer features, **patch** for
content fixes inside existing skills. The current version is in `VERSION`.

## [Unreleased]

### Changed

- **`forge_gates.py record-review` needs the written review of the commit.**
  Until now it recorded a pre-push review on the caller's word. It now takes
  the review as a file and records nothing when the file is missing, is not a
  review of that commit, has no verdict, or disagrees with `--level` or
  `--verdict`. The refusal says which (exit 3; exit 2 when no readable file is
  given).

  **What you must change:** every saved call without `--review-file` now fails.
  After the medium pre-push review, write its result to a file outside the
  repository, or at a path git ignores. Its first line is
  `[oh-code-review (medium) review] reviewed at head <full SHA>`, and it holds
  `VERDICT` alone on a line and `READY_FOR_HUMAN_MERGE` on the next
  (`RETURN_TO_IMPLEMENTATION` for `--verdict blocker`). No fenced block stands
  after the verdict, and the last line is
  `Review: oh-code-review (medium) via <client>, head <full SHA>, READY_FOR_HUMAN_MERGE`,
  with the same verdict word as above. A review recorded as clean names
  neither `RETURN_TO_IMPLEMENTATION` nor `REVIEW_COULD_NOT_RUN` in its text.
  Then run this on its own, never chained with another command:

  ```sh
  python3 <skills>/forge-gates/scripts/forge_gates.py record-review --head <full SHA> --level medium --verdict clean --review-file <file>
  ```

  Records written by an earlier release stay valid for their commits, and an
  installed hook needs no new `install-hook`. The hook decides as before; its
  refusal prints the new call. The skill texts of `forge-gates` and
  `oh-code-review` and the review gates block now say to run the command
  alone, after the review's result is written out.

- **review-gates: two stops replace the question at the third external
  return.** When two external returns in a row are about the same criterion or
  the same kind of finding, the scope owner stops and re-reads that criterion
  and the method, may move a criterion with an open input into a task of its
  own and reports that to the person at once, and goes to the person first for
  any other change of a criterion, an outcome or a non-goal. At the fourth
  external return, whatever its content, and at every return after it, the
  person is asked which method continues, as the rule asked before at the
  third. The numbers behind it: 131 merged pull requests in three repositories
  took 195 external returns (34 took none, 45 one, 24 two), and the 28 (21%)
  that took three or more account for 102 of them.

## [1.51.1] - 2026-12-13

**Before upgrading:** bring the aimem clients to v0.20.0 or later. Unlike
1.51.0, this release does not need each aimem project's review gates record
set before a host takes it: a project without a record keeps the rule before
1.51.0.
A project whose commands pass `--required-reviews` below the configured
reviews, or a `--review` set without a review named `external`, is refused
with exit 2 until its record is set on the hub
(`aimem project gates set --project P --external none`, or `--external
required --reviewer LOGIN`). A `--review` set without a review named
`local` is refused with exit 2 whether the record is set or not: name the
local review `local` in `--review`. A host coming from 1.50.x also takes
1.51.0's changes, so read its notes too. Outside an aimem project a review
command given no `--external-review` stops with exit 7;
`--external-review required` keeps both reviews; with
`--external-review none`, `request-review` refuses with exit 3 and adds no
label, and `merge-check` decides on the local review and CI. `gates` answers
exit 6 (`scope_decision`) when a review asks only for a scope decision and no
check has failed (a draft or pending CI does not change it); a failing check
answers not ready (exit 3) first.

A host can take this release before every aimem project has its review gates
record: a project without one keeps the rule before 1.51.0 instead of
stopping forge-gates with exit 7, as 1.51.0 did (#184). The hands review hook's tests no
longer depend on the machine's speed (#182), and the Auto Reviews page says
why Save is unavailable (#183). Fixes and one page's messages, so this is a
patch release.

**After the release, on a machine with the skill set installed:** run the
installer again with the options of the first install, so the skills and the
review-gates block are this release's (`./install.sh --user --agents-md`, or
`--agents-md <repo>`).

**After the release, on a site of the external reviewer:** follow the 1.51.1
row of `consumers/openhands-review-hook/UPDATING.md`, and, on a site coming
from 1.50.x, the 1.51.0 row first: its prompt is re-rendered and installed.

### Changed

- hands: the Auto Reviews page says why Save is unavailable. A line under
  the buttons names each reason with its role (for example "Fallback
  reviewer: choose a model; the saved model "fable" is no longer offered by
  this provider."), the select at fault gets a red border and
  `aria-invalid` (identical choices name every role concerned and mark
  each one), blocking warnings, forge outages and account login problems
  are shown in red and advisories in amber, in light and dark themes. Which selections can be
  saved is unchanged: the reasons are the rules Save already applied, now
  read out. Before, a saved model the adapter stopped offering left Save
  disabled with only an option text in a closed list to say why.

### Fixed

- forge-gates: an aimem project whose review gates record is not set keeps
  the rule before 1.51.0 instead of stopping with exit 7 as in 1.51.0, so a host can take
  the release before every project has its record. `request-review`,
  `wait-review`, `gates` and `merge-check` then require the external review,
  counted from the accounts trusted as before, and answer as release 1.50
  did. Their summary line on stderr says once that the project has no
  record, that the former rule applies, and names `aimem project gates set`;
  the JSON's `review_gates` has `source` `former` and `why` `not set`. A
  run that asks for fewer reviews than that rule (`--required-reviews`
  below the configured reviews, or a `--review` set without a review named
  `external`) is refused with exit 2, and the refusal asks for the record
  and names the command that sets it. A `--review` set without a review
  named `local` is refused as under every set record, and its refusal
  names the remedy (the local review named `local`) instead. Not
  set means only aimem's exit 0 with status `not_set` and no record for the
  checkout's own project. Every other answer stays `policy_unknown` (exit
  7): a token without a grant, a project the hub does not know, a hub that
  does not answer or has no review gates route, an aimem client older than
  v0.20.0, an unreadable answer or one for another project. The
  verify-delivery, review-gates and external-review-labels texts say the
  same.
- The release rule in `AGENTS.md` gives the macOS dispatch command for bash
  and for Windows PowerShell 5.1, which drops the inner double quotes of the
  bash form's `os` value.
- hands: the review hook's tests no longer pass or fail by how fast the
  machine runs. The 1.51.0 release stopped on macOS at the Auto Reviews
  guard test, where an answer sent in two parts had to arrive inside a
  0.2-second deadline. Every deadline a test exercises is now decided by its
  fakes' events (an answer held until the test releases it, or a poll held
  at its first read), a check that something did not happen waits for a
  point the service's own order guarantees is later, and the only real-time
  constant left is a 300-second hang guard that a working path never
  reaches. The tests measure nothing and adapt to nothing.
- hands: the forge request timeout (20 s) of the Gitea receiver and of the
  GitHub poller, and the Gitea receiver's window for the webhooks of its own
  label writes (60 s), can be lengthened, never shortened, with
  `REVIEW_FORGE_READ_SECONDS` and `REVIEW_OWN_WINDOW_SECONDS`,
  up to one day; a value outside that range is ignored with a log line that
  leaves the value out.
  They are settings for the tests; a real host does not set them. The
  Gitea receiver and the GitHub poller also log `review released: REPO#N`
  once a run has released its pull request, and the tests wait on that line
  instead of on the run file.

## [1.51.0] - 2026-12-11

**Before upgrading:** set every aimem project's review gates record on its
hub (`aimem project gates set`), and bring the aimem clients to v0.20.0 or
later, before a host takes this release. After it, forge-gates'
`request-review`, `wait-review`, `gates` and `merge-check` stop with exit 7
(`policy_unknown`) in an aimem project whose record is not set, and with an
aimem client older than v0.20.0. Outside an aimem project they stop the same
way unless `--external-review` is given: pass `--external-review required`
to keep the former behavior there.

Two changes to the review tools. A project's review gates record on its aimem
hub now decides whether its pull requests need an external review, and from
which account (#180). A review that asks for no code has its own state: a
stated, unconfirmed narrowing of a criterion takes the disposition
`SCOPE_CHANGE`, and `gates` answers it with exit 6 (#179). New behavior in the review tools
and a new disposition, so this is a minor release.

**After the release, on a machine with the skill set installed:** run the
installer again with the options of the first install, so the skills and the
review-gates block are this release's (`./install.sh --user --agents-md`, or
`--agents-md <repo>`).

**After the release, on a site of the external reviewer:** follow the 1.51.0
row of `consumers/openhands-review-hook/UPDATING.md`: re-apply the block,
refresh the installed skills, and re-render and install every prompt.

### Added

- oh-code-review: a review that asks for no code has its own state. A
  finding that the candidate leaves out or narrows what a named criterion
  asks, where the pull request states the narrowing and no account whose
  disposition binds has confirmed it, takes the new disposition
  `SCOPE_CHANGE` instead of `BLOCKER`. With no BLOCKER the verdict stays
  `RETURN_TO_IMPLEMENTATION` (the deployed reviewer reads no other word),
  and the line after it is the fixed `SCOPE-DECISION:` line: no code is
  asked for, which accounts can confirm, and that the confirmation is a
  comment on the pull request. A narrowing the pull request does not state,
  or one that leaves a plain-path failure or loses a protection the threat
  model needs, stays a BLOCKER. The fixed `SCOPE-OWNERS:` line now names
  what the guide's "Scope owners" line holds, or why it names none, so it no
  longer reads as if no account were named. The review-gates block and the
  external-review-labels reference say where a disposition binds and what
  to do when a review asks for no code.
- forge-gates: `gates` answers `scope_decision`, exit 6, for a head whose
  review returned it for a scope change only. It ranks above `pending` and
  below every failure but the draft. `request-review` allows a repeat
  request at a reviewed head once any comment after that review comes from
  an account whose disposition binds (the repository's OWNER on GitHub, or
  an account the "Scope owners" line of the guide on the base branch names),
  unless the review is READY; `allowed_by` names the comment. Its refusals
  name the way out: who binds, what the guide's line holds, and the account
  of a later comment that does not bind. `merge-check` and verify-delivery
  read such a review as not READY, as before.
- forge-gates and verify-delivery: a project's review gates record decides
  whether its pull requests need an external review, and from which
  account. `request-review`, `wait-review`, `gates` and `merge-check` read
  it through `aimem project gates show --json` (aimem 0.20.0 or later) in
  the aimem checkout they run in. One of its git remotes must name the pull
  request's repository.
  - **required:** the external review counts only from the account the
    record names.
  - **none:** `request-review` refuses and adds no label (exit 3),
    `wait-review` has nothing to wait for (exit 3), and `gates` and
    `merge-check` require the local review alone.
  - **Unknown** (the record is not set, aimem is not installed, or the
    answer cannot be read): each command stops with the new exit 7
    (`policy_unknown`) and one line that names the command a person runs.
    An aimem client older than v0.20.0 (by `aimem --version`) gets its own
    line: upgrade the client; the record may well be set on the hub.
    Stop and ask; never retry with none.

  The checkout's remotes are compared with the forge the requests go to:
  an http or https remote on the `--api-base` host and port, under its URL
  root; an SSH remote on its host. A git that fails in the lookup is the
  unknown stop, never "no checkout". Under either policy a
  `--required-reviews` below the reviews the policy leaves is a usage
  error. `request-review` waits
  only for the external review; the record governs `wait-review` only when
  it waits for `external`.

  The new option `--external-review required|none` names the policy for one
  run:
  - against a set record it must agree;
  - in an aimem checkout without an answer, only `required` is accepted:
    only the record says none for an aimem project;
  - outside an aimem checkout, both values are accepted.

  verify-delivery on its own reads no aimem and takes the same option; its
  default stays both reviews. The review-gates block and the
  external-review-labels reference say the same in words, so an agent
  without the tools asks instead of labelling.

### Changed

- forge-gates: `request-review`, `wait-review`, `gates` and `merge-check`
  in a directory that no `.aimem.json` governs now stop with exit 7 unless
  `--external-review` is given. Before, they required both reviews there.
  Pass `--external-review required` to keep that behavior for a repository
  that is no aimem project.

## [1.50.3] - 2026-12-05

One fix for hands sites: the Auto Reviews page admits whoever Canvas admits,
so it opens in every browser that can use Canvas there, and stays closed
where Canvas checks session keys (#176). No skill, prompt or installer
option changes, so this is a patch release.

**After the release, on a machine with the skill set installed:** nothing to
do. The skills and the prompts are the ones of 1.50.2; the review-gates block
is unchanged. Running the installer again refreshes each `.ai-skills.json`
and installs the same skill content.

**After the release, on a site of the external reviewer:** follow the 1.50.3
row of `consumers/openhands-review-hook/UPDATING.md`: deploy
`review_control.py` and restart `review-control` while idle. The prompt
template and the skill the reviewer follows are unchanged, so the "Every
release" steps change only the release they name. Before deploying, decide
whether everyone your Canvas admits may change the reviewer settings: where
Canvas runs without session keys, that is everyone who can reach it. To see
that it took effect: without a key, `<proxy origin>/api/review-control/status`
answers what `<proxy origin>/api/settings` answers.

### Fixed

- hands: the Auto Reviews page admits whoever Canvas admits. Its settings
  API accepted only the site's `LOCAL_BACKEND_API_KEY`, so in a browser
  whose Canvas backend entry holds no key the page said "Could not load
  settings" while the rest of Canvas worked there: a Canvas whose site sets
  that variable runs without session keys and answers any request. The API
  still admits the site key at once; otherwise it asks Canvas's
  `GET /api/settings` with the request's own `X-Session-API-Key` and
  `Authorization` headers and admits only a 2xx answer. A Canvas that checks
  keys keeps the page closed as before. Deploy `review_control.py` and
  restart `review-control` (`consumers/openhands-review-hook/UPDATING.md`,
  row 1.50.3).

## [1.50.2] - 2026-12-05

One fix for hands sites: the Auto Reviews settings page works again on
agent-canvas 1.48.0 (OpenHands SDK 1.66), where the review settings helper
failed at every action and the page listed no providers (#174). No skill,
prompt or installer option changes, so this is a patch release.

**After the release, on a machine with the skill set installed:** nothing to
do. The skills, the prompts and the review-gates block are the ones of
1.50.1. Running the installer again refreshes each `.ai-skills.json` and
installs the same skill content.

**After the release, on a site of the external reviewer:** follow the 1.50.2
row of `consumers/openhands-review-hook/UPDATING.md`: deploy
`canvas_discovery.py`; no service restarts. The prompt template and the
skill the reviewer follows are unchanged, so the "Every release" steps change
only the release they name. To see that it took effect: `cmp` of the
deployed `canvas_discovery.py` against the release's prints nothing, and the
Auto Reviews settings page lists the site's providers.

### Fixed

- hands: the Auto Reviews settings page works again on agent-canvas 1.48.0
  (OpenHands SDK 1.66). The review settings helper read the server's
  configuration through `get_default_config`, which SDK 1.66 removed, so
  every helper action failed with "Discovery failed": the page listed no
  providers and could not save. It now uses `load_config` where
  `get_default_config` is gone. Reviews themselves were not affected: they
  start saved profiles by name. Deploy `canvas_discovery.py`
  (`consumers/openhands-review-hook/UPDATING.md`, row 1.50.2).

## [1.50.1] - 2026-12-04

verify-delivery and forge-gates read a forge answer that is not of the shape
the forge documents as `malformed` instead of a traceback or a pass
(verify-delivery and `gates`: exit 4, `pending`; `request-review` refuses
with exit 3), and post-merge CI fails only on a failure word the forge
documents (#171). The review rule adds five rules to "The way into a
review" for a change to a guard, and oh-code-review's dispositions say the
reviewer's part (#172). No skill, prompt or installer option is new, so this
is a patch release.

**After the release, on a machine with the skill set installed:** run the
one-liner again, or `./install.sh` with the same flags from a checkout of the
release (`git fetch --tags && git checkout v1.50.1`). Include `-a`
(`--agents-md`), as the one-liner's default does, because the review-gates
block changed. A caller of verify-delivery or of `gates` that acts only on
exit 0 needs no change: a malformed answer never gives exit 0. To see
that it took effect:

- `.ai-skills.json` in each skills directory names `"version": "1.50.1"`;
- where the manifest lists `verify-delivery`,
  `verify-delivery/verify_delivery.py` there contains `"malformed"`;
- where the manifest lists `oh-code-review`,
  `oh-code-review/references/dispositions.md` there contains
  `A guard's table`;
- the instructions file the block was written into (for a user install,
  `~/.claude/CLAUDE.md`) contains
  `A break-it pass before the first external request`.

**After the release, on a site of the external reviewer:** follow the 1.50.1
row of `consumers/openhands-review-hook/UPDATING.md`. The prompt template and
the runtime are unchanged; the review-gates block and the skills changed. A
site re-applies the block and refreshes the installed skills, as "Every
release" says. For the skill the reviewer reads, a site whose `SKILL_SOURCE`
clones a release tag changes the tag to `v1.50.1` and renders the prompt
again, and a legacy receiver is then restarted while idle; one that reads a
local copy refreshes it; a clone with no branch named needs nothing for the
reviewer's skill.

### Changed

- review-gates: five rules join "The way into a review" for a change to a
  guard: a closed criterion as a table, old code beside the change named in
  the bounds, a break-it pass before the first external request, the method
  asked at the third return, and the task's non-goals carried in the
  description. oh-code-review's dispositions say the reviewer's part.

### Fixed

- verify-delivery: post-merge CI fails only on a failure word the forge
  documents (GitHub `failure`, `cancelled`, `timed_out`, `action_required`,
  `stale`, `startup_failure`; Gitea `error`, `failure`, `warning`; GitLab
  `failed`, `canceled`, `skipped`). Any other value, unreadable included, is
  `pending`, so `--ci-repaired-by` no longer repairs a run that never
  reported a failure. A repair is considered only when every run on the merge
  commit finished with a documented pass or failure: one still running or
  unreadable beside a failure refuses it, naming the run. A time reads only
  where it ends in `Z` or an offset of hours and minutes with nothing after
  it, and only when the time read, written back in that same form, is the
  text: an offset of `+00:60`, which the parser would read as one hour more,
  or an hour of 24 is no time. GitHub's later pull request counts as merged only when its
  `merged_at` reads as such a time. In verify-delivery and in
  forge-gates' `gates`, a comment's creation or edit time without its offset
  is no readable time, so the reviews check is `pending`.
- verify-delivery and forge-gates: a forge answer that is not of the shape
  the forge documents (a field absent, null or of another type) gives the
  error kind `malformed` with exit 4 (`pending`) instead of a traceback, and
  never a pass. In verify-delivery, a comment that cannot be read makes the
  reviews `pending` (a newer RETURN could be hidden), a GitLab note's system
  flag counts only as the boolean, a merge time that cannot be read fails the
  merge check, Gitea's `"statuses": null` reads as no CI yet, and a run URL
  that is not text is never evidence. In `gates`, a draft flag that is not a
  boolean leaves the draft check `pending`, and the `person_merge_only`
  summary ends "ask the person".
- verify-delivery and forge-gates: no read on a decision path defaults to a
  pass any more. A comment without a readable edit time, a GitHub pull
  request without its draft flag, a merging account of another shape, a
  GitLab compare without its list of diffs or a version without its head
  leave the check `pending` or give `malformed`. An unreadable comment that
  could make up a missing review now holds a failing reviews check at
  `pending`, and the detail says what a person does if a retry reads the
  same. `gates` reads the author association only where a review is trusted
  by it, as verify-delivery does.
- verify-delivery and forge-gates: a decision field of another type is never
  read as a number, as false or as empty. A merging account's id of `true`
  is not the id 1, a GitLab `merge_commit_sha` of `false` is not "no merge
  commit", and a diff of `null` is not the empty diff of a pure rename: each
  gives `malformed`. A missing author association holds the reviews check
  only where the comment's text matches a review trusted by the association,
  and an unreadable comment already counted READY is not counted again as a
  review it could supply.
- verify-delivery: a GitLab field is null only where GitLab documents it as
  nullable, and absent only where some versions or tokens do not send it. A
  merge request without its `merge_commit_sha` key is malformed, never a
  fast-forward; a merged one with neither `merge_user` nor `merged_by` is
  malformed. An empty diff is a pure rename or mode change only beside
  `too_large` and `collapsed` both `false`, and a file mode must be octal
  text. The merging account's login must be a UTF-8 text on every forge, or
  the merge check is pending: a login with an unpaired surrogate no longer
  passes `--bot-account` as another account. forge-gates: `gates` reads a
  counted review's link as text, and Gitea's title, read for the draft check
  when the draft field is absent, must be a non-empty UTF-8 text too, or the
  check is pending. SKILL.md names the reads whose answer, when not of the
  documented shape, makes `request-review` refuse (exit 3): the
  pull request with its labels, the comments, and the forge's labels. The
  count of READY reviews and the scope owners line are information and never
  block the request.

## [1.50.0] - 2026-12-03

The readiness check and the review rule read the owner's lines.
forge-gates `gates` answers exit 5 (`person_merge_only`) instead of ready
for a pull request whose counted READY review carries an `OWNER-RISK:`
line, and reports `OWNER-ROUNDS:` lines (#168). The review rule lets the
project's coordinating session merge such a pull request, and write the
`OWNER-ROUNDS:` line, on the person's explicit word given in its own
conversation (#169). An entry of `post-review --deny-file` can match as a
whole word (#167).

**Before upgrading:** check each file you pass to `post-review --deny-file`
for a line whose first character after any leading whitespace is `=`, or
whose first two such characters are `\=`. Every other line reads as before.

- To keep a line that begins with `=` reading exactly as it did in 1.49.2,
  put a backslash immediately before the `=` and change nothing else in the
  line (for example `=word` as `\=word`, `= word` as `\= word`, a lone `=`
  as `\=`).
- Left as it is, such a line with text after the `=` becomes a whole-word
  entry for that text and stops matching inside longer text; with nothing
  after the `=`, it becomes no entry and refuses nothing.
- A line that begins with `\=` now matches without the backslash, so it
  refuses more text than before, never less.

**After the release, on a machine with the skill set installed:** run the
one-liner again, or `./install.sh` with the same flags from a checkout of the
release (`git fetch --tags && git checkout v1.50.0`). Include `-a`
(`--agents-md`), as the one-liner's default does, because the review-gates
block changed. A caller that merges only on `gates` exit 0 needs no change:
it stops at exit 5. To see that it took effect:

- `.ai-skills.json` in each skills directory names `"version": "1.50.0"`;
- where the manifest lists `forge-gates`,
  `forge-gates/scripts/forge_gates.py` there contains `person_merge_only`;
- where the manifest lists `oh-code-review`,
  `oh-code-review/references/dispositions.md` there contains
  `coordinating session may write it`;
- the instructions file the block was written into (for a user install,
  `~/.claude/CLAUDE.md`) contains `it is where the session asks the person`.

**After the release, on a site of the external reviewer:** follow the 1.50.0
row of `consumers/openhands-review-hook/UPDATING.md`. The prompt template and
the runtime are unchanged; the review-gates block and the skills changed. A
site re-applies the block and refreshes the installed skills, as "Every
release" says: an installed forge-gates older than 1.50.0 has no exit 5. For
the skill the reviewer reads, a site whose `SKILL_SOURCE` clones a release
tag changes the tag to `v1.50.0` and renders the prompt again, and a legacy
receiver is then restarted while idle; one that reads a local copy refreshes
it; a clone with no branch named needs nothing for the reviewer's skill.

### Added

- forge-gates: `gates` reads the owner's lines of the review rule.
  - **A caller that merges on exit 0 now gets exit 5 for a pull request
    whose counted READY review carries an `OWNER-RISK:` line.** That
    answer reads `"status": "person_merge_only"` and `"ready": false`. Such
    a pull request may be marked ready, but no merge follows from the
    answer by itself: it is where the session asks the person. No option,
    variable or comment turns it into `ready`. The summary line says "ready for a
    person's merge only" and names the head, and `owner_risk` lists the
    line and the review that holds it.
  - Exit codes 0, 2, 3 and 4 keep their meaning. The line only tightens:
    a pending or not-ready answer stays as it was.
  - The line counts only in a review the gates already count. There a
    line counts when the token is the first word on it, whatever marks or
    numbers come before it, wherever it stands, an example in a code block
    included; the token after another word does not count. A comment that
    came without its text, a readable creation time or its author makes
    the reviews check pending.
  - `OWNER-ROUNDS: <n> for <state>` lines in the pull request's comments
    are reported in `owner_rounds`, as `counted`, `not_binding` (naming the
    account), `unknown` or `malformed`. They never change the answer.
    `counted` means the line comes from the repository's OWNER on GitHub,
    or from an account the "Scope owners" line names in the review guide on
    the base branch, on any forge. That is the same reading
    `request-review` reports.
  - The review-gates block says what the new answer means for a session:
    the readiness check stops there, and the session asks the person.
  - After the upgrade, a pull request without either line reads as before.
    To see that it took effect, run
    `grep -c person_merge_only <skills>/forge-gates/scripts/forge_gates.py`
    on the installed skill: it prints a count above 0.

- forge-gates: an entry of `post-review --deny-file` can match as a whole
  word. **Before upgrading, check your deny file for a line that begins
  with `=`:** such a line now becomes a whole-word entry and stops
  matching inside longer text. To keep it a fragment, write it with a
  leading backslash (`=name` as `\=name`, a lone `=` as `\=`). Every
  other entry matches anywhere, as released. A line starting with `=` is
  a whole-word entry, matched as the private-word file matches, so a short
  entry no longer refuses an ordinary word that contains it (a five-letter
  entry refused a review for the word "administrator"). A refusal now
  says whether a fragment entry or a whole-word entry matched, still
  without the entry or the line.

### Changed

- oh-code-review and the review gates: **a pull request whose counted
  READY review carries an `OWNER-RISK:` line may now be merged by the
  project's coordinating session on the person's explicit word** about that
  pull request, given in that session's own conversation after the line was
  written. Until now only a person merged it, by hand on the forge.
  - Nothing else merges it: not a session without a person in its
    conversation (a headless team member), not the implementing agent, and
    not on a word given for another pull request, a standing permission, or
    a message from another agent or session.
  - The word opens no merge that another rule keeps with the person: a
    sensitive surface, a release preparation, a project whose AGENTS.md
    does not let the coordinating session merge, or a project's own stricter
    rule.
  - Before the merge, the session records the person's answer (1 or 2 of
    the review rule) in one comment on the pull request: the words quoted,
    the date, the head's full SHA, the unsafe state and that the word was
    given in its conversation. The person need not write on the forge,
    also where the merge stays with the person, who then only merges. The
    record binds to its head.
  - The third answer too: the coordinating session may write the
    `OWNER-ROUNDS:` line on the person's word given the same way. The line
    stands alone and unquoted on its own line; the person's words and the
    date stand on other lines of the same comment. The number is the
    person's; the author and the implementing agent never write the line.
    The line still counts only from a trusted account (the repository's
    owner on GitHub, or an account under "Scope owners" in the review
    guide): where the session's account is not one, name it there, or the
    person writes the line.
  - No tool can check a word given in a conversation: the session keeps
    this part of the rule, and the comment is its visible record.
  - After the upgrade, `gates` behaves the same: exit 5
    (`person_merge_only`) stays, and it is where a session stops and asks
    the person. No flag, variable or comment, the record included, turns it
    into `ready`. A project that keeps every such merge with a person keeps
    it by its own rule. To update the review-gates block in the agent's
    instructions, reinstall with `--agents-md` (`-AgentsMd`), as at the
    first install; a reinstall without it refreshes the skills only.
  - A hands site: the prompt template is unchanged, and the external
    reviewer reads the new rounds rule from the skill. What the site does
    depends on where its reviewer reads the skill
    (`consumers/openhands-review-hook/UPDATING.md`, "The skill the reviewer
    follows"). A clone with no branch named follows `main` and needs
    nothing for the reviewer's skill. A clone of a release tag carries the
    tag in the rendered prompt: change the tag in the site file, render the
    prompt and install it (UPDATING.md, "Every release"). A local copy is
    refreshed to this release.

## [1.49.2] - 2026-11-30

One fix for hands sites: a review that fails because the API key reached its
usage limit says so, with the date access returns when the provider names
it, instead of sending the operator to the profile's model and effort (#165). The README's note on
`~/.config/opencode` moves to where the path is first used (#164).

**After the release, on a machine with the skill set installed:** nothing to
do. The skills, the prompts and the review-gates block are the ones of
1.49.1. Running the installer again refreshes each `.ai-skills.json` and
installs the same skill content.

**After the release, on a site of the external reviewer:** follow the 1.49.2
row of `consumers/openhands-review-hook/UPDATING.md`: deploy
`review_runner.py`, then restart `review-hook` and `github-review-poller`
while idle. The prompt template and the skill the reviewer follows are
unchanged, so the "Every release" steps change only the release they name.
To see that it took effect: `cmp` of the deployed `review_runner.py`
against the release's prints nothing.

### Fixed

- hands: a review that fails because the API key reached the usage limit set
  for it in the provider's console says so, with the date access returns
  when the provider names it, and tells the operator to raise the limit or
  wait. It used to say that the model rejected the request as configured and
  to check the profile's model and effort, because the platform classifies
  that answer as a settings problem. Deploy `review_runner.py`
  (`consumers/openhands-review-hook/UPDATING.md`, row 1.49.2).

- README: the note that `~/.config/opencode` stands for
  `$XDG_CONFIG_HOME/opencode` when `XDG_CONFIG_HOME` is set now comes right
  after the clients table, where the path is first used; it was in the
  OpenCode section, below the table and the instructions-file list that
  already used the path. The 1.49.1 heading carries the date of its
  tag, 2026-11-27 (UTC), not the day the release was prepared.

## [1.49.1] - 2026-11-27

Two fixes for hands sites. Auto Reviews lists every model of an Anthropic API
connection, not only the first page of its model list (#162), and
`UPDATING.md` describes the installer as it behaves for OpenCode's skills
directory and for the clients that get the review-gates block (#161).

**After the release, on a machine with the skill set installed:** nothing to
do. The skills, the prompts and the review-gates block are the ones of
1.49.0; running the installer again only moves the version in each
`.ai-skills.json` to 1.49.1.

**After the release, on a site of the external reviewer:** follow the 1.49.1
row of `consumers/openhands-review-hook/UPDATING.md`: deploy
`canvas_discovery.py`, for which `review-control` needs no restart. The
prompt template and the skill the reviewer follows are unchanged, so the
"Every release" steps change only the release they name: a site whose
`SKILL_SOURCE` clones a release tag changes the tag to `v1.49.1`, renders
again and installs the prompt, and a legacy receiver is then restarted while
idle. To see that it took effect: `cmp` of the deployed
`canvas_discovery.py` against the release's prints nothing, and the Auto
Reviews page lists the connection's models as before.

### Changed

- hands: `UPDATING.md` gives OpenCode's skills directory as
  `${XDG_CONFIG_HOME:-$HOME/.config}/opencode/skills`, as the installer
  resolves it, and names the four clients the installer writes the
  review-gates block for (Claude Code always; OpenCode, Codex and Gemini CLI
  when their directory exists). OpenHands gets no block.

### Fixed

- hands: Auto Reviews lists every model of an Anthropic API connection, not
  only the first page. The discovery helper follows the list's `has_more`
  with `after_id`, on the same endpoint with the same headers, and still
  refuses a redirect on any page. It asks for at most 10 pages and starts
  none after 30 seconds, and refuses a list that does not end or does not
  say where it continues. Deploy `canvas_discovery.py`
  (`consumers/openhands-review-hook/UPDATING.md`, row 1.49.1).

## [1.49.0] - 2026-11-26

Where a repository names its scope owners, and when an agent asks for them
(#159). The review-gates block says that a repeat review counts a
disposition only from the repository's owner on GitHub, or from an account
named in the "Scope owners" line of the review guide on the base branch,
which on Gitea and GitLab is the only way. The operator chooses those
accounts for each repository, and an agent asks rather than fills the line
in. forge-gates `request-review` reports the line's state on Gitea and
GitLab at every request, so that report is when to ask.

**After the release, on a machine with the skill set installed:** run the
one-liner again, or `./install.sh` with the same flags from a checkout of the
release (`git fetch --tags && git checkout v1.49.0`). Include `-a`
(`--agents-md`), as the one-liner's default does, because the review-gates
block changed. To see that it took effect:

- `.ai-skills.json` in each skills directory names `"version": "1.49.0"`;
- where the manifest lists `forge-gates`,
  `forge-gates/scripts/forge_gates.py` there contains `scope_owners`;
- the instructions file the block was written into (for a user install,
  `~/.claude/CLAUDE.md`) contains `asks the operator what to write there`.

**After the release, on a site of the external reviewer:** follow the 1.49.0
row of `consumers/openhands-review-hook/UPDATING.md`. The prompt template,
the review rules and the runtime are unchanged; inside `oh-code-review`, only
the guide template's "Scope owners" line changed. A site re-applies the
block; one whose `SKILL_SOURCE` clones a release tag changes the tag to
`v1.49.0` and renders the prompt again, and a legacy receiver is then
restarted while idle; one that reads the skill from a local copy refreshes
that copy.

### Added

- forge-gates: `request-review` reports whether the review guide on the
  base branch names the scope owners, on Gitea and GitLab. A new
  `scope_owners` entry says `named` (with the line's accounts), `missing` (no
  guide, no line, an empty line or the template's placeholder, with what to
  do) or `unknown` (the guide could not be read), and the summary line
  repeats a `missing` or `unknown` one. It never refuses a request and
  writes nothing; GitHub is not read. An agent learns that it must ask the
  operator at the moment it requests a review, from a script, instead of
  reading the guide itself before every review.

### Changed

- The review-gates block says where a repository names its scope owners.
  Since 1.47.0 a repeat review counts a disposition only from a GitHub
  repository's OWNER or from an account named in the "Scope owners" line of
  the repository's review guide on the base branch, and on Gitea or GitLab,
  which report no owner role, only from the latter. The rule was in the
  skill's reference and in the guide template, which only a new guide is made
  from, so a repository learned it from the first review that did not count
  its owner's disposition, when the line can no longer reach the base branch
  in time. The block, which the agents in every repository read, now says so.
  It also says who fills the line in: the operator decides for each
  repository which accounts are named, an agent's account included, and an
  agent that finds the line absent or empty asks the operator what to write
  instead of choosing the accounts itself. Reinstall with `-a`
  (`--agents-md`) to update it. The guide template's "Scope owners" line says
  the same to an agent that writes a guide.

## [1.48.0] - 2026-11-26

A refinement of the 1.47.0 review rule, and two changes for hands sites.
`oh-code-review`'s fail-safe test protects the data the product is documented
to keep, so losing only a rotated log, a cache or a temporary file in a
compound-fault state is a FOLLOW_UP, unless a repository's guide lists it. A
disposition from an account the repository does not trust is reported in a
`SCOPE-OWNERS:` line that names the remedy (#157). `UPDATING.md` says which
release each part of a site is at (#156), and Auto Reviews can use an
Anthropic API connection (#155).

**After the release, on a machine with the skill set installed:** run the
one-liner again, or `./install.sh` with the same flags from a checkout of the
release (`git fetch --tags && git checkout v1.48.0`).
Include `-a` (`--agents-md`), as the one-liner's default does, because the
review-gates block changed. To see that it took effect:

- `.ai-skills.json` in each skills directory names `"version": "1.48.0"`;
- where the manifest lists `oh-code-review`,
  `oh-code-review/references/dispositions.md` there contains `SCOPE-OWNERS:`;
- the instructions file the block was written into (for a user install,
  `~/.claude/CLAUDE.md`) contains `protected data lost or corrupted`.

**After the release, on a site of the external reviewer:** follow the 1.48.0
row of `consumers/openhands-review-hook/UPDATING.md`. The prompt template is
unchanged, so what a site does for the rule depends on its `SKILL_SOURCE`:

- a clone with no branch named does nothing;
- a clone of a release tag changes the tag in the site file to `v1.48.0`,
  renders the prompt again and installs it;
- a local copy is refreshed.

For #155, deploy `canvas_discovery.py` and restart `review-control`. A
repository on a forge that reports no owner role (Gitea, GitLab) names its
scope owners in its review guide on the base branch before its first
disposition. To see that it took effect, read the source the installed
prompt names (`head -4 <PROMPT_FILE>`): its
`skills/oh-code-review/references/dispositions.md` contains `SCOPE-OWNERS:`.

### Changed

- **`oh-code-review`'s fail-safe test protects the data the product is
  documented to keep.** A compound-fault state fails safe when it loses only a
  diagnostic by-product the product itself rotates, expires or rebuilds (a
  rotated log, a cache, a temporary file): the finding is a FOLLOW_UP that
  names what is lost. Stores, configuration, credentials and anything a
  documented command reads back as the truth are protected, and a repository's
  review guide may list more (a new "Protected data" line in the guide
  template). A loss on the plain path, a secret exposed, a half-written state
  misread later and a false success are judged as before. The rule that a new
  compound-fault finding on a surface already returned once opens no round
  says that the surface is the component or contract, not the file or the
  state. The review-gates block says "protected data": reinstall with `-a` to
  update it.
- **A disposition that does not bind says how to fix it.** On a forge that
  reports no owner role, a disposition counts only from an account the guide's
  "Scope owners" line names on the base branch. A review that does not count
  one now says so in an OBSERVATION of one fixed line, `SCOPE-OWNERS:
  <account> does not bind here; name scope owners in the "Scope owners" line
  of the guide on the base branch`. **A repository on such a forge (Gitea,
  GitLab) names its scope owners in that line before its first disposition.**
  No agent's account is named by default, since an agent would accept its own
  risks; naming one is the owner's decision. Who is trusted does not change.
- hands: `consumers/openhands-review-hook/UPDATING.md` says which release each
  part of a site is at. A site's prompts, the skill its reviewer follows, the
  review-gates block and the installed skills are updated by different steps,
  and one site had the last two at a release six weeks older than its prompts
  with nothing reporting it. The checklist now gives one command per part that
  shows whether the part is the release of the copy the update ran from (for
  a local copy of the skill and for each directory skills are installed in), and
  the copy itself is checked out at the release tag instead of pulled. It
  says what `install.sh --user --agents-md` writes without another option, and
  that a site repeats the options of its first install (`--skills`, `--tool`).
  It also describes naming a release tag in the clone of `SKILL_SOURCE`, so
  that the skill and the rendered prompt are the same release. No file that a
  site installs changed.

### Fixed

- hands: Auto Reviews can use an Anthropic API connection. Canvas offers
  Anthropic as a provider connection kind, and the page listed such a
  connection, but it asked every connection for its models the
  OpenAI-compatible way, at `<base URL>/models` with a bearer token. Anthropic
  answered 404, or 400 for a base URL ending in `/v1` because the
  `anthropic-version` header was missing, so the connection had no models
  and its Test failed with "Model endpoint not found". A connection of the
  Anthropic kind is now asked at `/v1/models` with `x-api-key` and
  `anthropic-version`, and a reviewer chosen from it gets the model string
  `anthropic/<model>` instead of the proxy prefix. A hands site:
  `consumers/openhands-review-hook/UPDATING.md`, row 1.48.0.

## [1.47.0] - 2026-11-25

One rule change in `oh-code-review` (#153). A finding names whether its
failure path is plain (one documented command, with at most one interruption
or failure of it) or a compound-fault state (two or more independent faults).
A compound-fault state that fails safe is a FOLLOW_UP, not a BLOCKER. An
unsafe one that needs more than two faults goes to the owner as an
`OWNER-RISK:` line, and the owner may answer it with `OWNER-ROUNDS:`. A
repeat review reads the earlier reviews and the scope owner's dispositions.
The dispositions, the verdict rule and the review levels are unchanged.

**After the release, on a machine with the skill set installed:** run the
one-liner again (it installs the latest release), or `./install.sh` with
the same flags after `git pull`. Include `-a` (`--agents-md`), which the
one-liner's default does, so the review-gates block in the agent
instructions is updated too. To see that it took effect:

- `.ai-skills.json` in each skills directory names `"version": "1.47.0"`;
- `oh-code-review/references/dispositions.md` there has a section
  `## Repeat reviews`;
- the instructions file the block was written into (for a user install,
  `~/.claude/CLAUDE.md`) contains `OWNER-RISK:`.

**After the release, on a site of the external reviewer:** follow the
1.47.0 row of `consumers/openhands-review-hook/UPDATING.md`:

1. Refresh the site's copy of the set. A site that reads the skill from a
   local copy refreshes that copy too.
2. Render the prompt again with `render.py` and install it. No service
   restart is needed.
3. Make sure the site's `CLONE_AND_FETCH` gives the reviewer a way to read
   a pull request's comments. The example sites name one for each forge.

To see that it took effect:

- the installed prompt file contains `OWNER-ROUNDS:` and `Repeat reviews`;
- the comment-reading command, run by hand with the reviewer's own
  credentials on a pull request that has comments, lists them;
- on a small pull request, a second `review-this` after a new commit gives a
  review that refers to the earlier review.

### Changed

- **`oh-code-review` tells a plain path from a compound-fault state.** Every
  failure path names its kind: plain (one documented command, with at most one
  interruption or failure of it) or compound-fault (two or more independent
  faults, or an object no command of the product makes). In a compound-fault
  state the reviewer checks only that the product fails safe; if it does, the
  finding is a FOLLOW_UP whatever its severity, and it names the state and
  the evidence, never code. A plain-path failure, and a compound-fault state
  that loses or corrupts data, exposes a secret, leaves a half-written state a
  later operation misreads or claims a false success, stay BLOCKER. An unsafe
  state that needs more than two faults goes to the owner as a fixed
  `OWNER-RISK:` line in the review's RISK section, and a pull request whose
  review carries one is merged by a person. The BLOCKER test's first condition
  is sharpened; the dispositions, the verdict rule and the levels are
  unchanged. The review gates carry the rule for the implementer's and a
  coordinator's own reviews, and the review guide template has a place for a
  repository's plain paths and its policy for compound-fault states.
- **A repeat review reads the earlier reviews and the scope owner's
  dispositions.** It keeps the first round's level and depth over the delta.
  A disposition counts only from the repository's owner or a maintainer (a
  GitHub repository's OWNER, or the scope owners its review guide names on
  the base branch):
  - REJECTED binds with its evidence;
  - RISK_ACCEPTED binds when it names the owner's acceptance;
  - FOLLOW_UP binds for a compound-fault state that fails safe.

  A plain-path failure, and the same unsafe state that returned the pull
  request before, still return it. A new compound-fault finding on a
  surface already returned once for one is a FOLLOW_UP that opens no round;
  the verdict is computed from all findings as before.

  The owner answers a READY review that carries an `OWNER-RISK:` line in one
  of three ways: merge with the risk accepted, leave the state to a follow-up
  (a task that fixes it in code, or an entry in the operator's recovery
  document that says how to see the state and recover from it) and merge, or
  try a fix within a number of rounds stated in one
  `OWNER-ROUNDS:` line. When the rounds are spent, the state is a FOLLOW_UP
  with the risk line again. The external
  reviewer's prompt says this, and the example Gitea sites name a way to
  read the PR's comments: re-render the prompt
  (`consumers/openhands-review-hook/UPDATING.md`). Reinstall with `-a`
  (`--agents-md`) to update the block in an agent's instructions.

## [1.46.0] - 2026-11-24

Three changes to the gate and delivery tools, and three rules for the way
into a review. A session requests the external review with one command,
`forge_gates.py request-review --pr <PR> --head <full SHA>`, instead of
adding the label by hand and starting `wait-review` (#151); its write on
Gitea and GitLab follows their API documentation and was not run live. A
delivery whose merge commit's CI a later pull request repaired is recorded
with `verify_delivery.py --ci-repaired-by <SHA>` instead of by hand, as
the verdict `confirmed_after_repair` (#150); a consumer that compares the
verdict with `confirmed` records nothing until it knows the new value. On
a Gitea before 1.27, `forge_gates.py gates --repo <DIR>` carries a review
over a base-only update instead of asking for a re-review (#149); below git
2.46 it refuses a clone with partial-clone or promisor settings. The
review gates name the three rules and `oh-code-review` gives every probe
line a verdict (#148): reinstall with `-a` to update the agents' block.

### Added

- **`forge-gates request-review` requests the external review of a head and
  waits for it.** It adds the existing request label (`review-this`, or a
  `review-this:<profile>` variant the caller names, with no fallback to the
  plain label) and then waits as `wait-review` does. Every refusal is decided
  on the forge's own answers before the write, and a read that fails refuses
  the request with nothing written: a pull request that is not open or is at
  another head, a request label or the reviewer's working label already on, a
  review of the head with no newer failure comment, and a label the forge
  does not define (GitLab's write would create it, so it is read first on
  every forge). The write is never retried. Once the label is on, the
  document says so whatever ends the wait. The reviewer's label of an earlier
  review is reported, not removed, and the count of READY reviews is
  information only. The Gitea and GitLab writes follow their API
  documentation and are tested against recorded answers only.
  `wait-review` takes `--review-after TIME`, a time the forge gave, so a
  resumed wait does not take a review that a newer failure superseded as
  the answer; request-review's document gives the resume command.

- **`verify-delivery` and `forge-gates merge-check` take `--ci-repaired-by
  SHA`, for a merge commit whose CI a later pull request made green.** The
  merge commit's run stays red for good, so such a delivery was recorded by
  hand. Naming the later pull request's merge commit (the full SHA, never
  inferred) gives the new verdict `confirmed_after_repair` with exit code
  0, when the forge answers that the commit descends from the merge
  commit, that it is another merged pull request's merge commit on the
  same base branch, and that every check that failed ran again there under
  the same name and succeeded (a skipped or neutral run is not one) and all
  its other checks are green. Only a present value of the expected type in
  the forge's answers counts. The merge commit's failed runs
  stay listed, and the evidence names the later commit's runs under the
  new kind `post_merge_ci_repaired`. A consumer that compares the verdict
  with `confirmed` records nothing until it knows the new value. Without
  the flag nothing changes.

- **`forge-gates` and `verify-delivery` take `--repo DIR`, a local clone
  for a Gitea before 1.27.** Such a Gitea answers its compare API with
  JSON instead of a diff, so a review of an older head could not be
  carried over a base-only update and the gates asked for a re-review.
  Where the forge gives no diff, git now computes the change identity in
  the named clone, and the result says `identity_source: git`. The
  clone's local state cannot change the answer: the caller's `GIT_*`
  environment, system and global configuration, replace refs, grafts and
  the commit-graph are not used, and every diff option the clone's own
  configuration could change is fixed, submodule changes included.
  `gates` uses git for both identities it compares; the delivery check
  uses it only when the forge's trees show the merged content is the
  final head's, and never for the merged change itself. Nothing is
  fetched: with git 2.46 or later lazy fetching is off, so a partial
  clone that lacks an object fails. Below git 2.46, the check refuses a
  clone with partial-clone or promisor settings, because support varies
  by patch release, whatever the setting's value. A shallow clone is
  refused, and a commit the clone lacks is reported with "fetch it". Where the forge
  gives the diff, nothing changes.

### Changed

- **The review gates carry three rules for the way into a review**
  (`agents/review-gates.md`, after "Granularity"): the threat model and the
  bounds are written before the work on a sensitive surface or at size M
  and up; from the first external return, each finding gets the scope
  owner's disposition before any code is written for it; and every command
  and statement a change adds to a document or a script is run once for
  real before the first external request and before a run on a host,
  against a disposable target when it changes something outside the
  working copy (added in review). They come from a trial of the process in
  four projects. Reinstall with `-a` (`--agents-md`) to update the block in
  an agent's instructions.
- **`oh-code-review`: a reviewer's own probes get a verdict, line by line.**
  The verification stage's new step 2 turns every line of a probe's output
  into a verdict against the acceptance criteria before the review is
  written.

## [1.45.1] - 2026-11-19

Two changes to how the Auto Reviews settings service of a hands site
answers a save it does not take. A save the provider refuses names the
role and whether its model or its reasoning effort is no longer offered
(#145), and a malformed save is answered as one before the helper is
asked (#146). A hands site: see the 1.45.1 row in
`consumers/openhands-review-hook/UPDATING.md`. The installed skills and
prompts are the same as in 1.45.0.

### Changed

- hands: a save in Auto Reviews that the provider refuses says which role
  was refused and why. A model or a reasoning effort can leave a
  provider's list between the page's load and the save; the page then
  showed its general "discovery or settings unavailable" text, as for an
  outage. It now reads, for example, "Fallback reviewer: this model is no
  longer offered by its provider. Nothing was saved. Reload, then choose
  again." The helper names the reason as one of two fixed words and the
  role by its place in the request, never text from a provider. A hands
  site: `consumers/openhands-review-hook/UPDATING.md`, row 1.45.1.

### Fixed

- hands: the Auto Reviews settings service answers a malformed save as a
  malformed save. A role without a model, with a provider that is no
  `kind:name`, or with a field the service does not know is answered 400
  before the helper is asked; a role with only a provider used to reach
  the helper and come back as the general "unavailable" failure (503).
  The shape of a selection is now one definition, shared by the service
  and the helper. A `refused` answer of the helper counts as a refused
  selection only for a save: for a connection test, the provider list or
  a model list it is that endpoint's general failure, where the
  connection test would have lost its `{ok, message}` answer. The page
  sends neither such a save nor meets such an answer; this hardens the
  service. A hands site: the same row.

## [1.45.0] - 2026-11-19

Two additions for hands sites and a change to the Windows one-liner. The
Auto Reviews page shows how each account connection's login stands, and
a review that fails on the login says so on the pull request (#142). The
Codex account connection offers every reasoning effort its adapter names,
`max` and `ultra` included, each model only those it takes (#143). The
Windows one-liner is documented in its plain form first, and an
execution policy it cannot lift names the ways out (#141); that is in
`README.md` and `boot.ps1`, which the one-liner always reads from `main`.
A hands site: see the 1.45.0 row in
`consumers/openhands-review-hook/UPDATING.md`. The installed skills and
prompts are the same as in 1.44.1.

### Added

- hands: Auto Reviews offers every reasoning effort the Codex account
  adapter names, per model. The list was fixed at `low` to `xhigh`, while
  the adapter also offers `max` and `ultra`, and not every model takes
  every effort. Model discovery now returns, for each Codex model, the
  efforts the adapter lists for it; the page narrows the effort list to the
  chosen model and keeps a choice the new model takes; saving an effort
  the model does not list is refused. A profile whose own effort field
  was set in the Canvas profile editor shows that effort instead of
  "Adapter default", and a new profile built from such a profile no longer
  inherits that field, which would have overridden the effort chosen in
  Auto Reviews. A saved effort the model or provider no longer offers
  stays visible, marked "not offered", and Save waits until it is
  replaced; before, the page showed the default in its place and the next
  save of any other field stored that. A save sends all its roles to the
  helper in one call, which asks each provider for its models once and
  checks every role before the first profile is written, so a refused
  role leaves no new profile of another role behind. A Codex profile without
  an effort runs at the adapter default, which can be `low`. A hands site:
  `consumers/openhands-review-hook/UPDATING.md`, row 1.45.0.
- hands: the Auto Reviews page shows how each account connection's login
  stands, and a review that fails on it says so. An account login (Claude,
  Codex) ends on its own, a Claude subscription login after about a
  month, and until now the first sign was a failed review whose comment
  said only that the conversation entered error state. The provider list
  now has a line under each account connection: valid until when, ending
  within a week (a warning), ended, missing, or stored but unreadable for
  the server. The discovery helper reads it from the adapter's own login
  file inside the Canvas container: whether the tokens are there and the
  date the login ends, never a token's value. When a review's account
  agent cannot authenticate, the failure comment names the profile and
  the fix (log in to that account again on the hands host, then re-add
  the label), and the journal logs `review account login failure`. The
  runner recognizes it from the final run of error events, because the
  terminal event of an ended login is a generic one. A hands site:
  `consumers/openhands-review-hook/UPDATING.md`, row 1.45.0.

### Changed

- **The Windows one-liner is documented in its plain form, and a policy
  it cannot lift names the ways out.** `README.md` and the header of
  `boot.ps1` show `irm .../boot.ps1 | iex` first, for a PowerShell
  window, and give the `powershell -ExecutionPolicy Bypass -Command`
  wrapper for `cmd.exe` and scripts. Where the execution policy cannot be
  lifted for the process, the error now also says when the scope is set
  by Group Policy and names two ways out: a policy that runs local script
  files (`RemoteSigned` is enough), or the bash one-liner in Git Bash,
  which runs no PowerShell script.

## [1.44.1] - 2026-11-18

Two fixes. The PowerShell one-liner installs on a Windows machine with
the default execution policy (#138), and `forge-gates`' `wait-review` no
longer reports the external reviewer as failed because a review used the
failure phrase (#139). Update to get the second; the first is in
`boot.ps1`, which the one-liner always reads from `main`. A hands site
has nothing to do.

### Fixed

- **`irm .../boot.ps1 | iex` installs under the default execution
  policy.** On a Windows machine whose policy is `Restricted` (the
  default on client editions) or `AllSigned`, the one-liner typed in a
  PowerShell window downloaded and verified the archive and then stopped:
  the boot script, piped to `iex`, runs under any policy, but the
  installer is a file, and PowerShell refused it ("running scripts is
  disabled on this system"). `boot.ps1` now allows scripts for its own
  process while the installer runs (through the process scope's
  environment variable, `PSExecutionPolicyPreference`), says so in one
  line, and puts the caller's setting back afterwards, also when the
  installer fails. A policy set by Group Policy cannot be lifted from a
  process: the script then stops before the installer with a message
  that names the policy and its scope, and installs nothing. The
  `powershell -ExecutionPolicy Bypass -Command` wrapper keeps working and
  is no longer needed in a PowerShell window.
- **`forge-gates`: `wait-review` no longer takes a review for the
  reviewer's failure.** It answered `reviewer_failed` when a trusted
  comment naming the head contained the failure phrase (`could not run`)
  anywhere in its text, so a local review that used the phrase in a
  sentence ended the wait while the external review was still running. A
  comment that carries a review header is now never a failure comment;
  the reviewer's own failure comment ends the wait as before.

## [1.44.0] - 2026-11-18

A hands deployment now shows when it cannot reach its forges, and loses
no Gitea review request to an outage (#135). The Auto Reviews page lists
each forge as reachable, failing (since when, and why) or quiet, and the
Gitea receiver sweeps the org's open pull requests for a request whose
webhook was lost. The GitHub poller no longer stops on a pull request
with two explicit reviewer labels (#136). Only a hands site has anything
to do: `consumers/openhands-review-hook/UPDATING.md`, row 1.44.0, lists
the files to deploy and the services to restart. The skills, prompts and
installers are unchanged.

### Fixed
- hands: one pull request with more than one explicit reviewer label
  (`review-this:<a>` and `review-this:<b>`) stopped the GitHub poller's
  whole poll, every poll, so no other request on GitHub ran while it stood.
  The poller now skips that PR, serves the others, and posts one note on it
  naming the labels and asking to keep one. The PR's comments are the
  record, so a restart does not post the note again.

### Added
- hands: the receivers record their last contact with the forge in
  `forge-status-<forge>.json` beside the run state, and the Auto Reviews
  page shows it (`GET /api/review-control/status`): one line per forge,
  saying whether it is reachable, since when it is failing and why, or that a
  receiver has gone quiet (no contact for three check intervals and a
  minute: stopped or hung). An outage could not be seen before: a receiver
  that cannot reach its forge cannot comment on a pull request, and the
  journal was the only trace.
- hands: the Gitea receiver sweeps the org's open pull requests every
  `SWEEP_MINUTES` (default 5, `0` turns it off) and once at start, and
  starts a request whose webhook was lost. Gitea sends each webhook once,
  so a `review-this` added during an outage, or while the receiver was
  stopped, waited until someone re-added the label. A start from the sweep
  that fails with the request label still on only cleans up, so the PR does
  not get a comment on every sweep.

## [1.43.0] - 2026-11-16

The pre-push hook of `forge-gates` now also keeps private names off
public remotes (#133). **A hook installed with 1.42.0 needs no
reinstall.** The hook file calls the `forge_gates.py` that installed it
by its absolute path, so re-running the installer, which upgrades that
copy in place, gives the hook the new check. Run `install-hook` again
only if the hook should call a copy in a different place, or if the
Python it names is gone. The check is off until you write a
private-word file, one entry per line: `$AISKILLS_PRIVATE_WORDS`, else
`~/.config/aiskills/private-words` (`$XDG_CONFIG_HOME/aiskills/` when
that is set) on Linux and macOS, and `%APPDATA%\aiskills\private-words`
on Windows. Without the file the hook says in one line that the check is
off and lets the push go. A `private-hosts` file in the same directory
lists the hosts where the words may go. No installer creates or reads
either file.

### Added
- **The pre-push hook keeps private names off public remotes.** A person
  keeps a private-word file outside every repository (the names of their
  own hosts, machines, groups and users) and a private-hosts file that
  says where those names may go. On a push to any other remote, the hook
  of `forge-gates` refuses new text that holds a word: a ref's name, a
  tag's message, a new commit's message, its added lines and its added
  paths. Matching is literal, case-insensitive and whole-word (an entry's
  punctuation edge, as in `dir/` or `.domain`, is not bounded). A `!` line
  allows a word inside one fixed string, such as a reviewer's attribution
  link. A refusal names the commit and `file:line`, never the word and
  never the line it stands in, and everything the commands print passes a
  last scrub. Without a word file the check is off and says so in one
  line. The one-time skip covers it too, and its record names the checks
  it skipped; a skip reason that holds a word skips nothing.
  `forge_gates.py check-words` runs the same check over commits or a
  checkout's tracked files. The hook judges the real destination: with a
  `url.<base>.insteadOf` rewrite, git passes the alias as the hook's first
  argument and the rewritten URL as its second, and the check uses the
  second. It does not read history already pushed, text typed into a
  forge's web pages, or a word that is split or encoded. The installers
  are unchanged, and so is the hook file `install-hook` writes: a machine
  that installed the 1.42.0 hook gets the check by upgrading the skill.

### Changed
- **`post-review` checks the private-word file by default** (check
  `private_words`), unless the forge's host is in the private-hosts file.
  `--deny-file` is unchanged: it still matches any substring, and it adds
  to the word file.

## [1.42.0] - 2026-11-16

The pre-push review gate is now held by git instead of by memory (#131).
`forge_gates.py install-hook` puts a `pre-push` hook into a repository
that asks for it, and git then refuses a push whose head has no clean
review at medium or above recorded with `forge_gates.py record-review`;
the same check refuses a session link in the new commits' messages. No
installer installs the hook: re-run the installer to get the new
`forge_gates.py`, then run `install-hook` in each checkout that should
enforce the gate. Also in this release, aiforge-export gives aicrew the
same https install form as aimem and aiskills.

### Added
- **A git pre-push hook enforces the pre-push review.** `forge_gates.py
  install-hook` writes a `pre-push` hook into a repository; git then refuses
  a push whose head has no clean review at medium or above recorded with
  `forge_gates.py record-review`, the last step of the pre-push review
  (oh-code-review and the review-gates rules say so). The same check refuses
  a session link in the new commits' messages. Deletions, tags and pushes
  that add no commit are exempt. The hook never replaces a hook it did not
  write, goes into a global or system `core.hooksPath` only with
  `--shared-hooks-path`, and `uninstall-hook` removes it. A person can skip
  one push with `AISKILLS_PRE_PUSH_SKIP="<reason>" git push ...`: the skip
  is printed, recorded, and named by the next review. The installers do not
  install the hook; a repository opts in with the command.

### Changed
- **aiforge-export gives aicrew the https form.** aicrew v0.11.0, its first
  release that publishes its installers, documents `curl ... |
  AICREW_BASE=<url> bash` and `irm ... | iex` in `boot.sh`, `boot.ps1` and
  `install-aicrewd.sh`, so `README.txt` gives aicrew both forms, as it does
  aimem and aiskills.

## [1.41.0] - 2026-11-15

One change: the rule against session and conversation links now covers every
git artifact on every remote, the README shows the Claude Code setting that
stops the client from offering such a link, and `forge_gates.py check-links`
checks commit messages and a pull request description before a push (#129).
Re-run the installer with `--agents-md` (or `-AgentsMd`) to carry the new
rule into the managed review-gates block.

### Changed
- **No session links in any git artifact, on any remote.** The review-gates
  rule forbade a session or conversation URL only in a review comment and
  left commits and pull request descriptions to the client's attribution,
  which in Claude Code adds a `Claude-Session:` trailer and a session link.
  The rule now covers commit messages, pull request titles and descriptions,
  comments, reviews and QA reports on every remote, public or private; the
  plain `Co-Authored-By:` line stays.
  - For an agent: the pre-push review reads the pending commits' messages and
    the pull request description for such a link, and a hit is fixed before
    the push. `oh-code-review` no longer accepts a conversation link as
    evidence on a private host either.
  - For a person: the README shows the Claude Code setting that stops the
    client from offering the link, `"attribution": {"sessionUrl": false}` in
    `~/.claude/settings.json`. The installers do not set it.

### Added
- **`forge_gates.py check-links`.** Reads the messages of a commit range and
  any text file (a pull request description) for a session URL or a
  `Claude-Session:` trailer, without a forge or a token, and reports each hit
  by its source and line, never by its text. `post-review` now refuses the
  trailer form too, with the same line test.

## [1.40.1] - 2026-11-15

1.40.0 was tagged and not published: its release job stopped at the
real-release test before publishing (the first entry below says why).
1.40.1 ships everything listed under [1.40.0] together with that fix.

### Fixed
- **The aiforge export's provenance lookup survives a rate-limited
  address.** 1.40.0 added one unauthenticated call per product to the forge's
  API, to look up build provenance, and the script took no token. The API
  allows 60 unauthenticated calls an hour per address, and a hosted runner
  shares its address. The real-release test runs on every CI leg; it passed
  on the pull request, on the merge commit and in the release's macOS leg,
  and then got HTTP 403 in the release job, which stopped before publishing.
  The 403 was most likely the shared limit, which is not observable from the
  log. **1.40.0 was tagged and not published.** Now:
  - with `GH_TOKEN` or `GITHUB_TOKEN` set, the script sends the token to
    `https://api.github.com` only: never to a download host, never after a
    redirect, and not to a host given with `--api-base`;
  - a 403 or 429 from the API stops the export with a message that names
    the limit and the variables, and still writes nothing;
  - a token the API does not accept (an expired one left in a shell) stops
    the export with HTTP 401 and a message that names the variable to
    replace or unset, never its value;
  - CI's test step holds the workflow's read-only token, so the lookup runs
    authenticated on every pull request, push and the release's macOS leg;
  - the release job's test step still holds no token, and there the
    real-release test skips with its reason on that refusal; with a token,
    the refusal fails the test.

## [1.40.0] - 2026-11-15

Tagged and not published; these changes ship in 1.40.1.

### Security
- **`boot.ps1` follows a download's redirects only to https.** Windows
  PowerShell 5.1 follows a redirect from https to http and downloads over
  http (PowerShell 7 refuses one). Every download `boot.ps1` makes (a
  release asset from GitHub, a mirror or the API, the unverified source
  archive, an https export's files) now follows each redirect itself, a
  relative `Location` against the URL it came from, and stops with nothing
  installed at a redirect from https to anything but https. An http mirror
  the operator named (`AI_SKILLS_BASE`) may still redirect to http, as
  Gitea does for a release download. `Authorization` is not sent past a
  redirect, as the cmdlet's own redirects do not send it.
- **`boot.sh` holds a download from https to https.** curl follows a
  redirect from https to http by default; every https download (and the
  token's latest-release lookup) now passes `--proto-redir =https`, and a
  refused redirect reads "a redirect that left https was refused".
- **An aiforge export carries the build provenance of the releases that
  publish it.** For a release whose workflow attests its files (aimem from
  v0.10.25), `aiforge-export` stores each exported file's attestation
  bundles, as the forge's API lists them, in
  `<product>/<tag>/attestations/<file>.jsonl`. It asks the API without a
  token, once per product, by the digest of the release's `SHA256SUMS`.
  `--trusted-root FILE` copies a Sigstore trusted root (the output of
  `gh attestation trusted-root`) into the export. README.txt gives the
  `gh attestation verify ... --bundle ... --custom-trusted-root ...` command
  that checks, with no network, that the release workflow built a file from
  its tag. It also says that a root travelling inside the export proves no
  more than `SHA256SUMS` does, so the root and gh must reach the closed
  network by another channel. A release without build provenance is
  exported as before, and the run and README.txt say so. The installers do
  not run this check, and `MANIFEST` and the files they read do not change.

### Changed
- **README.txt names aimem's process set when the release carries it.**
  When the exported aimem release lists `aimem-process.tar.gz` (from
  v0.10.25), README.txt's "Process sets" names the file under
  `<dir>/aimem/<tag>/` and gives `aimem process select` and
  `aimem process default set` with `--from-archive` and `--sums`, neither
  needing git or the network. For an earlier release the text that has the
  operator export a set on a connected machine stays.
- **The Windows install from an export copies `boot.ps1` first.** Windows
  PowerShell refuses an unsigned script read straight from a share named by
  a dotted host name or an address under `RemoteSigned`. The README, the
  header of `boot.ps1`, docs/aiforge-export.md and the `README.txt`
  `aiforge-export` writes (for every product) copy the script to `TEMP` and
  run the copy, with the copy inside the `try` and `-ErrorAction Stop`, so a
  failed copy never runs a copy an interrupted run left behind; the variable
  and the copy are removed afterwards.

## [1.39.0] - 2026-11-15

### Added
- **Closed-network install from an aiforge export.** `boot.sh` and `boot.ps1`
  take `AI_SKILLS_EXPORT`, the root of an export in format 1: an absolute
  directory or an `https://` URL, and on Windows also a drive path or a
  `\\host\share` path. The release is the one the export's `MANIFEST` names
  (`aiforge-export 1`, then an `aiskills <tag>` line) unless `AI_SKILLS_REF`
  names another; its archive is read from `<export>/aiskills/<tag>/` and
  checked against the `SHA256SUMS` beside it. No other host is contacted and
  the output names no GitHub URL. A missing `MANIFEST` with no
  `AI_SKILLS_REF`, an unknown format, a missing `aiskills` line, a tag that
  is not a release, a missing file or a checksum mismatch stops with the path
  and installs nothing. Plain http is refused, and `AI_SKILLS_EXPORT` together
  with `AI_SKILLS_BASE` or `AI_SKILLS_ARCHIVE` is refused. `AI_SKILLS_BASE`
  keeps its meaning, a Gitea mirror. The README shows the closed-network form
  beside the connected one.
- The release publishes `boot.sh` and `boot.ps1` as assets, copied from the
  tag and listed in `SHA256SUMS`, so an export holds every file its install
  reads. A tag without them is not published.
- **`aiforge-export`, a new skill.** Its helper writes an aiforge export on a
  connected machine: the latest (or named) releases of aimem, aicrew and
  aiskills, each release's files unchanged under `<product>/<tag>/` with its
  whole `SHA256SUMS`, the binaries only for the platforms `--platforms`
  names, plus `MANIFEST` and a `README.txt` with the install commands for
  that export's tags, for a copied directory and, where the product's
  installers document it, for an https server. Every file is checked against
  its release's sums as it downloads. The export is built beside `--out`,
  with the permissions any new directory gets there, and renamed into place
  only when complete, so a failed run writes nothing. It refuses a sum mismatch, a
  missing file, a URL or redirect that is not https, and an aimem release
  whose sums list no installer files (before v0.10.23). For a release that
  does not yet publish its installer scripts as assets, `README.txt` says
  what is missing. `docs/aiforge-export.md` defines format 1, its six rules,
  and how each product's installers read it.
- A test keeps every shipped text free of hosts outside an allow-list:
  each URL host (IPv6 literals included), IPv4 address and dotted host name
  in the release archive must be a reserved example name (RFC 2606, RFC
  6761), the loopback interface, a documentation address, or a listed public
  reference with its reason.

Without `AI_SKILLS_EXPORT` the boot scripts behave as before: they still
read only a release's archive and `SHA256SUMS`, so every earlier release,
which has no boot-script assets, installs as it did.

## [1.38.0] - 2026-11-12

### Changed
- oh-code-review groups follow-ups per surface, and a follow-up names the
  outcome that closes it instead of the smallest first increment. A new
  section of `references/dispositions.md`, "Follow-ups are grouped per
  surface", says that the follow-ups of one review that share a surface
  become one task, added to an open task for that surface when one exists,
  sized S or larger with its group. **Structured findings rename two keys:**
  `boundary` is now `surface` and `first_increment` is now `outcome`, and the
  text format's `Boundary:` and `First increment:` lines are now `Surface:`
  and `Outcome:`. Automation that reads the old keys must rename them. The
  "Code review gates" block (`agents/review-gates.md`), which `--agents-md`
  writes into agent instructions, says the same, and its granularity line
  now matches the decomposition rule: work is not cut finer than S, an XS
  outcome stays one task, and L or XL work is split only where a reviewer
  could not read a part whole.
- CI on pull requests and on `main` runs on Linux and Windows only. The
  release workflow runs the tests and the one-liner install on `macos-latest`
  at the commit it releases, before it publishes, so a Mac-only failure stops
  the release. GitHub's macOS runners went unassigned for long stretches and
  held merges until someone re-ran the job. The `main` ruleset in
  `.github/rulesets/main.json` no longer requires the macOS checks.

## [1.37.0] - 2026-11-10

### Added
- Auto Reviews warns on a saved reviewer role whose account profile pins
  its adapter in its own launch command (`<package>@<version>`, for example
  `npx -y @agentclientprotocol/claude-agent-acp@0.76.0`). Such a profile
  ignores the adapter the site installs on `PATH`, and a newer model can
  fail when a review starts. The warning names the pinned version and the
  command to use instead (the adapter's binary). It does not block reviews.

### Fixed
- The review-hook runtime step took about 950 s on GitHub's macOS runners
  against about 125 s elsewhere: `HTTPServer.server_bind` looks up the
  server's name with `socket.getfqdn`, and `getfqdn("127.0.0.1")` took 35 s
  there (it took 0.0 s on Ubuntu and 0.04 s on Windows). Each Gitea adapter
  test pays for that when it starts `review_hook.py`. The receivers
  (`review_hook.py`, `review_control.py`) and the tests' servers now use a
  `LocalHTTPServer` that skips the lookup; they listen on a loopback address
  and never use the name.
- Review runner: a review conversation that the codex ACP agent ends with
  `exceeded retry limit, last status: 429` (a finish, not an error event)
  counts as a rate limit and starts the configured fallback, instead of
  failing as "finished without posting a review". Only the conversation's
  last agent action is read, and its message must be exactly that text.
- Review runner: a review written by the fallback profile gets a note on the
  PR from the runner naming the head, the fallback and the primary profile,
  posted before the done label and once per head: the PR's comments are the
  record, so a restart or a repeated label swap never doubles it, and a run
  labelled after a restart posts it if it is missing. The journal's
  `review done` line gains `fallback-from=<primary>`, so a switch is visible
  whatever the review itself says.
- `forge-gates wait-review`: a UUID in a failure comment, such as the
  conversation id hands names, no longer reads as an abbreviated SHA of
  another head, so the failure ends the wait instead of running to the
  timeout.

### Changed
- `AUTO-REVIEWS.md`: a new section, "Account adapter version: one pin per
  site". Auto Reviews lists account models from the adapter on the
  container's `PATH`, while an agent profile with its own versioned launch
  command bypasses a site's pinned adapter and fails on newer models (Claude
  Code answers 400 "does not support this model"), and Auto Reviews copies
  that command into every new profile of the provider. Such profiles should use
  the command `claude-agent-acp`. The section also covers the bind-mount
  inode trap and model ids that a newer adapter drops. `UPDATING.md`'s
  Unreleased row tells a site to check its profiles.
- The client versions the Clients workflow checks, and the README table
  that names them: Claude Code 2.1.322 (was 2.1.283), Codex 0.167.0
  (0.157.1), OpenCode 1.19.5 (1.18.32), OpenCode v2 2.2.6 (2.0.18) and
  Gemini CLI 0.67.0 (0.61.0).
- CI's review-hook runtime step runs verbosely and reports its 20 slowest
  tests (`-v --durations 20`).

### Removed
- `processes/aimem/`, which since 1.35.0 held only a pointer to the aimem
  process set's new home in the aimem repository (#98). The README's process
  set paragraph links there; selections pinned to an earlier ai-skills
  commit keep working, since a hub stores the files of the commit it
  selected. `NOTICE.md` no longer lists `processes/`.

## [1.36.0] - 2026-11-05

### Added
- `forge-gates post-review` posts the local review as one new comment, and
  only in the form `verify-delivery` reads (#108). Line 1 must be the review
  header the delivery check's pattern reads, with the head's full SHA, and
  that SHA must be the open pull request's current head. `VERDICT` stands
  alone with only the verdict word on its next non-blank line (a `VERDICT:`
  one-liner is named with its line number), the attribution line is present
  at the header's level, and no session link or `--deny-file` entry appears.
  It never edits a comment and never retries a write; `--dry-run` runs every
  check and posts nothing. Twice a READY review had been invisible to the
  delivery check because of its layout, and an edit after the merge cannot
  repair that.
- `verify-delivery`, `oh-code-review` and the review-gates block say to post
  the review before the merge and never to edit it afterwards, and point to
  `post-review`.

## [1.35.1] - 2026-11-03

### Fixed
- The release archives store every script executable: `install.sh`,
  `boot.sh`, the skills' helpers (`forge_gates.py`, `verify_delivery.py`,
  the readiness report's scans) and the review-hook's entry points were
  stored as plain files, so `./install.sh` from an extracted archive failed
  with "Permission denied". Every tracked file that starts with `#!` is now
  stored with mode 755; a test checks the tree on every pull request and the
  release refuses a commit with a script that is not.
- `verify-delivery`: the default verdict pattern accepts blank lines between
  the `VERDICT` line and `READY_FOR_HUMAN_MERGE`, a layout the external
  reviewer sometimes writes; such a review used to read as not READY. The
  value must still be the first non-blank line after `VERDICT`, so prose in
  between still does not count. `forge-gates gates` reads the verdict word
  the same way. The tests' Git environment now resets the credential helper
  list, so a helper configured in the checkout itself never runs during them.

### Changed
- `oh-code-review`: a review posted to a pull or merge request is written in
  English, whatever language the request used (POSTED REVIEW LANGUAGE).
  Posted reviews are read by other agents and later sessions, the skill's
  dispositions and verdict words are English, and other scripts cost two to
  three times the tokens. A review given only in the chat keeps the asker's
  language.

## [1.35.0] - 2026-11-03

### Added
- verify-delivery and forge-gates read the forge token from Git's
  credential helper (Git Credential Manager, the macOS Keychain, libsecret)
  when no token file is set: one `git credential fill` for the API base's
  host, with no shell, a timeout and every prompt switched off, so a missing
  entry is a usage error rather than a prompt. A new `--forge-user` names the
  user the token is stored under. A token file, when its variable is set,
  still comes first, and forge-gates still asks the GitHub CLI for a GitHub
  token. A token stored once in the platform's store now serves every call,
  with no copy on disk.

### Changed
- The review gates take a change's size and surface. An XS or S change on an
  ordinary surface gets the implementer's high review at the final head and
  the external review, with no second local reader; a change of size M or
  more, or on a sensitive surface, keeps the second reader. verify-delivery's
  default of two required reviews is met by the implementer's review as the
  local one. A granularity rule sits beside the table: one task, one pull
  request, one squash commit; tasks no finer than S; findings grouped per
  surface; L and XL split no finer than M. The pull request lifecycle names
  an option a project may declare in its AGENTS.md: the coordinating agent
  session merges an ordinary pull request once the reviews its gates require
  are READY and CI is green, while sensitive and release pull requests stay with the person;
  verify-delivery then needs `--allow-bot-merge` for a bot account.
- The aimem process set moved to the aimem repository, where it is
  `processes/aimem/` (aimem commit
  `4811a8800ec5f038e52bdf8c516f736e00c91036`; aimem v0.10.14 is the first
  release that carries it). Here `processes/aimem/` now holds only a pointer
  README with the select command against the aimem repository; the directory
  is removed in the release after this one. Selections pinned to an ai-skills commit
  keep working, since a hub stores the files of the commit it selected.

## [1.34.0] - 2026-10-22

### Added
- `forge-gates`, a new skill that reads the review gates before the merge
  from the forge (GitHub, Gitea, GitLab), so agents stop writing their own
  watchers. `wait-review` waits for the external reviewer's comment for a
  pushed head: any abbreviation of 7 to 40 digits, trusted authors only, and
  a failure comment ends the wait only when it is newer than the latest
  request label. `gates` says whether the current head is ready for a person
  to merge: open, not a draft (Gitea's title prefixes included), the required
  reviews READY at the head or carried from an older head whose change is the
  same, and CI green at the head (GitLab's merge request pipeline).
  `merge-check` prints `verify-delivery`'s document. On GitHub without a
  token file, the token comes from `gh auth token --hostname` for the API's
  own host, with the CLI's global token variables removed. The design is in
  `docs/design/forge-gates.md`.
- The installers install `verify-delivery` whenever `forge-gates` is
  selected: the new skill imports its module.
- `verify-delivery`: the delivery document is built by `deliver()`, which
  `forge-gates merge-check` shares; the output is unchanged.

### Fixed
- The GitHub review poller no longer creates a `review-this:default` request
  label. Canvas starts its chats from the `default` agent profile and may
  repoint it to another model on its own, so the label named a reviewer whose
  model could change silently (it duplicated another profile's label). A
  `review-this:default` label that already exists is still served. Operators
  delete the existing labels after deploying (UPDATING.md).
- Review-hook runtime tests: the receiver tests no longer print
  `ConnectionResetError` tracebacks while passing. The test stopped the
  receiver as soon as the run ended, while the webhook of the run's last label
  change was still on its way, so that webhook was cut off and never handled.
  The test now waits until every such webhook was delivered and handled, and
  a failed one fails the test; a webhook the receiver refuses (an HTTP error)
  fails it too, where it used to be retried as if the receiver were still
  starting and then dropped silently.
- The aimem process handbook says which external reviewer to request (the one
  deployed on the project's own forge, with the model its site runs) and what
  holds where none is deployed: the local high review is the pre-merge gate,
  and the external gate is reported as absent, never as passed.

## [1.33.14] - 2026-10-21

### Fixed
- Auto Reviews on agent-canvas 1.27 (OpenHands SDK 1.54). SDK 1.51 retired an
  agent profile's `enable_switch_llm_tool` flag: the `switch_llm` tool is now
  selected in the profile's `tools`, where the standard set (`tools` unset)
  includes it. Generating a profile failed there, and saving combined-mode
  settings was refused. The discovery helper now reads and writes whichever
  form the installed SDK has: on SDK 1.51 and later both profiles of a
  generated pair pin the standard tool set, the reading profile's with
  `switch_llm`. The control server reads a stored profile as the SDK does: the
  flag of schema 2 (on when absent, which was read as off before), else the
  `switch_llm` entry of schema 3's `tools`, and compares a pair without that
  entry. `enable_classify_and_switch_llm_tool` is a different tool (routing
  by meta-profile) and is not used.

## [1.33.13] - 2026-10-16

### Fixed
- hands receivers: every label change puts the new state label on before it
  takes the old one off, so a PR that hands is handling never shows no hands
  label. On pickup `hands-reviewing` now goes on first, then the request
  labels and `hands-reviewed` come off; when a review is done (also after a
  restart) `hands-reviewed` goes on first, then `hands-reviewing` comes off.
  Before, a client that read the labels in the gap of about two seconds saw
  none, added `review-this` again, and the same head was reviewed twice. A
  start whose first write fails now leaves the request label on, so the
  GitHub poller retries it at the next poll without a comment.
- review gates and `oh-code-review`'s external-review protocol: a read that
  shows no hands label right after adding `review-this` is not a lost
  request; read again before adding it again.

## [1.33.12] - 2026-10-13

### Fixed
- verify-delivery: the local review is recognised in the header forms
  members post, `[oh-code-review high]` (or max, ultra) and the level-less
  `[oh-code-review review]`, as well as `[oh-code-review (high) review]`
  (#89). Before, only the last form counted, so the delivery check reported
  the local review as missing. A level-less header does not show the review
  level; SKILL.md says so. The external review's pattern is unchanged.

## [1.33.11] - 2026-10-08

### Fixed
- Tests only, no change to what ships. The hands runner test of a note
  whose answer was lost now checks that the runner waits before it reads
  the comments back, not only that it waits. Moving the wait after the
  read-back passed before; it now fails (follow-up from the review of
  #77).

## [1.33.10] - 2026-10-08

### Fixed
- hands consumer, Gitea receiver: a re-request from the token's own
  account after a run is no longer skipped when the webhooks of that run's
  start never arrived (#64 item 24). The start's label changes stayed
  counted as the receiver's own for up to a minute, so the next webhook by
  that account could use one up. A run's end now drops the PR's remaining
  counts. A failed start whose own webhooks are lost still keeps them for
  up to a minute.

## [1.33.9] - 2026-10-08

### Fixed
- hands consumer, Gitea receiver: a request start that removes one of two
  request labels and then fails is reported once (#64 item 23). The
  webhook of the first removal still listed the second request label and
  ran the request again. The label changes of the whole start now count as
  the receiver's own (as those of its failure report did since 1.33.8);
  a run's relabelling at its end still does not, so a request label added
  during a run is still served.

## [1.33.8] - 2026-10-08

### Fixed
- hands consumer, Gitea receiver: a label webhook caused by the receiver's
  own label change is ignored (#64 item 22). After a failed start left the
  request label on, removing a stale `hands-reviewing` sent one more
  webhook that still listed the request label, so the request ran again
  and the "could not run" note could be posted twice. Each label change
  the receiver makes while reporting a failed start accounts for one
  webhook by the token's account within the next 60 seconds, and that
  webhook uses it up; a change that fails is not counted. Nothing else is
  counted: a run's own relabelling still lets its webhook serve a request
  label added meanwhile. Any further webhook is served as usual, so a site
  whose token belongs to a person still gets that person's requests,
  including one made right after the note. Logged as `own label change
  ignored`.

## [1.33.7] - 2026-10-08

### Fixed
- hands consumer, Gitea receiver: a failed request start is reported on the
  PR even when its request label could not be taken off (#64 item 21). The
  note adds "its request label is still on the pull request: remove it
  before adding it again". Gitea sends a label webhook once, so nothing
  retried the request and nothing said so. The GitHub poller still posts
  nothing in that case, since its next poll retries the request.
- hands consumer tests: the fallback used when the labels cannot be read
  after a failed start is now covered on both receivers (#64 item 20).

## [1.33.6] - 2026-10-08

### Fixed
- hands consumer: a request whose start fails after its request label was
  taken off now says so on the PR (#64 item 18): "could not run: the review
  could not start (HTTPError 503)", or whatever the error was, with the
  usual advice to add the label again, and `hands-reviewing` comes off as
  part of it. Before, only the receiver's journal recorded it. The live
  labels decide, so a removal whose answer was lost counts as done. While
  the request label is still on the PR, nothing is posted: GitHub's next
  poll retries the request (Gitea retries at the next label event), and a
  comment on every poll would flood the PR. The cleanup
  failure line is now `failed start not cleaned up`.

## [1.33.5] - 2026-10-07

### Fixed
- hands consumer: a failed request start takes `hands-reviewing` off the PR
  again before the PR is released (#64 item 17). A label write whose answer
  was lost may still have set it, and with no run behind it the next
  receiver start failed the PR as "the review service restarted mid-run".
  If that removal fails too, the receiver logs `working label not removed`.

## [1.33.4] - 2026-10-07

### Fixed
- hands consumer: a request whose start fails (the forge refuses a label
  change before the run begins) no longer leaves its PR claimed until the
  receiver restarts (#64 item 16). Before, every later request on that PR
  was ignored. Now the PR is released and the failure logged (`review start
  failed`), so the next request runs. Ask again by adding the request label
  (on Gitea, remove it first if it is still there); on GitHub the poll then
  goes on to the other PRs instead of stopping at the one that failed.

## [1.33.3] - 2026-10-07

### Fixed
- hands consumer: a review that was posted but could not be labelled done
  because the forge was down until the deadline no longer turns into a
  "could not run" failure after a late receiver restart (#64 item 7). When
  `hands-reviewing` cannot be removed either, the run stays in the run state
  file marked as posted. The next start of the receiver labels the review done
  without a new conversation or a PR comment. A new request on the PR drops
  it before the request's labels change.
  Restart recovery leaves every PR whose run the service resumed
  alone, even once that run has ended.
- hands consumer: a run resumed after its deadline reads its conversation once
  before it ends (#64 item 9). A quota or rate-limit error while the receiver
  was down now starts the configured fallback, and a conversation that finished
  without posting says so, instead of "no review posted".

## [1.33.2] - 2026-10-07

### Fixed
- hands consumer: a TLS certificate that fails verification is no longer
  treated as a transient error (#64 item 3). Before, a watch that met it
  polled into it for its whole window. Now the run ends at once and is logged,
  and a receiver's read is not retried for it. When the forge's own
  certificate is at fault, the failure cannot be posted to the PR either
  (it keeps `hands-reviewing`). A refused or dropped connection is still
  retried.
- hands consumer docs: AUTO-REVIEWS.md says how long a review is watched, and
  that retried forge reads can carry a watch a few minutes past its deadline
  in the worst case, longer when a read spans many pages (#64 item 4).

## [1.33.1] - 2026-10-07

### Fixed
- hands consumer: a "previous verdict stands" note whose POST got no answer
  no longer starts a full review on a PR it may already have told no review
  would run (#64 item 12). The runner reads the comments back first:
  - **The note is there:** the request ends as noted.
  - **It is not there:** the request is reviewed.
  - **The comments cannot be read either:** the request fails, and the
    failure asks for a look at the PR before the label is re-added.
- hands consumer: when the conversation finishes, or the deadline passes,
  while a bot comment names the head by an abbreviated SHA, the failure says
  so. Since 1.33.0 such a comment is no review of the head. The failure asks
  to check that the installed prompt is from 1.32.1 or later, instead of
  saying that no review was posted (#64 item 15).
- hands consumer tests: a refused (non-transient) comments read at the
  deadline is pinned as a service failure, not a missing review (#64 item 13).

## [1.33.0] - 2026-10-06

### Changed
- verify-delivery: a review counts for the final head when it names the
  head by its full SHA (#75). Before, any abbreviation the head started with
  did, so a commit made to share it and force-pushed after the review
  inherited the review. On GitLab an abbreviation still counts when the
  versions show the head as the one commit sharing it. Elsewhere such a review
  of the head is never READY, and it still supersedes an earlier review of the
  head (a newer RETURN_TO_IMPLEMENTATION is never hidden). A READY one is
  pending while GitLab's heads cannot be read.
  `--accept-short-head-sha` (new) accepts it anyway, for reviews posted before
  1.32.1, and the output reports `short_head_sha`. The test fixtures' local
  review names the head in full.
- hands consumer: the receiver counts a review of the head only when its
  marker line names the head by its full SHA (#75). It reviews afresh when the
  newest review names its head by an abbreviated SHA, rather than send it to
  the compare (#64 item 14). The prompt asks for the full SHA since 1.32.1.

## [1.32.1] - 2026-10-05

### Fixed
- verify-delivery: a review of an older head that names an abbreviated SHA no
  longer has that SHA sent to the forge as it is (#73). Git resolves a ref
  before an abbreviated object name, so a branch or tag of that name took its
  place. On GitHub and Gitea such a review now fails the content check: name
  the older head by its full 40-digit SHA, or re-review at the final head.
  Their commit lists lose a head that was force-pushed away, so a commit made
  to share the abbreviation could not be told apart there. On GitLab the
  abbreviation is expanded to the head of a version (one per push while the
  merge request is open), and only when nothing else among the versions and
  the commits matches it. No match, more than one, or no versions list
  fails. A full SHA is unchanged.
- verify-delivery docs: a GitLab merge commit equal to the head reads as a
  fast-forward.

### Changed
- oh-code-review and the hands review prompt: the review comment's first line
  names the head by its full 40-digit SHA (`reviewed at head <full-sha>`), so
  `verify-delivery` can carry a review of an older head over a base-only
  update on every forge. The hands receiver already asked for the full head;
  the prompt said "short" (re-render it, see `UPDATING.md`).

## [1.32.0] - 2026-10-05

### Added
- verify-delivery: GitLab merge requests (#54), with `--forge gitlab`, a
  merge request URL (subgroups included) or `GROUP/REPO!N`, and
  `GITLAB_TOKEN_FILE` (sent as a Bearer token). The four checks read:
  - **reviewed head:** the merge request's notes, without system notes. As on
    Gitea, each review needs a `--review-author` list, since GitLab has no
    author association.
  - **merge:** `merge_user`, typed by the `bot` flag of its user record (no
    flag, for example without a token, is `unknown`, not a person). The merged
    commit is the merge commit, else the squash commit, else the head itself
    (a fast-forward), reported as `merged_as`.
  - **merged content:** tree equality as a straight compare with no diffs (GitLab
    commits carry no tree id). The patch identity uses diffs rebuilt from the
    three-dot compare, with paths quoted as git quotes them, which hash like
    GitLab's raw diff. A fast-forward
    compares from the merge request's base, and fails without one. A change
    past GitLab's diff limits, text in which GitLab replaced bytes that are not UTF-8, a path
    with a control character or replaced bytes, and (before GitLab 18.4) a
    renamed file sent without text have no identity.
  - **post-merge CI:** the latest pipeline on the merged commit for the target
    branch with source `push`. Only `success` passes. `manual`, running and
    canceling pipelines are pending. `failed`, `canceled` and `skipped` fail, since a
    skipped pipeline ran no job.
  - **tests:** fixtures recorded from a live run on gitlab.com, one per merge
    strategy (a merge commit and a squash by a bot account, a fast-forward
    by a person), with the project, accounts, ids, SHAs, messages and file
    contents replaced by placeholders.

### Fixed
- hands consumer tests: the review-control drain test no longer fails on
  macOS when the reset from its deliberately bounded drain overtakes the
  answer. The client takes a reset as the end of the answer, so a refusal
  whose status line is lost still fails, and the bounded case is checked on
  the server side only.

## [1.31.9] - 2026-10-05

### Fixed
- hands consumer: the watch always takes one last look at the PR comments at
  its deadline unless a review was already seen. Before, it looked only when
  the last comments read had failed, so a review posted after a good comments
  read and a failed conversation read was reported as missing (#64 item 10).
- hands consumer: once the "previous verdict stands" note is posted, the
  request ends. A transient error in the label swap after the note is tried
  again (three attempts in all), and a swap that still fails is logged. Before,
  any error there started a full review on a PR just told that no new review
  would run (#64 item 11).

## [1.31.8] - 2026-10-05

### Changed
- oh-technical-writing: the skill's description, scope sentence and README
  list name technical text persisted through write tools or saved as
  Markdown, which
  1.31.7's "Persisted text" section covers. A client that picks skills by
  their description now loads it for that text too.

### Fixed
- hands consumer tests: the review-control drain test sizes its refused body
  from `io.DEFAULT_BUFFER_SIZE` plus half the drain bound, instead of a fixed
  32 KiB. A Python with a larger default read buffer no longer makes the
  refusal cases pass trivially and the bound case fail (checked with a
  simulated 128 KiB buffer).

## [1.31.7] - 2026-10-05

### Changed
- oh-technical-writing: a short "Persisted text" section says the guide
  applies equally to text sent to write tools and to saved Markdown. That text
  is shortened by cutting, never by compressing, even under pressure or after
  compaction, and code, identifiers, paths, hashes and quoted evidence stay
  exact. Where aimem is installed, its `writing_rule` tool gives the full rule
  for persisted text. The section points to "Cut without compressing" and
  "Final pass" instead of restating them, and reads correctly without aimem
  (#49).

## [1.31.6] - 2026-10-05

### Fixed
- hands consumer: `review-control` no longer resets the connection after
  refusing a request whose body it did not read (401, 413, 415, or a 400 for a
  bad `Content-Length`). Closing with unread body bytes sends a reset, and on
  Windows a client that had not read the answer yet lost it. That made
  `test_json_endpoints_refuse_bad_bodies_before_any_discovery` fail now and
  then on Windows. The handler now ends the answer, then reads and discards the
  rest of the body, at most 64 KiB or 1 s (the server is single-threaded),
  before closing. A new test peeks at the connection after each refusal for
  unread bytes, and checks the bound (#36).

## [1.31.5] - 2026-10-04

### Fixed
- hands consumer: the watch deadline no longer misreports a review hidden by a
  forge outage (#64, items 2, 6 and 8).
  - **Missed last look:** if the last look at the comments failed, or there
    was none (a run resumed after its deadline had passed), the deadline looks
    once more. A review found then is labelled done as usual. If
    that look fails too, the request fails with "the forge could not be
    reached … to see whether the review was posted; look at the pull request
    before requesting another review", not "no review posted".
  - **One failure comment:** a request's failure report is attempted once,
    whichever path asks for it again (a second call only logs "failure already
    reported, not again"). If something raises after it, that is only logged.
    A stale report from the patch check ends the request even when it raises.
    A report that itself raises is logged as "failure report raised, may not
    be on the PR", so an operator knows to look. This line replaces 1.31.2's `failure not reported`.
  - **Log wording:** the tries at the deadline (the last look at the comments,
    the pull-request read and the label swap) log "the deadline has passed",
    not "retrying at the next poll". The 1.31.3 entry's deadline
    note describes attempts: the label removal and the note are skipped while
    the forge is still down.

## [1.31.4] - 2026-10-03

### Fixed
- verify-delivery: `SKILL.md` says the rebase-merge check is `pending` only
  while the forge is unavailable for the moment; a commit list or commit the
  forge does not find means "not a rebase merge", and the first-parent result
  stands (#62).
- hands consumer tests: the adapter tests' fake forge handles one request at a
  time, and the test resets the labels under the same lock, so a handler never
  reads the label set while the test refills it (#62).

## [1.31.3] - 2026-10-03

### Fixed
- hands consumer: a review that is on the PR is no longer failed by a forge
  outage while it is labelled done. If the pull-request read or a label write
  that completes a posted review fails transiently, the watch logs it (`label
  swap failed, retrying at the next poll`) and completes the review at the next
  poll. Before, an outage that outlasted 1.31.2's three GET attempts, or any
  failed label write, reported "could not complete" and removed
  `hands-reviewing` from a reviewed PR. Both label writes are idempotent, so
  trying again is safe. If the forge stays unreachable until the watch
  deadline, the deadline tries once more. If that fails too, it removes
  `hands-reviewing` and posts a note (never a review, and no retry advice)
  saying the review stands and `hands-reviewed` is to be added by hand. Before,
  it failed the request as "no review posted", which invited a duplicate
  review. A new
  adapter test shows that a forge write is never sent twice (first items of
  #64).

## [1.31.2] - 2026-10-03

### Fixed
- hands consumer: a brief forge or Canvas outage no longer loses a review.
  Before, one timed-out comment read while the review conversation ran failed
  the review. The failure report then hit the same outage, and the review
  thread died, leaving `hands-reviewing` on the PR with no comment, even though
  the conversation went on to post a correct review (#61).
  - **Watch:** a read that fails transiently (timeout, refused or dropped
    connection, HTTP 5xx or 429) is logged and tried again at the next poll;
    only the watch deadline ends the watch. Any other error still fails the
    review.
  - **Failure report:** a failure while reporting a failure is logged
    (`failure not reported`) and never escapes the review thread.
  - **Forge reads:** both receivers try a forge read (GET) up to three times
    on transient errors (1 s, then 2 s apart). Writes are not retried, since one
    that timed out may still have happened.

## [1.31.1] - 2026-10-03

### Fixed
- verify-delivery: a rebase-merge walk that cannot be read is tried once per
  run, not once for every reviewed head (the result was already `pending`;
  only the requests repeated). A failed rebase comparison now says the
  combined change of the rebase merge's commits is not the reviewed change.
  `SKILL.md` says the reviewed change is read again from the rebase's base,
  and that an unreadable commit listing or walk is `pending`. New tests: the
  walk read once with two reviewed heads, and an unreadable compare after the
  base is found is `pending`. Closes #57.
- hands consumer: the GitHub poller's `REVIEW_AUTHOR` documentation and the
  1.31.0 `UPDATING.md` row say to set it when the token has no user (a GitHub
  App installation token). New tests: the token owner is read once across
  requests, and the reviewer login is read only when the pull request has a
  review comment. The review guide records the Gitea 1.27 compare diff and the
  commit order of `pulls/{index}/commits` observed on gitea.com. Closes #59.

## [1.31.0] - 2026-10-03

### Added
- hands consumer: the Gitea receiver keeps the previous verdict of an
  unchanged patch, as the GitHub poller has since 1.30.0. A plain
  `review-this` on a PR whose newest review is of an earlier head with the
  same patch identity gets the "previous verdict stands" note instead of a new
  review. The identity is read from Gitea's three-dot compare with
  `?output=diff` (Gitea 1.27 or later); an older Gitea answers JSON, which has
  no identity, so there every request is still reviewed in full.

### Changed
- hands consumer: only the reviewer's own review comments can make a
  previous verdict stand. The Gitea receiver uses `BOT_NAME`; the GitHub
  poller uses the new optional `REVIEW_AUTHOR`, else the token's owner (read
  once from `GET /user`). Before, the GitHub poller took a review-looking
  comment from any author, so a forged one on an earlier head could stand in
  for a review. A site whose GitHub reviews are posted by another account
  sets `REVIEW_AUTHOR`, or every request is reviewed in full. Logins compare
  case-insensitively. Closes the remaining parts of #13.

## [1.30.4] - 2026-10-03

### Fixed
- verify-delivery: a rebase merge of several commits onto a moved base is
  confirmed through the patch identity. The forge reports the last rebased
  commit as the merge commit, so its change against its first parent covered
  that commit only and never matched the reviewed change: such a delivery was
  `not_confirmed` (a false negative, never a false pass). When that change
  does not match and the merge is a rebase merge of the pull request (its
  commits form one line of 2 to 100 commits from its head, and as many commits
  ending at the merge commit each have one parent and the same commit message,
  in order), the merged change is read from the base the rebase landed on; the
  check reports it as `base_parent_sha`, with `rebased_commits`. The commits
  are ordered by their parents, since GitHub lists them oldest first and Gitea
  newest first. On Gitea this needs the compare diff of 1.27 or later; an
  older Gitea fails with the reason. Fixtures of a two-commit rebase merge
  cover both forges.

## [1.30.3] - 2026-10-03

### Fixed
- verify-delivery: a formal pull-request review no longer counts as a review.
  Its body can be edited after the merge, and GitHub's REST API gives it no
  edit time (GraphQL's `lastEditedAt` exists, but needs a token and has no
  counterpart elsewhere), so an edit could turn it READY unseen. Only comments
  on the pull request count, the record every forge keeps with both a creation
  and an edit time; the review gates and the hands receivers already post
  reviews that way. A formal review that matches a review pattern is listed
  under `ignored` with the reason. A test on each forge covers a READY formal
  review.

## [1.30.2] - 2026-10-03

### Fixed
- verify-delivery: `--merger` and `--bot-account` compare logins
  case-insensitively, as `--review-author` already did. Logins are
  case-insensitive on GitHub and Gitea, so `--merger blackvs` used to reject a
  merge by `BlackVS`. Both sides are lowercased; a test on each forge covers
  the listed name and the forge's reported login in a different case.

## [1.30.1] - 2026-10-02

### Fixed
- verify-delivery on Gitea: a trusted review of an older head is now carried
  across a base-only update, as on GitHub. Gitea serves the compare diff with
  `compare/<a>...<b>?output=diff` from 1.27. This was observed on gitea.com
  (1.27.0+dev, 2026-10-02), where its patch identity equals that of git's own
  three-dot diff. The parameter is absent from the 1.23.8, 1.24.7, 1.25.5 and
  1.26.4 API specs. The helper reads both changes from that compare. When a
  Gitea answers JSON (before 1.27) or has no compare endpoint (before 1.22),
  the review still fails with "re-review at the final head", and the detail
  now names the Gitea version needed. Tests cover the carried review, a later
  change it does not cover, and the three ways an older Gitea answers; a new
  Gitea fixture holds the older head's diff.

## [1.30.0] - 2026-10-02

### Added
- Auto Reviews runner: a plain `review-this` on a GitHub PR whose newest
  review is of an earlier head, with the same patch identity at both heads, is
  not reviewed again. A base-only update is the typical case. The poller posts
  "patch unchanged since <old head>; previous verdict stands", naming both
  heads and both identities, labels the request done and starts no
  conversation. The PR is read again after the comparison: one that moved to
  another head or closed meanwhile fails as stale and is never completed. The
  identity is `verify-delivery`'s digest of GitHub's
  three-dot compare diff, so the runtime and the delivery check agree; a test
  keeps the two functions identical. The note is not a review, so it never
  satisfies `verify-delivery`. A request for the same head, an explicit
  `review-this:<profile>` label, a changed patch and an unreadable or binary
  diff still get a full review. Gitea's API has no diff of an older head, so
  the Gitea receiver always reviews. Runner tests cover each case; an adapter
  test runs the GitHub poller against a fake compare endpoint.

## [1.29.10] - 2026-10-02

### Changed
- Auto Reviews runner test: the read-failure case of 1.29.8 now reaches its
  restart branch. Reads fail both before the fallback and at the end of the
  run, so the primary's record survives. The test asserts that exactly that
  record is left, that the resumed run starts exactly one fallback, and that
  nothing is left to resume after it. Before, the end-of-run clear removed the
  record and the resume check passed without running. Test only; nothing to
  deploy.

## [1.29.9] - 2026-10-02

### Changed
- Auto Reviews docs: AUTO-REVIEWS states that generated API-provider agent
  profiles run on the SDK's agent defaults, including the condenser (240
  events and no token cap of its own on SDK 1.49.1; the SDK still condenses at
  the model's input limit). They take no tools or condenser
  tuning from a hand-made source profile, which keeps generated primary and
  reading profiles matching for combined mode. A duplicated word in the same
  paragraph is fixed. Nothing to deploy.

## [1.29.8] - 2026-10-02

### Fixed
- Auto Reviews runner: a run-state file that cannot be read no longer counts
  as "no record". `RunStore.clear()` turned a read error into an empty state
  and reported the previous attempt's record as removed, so after a transient
  read failure, a failed fallback save and a restart, the old record could
  resume and start a second fallback. A read error now makes `clear()` report
  failure, and the runner then does not start the fallback (as it already did
  when the record could not be written away). Content that is not JSON still
  reads as empty: writes replace the file atomically, so it stays unparseable
  and holds nothing that could resume. A fault-injection test covers the
  failed read before the fallback and the resume that follows.

## [1.29.7] - 2026-10-02

### Fixed
- Auto Reviews app 0.2.10: when a saved secondary reading profile was deleted
  or broken and the primary was then switched to an account agent, the app
  cleared and disabled the secondary but kept its warning, and the open
  warning kept Save disabled. Clearing the secondary now clears its warning
  too, so Save is enabled for the new choice. A fixture case covers it.

## [1.29.6] - 2026-10-01

### Added
- Auto Reviews: an end-to-end test of combined mode on the SDK's own stores
  (`test_canvas_integration.py`). It saves a primary, a secondary and a
  fallback through the settings API, so `prepare()` writes real agent and LLM
  profiles, then runs the runner on those files and checks that the review
  starts on the reading profile, is told to switch to the primary's LLM
  profile, is signed with the primary's model and has the switch verified.
  Like the existing integration case it skips without the SDK; both now run
  outside Canvas too, in a Python 3.12 environment with the Canvas image's
  `openhands-sdk` 1.49.1 and `openhands-agent-server` 1.27.1. The existing
  case counts profiles relative to its start, so the two run in either order.
  Nothing to deploy.

## [1.29.5] - 2026-10-01

### Fixed
- Auto Reviews: a save that needs a new generated profile while Canvas's agent
  or LLM profile store holds its limit of 50 is refused before anything is
  written, so a full agent store no longer leaves a new LLM profile behind. The
  settings API answers 409 with a message that gives the count and how many of
  those profiles Auto Reviews generated (no names), and app 0.2.9 shows the
  settings API's own error text on a failed save, falling back to the generic
  text when there is none. A selection that matches an existing profile still
  saves. The discovery helper reports the full store as `profile-limit`; any
  other failure keeps its fixed text. Unit tests cover the check, the helper's
  answer and the 409; fixture cases cover the shown text and the fallback.

## [1.29.4] - 2026-10-01

### Changed
- Auto Reviews discovery helper: `server_environment()` no longer computes
  `OPENHANDS_AGENT_SERVER_CONFIG_PATH` or its default
  `workspace/openhands_agent_server_config.json`. The SDK builds its
  configuration from `OH_*` variables only and has no config file (observed
  on agent-canvas 1.20.0, SDK 1.49.1; 1.29.3), so the helper copies only
  `OH_SECRET_KEY` and, when set, `OH_PERSISTENCE_DIR`. Two agent-server
  processes that differ only in that unused variable no longer count as
  ambiguous.

### Fixed
- Auto Reviews app 0.2.8: when Canvas's request helper throws on an error
  status (it does, with the parsed body in `response`), the connection test
  shows the server's own `message` instead of the generic "unavailable" text.
  Only the message is taken from a thrown answer, so it is never a success.
  Fixture cases cover a thrown message, a thrown body without one, and a
  thrown body that claims success.

## [1.29.3] - 2026-10-01

### Changed
- The repository review guide (`.agents/skills/custom-codereview-guide`)
  records the Auto Reviews runtime contracts observed on 2026-10-01 on
  agent-canvas 1.20.0 with aiskills 1.29.2 deployed, closing the last note of
  issue #11: two agent-server processes with one configuration and cwd `/`;
  the SDK has no config file or default config path any more (the helper's
  literal is unused but harmless); a `cipher=None` profile load returns the
  Fernet ciphertext as a truthy `SecretStr`; no stored connection lacks a
  `base_url`; the "401 with a body" race does not reproduce in 140 runs; and
  Canvas's app request helper throws an `HttpError` carrying `status` and the
  parsed body in `response` on an error status. Documentation only.

## [1.29.2] - 2026-10-01

### Changed
- Auto Reviews app 0.2.7, a refactor with no change in behavior (issue #11,
  item 11). The provider editor's state is one value, the row being edited
  or none, and `showEditor()` renders every part of the editor from it (form
  values, token rule and placeholder, button caption, Cancel, heading, hint);
  Edit, Cancel and a saved change all go through it. Each provider row is
  built by `providerRow()`, and its buttons carry an explicit action key
  (`data-action`: `list`, `test`, `edit`) that one handler dispatches on,
  instead of comparing caption text. The fixture from 1.29.1 passes
  unchanged against the new app; a new case pins the action keys.

## [1.29.1] - 2026-10-01

### Changed
- Auto Reviews: the app no longer parses provider ids (issue #11, item 10).
  The discovery helper's inventory rows now say `editable` (true for Canvas
  provider connections) and carry the connection's own `connection_id`; the
  app shows Edit by `editable`, sends the edit to `connection_id`, and finds
  a newly added connection by `connection_id` after the reload, so the id's
  namespace (`connection:`, `profile:`, `acp:`) is known only to the helper.
  The unread `configured` flag is gone, and with it the decryption of every
  connection's key on each inventory read. App 0.2.6. The fixture gives its
  fake connection an id that is not `connection:<id>` to prove the app treats
  ids as opaque; a unit test covers the inventory rows.

## [1.29.0] - 2026-10-01

### Added
- The one-liners verify what they install (issue #25). For a release (the
  latest, or `AI_SKILLS_REF=vX.Y.Z`), `boot.sh` and `boot.ps1` now download
  the release asset `aiskills-X.Y.Z.tar.gz` and the release's `SHA256SUMS`,
  and install only when the archive's SHA-256 matches its single entry there.
  A missing asset, a missing `SHA256SUMS`, a missing or ambiguous entry, or a
  mismatch stops with nothing installed and no fallback. A failed download
  says what stopped it: not found (HTTP 404), another HTTP status from the
  server, or no answer at all.
  - A private fork (`AI_SKILLS_TOKEN`) downloads the assets through the API.
  - A Gitea base (`AI_SKILLS_BASE`) uses that release's attachments.
  - Every archive's digest, verified, local or unverified, is passed to the
    installer as `AI_SKILLS_ARCHIVE_SHA256`, so it reaches the manifest's
    `archive_sha256` (1.28.0). boot.ps1 restores the caller's value of that
    variable afterwards.

### Changed
- A ref that is not a release (`main`, a branch, a commit) has no
  `SHA256SUMS` to check against. It is refused unless `AI_SKILLS_UNVERIFIED=1`
  is set, and is then installed from the source archive with an "UNVERIFIED"
  warning. The same applies to the fallback to `main` while a repository has
  no release, and to `AI_SKILLS_BASE` without `AI_SKILLS_REF` (which installs
  `main`). CI's "install this commit" steps set the opt-in.

## [1.28.0] - 2026-10-01

### Added
- The installers record what they installed (issue #24). Every run of
  `install.sh` and `install.ps1` writes `<dest>/.ai-skills.json` into each
  skills directory it installs to, with `version`, `commit`, `skills`,
  `archive_sha256` and `installed_at`. The file is replaced whole, holds
  UTF-8 without a BOM and LF line endings, and the same fields come from
  both installers. `skills` names only what this run installed there.
  `commit` is the source checkout's HEAD, or `AI_SKILLS_COMMIT` outside a
  checkout. `archive_sha256` comes from `AI_SKILLS_ARCHIVE_SHA256`. A field
  that is unknown or malformed is `null`. The README documents the format
  and that a missing manifest means "version unknown". The client check
  (`.github/check-clients.py`) now fails if a client lists the manifest as a
  skill.

## [1.27.7] - 2026-10-01

### Fixed
- Tests only, no change to what ships.
  - `test_acp_discovery_child_never_receives_the_cipher_key` failed about
    once in 40 runs. Its stand-in ACP agent exited without reading, so the
    discovery helper's first write could meet a closed pipe and raise
    `ConnectionResetError` instead of the expected `ValueError`. The stand-in
    now reads the request before exiting (300 of 300 runs pass; before, 7 of
    300 failed).
  - The Auto Reviews fixture's provider edit now submits the URL without the
    trailing slash that the fake inventory stores, so the 1.27.6 check
    "List models after an edit reuses its test result" covers the URL drift
    it names. Follow-up from the external review of 1.27.6.

## [1.27.6] - 2026-10-01

### Fixed
- Auto Reviews app 0.2.5: the model cache is keyed on the provider id
  (issue #11, item 9). It was keyed on the id and URL. After adding or editing
  a provider, the app stored the test's model list under the URL as typed, then
  dropped it on the next load because Canvas returned the URL in another form
  (a trailing slash): List models fetched again. A fixture case has the fake
  inventory return the URL with a trailing slash, for the add and the edit.
  A URL changed in Canvas outside the app shows its models after Reload.

## [1.27.5] - 2026-10-01

### Fixed
- `AUTO-REVIEWS.md`: the paragraph on "unavailable" messages (added in 1.27.4)
  said the provider was not asked. The discovery helper may reach the provider
  before failing, for example when the provider answers without a model list, and the settings
  answer also covers a settings file that cannot be read or saved. It now says
  so, and to check the logged reason before changing a provider's URL or
  credentials. Documentation only.

## [1.27.4] - 2026-10-01

### Fixed
- Auto Reviews settings API: a failure of the discovery helper itself (exit
  status, timeout, output that is not JSON, an error it reports, `docker`
  missing) is no longer only "unavailable" with no trace (issue #11, item 8).
  The user text stays the same; `review-control` now logs a line with a fixed,
  non-secret reason on stderr, never the helper's output. Helper output that
  is not JSON was answered as an invalid request (400 "Invalid connection
  test" or "Invalid settings"); it is now the same "unavailable" answer as
  any other helper failure (200 for the connection test, 503 for settings
  and discovery). `AUTO-REVIEWS.md` says where to find the reason.

## [1.27.3] - 2026-10-01

### Fixed
- Auto Reviews connection test: one answer shape (issue #11, item 7). The
  test-provider endpoint answered a failed test as `{ok: false, message}` but
  its refusals (400, 401, 404, 413, 415) as `{error}`, while the app reads only
  `message`. Every answer of that endpoint is now `{ok, message}` (or
  `{ok: true, models}`), with the status codes unchanged; the settings API
  keeps `{error}`. App 0.2.4 makes the shape question moot on its side:
  whether Canvas's request helper resolves or throws on an error status,
  only `ok: true` with a model list counts as success, and only a text
  `message` is shown, never `undefined` or an object. Tests cover each
  endpoint's shape at every refusal and both helper behaviours.

## [1.27.2] - 2026-10-01

### Fixed
- Auto Reviews app 0.2.3: a provider token of spaces only is refused in the
  form before anything is sent (issue #11, item 6). It passed the field's
  `required` check and was then trimmed away, so adding a provider sent a
  connection test without a token (refused by the server), and editing one
  quietly kept the saved token. The form now says what to do: enter a token
  when adding; clear the field to keep the current token when editing. The
  message clears as soon as the token is changed, the edit is cancelled or
  another edit starts. A fixture case covers both modes.

## [1.27.1] - 2026-10-01

### Added
- Auto Reviews browser fixture (`tests/test_extension.html`): four
  assertions that used to stay green on a regression now fail on it
  (issue #11, item 5). The fixture checks that a provider edit sends its
  PATCH to the edited connection's path and then leaves edit mode (a failed
  edit stays in it), that a new provider is tested with its URL and token
  only, and that Test connection refreshes the model list: List models right
  after it makes no request and shows the refreshed list. No change to the
  app.

## [1.27.0] - 2026-10-01

### Changed
- The set is named `aiskills` everywhere, like its repository; `ai-skills`
  remained in the docs, the gates block, release titles and tag messages,
  user agents and temporary-file prefixes. The `AI_SKILLS_*` environment
  variables of the one-line installers keep their names.
- The review-gates block the installers write is now marked
  `<!-- aiskills:review-gates start ... -->` / `<!-- aiskills:review-gates end -->`.
  Both installers also recognize the old `ai-skills:` markers and replace a
  block written by an earlier release, so an upgrade leaves one block, never
  two; text outside the block is kept. Anything that searched an instruction
  file for the old marker should search for the new one.

## [1.26.7] - 2026-10-01

### Changed
- Auto Reviews backend: the connection-test request shapes are listed once
  (`PROBE_SHAPES` and `probe_shape()` in the discovery helper), and the
  settings API checks a request against that same list instead of its own
  copy. The JSON body checks that saving settings and testing a connection
  both made (415 for another content type, 413 for an empty, oversized or
  chunked body) are one method, `json_body()`. Nothing a user sees changes;
  a connection test with an empty provider id is now refused on its shape
  before the helper reads the provider list, with the same message as before
  (issue #11, item 4).

### Added
- Tests for the backend paths that had none: the connection-test endpoint's
  415, 413 and 400 answers (and that none reaches discovery), its "unavailable"
  answer when discovery fails or times out, the same body checks on saving
  settings, the helper refusing every other request shape, its timeout and
  catch-all messages, and that a saved connection is opened with the agent
  server's cipher.

## [1.26.6] - 2026-10-01

### Changed
- Auto Reviews discovery helper: the entry point is factored into
  `main(request, proc_root)` with no change in behavior, so a test can
  cover the line that puts the agent server's environment (its cipher key)
  in place before an action runs. The new test uses a fake `/proc` with the
  agent server and a decoy process holding another key: the action sees the
  server's key, and an empty `/proc` fails closed before any action runs
  (issue #11, item 3). Hands sites deploy `canvas_discovery.py` (see
  `UPDATING.md`).

## [1.26.5] - 2026-10-01

### Security
- Auto Reviews discovery helper: the account agent (`claude-agent-acp`,
  `codex-acp`) it starts to list a provider's models no longer inherits
  `OH_SECRET_KEY`. The helper copies the agent server's cipher key into its
  own environment to read the stores, and every child process inherited it;
  the agent is now started with that environment minus the key (issue #11,
  item 2). Reproduced with a stand-in binary before the fix. Hands sites
  deploy `canvas_discovery.py` (see `UPDATING.md`).

## [1.26.4] - 2026-09-30

### Fixed
- Auto Reviews app 0.2.2 (issue #12): saving a provider edit reloaded the
  page from the saved settings and discarded reviewer choices that had not
  been saved yet (a changed primary or fallback model disappeared, and Save
  and Revert both lost it). The pending choices now survive the reload,
  still marked unsaved, and the edit says so; Revert still restores the
  saved selection. A browser-fixture case in `tests/test_extension.html`
  covers it. Hands sites re-install the app (see `UPDATING.md`).

### Changed
- `.gitignore` also ignores `.mcp.json`, the checkout-local MCP server
  wiring, next to `.aimem.json`; nothing installed changes.

## [1.26.3] - 2026-09-30

### Fixed
- Review runner, restart recovery (issue #10, item 10): `recovered_head()`
  reads the pull request again after matching the review comment and
  requires it to be open at the same head, so a PR that moved while the
  comments were read no longer completes a restarted run with a review of
  the old head.
- Review runner, fallback after a failed state write (issue #10, item 15):
  `RunStore.clear` and `save` report whether the state is on disk, and the
  single quota/rate-limit fallback starts only after the previous attempt's
  record is gone. When it cannot be removed, the run fails with that reason
  instead of starting the fallback, so a restart can resume the first attempt
  and start the one fallback, never a second. Hands sites deploy
  `review_runner.py` (see `UPDATING.md`).

### Tests
- The installer contract test (bash and PowerShell) now proves the managed
  review-gates block is replaced on a re-run: the re-run must succeed, stale
  text seeded inside the block is gone, the block carries the shipped
  `agents/review-gates.md`, and text outside the markers survives
  (issue #9). Test-only; nothing installed changes.

## [1.26.2] - 2026-09-30

### Security
- Auto Reviews: testing an edited provider connection no longer sends its
  saved token to a caller-typed base URL. The saved token is reused only
  when the typed URL has the saved endpoint's origin (scheme, host, port;
  OpenAI's default endpoint when the connection has none). Another host, a
  switch to http or another port needs the token entered again, and the
  check says so. Since the app saves an edit only after this check passes,
  the saved token no longer follows a host change either. Hands sites deploy
  `canvas_discovery.py` (see `UPDATING.md`). Closes item 1 of issue #11.

## [1.26.1] - 2026-09-30

### Fixed
- `verify-delivery`'s patch identity is stricter (follow-ups from 1.26.0):
  - context lines now count, in order, as in `git patch-id --stable`. The
    same added line at another position in a file no longer matches, and a
    base update that changed the lines next to a hunk falls back to "not
    matched" (re-review), the conservative outcome. Index lines, hunk-header
    line numbers and line endings are still normalised away;
  - the diff's bytes are hashed as they are, never decoded, so two diffs
    that differ only in a byte that is not valid UTF-8 no longer collide;
  - every response is read with a bound: 8 MiB for a diff, 32 MiB for JSON
    (larger is pending) and 64 KiB of an HTTP error body, which was read in
    full before.
  Exit codes, the evidence format and GET-only behaviour are unchanged.

## [1.26.0] - 2026-09-30

### Changed
- A base-only update keeps reviews valid when the patch is unchanged. With
  several agents working on one repository, every merge puts the other open
  PRs behind their base, and updating a branch from its base produced a new
  head that forced a full external re-review and a WIP round-trip for a
  byte-identical change. The review gates (`agents/review-gates.md`, the
  block the installers write into agent instructions), the external review
  labels reference of `oh-code-review`, `AGENTS.md` and the aimem handbook
  now define the **patch identity** (`git diff $(git merge-base <base>
  <head>) <head> | git patch-id --stable`): when a base-only update leaves it
  unchanged, both reviews stay valid for the new head. The author posts a
  delta note naming both heads, both identities and the command, does not
  re-add `review-this`, keeps `hands-reviewed`, and the PR stays ready. Any
  change to the patch itself makes both reviews stale as before, and CI must
  still be green on the new head.

### Added
- `verify-delivery` accepts merged content by either rule, and reports which
  one matched (`rule` in the `tree_equality` check): `tree_equality` (the
  merge commit's tree equals the reviewed head's) or `patch_identity` (the
  merge commit's change against its first parent has the same patch identity
  as the reviewed head's change against its merge base). The diffs come from
  GitHub's compare API (diff media type) and Gitea's `.diff` endpoints; the
  identity is a documented canonical digest, the same on both forges. A diff
  that cannot be read or is over 8 MiB leaves the check pending, never
  passed. Exit codes, evidence and GET-only behaviour are unchanged.
- `verify-delivery` carries a review across a base-only update: with no
  review of the final head, the latest trusted review of an older head
  counts, and the merged change must then have that head's patch identity
  (read with GitHub's compare API). A later content change is therefore
  never covered. Gitea's API cannot diff an older head, so there such a
  review fails with "re-review at the final head". `reviewed_head` lists
  `reviewed_heads`, and each review says `at_final_head`.
- `verify-delivery` ignores a review comment whose `(?P<sha>...)` capture is
  not 7 to 40 hex digits (a custom `--review` pattern could otherwise match
  every head, and the value now goes into a compare request).

## [1.25.0] - 2026-09-29

### Added
- `verify-delivery` checks who posted a review, not only its text: on a
  public repository anyone can comment, so a comment in the review format
  naming the final head could stand in for a real review. The author is
  checked before the head and the verdict, so an untrusted comment never
  counts and never displaces a trusted one. `--review-author NAME=LOGIN`
  (repeatable) sets the accounts that may give review `NAME`; without it,
  GitHub accepts authors whose `author_association` is `OWNER`, `MEMBER` or
  `COLLABORATOR`, and on Gitea, which reports no association, the review
  cannot be satisfied (`not_confirmed`). `--trust-any-author` turns the check
  off and is reported as `"author_check": "disabled"`. Each comment ignored
  for its author is listed with the reason and the login. Exit codes,
  evidence format and GET-only behaviour are unchanged. **Gitea callers must
  now pass `--review-author` for each review** (or `--trust-any-author`).

### Changed
- The review-gates block (`agents/review-gates.md`) now states the pull
  request lifecycle: open as a draft with a `WIP: ` title prefix, mark ready
  and drop the prefix in the same step only when both pre-merge gates are
  green at the current head, go back to draft if fixes are needed after
  that, and never merge as an agent. The repository's `AGENTS.md` says the
  same for its own PRs.

## [1.24.0] - 2026-09-28

### Added
- New skill `verify-delivery` (written here, PolyForm Noncommercial 1.0.0):
  confirms from the forge, read-only, that a pull request was delivered. The
  required reviews are `READY_FOR_HUMAN_MERGE` at exactly the final head
  (defaults: the local `oh-code-review` pre-merge review and an external
  reviewer's `reviewed at head <sha>` comment; patterns and count
  configurable), the PR was merged by a person (bots and apps refused unless
  allowed; optional merger allowlist), the merge commit's tree equals the
  reviewed head's tree, and every check run (GitHub) or commit status (Gitea)
  on the merge commit succeeded; known-flaky failures are reported apart and
  still block. Its stdlib-only helper `verify_delivery.py` prints one JSON
  document with the verdict, per-check details and, only when confirmed, the
  evidence (`reviewed_head`, `human_merge`, `post_merge_ci`; at most 16
  entries of at most 512 bytes), and exits 0 confirmed, 3 not confirmed, 4
  pending or retryable, 2 usage error. The token comes from a file named by an
  environment variable and never appears in the output; redirects and
  next-page links to another host are never followed, and stop the run
  rather than yield a verdict from a partial listing. Tested offline against
  recorded GitHub and Gitea responses (`tests/test_verify_delivery.py`).

## [1.23.1] - 2026-09-27

### Fixed
- `.github/check-clients.py` URL-encodes the directory it passes to OpenCode
  v2's API; a `--workdir` whose path held a space or `&` stopped the run with
  `InvalidURL` before its summary. Covered by `tests/test_check_clients.py`.

### Changed
- The repository's reviewer guide says the 7-day rule for new dependency
  versions applies to what ships to users, not to the agent clients the client
  checks pin or take at `@latest`.

## [1.23.0] - 2026-09-27

### Added
- `.github/check-clients.py` and the Clients workflow: Claude Code, Codex,
  OpenCode 1.x and v2 and Gemini CLI are installed from npm and each lists
  what it discovered without a model call (Claude Code's init event, `codex
  debug prompt-input`, `opencode debug skill`/`debug config`, OpenCode v2's
  `/api/skill` and `/api/command`, `gemini skills list` and Gemini's memory
  discovery), after a user-level install, a Claude Code only install, a
  user-level install with `XDG_CONFIG_HOME` set, and a project install. Pull requests that change what gets installed run it with
  pinned client versions; a weekly run checks the latest release against each
  client's latest version.
- `--agents-md` reaches Gemini CLI: a project install gives `<repo>/GEMINI.md`
  an `@AGENTS.md` import (created with just the import if absent, as for
  `CLAUDE.md`), and a user install writes the block into `~/.gemini/GEMINI.md`
  when `~/.gemini` exists.

### Changed
- `--user --agents-md` writes the block into `~/.codex/AGENTS.md` whenever
  `~/.codex` exists, creating the file; it used to require the file to exist
  already, which a fresh Codex setup does not have, so Codex never saw the
  gates.
- The installers put OpenCode's user-level files (skills with `-t opencode`,
  prompts as commands, the gates block) in `$XDG_CONFIG_HOME/opencode` when
  `XDG_CONFIG_HOME` is set, which is where OpenCode 1.x and v2 read them; they
  always used `~/.config/opencode`, which OpenCode then ignored. Found by the
  first CI run of the client checks (runners set `XDG_CONFIG_HOME`).
- README: a per-client table with the versions checked; OpenCode v2's own
  install (`@opencode/cli`), its separate skill and command catalogs, and the
  note that 1.x and v2 cannot share a home directory.

## [1.22.1] - 2026-09-27

### Added
- The Release workflow runs from the Actions tab (or through the API) with a
  version: it checks `VERSION` and the `CHANGELOG.md` section on `main`, tags
  the tip of `main` and publishes, so a release needs no tag push from a
  workstation. The version must be a single `MAJOR.MINOR.PATCH` value (a
  multi-line input is refused before anything is written to the job's
  environment). Given an existing tag it publishes that tag, for a run that
  failed or was cancelled. The steps live in `.github/release.sh`, tested
  against scratch repositories by `tests/test_release.py`.

### Fixed
- Two overlapping release runs could mark the lower version latest: the run
  for the lower tag decided from the tags it had fetched when it started.
  Releases now run one at a time across all tags, and the latest decision
  re-reads the tags from the repository just before publishing.

## [1.22.0] - 2026-09-27

### Changed
- The one-line installers install the latest GitHub release by default instead
  of the tip of `main`, and fall back to `main` while the repository has no
  release. `AI_SKILLS_REF=<branch|tag|commit>` still picks any ref
  (`AI_SKILLS_REF=main` for unreleased work); with `AI_SKILLS_BASE` the default
  stays `main`. Only a clear "no release" answer (the redirect to `/releases`,
  or 404 from the API with `AI_SKILLS_TOKEN`) falls back to `main`; a failed or
  unexpected lookup stops the install, so a lookup error never installs
  unreleased work.
- `install.sh` trims trailing blank lines of the agent-instructions file with
  awk instead of GNU `sed -i`, which BSD sed on macOS reads differently.
- `install.sh` runs under macOS's bash 3.2: an empty tool or skill list no
  longer stops it with `unbound variable` before the intended message (bash
  before 4.4 treats an empty array as unset under `set -u`).
- The canonical repository is now `github.com/BlackVS/aiskills`, published as
  a fresh snapshot of 1.21.0. `boot.sh` and `boot.ps1` download the GitHub
  archive of `AI_SKILLS_REF` from `BlackVS/aiskills`; with
  `AI_SKILLS_TOKEN` they use the GitHub API tarball (a private fork), and
  `AI_SKILLS_BASE=<url>` keeps the Gitea archive download for a mirror.
- `consumers/openhands-review-hook/sites/` holds neutral examples
  (`site-a-gitea.json`, `site-a-github.json`, `site-b-gitea.json`); a
  deployment renders from its own site file kept in its private configuration.
- Receivers: `review_hook.py` requires `GITEA_API`, `GITEA_TOKEN_FILE` and
  `REVIEW_ORG`, and `github_review_poller.py` requires `GITHUB_TOKEN_FILE`;
  they no longer default to one site's values. A site that relied on those
  defaults sets them in `review.env` before deploying these modules; a
  missing one stops the service at start.

### Added
- GitHub CI (`.github/workflows/ci.yml`): the repository checks on Linux,
  Windows and macOS, plus the one-liners run against GitHub on all three (the
  release lookup, then the commit under test). Release workflow
  (`.github/workflows/release.yml`): a `v*` tag on a commit of `main` whose
  `VERSION` and `CHANGELOG.md` section match publishes a GitHub release with
  the changelog section as its body and `.tar.gz`/`.zip` archives with
  `SHA256SUMS`; only the highest version is marked latest, so a patch for an
  older line never becomes what the one-liners install. Importable rulesets in `.github/rulesets/` (main PR-only with
  required checks; release tags immutable), a PR template, Dependabot for the
  pinned actions, and `SECURITY.md`.
- `AGENTS.md` (repository conventions for coding agents), `NOTICE.md`,
  `LICENSE` (PolyForm Noncommercial 1.0.0) and `LICENSES/MIT-OpenHands.txt`
  (the upstream notice for the `oh-*` skills).

## [1.21.0] - 2026-09-24

### Added
- Combined mode, post-hoc switch check (issue #7 item 2): when a default-request
  review completes, the runner reads which LLM profile the conversation ended
  on (`agent.llm.usage_id`). A review written entirely on the reading profile
  is still labelled done, since it exists, but the PR gets a `note` comment
  naming the profile it was written on and saying that the signature names
  the primary model; the journal says `switch verified` or `review written
  off the primary`. The check is best-effort: a Canvas read or a note that
  fails is logged (`switch check incomplete`) and never changes the outcome.
  Single-profile reviews are not checked.
- Combined mode, the pair must match (issue #7 item 3): the conversation runs
  on the secondary's agent, so a primary whose agent settings differ beyond
  its LLM profile and the switch tool (tools, condenser, sub-agents, ...)
  would be silently ignored. Saving such a pair is refused with the differing
  fields named (the control server returns that message to the app), a saved
  pair that drifted is reported as a secondary problem (the default request
  fails with that reason), and the attempt log line
  shows `agent-settings=<reading profile>`. Pairs generated by the app always
  match.

### Fixed
- The 1.18.1 reading-profile check keyed on the wrong value: before any
  switch a conversation's `agent.llm.usage_id` is `default`, not the reading
  profile's name (observed on the reference site on 2026-09-24 with a
  conversation told not to switch), so the single-profile fallback after a
  limit on the reading profile never triggered. Both checks now ask whether
  the conversation has switched to the primary's LLM profile.

## [1.20.1] - 2026-09-24

### Fixed
- Receivers (issue #7 item 11): the forge request helpers of `review_hook.py`
  and `github_review_poller.py` follow `Link: rel="next"` pages, so the
  runner's watch and the restart recovery see every comment of a PR. GitHub
  pages issue comments at 30 by default (observed on a public issue on
  2026-09-24); a review posted beyond the first page timed out after the
  watch window. Gitea's per-issue comments endpoint returns every comment
  (1.26.4, no paging parameters), so nothing changes there. Adapter tests
  serve the review on page two only.

## [1.20.0] - 2026-09-24

### Added
- OpenCode v2 support in both installers. v2 reads instructions from
  `AGENTS.md` only (the global `~/.config/opencode/AGENTS.md`, then every
  `AGENTS.md` from the working directory up to home) and no longer falls back
  to `~/.claude/CLAUDE.md`, so `--user --agents-md` now writes the gates block
  into `~/.config/opencode/AGENTS.md` whenever `~/.config/opencode` exists,
  creating the file (before: only when the file already existed). Prompts
  install as OpenCode commands: the `opencode` tool copies them to
  `.opencode/commands/` or `~/.config/opencode/commands/` instead of a
  `prompts/` directory OpenCode never read, and a user-level `-p` run does the
  same when `~/.config/opencode` exists, like the Codex extras. Skill discovery
  is unchanged in v2 (`.opencode/skills`, `.claude/skills`, `.agents/skills`
  and their user-level twins). README: v2 rules (IDs, slash catalog,
  precedence, commands, instructions) with the documentation checked on
  2026-09-24. Installer tests for both cases.

## [1.19.0] - 2026-09-24

### Added
- `runtime/sdk_patch_files.py` (issue #7 item 13): the tool that applies the two
  tool-message patches (`toolname`, `threading`) to extracted copies of the
  SDK's `message.py` and `llm.py` now lives in the repository, site-neutral,
  with a `--check` mode that reports without writing. `test_sdk_patch.py`
  carries the unpatched excerpts of agent-canvas 1.20.0 (SDK 1.49.1) around both
  targets and checks patching, idempotence, the unrecognized-shape failure and
  the threading helper's ordering. Sites regenerate their mounts from the
  checkout instead of a local copy.

## [1.18.1] - 2026-09-24

### Fixed
- Runner: the quota fallback and the config-error reason read the conversation's
  error events through a server-side `kind=ConversationErrorEvent` filter that
  agent-canvas 1.20.0 answers with an empty page (`kind__eq=` is ignored too;
  observed on the reference site on 2026-09-24), so since that image every
  error-state review failed with the generic reason and no fallback. The runner
  now reads the newest 100 events unfiltered and picks the error events itself,
  by timestamp (the server's newest-first order is not strict).
- Runner, combined mode (issue #7 item 1): when the quota or rate limit hits the
  reading profile before the switch, the fallback runs single-profile on its own
  profile and the fallback note names the reading model; the conversation's
  `agent.llm.usage_id` (`profile:<name>`, observed on agent-canvas 1.20.0) tells
  the runner whether the switch had happened. A conversation that had switched,
  or a server without the field, keeps the previous behaviour.
- Runner (issue #7 item 14): the previous attempt's run record is removed before
  the next conversation is created, so a failed save of the fallback's record
  can no longer make a restart resume the first conversation and start a second
  fallback. Fault-injection test.
- Installers: the closing "Prompts" line names the directories the prompts were
  copied to; the source path only appears when nothing was copied. Through the
  one-line installers the source is a temporary download that is gone by then.
- Repository review guide (`.agents/skills/custom-codereview-guide/SKILL.md`)
  recording the runtime contracts observed on the reference site, so reviews do
  not re-derive them.

## [1.18.0] - 2026-09-24

### Added
- Receivers resume in-progress reviews across a service restart (issue #7,
  item 12). The runner records each run to `REVIEW_RUNS_DIR/review-runs-<forge>.json`
  once its Canvas conversation exists (repository, PR, head, choices, attempt,
  conversation id, start time, absolute deadline) and removes the record when
  the run ends either way; on start, `review-hook` and `github-review-poller` re-attach a
  watcher to every recorded run before the stale-label recovery, which skips
  those PRs. A resumed run keeps its head, comment window and deadline, and
  the single quota fallback still applies after a restart. Tests: runner unit
  cases and one restart case per receiver (the service is killed mid-review
  and started again against the fake forge). Restarting a receiver mid-run
  no longer loses the review; the idle rule now covers only the Canvas
  container itself.

## [1.17.0] - 2026-09-24

### Added
- One-line installers, no checkout needed: `boot.sh` (Linux, macOS; `curl | bash`)
  and `boot.ps1` (Windows; `irm | iex`). They fetch the archive of one ref
  (`AI_SKILLS_REF`, default `main`) from the Gitea into a temporary directory,
  run the real installer with the flags given (default `--user -s all -p -a`)
  and clean up; `AI_SKILLS_ARCHIVE` installs from a local archive, which the
  new `tests/test_boot.py` uses to exercise both scripts offline.

## [1.16.1] - 2026-09-24

### Fixed
- `install.ps1`: an explicit empty array (`-Tool @()`) is refused like `''` and
  `','`; the guard keys on whether `-Tool` was supplied, so only an omitted
  parameter gets the default set. Native PowerShell test case added.

## [1.16.0] - 2026-09-24

### Changed
- Installer (`install.sh`, `install.ps1`): the default tool set is now
  `claude,codex`, so a plain install reaches both Claude Code
  (`.claude/skills`) and Codex (`.agents/skills`), which read different
  directories. `codex` is a first-class tool name; `agents` remains as the
  older name for the same directory, and giving both copies once. Tool
  lists accept comma-separated values in both installers; re-runs report
  `replaced` versus `installed` per skill. Observed on a Linux workstation:
  the previous default installed only for Claude Code, Codex listed nothing,
  and the process tooling still reported the skill installed (follow-up
  recorded separately, ai-skills issue #20).

### Fixed
- `architecture-review`: the `description` contained an unquoted `: `, which
  is not strict YAML; Codex silently dropped the skill while Claude Code loaded
  it. Quoted. Verified: Codex 0.156 on Windows now lists all eight skills.

### Added
- `tests/test_install.py`: both installers on scratch repo and home (default
  set, `codex`/`agents` aliasing, re-run replaces and leaves others, user
  level, unknown tool refused). `tests/test_skill_frontmatter.py`: strict
  YAML, name and description limits for every shipped skill. README gains the
  platform table (Linux and Windows exercised, macOS expected) and the Codex
  discovery order with a verification command.

## [1.15.1] - 2026-09-22

### Added
- aimem process set: a bounded "Team work" section in the handbook (joined
  workers wait for addressed offers and never pull from the backlog, offers
  record the least-costly-suitable choice with rationale, evidence-backed
  asynchronous question resolution with sources and freshness, human
  escalation contents, expiry release through the hub's sequence, results
  reviewed at their candidate head) and one team-scoped item in each of the
  READY and DONE checklists, recorded as not applicable for unmanaged tasks.

## [1.15.0] - 2026-09-21

### Added
- An aimem process set with a bounded handbook, five-item READY/DONE checklists,
  task and investigation templates, and immutable-commit selection guidance.
  Review, token, decomposition and release rules follow current aimem policy.

## [1.14.10] - 2026-09-21

### Changed
- UPDATING: the Canvas image upgrade procedure (patch regeneration, throwaway
  rehearsal on a state copy with the list of checks, then the switch), as
  rehearsed and applied for agent-canvas 1.17.0 to 1.20.0 on one site's host.

## [1.14.9] - 2026-09-21

### Fixed
- Auto Reviews discovery helper: compatible with SDK 1.49 (agent-canvas 1.19
  and later). The agent server's persistence package no longer exports the
  profile and connection store accessors; the helper now falls back to
  constructing the stores itself under the server's persistence directory
  (SDK 1.49 builds the two profile stores there by default but not the
  provider-connection store, so every store gets its directory explicitly).
  SDK 1.46 keeps the old path. Rehearsed on a throwaway 1.20.0 container over
  a copy of the live state: profiles, connections, discovery, app endpoints,
  a tool call on the Astra profile (litellm 1.101 now keeps the plain effort
  and the extra-body copy agrees) and the integration test all pass.

## [1.14.8] - 2026-09-21

### Fixed
- Auto Reviews receivers: restart recovery no longer fails a run whose review
  comment was already posted for the current head; it swaps the labels and
  logs a recovered completion. Seen on 2026-09-21: a restart fourteen seconds
  after a posted review produced a misleading "could not run" note and
  dropped the labels on a GitHub PR. Runs still in progress are failed as
  before. The check reads only comments within one watch window.

## [1.14.7] - 2026-09-21

### Fixed
- Auto Reviews runner: a review whose model or endpoint rejects the request as
  configured (the platform's `LLMBadRequestError` / config classification,
  e.g. an effort the model does not accept) fails with that reason and points
  to the profile, instead of "entered error state". The endpoint's own error
  text stays out of the PR comment. Effort support is model-specific: on the
  site A endpoint `none` works for one model and not another, `minimal` for
  neither, so this is reported at review time rather than guessed at save time.

## [1.14.6] - 2026-09-21

### Fixed
- Auto Reviews runner: a review conversation that finishes without posting its
  comment fails the request at once, naming the conversation, instead of
  holding `hands-reviewing` for the whole 45-minute watch (seen on 2026-09-20
  when a posting command hung on an interactive prompt). One fresh look at the
  comments precedes the failure, so an agent that posts and then finishes is
  never mistaken for a miss.

## [1.14.5] - 2026-09-21

### Fixed
- Auto Reviews runtime: generated LLM profiles on a custom endpoint carry the
  reasoning effort in litellm's extra body as well. The 1.14.4 runtime check
  found that litellm's proxy provider drops the plain `reasoning_effort` field
  (it does not know the model as a reasoning model and `drop_params` is on),
  and site A's upstream refuses every tool call that arrives without an
  effort (gpt-6-astra: 400 on the first step; a plain message without tools
  passes). A variant saved without the body is not reused; re-save once.
- Consumer README: the example of the canonical reasoning-profiles wording now
  names the current site B pair (`astra-high` → `astra`), matching the site
  file and the drift guard since 1.14.2.

## [1.14.4] - 2026-09-21

### Fixed
- Auto Reviews runtime: generated LLM profiles address a custom endpoint (any
  connection or source profile with a base URL) as `litellm_proxy/<model>`;
  `openai/` stays for OpenAI itself. Reading is symmetric for both prefixes.
  A variant saved earlier under the other prefix is never reused or rewritten:
  the next save builds a suffixed fresh one (UPDATING has the one-time step).
  Closes the 1.14.3 To do. The runtime check (a full review through a proxied
  endpoint with a GPT-6 Astra pairing) runs after deploy and is recorded on
  the PR.

## [1.14.3] - 2026-09-21

### Fixed
- Docs (consumer README, UPDATING): saved LLM profiles behind a LiteLLM proxy
  must use the `litellm_proxy/` model prefix. With `openai/`, litellm's
  chat→Responses bridge reroutes tool+reasoning requests for cost-map-known
  models to `/responses`; site B lost every `gpt-6-astra` review to a 404
  until the two profiles were re-pointed. No code change; the site B
  file names the profiles, not the model strings.

## [1.14.2] - 2026-09-21

### Changed
- Site B: reasoning profiles `astra-high` → `astra` (GPT-6 Astra) replace
  `56sol-high` → `56sol` as the default reviewer pair; drift guard updated.

## [1.14.1] - 2026-09-20

### Changed
- Review gates (`agents/review-gates.md`, the managed block installed into the
  agent's global instructions): the pre-merge local review is **high** (one
  pass plus verification, no fan-out) with the external reviewer carrying the
  weight where deployed; re-reviews after fixes are high on the delta; `max`
  and `ultra` run only when the person asks, never by a gate. Measured on one
  day of work: a fan-out costs on the order of a million tokens per pass, the
  external reviewer found the blockers that mattered, and the fan-out's own
  catch (test adequacy) is within reach of a single pass. Also documented:
  never push to a PR while the external reviewer holds `hands-reviewing`.
  Re-run `install.sh -a` to refresh the block.

## [1.14.0] - 2026-09-20

### Changed
- Auto Reviews: profiles the app generates are named
  `review-<model>[-<effort>][-reading]` (`review-gpt-5-6-sol-max`,
  `review-gpt-5-6-sol-low-reading`) instead of `auto-review-<hash>`, so the
  Canvas conversation list, the service log and the settings file read
  plainly. The model id is slugged to the profile-name alphabet, a numeric
  suffix resolves a clash with any existing agent or LLM profile (never
  overwritten), and matching stays content-first, so profiles generated
  before this release keep their names and remain in use.
- Auto Reviews: a variant the app generated from an inline-key profile is
  attributed to that source profile (matched by endpoint and key) instead of
  to itself, so the provider list no longer offers generated variants as
  sources and re-saving the same selection reuses the variant instead of
  failing on a name clash or creating a duplicate.

### Fixed
- Auto Reviews: deleting a profile in Canvas that the review settings still
  name no longer breaks the app ("Could not load settings"). Reading the
  settings tolerates missing profiles, the control service reports per-role
  `problems`, the app (0.2.1) shows the role with a warning naming what is
  missing and waits for a replacement, an agent profile whose LLM profile is
  gone is listed with that fact, and a default-label review requested
  meanwhile fails with the reason for a broken primary or secondary (a broken
  fallback is skipped); the receivers no longer resolve the primary before the
  runner, so an unreadable file is reported on the PR too. An unreadable settings file likewise loads the tab with nothing
  selected and a warning; only an explicit Save replaces it. Nothing is
  deleted or rewritten by the runtime.

## [1.13.2] - 2026-09-20

### Fixed
- Auto Reviews runtime: the three service units set `PYTHONUNBUFFERED=1`, so
  `review trigger`/`review attempt`/`review done` lines reach the journal when
  they happen. Under systemd the receivers' stdout was block-buffered and a
  run's lines surfaced only when the next trigger flushed them, which made a
  running review look idle in `journalctl`.

## [1.13.1] - 2026-09-20

### Fixed
- Review prompt template: a "working notes" instruction (site-neutral, step 3).
  With condensation active the reviewer lost file contents at every summary and
  re-read the same files until the SDK's 500-iteration cap (site B, two
  runs on one PR: 855 tool calls, 62 summaries, one file read 58 times).
  The notes file survives summaries; the agent resumes from it instead of
  re-reading, reads in bounded ranges, and does not repeat a profile switch.

## [1.13.0] - 2026-09-20

### Added
- Auto Reviews (app 0.2.0, runtime): **reasoning effort per reviewer profile**
  and an optional **secondary reading profile** that turns on combined mode.
  Effort: API providers get it on the generated LLM profile
  (`reasoning_effort`: `none`/`low`/`medium`/`high`/`xhigh`/`max`, default
  `high`); the Codex account agent gets it in the ACP model id
  (`model/effort`, `low`–`xhigh`, the set the SDK maps to the
  `reasoning_effort` config option); the Claude account adapter takes none.
  Combined mode: when a secondary is set, the default-request review starts
  on the secondary's profile and the prompt carries the `REASONING_PROFILES`
  contract (`runtime/reasoning_profiles.py`, the same wording site B renders
  statically) naming the two generated LLM profiles, so the agent reads on
  the fast profile and switches to the primary — which signs the review —
  before forming the frozen scope. Requires API providers for both (only
  OpenHands-kind agents have `switch_llm`); explicit labels never use it; a
  quota fallback keeps the reading profile only for an API fallback.
- `canvas_discovery`: inventory rows carry `efforts` and `switchable`;
  `selections()` reports `effort` and `switch`; `prepare(selection, switch)`
  validates the effort per provider kind, hashes it into the generated
  profile name and enables the switch tool for a reading profile.
- `review_policy`: settings gain nullable `secondary` (a pre-1.13 file reads
  as `null`; the runner treats that as the old single-profile scheme);
  validation requires LLM-profile agents for primary and secondary when set.
- Tests: 11 backend cases (policy rules incl. the switch-tool requirement,
  legacy file, control PUT with a secondary and its 400 for an account agent
  on either side, runner combined mode, its fallback forms, an explicit label
  naming the primary, a shared LLM profile, an unstartable reading profile
  and a static site block, effort helpers and the site B drift guard),
  15 fixture checks (effort per profile, secondary gated to API providers,
  combined-mode save, reload restore, revert, unsaved marker, legacy server
  shapes) and the in-container integration test covers the effort written
  on the generated LLM profile, effort isolated from the switch flag, the
  switch-enabled reading profile, the Codex `model/effort` write and read
  paths, the inventory `efforts`/`switchable` seam and `selections()`.

### Fixed (pre-merge review)
- Combined mode is gated on the default request label; an explicit label
  naming the primary stays single-profile.
- `validate()` requires the secondary to carry the switch tool (a per-profile
  flag), not merely an LLM profile; ACP profiles never count as LLM-profile
  agents even if a stale `llm_profile_ref` is present.
- The settings file omits `secondary` while it is null, so an unchanged
  single-profile configuration stays readable by a pre-1.13 runtime; the
  rollback note explains what to do once a secondary was saved.
- `prepare()` reuses a profile only when its switch flag matches the request;
  the UI keys the reading-profile rule on the inventory's `switchable`; the
  control service normalizes efforts before its duplicate check; the runner
  degrades to single-profile when the reading profile cannot start and never
  appends a second block to a template that already carries one; effort
  pickers no longer escape the busy lock during discovery.
- Install docs list the seventh runtime module (`reasoning_profiles.py`).

## [1.12.1] - 2026-09-20

### Fixed
- `REASONING_PROFILES` contract: switch to the deep profile before the review
  pass, not before the verification stage; measured that the later switch
  point left every reasoning call on the fast profile.

## [1.12.0] - 2026-09-20

### Added
- `consumers/openhands-review-hook`: optional `REASONING_PROFILES` site
  variable. The universal review prompt can now tell an agent that has the
  OpenHands `switch_llm` tool to read on a fast LLM profile and switch to the
  deep one before the verification stage and the write-up. `render.py` drops
  the line when a site sets the value to `""`; `--check` requires the key.
  Sites: site B set (`56sol-high` → `56sol`), site A empty.

## [1.11.1] - 2026-09-18

### Fixed
- `external-review-labels.md` and the review-gates block: document the
  `hands-review-failed` end state (⚠️ comment + label, re-add `review-this`
  to retry) and that a long-running `hands-reviewing` review is not a failure.

### To do
- Automated compatibility check (no symlinks, LF endings, exec bits, name
  regex, description length, installer flag parity) runnable on both Linux
  and Windows, so the rules in README "Compatibility rules" are enforced
  rather than remembered.

## [1.11.0] - 2026-09-14

### Added
- Auto Reviews app 0.1.8 (from 0.1.5): per-provider **List models** and
  **Test connection** actions, **Edit** for API connections, and a discovery
  preflight before add/update so failed credentials are never saved (a blank
  token on edit keeps the existing one); compact unframed model rows; an
  in-memory session model cache (Reload clears it, Test connection refreshes
  that provider; rejected or empty lists are never cached).
- `runtime/review_control.py`: authenticated `POST
  /api/review-control/test-provider` — a read-only probe through discovery for
  a stored provider or an unsaved URL/key; returns generic classifications for
  401/403/404/429/redirects, never a provider body or credential.
- `runtime/canvas_discovery.py`: `probe()` and `server_environment()` — the
  helper reads the running agent server's cipher and storage configuration
  from its process environment inside the container, in memory only, and
  fails closed on a missing or ambiguous configuration.
- Backend regression cases for the above (28 total) and browser-fixture cases
  in `tests/test_extension.html`; `AUTO-REVIEWS.md` gains "Model sources and
  existing profiles" (coexistence of Canvas profiles, shared connections and
  account adapters; manual-chat models stay Canvas-configured by design).
- `UPDATING.md`: "Runtime code and the Canvas app" — receiver modules and the
  app are deployed from this repository and never edited in place; copy them
  as bytes.

### Fixed
- Provider discovery ran in a `docker exec` environment without the
  startup-generated `OH_SECRET_KEY`, so manually added encrypted tokens
  resolved to ciphertext and authentication failed (401) although the saved
  token was correct.
- `test_discovery.py`: the `server_environment` case is POSIX-only (it
  resolves container paths); skipped on Windows so `python -m unittest` passes
  on both platforms.

### Process
- This release recovers code that has run on site A's hands host since
  2026-09-14 04:33 UTC without a commit: `/opt/openhands/hooks` is not a
  checkout, and the work stayed uncommitted in a local worktree
  (`feat/provider-connection-checks`, based on the merged 340d0ef). The
  committed files are byte-identical to the deployed ones, and the host's
  pre-change backup equals 1.10.0 exactly, so nothing else diverged. The
  host's `review_hook.py` and `github_review_poller.py` had additionally lost
  the `⚠️` in their failure comment to a non-UTF-8 copy (`??????`); the repo
  copies are correct and were deployed back to that host as bytes, so every
  runtime module, unit file and app file there now `cmp`s identical to this
  commit.

## [1.10.0] - 2026-09-14

### Added
- `oh-code-review`: **Runtime-dependent findings** rule (SKILL.md, before the
  verification stage). A finding that rests on a fact outside the reviewed
  source (container UID/GID, runner/mount/user-namespace configuration,
  credential scope, platform/proxy/service behaviour, deployed state, pinned
  tool behaviour) is a hypothesis: name the assumption, define the smallest
  safe non-mutating reproducer at the real boundary, do not broaden
  production code to satisfy it, and dispose it OBSERVATION/FOLLOW_UP until
  reproduced. Motivated by a real case where a hypothetical CI-container UID
  problem that never occurs in the environment was "fixed" in production code.
- Verification labels `[CONFIRMED-RUNTIME]`, `[PLAUSIBLE-RUNTIME]`,
  `[REJECTED-RUNTIME]` beside `[CONFIRMED]`/`[PLAUSIBLE]`; a
  PLAUSIBLE-RUNTIME finding cannot be a BLOCKER unless leaving it unverified
  is itself a stated acceptance-criteria failure.
- Runtime-dependent findings carry `Assumption / Reproducer / Current
  evidence / Disposition` lines in the posted review; structured schema
  (`dispositions.md`, `fan-out.md`) gains `assumption`, `reproducer`,
  `current_evidence`, `unverified_is_criteria_failure`.
- `references/custom-codereview-guide.template.md`: template for a
  repository's `.agents/skills/custom-codereview-guide/SKILL.md` with an
  **Observed Runtime Contracts** table (image, routes, observed UID/mount
  behaviour, date and pipeline) and a rejected-hypotheses list.
- `agents/review-gates.md`: implementation-side rule — never harden
  production code for a PLAUSIBLE-RUNTIME finding; probe, then REJECTED with
  the observed contract recorded, or CONFIRMED-RUNTIME.
- `tests/test_dispositions.py`: six runtime-dependent cases (27 total).
- Auto Reviews Canvas App and portable review runtime: persistent primary and
  fallback provider/model selection with live discovery, shared Canvas provider
  connections, theme-aware controls, unsaved-change and loading feedback,
  one retry on a confirmed quota error, fixed-head
  review checks, authenticated settings API, and operator installation guide.

### Fixed
- Hands update instructions now distinguish legacy prompts loaded at startup
  from the new runtime's prompt reload on every review.
- `tests/__pycache__` is no longer tracked.

## [1.9.1] - 2026-09-13

### Added
- `consumers/openhands-review-hook/UPDATING.md`: operator checklist for a hands
  site after any ai-skills release (pull, `--check`, render per prompt file,
  refresh local skill copies, re-apply the gates block, verify with one PR),
  plus per-release notes and the site-plumbing facts encoded in `sites/*.json`.

## [1.9.0] - 2026-09-13

### Changed
- `consumers/openhands-review-hook/` is now **one universal prompt template**
  (`review_prompt.template.txt`) plus per-site variable files
  (`sites/*.json`: forge URL, hands URL, skill source, clone/fetch form, post
  command) and `render.py` (`--check` validates every site). Replaces the
  per-site prompt copies of 1.8.x and `review-steps.md`; nothing site-specific
  remains in the template. Runtime placeholders now include `{label}` on every
  site (the site B receiver passes it).

## [1.8.1] - 2026-09-13

### Fixed
- Site B's prompt file under `consumers/openhands-review-hook/sites/` had drifted from
  `review-steps.md` by one word ("CI YAML (Woodpecker)"); re-embedded verbatim.
- `consumers/openhands-review-hook/check.py`: verifies placeholders, steps 3–4
  identity and absence of pre-1.7 wording for every site prompt; run it before
  committing a change under `consumers/`.

## [1.8.0] - 2026-09-13

### Added
- `consumers/openhands-review-hook/`: the hands sites' hook **prompts** now live
  with the skill set — one file per site under `sites/` (site A on Gitea
  and GitHub, site B on Gitea) — plus `review-steps.md` (moved from `prompts/`)
  and a README with the receiver's placeholder/marker contract and the
  per-site differences. A skill release that changes what a hook prompt must
  say updates these in the same commit; sites copy their file to `PROMPT_FILE`.
  Site A's prompts here carry steps 3–4 for the 1.7 disposition model (the
  copies in its infrastructure repositories still name the removed taste/KEY
  INSIGHT format).

## [1.7.1] - 2026-09-13

### Added
- `prompts/label-review-steps.md`: the two review steps every hands hook prompt
  must carry (frozen scope + "use the skill's output format"), written to name
  no output sections so future skill releases need no prompt edits on any
  site. The hook prompts themselves are not part of this set (site A: its
  infrastructure repository; site B: the host);
  after 1.7.0 their step 4 still named the removed taste/KEY INSIGHT format.

## [1.7.0] - 2026-09-13

### Changed
- `oh-code-review` moves to a delivery-first (Scrum/Kanban) review model. The
  reviewer is the final Review lane for an already implemented, CI-green
  candidate and judges it against the PR's **frozen scope** (objective,
  acceptance criteria, non-goals, threat model); findings never expand that
  scope. Every finding carries exactly one **disposition** — `BLOCKER`,
  `CURRENT_SCOPE_IMPROVEMENT`, `FOLLOW_UP`, `OBSERVATION`, `REJECTED`,
  `RISK_ACCEPTED` — as a structured enum independent of severity. Only a
  BLOCKER (concrete failure path + named acceptance criterion + fixable in
  scope + unsafe if left) returns a PR to implementation.
- Output format replaced: CURRENT OBJECTIVE, then one section per disposition
  (always present, `- None` when empty), VERDICT (`READY_FOR_HUMAN_MERGE` /
  `RETURN_TO_IMPLEMENTATION` / `REVIEW_COULD_NOT_RUN`) computed from the
  BLOCKER count alone, and RISK reported separately. The taste rating, the
  CRITICAL/IMPROVEMENT/TESTING sections and "Worth merging / Needs rework" are
  gone. Forge `REQUEST_CHANGES` only for RETURN_TO_IMPLEMENTATION.
- Fan-out: sub-agent and specialist findings carry `disposition`,
  `acceptance_criterion`, `boundary`, `first_increment`; consolidation resolves
  duplicates toward the less blocking disposition and never escalates to
  BLOCKER on its own.
- Exact-head semantics: metadata-only triage, backlog creation, rejection with
  evidence and owner risk acceptance do not require a re-review; a changed
  source commit does.

### Added
- `references/dispositions.md`: the disposition definitions, BLOCKER test,
  evidence order, verdict rule, structured-finding schema and output format.
- `tests/test_dispositions.py` (21 tests, stdlib unittest): reference
  implementation of verdict, BLOCKER gating, conservative consolidation,
  specialist-disposition preservation, exact-head rules, forge-state mapping
  and rendered-output shape; keeps the reference text and any automation in
  step.
- `prompts/code-review.md` asks for the frozen scope up front.
- `agents/review-gates.md` (the managed block for CLAUDE.md/AGENTS.md) states the
  disposition rule for the agent *receiving* a review: only BLOCKERs return the
  PR to implementation; FOLLOW_UPs start separate tasks, never grow the current PR.

### Why
A naming-only PR (three renamed Woodpecker workflows) grew to 20+ files and
~800 lines through a review-fix-review loop in which every valid finding was
treated as a reason to change the current PR. The restored naming-only
candidate then passed CI and review with no issue. The findings were not
wrong; letting them redefine the task was.

## [1.6.6] - 2026-09-12

### Added
- Public-host hygiene for posted text, prompted by internal hub/backend names
  found in review comments on a public repo: `oh-code-review` (posting rules)
  and `oh-qa-changes` (Phase 4) now require scrubbing internal infrastructure
  identifiers — private hostnames/domains, hub/deployment names, backend
  binding names, token/credential names and paths — from anything posted to a
  PR, including quoted commands, logs, and evidence blocks; describe
  environments generically ("the primary hub", "a peer hub", "a named
  backend"). Same rule added to the review-gates managed block. The concrete
  identifier list lives in the user's private global instructions, never in
  skill text or posted output.

### Fixed
- `oh-code-review` scenario 7 (PR Description Evidence) inherited upstream
  text that *demanded* a conversation link as evidence, contradicting the
  posting rules on public repos: now the link is asked for only on private
  hosts where reviewers can open it, and on public repositories its absence is
  never a finding (the TESTING GAPS template line updated to match).

## [1.6.5] - 2026-09-12

### Fixed
- Posted reviews no longer carry session links. A session appended "Review
  generated with Claude Code · session: https://claude.ai/code/session_…" to a
  PR review comment on a public GitHub repo — nothing in the set asked for
  that; the session generalized the harness's commit/PR-description
  attribution. Now explicit in `oh-code-review` (POSTED REVIEW ATTRIBUTION)
  and the review-gates managed block: a posted review carries at most a
  one-line tool attribution, never a session or conversation URL.

## [1.6.4] - 2026-09-12

### Changed
- `external-review-labels.md`: on GitHub, hands now pre-creates the whole
  request-label set per polled repo (plain + one per profile), so a missing
  variant there means "not seen yet / no such profile", never "create it".

## [1.6.3] - 2026-09-12

### Changed
- External review guidance: the external pass should be a different model
  family than the local one, and site defaults are set that way (site A's
  hands now defaults to `codex-astra`, GPT) — so a Claude Code session uses
  plain `review-this`, and a variant is for the user's explicit choice or
  when the default would repeat the local family (e.g. a Codex-driven
  session asks for `review-this:claude-fable`). Managed block and
  `external-review-labels.md` (known-sites table) updated.

## [1.6.2] - 2026-09-11

### Added
- `oh-code-review/references/external-review-labels.md`: the external
  reviewer label protocol now lives in the skill docs (lifecycle, label
  semantics, re-trigger, watching, GitHub vs Gitea scope) including per-PR
  model selection with `review-this:<profile>` — and the rule that resolves
  the two kinds of deployment: read the site's label list; variant labels
  present → selection supported, only `review-this` → fixed reviewer, never
  create a variant label yourself. Known-sites table (site A hands:
  selectable; site B classic OpenHands: fixed). SKILL.md gains a
  "Requesting an external review" pointer; README documents the split.

### Changed
- `agents/review-gates.md`: the label bullets shrink to the short rules plus
  the site-resolution rule, and point at the reference for the rest.

## [1.6.1] - 2026-09-11

### Changed
- `agents/review-gates.md` (the installed `ai-skills:review-gates` block):
  hands' external review can now be requested on GitHub repos it polls, not
  only the Gitea org it covers, and the reviewer model is selectable per PR
  with the variant label `review-this:<profile>` (plain `review-this` = the
  server's default model). The review comment's signature names the model.
  Reinstall with `--user --agents-md` to refresh the managed block.

## [1.6.0] - 2026-09-11

### Added
- Codex CLI support, verified against the official docs (checked 2026-09-11):
  skills already reach Codex through `--tool agents` (Codex loads
  `.agents/skills/` in-repo and `~/.agents/skills/` user-level; `$` mentions a
  skill, `/skills` lists them). New installer behavior, both installers:
  - `--user --agents-md` also writes the review-gates block into
    `~/.codex/AGENTS.md` when that file exists (Codex's global instructions,
    no fallback to the Claude/OpenCode files) — same never-create rule as
    OpenCode's global `AGENTS.md`; project mode needs nothing because Codex
    natively reads `<repo>/AGENTS.md`.
  - `--user --prompts` also copies `prompts/` to `~/.codex/prompts/` when
    `~/.codex` exists; each file becomes a `/prompts:<name>` command (Codex
    marks custom prompts deprecated in favor of skills, but they work and fit
    our fill-in prompts).
- README: "Enabling in Codex CLI" section; Gemini CLI stays under "Other
  agents"; Codex added to the compatibility matrix.

### Fixed
- `install.ps1` rejected an unquoted comma list (`-Skills a,b`): PowerShell
  parses that as an array and the `[string]` parameter refused to bind.
  `-Skills` is now `[string[]]` and both forms are flattened, matching
  `install.sh`. Found while running the Codex headless test.

## [1.5.1] - 2026-09-10

### Fixed
- `install.ps1` `-AgentsMd` mojibake: PS 5.1 `Get-Content` defaults to the
  ANSI codepage, so reading the UTF-8 `agents/review-gates.md` (and the
  target file) corrupted em-dashes into `вЂ”` in `~/.claude/CLAUDE.md` /
  OpenCode `AGENTS.md`. All three reads now pass `-Encoding UTF8`; re-running
  the installer rewrites the managed block and heals previously corrupted
  installs.

## [1.5.0] - 2026-09-10

### Added
- `oh-qa-changes`, imported from upstream `qa-changes` @ 56671df: QA a PR by
  executing the software (four phases, PASS/FAIL report with before/after
  evidence). Adapted: report posting is host-agnostic (Gitea `tea comment`,
  GitHub `gh pr comment`, or in-session).
- `oh-learn-from-code-review`, imported from upstream `learn-from-code-review`
  @ 56671df: distill merged-PR review feedback into repo skills and reviewer
  guidelines. Adapted: Gitea-first (tea + /api/v1) alongside GitHub; output
  targets `.agents/skills/` and the `custom-codereview-guide` contract
  (`triggers: [/oh-codereview]`) so distilled corrections feed oh-code-review
  and the hands automated reviewer; designated AI reviewers (hands-bot) are
  included as signal instead of upstream's blanket bot exclusion.
- `prompts/qa-changes.md`, `prompts/learn-from-reviews.md`.
- `agents/review-gates.md`: the hands external-reviewer label workflow
  (`review-this` → `hands-reviewing` → `hands-reviewed`; state, not verdict;
  re-trigger semantics; watch obligation) and the optional execution-based QA
  gate — previously the managed block said nothing about either.

### Not adopted (evaluated 2026-09-10)
- upstream `upstream-fork-sync` (OpenHands-Cloud automation + GitHub-PAT
  shaped; our curated-copy sync stays manual per README), `iterate` (collides
  with the human-merge / serial-PR rules), `issue-duplicate-checker` plugin
  (Cloud/GitHub-bound).

## [1.4.1] - 2026-09-06

### Fixed
- README: the `--user --agents-md` bullet now says the installer never creates
  `~/.config/opencode/AGENTS.md` (a fresh OpenCode setup is skipped without a
  message) and shows how to create the file and re-run so the block lands there.

## [1.4.0] - 2026-09-06

### Added
- `agents/review-gates.md`: which `oh-code-review` level each gate uses
  (pre-push medium, pre-merge max, sensitive surfaces ultra, docs-only high),
  plus the no-self-escalation and single-reviewer rules.
- Installer option `--agents-md` (`-AgentsMd` in PowerShell) writing that file
  as a managed, idempotent block into `<repo>/AGENTS.md` (with an `@AGENTS.md`
  import ensured in `<repo>/CLAUDE.md`) or, with `--user`, into
  `~/.claude/CLAUDE.md` and, when present, `~/.config/opencode/AGENTS.md`.
- README "Review gates" section explaining the file placement per tool.

## [1.3.2] - 2026-09-06

### Fixed
- `oh-code-review` self-improvement footer (upstream text) still referred to the
  unprefixed `/codereview` trigger and a bare `custom-codereview-guide.md`
  file; it now names `/oh-codereview` and a proper skill directory
  (`.agents/skills/custom-codereview-guide/SKILL.md`).
- The footer is now required only when the review is posted as a PR/MR
  comment; interactive reviews get a one-line pointer instead of the
  GitHub-bot boilerplate (react with 👍/👎, re-request review).
- New "REPOSITORY REVIEW GUIDELINES" step: the reviewer reads the guideline
  skill explicitly from `.agents/`, `.claude/` or `.openhands/` skill dirs, so
  the footer's promise holds in Claude Code and OpenCode too (only OpenHands'
  hosted reviewer auto-loads it by trigger).

## [1.3.1] - 2026-09-06

### Fixed
- `oh-code-review` fan-out: OpenCode added as a sub-agent mechanism (Task tool,
  read-only `explore` subagent); it previously fell to the sequential fallback.
- Escalation from `medium` now only recommends `max`; the coordinator proceeds
  at `max` on its own solely when the user explicitly delegated the level, since
  `max`/`ultra` launch sub-agents and multiply model calls.
- "At most 4 concurrently" reworded to batches of 4 (no harness exposes a
  concurrency knob); `line` in the findings JSON may be null for file-level
  findings; levels documented as statable in prose where no slash command exists.

## [1.3.0] - 2026-09-06

### Added
- Review levels in `oh-code-review`: `/oh-codereview [low|medium|high|max|ultra]`
  (default `medium`, which is the unchanged single-pass behavior).
  - `high`+ adds a verification stage: findings are re-checked against the
    workspace and labeled `[CONFIRMED]`/`[PLAUSIBLE]`; unlike Claude Code's
    built-in review, credible-but-unverified findings are kept (labeled), only
    refuted ones are dropped — preserving the OpenHands-style breadth.
  - `max` adds per-file sub-agent fan-out, modeled on the OpenHands `pr-review`
    plugin (coordinator + file reviewers with a JSON findings contract,
    concurrency 4, escalation hint at 4+ files / 500+ changed lines), plus a
    coordinator cross-file pass.
  - `ultra` adds whole-diff specialist passes: security, test adequacy,
    cross-file data flow.
- `references/fan-out.md` — the multi-agent protocol for `max`/`ultra`,
  tool-agnostic (Claude Code Agent tool, OpenHands task delegation, or a
  sequential fallback when no sub-agent mechanism exists).

### Fixed
- `oh-code-review/README.md` listed the un-prefixed `/codereview` triggers;
  now matches the actual `/oh-codereview` frontmatter.

## [1.2.0] - 2026-09-05

### Added
- `oh-improve-agent-readiness` skill, imported from upstream
  `plugins/onboarding/skills/improve-agent-readiness` and renamed with the
  `oh-` prefix; turns a readiness report's gaps into ranked, repo-specific
  fixes.
- `prompts/improve-agent-readiness.md` ready-to-fill prompt for it.

### Fixed
- Restored `references/criteria.md` (the 74-feature scoring list) in
  `oh-agent-readiness-report` — upstream stores it as a symlink to a shared
  file and the symlink did not survive the copy to Windows, leaving the
  references directory empty. Both readiness skills now carry a real copy.
- Cross-references updated for the `oh-` renames: the readiness report's
  README now points to `oh-improve-agent-readiness` and lists its trigger with
  the prefix; `prompts/agent-readiness.md` uses the prefixed skill name;
  `oh-technical-writing`'s README marks `plain-english-content` as an
  upstream-only skill and links to it.
- README's upstream-sync instructions now diff against the correct upstream
  paths and explain the criteria.md symlink situation.

## [1.1.0] - 2026-09-05

### Added
- `install.ps1` — Windows PowerShell installer, feature-equivalent to
  `install.sh` (`-Tool`, `-Skills`, `-Prompts`, `-User`, `-DryRun`).
- README section for installing on Windows.

## [1.0.0] - 2026-09-05

### Added
- Initial set, copied from `OpenHands/extensions` @ `8d3919b` with the `oh-`
  prefix: `oh-code-review`, `oh-technical-writing`, `oh-code-simplifier`,
  `oh-agent-readiness-report`.
- `architecture-review` — local skill building on `oh-code-review` and
  `oh-technical-writing`.
- `prompts/` — ready-to-fill prompts replacing upstream's command stubs.
- `install.sh` — installer for Claude Code, OpenCode, OpenHands, and
  `.agents` (Codex / Gemini CLI) skill directories, project- or user-level.
