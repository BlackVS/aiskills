---
name: forge-gates
description: Read a pull request's review gates from the forge (GitHub, Gitea or GitLab) instead of writing a watcher. request-review adds the existing request label for a head once every refusal is decided, then waits; wait-review waits for the external reviewer's answer for the pushed head; gates says whether the current head is ready for a person to merge (open, not a draft, the required reviews READY at the head or carried over a base-only update, CI green); merge-check gives verify-delivery's verdict; post-review posts the local review as one new comment in the form the delivery check reads; check-links and check-words find session links and private words before a push; install-hook adds a git pre-push hook that refuses a head without a clean review recorded by record-review, or a private word for a public remote. Read-only on the forge except post-review and request-review; JSON on stdout. Use to request, wait for, post or record a review, check text before a push, or decide when to mark a PR ready.
---

# Forge gates

Use this skill for the steps of the review gates that come before
delivery: requesting the external review after a push and waiting for it, and
deciding whether the current head is ready for a person to merge. Do not write your own watcher
for either: the rules here are the ones `verify-delivery` applies at the end,
from the same code.

The helper is read-only except `post-review` and `request-review`. Every
other request is an HTTP `GET`. `post-review` makes at most one `POST`, which
creates one comment, and never edits or deletes one. `request-review` makes at
most one write, which adds one label that already exists, and never removes
one. Nothing here pushes or merges. Mark the pull request ready and merge as
the gates describe.

It needs the `verify-delivery` skill next to it, in the same skills directory:
`scripts/forge_gates.py` imports its module. The installers add it whenever
`forge-gates` is selected. Without it the script stops with a usage error that
names the skill to install.

