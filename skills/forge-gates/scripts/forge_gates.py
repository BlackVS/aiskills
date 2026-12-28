#!/usr/bin/env python3
"""Read the review gates of a pull (or merge) request from the forge: wait for the external
reviewer's answer for a head, say whether the current head is ready for a person to merge,
or give verify-delivery's delivery verdict; post the local review once it has the form
verify-delivery reads.

Read-only except post-review and request-review: every other request is an HTTP GET. post-review
creates one comment and never edits one; request-review adds one existing label and removes none;
nothing here pushes or merges.
Standard library only; it imports verify_delivery.py from the sibling verify-delivery skill.

    forge_gates.py wait-review --pr https://github.com/OWNER/REPO/pull/7 --head <40-digit SHA>
    forge_gates.py gates --pr https://github.com/OWNER/REPO/pull/7
    forge_gates.py merge-check --pr https://github.com/OWNER/REPO/pull/7
    forge_gates.py post-review --pr https://github.com/OWNER/REPO/pull/7 --body-file review.md [--dry-run]
    forge_gates.py request-review --pr https://github.com/OWNER/REPO/pull/7 --head <40-digit SHA> [--dry-run]

Prints one JSON document on stdout and one summary line on stderr. Exit codes: gates 0 ready,
3 not ready, 4 pending, 5 ready for a person's merge only (a counted review carries OWNER-RISK:),
6 a scope decision (a review of the head returned it for a scope change only: SCOPE-DECISION:);
wait-review 0 review found, 3 the wait ended otherwise, 4 timeout;
merge-check verify-delivery's; post-review 0 posted (or, with --dry-run, would post), 3
refused, 4 not posted for a forge error; request-review as wait-review once the label is on, 3
refused, 4 the label write failed or its answer was lost, 0 with --dry-run; 2 usage error. request-review,
wait-review, gates and merge-check exit 7 when the project's review gates record does not say whether an
external review is done (stop and ask a person). See SKILL.md.
"""
import base64, copy, datetime, http.client, json, os, pathlib, re, socket, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

sys.dont_write_bytecode = True  # no __pycache__ inside an installed skill
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent.parent / "verify-delivery"))
try:
    import verify_delivery as vd
except ImportError:
    vd = None

EXIT_READY, EXIT_USAGE, EXIT_NOT_READY, EXIT_PENDING = 0, 2, 3, 4
EXIT_PERSON_MERGE = 5  # gates: ready but for a counted review's OWNER-RISK: line; no merge follows by itself
EXIT_SCOPE_DECISION = 6  # gates: a review at the head returned it for a scope change only (SCOPE-DECISION:)
EXIT_POLICY_UNKNOWN = 7  # the project's review gates are unknown: stop and ask a person, never retry with none
COMMANDS = ("wait-review", "request-review", "gates", "merge-check", "post-review", "check-links", "check-words",
            "record-review", "pre-push", "install-hook", "uninstall-hook")
