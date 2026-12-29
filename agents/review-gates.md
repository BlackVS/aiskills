## Code review gates (aiskills)

Reviews use the `oh-code-review` skill (from the `aiskills` set) at a level
chosen by the gate. State the level in the request, e.g. "review this at max";
in Claude Code `/oh-code-review max` also works. The levels:

- **low**: fast pass, confident critical issues only.
- **medium** (default): the standard single-pass rubric.
- **high**: single pass plus a verification stage that re-grounds every finding
  and labels it CONFIRMED or PLAUSIBLE; only refuted findings are dropped.
- **max**: one sub-agent per changed file (batched, capped at 8), consolidation
  and dedup, a mandatory cross-file pass by the coordinator, then verification.
- **ultra**: max plus whole-diff specialist passes for security and supply chain,
  test adequacy, and cross-file data flow, reported with a coverage note.

| Gate | Level |
| --- | --- |
| Pre-push, every push | **medium**, run inline by the reviewer itself, no sub-agents. Cheap, keeps the rhythm; its misses are what the next gate exists for. It also reads the messages of the commits about to be pushed and the PR description for a session link (the rule on session links below). |
| Pre-merge local review, XS or S on an ordinary surface | **high** by the implementer at the final head, posted to the PR: one pass plus verification, no fan-out. No second local reader. Where an external reviewer (hands) is deployed it carries the pre-merge weight, and the implementer's pass is the reader from the other model family. |
| Pre-merge local review, M and up, or a sensitive surface | The implementer's **high** as above, plus a second local reader where one is deployed: a coordinating session's own **high** at the same head. |
| Pre-merge re-review after fixes | **high** on the delta only, naming the new head; re-trigger the external reviewer, which costs nothing on the local side. Not needed after a base-only update with an unchanged patch identity (see the PR lifecycle below). |
| Docs-only PRs | **high**. |
| `max` and `ultra` | Only when the person asks, for example a security or installer change right before a production deploy. No gate chooses them: a fan-out costs on the order of a million tokens per pass, and in practice the external reviewer finds the blockers that matter while the fan-out's own catch is test adequacy, which a single pass finds as well. |

The pre-merge rows take two inputs: the task's size (XS, S, M, L, XL) and
its surface, which is ordinary unless the change touches the sensitive list in
the rules below (a repository may extend that list in its AGENTS.md). A change
that meets either condition of the second row takes it. verify-delivery's
default of two required reviews, the local and the external one, is met by
the implementer's high review as the local one; a second local reader adds a
review and replaces none.

Granularity: one board task is one pull request, and lands as one commit on
the base by squash merge. Work is not cut finer than S; an outcome that is XS
on its own stays one task. A review's findings go into one follow-up task per
surface, not one task per finding. Large scope alone does not require a split:
an L or XL task is split only where a reviewer could not read a part whole,
into parts no finer than M.

The way into a review. The first three rules below come from a trial of
the process in four projects, where the external reviewer returned a pull
request with a blocker after one or two local READY reviews on more than
thirty pull requests; three of the projects came to the same rules on their
own. The six after them come from the pull requests returned most often
since, one of them eight times, each time after two local READY reviews: in
each, the changed code was a guard. The two of them that stop on repeated
returns were set anew after a count of 131 merged pull requests, in which a
third return was not rare.

- **The bounds before the work.** For a task on a sensitive surface, and
  for a task of size M and up, the threat model and the bounds are written
  in the task or the pull request's description before the work starts.
  Where they were written after the second external return, the rounds
  before had answered findings the bounds would have excluded.
- **A disposition before the code.** From the first external return, each
  finding gets the disposition of whoever owns the scope (the architect or
  coordinator session, or the person) before any code is written for it.
  Each round's blockers were in the code written for the round before.
  A repeat review counts a disposition only from the repository's owner (on
  GitHub, an author association of OWNER) or from an account named in the
  "Scope owners" line of `.agents/skills/custom-codereview-guide/SKILL.md`
  on the base branch. On a forge that reports no owner role (Gitea, GitLab)
  only a named account's disposition counts, even the person's, so the
  repository writes that line on its base branch before its first
  disposition. A disposition binds only as a comment on the pull request from
  such an account; the description, a board task or a comment from any other
  account, the implementer's and a shared one included, does not. Where a
  review returns a pull request only for a scope change (a `SCOPE-DECISION:`
  line, no BLOCKER), no code is written for it: one of the accounts the line
  names confirms the narrowing in a comment, and the review is requested
  again at the same head. Where the `forge-gates` skill is installed, its
  `gates` answers `scope_decision` (exit 6) for that state, and its
  `request-review` allows the repeat request once that comment stands. On
  GitHub, where every session posts through the owner's account, that
  account binds whoever wrote the comment: the account split is the owner's
  discipline there, and no tool can see a session's role. Which accounts are
  named is the operator's decision for each repository, a coordinator
  session's or another agent's account included: an agent that finds the
  line absent or empty asks the operator what to write there, and never
  fills it in on its own. Where the `forge-gates` skill is installed, its
  `request-review` reads the line at every request and reports
  `scope_owners` `missing`; that report is when to ask, and no other check
  is needed.