## Commands

    python3 scripts/forge_gates.py request-review --pr PR --head SHA [--variant PROFILE] [--dry-run] [wait-review's options]
    python3 scripts/forge_gates.py wait-review --pr PR --head SHA [--wait-for NAME] [--timeout S] [--interval S] [--review-after TIME]
    python3 scripts/forge_gates.py gates --pr PR
    python3 scripts/forge_gates.py merge-check --pr PR
    python3 scripts/forge_gates.py post-review --pr PR --body-file FILE [--deny-file FILE] [--dry-run]
    python3 scripts/forge_gates.py check-links [--commits RANGE]... [--file FILE]...
    python3 scripts/forge_gates.py check-words [--commits RANGE]... [--tree [DIR]] [--words FILE]
    python3 scripts/forge_gates.py record-review --head SHA --level medium --verdict clean|blocker --review-file FILE
    python3 scripts/forge_gates.py install-hook [--repo DIR] [--shared-hooks-path]
    python3 scripts/forge_gates.py uninstall-hook [--repo DIR]

`PR` is a pull or merge request URL, `owner/repo#N`, or `owner/repo` with
`--number`. Each command also takes every option of `verify-delivery`
(`--forge`, `--api-base`, `--forge-user`, `--token-env`, `--anonymous`, `--review`,
`--required-reviews`, `--review-author`, `--trust-any-author`,
`--verdict-pattern`, `--known-flaky`, ...), with the same meaning; read that
skill's SKILL.md for them. Gitea needs `--api-base`, and Gitea and GitLab need
`--review-author NAME=LOGIN` for each review (they have no author
association).

Each command prints one JSON document on stdout and one summary line on
stderr.

### The project's review gates record

`request-review`, `wait-review`, `gates` and `merge-check` first decide
whether the pull request needs an external review, and from which account.
They take it from the review gates record of the aimem project whose checkout
they run in: the current directory, or `--repo DIR`. They read the record
only through `aimem project gates show --json` (aimem 0.20.0 or later), never
from the hub directly.

- **The checkout.** It is the aimem project whose `.aimem.json` governs the
  directory, found as aimem finds it: the nearest one up to the top of the
  checkout, or a linked worktree's main checkout. One of the checkout's git
  remotes must name `owner/repo` on the forge the requests go to, never only
  on the pull request URL's host:
  - an http or https remote on the host and port of `--api-base` (the port
    filled in from the scheme on both sides; GitHub's API host stands for
    github.com), under the API's URL root when it has one
    (`https://HOST/ROOT/api/v4` needs `https://HOST/ROOT/owner/repo`);
  - an SSH remote (`ssh://`, `git+ssh://`, `ssh+git://` or `user@HOST:path`)
    on the same host, with or without the root, since SSH serves no URL root;
  - nothing else (`git://`, `file://`, a local path, a malformed port).
  Host, root and path compare without letter case, without the user part,
  and without a trailing slash or `.git`. Otherwise the checkout does not
  answer for this pull request.
  - git saying "not a git repository" means no checkout. A git that fails
    otherwise or does not answer in 60 seconds is the unknown answer: the
    binding may be there.
- **required.** The external review is required, and it counts only from the
  account the record names. A review from another account is listed in
  `ignored` with "author not allowed". The account is also the allowlist that
  Gitea and GitLab need, so `--review-author external=LOGIN` is not needed
  there.
- **none.**
  - `request-review` refuses and adds no label: "project P records no
    external review (external_review none): no label is added" (exit 3).
  - `wait-review` has nothing to wait for (exit 3, no poll).
  - `gates` and `merge-check` require the local review alone. `gates`
    reports the external reviews it did not count in
    `review_gates.not_counted`.
- **Not set.** aimem answers with exit 0 that the checkout's own project
  has no record: `status` `not_set` and `review_gates` `null` for that
  project. A record that was set and then cleared answers the same way.
  The rule before 1.51.0 applies: the external review is required, and it
  counts from the accounts trusted as before (`--review-author`, else the
  author association on GitHub). The command answers as release 1.50 did,
  and its one summary line on stderr adds that the project has no review
  gates record, that the former rule applies, and the command that sets it.
  `review_gates` in the JSON has `source` and `rule` `former` and `why`
  `not set`. A run that asks for fewer reviews than that rule
  (`--required-reviews` below the configured reviews, or a `--review` set
  without a review named `external`) is a usage error (exit 2) whose
  message says that the project has no record and names the command that
  sets it. A `--review` set without a review named `local` is a usage
  error under every policy; here its message names the remedy, the local
  review named `local`, and no record command, since no record makes it
  pass. Only a `review_gates` member present and `null` is read as no
  record. No other answer is read as not set.
- **Unknown.** aimem is not installed, it fails or does not answer (a token
  without a grant on the project, a project the hub does not know, a hub that
  does not answer or has no review gates route), its answer cannot be read
  or names another project, or the checkout does not match. The command
  stops with exit 7 (`policy_unknown`) and the one line in
  `review_gates.detail`.
  - Nothing is read on the forge and nothing is written, `gates`
    included.
  - **On exit 7, stop and ask a person.** Never retry with
    `--external-review none`.
  - A person sets the record on the hub host:
    `aimem project gates set --project P --external required --reviewer LOGIN`,
    or `--external none`.
- **A client too old to read it.** When the read fails and
  `aimem --version` names a release before v0.20.0, the record may well be
  set on the hub; this client cannot read it. The command stops with exit 7
  and a line that says to upgrade the aimem client, not to set the record.
  A development build, a release of v0.20.0 or later and a client whose
  version cannot be read keep aimem's own error as the cause.

`--external-review required|none` names the policy for one run:

- **In an aimem checkout whose record is set,** it must agree with the
  record, or the run is a usage error (exit 2).
- **In an aimem checkout whose record is not set or unknown,** `required`
  is accepted. `none` is refused with exit 7: only the record says none for
  an aimem project.
- **In a directory that is no aimem checkout** (no `.aimem.json` governs
  it), both values are accepted. This is the path for a repository that is
  no aimem project. Without the option, such a directory stops with exit 7
  too. Pass `--external-review required` for both reviews, as before.

Against a set record that says required:
- a `--review-author external=` naming another account is a usage error;
- so is `--trust-any-author`;
- so is a `--required-reviews` below the configured reviews.

A caller's own `--review` set under any policy must name a review `local`;
under required also one named `external`; under none a set that names
`external` is a usage error. Under either policy a `--required-reviews`
below the number of reviews the policy leaves is a usage error, so every
review of the set must be READY.

`--wait-for`: `request-review` asks for the external review, so its
`--wait-for` must be `external` (else a usage error). The record governs
`wait-review` only when it waits for `external`, the default. A wait for
another configured review (`--wait-for local`) reads no record and behaves
as before in every state of it.

`review_gates` is in the stop document (exit 7) of all four commands, with
`status`, `cause` and `detail`; in `gates`' answer, with
`external_review`, `external_reviewer`, `source` (`record`, `option` or
`former`) and `project`; and in the refusals under none. A request or wait that went
ahead, and `merge-check`'s document (verify-delivery's, unchanged), do not
carry it, except where the record is not set and no `--external-review` is
given: then every command's document carries `review_gates` with `source`
`former`. `merge-check`'s summary line
names a policy given by the option.

**A stated limit.** The record's account cannot tell the external
reviewer's comment from a comment that a session posts from the same account.
Where both post from one account, the header of the comment is all that
separates them.

### request-review

Requests the external review of `--head` (the full 40-digit SHA you pushed)
and then waits for it exactly as `wait-review` does, with the same options,
outcomes and exit codes. Run it in the background after the push and the
local review. It adds the request label (`--request-label`, default
`review-this`), or with `--variant PROFILE` the variant `review-this:PROFILE`,
and never falls back from a missing variant to the plain label.

Nothing is written until every refusal below was decided on the forge's own
answers. A read that fails refuses the whole request and names the read: a
404, or an answer of another shape than expected (a value of the wrong type,
a page of the comments or labels that is not a list of objects, a name that
is not a string). Every listing this check reads is read strictly, the
comments included, which `wait-review` reads as before. Each comment's fields
that reach a decision (its body, author and creation time; on GitHub the
author association, on GitLab the system flag) must have the type the forge
documents before any filter or trust rule sees the comment: a comment that
fails refuses the request and is never dropped. An outage gives the
error document with exit 4 and a usage error exit 2, as for every command,
and nothing is written then either. An answer to one of the reads the
refusals stand on (the pull request with its labels, the comments, and the
forge's labels) that is not of the shape the forge documents, a listing page
that is not a list of objects included, ends as the outcome `refused`,
exit 3, naming the read: `request-review` reads strictly, where `gates` and
`merge-check` give the kind `malformed` with exit 4. It is never a
traceback, and nothing is written. The count of READY reviews (`reviews`)
and the scope owners line (`scope_owners`) are information: an answer there
that cannot be read is reported as an error or as `unknown`, and never
blocks the request.
The checks:

- `state`: the pull request is open (on GitLab `opened`; a `locked` one is
  being merged and refused).
- `head`: its head is `--head`.
- `request_label`: neither the plain request label nor any
  `review-this:<profile>` variant is on it.
- `in_progress_label`: the reviewer's working label (`--in-progress-label`,
  default `hands-reviewing`) is not on it: a review is running.