LOCAL = ("check-links", "check-words", "record-review", "pre-push", "install-hook", "uninstall-hook")  # no forge needed
# gh lets these override its stored logins whatever --hostname names: a token for instance A
# would be returned for B. They are removed from the environment gh is run with.
GH_OVERRIDES = {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GH_HOST"}
GH_TIMEOUT = 15
GITEA_DRAFT_PREFIXES = ("WIP:", "[WIP]")  # Gitea's default WORK_IN_PROGRESS_PREFIXES
MIN_INTERVAL = 30
PROFILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")  # a reviewer profile, the suffix of a variant request label
SHA_TOKEN = re.compile(r"(?<![0-9A-Za-z])[0-9a-fA-F]{7,40}(?![0-9A-Za-z])")
# A UUID in its 8-4-4-4-12 form: its first group alone looks like an abbreviated SHA.
UUID = re.compile(r"(?<![0-9A-Za-z-])[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}(?![0-9A-Za-z-])")
VERDICT_WORD = re.compile(r"(?m)^[ \t]*VERDICT[ \t]*\r?\n(?:[ \t]*\r?\n)*[ \t]*([A-Z_]+)")
VERDICTS = ("READY_FOR_HUMAN_MERGE", "RETURN_TO_IMPLEMENTATION", "REVIEW_COULD_NOT_RUN")
VERDICT_LINE = re.compile(r"[ \t]*VERDICT[ \t]*")
# A line that tries to be the verdict in another layout: "VERDICT: X", "**VERDICT:** X", "## VERDICT".
VERDICT_LOOKALIKE = re.compile(r"[ \t>#*_`-]*VERDICT\b")
# The level a header names; "[oh-code-review review]" names none.
LEVEL = re.compile(r"\[oh-code-review(?: \((?P<a>low|medium|high|max|ultra)\) review| (?P<b>low|medium|high|max|ultra))\]")
ATTRIBUTION = re.compile(r"(?m)^Review: oh-code-review \((?P<level>low|medium|high|max|ultra)\) via \S.*$")
# Links into an agent's private workspace: dead for every other reader of a pull request.
SESSION_URL = re.compile(r"https?://(?:[a-z0-9-]+\.)*(?:claude\.ai|chatgpt\.com|chat\.openai\.com)/\S+", re.I)
# The commit trailer a client adds for such a link.
SESSION_TRAILER = re.compile(r"[ \t]*Claude-Session[ \t]*:", re.I)
MAX_BODY = 65536  # characters; GitHub's limit for a comment body
MAX_ANSWER = 1 << 20  # bytes read of the forge's answer to a new comment, which echoes the body


# ---------------------------------------------------------------- credentials

def resolve(args, env, run):
    """verify-delivery's resolve (a token file, else Git's credential helper), except that a
    GitHub token without a token file comes from the GitHub CLI."""
    kind, api_base, _, _, _ = vd.parse_ref(args.pr, args.number, args.forge, args.api_base)
    var = {"github": "GITHUB_TOKEN_FILE", "gitlab": "GITLAB_TOKEN_FILE"}.get(kind, "GITEA_TOKEN_FILE")
    if args.anonymous or args.token_env or env.get(var) or kind != "github":
        return vd.resolve(args, env, run)
    args.anonymous = True  # resolve everything but the token
    try:
        kind, api_base, owner, repo, number, _ = vd.resolve(args, env)
    finally:
        args.anonymous = False
    if not api_base.startswith("https://"):
        raise vd.UsageError("a token is only sent over https: use an https --api-base (or --anonymous)")
    return kind, api_base, owner, repo, number, gh_token(cli_host(api_base, args.pr), env, run)


def cli_host(api_base, pr):
    """The GitHub host a CLI token is asked for: the one the API base belongs to, which a pull
    request URL must name as well."""
    parts = urllib.parse.urlsplit(api_base)
    host, path = parts.netloc.lower(), parts.path.rstrip("/")
    if host == "api.github.com" and not path:
        host = "github.com"
    elif path != "/api/v3":
        raise vd.UsageError("the GitHub CLI is asked for a token only for https://api.github.com or https://HOST/api/v3: "
                            "set GITHUB_TOKEN_FILE, name a token file with --token-env, or pass --anonymous")
    m = re.match(r"^https?://([^/?#]+)/", pr or "")
    if m and m.group(1).lower() != host:
        raise vd.UsageError("the pull request URL and the API base name different hosts, so no automatic token is "
                            "read: give a matching --api-base, or a token file with --token-env")
    return host


def gh_token(host, env, run):
    """The token the GitHub CLI stores for HOST, from one `gh auth token --hostname HOST` with no
    shell, a timeout and the global token overrides removed. Kept in memory only."""
    other = "set GITHUB_TOKEN_FILE, name a token file with --token-env, or pass --anonymous"
    clean = {k: v for k, v in env.items() if k.upper() not in GH_OVERRIDES}
    try:
        r = run(["gh", "auth", "token", "--hostname", host], env=clean, stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=GH_TIMEOUT)
    except FileNotFoundError:
        raise vd.UsageError(f"no token: the GitHub CLI (gh) is not installed; {other}")
    except subprocess.TimeoutExpired:
        raise vd.UsageError(f"no token: the GitHub CLI did not answer within {GH_TIMEOUT} seconds; {other}")
    except OSError:
        raise vd.UsageError(f"no token: the GitHub CLI could not be run; {other}")
    token = (r.stdout or "").strip()
    if r.returncode != 0 or not token or any(c.isspace() for c in token):
        raise vd.UsageError(f"no token: the GitHub CLI has no login for {host} (gh auth login --hostname {host}); {other}")
    return token


# ---------------------------------------------------------------- the pull request before the merge

def read_pull(forge, kind, number):
    """The pull request itself, not verify-delivery's normalised record: {state (open, closed or
    merged), draft (None on Gitea without the field), head, base, title, url, raw}."""
    try:
        if kind == "gitlab":
            pr = forge.mr = vd.Forge.get(forge, f"/merge_requests/{number}")
            state = {"opened": "open", "locked": "open"}.get(pr.get("state"), pr.get("state"))
            # draft, and the deprecated work_in_progress beside it (an older server sends draft null): an
            # absent or null one is left to the other, one of another type makes the flag unreadable
            given = [pr[f] for f in ("draft", "work_in_progress") if pr.get(f) is not None]
            readable = given and all(isinstance(f, bool) for f in given)
            return {"state": state, "draft": any(given) if readable else UNREADABLE,
                    "head": (pr.get("sha") or "").lower(), "base": pr.get("target_branch"),
                    "title": pr.get("title") or "", "url": pr.get("web_url") or "", "raw": pr}
        pr = forge.get(f"/pulls/{number}")
    except vd.NotFound:
        raise vd.UsageError(f"pull request {number} was not found (or the token cannot see it)")
    if "draft" in pr:
        draft = pr["draft"] if isinstance(pr["draft"], bool) else UNREADABLE
    else:  # GitHub always sends the flag; only a Gitea without the field falls back to the title
        draft = UNREADABLE if kind == "github" or vd.text(pr.get("title")) is None else None
    return {"state": "merged" if pr.get("merged") else pr.get("state"),
            "draft": draft,
            "head": ((pr.get("head") or {}).get("sha") or "").lower(), "base": (pr.get("base") or {}).get("ref"),
            "title": pr.get("title") or "", "url": pr.get("html_url") or "", "raw": pr}


def typed_pull(raw, kind):
    """The decision fields of the pull request that gates reads, each of the type the forge
    documents, else vd.Malformed: the state and the base branch, and on GitHub and Gitea the merged
    flag. A value of another type is never read as false or as empty."""
    vd.typed(raw, "state", "text", "the pull request's state")
    if kind == "gitlab":
        vd.typed(raw, "target_branch", "text", "the merge request's target_branch")
        return
    vd.typed(raw, "merged", "boolean", "the pull request's merged flag")
    vd.typed(vd.typed(raw, "base", "object", "the pull request's base"), "ref", "text", "the pull request's base.ref")


# The draft flag the forge gave in a shape it does not document: the draft check is pending.
UNREADABLE = "unreadable"


def draft_state(kind, pr, prefixes):
    """(draft, basis); draft is UNREADABLE when the forge's flag is not a boolean."""
    if pr["draft"] == UNREADABLE:
        if kind == "gitlab":
            if any(pr["raw"].get(f) is not None for f in ("draft", "work_in_progress")):
                return UNREADABLE, "the forge's draft flag is not a boolean (draft, work_in_progress)"
            return UNREADABLE, "the forge sent no draft flag (draft, work_in_progress)"
        if "draft" not in pr["raw"]:
            return UNREADABLE, ("the forge sent no draft flag" if kind == "github"
                                else "the forge sent no draft flag and no title to read one from")
        return UNREADABLE, "the forge's draft flag is not a boolean"
    if pr["draft"] is not None:
        return pr["draft"], "the forge's draft flag"
    title = pr["title"].upper()
    hit = next((p for p in prefixes if title.startswith(p.upper())), None)
    if hit:
        return True, f"the title starts with {hit}"
    return False, "the title has none of the work-in-progress prefixes " + ", ".join(prefixes)


def base_tip(forge, kind, branch):
    """The base branch's current tip SHA."""
    if not isinstance(branch, str) or not branch:
        raise ValueError("the forge does not name the base branch")
    if kind == "gitlab":
        path = "/repository/branches/" + urllib.parse.quote(branch, safe="")
    else:
        path = "/branches/" + urllib.parse.quote(branch, safe="/")
    commit = vd.Forge.get(forge, path).get("commit") or {}
    sha = (commit.get("sha") or commit.get("id") or "").lower()
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError(f"the forge does not give the tip of {branch}")
    return sha


class NoForgeDiff(ValueError):
    """The forge gives no diff to compute a change identity from: with --repo, git computes it."""


def change_identity(forge, kind, tip, sha):
    """verify-delivery's patch_identity of SHA's change against its merge base with TIP."""
    path = f"/compare/{tip}...{sha}" + ("?output=diff" if kind == "gitea" else "")
    try:
        text = forge.diff(path)
    except vd.NotFound:
        raise NoForgeDiff("the forge has no compare diff for it" + (" (Gitea before 1.22)" if kind == "gitea" else ""))
    if kind == "gitea" and text.lstrip().startswith(b"{"):
        raise NoForgeDiff("this Gitea returns no diff from its compare API (?output=diff needs Gitea 1.27 or later)")
    return vd.patch_identity(text)[0]


def review_gate(args, forge, kind, number, pr, items=None):
    """The reviews check: verify-delivery's reading of the reviews at the current head, with a
    READY review of an older head carried over only when its change is the current one's. ITEMS:
    the pull request's comments, when the caller has read them already."""
    head = pr["head"]
    if items is None:
        items = vd.comment_items(forge, number)
    _, short_at_head = vd.head_abbreviations(args, forge, number, head)
    _, reviews, ignored = vd.check_reviews(items, head, None, args.reviews, args.verdict, kind,
                                           args.review_authors, args.trust_any_author, short_at_head)
    identities, tips = {}, []
    # Both identities of a comparison come from one source: the forge, or, where the forge gives no
    # diff and --repo names a clone, git in that clone. The source only ever moves from the forge
    # to git, and every identity is read again from git once it has.
    source = ["forge"]

    def identity(sha):
        key = (source[0], sha)
        if key not in identities:
            try:
                if not tips:
                    tips.append(base_tip(forge, kind, pr["base"]))
                if source[0] == "git":
                    identities[key] = (vd.git_change_identity(args.repo, tips[0], sha), None)
                else:
                    identities[key] = (change_identity(forge, kind, tips[0], sha), None)
            except NoForgeDiff as e:
                if args.repo:
                    source[0] = "git"
                    return identity(sha)
                identities[key] = (None, f"{e}; with a local clone, --repo DIR computes it with git")
            except (vd.Unavailable, ValueError) as e:
                identities[key] = (None, str(e))
            except vd.NotFound:
                identities[key] = (None, f"the base branch {pr['base']} was not found")
        return identities[key]

    for r in reviews:
        if r["status"] != "ready" or r["at_final_head"]:
            continue
        sha = r["sha"]
        if len(sha) < 40:
            r.update(status="not_ready", detail=f"names an older head by the abbreviated SHA {sha}, which cannot be "
                                                "expanded safely: re-review at the current head, naming its full SHA")
            continue
        identity(sha), identity(head)  # the second read may move the source to git
        (reviewed, why), (current, why_current) = identity(sha), identity(head)
        r["identity_source"] = source[0]
        if why or why_current:
            r.update(status="unknown", detail=f"names the older head {sha}, and the change identity could not be read "
                                              f"({why or why_current}): retry, or re-review at the current head")
            continue
        r["change_identity"] = {"reviewed": reviewed, "current": current}
        if reviewed == current:
            r.update(carried_from=sha, detail="the review of an older head carries over: its change is the current head's")
        else:
            r.update(status="stale", detail=f"names the older head {sha}, whose change is not the current head's: "
                                            "re-review at the current head")
    ready = sum(r["status"] == "ready" for r in reviews)
    waiting = sum(r["status"] in ("pending", "unknown") for r in reviews)
    status = ("passed" if ready >= args.required_reviews else "pending" if ready + waiting >= args.required_reviews
              else "failed")
    gate = {"name": "reviews", "status": status, "required": args.required_reviews, "ready": ready,
            "reviews": reviews, "ignored": ignored}
    if tips:
        gate["base_tip"] = tips[0]
    return gate


def ci_gate(args, forge, kind, pr):
    """CI at the head: GitHub's check runs and commit statuses, Gitea's statuses, GitLab's
    merge request pipeline when it ran on the head."""
    head, detail, runs = pr["head"], None, []
    if kind == "gitlab":
        p = pr["raw"].get("head_pipeline")
        if not p:
            detail = "the merge request has no pipeline yet"
        elif (p.get("sha") or "").lower() != head:
            detail = (f"the merge request's pipeline ran on {(p.get('sha') or '')[:12]}, not on the head (a merged-results "
                      "pipeline runs on a commit that combines the branches): no CI result for the head itself")
        else:
            state = p.get("status")
            runs.append({"name": p.get("name") or "pipeline", "id": p.get("id"), "url": p.get("web_url") or "",
                         "state": state, "conclusion": state,
                         "result": "passed" if state in vd.GITLAB_PASS else "pending" if state in vd.GITLAB_PENDING
                         else "failed"})
    else:
        runs = vd.ci_results(kind, head, forge, set())
        if kind == "github":
            # every page: a failed status past the first 100 must not be missed
            for s in forge.pages(f"/commits/{head}/status", key="statuses"):
                state = s.get("state")
                runs.append({"name": s.get("context"), "id": s.get("id"), "url": s.get("target_url") or "",
                             "state": state, "conclusion": state,
                             "result": "passed" if state == "success" else "pending" if state == "pending" else "failed"})
    flaky = set(args.known_flaky)
    for r in runs:
        if r["result"] == "failed" and r["name"] in flaky:
            r["result"] = "failed: known flaky"
    results = {r["result"] for r in runs}
    gate = {"name": "ci", "head_sha": head, "runs": runs}
    if any(r.startswith("failed") for r in results):
        gate["status"] = "failed"
    elif not runs:
        gate.update(status="pending", detail=detail or "no CI results at the head yet")
    elif "pending" in results:
        gate.update(status="pending", detail="CI is still running at the head")
    else:
        gate["status"] = "passed"
    return gate


# The owner's lines of the review rule (oh-code-review, references/dispositions.md).
# OWNER-RISK: counts on any line where the token is the first word, whatever marks or numbers come
# before it (a quote, a bullet, a heading, numbered items at any depth, emphasis, a code span, a date):
# no Markdown structure is read, so none can hide a real line, and an example in a code block counts too. OWNER-ROUNDS:, which is only
# reported, is strict: unquoted, at the start of a line, and not inside a closed fenced block. Each
# pattern is read in linear time on a long line that does not match.
PLAIN_MARKERS = r"^[ \t]*(?:[-*+][ \t]+)?(?:(?:\*\*|__)[ \t]*)?"


class FirstWord:
    """A line whose first word is TOKEN: every character before the first letter (in any script) is
    skipped. Not a regular expression, because Python's has no class for "not a letter", and every
    class short of it left some number or mark (a circled digit, say) able to hide the line."""

    def __init__(self, token):
        self.pattern = token

    def match(self, line):
        for i, ch in enumerate(line):
            if ch.isalpha():
                return line.startswith(self.pattern, i) or None
        return None


OWNER_RISK = FirstWord("OWNER-RISK:")  # lenient: a false match only asks for a person's merge
# lenient too: a false match turns one not-ready answer (exit 3) into another (exit 6), never into ready
SCOPE_DECISION = FirstWord("SCOPE-DECISION:")
OWNER_ROUNDS = re.compile(PLAIN_MARKERS + r"OWNER-ROUNDS:")  # strict: a quote of someone's line is not the line
ROUNDS_FORM = re.compile(r"(?:\*\*|__)?[ \t]*(\d{1,9})[ \t]+for[ \t]+(\S.*)")  # what follows the marker, whole
FENCE = re.compile(r"^(?:[ \t]*>)*[ \t]{0,3}(`{3,}|~{3,})(.*)$")
MAX_LINE = 500  # characters of an owner's line reported


def owner_lines(body, pattern, fences=True):
    """The whole lines of BODY that PATTERN matches. FENCES: leave out the lines of closed fenced
    code blocks (a fence never closed hides nothing); without it every matching line counts. A body
    that is not text has no line."""
    lines = (body if isinstance(body, str) else "").splitlines()
    if not fences:
        return [line.strip() for line in lines if pattern.match(line)]
    found, held, fence = [], [], None
    for line in lines:
        m = FENCE.match(line)
        if fence is None and m:
            fence = m.group(1)
            continue
        if fence is not None:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not m.group(2).strip():
                fence, held = None, []  # closed: the block's lines were code
            elif pattern.match(line):
                held.append(line.strip())
            continue
        if pattern.match(line):
            found.append(line.strip())
    return found + held


def owner_risk(items, gate):
    """(lines, complete): the OWNER-RISK: lines of the reviews GATE counts as READY, with the review
    that holds each. Every comment under a counted review's url is read, so a listing that repeats a
    url can never swap the counted text for another. COMPLETE is False when a counted review's url is
    not text or has no comment among ITEMS: the caller then reads the gates as pending, never as "no
    risk line", and still reports the lines already read."""
    by_url = {}
    for c in items:
        if vd.text(c.get("url")):
            by_url.setdefault(c["url"], []).append(c)
    risks, complete = [], True
    for r in gate["reviews"]:
        if r["status"] != "ready":
            continue
        url = r.get("url")
        found = by_url.get(url) if vd.text(url) else None
        if not found:
            complete = False
            continue
        risks += [{"review": r["review"], "url": url, "author": r.get("author"), "line": line[:MAX_LINE]}
                  for c in found for line in owner_lines(c.get("body"), OWNER_RISK, fences=False)]
    return risks, complete


def rounds_entry(line):
    """The parse of one OWNER-ROUNDS: line: (rounds, state), or None when what follows its first
    marker is not "<n> for <the unsafe state>", with a count of at most nine digits. The whole line
    is parsed, before any shortening, and the state is reported as written."""
    m = OWNER_ROUNDS.match(line)
    form = ROUNDS_FORM.fullmatch(line[m.end():]) if m else None
    if not form:
        return None
    return int(form.group(1)), form.group(2).rstrip()


def owner_rounds(forge, kind, pr, items):
    """The OWNER-ROUNDS: lines of the pull request's comments, oldest first, each with whether it binds
    the reviewer: counted from the repository's OWNER on GitHub or from an account of the Scope
    owners line on the base branch, never from a formal review (the gates never count one).
    Reported only; the guide is read only when a line needs it."""
    decide = binder(forge, kind, pr)
    epoch = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    found = []
    for c in sorted(items, key=lambda c: vd.when(c.get("created_at")) or epoch):
        for line in owner_lines(c.get("body"), OWNER_ROUNDS):
            entry = {"author": c.get("author"), "url": c.get("url"),
                     "source": "formal review" if c.get("formal") else "comment", "line": line[:MAX_LINE]}
            m = rounds_entry(line)
            if m:
                entry.update(rounds=m[0], state=m[1])
                status, why = decide(c)
                entry.update({"status": status, "basis" if status == "counted" else "detail": why})
            else:
                entry.update(status="malformed", detail="not of the form OWNER-ROUNDS: <n> for <the unsafe state>")
            found.append(entry)
    return found


def binder(forge, kind, pr):
    """The one decision of whether a comment's author binds a disposition (oh-code-review's
    dispositions reference, "Repeat reviews"): a function of a comment that answers (status, why),
    status counted (WHY is the basis), not_binding or unknown (WHY says why). On GitHub the
    repository's OWNER binds without the guide; on every forge an account the Scope owners line of
    the guide on the base branch names binds, compared without case (every forge keeps logins
    unique without case). A formal review never binds, and a guide that cannot be read never makes
    a comment bind. The guide is read at most once, and only when a comment needs it; the function's
    GUIDE attribute reads it (entry, names)."""
    cache = []

    def guide():
        if not cache:
            cache.append(read_scope_owners(forge, kind, pr))
        return cache[0]

    def decide(c):
        if c.get("formal"):
            return "not_binding", "a formal review, which the gates never count"
        if kind == "github" and c.get("association") == "OWNER":
            return "counted", "the repository's OWNER"
        entry, names = guide()
        author = vd.text(c.get("author"))
        if entry["status"] == "unknown":
            return "unknown", f"the Scope owners line could not be read: {entry['detail']}"
        if author and author.lower() in names:
            return "counted", f"named in the Scope owners line on {entry['base']}"
        return "not_binding", (f"{author or 'an unknown account'} is not "
                               + ("the repository's OWNER and not " if kind == "github" else "")
                               + f"named in the Scope owners line of the guide on {entry['base']}")

    decide.guide = guide
    return decide


def binders_text(kind, entry):
    """Who binds a disposition here, for a refusal: the repository's OWNER on GitHub, and the
    accounts the Scope owners line on the base branch names, or why it names none."""
    return (("the repository's OWNER or " if kind == "github" else "")
            + f"an account the Scope owners line on {entry['base']} names: {names_of(entry)}")


def names_of(entry):
    """What the Scope owners line names, as a refusal repeats it: the accounts as written, or none
    with the reason."""
    if entry["status"] == "named":
        return entry["accounts"]
    if entry["status"] == "missing":
        return f"none ({entry['found']})"
    return "unknown (the line could not be read)"


def gates(args, forge, kind, owner, repo, number):
    pr = read_pull(forge, kind, number)
    typed_pull(pr["raw"], kind)
    state = {"name": "state", "state": pr["state"], "status": "passed" if pr["state"] == "open" else "failed"}
    if pr["state"] != "open":
        state["detail"] = "already merged" if pr["state"] == "merged" else "closed without merging"
    draft, basis = draft_state(kind, pr, args.draft_prefix or GITEA_DRAFT_PREFIXES)
    items = vd.comment_items(forge, number)
    reviews = review_gate(args, forge, kind, number, pr, items)
    try:
        risks, complete = owner_risk(items, reviews)
        unread = None
    except Exception as e:  # a forge value of a shape the reader did not expect: pending, never "no line"
        risks, complete, unread = [], False, type(e).__name__
    association = vd.by_association(args, kind)
    reasons = vd.unreadable_reasons(items, kind, association)
    status = vd.reviews_after_unreadable(reviews["status"], reviews["ready"], args.required_reviews, reasons,
                                         spare=vd.spare_unreadable(items, kind, association))
    if reasons and status == "pending":
        reviews.update(status="pending", detail=vd.unreadable_detail(reasons[0]))
    elif reviews["status"] != "failed":
        if not complete:
            reviews.update(status="pending", detail="a counted review's text could not be read"
                           + (f" ({unread})" if unread else "") + ": retry")
    scope = scope_reviews(items, reviews, args.required_reviews) if reviews["status"] == "failed" else []
    if scope:
        reviews.update(status="scope_decision", detail="returned for a scope change only (SCOPE-DECISION:): no code "
                                                       "is asked for")
    draft_check = {"name": "draft", "draft": draft, "basis": basis,
                   "status": "pending" if draft == UNREADABLE else "failed" if draft else "passed"}
    if draft == UNREADABLE:
        draft_check["detail"] = f"{basis}: retry"
    checks = [state, draft_check,
              reviews, ci_gate(args, forge, kind, pr)]
    # a pull request returned to implementation is a draft by the lifecycle: the draft does not hide the answer
    statuses = {c["status"] for c in checks if not (scope and c is draft_check)}
    status = ("not_ready" if "failed" in statuses else "scope_decision" if scope else
              "pending" if "pending" in statuses else "ready")
    if status == "ready" and risks:
        status = "person_merge_only"
    doc = {"status": status, "ready": status == "ready",
           "pr": {"forge": kind, "repo": f"{owner}/{repo}", "number": number, "url": pr["url"], "head_sha": pr["head"],
                  "state": pr["state"], "draft": draft, "base_branch": pr["base"]},
           "checks": checks}
    if risks:
        doc["owner_risk"] = risks
    policy = getattr(args, "policy", None)
    if policy:
        doc["review_gates"] = dict(policy)
        if policy["external_review"] == "none":
            reviews["policy"] = no_external_line(policy, "the local review and CI decide")
            doc["review_gates"]["not_counted"] = external_at_head(items, pr["head"])
    if status == "scope_decision":
        doc["scope_decision"] = scope
        doc["scope_owners"] = owners = read_scope_owners(forge, kind, pr)[0]  # information: who can confirm it
        if kind == "github" and owners["status"] == "missing":  # the OWNER confirms without the line there
            owners["detail"] = (f"{owners['found']} on {owners['base']}: on GitHub the repository's OWNER confirms "
                                "without the line; it is needed only for another account, on the operator's word")
    try:
        rounds = owner_rounds(forge, kind, pr, items)
    except Exception as e:  # information only: a surprise here never changes the answer
        rounds = [{"status": "unknown", "detail": f"the OWNER-ROUNDS lines could not be read ({type(e).__name__})"}]
    if rounds:
        doc["owner_rounds"] = rounds
    return doc, {"ready": EXIT_READY, "pending": EXIT_PENDING, "person_merge_only": EXIT_PERSON_MERGE,
                 "scope_decision": EXIT_SCOPE_DECISION}.get(status, EXIT_NOT_READY)


def external_at_head(items, head):
    """Under a none policy: the comments in the external review's form that name HEAD, listed as
    information; they are never counted or required."""
    pattern = dict(vd.DEFAULT_REVIEWS)["external"]
    found = []
    for c in items:
        m = re.search(pattern, c.get("body") or "")
        sha = (m.group("sha") or "").lower() if m else ""
        if sha and head.startswith(sha):
            found.append({"url": c.get("url"), "author": c.get("author")})
    return found


def scope_reviews(items, gate, required):
    """The reviews of the head that returned it with a SCOPE-DECISION: line (a scope change to
    confirm, no BLOCKER), when they alone keep the reviews check from passing or pending: a list of
    {review, url, author, line}, else empty. Every comment under a review's url is read, as for
    OWNER-RISK:; a formal review is never one."""
    by_url = {}
    for c in items:
        if not c.get("formal") and vd.text(c.get("url")):
            by_url.setdefault(c["url"], []).append(c)
    found = []
    for r in gate["reviews"]:
        if r["status"] != "not_ready" or not r.get("at_final_head"):
            continue
        lines = [line for c in by_url.get(r.get("url"), []) for line in
                 owner_lines(c.get("body"), SCOPE_DECISION, fences=False)]
        if lines:
            found.append({"review": r["review"], "url": r["url"], "author": r.get("author"), "line": lines[0][:MAX_LINE]})
    waiting = sum(r["status"] in ("pending", "unknown") for r in gate["reviews"])
    return found if found and gate["ready"] + len(found) + waiting >= required else []


# ---------------------------------------------------------------- waiting for the external review

def label_added(forge, kind, number, label):
    """When the request label (LABEL, or a LABEL:<profile> variant) was last added, or None when
    the label events cannot be read or show no such addition."""
    def matches(item):
        name = (item or {}).get("name") or ""
        return name == label or name.startswith(label + ":")
    try:
        if kind == "github":
            times = [e.get("created_at") for e in forge.pages(f"/issues/{number}/events")
                     if e.get("event") == "labeled" and matches(e.get("label"))]
        elif kind == "gitea":
            # a label comment's body is "1" when the label was added
            times = [e.get("created_at") for e in forge.pages(f"/issues/{number}/timeline")
                     if e.get("type") == "label" and (e.get("body") or "").strip() == "1" and matches(e.get("label"))]
        else:
            times = [e.get("created_at") for e in forge.pages(f"/merge_requests/{number}/resource_label_events")
                     if e.get("action") == "add" and matches(e.get("label"))]
    except (vd.NotFound, vd.Unavailable, vd.UsageError):
        return None
    stamps = [t for t in map(vd.when, times) if t]
    return max(stamps) if stamps else None


def names_head(body, head):
    """Whether a failure comment can be about HEAD: it names no SHA, or one that HEAD starts with.
    A run of 7 or more digits only is a SHA only at full length (it is more often a number), and
    the groups of a UUID (a conversation or run id the comment names) are no SHA at all."""
    text = UUID.sub(" ", body or "")
    shas = [t.lower() for t in SHA_TOKEN.findall(text) if len(t) == 40 or re.search(r"[a-fA-F]", t)]
    return not shas or any(head.startswith(s) for s in shas)


def trusted_comments(args, forge, kind, number, strict=False, every=None):
    """The pull request's comments by an author the awaited review trusts, oldest first. STRICT (the
    request's preflight): a page that is not a list of objects, or a comment whose decision fields
    are not of their documented types (vd.strict_comment), refuses instead of reading as no review.
    EVERY, a list when given, receives every comment of the same read, oldest first."""
    items = sorted(vd.comment_items(forge, number, formal=False, strict=strict),
                   key=lambda c: vd.when(c["created_at"]) or datetime.datetime.min.replace(tzinfo=datetime.timezone.utc))
    if every is not None:
        every.extend(items)
    name = args.wait_pattern[0]
    return [c for c in items if not vd.author_verdict(c, name, kind, args.review_authors, args.trust_any_author)]


def head_review(args, trusted, head, after=None):
    """The latest trusted review comment that names HEAD, as (comment, sha), or None. AFTER, when
    given, counts only a comment created after it."""
    found = None
    for c in trusted:
        if after and not ((vd.when(c["created_at"]) or after) > after):
            continue
        m = args.wait_pattern[1].search(c["body"] or "")
        sha = (m.group("sha") or "").lower() if m else ""
        if re.fullmatch(r"[0-9a-f]{7,40}", sha) and head.startswith(sha):
            found = (c, sha)
    return found


def head_failures(args, trusted, head):
    """The reviewer's failure comments that can be about HEAD, newest first. A comment that is itself
    a review (it carries a configured review's header, the local one included) is never the
    reviewer's failure comment, whatever its prose says."""
    return [c for c in reversed(trusted) if args.failure.search(c["body"] or "") and names_head(c["body"], head)
            and vd.when(c["created_at"]) and not any(p.search(c["body"] or "") for p in args.review_headers)]


def poll(args, forge, kind, number, head, since):
    """One look at the pull request: (outcome, details), or None to keep waiting."""
    pr = read_pull(forge, kind, number)
    name = args.wait_pattern[0]
    trusted = trusted_comments(args, forge, kind, number)
    found = head_review(args, trusted, head, getattr(args, "review_after", None))
    if found:
        c, sha = found
        word = VERDICT_WORD.search(c["body"] or "")
        return "review_found", {"review": {"review": name, "sha": sha, "abbreviated": len(sha) < 40,
                                           "verdict": word.group(1) if word else None,
                                           "ready_verdict": bool(args.verdict.search(c["body"] or "")),
                                           "url": c["url"], "author": c["author"], "created_at": c["created_at"]}}
    failures = head_failures(args, trusted, head)
    correlation = {}
    if failures:  # the label events are read only when there is a failure to correlate
        label = label_added(forge, kind, number, args.request_label)
        correlation = {"correlation": "label" if label else "wait_start", "since": (label or since).isoformat()}
        c = next((c for c in failures if vd.when(c["created_at"]) > (label or since)), None)
        if c:
            return "reviewer_failed", {"failure": {"url": c["url"], "author": c["author"], "created_at": c["created_at"]},
                                       **correlation}
    if pr["head"] != head:
        return "head_moved", {"current_head": pr["head"]}
    if pr["state"] in ("merged", "closed"):
        return pr["state"], {}
    return None, correlation


def wait_review(args, forge, kind, owner, repo, number, clock, sleep):
    head, start = args.head, clock()
    since = datetime.datetime.fromtimestamp(start, datetime.timezone.utc)
    doc = {"outcome": None, "pr": {"forge": kind, "repo": f"{owner}/{repo}", "number": number}, "head": head,
           "wait_for": args.wait_for}
    polls, last_error, details = 0, None, {}
    while True:
        polls += 1
        try:
            outcome, details = poll(args, forge, kind, number, head, since)
        except vd.UsageError as e:
            if polls == 1:
                raise
            outcome, last_error = None, str(e)
        except vd.Unavailable as e:
            outcome, last_error = None, str(e)
        elapsed = clock() - start
        if outcome or elapsed >= args.timeout:
            break
        sleep(max(0, min(args.interval, args.timeout - elapsed)))
    doc.update(outcome=outcome or "timeout", polls=polls, waited_seconds=int(elapsed), **(details or {}))
    if not outcome and last_error:
        doc["last_error"] = last_error
    return doc, {"review_found": EXIT_READY, None: EXIT_PENDING}.get(outcome, EXIT_NOT_READY)


def check_wait_args(args, kind):
    if not re.fullmatch(r"[0-9a-fA-F]{40}", args.head or ""):
        raise vd.UsageError("--head must be the full 40-digit SHA of the head that was pushed")
    args.head = args.head.lower()
    if args.interval < MIN_INTERVAL:
        raise vd.UsageError(f"--interval must be at least {MIN_INTERVAL} seconds")
    if args.timeout < 0:
        raise vd.UsageError("--timeout must not be negative")
    try:
        args.failure = re.compile(args.failure_pattern)
    except re.error:
        raise vd.UsageError("--failure-pattern is not a valid regular expression")
    if getattr(args, "review_after", None) is not None:
        when = vd.when(args.review_after)
        if not when or when.tzinfo is None:
            raise vd.UsageError("--review-after must be a timestamp with its offset, as the forge gives it "
                                "(for example 2026-11-24T10:46:34Z)")
        args.review_after = when
    if getattr(args, "variant", None) is not None and not PROFILE.fullmatch(args.variant):
        raise vd.UsageError("--variant must be a profile name: letters, digits, '.', '_' and '-'")


def check_wait_reviews(args, kind):
    """The review to wait for, on the reviews configured once the project's policy is applied."""
    patterns = dict(args.reviews)
    if args.wait_for not in patterns:
        raise vd.UsageError("--wait-for names a review that is not configured (see --review)")
    if (kind != "github" and not args.trust_any_author and args.wait_for not in args.review_authors):
        raise vd.UsageError(f"an author allowlist is required on {'GitLab' if kind == 'gitlab' else 'Gitea'}: give "
                            f"--review-author {args.wait_for}=LOGIN (or --trust-any-author where only trusted accounts can comment)")
    args.wait_pattern = (args.wait_for, patterns[args.wait_for])
    args.review_headers = list(patterns.values())


# ---------------------------------------------------------------- requesting the external review

def label_names(items, what, plain=False):
    """The names in a raw list of labels: objects with a name or, PLAIN (GitLab's merge request),
    the names themselves. Refused when the list or any entry has another shape."""
    if not isinstance(items, list):
        raise vd.Refused(f"{what} is not a list")
    names = [vd.text(i) if plain else vd.text(i.get("name")) if isinstance(i, dict) else None for i in items]
    if None in names:
        raise vd.Refused(f"{what} has an entry without a name")
    return names


def root_pages(forge, path):
    """A strict listing at PATH under the API root instead of the repository's path."""
    view = copy.copy(forge)
    view.repo_path = ""
    return vd.Forge.pages(view, path, strict=True)


def forge_label(forge, kind, owner, name):
    """The label NAME as the forge defines it for the repository ({name}, and on Gitea its id), or
    Refused. It is looked up before the write because GitLab's add_labels creates a label it does
    not know, and what GitHub or Gitea do with an unknown name is not relied on either."""
    missing = f"the label {name} does not exist on the forge, and this command never creates one"
    if kind == "github":
        try:
            item = forge.get("/labels/" + urllib.parse.quote(name, safe=""))
        except vd.NotFound:
            raise vd.Refused(missing)
        if not isinstance(item, dict):
            raise vd.Refused(f"the forge's answer for the label {name} is not an object")
        if vd.text(item.get("name")) != name:
            raise vd.Refused(f"the forge has no label named exactly {name}")
        return {"name": name}
    if kind == "gitlab":
        items = forge.pages("/labels?include_ancestor_groups=true", strict=True)
    else:
        items = forge.pages("/labels", strict=True)
        try:
            items += root_pages(forge, f"/orgs/{urllib.parse.quote(owner, safe='')}/labels")
        except vd.NotFound:
            pass  # a repository a user owns has no organisation labels
    for item in items:  # the repository's own label first
        if vd.text(item.get("name")) == name:
            if kind == "gitea" and vd.integer(item.get("id")) is None:
                raise vd.Refused(f"the forge's label {name} has no numeric id")
            return {"name": name, "id": item["id"]} if kind == "gitea" else {"name": name}
    raise vd.Refused(missing)


def label_write(kind, number, label):
    """The one write, as (method, path, payload): GitHub takes the name, Gitea the id, and GitLab
    adds the name to the merge request's labels."""
    if kind == "github":
        return "POST", f"/issues/{number}/labels", {"labels": [label["name"]]}
    if kind == "gitea":
        return "POST", f"/issues/{number}/labels", {"labels": [label["id"]]}
    return "PUT", f"/merge_requests/{number}", {"add_labels": label["name"]}


def again(args, forge, kind, pr, every, trusted, head, reviewed, review):
    """Whether a head that has a review (REVIEWED, the latest of the head) may be reviewed again,
    written into REVIEW (the head_review check). Two comments created after that review open a repeat
    request: a failure comment of the reviewer for the head, on any verdict, or any comment from an
    account whose disposition binds (binder), unless the review is READY. Whatever else was written
    after it, the newest such comment is the one only a later review answers: its time is returned,
    the forge's own text. A comment that is itself a review, a formal review and a GitLab system note
    never open one, and a comment that was only edited after the review is older than it."""
    reviewed_at = vd.when(reviewed["created_at"])
    review["review_url"] = reviewed["url"]
    if not reviewed_at:
        review.update(status="failed", detail="a review of this head exists and its time cannot be read")
        return None

    def later(c):
        return (vd.when(c["created_at"]) or reviewed_at) > reviewed_at

    failures = [f for f in head_failures(args, trusted, head) if later(f)]
    ready = bool(args.verdict.search(reviewed["body"] or ""))  # READY as gates and the wait count it (--verdict-pattern)
    decide = binder(forge, kind, pr)
    binding, other, unknown, reviews = [], [], [], []
    if not ready:
        for c in reversed(every):  # newest first
            if not later(c) or c.get("formal") or c.get("system") is True:
                continue
            if any(p.search(c["body"] or "") for p in args.review_headers):
                reviews.append(c)  # a review, never a disposition: named in a refusal when a binding account wrote it
                continue
            status, why = decide(c)
            {"counted": binding, "unknown": unknown}.get(status, other).append((c, why))
    opener = max([(vd.when(f["created_at"]), "failure", f, None) for f in failures[:1]]
                 + [(vd.when(c["created_at"]), "binding", c, why) for c, why in binding[:1]],
                 key=lambda t: t[0], default=None)
    if opener:
        _, what, c, basis = opener
        review["review_after"] = c["created_at"]  # the forge's own time: only a review after it answers this request
        if what == "failure":
            review.update(failure_url=c["url"],
                          detail="a review of this head exists, and a newer failure comment asks for it again")
        else:
            review.update(allowed_by={"url": c["url"], "author": c["author"], "basis": basis},
                          detail=f"a review of this head exists, and a newer comment by {c['author']}, whose "
                                 f"disposition binds ({basis}), asks for it again")
        return c["created_at"]
    if ready:
        detail = "the review of this head is READY: nothing asks for another"
    elif unknown:
        detail = (f"a comment after the review of this head may bind, and {unknown[0][1]}: retry")
    elif other:
        c, why = other[0]
        detail = (f"the newest comment after the review of this head, by {c['author']} ({c['url']}), does not "
                  f"bind: {why}, which names: {names_of(decide.guide()[0])}")
    else:
        detail = ("a review of this head exists, and no newer comment asks for another: neither a failure comment "
                  "of the reviewer nor a comment from an account that binds ("
                  + binders_text(kind, decide.guide()[0]) + "). Read the review. Where it asks for no code, a scope "
                  "owner answers on the pull request and the request is made again; never push a commit only to "
                  "move the head")
    if not ready:
        headed = next((c for c in reviews if decide(c)[0] == "counted"), None)
        if headed:
            detail += (f"; the comment by {headed['author']} ({headed['url']}) after the review carries a review's "
                       "header, so it is read as a review and not as a disposition: post the disposition as a comment "
                       "of its own")
    review.update(status="failed", detail=detail)
    return None


def request_checks(args, forge, kind, owner, number, name, step):
    """The refusals of request-review, decided on the forge's raw answers before anything is written:
    (checks, the pull request, the label as the forge defines it, the creation time the forge gave
    the newest failure comment that answered an earlier review of the head, the reviewed-label
    entry). STEP[0] names the read in progress, for a refusal."""
    head, base = args.head, args.request_label
    pr = read_pull(forge, kind, number)
    raw = pr["raw"]
    state = vd.text(raw.get("state"))
    raw_head = vd.text(raw.get("sha")) if kind == "gitlab" else \
        vd.text(raw["head"].get("sha")) if isinstance(raw.get("head"), dict) else None
    names = label_names(raw.get("labels"), "the pull request's labels", plain=kind == "gitlab")
    is_open = state == ("opened" if kind == "gitlab" else "open")
    checks = [{"name": "state", "state": state, "status": "passed" if is_open else "failed"},
              {"name": "head", "head_sha": raw_head, "status": "passed" if raw_head and raw_head.lower() == head
               else "failed"}]
    if not is_open:
        checks[0]["detail"] = "the pull request is not open: " + (
            "merged" if pr["state"] == "merged" else f"its state is {state!r}")
    if checks[1]["status"] == "failed":
        checks[1]["detail"] = (f"the pull request's head is {raw_head}, not --head: a review would be of another head"
                               if raw_head else "the forge's answer names no head")
    on = [n for n in names if n == base or n.startswith(base + ":")]
    checks.append({"name": "request_label", "status": "failed" if on else "passed"})
    if on:
        checks[-1]["detail"] = f"a request label is already on: {', '.join(on)}"
    running = args.in_progress_label in names
    checks.append({"name": "in_progress_label", "status": "failed" if running else "passed"})
    if running:
        checks[-1]["detail"] = f"{args.in_progress_label} is on: a review is running"
    reviewed = {"name": args.reviewed_label, "on": args.reviewed_label in names}
    if reviewed["on"]:
        reviewed["detail"] = ("the label of an earlier review is on: remove it by hand, as the label protocol asks; "
                              "this command removes nothing")

    step[0] = "reading the comments"
    every = []
    trusted = trusted_comments(args, forge, kind, number, strict=True, every=every)
    found, after = head_review(args, trusted, head), None
    review = {"name": "head_review", "status": "passed"}
    if found:
        after = again(args, forge, kind, pr, every, trusted, head, found[0], review)
    checks.append(review)

    step[0] = "reading the forge's labels"
    try:
        label = forge_label(forge, kind, owner, name)
        checks.append({"name": "label", "label": name, "status": "passed"})
    except vd.Refused as e:
        label = None
        checks.append({"name": "label", "label": name, "status": "failed", "detail": str(e)})
    return checks, pr, label, after, reviewed


def review_count(args, forge, kind, number, pr):
    """The reviews of the gate row as gates counts them (--review, --required-reviews): reported,
    never a ground for a refusal."""
    try:
        gate = review_gate(args, forge, kind, number, pr)
    except Exception as e:  # the count is information only
        return {"error": f"the reviews could not be counted ({type(e).__name__})"}
    return {"ready": gate["ready"], "required": gate["required"],
            "summary": f"{gate['ready']} of {gate['required']} READY"}


GUIDE = ".agents/skills/custom-codereview-guide/SKILL.md"
MAX_ACCOUNTS = 200  # characters of the Scope owners line repeated in an answer; the whole line is what binds
SCOPE_OWNERS = re.compile(r"^[ \t]*(?:[-*][ \t]+)?(?:\*\*)?Scope owners:(?:\*\*)?[ \t]*(.*)$", re.M)  # plain, a bullet, bold


def scope_owners(forge, kind, pr):
    """Whether the review guide on the pull request's base branch names its scope owners: reported,
    never a ground for a refusal. A forge with an owner role (GitHub) is not read: its OWNER counts
    without the line. On Gitea and GitLab a repeat review counts a disposition only from an account
    the line names, so a missing line, or the guide template's placeholder, is reported with what
    to do. The operator chooses the accounts; the command writes nothing."""
    if kind == "github":
        return None
    return read_scope_owners(forge, kind, pr)[0]


def read_scope_owners(forge, kind, pr):
    """The one reading of whom the guide on the base branch names as scope owners, on any forge:
    (entry, names). ENTRY is request-review's report; NAMES the accounts of a named line, lowercased
    (the line separates them by commas or spaces; a leading @ and backticks are dropped)."""
    entry, value = scope_owners_entry(forge, kind, pr)
    names = set()
    if entry["status"] == "named":
        names = {n.strip("@`").lower() for n in re.split(r"[,\s]+", value)} - {""}
    return entry, names


def scope_owners_entry(forge, kind, pr):
    base = pr.get("base")
    entry = {"status": "unknown", "guide": GUIDE, "base": base}
    if not vd.text(base):
        entry["detail"] = "the pull request names no base branch"
        return entry, ""
    ref = urllib.parse.quote(base, safe="")
    try:
        if kind == "gitlab":
            raw = vd.Forge.get(forge, f"/repository/files/{urllib.parse.quote(GUIDE, safe='')}?ref={ref}")
        else:
            raw = forge.get(f"/contents/{GUIDE}?ref={ref}")
        content = raw.get("content") if isinstance(raw, dict) else None
        if not isinstance(content, str):
            entry["detail"] = "the forge's answer for the guide has no content"
            return entry, ""
        # strict: line breaks are allowed; any other character outside base64 makes the answer unreadable
        text = base64.b64decode(re.sub(r"[\r\n]", "", content), validate=True).decode("utf-8")
    except vd.NotFound:
        text = None  # no guide on the base branch
    except Exception as e:  # information only: an outage or a surprise here never blocks the request
        entry["detail"] = f"the guide could not be read ({type(e).__name__})"
        return entry, ""
    m = SCOPE_OWNERS.search(text or "")
    value = m.group(1).strip() if m else ""
    if value and not value.startswith("<"):
        entry.update(status="named", accounts=value if len(value) <= MAX_ACCOUNTS else
                     value[:MAX_ACCOUNTS] + f" ... (cut at {MAX_ACCOUNTS} characters; the full line is in the guide on {base})")
        return entry, value
    found = ("no review guide" if text is None else "the guide is empty" if not text.strip() else
             "no Scope owners line in the guide" if not m else
             "the guide's Scope owners line is still the template's placeholder" if value else
             "the Scope owners line is empty")
    entry.update(status="missing", found=found, detail=(
        f"{found} on {base}: on this forge a repeat review counts a disposition only from an account named there. "
        "Ask the operator which accounts to name, and land the line on the base branch before the first disposition"))
    return entry, ""


def request_review(args, forge, kind, owner, repo, number, token, opener, clock, sleep):
    """Add the request label for --head, once every refusal was decided, then wait as wait-review.
    Nothing is written when a read fails: an outage or a usage error passes up as for every command,
    and any other surprise in the reads refuses, naming the read. The time between the last read and
    the write is not closed: a second requester in it adds the same label, which the forge holds once."""
    if not token and not args.dry_run:
        raise vd.UsageError("requesting needs a token that may label: --anonymous works only with --dry-run")
    name = f"{args.request_label}:{args.variant}" if args.variant else args.request_label
    doc = {"outcome": None, "pr": {"forge": kind, "repo": f"{owner}/{repo}", "number": number}, "head": args.head,
           "label": name}
    step = ["reading the pull request"]
    try:
        checks, pr, label, after, reviewed = request_checks(args, forge, kind, owner, number, name, step)
    except (vd.UsageError, vd.Unavailable):
        raise
    except vd.NotFound:
        doc.update(outcome="refused", reason=f"the forge answered 404 while {step[0]}")
        return doc, EXIT_NOT_READY
    except Exception as e:  # fails closed: a malformed answer refuses, and nothing is written
        reason = f"{e} while {step[0]}" if isinstance(e, vd.Refused) else f"{type(e).__name__} while {step[0]}"
        doc.update(outcome="refused", reason=reason)
        return doc, EXIT_NOT_READY
    doc["pr"].update(url=pr["url"], head_sha=pr["head"])
    doc.update(checks=checks, reviewed_label=reviewed, reviews=review_count(args, forge, kind, number, pr))
    owners = scope_owners(forge, kind, pr)
    if owners:
        doc["scope_owners"] = owners
    if any(c["status"] == "failed" for c in checks):
        doc["outcome"] = "refused"
        return doc, EXIT_NOT_READY
    method, path, payload = label_write(kind, number, label)
    request = doc["request"] = {"label": name, "method": method, "path": path}
    if args.dry_run:
        request["added"] = False
        doc["outcome"] = "dry_run"
        return doc, EXIT_READY
    try:
        status, _ = send(kind, forge, token, method, path, payload, opener, body=False)  # the status is the answer
    except urllib.error.HTTPError as e:
        denied = e.code in (401, 403)
        request.update(added=False, detail=f"the forge refused the label (HTTP {e.code})"
                       + (": the token may not label here" if denied else ""))
        doc["outcome"] = "write_failed"
        return doc, EXIT_USAGE if denied else EXIT_PENDING
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, http.client.HTTPException):
        status = None  # no status arrived: the label may or may not be on
    if status is None or not 200 <= status < 300:
        request.update(added="unknown", detail=("no answer from the forge" if status is None else f"HTTP {status}")
                       + ": read the pull request's labels before requesting again")
        doc["outcome"] = "write_unknown"
        return doc, EXIT_PENDING
    request.update(added=True, added_at=datetime.datetime.fromtimestamp(clock(), datetime.timezone.utc).isoformat())
    # a review of the head from before this request is not its answer, in this wait or a resumed one
    args.review_after = vd.when(after) if after else None
    request["resume"] = ["wait-review", "--pr", args.pr, "--head", args.head] + (["--review-after", after] if after else [])
    try:
        wait, code = wait_review(args, forge, kind, owner, repo, number, clock, sleep)
    except (vd.UsageError, vd.Unavailable, vd.NotFound) as e:  # as wait-review maps them; the label is on
        error, code = error_doc("wait-review", e)
        doc.update(outcome="error", error=error["error"])
        return doc, code
    except Exception as e:  # the label is on: the document says so whatever ends the wait
        doc.update(outcome="error", error={"kind": "unexpected", "message": f"{type(e).__name__} while waiting"})
        return doc, EXIT_NOT_READY
    doc.update({k: v for k, v in wait.items() if k not in ("pr", "head")})
    return doc, code