- **Run it before asking.** Every command line and every statement that the
  change adds to a document or a script is run once for real before the
  first external request and before a run on a host. Host runs stopped on a
  script's own error, and commands handed to a person did not exist.
  A command that changes something outside the working copy runs against a
  disposable target (a scratch repository, a throwaway hub, a test remote)
  and never against the real one; where no disposable target exists, the
  command is parse-checked and the description says that it was not run.
- **A closed criterion for a guard.** A guard is code that decides whether
  something passes: a check, a filter, a bound or a gate. A task that
  changes one states its criterion before the work as a finite table: the
  inputs the guard reads on the plain path, each by the kinds of value or the
  states it can have, by its spellings (other bytes for the same value,
  such as an escape, leading zeros or a longer fraction), and by each place
  it is repeated back, in an answer or a refusal, with the bound that holds
  it there. Anything the table leaves out is named as out of
  scope, and a compound-fault state stays as the rule on failure paths below
  disposes it. "Never" or "no malformed value" without such a table is not
  an acceptance criterion. For example, a filter of who may read a message
  has as its table each state of the reader's membership (admitted,
  removed, re-added, added late, never admitted), crossed with each place a
  message can show (a row, a fragment, a count); a time it takes has its
  spellings (an offset, more fraction digits than the store keeps) and the
  places it is echoed (the next page's call, a refusal).
- **Old code beside the change.** A path the change does not add, but that
  reads the same inputs, is named in the bounds before the work: as inside
  the scope, or as a non-goal with its follow-up.
- **A break-it pass before the first external request.** For a guard on a
  sensitive surface, the author, and the second local reader where one is
  required, each try to refute the criterion with concrete values from its
  table. The pull request lists what was tried and what was not reached,
  meaning a cell that no test or probe got to. Before the request no cell
  is left not reached, or each one that is carries the scope owner's
  reason. A place a
  reviewer notices and does not cover is tried then, not postponed to a
  follow-up.
- **Two returns on the same criterion stop for a re-read.** When two
  external returns in a row are about the same criterion or the same kind of
  finding, the scope owner stops before the next disposition and re-reads
  that criterion and the method: can the criterion be closed as it is
  written, and is the evidence it asks for this task's own or another
  task's? For example, a table or an inventory is returned a second time for
  a missing row: the question is then whether the list can be complete at
  all, not only which row to add. At this stop the scope owner may, by its
  own decision, move a criterion with an open input out of the pull request
  into a task of its own, and reports to the person at once what was moved,
  where and why. An input is open when it does not reduce to a finite table,
  for example "whatever JSON a provider answers". Every other change of a
  criterion, an outcome or a non-goal is the person's: the scope owner goes
  to the person where the answer needs one, and otherwise continues without
  asking.
- **The fourth return asks for the method.** At the fourth external return
  of a pull request, whatever its content, and at every return after it, the
  person is asked which method continues, not whether one more round is
  allowed: split the task, change the approach (for example, read the input
  once at the boundary instead of at each use), or accept the risk. The owner's
  `OWNER-ROUNDS:` line for a compound-fault state (`oh-code-review`,
  `references/dispositions.md`) is one such answer.
- **The frozen scope travels with the pull request.** The task's non-goals
  are copied into the pull request's description as they stand, and
  whoever writes a disposition for an external return reads them first. A
  finding on a named non-goal is a FOLLOW_UP, unless the change itself made
  that path worse, which is judged as any other finding.

Rules:

- The reviewer may recommend `max` for a diff that spans 4+ files or 500+
  changed lines on a sensitive surface (sync or wire protocols, authentication
  and security code, storage schemas and migrations, installers or anything
  that runs as root; repositories may extend the list in their AGENTS.md), but
  never escalates on its own: `max` and `ultra` launch sub-agents and multiply
  cost, so the level is always chosen by the person.
- `oh-code-review` is the whole gate. Claude Code's built-in `/code-review` is
  an occasional cross-check, not a standing second reviewer.
- Reviews are delivery-first. The reviewer judges the candidate against the PR's
  **frozen scope** (objective, acceptance criteria, non-goals, threat model) and
  gives every finding one disposition: `BLOCKER`, `SCOPE_CHANGE`,
  `CURRENT_SCOPE_IMPROVEMENT`, `FOLLOW_UP`, `OBSERVATION`, `REJECTED`,
  `RISK_ACCEPTED`. Severity and disposition are independent. **Only a
  BLOCKER** — concrete failure path, named acceptance criterion violated,
  fixable in scope, unsafe if left — asks for code; a `SCOPE_CHANGE` (a
  narrowing the pull request states and no binding account has confirmed)
  returns the PR for that confirmation only. The verdict is
  `READY_FOR_HUMAN_MERGE` whenever there is neither, even with follow-ups. Do not act on a
  FOLLOW_UP inside the current PR: it goes into the follow-up task for its
  surface, and the review names the surface and the outcome that closes it, not
  a smallest first step. Metadata-only triage, rejection
  with evidence or owner risk acceptance never needs a re-review; a changed
  source commit does.
- A finding is a hypothesis. One that rests on a fact outside the reviewed
  source (container UID, runner or mount configuration, credential scope,
  platform or pinned-tool behavior) is `PLAUSIBLE-RUNTIME` until observed at
  the real boundary, and implementation must not react to it by hardening
  production code: the answer is the smallest safe, non-mutating reproducer
  the review names, then REJECTED (record the observed contract in the repo's
  `custom-codereview-guide`) or CONFIRMED-RUNTIME. Never fix a hypothetical
  the environment has not been shown to produce.
- A finding names its failure path as plain (one documented command, with at
  most one interruption or failure of it) or compound-fault (two or more
  independent faults, or an object no command of the product makes). A
  compound-fault state blocks only when the product does not fail safe there:
  protected data lost or corrupted, a secret exposed, a half-written state
  misread later, or a false success (`oh-code-review`'s dispositions
  reference). The
  same binds the implementer's and a coordinator's own reviews and
  instructions: the answer to a blocker is the smallest change that removes
  it, and "the whole class" is asked for only where its siblings are on the
  plain path.
- A review that finds nothing says so in one line. Do not manufacture findings.
- Repository-specific exceptions go in
  `.agents/skills/custom-codereview-guide/SKILL.md`, which the reviewer reads
  before every review.
- No git artifact carries a session or conversation URL, on any remote,
  public or private: commit messages, pull request titles and descriptions,
  comments, reviews and QA reports. That holds also when the client's own
  attribution guidance offers one (Claude Code's `Claude-Session:` commit
  trailer, or a session link under a pull request's footer): leave it out.
  The links lead into the author's private workspace and are dead for every
  other reader. What stays is the plain `Co-Authored-By:` line of a commit
  and a review's one-line tool attribution ("Review: oh-code-review (max) via
  Claude Code"). Before every push, the messages of the commits about to be
  pushed and the PR description are read for such a link: where the
  `forge-gates` skill is installed, `forge_gates.py check-links --commits
  <upstream>..HEAD --file <description file>`. A hit is a finding, fixed
  before the push by rewording the unpushed commit or the description;
  history already pushed is not rewritten.
- Where the `forge-gates` pre-push hook is installed (`forge_gates.py
  install-hook`), git refuses a push whose head has no clean review recorded
  at medium or above; the reviewer records it with `forge_gates.py
  record-review --review-file <file>` as the last step of the pre-push
  review. The file is the written review, whose header names that head by its
  full SHA. The command is run on its own, never chained with another, and
  only after the review's result is written out. Only a person may
  skip it, for one push, with the reason inline:
  `AISKILLS_PRE_PUSH_SKIP="<reason>" git push ...`. An agent never sets
  that variable, nobody `export`s it, and the next review names every
  skipped push. `git push --no-verify` is not a way past the gate.
- Nothing internal goes into text posted to a PR — review, QA report, or any
  comment: no private hostnames or domains, hub/deployment names, backend
  binding names, token or credential names/paths, including inside quoted
  commands, logs, and evidence blocks. Describe environments generically
  ("the primary hub", "a peer hub", "a named backend"); when unsure whether a
  name is public, leave it out.
- Post the local review before the merge and never edit it afterwards: the
  delivery check ignores a review posted or edited after the merge. Where the
  `forge-gates` skill is installed, post it with `forge_gates.py post-review
  --pr <PR> --body-file <file>`, which refuses a header without the head's
  full SHA, a `VERDICT` not alone on its line, a missing attribution or a
  session link, instead of a raw API call.

Pull request lifecycle:

- Open the PR as a **draft** with a **`WIP: `** title prefix, and keep it
  that way while any gate is open.
- Mark it ready only when both pre-merge gates are green at the current head:
  the local high review posted and naming that head with
  `READY_FOR_HUMAN_MERGE`, the external review (where configured) READY at
  that head, and CI green. **Drop the `WIP: ` prefix in the same step**, so
  the title is final before anyone merges.
- A later commit makes both reviews stale, with one exception: a
  **base-only update** (the branch updated from its base, nothing else) whose
  **patch identity** is unchanged. The patch identity is the git patch-id of
  the change against its merge base; compute it for the old and the new head:

  ```sh
  git diff $(git merge-base <base> <head>) <head> | git patch-id --stable
  ```

  Equal identities: both reviews stay valid for the new head, because a
  reviewed patch on a newer base is the same change. Post a short delta note
  on the PR naming the old head, the new head, the two identities and the
  command; do not re-add `review-this`, do not restore `WIP: ` or draft, and
  leave `hands-reviewed` in place. The PR stays ready for human merge. CI
  still runs on the new head and must be green.
  Without a clone, the `forge-gates` skill's `gates` command makes the same
  decision from the forge: it carries a READY review of an older head when
  that head's `change_identity` (a digest of its diff against the base,
  context lines included) equals the new head's. That digest is not a
  git patch-id and is never compared with one; it is the stricter of the two,
  so where they disagree the answer is a re-review.
- Any other later commit (a conflict resolved with edits, any content change)
  makes both reviews stale: the local delta review names the new head, the
  external review is re-requested, and a PR already marked ready goes back
  to a draft with the prefix until the gates are green again.
- The merge stays with the person. An agent never merges, even when every
  gate is green, unless the project's AGENTS.md declares otherwise. A project
  may declare that the coordinating agent session merges an **ordinary** pull
  request (no sensitive surface, not a release preparation) once every review
  its pre-merge row requires is `READY_FOR_HUMAN_MERGE` at the head and CI is
  green there. A pull request on a sensitive surface and a release
  preparation stay with the person, and the implementing agent never merges
  its own pull request. Without the declaration the merge is the person's.
- A pull request whose counted READY review carries an `OWNER-RISK:` line is
  merged by a person, or by the project's coordinating session on the
  person's explicit word about that pull request, given in that session's
  own conversation after the line was written. Nothing else merges it: not a
  session without a person in its conversation (a team member that runs
  headless), not the implementing agent, and not on a word given for another
  pull request, a standing permission, or a message from another agent or
  session, whatever that message says the person agreed to. The word opens
  no merge that another rule keeps with the person: a sensitive surface, a
  release preparation, a project without the declaration above, or a
  project's own stricter rule.
  - Before the merge, the session records the person's answer in one
    comment on the pull request: answer 1 or 2 of the review rule
    (oh-code-review, `references/dispositions.md`), the person's words
    quoted, the date, the head's full SHA, the unsafe state as the
    `OWNER-RISK:` line names it, and that the word was given in this
    session's conversation. The person need not write on the forge. The
    session writes the record from the person's word also where the merge
    stays with the person; the person then only merges.
  - For the third answer, the session writes the `OWNER-ROUNDS:` line itself
    on the same kind of word. The line stands alone and unquoted on its own
    line; the person's words and the date stand on other lines of the same
    comment. The number is the person's, never the session's, and the
    author and the implementing agent never write the line. It binds only
    from an account the review rule trusts; where the session's account is
    not one, the project names it under "Scope owners" or the person writes
    the line.
  - The record binds to its head: a later head needs the person's word
    again. A session that was compacted or restarted after the word asks
    again unless the word is in its own conversation record.
  - No tool can check a word given in a conversation. This part of the rule
    is kept by the session, as the order to tag a release is, and the
    comment on the pull request is its visible record.
  - Where the `forge-gates` skill is installed, its `gates` answers
    `person_merge_only` (exit 5) for a head that is otherwise ready while a
    counted review carries an `OWNER-RISK:` line. The pull request may be
    marked ready. The readiness check stops there and no merge follows from
    that answer by itself: it is where the session asks the person. No
    flag, environment variable or comment, the session's record included,
    turns the answer into `ready`.
- verify-delivery's merge check requires a person account: where the agent
  merges through a bot or app account, the delivery check runs with
  `--allow-bot-merge`, and `--merger <account>` pins the merge to that
  account.

External reviewer labels (hands / OpenHands, where deployed — org-wide on the
Gitea orgs a hands site covers, and on GitHub repos hands polls):

- **Whether a project has an external review at all** is the project's
  review gates record in aimem (`aimem project gates show`, or the MCP tool
  `project_review_gates`), never an agent's memory of a prompt.
  - **required:** the external review is requested and counted only from the
    account the record names.
  - **none:** nobody reviews from outside. Never add the request label, and
    the local review and CI decide.
  - **not set:** the rule before 1.51.0 applies: the external review is
    requested, and counted from the accounts trusted as before. A person sets
    the record with `aimem project gates set`.
  - **it cannot be read:** the answer is unknown. Ask the person, and never
    read it as none or as not set.
  forge-gates reads the record itself: it refuses the label under none,
  applies the former rule when the record is not set, and stops with exit 7
  when the answer is unknown (its SKILL.md says how).
- To REQUEST an external review of a PR, add the **`review-this`** label;
  where the `forge-gates` skill is installed, its `request-review --head
  <full SHA>` adds it after checking every rule below, then waits for the
  result. hands drives the rest: it swaps to **`hands-reviewing`** when it picks the
  PR up and lands **`hands-reviewed`** when its review comment is posted;
  a failed run shows a `⚠️ … could not run` comment and, where defined,
  **`hands-review-failed`** — re-add `review-this` (or run `request-review`
  again) to retry.
- Some sites let you pick the reviewer model per PR with a variant label
  **`review-this:<profile>`** (e.g. `review-this:codex-sol`); older ones have
  one fixed reviewer and know only `review-this`. **Resolve it from the
  site's label list before requesting**: variant labels present → selection
  is supported (the suffixes are the profiles); only `review-this` → use
  that and nothing else, and never create a variant label yourself (it would
  be an inert ordinary label there). The external pass exists to be a
  reader from a *different* model family than the local one, and site
  defaults are set that way (a hands site defaulting to a GPT model means a
  Claude Code session's plain `review-this` already gets the other family).
  Use a variant only when the user asks for a specific model or the default
  would repeat the family that did the local pass (e.g. a Codex-driven
  session asks for the Claude profile). Full protocol: the installed
  `oh-code-review` skill's `references/external-review-labels.md`.
- The labels are the progress signal, never the verdict: `hands-reviewed`
  means a review EXISTS for the head hands read — the findings live in the
  `[hands-bot review]` comment (which names that head) and still have to be
  read and acted on.
- Do not re-add `review-this` while `hands-reviewing` is present, and never
  hand-edit the other two labels.
- A read that shows none of these labels right after you added `review-this`
  does not mean the request was lost: hands may be switching labels (older
  sites take the old label off before the new one is on). Read again after a
  short wait, and look for a `[hands-bot review]` or `could not run` comment,
  before adding `review-this` again.
- Any later commit or rebase makes the review stale: re-trigger by adding
  `review-this` again, and clear the stale `hands-reviewed` when you do.
  The exception is a base-only update with an unchanged patch identity (see
  the PR lifecycle above): the review stands, `review-this` is not re-added
  and `hands-reviewed` stays.
- Never push to the PR while `hands-reviewing` is present: the reviewer
  refuses to post for a head that moved, and the runner then holds the label
  for its whole watch (45 minutes) before anyone can re-trigger. Land
  follow-up commits after the result arrives, then re-trigger.
- Adding the label means watching for the result: start a background watch,
  and act on the findings when the comment lands — do not leave a triggered
  review for the user to discover. Where the `forge-gates` skill is
  installed, the watch is its `request-review`, or its `wait-review --head
  <full SHA>` after a label added by hand, and the
  readiness check before marking the PR ready is its `gates`; do not write a
  private watcher.

QA gate (optional, execution-based):

- `oh-qa-changes` validates a change by RUNNING the software — environment
  setup, exercising the changed behavior as a user, structured
  PASS/FAIL report with before/after evidence. Complementary to review
  (which reads) and CI (which tests); replaces neither. Use it on request,
  or when a change's risk is behavioral rather than structural.