- `head_review`: no review of the head exists, unless a comment created
  after the latest one asks for another. Two kinds do: a failure comment of
  the reviewer for that head, after any verdict; and, unless that review is
  READY, any comment from an account whose disposition binds: the
  repository's OWNER on GitHub (author association `OWNER`), or, on any
  forge, an account the "Scope owners" line of the review guide on the base
  branch names, compared without case. It need not be the newest comment:
  a later comment of another account does not close what a binding one
  opened. The newest such comment is the cutoff (`review_after`): the old
  review is not taken as the answer of the wait, and after the repeat
  review the comment is older than the latest review, so it opens nothing
  more. A binding comment that opened the request is reported in
  `allowed_by` with its `url`, `author` and `basis`. A comment that is
  itself a review (it carries a configured review's header), a formal
  review, a GitLab system note, the pull request's description and a comment
  only edited after the review never open one, and a guide that cannot be
  read opens nothing (retry). The refusal names the way out: who binds
  here, what the guide's line names, or, when a comment after the review
  came from an account that does not bind, that account and its comment.
  When an account that binds wrote a comment after the review that carries
  a review's header (a review pasted unquoted into a disposition), the
  refusal names that comment too: it is read as a review, so the
  disposition goes into a comment of its own.
  The command sees accounts, never roles: where every session posts through
  the repository owner's account, each of its comments binds, and the
  account split is the owner's discipline there.
- `label`: the label to add exists on the forge. On GitHub it is read by
  name; on Gitea among the repository's labels and its organisation's, and
  written by id; on GitLab among the project's labels and its groups'. GitLab's
  write would create a missing label, so this read is what keeps the command
  from creating one, on every forge.

The time between the last read and the write is not closed: a second
requester in that window adds the same label, which the forge holds once.

When the reviewer's label of an earlier review (`--reviewed-label`, default
`hands-reviewed`) is on the pull request, `reviewed_label.on` is true and the
summary says to remove it by hand, as the label protocol asks; the command
removes nothing. `reviews` reports how many of the gate row's reviews are
READY, as `gates` counts them (`--review`, `--required-reviews`): "k of n
READY". It is information only and never a reason to refuse.

