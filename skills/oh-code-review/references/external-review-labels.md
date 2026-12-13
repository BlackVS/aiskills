# External review by label (hands / OpenHands)

How to ask a self-hosted OpenHands reviewer ("hands") for an independent
review of a pull request, and how to read what comes back. This is the
protocol side of `oh-code-review`: the reviewer on the other end runs this
same skill at level **high**, from outside your session, on the PR head it
checks out itself.

## Lifecycle

```
review-this  →  hands-reviewing  →  hands-reviewed
 (request)      (in progress)       (review comment posted)
```

1. Add the **`review-this`** label to the PR. Nothing else — no comment, no
   mention. With the `forge-gates` skill installed, `forge_gates.py
   request-review --pr <PR> --head <full SHA>` adds it, once it has checked
   the rules below (open, the head, no request or working label on, no
   review of the head yet, the label defined on the forge), and then waits
   for the result.
2. hands swaps it to **`hands-reviewing`** when it picks the PR up (seconds
   on a webhook-driven site, up to a couple of minutes on a polling one).
3. hands posts ONE comment starting with `[hands-bot review] reviewed at head
   <full-sha>` and lands **`hands-reviewed`**. The comment ends with a signature
   line naming the model that produced it.

Failures are never silent: if the review could not run, a
`⚠️ [hands-bot review] could not run: …` comment appears, the working label
is cleared and, on sites that define it, **`hands-review-failed`** is set —
re-add `review-this` (or run `request-review` again) to retry (it clears
the failure label). A slow review
is not a failure: the receiver waits past its soft deadline while the
conversation is still running, so leave a `hands-reviewing` PR alone.

## What the labels mean (and do not mean)

- The labels are the **progress signal, never the verdict**. `hands-reviewed`
  says a review EXISTS for the head named in the comment; the findings still
  have to be read and acted on.
- Never hand-edit `hands-reviewing` or `hands-reviewed`; hands owns them.
- Do not re-add `review-this` while `hands-reviewing` is present.
- hands puts the new label on before it takes the old one off, so a PR it is
  handling always carries one of its labels. Sites older than 1.33.13 took the
  old label off first, which left a gap of a few seconds with none. A read that
  shows no label right after you added `review-this` does not mean the request
  was lost: read again after a short wait, and look for a `[hands-bot review]`
  or `could not run` comment, before adding `review-this` again. Re-adding in
  that gap made hands review the same head twice.
- Any later commit or rebase makes the review stale: re-trigger by adding
  `review-this` again and clear the stale `hands-reviewed` when you do. The
  reviewer is told to treat a PR with earlier `[hands-bot review]` comments as
  a RE-review (did the previous findings get addressed? what changed?), and
  to read the scope owner's dispositions of them (`dispositions.md`,
  "Repeat reviews").
- A review can ask for something that is not code: a scope change to
  confirm (a `SCOPE-DECISION:` line), a risk to accept or a finding to reject
  with evidence. Then do not push a commit only to move the head. The answer
  is a comment on the pull request from an account whose disposition binds
  (the repository's OWNER on GitHub, or an account the "Scope owners" line of
  the guide names on the base branch). After it, request the review again at
  the same head: `forge_gates.py request-review` allows that once such a
  comment is newer than the review, and says which comment allowed it. A
  comment from any other account, or an edit of the description, does not
  open the repeat request, and the refusal names the account and the
  accounts that do bind.
- The exception is a **base-only update** whose **patch identity** (the git
  patch-id of the change against its merge base) is unchanged:
  `git diff $(git merge-base <base> <head>) <head> | git patch-id --stable`,
  run for the old and the new head. Equal identities keep the review valid
  for the new head, because a reviewed patch on a newer base is the same
  change: post a short delta note naming both heads, both identities and the
  command, do not re-add `review-this`, and leave `hands-reviewed` in place.
  CI still runs on the new head and must be green. Any change to the patch
  itself (a conflict resolved with edits, any content change) is stale as
  above.
- Adding the label means **watching for the result**: start a background
  watch and act on the findings when the comment lands — never leave a
  triggered review for the user to discover. With the `forge-gates` skill
  installed, the watch is `forge_gates.py request-review` (which adds the
  label), or `forge_gates.py wait-review --pr <PR> --head <full SHA>` after
  a label added by hand, run in the background. It reads the forge token from the
  credential store the session already uses (the GitHub CLI's login, or Git's
  credential helper on Gitea and GitLab), and from a token file only when one
  is set; the skill's Credentials section has the order.