# ---------------------------------------------------------------- the project's review gates record

POLICY_COMMANDS = ("wait-review", "request-review", "gates", "merge-check")
AIMEM_TIMEOUT = 30  # seconds for `aimem project gates show --json` to answer
MAX_RECORD = 1 << 20  # bytes of aimem's answer read; a longer one is not an answer
MAX_CAUSE = 300  # characters of aimem's error line repeated in the stop line
BINDING = ".aimem.json"
GATES_SINCE = (0, 20, 0)  # the first aimem client that knows `aimem project gates`
CLIENT_VERSION = re.compile(r"aimem v(\d+)\.(\d+)\.(\d+)\b")
OLD_CLIENT = "the installed aimem {} does not know `aimem project gates`"
# The cause of the one answer that names no record: aimem's exit 0 with status not_set for the
# checkout's own project. Only it takes the rule before 1.51.0 (former_line); every other cause is
# the unknown stop.
NOT_SET = "not set"
# A forge account name as aimem's record holds it (internal/reviewgates): letters, digits, '.', '_'
# and '-', at most 100 characters, an optional [bot] suffix.
LOGIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}(?:\[bot\])?")
# What runs git and aimem for the record (the checkout's binding, its remotes, the record itself); the
# tests replace it, as main's RUN replaces the GitHub CLI and git elsewhere.
CHECKOUT_RUN = subprocess.run