On Gitea and GitLab, which report no owner role, `scope_owners` says whether
the review guide (`.agents/skills/custom-codereview-guide/SKILL.md`) on the
pull request's base branch names the scope owners: a repeat review counts a
disposition there only from an account its "Scope owners" line names
(`oh-code-review`'s dispositions reference). `status` is `named` with the
line's `accounts`, `missing` (no guide, no line, an empty line or the
template's placeholder) or `unknown` (the guide could not be read), with a
`detail`; the summary line repeats a `missing` or `unknown` one. It is
information only, never a reason to refuse, and the command writes no guide:
on `missing`, ask the operator which accounts to name and land the line on
the base branch before the first disposition. GitHub is not read, since its
OWNER counts without the line. The check costs one read of the forge per
request, and when the line is there the summary line says nothing about it.

The one write, never retried:

| Forge | Request | The token needs |
| --- | --- | --- |
| GitHub | `POST /repos/{owner}/{repo}/issues/{n}/labels` with the name | write access to issues or pull requests (fine-grained: Issues or Pull requests write; classic: `public_repo` or `repo`), on an account with triage access or more |
| Gitea | `POST /repos/{owner}/{repo}/issues/{n}/labels` with the label's id | `write:issue`, on an account that may write the repository's issues |
| GitLab | `PUT /projects/{id}/merge_requests/{iid}` with `add_labels` | the `api` scope (`read_api` cannot write), on an account with the Developer role or more |

The Gitea and GitLab requests follow those forges' API documentation and are
tested against recorded answers only; no live run has exercised them. A
request the forge does not accept gives `write_failed` and no label.

| `outcome` | When | Exit |
| --- | --- | --- |
| `refused` | a check failed (`checks`), or a read failed (`reason`); nothing was written | 3 |
| `dry_run` | `--dry-run`: every check passed; `request` names the write it would make | 0 |
| `write_failed` | the forge refused the write (`request.added` false, `request.detail`) | 2 (the token may not label) or 4 |
| `write_unknown` | no answer to the write: the label may or may not be on (`request.added` is `unknown`); read the labels before requesting again | 4 |
| `error` | the label is on and the wait could not run (`error`, mapped as `wait-review`'s errors) | 2 (usage), 3 (not found or unexpected), or 4 |
| `wait-review`'s | the label is on (`request.added` true, `request.added_at`), then the wait ended | as `wait-review` |

Once the label is on, the document carries `request` whatever ends the wait.
After `timeout`, run the script with the arguments in `request.resume`, a
list passed as it is (no shell string, so a reference with `&` or spaces
keeps its boundaries), adding the other options the request was run with
(`--api-base`, `--review-author` and the like); a second `request-review` is
refused while the label is on. When the request followed
a newer failure comment, it carries `--review-after` with that comment's
creation time as the forge gave it, so the review the failure superseded is
not taken as the answer. After `reviewer_failed`, run `request-review`
again. `--anonymous` works only with `--dry-run`.

### wait-review

Waits for the answer of one configured review (`--wait-for`, default
`external`) for `--head`, which must be the full 40-digit SHA you pushed.
Run it in the background right after adding the request label by hand;
`request-review` adds it and runs this wait itself.

- A review comment answers for the head when the SHA it names is a prefix of
  the head, 7 to 40 hexadecimal digits, in any case. No length is assumed.
  Its author must pass the same trust rules as in `gates`; an untrusted
  comment never ends the wait.
- A failure comment of the reviewer (`--failure-pattern`, default
  `could not run`) ends the wait only when its author is trusted, it is
  not itself a review (a comment with a review header, such as the local
  review, may use the phrase in a sentence), it names
  the head or no SHA at all (the groups of a UUID, such as the conversation
  id a failure names, are no SHA), and it is newer than the latest time the request
  label (`--request-label`, default `review-this`, `review-this:<profile>`
  included) was added, read from the label events. Where those cannot be
  read, the start of the wait is used, and the result says
  `"correlation": "wait_start"`.
- `--review-after TIME` counts only a review created after TIME, a timestamp
  with its offset as the forge gave it (request-review's `request.resume`
  names it). A value that is not such a time is a usage error. Without the
  option every review of the head counts, as before.
- `--timeout` defaults to 2700 seconds (the reviewer's own watch window),
  `--interval` to 60 and never below 30. A forge that does not answer does
  not end the wait; the last error is reported with the timeout.

| `outcome` | When | Exit |
| --- | --- | --- |
| `review_found` | a trusted review names the head; `review` carries its `verdict`, `url` and `abbreviated` | 0 |
| `reviewer_failed` | a correlated failure comment (`failure`) | 3 |
| `head_moved` | the head is no longer `--head` (`current_head`): any review would be stale | 3 |
| `closed` / `merged` | closed, or merged, before a review of the head appeared | 3 |
| `timeout` | none of the above in time (`last_error`, if any) | 4 |

`review_found` says the reviewer answered, not that the head is ready: read the
verdict, act on the findings, and use `gates` for readiness. On
`reviewer_failed`, request again with `request-review` (or re-add the request
label by hand, never while `hands-reviewing` is on) and wait again.

### gates

Whether the current head is ready for a person to merge. `status` is `ready`
(exit 0) only when every check passed:

- `state`: the pull request is open.
- `draft`: it is not a draft. GitHub and GitLab say so directly; Gitea too
  when its API has the field, otherwise a title starting with `WIP:` or
  `[WIP]` (any case) counts as a draft. An installation with its own prefixes
  replaces them with `--draft-prefix` (repeatable). A draft flag that is not
  a boolean leaves the check `pending`, with that reason, and so does a
  GitHub answer without the flag or a Gitea one with neither the flag nor a
  title that is a non-empty UTF-8 text. On GitLab either `draft` or
  `work_in_progress` decides; one of them null or absent is left to the
  other.
- `reviews`: the required reviews are `ready`. The latest trusted review that
  names the current head counts, even when a newer one names an older head; a
  newer review of the head always supersedes an earlier one. A review names
  the head by its full SHA; an abbreviation counts only on GitLab, when it
  matches the head alone among the merge request's versions and commits.
  Elsewhere such a review is `not_ready`, with the reason: name the full SHA.
  When no review names the head, the latest one of an older head counts only
  if it names that head by its full SHA and the change is the same: the diff
  of each head against its merge base with the base branch's current tip,
  read from the forge's three-dot compare, has the same `change_identity`.
  Then the review is `ready` with `carried_from`. A different change is
  `stale`; a diff that could not be read is `unknown`.
- `ci`: at least one CI result for the head, and every one passed. GitHub:
  check runs (latest) and commit statuses. Gitea: commit statuses. GitLab: the
  merge request's `head_pipeline`, counted only when it ran on the head itself,
  so a merged-results pipeline shows CI as pending with that reason. No
  result yet is `pending`.

Exit 3 (`not_ready`) when any check failed: closed or merged, a draft, a
review missing, not READY, `stale` or unsatisfiable, a CI failure. Exit 4
(`pending`) when nothing failed but something is still open: CI running or
absent, an `unknown` identity, a forge that did not answer.

Exit 6 (`scope_decision`) when a review of the head returned the pull
request for a scope change only: its verdict is `RETURN_TO_IMPLEMENTATION`
and it carries the fixed `SCOPE-DECISION:` line (oh-code-review,
`references/dispositions.md`), and those reviews alone keep the reviews check
from passing. The reviews check reads `scope_decision`; `scope_decision` in
the answer lists each such review with its `url`, `author` and `line`, and
`scope_owners` says whom the guide on the base branch names. It ranks above
`pending` and below every failure but the draft: a returned pull request is a
draft by the lifecycle, so a draft does not hide the answer, while a closed
pull request, a CI failure or another review that is not READY gives exit 3.
No code is asked for: an account that binds confirms the narrowing in a
comment on the pull request, and the review is requested again at the same
head (`request-review`, its check `head_review`). The line is matched as
`OWNER-RISK:` is, wherever it is the first word of a line; a false match
turns exit 3 into exit 6, and neither is ready. `merge-check` and
verify-delivery read such a review as not READY, as before.

The owner's lines of the review rule (oh-code-review,
`references/dispositions.md`):

- `OWNER-RISK:`. When every check passed but a review counted as `ready`
  (at the head, or carried over) carries the line, `status` is
  `person_merge_only`, `ready` is `false` and the exit code is 5. The pull
  request may be marked ready. The readiness check stops there: no merge
  follows from this answer by itself, and it is where the session asks
  the person. Who may merge then is the review rule's to say: a person,
  or the project's coordinating session on the person's explicit word
  about this pull request, given in that session's own conversation
  (oh-code-review, `references/dispositions.md`). A caller that merges
  only on exit 0 stops without knowing the rule, and no option, variable or
  comment turns the answer into `ready`, the session's record of the
  person's word included. The summary line says "ready
  for a person's merge only" and names the head by its full SHA, and
  `owner_risk` lists each line with the review that holds it.
  - Only counted reviews are read: a line in a stale review, in an untrusted
    author's review, in a comment that is not a review, or quoted in
    someone else's comment changes nothing, and a newer review of the head
    without the line replaces an older one with it.
  - A line of the review counts when the token is the first word on it,
    whatever marks or numbers come before it: a quote, a bullet, a heading,
    numbered items at any depth, emphasis, a code span or a date. It counts wherever it stands, and an
    example in a code block counts too and asks for a person's merge as
    well. The token after another word does not count. `gates` reads no
    Markdown structure here, so none can hide a real line.
  - Every comment under a counted review's url is read, so a listing that
    repeats a url cannot swap the counted text for another.
  - The line only tightens: a pending or not-ready answer stays as it is,
    with `owner_risk` still reported. A counted review whose text cannot be
    found makes the reviews check `pending`, never "no line"; the lines
    already read are still reported. A comment that came without a value
    the review selection reads also makes the check `pending`, since a
    newer review could be lost that way: no body or an empty one, a
    creation or edit time that is not a time, no author, or on GitHub no
    author association where a review is trusted by it. The check stays
    `not_ready` only where even every such comment could not make up the
    required count. If a retry reads the same, a person has the comment
    re-posted, or removed, in the shape the forge documents.
- `OWNER-ROUNDS: <n> for <the unsafe state>`. Each such line in the pull
  request's comments is reported in `owner_rounds` with its author,
  `source`, `rounds` and `state`. It counts only where it starts a line,
  unquoted, with an optional bullet or bold, outside a closed fenced block;
  what follows its first marker must be `<n> for <state>`, with a count of
  at most nine digits, and the state is reported as written. A line that cannot
  be read never ends the report: it reads `malformed` or `unknown`. Its
  `status`:
  - `counted`: from the repository's OWNER on GitHub (author association
    `OWNER`), or, on any forge, from an account the "Scope owners" line of
    the review guide on the base branch names;
  - `not_binding`: from any other account, named in `detail`; a line in a
    formal pull-request review is never counted, because the gates never
    count a formal review;
  - `unknown`: the guide could not be read;
  - `malformed`: not of that form.

  The guide is read only when a line needs it. The rounds bind the
  reviewer: they never change `status` or the exit code.

A pull request without either line reads as it did before `gates` read them.

`change_identity` is `verify-delivery`'s patch identity (a SHA-256 over the
diff's file headers and hunk lines, context included). It is not a
`git patch-id` and is never compared with one; it is the stricter of the two,
so where they disagree the head is not ready and a re-review settles it. On
Gitea the compare diff needs Gitea 1.27 (`?output=diff`); an older Gitea
gives `unknown` for a review of an older head: re-review at the current head,
or name a local clone with `--repo DIR`. Where the forge gives no diff, git
computes both identities in that clone (each head against its merge base with
the base tip) and the review says `identity_source: git`; where the forge gives
the diff, `--repo` is not used and the source is `forge`. The clone's local
state cannot change the answer: the caller's `GIT_*` environment, system and
global configuration, replace refs, grafts and the commit-graph are not used,
and every diff option the clone's own configuration could change is fixed,
submodule changes included. Nothing is fetched. With git 2.46 or later lazy
fetching is off, so a partial clone that lacks an object of the change gives
`unknown`. Below git 2.46, the check refuses a clone with partial-clone or
promisor settings, because support varies by patch release: such a clone
gives `unknown`, whatever the setting's value (a full clone with
`promisor = false` included: use git 2.46 or later). A
shallow clone gives `unknown` too (it has no real merge base), and so does a
commit the clone lacks ("fetch it").