- **Matching the comment to the head while waiting:** the comment answers for
  the head you pushed when the SHA it names is a prefix of that head, 7 to 40
  hexadecimal digits, in any case. Never assume a fixed length (a reviewer
  may abbreviate to 7 digits). That match only says the answer arrived. For
  readiness, the gate needs the review to name the head by its **full** SHA
  (on GitHub and Gitea an abbreviation could also name a commit made later to
  share it, so it never counts there); `forge_gates.py gates` applies that
  rule.

## Choosing the reviewer model — only where the site supports it

Some deployments let the requester pick which model reviews, per PR, with a
**variant label** `review-this:<profile>` (e.g. `review-this:codex-sol`);
plain `review-this` then runs that site's default model. Older deployments
have one fixed reviewer and know only `review-this`.

**Resolve this from the site, never from memory:** list the labels of the
org (or repo, on GitHub) before requesting.

- `review-this:<profile>` labels exist → selection is supported; the
  suffixes ARE the available profiles (they are named `<backend>-<model>`,
  e.g. `claude-fable`, `codex-astra`, `codex-sol`, `cc-sol`).
- Only `review-this` exists → the reviewer is fixed; use `review-this` and
  nothing else. Do **not** create a variant label yourself — on a site
  without the feature it is an ordinary label that triggers nothing, and the
  PR sits unreviewed.

When to use a variant, where available: the user asked for a specific model,
or the site default would repeat the model family that did the local pass
(the external review exists to be a *different* reader). Site defaults are
chosen with that in mind — on site A below the default is GPT (`codex-astra`),
so a Claude Code session's plain `review-this` already gets the other family,
while a Codex/GPT-driven session should ask for `review-this:claude-fable`.
Otherwise use plain `review-this`: every review costs a subscription or API
budget, and the default was set on purpose.

The signature line at the end of the review comment names the model that
actually ran (stamped by the site's automation from its configuration, so
it is trustworthy even where the model itself would misreport its identity).

Example sites (the two deployment styles in use; the label list is still the
authority):

| Site | Reviewer selection | Notes |
| --- | --- | --- |
| Site A: `hands` on Agent Canvas (a Gitea org + polled GitHub repos) | yes — `review-this:<profile>`, default `codex-astra` (GPT) | Agent Canvas; profiles = Canvas agent profiles: `claude-fable`, `codex-astra`, `codex-sol`, `cc-sol` |
| Site B: OpenHands classic app + original review hook | no — `review-this` only, fixed model | do not use variant labels there |

## Where it applies

- **Only on a project that has an external review.** The project's review
  gates record in aimem says whether it does: `aimem project gates show`, or
  the MCP tool `project_review_gates`.
  - **required:** request the review here; it counts only from the account
    the record names.
  - **none:** never add the label. Nobody reviews from outside, and a label
    there only waits forever.
  - **not set:** the rule before 1.51.0 applies: request the review, which
    counts from the accounts trusted as before. A person sets the record with
    `aimem project gates set`.
  - **it cannot be read:** the answer is unknown. Ask the person instead of
    labelling, and never read it as none or as not set.
  forge-gates' `request-review` applies the same record: it refuses under
  none, requests the review when the record is not set, and stops with
  exit 7 when the answer is unknown.
- Gitea: org-wide labels; every repo of the org that hands can clone.
- GitHub: only repos hands polls (it cannot receive webhooks from GitHub).
  Labels are per repo; hands creates the full request set (`review-this`
  plus every `review-this:<profile>`, except Canvas's own `default` profile,
  whose model Canvas may change) in each polled repo that has an open PR,
  within one polling interval. So on GitHub a missing variant means
  either the site has not seen the repo yet (open the PR, wait ~2 minutes,
  re-list) or the profile does not exist — not a reason to create it.

## Reading the review

Reviews use this skill's CRITICAL REVIEW OUTPUT FORMAT: taste rating,
CRITICAL ISSUES / IMPROVEMENT OPPORTUNITIES / TESTING GAPS, RISK
ASSESSMENT, VERDICT, KEY INSIGHT — findings tagged [CONFIRMED] /
[PLAUSIBLE] by the verification stage. Treat it as one more reader, not an
oracle: the local pass and the external pass have different blind spots,
which is why the merge gate requires both.