class LookupFailed(Exception):
    """git could not say whether a directory is a checkout, or which one: the unknown stop, never "no binding"."""


def git_line(where, *args):
    """git's stdout, stripped, run in WHERE; None when git cannot run there or fails."""
    try:
        p = CHECKOUT_RUN(["git", "-C", where] + list(args), capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return p.stdout.decode("utf-8", "replace").strip() if p.returncode == 0 else None


def git_lookup(where, *args):
    """git's stdout, stripped, for the binding's lookup: None when WHERE is not a git checkout (git says
    so); LookupFailed when git cannot run, times out or fails otherwise. git runs untranslated, so its
    "not a git repository" is the same words under every locale."""
    env = dict(os.environ, LC_ALL="C", LANGUAGE="C")
    try:
        p = CHECKOUT_RUN(["git", "-C", where] + list(args), capture_output=True, timeout=60, env=env)
    except subprocess.TimeoutExpired:
        raise LookupFailed("git did not answer in 60 seconds")
    except (OSError, subprocess.SubprocessError) as e:
        raise LookupFailed(f"git cannot run ({type(e).__name__})")
    if p.returncode == 0:
        return p.stdout.decode("utf-8", "replace").strip()
    if b"not a git repository" in (p.stderr or b""):
        return None
    raise LookupFailed(f"git exited {p.returncode}")


def same_dir(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def aimem_binding(start):
    """The directory whose .aimem.json governs START, as aimem finds it (ident.ConfigDir): the nearest
    one in START or an ancestor up to the top of its checkout; none there and the checkout a linked
    worktree, the main checkout's; outside a checkout, START's own. None when no file governs it;
    LookupFailed when git fails in a way that does not say START is outside a checkout."""
    start = os.path.abspath(start)
    top = git_lookup(start, "rev-parse", "--show-toplevel")
    if not top:
        return start if os.path.isfile(os.path.join(start, BINDING)) else None
    d = start
    while True:
        if os.path.isfile(os.path.join(d, BINDING)):
            return d
        parent = os.path.dirname(d)
        if same_dir(d, top) or parent == d:
            break
        d = parent
    common = git_lookup(start, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common and os.path.basename(os.path.normpath(common)) == ".git":
        main = os.path.dirname(os.path.normpath(common))
        if os.path.isfile(os.path.join(main, BINDING)):
            return main
    return None


def bound_project(binding):
    """The project the binding file names, or None when it names none or cannot be read."""
    try:
        with open(os.path.join(binding, BINDING), "rb") as f:
            doc = json.loads(f.read(MAX_RECORD))
    except (OSError, ValueError):
        return None
    project = doc.get("project") if isinstance(doc, dict) else None
    return project if isinstance(project, str) and project.strip() else None


WEB_PORTS = {"https": 443, "http": 80}


def remote_key(url):
    """What a git remote URL names, for the comparison with the forge the requests go to:
    ("web", host, port, path) for an http or https URL, the port filled in from its scheme;
    ("ssh", host, None, path) for an ssh:// (git+ssh://, ssh+git://) URL or the scp-like user@host:path.
    The user part is dropped; host and path are lowercased, the path without its slashes at either end
    and a trailing .git. None for any other form (git://, file://, a local path, a malformed port): it
    matches nothing."""
    url = (url or "").strip()
    if "://" in url:
        parts = urllib.parse.urlsplit(url)
        scheme = parts.scheme.lower()
        try:
            port = parts.port
        except ValueError:
            return None
        if scheme in WEB_PORTS:
            kind, port = "web", port or WEB_PORTS[scheme]
        elif scheme in ("ssh", "git+ssh", "ssh+git"):  # git's three spellings of an ssh URL
            kind, port = "ssh", None
        else:
            return None
        host, path = parts.hostname, parts.path
    else:
        m = re.fullmatch(r"(?:[^@/\s]+@)?([^:/\s]{2,}):(?!/)(\S+)", url)
        if not m:
            return None
        kind, host, port, path = "ssh", m.group(1), None, m.group(2)
    path = (path or "").strip("/")
    if path.lower().endswith(".git"):
        path = path[:-4]
    path = path.strip("/").lower()
    return (kind, host.lower(), port, path) if host and path else None


def pr_repo(args, kind, api_base, owner, repo):
    """(host, port, owner/repo, root) of the repository the requests go to: the API base's host and
    port (GitHub's API host names github.com) and the path the forge is served under (a GitLab or Gitea
    under a relative URL root, a GitHub Enterprise at /api/v3), never the pull request URL's host."""
    parts = urllib.parse.urlsplit(api_base or "")
    host = (parts.hostname or "").lower()
    try:
        port = parts.port or WEB_PORTS.get(parts.scheme.lower())
    except ValueError:
        port = None
    if host == "api.github.com":
        host = "github.com"
    root = re.sub(r"/api/v[0-9]+/?$", "", parts.path or "").strip("/").lower()
    return host, port, f"{owner}/{repo}".lower(), root


def clone_of(where, key):
    """Whether one of the checkout's remotes names the repository KEY (host, port, path, root). A web
    remote (http, https) names it on the same host and port, under the forge's URL root when it has
    one. An SSH remote names it on the same host, with or without the root: SSH serves no URL root."""
    host, port, path, root = key
    rooted = f"{root}/{path}" if root else path
    out = git_line(where, "config", "--get-regexp", r"^remote\..*\.url$")
    for line in (out or "").splitlines():
        _, _, url = line.partition(" ")
        k = remote_key(url)
        if k is None or k[1] != host:
            continue
        if (k[0] == "web" and k[2] == port and k[3] == rooted) or (k[0] == "ssh" and k[3] in {path, rooted}):
            return True
    return False


def no_constant(name):
    """NaN, Infinity and -Infinity are not JSON: an answer that carries one is unreadable."""
    raise ValueError(f"{name} is not JSON")


def unique_members(pairs):
    """A JSON object whose member names are all distinct: a name given twice makes the answer unreadable,
    never the last value."""
    names = [k for k, _ in pairs]
    if len(set(names)) != len(names):
        raise ValueError("a member name is given twice")
    return dict(pairs)


def record_state(raw, project):
    """(state, reviewer) from aimem's answer RAW for PROJECT: required with its account, none, or
    not_set; None for anything else, which is no answer."""
    try:
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_members, parse_constant=no_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or doc.get("project") != project:
        return None
    gates = doc.get("review_gates")
    if doc.get("status") == "not_set":
        return ("not_set", None) if "review_gates" in doc and gates is None else None
    if doc.get("status") != "set" or not isinstance(gates, dict):
        return None
    value, reviewer = gates.get("external_review"), gates.get("external_reviewer")
    if value == "required" and isinstance(reviewer, str) and LOGIN.fullmatch(reviewer):
        return "required", reviewer
    if value == "none" and reviewer in (None, ""):
        return "none", None
    return None


def read_gates_record(env, where, project):
    """(state, reviewer, cause): the project's record through `aimem project gates show --json` run in
    WHERE. A state of None is the unknown answer, and CAUSE says why."""
    try:
        p = CHECKOUT_RUN(["aimem", "project", "gates", "show", "--json"], cwd=where, env=dict(env), capture_output=True,
                timeout=AIMEM_TIMEOUT)
    except FileNotFoundError:
        return None, None, "aimem is not installed"
    except subprocess.TimeoutExpired:
        return None, None, f"could not be read: aimem did not answer in {AIMEM_TIMEOUT} seconds"
    except (OSError, subprocess.SubprocessError) as e:
        return None, None, f"could not be read: aimem cannot run ({type(e).__name__})"
    if p.returncode != 0:
        version = client_version(env, where)
        if version and version < GATES_SINCE:
            return None, None, OLD_CLIENT.format("v" + ".".join(map(str, version)))
        lines = (p.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        line = lines[0] if lines else f"aimem exited {p.returncode}"
        return None, None, "could not be read: " + (line[:MAX_CAUSE] + "..." if len(line) > MAX_CAUSE else line)
    raw = p.stdout or b""
    state = None if len(raw) > MAX_RECORD else record_state(raw, project)
    if state is None:
        return None, None, "the answer is not one forge_gates can read"
    if state[0] == "not_set":
        return None, None, NOT_SET
    return state[0], state[1], None


def client_version(env, where):
    """The installed aimem client's version as (major, minor, patch) from `aimem --version`; None when it
    cannot run or names no release (a development build)."""
    try:
        p = CHECKOUT_RUN(["aimem", "--version"], cwd=where, env=dict(env), capture_output=True, timeout=AIMEM_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    m = CLIENT_VERSION.match((p.stdout or b"")[:200].decode("utf-8", "replace").strip()) if p.returncode == 0 else None
    return tuple(int(g) for g in m.groups()) if m else None


def unknown_line(project, cause, refused_none=False):
    """The one stop line of every command that reads the record and found no answer."""
    if project is False:  # no aimem checkout: the no-aimem path names the policy by option
        return (f"review gates unknown ({cause}): whether an external review is done is not recorded. For a "
                "repository that is no aimem project, pass --external-review required or --external-review none for "
                "this run; for an aimem project, run in its checkout. Stop and ask a person; never retry with none")
    who = f"project {project}" if project else "this checkout's project"
    name = project or "P"
    if cause.startswith(OLD_CLIENT.split("{}")[0]):  # the record may well be set: this client cannot read it
        return (f"review gates unknown for {who} ({cause}): this client cannot read the record. "
                + ("This run's --external-review none is refused: only the record says none for an aimem project. "
                   if refused_none else "")
                + f"Upgrade the aimem client to v{'.'.join(map(str, GATES_SINCE))} or later; for this run only, "
                "--external-review required may be passed. Stop and ask a person; never retry with none")
    return (f"review gates unknown for {who} ({cause}): whether an external review is done is not recorded. "
            + ("This run's --external-review none is refused: only the record says none for an aimem project. "
               if refused_none else "")
            + f"A person sets it on the hub host with `aimem project gates set --project {name} --external required "
            f"--reviewer LOGIN` (or `--external none`); for this run only, --external-review required may be passed. "
            "Stop and ask a person; never retry with none")


def set_record(project):
    """The command a person runs on the hub host to set PROJECT's record."""
    return (f"`aimem project gates set --project {project} --external required --reviewer LOGIN` "
            "(or `--external none`)")


def former_line(project):
    """The one line of a command in a project whose record is not set: the rule before 1.51.0 applies."""
    return (f"project {project} has no review gates record: the rule before 1.51.0 applies, so the external "
            "review is required and counted from the accounts trusted as before. A person sets the record on the "
            f"hub host with {set_record(project)}")


def former_refusal(project, error):
    """The usage error of a run that asks the former rule for fewer reviews than it requires."""
    return (f"{error}. Project {project} has no review gates record, and without one no fewer reviews than the "
            "rule before 1.51.0 (the local and the external review) can be asked for. A person sets the record on "
            f"the hub host with {set_record(project)}")


def review_policy(args, env, kind, api_base, owner, repo):
    """(policy, unknown): the external review policy for this pull request, from the record of the
    aimem project whose checkout this is, or from --external-review where no record answers.
    POLICY: {external_review, external_reviewer, source, project}. UNKNOWN: {status, cause, detail}
    when nothing names it; the caller stops (exit 7). Only the record says none for an aimem
    project; --external-review against a set record must agree with it (else a usage error)."""
    option = getattr(args, "external_review", None)
    where = args.repo or os.getcwd()
    try:
        binding = aimem_binding(where)
    except LookupFailed as e:  # perhaps a checkout with a binding: none is refused, as for any unknown answer
        if option == "required":
            return {"external_review": "required", "source": "option", "project": None, "record": str(e)}, None
        cause = f"whether this directory is an aimem checkout could not be read: {e}"
        return None, {"status": "unknown", "project": None, "cause": cause,
                      "detail": unknown_line(None, cause, refused_none=option == "none")}
    if binding is None:  # no aimem project: the option names the policy, or nothing does
        if option:
            return {"external_review": option, "source": "option", "project": None}, None
        cause = "this directory is no aimem checkout"
        return None, {"status": "unknown", "project": None, "cause": cause, "detail": unknown_line(False, cause)}
    project = bound_project(binding)
    state = reviewer = None
    if not project:
        cause = f"its {BINDING} names no project"
    elif not clone_of(where, pr_repo(args, kind, api_base, owner, repo)):
        host, port, _, root = pr_repo(args, kind, api_base, owner, repo)
        where_to = host if port == 443 else f"{host}:{port}"
        cause = f"the checkout is not a clone of {where_to}/{root + '/' if root else ''}{owner}/{repo}"
    else:
        state, reviewer, cause = read_gates_record(env, where, project)
    if state:
        if option and option != state:
            raise vd.UsageError(f"--external-review {option} disagrees with project {project}'s review gates record "
                                f"(external_review {state}): the record decides")
        return {"external_review": state, "external_reviewer": reviewer, "source": "record", "project": project}, None
    if option == "required":
        return {"external_review": "required", "source": "option", "project": project, "record": cause}, None
    if cause == NOT_SET and option is None:  # the hub's own answer that no record exists: the former rule
        return {"external_review": "required", "source": "former", "project": project,
                "rule": "former", "why": NOT_SET}, None
    return None, {"status": "unknown", "project": project, "cause": cause,
                  "detail": unknown_line(project, cause, refused_none=option == "none")}


def no_external_line(policy, what):
    who = (f"project {policy['project']} records no external review (external_review none)"
           if policy["source"] == "record" else "this run's --external-review none names no external review")
    return f"{who}: {what}"


def policy_note(policy):
    """What the summary line says of a policy that is not the plain record's required: none, and a
    policy named by --external-review rather than by a record. None for the record's required."""
    if not policy or "external_review" not in policy:
        return None
    if policy["external_review"] == "none":
        return no_external_line(policy, "the local review and CI decide")
    if policy["source"] != "option":
        return None
    if policy.get("project"):
        where = f"the record of project {policy['project']}: {policy.get('record')}"
    else:  # a failed lookup is not a confirmed absence: name it
        where = f"no aimem checkout read: {policy['record']}" if policy.get("record") else "no aimem checkout"
    return f"this run's --external-review required names the external review ({where})"


def policy_stop(command, args, kind, owner, repo, number, unknown):
    """The document of a command stopped by an unknown policy (exit 7): nothing was read on the forge."""
    pr = {"forge": kind, "repo": f"{owner}/{repo}", "number": number}
    if command == "merge-check":
        return {"verdict": "policy_unknown", "pr": pr, "review_gates": unknown,
                "error": {"kind": "policy_unknown", "message": unknown["detail"]}, "checks": []}
    if command == "gates":
        return {"status": "policy_unknown", "ready": False, "pr": pr, "review_gates": unknown, "checks": []}
    return {"outcome": "policy_unknown", "pr": pr, "head": (getattr(args, "head", None) or "").lower(),
            "review_gates": unknown}


def policy_none_refusal(command, args, kind, owner, repo, number, policy):
    """request-review and wait-review under a none policy: nothing to request or wait for (exit 3)."""
    pr = {"forge": kind, "repo": f"{owner}/{repo}", "number": number}
    head = (args.head or "").lower()
    if command == "request-review":
        name = f"{args.request_label}:{args.variant}" if args.variant else args.request_label
        return {"outcome": "refused", "pr": pr, "head": head, "label": name, "review_gates": policy,
                "checks": [{"name": "review_gates", "status": "failed",
                            "detail": no_external_line(policy, "no label is added")}]}
    return {"outcome": "refused", "pr": pr, "head": head, "wait_for": args.wait_for, "polls": 0,
            "review_gates": policy, "reason": no_external_line(policy, "nothing to wait for")}


# ---------------------------------------------------------------- posting the local review

def read_text(path, what):
    try:
        return pathlib.Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise vd.UsageError(f"the {what} is not UTF-8 text")
    except OSError:
        raise vd.UsageError(f"the {what} cannot be read")


def session_link(line):
    """Whether a line links into an agent's session or conversation: a session URL anywhere in it,
    or the trailer a client adds for one. No git artifact carries either, on any remote."""
    return bool(SESSION_URL.search(line) or SESSION_TRAILER.match(line))


def read_verdict(lines):
    """(verdict, None, line) of a review's one VERDICT line, or (None, why not, line or None)."""
    verdicts = [i for i, l in enumerate(lines) if VERDICT_LINE.fullmatch(l)]
    lookalikes = [i for i, l in enumerate(lines) if i not in verdicts and VERDICT_LOOKALIKE.match(l)]
    if lookalikes:
        n = lookalikes[0] + 1
        return None, f"line {n} is not a VERDICT line: write VERDICT alone on its line and the verdict alone on the next", n
    if not verdicts:
        return None, "no VERDICT line", None
    if len(verdicts) > 1:
        return None, "more than one VERDICT line (lines " + ", ".join(str(i + 1) for i in verdicts) + ")", verdicts[1] + 1
    i = verdicts[0] + 1
    while i < len(lines) and not lines[i].strip():
        i += 1
    value = lines[i].strip() if i < len(lines) else ""
    if value not in VERDICTS:
        return (None, "the line after VERDICT must hold only one of " + ", ".join(VERDICTS),
                i + 1 if i < len(lines) else verdicts[0] + 1)
    return value, None, i + 1


def review_checks(text, header, verdict_re, deny):
    """The checks of a review text before it is posted: [{name, status, detail?, line?}]. HEADER is
    the configured pattern of the review being posted, VERDICT_RE verify-delivery's READY pattern,
    so what passes here is what the delivery check reads. Also returns the SHA the header names."""
    lines = text.splitlines()
    checks, sha = [], None

    def check(name, failure=None, line=None):
        c = {"name": name, "status": "failed" if failure else "passed"}
        if failure:
            c["detail"] = failure
        if line:
            c["line"] = line
        checks.append(c)

    first = lines[0] if lines else ""
    m = header.match(first)
    if not m:
        check("header", "line 1 is not the review header, for example "
                        "[oh-code-review (high) review] reviewed at head <full 40-digit SHA>", 1)
    elif not re.fullmatch(r"[0-9a-fA-F]{40}", m.group("sha")):
        check("header", f"the header names the head by the abbreviated SHA {m.group('sha')}: name its full 40-digit SHA", 1)
    else:
        sha = m.group("sha").lower()
        check("header")

    value, why, line = read_verdict(lines)
    if value == VERDICTS[0] and not verdict_re.search(text):
        why = "the delivery check's verdict pattern does not read this verdict"
    check("verdict", why, line if why else None)

    a = ATTRIBUTION.search(text)
    level = LEVEL.match(first)
    level = level and (level.group("a") or level.group("b"))
    if not a:
        check("attribution", "no attribution line, for example: Review: oh-code-review (high) via Claude Code")
    elif level and a.group("level") != level:
        check("attribution", f"the attribution names level {a.group('level')}, the header {level}",
              text.count("\n", 0, a.start()) + 1)
    else:
        check("attribution")

    private = [i + 1 for i, l in enumerate(lines) if session_link(l)]
    check("session_links", private and "a link into an agent's session or conversation: remove it", private[0] if private else None)
    for name, words, what in deny:
        if words is None:  # a list not used here; WHAT says why
            checks.append({"name": name, "status": "passed", "note": what})
            continue
        denied = words.lines(text)
        if not denied:
            check(name)
            continue
        held = words.what(text) if isinstance(words, DenyFile) else f"an entry of the {what}"
        check(name, f"the text holds {held} (neither the entry nor the line is shown)", denied[0])
    check("size", len(text) > MAX_BODY and f"longer than {MAX_BODY} characters")
    return checks, sha


def send(kind, forge, token, method, path, payload, opener, body=True):
    """One write request to the repository's API path, never retried: (status, the first MAX_ANSWER
    bytes of the answer, or None without BODY). urllib's errors pass through for the caller to name."""
    headers = {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "aiskills-forge-gates"}
    if kind == "github":
        headers.update({"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    headers["Authorization"] = ("token " if kind == "gitea" else "Bearer ") + token
    req = urllib.request.Request(forge.api + forge.repo_path + path, data=json.dumps(payload).encode(),
                                 headers=headers, method=method)
    with (opener or vd.default_opener())(req, timeout=vd.TIMEOUT) as resp:
        return resp.status, resp.read(MAX_ANSWER) if body else None


def post_comment(kind, forge, number, token, body, opener):
    """Create one comment; never retried, since a retry after a lost answer could post twice.
    Returns its URL (or None when the forge gives none)."""
    path = f"/merge_requests/{number}/notes" if kind == "gitlab" else f"/issues/{number}/comments"
    try:
        status, data = send(kind, forge, token, "POST", path, {"body": body}, opener)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise vd.UsageError(f"the forge refused the comment (HTTP {e.code}): the token may not comment here")
        raise vd.Unavailable(f"the forge refused the comment (HTTP {e.code})")
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError):
        raise vd.Unavailable("no answer from the forge: the comment may or may not have been posted; "
                             "look at the pull request before posting again")
    if status not in (200, 201):
        raise vd.Unavailable(f"unexpected HTTP {status}: look at the pull request before posting again")
    try:
        c = json.loads(data.decode("utf-8"))
    except ValueError:
        return None
    return c.get("html_url") or (f"{forge.mr.get('web_url')}#note_{c['id']}" if kind == "gitlab" and c.get("id") else None)


def review_denies(args, env, api_base):
    """The word lists a review is checked against: the private-word file unless the forge's host
    is listed as private, and --deny-file when given; a list not used carries the reason instead."""
    words, path = private_words(env)
    if not words:
        deny = [("private_words", None, off_note(path))]
    elif is_private(remote_host(api_base), private_hosts(env)):
        deny = [("private_words", None, "the forge's host is listed as private: the private-word file is not used")]
    else:
        deny = [("private_words", words, "private-word file")]
    if args.deny_file:
        deny.append(("deny_file", DenyFile(read_text(args.deny_file, "deny file")), "deny file"))
    return deny


class DenyFile:
    """post-review's --deny-file: one entry per line, blank and # lines skipped. An entry is a
    fragment, matched as a substring in any case as released, so a token prefix or a host fragment
    still matches. A line starting with = is a whole-word entry, matched as the word file is
    (whole()). A line starting with \\= is a fragment that begins with =."""

    FRAGMENT, WORD = "a fragment entry, which may match inside a longer word", "a whole-word entry"

    def __init__(self, text):
        self.entries, words = [], []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("="):
                if line[1:].strip():
                    words.append(line[1:].strip())
            else:
                self.entries.append((line[1:] if line.startswith("\\=") else line).lower())
        self.words = Words(words)

    def kinds(self, line):
        """Which kinds of entry LINE holds: a subset of (FRAGMENT, WORD), in that order."""
        return [k for k, hit in ((self.FRAGMENT, any(e in line.lower() for e in self.entries)),
                                 (self.WORD, self.words.hit(line))) if hit]

    def lines(self, text):
        return [i + 1 for i, line in enumerate(text.splitlines()) if self.kinds(line)]

    def what(self, text):
        """The refusal's words for TEXT's hits: the kinds of entry, never the entry or the line."""
        found = [k for k in (self.FRAGMENT, self.WORD) if any(k in self.kinds(l) for l in text.splitlines())]
        return " and ".join(found) + " of the deny file"


def post_review(args, env, api_base, forge, kind, owner, repo, number, token, opener):
    text = read_text(args.body_file, "review file")
    header = dict(args.reviews).get(args.post_as)
    if header is None:
        raise vd.UsageError("--post-as names a review that is not configured (see --review)")
    checks, sha = review_checks(text, header, args.verdict, review_denies(args, env, api_base))
    pr = read_pull(forge, kind, number)
    state = {"name": "state", "state": pr["state"], "status": "passed" if pr["state"] == "open" else "failed"}
    if pr["state"] != "open":
        state["detail"] = "the pull request is merged: a review posted now is ignored by the delivery check" \
            if pr["state"] == "merged" else "the pull request is closed"
    head = {"name": "head", "head_sha": pr["head"], "status": "passed" if sha == pr["head"] else "failed"}
    if sha and sha != pr["head"]:
        head["detail"] = f"the review names {sha[:12]}, the pull request's head is {pr['head'][:12]}: review the current head"
    elif not sha:
        head["detail"] = "the header names no full SHA to compare"
    checks += [state, head]
    doc = {"outcome": None, "pr": {"forge": kind, "repo": f"{owner}/{repo}", "number": number, "url": pr["url"],
                                   "head_sha": pr["head"]}, "checks": checks}
    if any(c["status"] == "failed" for c in checks):
        doc["outcome"] = "refused"
        return doc, EXIT_NOT_READY
    if args.dry_run:
        doc["outcome"] = "dry_run"
        return doc, EXIT_READY
    if not token:
        raise vd.UsageError("posting needs a token that may comment: --anonymous works only with --dry-run")
    doc.update(outcome="posted", comment={"url": post_comment(kind, forge, number, token, text, opener)})
    return doc, EXIT_READY


# ---------------------------------------------------------------- checking text before a push

def commit_messages(revisions, run):
    """[(sha, message)] of the commits git log lists for REVISIONS (a range such as
    origin/main..HEAD, or a list of git log's revision arguments), newest first."""
    revs = [revisions] if isinstance(revisions, str) else list(revisions)
    if isinstance(revisions, str) and revisions.startswith("-"):
        raise vd.UsageError("--commits takes a revision range, not an option")
    try:
        p = run(["git", "log", "-z", "--format=%H%n%B", *revs, "--"], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        raise vd.UsageError(f"git log cannot run: {e}")
    if p.returncode != 0:
        err = p.stderr.decode("utf-8", "replace").strip().splitlines()
        raise vd.UsageError(f"git log {' '.join(revs)} failed" + (f": {err[0]}" if err else ""))
    commits = []
    for record in p.stdout.decode("utf-8", "replace").split("\0"):
        sha, _, message = record.lstrip("\n").partition("\n")
        if sha:
            commits.append((sha, message))
    return commits


def link_hits(sources):
    return [{"source": source, "line": i + 1}
            for source, text in sources for i, line in enumerate(text.splitlines()) if session_link(line)]


def check_links(args, run):
    """The session links in the commit messages and files named: each hit by its source and line,
    never by its text, which is the private link. Also the pushes of these commits that skipped
    the pre-push review gate, which the next review names."""
    commits = [c for r in args.commits for c in commit_messages(r, run)]
    sources = [(f"commit {sha}", message) for sha, message in commits]
    sources += [(f"file {path}", read_text(path, f"file {path}")) for path in args.file]
    hits = link_hits(sources)
    doc = {"outcome": "refused" if hits else "clean", "sources": len(sources), "hits": hits}
    skips = skip_records(run, [sha for sha, _ in commits]) if commits else []
    if skips:
        doc["skips"] = skips
    return doc, EXIT_NOT_READY if hits else EXIT_READY


# ---------------------------------------------------------------- private words

WORDS_VAR = "AISKILLS_PRIVATE_WORDS"
HOSTS_VAR = "AISKILLS_PRIVATE_HOSTS"
WITHHELD = "<private>"
HUNK = re.compile(r"(@+) [^@]*\+(\d+)(?:,\d+)? @+")


WORD_CHAR = re.compile(r"[A-Za-z0-9_]")


def whole(entry):
    """ENTRY's pattern: literal, and bounded only at an edge that is itself a word character. So a
    match never runs on into a longer word, while `creds/` or `.host` still match where a path or
    a name continues them."""
    return ((r"(?<![A-Za-z0-9_])" if WORD_CHAR.match(entry[0]) else "") + re.escape(entry)
            + (r"(?![A-Za-z0-9_])" if WORD_CHAR.match(entry[-1]) else ""))


class Words:
    """Entries matched literally, in any case, as whole words: at an edge of the entry that is a
    letter, a digit or `_`, the neighbouring character must not be one. A match that lies wholly
    inside an allowed literal is no hit. Nothing here ever returns or prints the text it matched."""

    def __init__(self, entries, allowed=()):
        self.entries, self.allowed_literals = list(entries), list(allowed)
        by_length = sorted(set(entries), key=len, reverse=True)
        self.pattern = re.compile("|".join(whole(e) for e in by_length), re.I) if entries else None
        self.allowed = re.compile("|".join(re.escape(a) for a in sorted(set(allowed), key=len, reverse=True)),
                                  re.I) if allowed else None

    def __bool__(self):
        return self.pattern is not None

    def __add__(self, other):
        return Words(self.entries + other.entries, self.allowed_literals + other.allowed_literals)

    def hit(self, text):
        if self.pattern is None or not text:
            return False
        spans = [m.span() for m in self.allowed.finditer(text)] if self.allowed else []
        return any(not any(a <= m.start() and m.end() <= b for a, b in spans) for m in self.pattern.finditer(text))

    def lines(self, text):
        """The 1-based numbers of TEXT's lines that hold a hit."""
        return [i + 1 for i, line in enumerate(text.splitlines()) if self.hit(line)]

    def scrub(self, text):
        """TEXT with every match replaced, allowed or not: the last net before anything is printed."""
        return self.pattern.sub(WITHHELD, text) if self.pattern is not None else text


def read_words(path, what):
    """A word file: one entry per line, blank lines and lines starting with # skipped; a line
    starting with ! is an allowed literal, inside which the entries are no hit."""
    try:
        text = pathlib.Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise vd.UsageError(f"the {what} {path} is not UTF-8 text")
    except OSError:
        raise vd.UsageError(f"the {what} {path} cannot be read")
    entries, allowed = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("!"):
            if line[1:].strip():
                allowed.append(line[1:].strip())
        else:
            entries.append(line)
    return Words(entries, allowed)


def config_dir(env):
    if os.name == "nt" and env.get("APPDATA"):
        return pathlib.Path(env["APPDATA"]) / "aiskills"
    home = env.get("HOME") or os.path.expanduser("~")
    return pathlib.Path(env.get("XDG_CONFIG_HOME") or pathlib.Path(home) / ".config") / "aiskills"


def words_path(env):
    return pathlib.Path(env.get(WORDS_VAR) or config_dir(env) / "private-words")


def private_words(env, path=None):
    """(Words, path) of the machine's private-word file; Words is empty when there is no file."""
    path = pathlib.Path(path) if path else words_path(env)
    return (read_words(path, "private-word file") if path.exists() else Words([])), path


def private_hosts(env):
    path = pathlib.Path(env.get(HOSTS_VAR) or config_dir(env) / "private-hosts")
    return read_words(path, "private-hosts file").entries if path.exists() else []


def remote_host(url):
    """The host of a git remote URL (https://, ssh://, git://, or scp-like user@host:path); None
    for a local path or anything that does not parse, which counts as public."""
    if not url:
        return None
    if "://" in url:
        try:
            return urllib.parse.urlsplit(url).hostname or None
        except ValueError:
            return None
    m = re.match(r"(?:[^@/\\]+@)?([^/\\:@]+):", url)
    return m.group(1).lower() if m and len(m.group(1)) > 1 else None


def is_private(host, hosts):
    host = (host or "").lower().rstrip(".")
    return bool(host) and any(host == h.lower() or host.endswith("." + h.lower()) for h in hosts)


def off_note(path):
    return f"no private-word file at {path}; the private-word check is off"


def git_stream(env, gitdir, args):
    """git's stdout line by line, never held whole: a diff of any size is read in flat memory."""
    try:
        p = subprocess.Popen(["git", "--git-dir", gitdir, *args], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, env=dict(env))
    except OSError as e:
        raise vd.UsageError(f"git cannot run: {e}")
    with p.stdout:
        for raw in p.stdout:
            yield raw.decode("utf-8", "replace").rstrip("\r\n")
    if p.wait() != 0:
        raise vd.UsageError(f"git {args[0]} failed (exit {p.returncode})")


def where(path, index, words):
    """How a hit's file is named: by its path, or by its place when the path itself holds a word."""
    return f"path #{index}" if words.hit(path) else path


def diff_hits(lines, words):
    """The hits in `git log -p` output, by commit and file:line, never by text; and the number of
    binary files, whose content git does not show."""
    hits, binaries = [], 0
    sha, path, index, cols, new, in_hunk = None, None, 0, 1, 0, False
    # The patch being read: its header, whether its new path was named (+++, rename to, copy to)
    # or it deletes the file, and whether its path already hit.
    patch = None

    def new_path(text):
        patch.update(named=True)
        if words.hit(text) and not patch["hit"]:
            patch.update(hit=True)
            hits.append({"commit": sha, "in": "path", "path": f"path #{index}"})

    def end_patch():
        # A patch that never names its new path (an empty new file, a binary file, a mode change)
        # is read by its header, which then holds no other path. A deletion adds no path.
        if patch and not patch["named"] and not patch["gone"]:
            new_path(patch["header"])

    for line in lines:
        if line.startswith("\x01"):
            end_patch()
            sha, path, index, in_hunk, patch = line[1:].strip(), None, 0, False, None
        elif line.startswith("diff "):
            end_patch()
            path, in_hunk = None, False
            index += 1
            patch = {"header": line[5:], "named": False, "gone": False, "hit": False}
        elif in_hunk and line[:1] in (" ", "+", "-", "\\"):
            if line.startswith("\\"):
                continue
            prefix, body = line[:cols], line[cols:]
            if "-" in prefix:
                continue
            if "+" in prefix and words.hit(body):
                hits.append({"commit": sha, "in": "line", "path": where(path or "", index, words), "line": new})
            new += 1
        elif line.startswith("@@"):
            m = HUNK.match(line)
            cols, new, in_hunk = (len(m.group(1)) - 1, int(m.group(2)), True) if m else (1, 0, False)
        elif patch is None:
            continue
        elif line.startswith("deleted file mode"):
            patch.update(gone=True)
        elif line.startswith(("+++ ", "rename to ", "copy to ")):
            text = line[4:] if line.startswith("+++ ") else line.split(" ", 2)[2]
            if text == "/dev/null":
                patch.update(gone=True)
                continue
            path = text[2:] if line.startswith("+++ ") and text.startswith("b/") else text
            new_path(text)
        elif line.startswith("Binary files "):  # its path: a rename's, else the header's
            binaries += 1
    end_patch()
    return hits, binaries


def word_hits_in_commits(revs, words, env, run):
    """The private-word hits in the commits REVS names: their messages, the lines they add and
    the paths they add, each commit on its own; and the count of binary files not read."""
    hits = [{"commit": sha, "in": "message", "line": n}
            for sha, message in commit_messages(revs, run) for n in words.lines(message)]
    gitdir = git(run, "rev-parse", "--absolute-git-dir")
    diff, binaries = diff_hits(git_stream(env, gitdir, [
        "-c", "core.quotePath=false", "log", "-p", "-U0", "-M", "--cc", "--no-ext-diff", "--no-textconv",
        "--no-color", "--src-prefix=a/", "--dst-prefix=b/", "--format=%x01%H", *revs, "--"]), words)
    return hits + diff, binaries


def word_hits_in_tree(top, words, run):
    """The private-word hits in the tracked files of the checkout at TOP, by file:line."""
    names = git(run, "ls-files", "-z", repo=top) or ""
    hits, binaries = [], 0
    for index, name in enumerate(n for n in names.split("\0") if n):
        shown = where(name, index + 1, words)
        if shown != name:
            hits.append({"in": "path", "path": shown})
        try:
            data = (pathlib.Path(top) / name).read_bytes()
        except OSError:
            continue
        if b"\0" in data[:8000]:
            binaries += 1
            continue
        hits += [{"in": "line", "path": shown, "line": n} for n in words.lines(data.decode("utf-8", "replace"))]
    return hits, binaries


def hit_text(h):
    place = {"message": f"message line {h.get('line')}", "path": h.get("path"),
             "ref": f"the name of ref {h.get('ref')}", "tag": f"the message of tag {h.get('ref')}",
             "reason": "the skip reason"}.get(h["in"], f"{h.get('path')}:{h.get('line')}")
    return (f"commit {h['commit']} " if h.get("commit") else "") + place


def check_words(args, env, run):
    words, path = private_words(env, args.words)
    if not words:
        return {"outcome": "off", "words": str(path), "note": off_note(path), "hits": []}, EXIT_READY
    hits, binaries = [], 0
    for r in args.commits:
        if r.startswith("-"):
            raise vd.UsageError("--commits takes a revision range, not an option")
        h, b = word_hits_in_commits([r], words, env, run)
        hits, binaries = hits + h, binaries + b
    if args.tree:
        top = git(run, "rev-parse", "--show-toplevel", repo=args.tree)
        h, b = word_hits_in_tree(top, words, run)
        hits, binaries = hits + h, binaries + b
    doc = {"outcome": "refused" if hits else "clean", "words": str(path), "hits": hits, "binary_files_not_read": binaries}
    return doc, EXIT_NOT_READY if hits else EXIT_READY


# ---------------------------------------------------------------- the pre-push review gate

ZERO_SHA = "0" * 40
LEVELS = ("low", "medium", "high", "max", "ultra")  # a record counts from medium up
SKIP_VAR = "AISKILLS_PRE_PUSH_SKIP"
RECORD_VERDICT = {"clean": VERDICTS[0], "blocker": VERDICTS[1]}  # what the written review says for each --verdict
# Line 1 of a pre-push review: verify-delivery's local forms at every level, and nothing glued to the SHA.
RECORD_HEADER = re.compile(r"\[oh-code-review(?: \((?P<a>low|medium|high|max|ultra)\) review| (?P<b>low|medium|high|max|ultra)"
                           r"| review)\] reviewed at head (?P<sha>[0-9a-fA-F]{7,})(?:\s.*)?")
# Its last line: the attribution, the commit once more, and the verdict. So the end of the file, and not only a text
# somewhere in it, says what was reviewed and decided, whatever the file quotes or was joined with.
RECORD_END = re.compile(r"Review: oh-code-review \((?P<level>low|medium|high|max|ultra)\) via \S.*, head (?P<sha>[0-9a-fA-F]{7,}), "
                        r"(?P<verdict>READY_FOR_HUMAN_MERGE|RETURN_TO_IMPLEMENTATION)[ \t]*")
# A line that opens or closes a fenced block, whatever list or quote it belongs to.
ANY_FENCE = re.compile(r"(?:[ \t>]|[-*+][ \t]|[0-9]+[.)][ \t])*(?:`{3,}|~{3,})")
HOOK_MARKER = "# aiskills pre-push review gate: written by forge_gates.py install-hook"


class Refused(Exception):
    """A local command declined to act; the message says why and what to do."""


def git(run, *args, repo=None, ok=(0,)):
    """git's stdout, stripped; a usage error when git fails (any exit outside OK)."""
    cmd = ["git"] + (["-C", str(repo)] if repo else []) + list(args)
    try:
        p = run(cmd, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        raise vd.UsageError(f"git cannot run: {e}")
    if p.returncode not in ok:
        err = p.stderr.decode("utf-8", "replace").strip().splitlines()
        raise vd.UsageError(f"git {' '.join(args)} failed" + (f": {err[0]}" if err else ""))
    return p.stdout.decode("utf-8", "replace").strip() if p.returncode == 0 else None


def records_dir(run, repo=None):
    """Where the review records live: inside the repository's common git directory, so every
    worktree shares them and nothing there is committed, pushed or shown by git status."""
    return pathlib.Path(git(run, "rev-parse", "--path-format=absolute", "--git-common-dir", repo=repo)) / "aiskills" / "pre-push"


def full_sha(run, rev, repo=None):
    if rev.startswith("-"):
        raise vd.UsageError("--head takes a commit, not an option")
    sha = git(run, "rev-parse", "--verify", "--quiet", rev + "^{commit}", repo=repo, ok=(0, 1))
    if not sha:
        raise vd.UsageError(f"{rev} is not a commit of this repository")
    return sha


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_json(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_record(path):
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


def read_review(path):
    """The text of the review file that every rule reads. The order is fixed: decoded with its line ends as
    they are, then without byte order marks (a Windows shell writes one; files joined into one carry it
    further down), then LF for every line end. A mark between CR and LF would else make a blank line."""
    try:
        text = pathlib.Path(path).read_bytes().decode("utf-8")
    except UnicodeDecodeError:
        raise vd.UsageError("the review file is not UTF-8 text")
    except OSError:
        raise vd.UsageError("the review file cannot be read")
    return text.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n")


def blank(line):
    """Whether Markdown reads LINE as a blank one: no other white space counts."""
    return not line.strip(" \t")


def not_the_reviews_own(lines):
    """Why the one VERDICT line of LINES is not the review's own verdict, or None when it is. No block is
    read, since only a full Markdown reader finds where one ends: a line at the first column after a blank
    line is in no list, quote or indented block, and a closed fenced block has its last fence after it."""
    at = next((i for i, l in enumerate(lines) if l.rstrip(" \t") == "VERDICT"), None)
    if at is None or not blank(lines[at - 1]):
        return "VERDICT must begin its line, with a blank line before it"
    if any(ANY_FENCE.match(l) for l in lines[at + 1:]):
        return "a code fence stands after VERDICT, so it can be an example's: put every fenced block before it"
    value = next((l for l in lines[at + 1:] if not blank(l)), "")
    if value.rstrip(" \t") not in VERDICTS:
        return "the verdict must begin the next line after VERDICT that is not blank"
    return None


def letters(text):
    """TEXT by its letters A to Z alone, so that no mark-up, white space or case in a word makes it another one."""
    return re.sub(r"[^A-Za-z]", "", text).upper()


def other_commit(sha, head):
    """Why SHA does not name HEAD, or None when it does."""
    if len(sha) < len(head):
        return f"it names the commit by the abbreviated SHA {sha[:12]}: name its full SHA"
    return None if sha == head else f"it names another commit ({sha[:12]})"


def written_review_problems(text, head, level, verdict):
    """Why TEXT is not the written review of HEAD at LEVEL with VERDICT; empty when it is. A problem
    repeats nothing of TEXT but the first digits of the SHA it names, a level and a verdict word."""
    lines = text.splitlines()
    problems = []
    m = RECORD_HEADER.fullmatch(lines[0])
    sha = m.group("sha").lower() if m else ""
    if not m or len(sha) > len(head):
        problems.append("header: line 1 is not the header of a written review, for example "
                        "[oh-code-review (medium) review] reviewed at head <full SHA>")
    elif other_commit(sha, head):
        problems.append(f"header: {other_commit(sha, head)}")
    named = m and (m.group("a") or m.group("b"))
    if named and named != level:
        problems.append(f"level: the header says {named}, --level says {level}")
    value, why, _ = read_verdict(lines)
    text_lines = text.split("\n")  # Markdown's lines: splitlines() also ends one at a form feed, for example
    misplaced = value and not_the_reviews_own(text_lines)
    if misplaced:
        why = misplaced
    elif value == VERDICTS[2]:
        why = f"{value}: no review ran, so there is none to record"
    elif value and value != RECORD_VERDICT[verdict]:
        why = f"the review says {value}, --verdict says {verdict}"
    if verdict == "clean" and not why:
        word = next((w for w in VERDICTS[1:] if letters(w) in letters(text)), None)
        why = word and f"a review recorded as clean holds {word} at no place, in any layout or as plain words"
    if why:
        problems.append(f"verdict: {why}")
    last = RECORD_END.fullmatch(next((l for l in reversed(text_lines) if not blank(l)), ""))
    sha = last.group("sha").lower() if last else ""
    if not last or len(sha) > len(head):
        problems.append(f"last line: it must be: Review: oh-code-review ({level}) via <client>, head <full SHA>, "
                        + RECORD_VERDICT[verdict])
    elif other_commit(sha, head):
        problems.append(f"last line: {other_commit(sha, head)}")
    if last and last.group("level") != level:
        problems.append(f"level: the last line says {last.group('level')}, --level says {level}")
    if last and last.group("verdict") != RECORD_VERDICT[verdict]:
        problems.append(f"last line: it says {last.group('verdict')}, --verdict says {verdict}")
    return problems


def record_review(args, run):
    if args.review_file is None:
        raise vd.UsageError("record-review needs the written review of the commit: --review-file FILE "
                            "(write the review's result to a file first, then run record-review alone)")
    head = full_sha(run, args.head, args.repo)
    text = read_review(args.review_file)
    problems = written_review_problems(text, head, args.level, args.verdict) if text.strip() else ["the file is empty"]
    if problems:
        raise Refused(f"the review file is not the written review of {head[:12]}, so nothing is recorded: " + "; ".join(problems))
    record = {"head": head, "level": args.level, "verdict": args.verdict, "time": now(),
              "tool": "forge_gates.py record-review"}
    path = records_dir(run, args.repo) / f"{head}.json"
    write_json(path, record)
    return {"outcome": "recorded", "record": record, "path": str(path)}, EXIT_READY


def review_problem(record, head):
    """Why RECORD does not let HEAD through, or None when it does."""
    if record is None:
        return "no pre-push review is recorded for it"
    if record.get("head") != head:
        return f"its record names another commit ({str(record.get('head'))[:12]})"
    if record.get("verdict") != "clean":
        return f"its recorded review found a blocker (verdict {record.get('verdict')})"
    if record.get("level") not in LEVELS[1:]:
        return f"its recorded review ran at level {record.get('level')}, below medium"
    return None


def skip_records(run, shas, repo=None):
    d = records_dir(run, repo)
    out = []
    for sha in shas:
        r = read_record(d / f"{sha}.skip.json")
        if r is not None:
            out.append({"head": sha, "reason": r.get("reason"), "time": r.get("time")})
    return out


def pre_push_words(args, env, run):
    """The words the push is checked for, and what the result says about the check. A remote
    whose host is listed private is not checked; its host is never named in the result."""
    words, path = private_words(env)
    if not words:
        return words, {"state": "off", "note": off_note(path)}
    url = args.url or git(run, "config", "--get", f"remote.{args.remote}.url", ok=(0, 1)) or args.remote
    if is_private(remote_host(url), private_hosts(env)):
        return Words([]), {"state": "not checked", "note": "the remote's host is listed as private"}
    return words, {"state": "on", "file": str(path)}


def pre_push(args, env, run, stdin):
    """git's pre-push hook: each pushed branch head that adds commits needs a clean review
    recorded at medium or above, its new commits carry no session link, and on a public remote
    no new text (a ref's name, a tag's message, a commit's message, added lines and paths) holds
    a private word."""
    d = records_dir(run)
    words, check = pre_push_words(args, env, run)
    # Checked against the whole word file even for a private remote: the skip record stays local
    # but is a file this tool writes, and no file it writes holds a private word.
    every_word = private_words(env)[0]
    reason = (env.get(SKIP_VAR) or "").strip()
    reason_refused = bool(reason) and every_word.hit(reason)
    if reason_refused:
        reason = ""
    # A push to a URL names no remote: then a commit any remote-tracking branch holds counts as
    # pushed, so history already pushed elsewhere is not read again.
    named = git(run, "config", "--get", f"remote.{args.remote}.url", ok=(0, 1)) is not None
    already = f"--remotes={args.remote}" if named else "--remotes"
    refs, hits, skips, word_hits, binaries = [], [], [], [], 0
    for n, line in enumerate(stdin.read().splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != 4:
            raise vd.UsageError(f"line {n} of git's input is not a pre-push line")
        _, local, remote_ref, remote = parts
        ref = {"ref": remote_ref, "head": local}
        refs.append(ref)
        if local == ZERO_SHA:
            ref.update(status="exempt", detail="a deletion")
            continue
        found = []
        # Replaced against the whole word file even for a private remote: the ref goes into the
        # skip record, a file this tool writes.
        if every_word.hit(remote_ref):
            ref["ref"] = f"#{len(refs)}"
            if words.hit(remote_ref):
                found.append({"in": "ref", "ref": ref["ref"]})
        tag = remote_ref.startswith("refs/tags/")
        if tag and words and git(run, "cat-file", "-t", local) == "tag":
            body = git(run, "cat-file", "tag", local).partition("\n\n")[2]
            if words.hit(body):
                found.append({"in": "tag", "ref": ref["ref"]})
        revs = [local, "--not", already]
        if remote != ZERO_SHA and git(run, "cat-file", "-e", remote + "^{commit}", ok=(0, 1, 128)) is not None:
            revs.append(remote)
        new = git(run, "rev-list", *revs).split()
        if new:
            hits += link_hits([(f"commit {sha}", message) for sha, message in commit_messages(revs, run)])
            skips += [s for s in skip_records(run, new) if s["head"] != local]
            if words:
                h, b = word_hits_in_commits(revs, words, env, run)
                found, binaries = found + h, binaries + b
        word_hits += found
        unreviewed = review_problem(read_record(d / f"{local}.json"), local) if new and not tag else None
        problems = ([unreviewed] if unreviewed else []) + (["it adds text that holds a private word"] if found else [])
        checks = (["review"] if unreviewed else []) + (["private-words"] if found else [])
        if not problems:
            if tag:
                ref.update(status="exempt", detail="a tag")
            elif not new:
                ref.update(status="exempt", detail="it adds no commit the remote lacks")
            else:
                ref["status"] = "reviewed"
        elif reason:
            write_json(d / f"{local}.skip.json", {"head": local, "ref": ref["ref"], "reason": reason,
                                                   "checks": checks, "time": now()})
            ref.update(status="skipped", detail=reason, checks=checks)
        else:
            ref.update(status="refused", detail="; ".join(problems), unreviewed=bool(unreviewed))
    refused = hits or any(r["status"] == "refused" for r in refs)
    doc = {"outcome": "refused" if refused else "clean", "refs": refs, "hits": hits,
           "private_words": dict(check, hits=word_hits, binary_files_not_read=binaries)}
    if reason_refused:
        doc["skip_refused"] = "the skip reason holds a private word (not shown): give another reason"
    if skips:
        doc["skips"] = skips
    return doc, EXIT_NOT_READY if refused else EXIT_READY


def hook_path(run, repo, shared):
    """The pre-push hook file git runs. A hooks directory set in the global or system
    configuration is every repository's: the gate goes there only when SHARED says so."""
    setting = git(run, "config", "--show-scope", "--get", "core.hooksPath", repo=repo, ok=(0, 1))
    if setting:
        scope = setting.split(None, 1)[0]
        if scope in ("global", "system") and not shared:
            raise Refused(f"core.hooksPath is set in the {scope} git configuration ({setting.split(None, 1)[-1]}): "
                          "a hook there runs for every repository of this machine. Pass --shared-hooks-path "
                          "to install the gate there anyway")
    return pathlib.Path(git(run, "rev-parse", "--path-format=absolute", "--git-path", "hooks", repo=repo)) / "pre-push"


def sh_quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def hook_script():
    fg = pathlib.Path(__file__).resolve().as_posix()
    py = pathlib.Path(sys.executable).resolve().as_posix()
    return (f"#!/bin/sh\n{HOOK_MARKER}; remove it with uninstall-hook.\n"
            f"fg={sh_quote(fg)}\npy={sh_quote(py)}\n"
            'if [ ! -f "$fg" ]; then\n'
            '  echo "aiskills pre-push gate: $fg is missing: install forge-gates and run its install-hook again, '
            'or delete $0 to remove the gate" >&2\n'
            "  exit 1\n"
            "fi\n"
            'exec "$py" "$fg" pre-push "$@" >/dev/null\n')


def install_hook(args, run):
    hook = hook_path(run, args.repo, args.shared_hooks_path)
    existed = hook.exists()
    if existed and HOOK_MARKER not in hook.read_text(encoding="utf-8", errors="replace"):
        raise Refused(f"{hook} is a pre-push hook this command did not write: it is left as it is")
    hook.parent.mkdir(parents=True, exist_ok=True)
    with open(hook, "w", encoding="utf-8", newline="\n") as f:
        f.write(hook_script())
    hook.chmod(0o755)
    return {"outcome": "updated" if existed else "installed", "hook": str(hook)}, EXIT_READY


def uninstall_hook(args, run):
    hook = hook_path(run, args.repo, True)
    if not hook.exists():
        return {"outcome": "absent", "hook": str(hook)}, EXIT_READY
    if HOOK_MARKER not in hook.read_text(encoding="utf-8", errors="replace"):
        raise Refused(f"{hook} is a pre-push hook this command did not write: it is left as it is")
    hook.unlink()
    return {"outcome": "removed", "hook": str(hook)}, EXIT_READY


# ---------------------------------------------------------------- CLI

def wait_arguments(w):
    w.add_argument("--head", required=True, help="the full 40-digit SHA of the head that was pushed")
    w.add_argument("--wait-for", default="external", metavar="NAME", help="the configured review to wait for (default external)")
    w.add_argument("--timeout", type=int, default=2700, help="seconds to wait (default 2700)")
    w.add_argument("--interval", type=int, default=60, help=f"seconds between polls (default 60, at least {MIN_INTERVAL})")
    w.add_argument("--failure-pattern", default="could not run", help="regex of the reviewer's failure comment")
    w.add_argument("--request-label", default="review-this",
                   help="the label that requests the review; LABEL:<profile> variants count too (default review-this)")
    return w


def build_parser():
    p = vd.ArgParser(prog="forge_gates.py", description=__doc__.split("\n\n")[0], allow_abbrev=False)
    sub = p.add_subparsers(dest="command", required=True, metavar="{" + ",".join(COMMANDS) + "}")
    w = wait_arguments(vd.add_arguments(sub.add_parser("wait-review", allow_abbrev=False,
                                                       help="wait for the external reviewer's answer for a head")))
    w.add_argument("--review-after", metavar="TIME",
                   help="count only a review created after TIME, a timestamp the forge gave with its offset "
                        "(request-review's resume command names it)")
    q = wait_arguments(vd.add_arguments(sub.add_parser(
        "request-review", allow_abbrev=False, help="add the request label for a head, then wait as wait-review")))
    q.add_argument("--variant", metavar="PROFILE",
                   help="add REQUEST_LABEL:PROFILE instead of the plain label; it must exist on the forge")
    q.add_argument("--in-progress-label", default="hands-reviewing",
                   help="the reviewer's label while a review runs: refused while it is on (default hands-reviewing)")
    q.add_argument("--reviewed-label", default="hands-reviewed",
                   help="the reviewer's label after a review: reported when on, never removed (default hands-reviewed)")
    q.add_argument("--dry-run", action="store_true", help="run every read and refusal, write nothing")
    g = vd.add_arguments(sub.add_parser("gates", allow_abbrev=False,
                                        help="whether the current head is ready for a person to merge"))
    g.add_argument("--draft-prefix", action="append", default=[], metavar="PREFIX",
                   help="a Gitea work-in-progress title prefix; replaces WIP: and [WIP], repeatable")
    vd.add_arguments(sub.add_parser("merge-check", allow_abbrev=False, help="verify-delivery's delivery verdict"))
    r = vd.add_arguments(sub.add_parser("post-review", allow_abbrev=False,
                                        help="post the local review, only in the form the delivery check reads"))
    r.add_argument("--body-file", required=True, metavar="FILE", help="the review text (UTF-8), posted as it is")
    r.add_argument("--post-as", default="local", metavar="NAME", help="the configured review it is (default local)")
    r.add_argument("--deny-file", metavar="FILE",
                   help="text that must not appear (private names), one entry per line; never printed")
    r.add_argument("--dry-run", action="store_true", help="run every check, read the pull request, post nothing")
    c = sub.add_parser("check-links", allow_abbrev=False,
                       help="find session links in commit messages and files before a push; no forge needed")
    c.add_argument("--commits", action="append", default=[], metavar="RANGE",
                   help="the commits to read, as git log takes them (for example origin/main..HEAD); repeatable")
    c.add_argument("--file", action="append", default=[], metavar="FILE",
                   help="a text file to read, such as a pull request description (UTF-8); repeatable")
    cw = sub.add_parser("check-words", allow_abbrev=False,
                        help="find the words of the private-word file in commits or a checkout's tracked files; "
                             "never prints a word or the line it stands in")
    cw.add_argument("--commits", action="append", default=[], metavar="RANGE",
                    help="the commits to read, as git log takes them (for example origin/main..HEAD); repeatable")
    cw.add_argument("--tree", nargs="?", const=".", metavar="DIR",
                    help="read the tracked files of the checkout at DIR (default: the current one)")
    cw.add_argument("--words", metavar="FILE",
                    help=f"the word file (default ${WORDS_VAR}, else private-words in the aiskills config directory)")
    rr = sub.add_parser("record-review", allow_abbrev=False,
                        help="record the pre-push review of a head, which the pre-push hook reads")
    rr.add_argument("--head", required=True, help="the commit reviewed (any name git resolves; recorded by full SHA)")
    rr.add_argument("--level", required=True, choices=LEVELS, help="the review's level; the hook counts medium and above")
    rr.add_argument("--verdict", required=True, choices=("clean", "blocker"),
                    help="clean: every finding fixed or waived; blocker: a finding stands")
    rr.add_argument("--review-file", metavar="FILE",
                    help="required: the written review of that commit. Line 1 is its header, with the full SHA; its "
                         "VERDICT is READY_FOR_HUMAN_MERGE for clean, RETURN_TO_IMPLEMENTATION for blocker; its last "
                         "line is: Review: oh-code-review (LEVEL) via CLIENT, head SHA, and that verdict. Write it "
                         "first, then run record-review alone, never chained with another command")
    rr.add_argument("--repo", metavar="DIR", help="the repository (default: the current directory)")
    pp = sub.add_parser("pre-push", allow_abbrev=False,
                        help="git's pre-push hook: reads git's lines on stdin; the hook install-hook writes runs it")
    pp.add_argument("remote", help="the remote's name (or its URL when the push names none)")
    pp.add_argument("url", nargs="?", help="the remote's URL (unused; git passes it)")
    for name, text in (("install-hook", "write the pre-push hook that runs the review gate"),
                       ("uninstall-hook", "remove the pre-push hook install-hook wrote")):
        h = sub.add_parser(name, allow_abbrev=False, help=text)
        h.add_argument("--repo", metavar="DIR", help="the repository (default: the current directory)")
        if name == "install-hook":
            h.add_argument("--shared-hooks-path", action="store_true",
                           help="install even when core.hooksPath comes from the global or system configuration, "
                                "which puts the gate on every repository that uses it")
    return p


def error_doc(command, e):
    if command == "merge-check":
        return vd.failure(e)
    kind = ("usage" if isinstance(e, vd.UsageError) else "malformed" if isinstance(e, vd.Malformed)
            else "unavailable" if isinstance(e, vd.Unavailable) else "not_found")
    code = {"usage": EXIT_USAGE, "unavailable": EXIT_PENDING, "malformed": EXIT_PENDING}.get(kind, EXIT_NOT_READY)
    error = {"kind": kind, "message": str(e) if kind != "not_found" else "a record the pull request refers to was not found"}
    if command in ("wait-review", "request-review", "post-review") + LOCAL:
        return {"outcome": "error", "error": error}, code
    return {"status": "pending" if code == EXIT_PENDING else "not_ready", "ready": False, "error": error}, code


def skip_note(s):
    return f"the push of {s['head']} skipped the pre-push review gate ({s['time']}): {s['reason']}"


def pre_push_summary(doc):
    lines = []
    for r in doc["refs"]:
        if r["status"] == "refused" and not r.get("unreviewed"):
            lines.append(f"pre-push review gate: {r['ref']} at {r['head']} is refused: {r['detail']}.")
        elif r["status"] == "refused":
            lines += [f"pre-push review gate: {r['ref']} at {r['head']} is refused: {r['detail']}.",
                      "  Run the medium review of this head, fix or have waived every finding, and write its result to a file",
                      f"  whose line 1 is: [oh-code-review (medium) review] reviewed at head {r['head']}",
                      f"  and whose last line is: Review: oh-code-review (medium) via <client>, head {r['head']}, {VERDICTS[0]}",
                      "  Then record it with this command, run alone, never chained with another:",
                      f'    "{pathlib.Path(sys.executable).resolve().as_posix()}" "{pathlib.Path(__file__).resolve().as_posix()}" '
                      f"record-review --head {r['head']} "
                      "--level medium --verdict clean --review-file FILE",
                      "  A record binds to one commit: after an amend, a rebase or an update from the base, "
                      "review the new head and record it."]
        elif r["status"] == "skipped":
            lines.append(f"pre-push review gate SKIPPED for {r['head']}: {r['detail']} "
                         f"(checks skipped: {', '.join(r['checks'])})")
    lines += [f"pre-push: a session link in {h['source']} line {h['line']}: remove it before the push" for h in doc["hits"]]
    pw = doc.get("private_words", {})
    if pw.get("note"):
        lines.append(f"pre-push: {pw['note']}")
    lines += [f"pre-push: a private word in {hit_text(h)} (not shown): remove it before the push" for h in pw.get("hits", [])]
    if pw.get("binary_files_not_read"):
        lines.append(f"pre-push: {pw['binary_files_not_read']} binary file(s) checked by path only")
    if doc.get("skip_refused"):
        lines.append(f"pre-push: {doc['skip_refused']}")
    lines += [f"pre-push: earlier, {skip_note(s)}; the next review names it" for s in doc.get("skips", [])]
    return "\n".join(lines + [f"pre-push: {doc['outcome']}, {len(doc['refs'])} ref(s)"])


def request_summary(doc):
    line = f"request-review: {doc['outcome']} for {doc['head'][:12]}"
    if "reason" in doc:
        return f"{line}: {doc['reason']}"
    parts = [f"{c['name']}: {c['detail']}" for c in doc.get("checks", []) if c["status"] == "failed"]
    parts += [f"a repeat request, allowed by {c['allowed_by']['author']} ({c['allowed_by']['basis']}) at "
              f"{c['allowed_by']['url']}" for c in doc.get("checks", []) if c.get("allowed_by")]
    req = doc.get("request")
    if req:
        said = {True: "added", False: "not added"}.get(req["added"], "may or may not be on")
        if doc["outcome"] == "dry_run":
            said = "would be added"
        parts.append(f"{req['label']} {said}" + (f" ({req['detail']})" if req.get("detail") else ""))
    if doc.get("review"):
        parts.append(f"{doc['review']['verdict']} at {doc['review']['url']}")
    if doc.get("error"):
        parts.append(f"{doc['error']['kind']} error: {doc['error']['message']}")
    if doc.get("last_error") and not doc.get("review"):
        parts.append(doc["last_error"])
    if doc.get("reviews", {}).get("summary"):
        parts.append(doc["reviews"]["summary"])
    if doc.get("reviewed_label", {}).get("on"):
        parts.append(f"{doc['reviewed_label']['name']} is on: remove it by hand")
    owners = doc.get("scope_owners") or {}
    if owners.get("status") in ("missing", "unknown"):
        parts.append(f"scope owners {owners['status']}: {owners['detail']}")
    return line + (": " + "; ".join(parts) if parts else "")


def summary(command, doc):
    if "policy_unknown" in (doc.get("outcome"), doc.get("status"), doc.get("verdict")):
        return f"{command}: {doc['review_gates']['detail']}"
    if command == "request-review" and "head" in doc:
        return request_summary(doc)
    if "error" in doc and command != "merge-check":
        return f"{command}: {doc['error']['kind']} error: {doc['error']['message']}"
    if command == "merge-check":
        return f"merge-check: {doc['verdict']}" + (f": {doc['error']['message']}" if "error" in doc else "")
    if command == "check-links":
        return (f"check-links: {doc['outcome']}, {doc['sources']} source(s)"
                + "".join(f"; a session link in {h['source']} line {h['line']}" for h in doc["hits"])
                + "".join(f"; {skip_note(s)}" for s in doc.get("skips", [])))
    if command == "check-words":
        if doc["outcome"] == "off":
            return f"check-words: {doc['note']}"
        return (f"check-words: {doc['outcome']}, {len(doc['hits'])} hit(s)"
                + "".join(f"; a private word in {hit_text(h)}" for h in doc["hits"])
                + (f"; {doc['binary_files_not_read']} binary file(s) checked by path only"
                   if doc.get("binary_files_not_read") else ""))
    if command == "record-review":
        r = doc["record"]
        return f"record-review: recorded {r['level']} {r['verdict']} for {r['head']}"
    if command in ("install-hook", "uninstall-hook"):
        return f"{command}: {doc['outcome']}: {doc['hook']}"
    if command == "pre-push":
        return pre_push_summary(doc)
    if command == "post-review":
        failed = [f"{c['name']}" + (f" (line {c['line']})" if c.get("line") else "") + f": {c['detail']}"
                  for c in doc["checks"] if c["status"] == "failed"]
        return (f"post-review: {doc['outcome']} at {doc['pr']['head_sha'][:12]}"
                + (f": {doc['comment']['url']}" if doc.get("comment", {}).get("url") else "")
                + ("; " + "; ".join(failed) if failed else ""))
    if command == "wait-review":
        line = f"wait-review: {doc['outcome']} for {doc['head'][:12]} after {doc['polls']} poll(s)"
        if doc.get("reason"):
            return f"{line}: {doc['reason']}"
        review = doc.get("review")
        return line + (f": {review['verdict']} at {review['url']}" if review else
                       f": {doc['last_error']}" if doc.get("last_error") else "")
    reasons = []
    for c in doc["checks"]:
        if c["name"] == "reviews":
            reasons += [f"review {r['review']} {r['status']}" for r in c["reviews"] if r["status"] != "ready"]
            if c.get("detail"):
                reasons.append(f"reviews {c['status']} ({c['detail']})")
        elif c["status"] != "passed":
            reasons.append(f"{c['name']} {c['status']}" + (f" ({c['detail']})" if c.get("detail") else ""))
    if doc["status"] == "scope_decision":
        held = sorted({r["review"] for r in doc["scope_decision"]})
        return (f"gates: a scope decision at {doc['pr']['head_sha']}: review " + ", ".join(held)
                + " returned it for a scope change only (SCOPE-DECISION:); no code is asked for: a comment on the "
                "pull request from an account that binds confirms it, then request the review again at this head")
    if doc["status"] == "person_merge_only":
        held = sorted({r["review"] for r in doc["owner_risk"]})
        return (f"gates: ready for a person's merge only at {doc['pr']['head_sha']}: OWNER-RISK in review "
                + ", ".join(held) + "; no merge follows from this answer by itself: ask the person")
    note = policy_note(doc.get("review_gates"))
    if note:
        reasons.append(note)
    return f"gates: {doc['status']} at {doc['pr']['head_sha'][:12]}" + (": " + "; ".join(reasons) if reasons else "")


class Scrubbed:
    """A text stream that withholds every private word written to it."""

    def __init__(self, stream, words):
        self.stream, self.words = stream, words

    def write(self, text):
        return self.stream.write(self.words.scrub(text))

    def flush(self):
        getattr(self.stream, "flush", lambda: None)()


def main(argv=None, env=None, stdout=None, stderr=None, opener=None, sleep=time.sleep, clock=time.time, run=subprocess.run,
         stdin=None):
    env = os.environ if env is None else env
    stdout, stderr = stdout or sys.stdout, stderr or sys.stderr
    argv = sys.argv[1:] if argv is None else argv
    command = argv[0] if argv and argv[0] in COMMANDS else None
    if vd is None:
        message = ("forge-gates needs the verify-delivery skill installed next to it (skills/verify-delivery): "
                   "install both, for example install.sh -s forge-gates")
        stdout.write(json.dumps({"error": {"kind": "usage", "message": message}}, indent=2) + "\n")
        stderr.write(f"forge-gates: {message}\n")
        return EXIT_USAGE
    # The last net: whatever these commands print passes through the private-word file's scrub,
    # whatever path the text took. The checks themselves report positions, never text.
    if command in LOCAL + ("post-review",):
        try:
            net = private_words(env)[0]
        except vd.UsageError:
            net = Words([])
        stdout, stderr = Scrubbed(stdout, net), Scrubbed(stderr, net)
    token = args = None
    try:
        try:
            args = build_parser().parse_args(argv)
        except SystemExit as e:  # --help
            return EXIT_USAGE if e.code else 0
        if command == "check-words" and args.words:
            try:
                chosen = read_words(args.words, "private-word file")
            except vd.UsageError:
                chosen = Words([])
            stdout.words = stderr.words = stdout.words + chosen
        if command in LOCAL:
            try:
                if command == "check-links":
                    if not args.commits and not args.file:
                        raise vd.UsageError("check-links needs --commits RANGE or --file FILE")
                    doc, code = check_links(args, run)
                elif command == "check-words":
                    if not args.commits and not args.tree:
                        raise vd.UsageError("check-words needs --commits RANGE or --tree [DIR]")
                    doc, code = check_words(args, env, run)
                elif command == "record-review":
                    doc, code = record_review(args, run)
                elif command == "pre-push":
                    doc, code = pre_push(args, env, run, stdin or sys.stdin)
                else:
                    doc, code = (install_hook if command == "install-hook" else uninstall_hook)(args, run)
            except Refused as e:
                doc, code = {"outcome": "refused", "reason": str(e)}, EXIT_NOT_READY
            vd.emit(doc, stdout, None)
            stderr.write((f"{command}: refused: {doc['reason']}" if "reason" in doc else summary(command, doc)) + "\n")
            return code
        kind, api_base, owner, repo, number, token = resolve(args, env, run)
        args.policy = None
        if command in ("wait-review", "request-review"):
            check_wait_args(args, kind)  # a usage error is one with or without a policy
        if command == "request-review" and args.wait_for != "external":
            raise vd.UsageError("request-review asks for the external review: --wait-for must be external")
        # The record governs a wait only for the external review; a wait for another configured review is
        # as before in every state of the record.
        governed = command in POLICY_COMMANDS and not (command == "wait-review" and args.wait_for != "external")
        doc = None
        if governed:
            args.policy, unknown = review_policy(args, env, kind, api_base, owner, repo)
            if unknown:  # every command stops here, before any forge read
                doc, code = policy_stop(command, args, kind, owner, repo, number, unknown), EXIT_POLICY_UNKNOWN
            else:
                try:
                    vd.apply_external_review(args, args.policy["external_review"], args.policy.get("external_reviewer"))
                except vd.UsageError as e:
                    if args.policy["source"] != "former":
                        raise
                    args.former_refused = True  # the refusal names its own remedy, once
                    compiled, named = args.configured[:2]
                    if named and "local" not in {name for name, _ in compiled}:  # a record would not make this set pass
                        raise vd.UsageError(f"{e}: name the local review `local` in --review") from None
                    raise vd.UsageError(former_refusal(args.policy["project"], e)) from None
                if args.policy["external_review"] == "none" and command in ("wait-review", "request-review"):
                    doc = policy_none_refusal(command, args, kind, owner, repo, number, args.policy)
                    code = EXIT_NOT_READY
        if doc is None:
            if command in ("wait-review", "request-review"):
                check_wait_reviews(args, kind)
            forge = vd.make_forge(token, kind, api_base, owner, repo, opener, sleep)
            if command == "merge-check":
                doc, code = vd.deliver(args, forge, kind, owner, repo, number)  # verify-delivery's document, as it is
            elif command == "gates":
                try:
                    doc, code = gates(args, forge, kind, owner, repo, number)
                except vd.SHAPE_ERRORS as e:  # a malformed answer: pending, never ready and never a traceback
                    raise vd.malformed(e)
            elif command == "post-review":
                doc, code = post_review(args, env, api_base, forge, kind, owner, repo, number, token, opener)
            elif command == "request-review":
                doc, code = request_review(args, forge, kind, owner, repo, number, token, opener, clock, sleep)
            else:
                doc, code = wait_review(args, forge, kind, owner, repo, number, clock, sleep)
    except (vd.UsageError, vd.Unavailable, vd.NotFound) as e:
        doc, code = error_doc(command, e)
    policy = getattr(args, "policy", None)
    if policy and policy["source"] == "former" and "review_gates" not in doc:  # which rule applied, and why
        doc["review_gates"] = dict(policy)
    vd.emit(doc, stdout, token)
    line = summary(command, doc) if command else f"forge-gates: {doc['error']['message']}"
    note = policy_note(getattr(args, "policy", None)) if command == "merge-check" else None
    if note:  # the document stays verify-delivery's; the line says where its reviews came from
        line += f"; {note}"
    if policy and policy["source"] == "former" and not getattr(args, "former_refused", False):  # once per command
        line += f"; {former_line(policy['project'])}"
    if token and len(token) >= 8:
        line = line.replace(token, "***")
    stderr.write(line + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