### merge-check

Exactly the document and exit code `verify-delivery` produces for the same
options, with the required reviews taken from the project's review gates
record (above): use it after the merge, before recording the pull request as
delivered. Under an unknown record it stops with exit 7 and gives no verdict. That includes `--ci-repaired-by SHA` and its verdict
`confirmed_after_repair` (exit 0), passed through unchanged.

### post-review

Posts the review in `--body-file` (UTF-8, posted exactly as it is) as one new
comment on the pull request, and only when the delivery check will read it.
Write the review to a file, run this, and never post it any other way. Every
check runs before anything is written, and each one is reported in `checks`
with the `line` it failed on:

- `header`: line 1 is the header of the review named by `--post-as` (default
  `local`), as the delivery check's pattern for it reads it: for the default,
  `[oh-code-review (high) review]`, `[oh-code-review high]` (or `max`,
  `ultra`) or `[oh-code-review review]`, then `reviewed at head` and the full
  40-digit SHA. An abbreviated SHA or another layout fails.
- `verdict`: exactly one line `VERDICT`, and the next non-blank line holds only
  `READY_FOR_HUMAN_MERGE`, `RETURN_TO_IMPLEMENTATION` or `REVIEW_COULD_NOT_RUN`.
  A line such as `VERDICT: READY_FOR_HUMAN_MERGE` or `**VERDICT:**` fails with
  its line number, and a READY verdict must also match `--verdict-pattern`.
- `attribution`: a line `Review: oh-code-review (<level>) via <client>`, at the
  header's level when the header names one.
- `session_links`: no link into an agent's session or conversation
  (claude.ai, chatgpt.com).
- `private_words`: no word of the machine's private-word file appears (see
  "Private words" below). It applies by default whenever the forge's API host
  is not listed in the private-hosts file; with no word file, or for a private
  host, the check passes with a `note` that says which. Only the line number
  is reported, never the word or the line.
- `deny_file`: no entry of `--deny-file` appears (one entry per line; blank
  lines and `#` lines are skipped; it has no `!` lines). An entry is a
  fragment: matched as text in any case, also inside a longer word, so a
  token prefix or a fragment of a host still matches. A line starting with
  `=` is a whole-word entry instead, matched as the word file matches (see
  "Private words": `_` counts as a letter, and only ASCII letters and
  digits and four characters equal to one of them in another case bound a
  word), for a short entry that would otherwise refuse ordinary
  words that contain it. A line starting with `\=` is a fragment that
  begins with `=`; an entry that began with `=` before this rule is
  written that way to stay a fragment. A refusal says whether a fragment entry or a whole-word
  entry matched, so the author knows whether a longer word can be the
  cause; it adds to the word file, applies on a private host too, and never
  shows an entry or the line.
- `size`: at most 65536 characters.
- `state`: the pull request is open. A review posted after the merge is
  ignored by the delivery check, so it is refused.
- `head`: the header's SHA is the pull request's current head.

| `outcome` | When | Exit |
| --- | --- | --- |
| `posted` | every check passed and the comment was created; `comment.url` | 0 |
| `dry_run` | `--dry-run`: every check passed, nothing was posted | 0 |
| `refused` | a check failed; nothing was posted | 3 |
| `error` | the forge refused the comment or did not answer | 2 (token) or 4 |

The comment is never retried: when the forge does not answer, it may or may
not have been posted, and the error says to look at the pull request first. A
review that needs a correction is a new comment naming the head, never an edit.
Posting needs a token that may comment (the credential rules below);
`--anonymous` works only with `--dry-run`.

## Credentials

The first rule that applies gives the token:

1. `--anonymous`: none. Neither the GitHub CLI nor Git's credential helper
   is asked.
2. `--token-env VAR`: the file named by `VAR`.
3. The forge's default variable, when set: `GITHUB_TOKEN_FILE`,
   `GITEA_TOKEN_FILE` or `GITLAB_TOKEN_FILE`, each naming a token file.
4. GitHub only: `gh auth token --hostname HOST`, for the host the API base
   belongs to (`https://api.github.com` is `github.com`,
   `https://HOST/api/v3` is `HOST`). A pull request URL must name that same
   host, or nothing is read. `gh` runs once, without a shell and with a
   timeout, and without `GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN`,
   `GITHUB_ENTERPRISE_TOKEN` and `GH_HOST` in its environment, so only a login
   stored for that host is used. To use a token from the environment, write it
   to a file and pass it by rule 2 or 3.
5. Gitea and GitLab: Git's credential helper, for the API base's host and
   the `--forge-user` given, exactly as `verify-delivery` reads it (one
   `git credential fill`, no shell, a timeout, no prompt).

So the usual setup stores the token once: on GitHub with `gh auth login`, on
Gitea and GitLab in the platform's credential store that `git push` over
https uses. Rules 2 and 3 remain for a token that lives in a file. With no
source, the script stops with a usage error that names them. The token is
kept in memory, sent only to the API base's origin (no redirect is followed, and no
next-page link to another host), and masked in the output.

### check-links

Reads, before a push, the text that becomes a git artifact for a link into
an agent's session or conversation: the messages of the commits in each
`--commits` range (as `git log` takes it, for example `origin/main..HEAD`,
run in the current directory) and each `--file` (UTF-8, such as a pull
request description). A line counts when it holds a session or conversation
URL of an agent client (the pattern `post-review` refuses) or starts with the
`Claude-Session:` trailer. A plain `Co-Authored-By:` line passes, and so does
the client's footer link to its own product page.
It needs no forge, token or pull request. Each hit is reported in `hits` by
its source (`commit <sha>` or `file <path>`) and line, never by its text.
`outcome` is `clean` (exit 0) or `refused` (exit 3). No `--commits` and no
`--file`, a range that starts with `-`, a range git does not know, or an
unreadable file is a usage error (exit 2). A commit in the ranges whose push
skipped the pre-push review gate is listed in `skips` (head, reason, time);
it does not change the outcome, and the next review names it.

### The pre-push review gate

Makes git refuse a push whose head has no clean pre-push review recorded, so
the order "review, then push" no longer rests on memory alone. It needs no
forge, token or pull request, and nothing it writes is committed or pushed.

- **`install-hook`** writes `pre-push` into the hooks directory git uses for
  the repository (`--repo`, default the current one), `core.hooksPath`
  included. The hook names this Python and this script by absolute path, so
  it runs where git's own shell has no `python3`, as on Windows. It never
  replaces a pre-push hook it did not write: it refuses and names the file.
  A `core.hooksPath` from the global or system git configuration serves
  every repository of the machine, so the hook goes there only with
  `--shared-hooks-path`. Run it again after the skill moved; if the script
  is gone, the hook refuses every push and says how to reinstall or remove
  it.
- **`uninstall-hook`** removes only the hook `install-hook` wrote.
- **`record-review --head SHA --level LEVEL --verdict clean|blocker
  --review-file FILE`** is the last step of the pre-push review. Run it only
  after the review's result is written out in the session, and as a command of
  its own: never chained with another command, the push included. First write
  the result to a file, in the review format of `oh-code-review`, outside the
  repository or at a path git ignores:

      [oh-code-review (medium) review] reviewed at head <full SHA>
      ... the findings ...

      VERDICT
      READY_FOR_HUMAN_MERGE

      Review: oh-code-review (medium) via <client>, head <full SHA>, READY_FOR_HUMAN_MERGE

  It records nothing unless line 1 of the file is this header (at any level)
  and names the commit by its full SHA, a level the header names is `--level`,
  and the file's one `VERDICT` and its last line agree with `--verdict`:
  `READY_FOR_HUMAN_MERGE` for `clean`, `RETURN_TO_IMPLEMENTATION` for
  `blocker`. `VERDICT` begins its line after a blank line, the verdict begins
  the next line that is not blank, and no line after them begins with a code
  fence, so put every fenced block before `VERDICT`. The last line is the
  attribution at the level given with `--level`, and it names the same commit
  by its full SHA and the verdict once more: it shows that the review was
  finished, and what it decided on which commit, whatever the file quotes or
  was joined with. A file recorded as `clean` holds neither
  `RETURN_TO_IMPLEMENTATION` nor `REVIEW_COULD_NOT_RUN` at any place, in any
  layout or as plain words. A file that fails is refused with exit 3 and the
  reason, and an earlier record of the commit stays as it was.

  It writes `<sha>.json` under
  `aiskills/pre-push/` in the repository's common git directory, which every
  worktree shares and `git status` never shows. The record binds to one
  commit: after an amend, a rebase or an update from the base, the new head
  is reviewed and recorded again. An agent writes and records its own review,
  so the record shows that a written review of the commit existed, not that
  the review was done well.
- **`pre-push REMOTE [URL]`** is what the hook runs, with git's lines on
  stdin. For each pushed branch whose head adds commits the remote lacks,
  the head needs a record at level medium or above with the verdict
  `clean`, and the new commits' messages must carry no session link (as
  `check-links`). On a public remote, nothing new may hold a private word
  (see "Private words" below). That covers each pushed ref's name, a tag's
  message, the new commits' messages, their added lines and their added
  paths. Deletions, tags and pushes that add no commit (a new branch at a
  commit the remote holds) need no review record. A tag is still read: the
  commits it adds for session links, and it is checked for words. A refusal for a missing review names the head and the
  `record-review` command, with the review file to fill in; a refusal for a word names the commit and its
  place. Exit 0 lets the push go, 3 refuses it.

**The one-time skip is a person's, never an agent's.**
`AISKILLS_PRE_PUSH_SKIP="<reason>" git push ...` lets that one push through
without a record. The hook prints `pre-push review gate SKIPPED for <sha>:
<reason>` and writes `<sha>.skip.json`, which later `pre-push` and
`check-links` runs over that commit report, so the next review names it.
Give the variable inline on the push, never `export` it: an exported value
would skip every later push from that shell. An empty value skips nothing,
and a session link is refused even then. The skip also lets a private word
through. The record names the checks it covered, `"checks": ["review",
"private-words"]` or one of them, and the line printed ends with them. A
reason that holds a private word skips nothing, because the record would
carry it. `git push --no-verify` bypasses every hook without a trace; it is
not a supported way past the gate.

### Private words

Names of a person's own deployment (hosts, machines, groups, users) must not
reach a public repository. A list of them cannot live in the repository
itself, so it lives on the machine. Two files, both outside every repository
and never created or read by an installer:

- **The private-word file** says what must not be written: `$AISKILLS_PRIVATE_WORDS`,
  else `private-words` in the aiskills configuration directory
  (`$XDG_CONFIG_HOME/aiskills`, default `~/.config/aiskills`; on Windows
  `%APPDATA%\aiskills`).
- **The private-hosts file** says where the words may be written:
  `$AISKILLS_PRIVATE_HOSTS`, else `private-hosts` in the same directory.
  Each line is a host, and an entry also covers its subdomains.

Every other remote counts as public: an unknown host, a URL that does not
parse, a local path, and a push to a bare URL. The hook decides by the URL
git hands it as its second argument, the real destination. With a
`url.<base>.insteadOf` rewrite, git passes the alias as the first argument
and the rewritten URL as the second, so the check follows where the push
goes, not what was typed.

Both files are UTF-8, one entry per line. Blank lines and lines starting
with `#` are skipped. In the word file, a line starting with `!` is an
allowed literal: a match that lies wholly inside it is no hit. That suits a
reviewer's public attribution link whose host shares a private name. An
entry is matched literally (never as a regular expression), in any case, as
a whole word: at an edge of the entry that is an ASCII letter, a digit or
`_`, the neighbouring character may not be one of those, nor one of the
four characters that equal one of them in another case (`İ`, `ı`, `ſ`
and the Kelvin sign, U+212A). So `group-<word>`,
`<word>/cli` and `"<word>"` match, while a longer word that merely contains
the entry does not. An edge that is punctuation is not bounded: an entry
`<dir>/` matches `<dir>/sub/file`, and an entry `.<domain>` matches
`git.<domain>`. Choose entries that are not ordinary words, or every
sentence that uses one is refused.

The word file does not catch a word inside a longer word: that keeps it
from refusing ordinary text that merely contains an entry. `post-review
--deny-file` keeps its released substring matching for an unmarked entry,
for entries such as a token prefix that are meant to match inside longer
text; an entry there that starts with `=` matches as a whole word, as here.

**No output ever holds a word, nor the line it stands in.** A hit is reported
by commit and place: `message line N`, `<path>:<line>`, or `path #N` when the
path itself holds a word, and a ref's name that holds a word is replaced by
`#N`, also on a private host. Every command that reads the file also passes
all it prints through a last scrub that replaces any match with `<private>`
(`check-words --words` scrubs with the file it names too). A record file this
tool writes never holds a word.

Without a word file the check is off: the hook and `check-words` say so in
one line and pass.

`check-words` runs the same check by hand. `--commits RANGE` reads commits
as the hook does, and `--tree [DIR]` reads the tracked files of a checkout,
for a sweep before the hook was installed. Binary files are checked by
path only and counted in `binary_files_not_read`. A diff is read as a
stream, so its size has no limit. `outcome` is `clean` (exit 0), `refused`
(exit 3) or `off` (exit 0, no word file).

What the check does not do:
- It does not read history already pushed: a commit a remote-tracking branch
  holds is not read again. Removing a word means a new commit, and the
  removed line is no hit.
- It does not read text typed into a forge's web pages, issues or comments,
  except a review posted with `post-review`.
- It is no protection against a determined author: a word split across
  lines, encoded, or in a binary file passes. It catches the slip, not the
  intent, and does not replace the review rule.

## Exit codes

| Command | 0 | 3 | 4 | 2 |
| --- | --- | --- | --- | --- |
| `wait-review` | review found | failed, moved, closed, merged | timeout | usage error |
| `request-review` | the label added and a review found, or would add (`--dry-run`) | refused; or the label added and the wait failed, moved, closed, merged | the write failed or its answer was lost; or the label added and the wait timed out | usage error, or the token may not label |
| `gates` | ready | not ready | pending | usage error |
| `merge-check` | confirmed, or confirmed after repair (`--ci-repaired-by`) | not confirmed | pending | usage error |
| `post-review` | posted, or would post (`--dry-run`) | refused | the forge refused or did not answer | usage error, or the token may not comment |
| `check-links` | clean | a session link found | (none) | usage error |
| `check-words` | clean, or off (no word file) | a private word found | (none) | usage error (no input, an unreadable word file) |
| `record-review` | recorded | refused: the file is not the written review of that commit | (none) | usage error (no `--review-file`, an unreadable file, not a commit of the repository) |
| `pre-push` | the push may go | refused: a head without a clean record, a session link, or a private word on a public remote | (none) | usage error |
| `install-hook`, `uninstall-hook` | installed, updated, removed, or absent | refused: a hook it did not write, or a shared hooks path without the flag | (none) | usage error |

`request-review`, `wait-review`, `gates` and `merge-check` also exit 7
(`policy_unknown`) when the project's review gates record does not say
whether an external review is done. Stop and ask a person; never retry with
`--external-review none`.

`gates` has two more: exit 5 (`person_merge_only`) when the head is otherwise
ready but a counted review carries an `OWNER-RISK:` line. No merge follows
from it by itself; it is where the session asks the person. Exit 6
(`scope_decision`) when a review of the head returned it for a scope change
only (a `SCOPE-DECISION:` line): no code is asked for, and an account that
binds confirms the narrowing in a comment.
