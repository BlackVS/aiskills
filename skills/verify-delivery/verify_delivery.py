#!/usr/bin/env python3
"""Confirm from the forge that a pull (or merge) request was delivered: reviewed at its
final head, merged (by a person, by default), merged content equal to the
reviewed content, and CI green on the merge commit.

Read-only: every request is an HTTP GET. It never merges, comments, labels or
pushes. Standard library only.

    python3 verify_delivery.py --pr https://github.com/OWNER/REPO/pull/7   # token from Git's credential helper
    GITHUB_TOKEN_FILE=/path/to/token python3 verify_delivery.py --pr https://github.com/OWNER/REPO/pull/7
    GITEA_TOKEN_FILE=/path/to/token  python3 verify_delivery.py --pr https://git.example.org/OWNER/REPO/pulls/7 \\
        --api-base https://git.example.org/api/v1
    GITLAB_TOKEN_FILE=/path/to/token python3 verify_delivery.py --pr https://gitlab.example.org/GROUP/REPO/-/merge_requests/7

Prints one JSON document on stdout. Exit codes: 0 confirmed (or confirmed_after_repair,
with --ci-repaired-by), 3 not confirmed, 4 pending or retryable (the API was unavailable), 2 usage error. See SKILL.md.
"""
import argparse, datetime, hashlib, json, os, re, socket, subprocess, sys, time, traceback, urllib.error, urllib.parse, urllib.request

EXIT_CONFIRMED, EXIT_USAGE, EXIT_NOT_CONFIRMED, EXIT_PENDING = 0, 2, 3, 4
# confirmed_after_repair: the merge commit's own CI failed, and the later merge commit that
# --ci-repaired-by names is green on every check; only the caller's own flag asks for this reading
DELIVERED = ("confirmed", "confirmed_after_repair")
TIMEOUT = 20        # seconds per request
CREDENTIAL_TIMEOUT = 30  # seconds for Git's credential helper to answer
MAX_PAGES = 20      # per listing; 20 pages of 50-100 items is far past any real pull request
MAX_REF = 512       # bytes per evidence ref
MAX_EVIDENCE = 16   # evidence entries
MAX_DIFF = 8 << 20  # bytes per diff read for the patch identity; a larger one is not read (pending)
MAX_JSON = 32 << 20  # bytes per JSON response; a larger one is not read (pending)
MAX_ERROR = 64 << 10  # bytes read from an HTTP error response's body; the rest is never read
MAX_REBASED = 100   # commits of a rebase merge walked back to find its base; a longer one is not read
SHA = r"(?P<sha>[0-9a-fA-F]{7,40})"

# The review comment format of the oh-code-review skill (references/dispositions.md):
# "[<reviewer> review] reviewed at head <sha>", then a VERDICT line. The local review is posted as
# "[oh-code-review (high) review]", "[oh-code-review high]" or, without its level,
# "[oh-code-review review]" (#89); the level-less form does not show the level.
DEFAULT_REVIEWS = [
    ("local", rf"(?m)^\[oh-code-review(?: \((?:high|max|ultra)\) review| (?:high|max|ultra)| review)\]"
              rf" reviewed at head {SHA}\b"),
    ("external", rf"(?m)^\[(?!oh-code-review\b)[^\]\n]+ review\] reviewed at head {SHA}\b"),
]
# The value is the first non-blank line after VERDICT: blank lines between them are allowed
# (reviewers write both layouts), prose is not.
DEFAULT_VERDICT = r"(?m)^[ \t]*VERDICT[ \t]*\r?\n(?:[ \t]*\r?\n)*[ \t]*READY_FOR_HUMAN_MERGE\b"
# The values of a project's external review policy (aimem's review gates record, or --external-review).
EXTERNAL_REVIEWS = ("required", "none")
# GitHub author_association values that count as the repository trusting a review's author.
TRUSTED_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}

# The CI words of each forge, as its API reference documents them. Check 4 passes a run only on a pass
# word and fails it only on a failure word; any other value, a word the forge does not document or one
# that cannot be read, is pending: no failure the forge reported, so --ci-repaired-by never repairs it.
# GitHub, "Check runs" (REST): a run that is not "completed" is pending whatever its conclusion holds;
# a completed run's conclusion is one of success, neutral, skipped, failure, cancelled, timed_out,
# action_required, stale and startup_failure.
GITHUB_PASS = {"success", "neutral", "skipped"}
GITHUB_FAIL = {"failure", "cancelled", "timed_out", "action_required", "stale", "startup_failure"}
# Gitea, "Get a commit's combined status by branch/tag/commit reference" (CommitStatusState): pending,
# success, error, failure, warning.
GITEA_PASS = {"success"}
GITEA_PENDING = {"pending"}
GITEA_FAIL = {"error", "failure", "warning"}
# GitLab, "Pipelines API" (status). Only success passes: a skipped pipeline ran no job at all (a
# "[skip ci]" in the merge commit's message is enough), unlike one skipped GitHub check. A manual one
# waits for a person, so it is pending; failed, canceled and skipped fail.
GITLAB_PASS = {"success"}
GITLAB_PENDING = {"created", "waiting_for_resource", "preparing", "pending", "running", "scheduled",
                  "manual", "waiting_for_callback", "canceling"}
GITLAB_FAIL = {"failed", "canceled", "skipped"}
PIPELINE = "pipeline"  # the name a GitLab pipeline without one is shown under


class UsageError(Exception):
    """The invocation cannot work: fix the arguments, the token or the reference (exit 2)."""


class Unavailable(Exception):
    """The forge did not answer usefully right now; retry later (exit 4)."""


class NotFound(Exception):
    pass


class Malformed(Unavailable):
    """The forge's answer is not of the shape it documents: a field absent, null or of another type
    where a decision reads it. Pending (exit 4), never passed: a later answer may be whole."""


# The errors a read of a malformed answer raises: a missing key, a value of another type, a text
# that does not encode. At the boundary of a read-only command they become Malformed.
SHAPE_ERRORS = (AttributeError, TypeError, KeyError, IndexError, ValueError)


def malformed(e):
    """Malformed naming the exception and the function it was raised in."""
    tb = traceback.extract_tb(e.__traceback__)
    where = tb[-1].name if tb else "?"
    return Malformed(f"a forge answer is not of the shape it documents ({type(e).__name__} in {where})")


# ---------------------------------------------------------------- HTTP

class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: urllib would resend the Authorization header to
    wherever it points. The 3xx comes back as an HTTP error instead."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def default_opener(*handlers):
    return urllib.request.build_opener(NoRedirect(), *handlers).open


class Http:
    """GET-only JSON client. One retry, and only on a clear network error."""

    def __init__(self, token, kind, opener=None, sleep=time.sleep, timeout=TIMEOUT):
        self._token = token
        self._kind = kind
        self._open = opener or default_opener()
        self._sleep = sleep
        self._timeout = timeout

    def get(self, url, accept=None, limit=None):
        """(status, headers, body). At most limit + 1 bytes of a body are read, and at most
        MAX_ERROR bytes of an error response's body, so no response is read without a bound."""
        limit = MAX_JSON if limit is None else limit
        headers = {"Accept": "application/json", "User-Agent": "aiskills-verify-delivery"}
        if self._kind == "github":
            headers["Accept"] = "application/vnd.github+json"
            headers["X-GitHub-Api-Version"] = "2022-11-28"
        if accept:
            headers["Accept"] = accept
        if self._token:
            headers["Authorization"] = ("token " if self._kind == "gitea" else "Bearer ") + self._token
        for attempt in (1, 2):
            req = urllib.request.Request(url, headers=headers, method="GET")
            try:
                with self._open(req, timeout=self._timeout) as resp:
                    body = resp.read(limit + 1)
                    return resp.status, {k.lower(): v for k, v in resp.headers.items()}, body
            except urllib.error.HTTPError as e:
                hdrs = {k.lower(): v for k, v in (e.headers or {}).items()}
                return e.code, hdrs, e.read(MAX_ERROR) if e.fp else b""
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as e:
                if attempt == 2:
                    reason = getattr(e, "reason", e)
                    raise Unavailable(f"network error after one retry: {type(reason).__name__}")
                self._sleep(1)


class Forge:
    """The few read endpoints this check needs, for GitHub and Gitea (GitLabForge translates them)."""

    def __init__(self, http, kind, api_base, owner, repo):
        self.http, self.kind = http, kind
        self.api = api_base.rstrip("/")
        self.origin = urllib.parse.urlsplit(self.api)[:2]
        self.repo_path = f"/repos/{urllib.parse.quote(owner, safe='')}/{urllib.parse.quote(repo, safe='')}"

    def _fetch(self, url, accept=None, limit=None):
        limit = MAX_JSON if limit is None else limit
        status, headers, body = self.http.get(url, accept, limit) if accept else self.http.get(url)
        if status == 200 and len(body) > limit:
            raise Unavailable(f"the response is larger than {limit} bytes")
        if status == 200 and accept:
            return body, headers  # a diff stays bytes: its identity is computed without decoding
        if status == 200:
            try:
                return json.loads(body.decode("utf-8")), headers
            except ValueError:
                raise Unavailable("the forge returned a response that is not JSON")
        if status == 404:
            raise NotFound(url)
        if status == 401:
            raise UsageError("the forge rejected the token (HTTP 401)")
        if status == 429 or (status == 403 and headers.get("x-ratelimit-remaining") == "0"):
            raise Unavailable(f"rate limited (HTTP {status})")
        if status == 403:
            raise UsageError("the token may not read this repository (HTTP 403)")
        if 300 <= status < 400:
            raise UsageError(f"the forge redirected the request (HTTP {status}); redirects are not followed, "
                             "so give the API base and repository the forge uses now")
        if status >= 500:
            raise Unavailable(f"the forge answered HTTP {status}")
        raise Unavailable(f"unexpected HTTP {status}")

    def get(self, path):
        return self._fetch(self.api + self.repo_path + path)[0]

    def diff(self, path):
        """A diff as raw bytes, from GitHub's compare API (diff media type) or a Gitea .diff endpoint."""
        accept = "application/vnd.github.diff" if self.kind == "github" else "text/plain"
        return self._fetch(self.api + self.repo_path + path, accept=accept, limit=MAX_DIFF)[0]

    def get_or_none(self, path):
        try:
            return self.get(path)
        except NotFound:
            return None

    def pull_heads(self, number):
        """Every head the pull request had, or None where the forge keeps no such list. GitHub's
        and Gitea's commit lists lose a head that was force-pushed away, and a commit made to share
        its abbreviation could then stand alone in them: there an abbreviated SHA is never expanded."""
        return None

    def pages(self, path, key=None, strict=False):
        """A listing across pages. Follows Link rel="next" only on the API's own host,
        so the token is never sent anywhere else. A next page that cannot be followed
        is an error: a partial listing could hide a later review or a failed check.
        STRICT (the repair's read only): a page that is not a list of objects, under KEY
        when given, refuses instead of counting as empty."""
        sep = "&" if "?" in path else "?"
        url = self.api + self.repo_path + path + sep + ("limit=50" if self.kind == "gitea" else "per_page=100")
        items = []
        for _ in range(MAX_PAGES):
            data, headers = self._fetch(url)
            items.extend(listed(data, key, path) if strict else self.page(data, key, path))
            nxt = next_link(headers.get("link", ""))
            if not nxt:
                return items
            if urllib.parse.urlsplit(nxt)[:2] != self.origin:
                raise UsageError("the forge's next-page link points to another host, so the listing "
                                 "cannot be read in full; give the API base the forge itself uses")
            url = nxt
        raise Unavailable(f"more than {MAX_PAGES} pages of {path}")


    def page(self, data, key, path):
        """The page's list (under KEY when given), or Malformed when it is not a list of objects.
        Gitea answers a commit with no status yet with "statuses": null, which is no statuses."""
        if key and self.kind == "gitea" and key == "statuses" and isinstance(data, dict) and key in data and data[key] is None:
            return []
        try:
            return listed(data, key, path)
        except Refused as e:
            raise Malformed(f"a forge answer is not of the shape it documents (Refused in listed: {e})")


def listed(data, key, path):
    """The page's list (under KEY when given), or Refused when it is not a list of objects."""
    page = (data.get(key) if isinstance(data, dict) else None) if key else data
    if not isinstance(page, list) or not all(isinstance(item, dict) for item in page):
        raise Refused(f"a page of {path.split('?')[0]} is not a list of objects")
    return page


def next_link(header):
    for part in header.split(","):
        m = re.match(r'\s*<([^>]+)>\s*;\s*rel="?next"?', part)
        if m:
            return m.group(1)
    return None


def gitlab_merged(mr):
    """(merged commit, how) of a merged merge request: the merge commit, else the squash commit (a
    fast-forward squash), else the head itself (a fast-forward merge, also when GitLab reports the
    head as the merge commit). Check 2 and --ci-repaired-by read it this one way. Each SHA is sent
    always, null or a full SHA: an absent key or another value is Malformed, never read as "no
    merge commit"."""
    typed(mr, "sha", "sha", "a GitLab merge request's sha")
    for f in ("merge_commit_sha", "squash_commit_sha"):
        typed(mr, f, "sha", f"a GitLab merge request's {f}", nullable=True)
    if mr.get("merge_commit_sha") and mr["merge_commit_sha"] != mr.get("sha"):
        return mr["merge_commit_sha"], "squash and merge commit" if mr.get("squash_commit_sha") else "merge commit"
    if mr.get("squash_commit_sha"):
        return mr["squash_commit_sha"], "fast-forward squash"
    return mr.get("sha"), "fast-forward"


class GitLabForge(Forge):
    """GitLab's merge request API read through the requests verify() makes of GitHub and Gitea:
    each one is translated, and each answer normalised to the shape the checks read.

    A merge request is the pull request; its notes, without the system notes, are its comments
    (GitLab approvals carry no text, so there are no formal reviews). The merged commit is the
    merge commit, else the squash commit (a fast-forward squash), else the head itself (a
    fast-forward merge). Commits have no tree id, so tree equality is a straight compare with no
    diffs; a diff is rebuilt from a three-dot compare. Post-merge CI is the latest pipeline on
    the merged commit for the target branch with source push."""

    def __init__(self, http, kind, api_base, owner, repo):
        super().__init__(http, kind, api_base, owner, repo)
        self.repo_path = "/projects/" + urllib.parse.quote(f"{owner}/{repo}", safe="")
        self.mr = {}  # the merge request, once read: its web URL and target branch are needed later

    def get(self, path):
        m = re.fullmatch(r"/pulls/(\d+)", path)
        if m:
            return self.pull(m.group(1))
        m = re.fullmatch(r"/git/commits/([0-9a-f]+)", path)
        if m:
            c = super().get(f"/repository/commits/{m.group(1)}")
            web_url = c.get("web_url")  # an answer that is not an object raises here, and its reader names it
            parents = typed(c, "parent_ids", "list", "a GitLab commit's parent_ids", nullable=True, absent=True) or []
            return {"sha": typed(c, "id", "sha", "a GitLab commit's id"), "html_url": web_url,
                    "message": typed(c, "message", "string", "a GitLab commit's message", nullable=True, absent=True),
                    "parents": [{"sha": typed({"sha": p}, "sha", "sha", "a GitLab commit's parent id")} for p in parents]}
        raise NotFound(path)  # nothing else is read on GitLab

    def pull(self, iid):
        mr = self.mr = super().get(f"/merge_requests/{iid}")
        # the fields a decision reads, each of the type GitLab documents (nullable where it says so)
        typed(mr, "state", "text", "a GitLab merge request's state")
        typed(mr, "target_branch", "text", "a GitLab merge request's target_branch")
        refs = typed(mr, "diff_refs", "object", "a GitLab merge request's diff_refs", nullable=True)
        if refs is not None:
            typed(refs, "base_sha", "sha", "a GitLab merge request's diff_refs.base_sha", nullable=True)
        # merge_user came beside the deprecated merged_by: either may be absent, never both on a merge
        if mr["state"] == "merged" and not ("merge_user" in mr or "merged_by" in mr):
            raise Malformed("a forge answer is not of the shape it documents "
                            "(a merged GitLab merge request has neither merge_user nor merged_by)")
        for f in ("merge_user", "merged_by"):
            if typed(mr, f, "object", f"a GitLab merge request's {f}", nullable=True, absent=True) is not None:
                typed(mr[f], "id", "integer", f"a GitLab merge request's {f}.id")
        state = {"opened": "open", "locked": "open"}.get(mr.get("state"), mr.get("state"))
        merged = mr.get("state") == "merged"
        merged_sha = merged_as = base = None
        if merged:
            merged_sha, merged_as = gitlab_merged(mr)
            if merged_as == "fast-forward":
                # a fast-forward: the head is the merged commit, and the base the request started from
                # (its first parent is only the request's previous commit). Without its base the change
                # cannot be told apart from the commits under it: False (not None) makes the content
                # check fail instead of comparing from the first parent
                base = (mr.get("diff_refs") or {}).get("base_sha") or False
        user = mr.get("merge_user") or mr.get("merged_by")
        merged_by = None
        if user:
            # the bot flag is only on the user record, not on the merge request's user object
            account = self.user(user.get("id"))
            merged_by = {"login": user.get("username"), "id": user.get("id"), "bot": account.get("bot")}
        return {"state": state, "merged": merged, "merged_at": mr.get("merged_at"), "merge_commit_sha": merged_sha,
                "merged_as": merged_as, "merged_base": base, "html_url": mr.get("web_url"),
                "head": {"sha": mr.get("sha")}, "base": {"ref": mr.get("target_branch")}, "merged_by": merged_by}

    def user(self, uid):
        if uid is None:
            return {}
        try:
            record = self._fetch(f"{self.api}/users/{int(uid)}")[0]
        except NotFound:
            return {}
        typed({"user": record}, "user", "object", "a GitLab user record")
        typed(record, "bot", "boolean", "a GitLab user record's bot flag", absent=True)
        return record

    def pages(self, path, key=None, strict=False):
        m = re.fullmatch(r"/issues/(\d+)/comments", path)
        if m:
            url = self.mr.get("web_url") or ""
            notes = super().pages(f"/merge_requests/{m.group(1)}/notes?sort=asc&order_by=created_at", strict=strict)
            if strict:  # every note is checked before the system-note filter can drop one
                for n in notes:
                    author = n.get("author")
                    strict_comment({"body": n.get("body"), "created_at": n.get("created_at"), "system": n.get("system"),
                                    "author": author.get("username") if isinstance(author, dict) else None}, "gitlab")
            return [{"body": n.get("body"), "created_at": n.get("created_at"), "updated_at": n.get("updated_at"),
                     "html_url": f"{url}#note_{n.get('id')}", "user": {"login": (n.get("author") or {}).get("username")},
                     "system": n.get("system")}
                    for n in notes if n.get("system") is not True]
        if re.fullmatch(r"/pulls/\d+/reviews", path):
            return []  # approvals carry no text: nothing to read
        return super().pages(path, key, strict)

    def pull_heads(self, number):
        """(heads, all): the head of every version the merge request had (a version is kept for
        each push while it is open, a force-push included), and those with its commits. An
        abbreviation is expanded only to a version's head, and only when it matches nothing else
        in either list, so a commit made to share it never stands in for a head that was pushed
        away. None without the versions."""
        def sha(v, field):
            s = v.get(field)
            if not (isinstance(s, str) and re.fullmatch(r"[0-9a-fA-F]{40}", s)):
                raise Malformed(f"a forge answer is not of the shape it documents (a GitLab {field} that is not a SHA)")
            return s.lower()

        try:
            heads = [sha(v, "head_commit_sha") for v in super().pages(f"/merge_requests/{number}/versions")]
        except NotFound:
            return None
        try:
            commits = [sha(c, "id") for c in super().pages(f"/merge_requests/{number}/commits")]
        except NotFound:
            commits = []
        return heads, heads + commits

    def compare(self, a, b, straight=False):
        data = super().get(f"/repository/compare?from={a}&to={b}" + ("&straight=true" if straight else "&unidiff=true"))
        if typed(data, "compare_timeout", "boolean", "a GitLab compare's compare_timeout", absent=True):
            # despite its name, GitLab sets it when the diff overflows its limits: lasting, not a timeout
            raise ValueError("the change is past GitLab's diff limits, so GitLab does not return it in full")
        diffs = data.get("diffs")
        if not isinstance(diffs, list):
            raise Malformed("a forge answer is not of the shape it documents (a GitLab compare without its list of diffs)")
        return diffs

    def same_tree(self, a, b):
        """Whether commits A and B have the same tree: a straight compare between them has no diffs.
        False when GitLab cannot list them all; the patch identity then decides (and fails the same way)."""
        try:
            return a == b or not self.compare(a, b, straight=True)
        except ValueError:
            return False

    def diff(self, path):
        m = re.fullmatch(r"/compare/([0-9a-f]+)\.\.\.([0-9a-f]+)", path)
        if not m:
            raise NotFound(path)
        return gitlab_diff(self.compare(m.group(1), m.group(2)))

    def merge_base(self, a, b):
        """GitLab's own answer for the merge base of commits A and B (the commit record)."""
        return super().get(f"/repository/merge_base?refs[]={a}&refs[]={b}")

    def merge_requests_of(self, sha):
        """GitLab's merge requests of commit SHA, as it lists them."""
        return super().pages(f"/repository/commits/{sha}/merge_requests")

    def pipelines(self, sha, strict=False):
        target = urllib.parse.quote(self.mr.get("target_branch") or "", safe="")
        # newest first: the latest pipeline is the one that counts, as GitHub's filter=latest does for checks
        return super().pages(f"/pipelines?sha={sha}&ref={target}&source=push&order_by=id&sort=desc", strict=strict)


def git_path(prefix, path):
    """PREFIX + PATH as git writes it in a diff header: quoted, with C escapes and octal bytes,
    when it has a control character, a quote, a backslash or a byte past ASCII."""
    raw = (prefix + path).encode("utf-8")
    if not any(b < 0x20 or b >= 0x7f or b in b'"\\' for b in raw):
        return prefix + path
    named = {7: "\\a", 8: "\\b", 9: "\\t", 10: "\\n", 11: "\\v", 12: "\\f", 13: "\\r", 34: '\\"', 92: "\\\\"}
    return '"' + "".join(named.get(b) or (f"\\{b:03o}" if b < 0x20 or b >= 0x7f else chr(b)) for b in raw) + '"'


def gitlab_diff(diffs):
    """A unified git diff rebuilt from GitLab compare entries: each entry's hunks, under the
    "diff --git", mode and rename lines git writes, with paths quoted as git quotes them (a path
    with a control character, a newline included, or replaced bytes has no identity). The patch
    identity of the rebuilt diff equals that of GitLab's raw diff of the same change (checked on
    gitlab.com). An entry with no hunks
    that is not a pure rename or mode change, content GitLab collapsed or found too large, and
    text in which GitLab replaced bytes that are not UTF-8 have no identity (ValueError). A binary
    file's "Binary files ... differ" line is kept, so patch_identity refuses it."""
    lines = []
    for d in diffs:
        old = typed(d, "old_path", "text", "a GitLab diff's old_path")
        new = typed(d, "new_path", "text", "a GitLab diff's new_path")
        for flag in ("new_file", "renamed_file", "deleted_file"):
            typed(d, flag, "boolean", f"a GitLab diff's {flag}")
        for mode in ("a_mode", "b_mode"):
            typed(d, mode, "mode", f"a GitLab diff's {mode}")
        for flag in ("too_large", "collapsed"):  # sent only by some versions
            typed(d, flag, "boolean", f"a GitLab diff's {flag}", absent=True)
        if any(ord(c) < 0x20 or c in "\x7f\ufffd" for c in old + new):
            # a path over two lines could pass for a header line, and replaced bytes could make two
            # files one: such a path is not rebuilt at all
            raise ValueError("a changed file's path has a control character or replaced bytes")
        lines.append(f"diff --git {git_path('a/', old)} {git_path('b/', new)}")
        if d.get("new_file"):
            lines.append(f"new file mode {d.get('b_mode')}")
        elif d.get("deleted_file"):
            lines.append(f"deleted file mode {d.get('a_mode')}")
        elif d.get("a_mode") != d.get("b_mode"):
            lines += [f"old mode {d.get('a_mode')}", f"new mode {d.get('b_mode')}"]
        if d.get("renamed_file"):
            lines += [f"rename from {git_path('', old)}", f"rename to {git_path('', new)}"]
        # a string, empty for a pure rename or mode change: null is not an empty diff
        text = typed(d, "diff", "string", f"GitLab's diff of {new}")
        # an empty diff is a pure rename or mode change only where GitLab says the file was neither
        # too large nor collapsed: before 18.4 it sends no too_large key, and a large renamed file
        # looks the same
        pure = d.get("too_large") is False and d.get("collapsed") is False and (
            d["renamed_file"] or (d["a_mode"] != d["b_mode"] and not (d["new_file"] or d["deleted_file"])))
        if "\n@@" in "\n" + text:
            # GitLab's own ---/+++ lines are dropped: the headers above stand for them
            text = text[("\n" + text).index("\n@@"):]
        elif text and not pure and not text.startswith("Binary files "):
            # text without a hunk would hash as an unchanged file
            raise ValueError(f"GitLab returns a diff of {new} without a hunk")
        if d.get("collapsed") or d.get("too_large"):
            raise ValueError(f"GitLab returns no diff for {new} (collapsed or too large)")
        if not text and not pure:
            raise ValueError(f"GitLab returns no text diff for {new} (an empty file, or content it left out)")
        if "\ufffd" in text:
            # GitLab replaces bytes that are not UTF-8: two different lines could then hash alike
            raise ValueError(f"GitLab's diff of {new} has bytes replaced (text that is not UTF-8)")
        lines.append(text.rstrip("\n"))
    return ("\n".join(lines) + "\n").encode("utf-8")


# ---------------------------------------------------------------- reference parsing

def parse_ref(ref, number, forge, api_base):
    """(kind, api_base, owner, repo, number) from a PR URL, or owner/repo plus a number. On
    GitLab OWNER is the namespace, subgroups included."""
    m = re.match(r"^(https?)://([^/]+)/(.+)/([^/]+)/-/merge_requests/(\d+)(?:/[^?#]*)?(?:[?#].*)?$", ref or "")
    if m:
        scheme, host, owner, repo, num = m.groups()
        if forge and forge != "gitlab":
            raise UsageError("a merge request URL is a GitLab reference: drop --forge or give --forge gitlab")
        if api_base:
            # a GitLab under a relative URL root (https://HOST/ROOT/api/v4): ROOT is not part of the namespace
            base = urllib.parse.urlsplit(api_base)
            root = base.path.rstrip("/").removesuffix("/api/v4").strip("/")
            if root and base.netloc == host and owner.startswith(root + "/"):
                owner = owner[len(root) + 1:]
        return "gitlab", api_base or f"{scheme}://{host}/api/v4", owner, repo, int(num)
    m = re.match(r"^(https?)://([^/]+)(/.*)?/([^/]+)/([^/]+)/(pull|pulls)/(\d+)(?:/[^?#]*)?(?:[?#].*)?$", ref or "")
    if m:
        scheme, host, prefix, owner, repo, word, num = m.groups()
        kind = forge or ("github" if word == "pull" else "gitea")
        if kind == "github" and not api_base:
            api_base = "https://api.github.com" if host == "github.com" else f"{scheme}://{host}/api/v3"
        return kind, api_base, owner, repo, int(num)
    m = re.match(r"^([\w.-]+(?:/[\w.-]+)*)/([\w.-]+)(?:[#!](\d+))?$", ref or "")
    if m:
        owner, repo, num = m.groups()
        if forge != "gitlab" and ("/" in owner or "!" in (ref or "")):
            raise UsageError("only GitLab has subgroups and the !N form: give --forge gitlab")
        if forge == "gitlab" and "#" in (ref or ""):
            raise UsageError("on GitLab #N is an issue: give the merge request as GROUP/REPO!N")
        num = int(num) if num else number
        if not num:
            raise UsageError("give the pull request number: owner/repo#N (owner/repo!N on GitLab) or --number N")
        kind = forge or "github"
        if kind == "github" and not api_base:
            api_base = "https://api.github.com"
        return kind, api_base, owner, repo, num
    raise UsageError("--pr must be a pull or merge request URL, owner/repo#N, or owner/repo with --number")


# ---------------------------------------------------------------- the checks

# A time the forges write: a date and a time, optional fractional seconds, and then Z or an offset of
# hours and minutes, with nothing after it (GitHub "2026-09-28T10:00:00Z", Gitea "...T12:00:00+02:00",
# GitLab "...T10:00:00.000Z" or "...T10:00:00.000+00:00").
STAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})", re.ASCII)


def when(stamp):
    """An API timestamp as an aware datetime; None if absent or not a time of the STAMP form: a Z or
    an offset with text after it, or a time without either, is no time. A text is a time only when
    the parsed time, written back in the form it was read in, is that text, so whatever the parser
    normalises or forgives (an offset of "+00:60", say) is no time."""
    if not isinstance(stamp, str) or not STAMP.fullmatch(stamp):
        return None
    read = stamp[:-1] + "+00:00" if stamp.endswith("Z") else stamp
    head, dot, rest = read.partition(".")
    frac = rest[:-6]
    if dot:  # fractional seconds padded to six digits, which every Python 3 fromisoformat reads
        read = f"{head}.{frac.ljust(6, '0')}{rest[-6:]}"
    try:
        t = datetime.datetime.fromisoformat(read)
    except ValueError:
        return None
    minutes = int(t.utcoffset().total_seconds()) // 60
    back = t.replace(tzinfo=None, microsecond=0).isoformat()
    back += f".{t.microsecond:06d}"[:len(frac) + 1] if dot else ""
    back += "Z" if stamp.endswith("Z") else f"{'-' if minutes < 0 else '+'}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
    return t if back == stamp else None


def moment(v):
    """V as an aware datetime when it is a text holding a time with its offset, else None: a time
    that decides something is never any other text."""
    t = when(text(v))
    return t if t is not None and t.tzinfo is not None else None


def author_verdict(c, name, kind, authors, trust_any):
    """None when the comment's author may give review NAME, else the reason it may not."""
    if trust_any:
        return None
    if name in authors:
        # Logins are case-insensitive on both forges.
        return None if (c["author"] or "").lower() in authors[name] else "author not allowed"
    if kind == "github":
        assoc = c.get("association") or "missing"
        return None if assoc in TRUSTED_ASSOCIATIONS else f"author association {assoc} not trusted"
    return f"no author allowlist for this review (required on {'GitLab' if kind == 'gitlab' else 'Gitea'})"


# A review counts only as a comment on the pull request: the one record every forge keeps with both
# a creation and an edit time (GitHub and Gitea issue comments, GitLab merge request notes). A formal
# review's body can be edited after the merge, and GitHub's REST API gives it no edit time, so an
# edit could turn it READY unseen; GitLab's approvals carry no text at all.
FORMAL_REVIEW = ("a formal pull-request review, not a comment: only comments count, because a formal review "
                 "can be edited without a recorded edit time; post the review as a comment on the pull request")


def check_reviews(items, head, merged_at, specs, verdict_re, kind="github", authors=None, trust_any=False,
                  short_at_head=None):
    """Each configured review must be READY_FOR_HUMAN_MERGE in the latest comment by an author the
    repository trusts, posted before the merge. The latest one naming the final head counts; with
    none, the latest one naming an older head does, and the merged-content check then requires
    the merged change to be that head's change (a base-only update keeps a review valid).
    The author is checked first: an untrusted comment never counts and never displaces one.
    A review names the final head by its full SHA, or by an abbreviation SHORT_AT_HEAD(sha)
    accepts (#75). Any other abbreviation the head starts with is a review of the head that is
    never READY: a commit made to share it never inherits a review, and a newer such review still
    supersedes an earlier one of the head."""
    authors = authors or {}
    reviews, ignored = [], []
    for name, pattern in specs:
        rule = ("disabled" if trust_any else "allowlist" if name in authors
                else "association" if kind == "github" else "allowlist required")
        latest, older = None, []
        epoch = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
        for c in sorted(items, key=lambda c: when(c["created_at"]) or epoch):
            m = pattern.search(c["body"] or "")
            if not m:
                continue
            sha = (m.group("sha") or "").lower()
            untrusted = author_verdict(c, name, kind, authors, trust_any)
            if not re.fullmatch(r"[0-9a-f]{7,40}", sha):
                ignored.append({"review": name, "reason": "does not name a commit SHA (7 to 40 hex digits)", "url": c["url"]})
            elif c.get("formal"):
                ignored.append({"review": name, "reason": FORMAL_REVIEW, "author": c["author"], "sha": sha, "url": c["url"]})
            elif untrusted:
                ignored.append({"review": name, "reason": untrusted, "author": c["author"], "sha": sha, "url": c["url"]})
            elif when(merged_at) and when(c["created_at"]) and when(c["created_at"]) > when(merged_at):
                ignored.append({"review": name, "reason": "posted after the merge", "sha": sha, "url": c["url"]})
            elif when(merged_at) and when(c.get("updated_at")) and when(c["updated_at"]) > when(merged_at):
                ignored.append({"review": name, "reason": "edited after the merge", "sha": sha, "url": c["url"]})
            elif sha == head:
                latest = (c, sha, False)
            elif head.startswith(sha):
                known = short_at_head(sha) if short_at_head else False
                # True: it names the head; False: a review of the head that cannot count (never READY,
                # and it still supersedes); None: whether it can could not be read now
                latest = (c, sha, False if known else "unreadable" if known is None else True)
            else:
                older.append((c, sha))
        at_final = latest is not None
        if not at_final and older:
            latest = (*older.pop(), False)
        for c, sha in older:
            ignored.append({"review": name, "sha": sha, "url": c["url"],
                            "reason": "names an older or different head" if at_final else "superseded by a later review"})
        if rule == "allowlist required":
            reviews.append({"review": name, "status": "unsatisfiable", "author_rule": rule,
                            "detail": f"an author allowlist is required on {'GitLab' if kind == 'gitlab' else 'Gitea'}: give --review-author "
                                      f"{name}=LOGIN (or --trust-any-author where only trusted accounts can comment)"})
            continue
        if latest is None:
            reviews.append({"review": name, "status": "missing", "author_rule": rule,
                            "detail": "no review by a trusted author names a head of this pull request"})
            continue
        c, sha, abbreviated = latest
        ready = bool(verdict_re.search(c["body"] or "")) and not abbreviated
        entry = {"review": name, "status": "ready" if ready else "not_ready", "author_rule": rule, "sha": sha,
                 "at_final_head": at_final, "url": c["url"], "author": c["author"], "created_at": c["created_at"]}
        if abbreviated == "unreadable" and verdict_re.search(c["body"] or ""):  # READY if it names the head
            entry.update(status="pending", detail=f"names the final head by the abbreviated SHA {sha}, and the pull "
                                                  "request's heads could not be read now to tell it apart (retry later)")
        elif (abbreviated is True or abbreviated == "unreadable") and verdict_re.search(c["body"] or ""):
            entry["detail"] = (f"names the final head by the abbreviated SHA {sha}, which a commit made to share it "
                               "could carry as well: name the full 40-digit SHA, or pass --accept-short-head-sha "
                               "for a review posted before 1.32.1")
        reviews.append(entry)
        c["counted_ready"] = entry["status"] == "ready"  # B7 does not count it again as a review it could hide
    ready = sum(r["status"] == "ready" for r in reviews)
    return ready, reviews, ignored


def unreadable_comments(items, kind, association=()):
    """What makes a comment of the pull request unreadable for the review selection, or None. A
    missing or wrongly typed value there can lose a newer review, and an older one would count in its
    place: no body or an empty one (skipped as no review; no forge's API stores an empty comment), a
    creation time that is not a time (ordered as the oldest), no author (not allowed by an author
    list), on GitHub no author association (not trusted) where its text matches one of the
    ASSOCIATION patterns, those of the reviews judged by it (by_association), and on GitLab a system flag that is not
    the boolean false (a note is dropped as a system note only when it is true). The reviews check
    is then pending. A formal review is never counted, so its fields are not read here."""
    reasons = unreadable_reasons(items, kind, association)
    return reasons[0] if reasons else None


def unreadable_reasons(items, kind, association=()):
    """For each comment that unreadable_comments would name, its reason, in order. An edit time that
    is not a time is one: the selector skips the edit-after-the-merge check without it. A time is read
    with its offset (moment): one without it is no time the forge documents."""
    def readable(v):  # the selector's own text check (a string that encodes as UTF-8), and not blank
        return text(v) is not None and bool(v.strip())

    reasons = []
    for c in items:
        if c.get("formal"):
            continue
        if not readable(c.get("body")):
            reasons.append("a comment came without its text")
        elif not (readable(c.get("created_at")) and moment(c["created_at"])):
            reasons.append("a comment came without a readable creation time")
        elif not (readable(c.get("updated_at")) and moment(c["updated_at"])):
            reasons.append("a comment came without a readable edit time")
        elif not readable(c.get("author")):
            reasons.append("a comment came without its author")
        elif (kind == "github" and not readable(c.get("association"))
              and any(p.search(c["body"]) for p in association)):
            reasons.append("a comment came without its author association")
        elif kind == "gitlab" and c.get("system") is not False:
            reasons.append("a note came with a system flag that is not a boolean")
    return reasons


def unreadable_detail(reason):
    """The reviews check's detail while an unreadable comment holds it pending: what to do now, and what a
    person does when a retry gives the same answer."""
    return (f"{reason}, so a review may be missed: retry; if a retry reads the same, a person opens the "
            "comments on the forge and has the comment's author re-post it (or remove it) in the shape the forge "
            "documents")


def by_association(args, kind):
    """The patterns of the required reviews trusted by GitHub's author association (no author list
    for the review and no --trust-any-author). A comment's association is read only where its text
    matches one of them: a comment that can count only for a review with an author list is judged
    by its author alone. Empty on Gitea and GitLab, which report no association."""
    if kind != "github" or args.trust_any_author:
        return []
    return [pattern for name, pattern in args.reviews if name not in args.review_authors]


def reviews_after_unreadable(status, ready, required, reasons, unsatisfiable=False, spare=None):
    """The reviews check's status once the unreadable comments are counted: pending while they could
    hide a newer review or supply a missing one, else as it was. SPARE is the number of unreadable
    comments not already counted READY (spare_unreadable; all of REASONS when not given): only those
    can supply a missing review, so the check waits only while READY plus SPARE reaches REQUIRED. A
    check that no comment can satisfy stays failed."""
    if not reasons:
        return status
    if status != "failed":
        return "pending"
    if not unsatisfiable and ready + (len(reasons) if spare is None else spare) >= required:
        return "pending"
    return status


def spare_unreadable(items, kind, association=()):
    """How many unreadable comments check_reviews did not count READY: each could supply one more review."""
    return len(unreadable_reasons([c for c in items if not c.get("counted_ready")], kind, association))


def account_type(user, kind, bots):
    """"User" or "Bot", and the basis for saying so."""
    login = user.get("login") or ""
    if login.lower() in bots:  # logins are case-insensitive on both forges
        return "Bot", "listed with --bot-account"
    if login.endswith("[bot]"):
        return "Bot", "login ends with [bot]"
    if kind == "github":
        return user.get("type") or "unknown", "GitHub account type"
    if kind == "gitlab":
        if user.get("bot") is None:
            return "unknown", "GitLab user record without a bot flag (it needs a token)"
        if not isinstance(user["bot"], bool):
            return UNREADABLE_ACCOUNT, "GitLab user record whose bot flag is not a boolean"
        return ("Bot" if user["bot"] else "User"), "GitLab user bot flag"
    uid = user.get("id")
    if not isinstance(uid, int) or isinstance(uid, bool):
        return UNREADABLE_ACCOUNT, "Gitea account without an integer id"
    if uid < 0:
        return "Bot", "Gitea system account (negative id)"
    return "User", "Gitea has no bot flag; not listed with --bot-account"


# An account whose type the forge gave in a shape it does not document: the merge check is pending.
UNREADABLE_ACCOUNT = "unreadable"


def ci_result(state, passing, failing):
    """passed, failed or pending: a run fails only on a failure the forge documents; a value the forge
    does not document, unreadable included, is pending, never a failure a later commit could repair."""
    if isinstance(state, str) and state in passing:
        return "passed"
    return "failed" if isinstance(state, str) and state in failing else "pending"


def ci_results(kind, merge_sha, forge, flaky):
    """[{name, id, url, state, conclusion, result}] for the merge commit, result being
    passed / pending / failed / "failed: known flaky"."""
    runs = []
    if kind == "github":
        for r in forge.pages(f"/commits/{merge_sha}/check-runs?filter=latest", key="check_runs"):
            done = r.get("status") == "completed"
            runs.append({"name": r.get("name"), "id": r.get("id"), "url": r.get("html_url") or "",
                         "state": r.get("status"), "conclusion": r.get("conclusion"),
                         "result": ci_result(r.get("conclusion"), GITHUB_PASS, GITHUB_FAIL) if done else "pending"})
    elif kind == "gitlab":
        for p in forge.pipelines(merge_sha)[:1]:
            state = p.get("status")
            runs.append({"name": p.get("name") or PIPELINE, "id": p.get("id"), "url": p.get("web_url") or "",
                         "state": state, "conclusion": state, "result": ci_result(state, GITLAB_PASS, GITLAB_FAIL)})
    else:
        for s in forge.pages(f"/commits/{merge_sha}/status", key="statuses"):
            state = s.get("status") or s.get("state")
            runs.append({"name": s.get("context"), "id": s.get("id"), "url": s.get("target_url") or "",
                         "state": state, "conclusion": state, "result": ci_result(state, GITEA_PASS, GITEA_FAIL)})
    for r in runs:
        if r["result"] == "failed" and r["name"] in flaky:
            r["result"] = "failed: known flaky"
    return runs


def ci_evidence(runs, fallback):
    """The CI run URLs, one per run (a GitHub job URL is cut back to its run); the merge
    commit's own page when they would not fit the evidence limits."""
    urls = []
    for r in runs:
        if r["url"] and not text(r["url"]):
            return [fallback]
        u = re.sub(r"/job/\d+$", "", r["url"] or "")
        if u and u not in urls:
            urls.append(u)
    if not urls or len(urls) > MAX_EVIDENCE - 2 or any(len(u.encode()) > MAX_REF for u in urls):
        return [fallback]
    return urls


class Refused(Exception):
    """A condition of --ci-repaired-by that the forge's answer does not establish."""


def text(v):
    """V when it is a non-empty string that encodes as UTF-8 (JSON can carry a lone surrogate, which
    does not): only a present value of the expected type is evidence."""
    return v if isinstance(v, str) and v and encodes(v) else None


def encodes(v):
    try:
        v.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def integer(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


# The types a decision read takes from a forge answer, each with its test. A value of another type is
# never read as a number, as false or as empty: true is not the id 1, false is not "no merge commit",
# and null is not an empty diff.
TYPES = {
    "text": ("a non-empty string", lambda v: text(v) is not None),
    "string": ("a string", lambda v: isinstance(v, str) and encodes(v)),
    "integer": ("an integer", lambda v: integer(v) is not None),
    "boolean": ("a boolean", lambda v: isinstance(v, bool)),
    "sha": ("a full SHA", lambda v: isinstance(v, str) and re.fullmatch(r"[0-9a-fA-F]{40}", v) is not None),
    "mode": ("a file mode in octal digits", lambda v: isinstance(v, str) and re.fullmatch(r"[0-7]{1,6}", v) is not None),
    "list": ("a list", lambda v: isinstance(v, list)),
    "object": ("an object", lambda v: isinstance(v, dict)),
}


def typed(obj, key, kind, what, nullable=False, absent=False):
    """OBJ[KEY] when it is of type KIND (see TYPES), else Malformed naming WHAT. Two presence rules,
    each from the forge's documentation: NULLABLE, the key is always sent and null is valid; ABSENT,
    the key is sent only by some versions or to some tokens. Either one valid case gives None, and
    anything else is Malformed. OBJ itself must be an object."""
    if isinstance(obj, dict) and (key not in obj and absent or key in obj and obj[key] is None and nullable):
        return None
    v = obj.get(key) if isinstance(obj, dict) else None
    if not isinstance(obj, dict) or not TYPES[kind][1](v):
        raise Malformed(f"a forge answer is not of the shape it documents ({what} is not {TYPES[kind][0]})")
    return v


def answer(forge, path, what):
    """The forge's object at PATH, or Refused naming WHAT when it is absent or not an object."""
    try:
        data = forge.get(path)
    except NotFound:
        raise Refused(f"the forge does not know {what} (404)")
    if not isinstance(data, dict):
        raise Refused(f"the forge's answer for {what} is not an object")
    return data


def descends(forge, kind, ancestor, sha):
    """Refused unless the forge answers that commit SHA descends from commit ANCESTOR: GitHub's
    compare status is "ahead", GitLab's merge base of the two is ANCESTOR, and Gitea's compare of
    SHA...ANCESTOR counts no commit of ANCESTOR missing from SHA. Returns how the forge said it."""
    if kind == "github":
        status = answer(forge, f"/compare/{ancestor}...{sha}", "the compare of the two commits").get("status")
        how = f"GitHub's compare status is {status!r}"
        if status != "ahead":
            raise Refused(f"the commit does not descend from the merge commit ({how})")
        return how
    if kind == "gitlab":
        base = text(forge_merge_base(forge, ancestor, sha))
        how = f"GitLab's merge base of the two is {base or 'not given'}"
        if base is None or base.lower() != ancestor:
            raise Refused(f"the commit does not descend from the merge commit ({how})")
        return how
    try:
        data = forge.get(f"/compare/{sha}...{ancestor}")
    except NotFound:
        raise Refused("the commit does not descend from the merge commit: Gitea's compare API did not answer for "
                      "these two commits (404)")
    missing = integer(data.get("total_commits")) if isinstance(data, dict) else None
    how = f"Gitea's compare counts {missing if missing is not None else 'no number of'} commit(s) of the merge commit missing from it"
    if missing != 0:
        raise Refused(f"the commit does not descend from the merge commit ({how})")
    return how


def forge_merge_base(forge, a, b):
    try:
        data = forge.merge_base(a, b)
    except NotFound:
        raise Refused("GitLab does not give the merge base of the two commits (404)")
    return data.get("id") if isinstance(data, dict) else None


def merged_pulls(forge, kind, sha):
    """The forge's pull requests of commit SHA, each as {number, url, base, merged, merged_sha} taken
    as the forge gives them: GitHub lists the pull requests of a commit, Gitea gives the one a commit
    merged, GitLab the merge requests of a commit (its merged commit read as check 2 reads it)."""
    try:
        if kind == "github":
            pulls = forge.pages(f"/commits/{sha}/pulls")
        elif kind == "gitlab":
            pulls = forge.merge_requests_of(sha)
        else:
            pulls = [forge.get(f"/commits/{sha}/pull")]
    except (NotFound, Malformed, AttributeError, TypeError):  # none, or a listing that is not one: no pull request
        return []
    found = []
    for p in pulls if isinstance(pulls, list) else []:
        if not isinstance(p, dict):
            continue
        if kind == "gitlab":
            found.append({"number": p.get("iid"), "url": p.get("web_url"), "base": p.get("target_branch"),
                          "merged": p.get("state") == "merged", "merged_sha": gitlab_merged(p)[0]})
        else:
            base = p.get("base")
            found.append({"number": p.get("number"), "url": p.get("html_url"),
                          "base": base.get("ref") if isinstance(base, dict) else None,
                          # GitHub's listing gives merged_at, Gitea's pull request the flag
                          "merged": moment(p.get("merged_at")) is not None if kind == "github" else p.get("merged") is True,
                          "merged_sha": p.get("merge_commit_sha")})
    return found


def repair_runs(kind, sha, forge):
    """The later commit's CI for --ci-repaired-by: check 4's own selection, but each page and each
    run's fields taken as the forge gave them, before any default; anything else refuses. On GitLab
    the one result is the latest push pipeline for the target branch, matched by that role, so its
    name is not read."""
    runs = []
    if kind == "github":
        for r in forge.pages(f"/commits/{sha}/check-runs?filter=latest", key="check_runs", strict=True):
            name, url, state, conclusion = r.get("name"), r.get("html_url"), r.get("status"), r.get("conclusion")
            if not (text(name) and text(url) and text(state)) or (state == "completed" and not text(conclusion)):
                raise Refused("a check run on the commit lacks a name, URL, status or conclusion as strings")
            done = state == "completed"
            runs.append({"name": name, "id": r.get("id"), "url": url, "state": state, "conclusion": conclusion,
                         "result": "passed" if done and conclusion in GITHUB_PASS else "pending" if not done else "failed"})
    elif kind == "gitlab":
        for p in forge.pipelines(sha, strict=True)[:1]:
            state, url = p.get("status"), p.get("web_url")
            if not (text(state) and text(url)):
                raise Refused("the commit's pipeline lacks a status or URL as strings")
            runs.append({"name": PIPELINE, "id": p.get("id"), "url": url, "state": state, "conclusion": state,
                         "result": "passed" if state in GITLAB_PASS else "pending" if state in GITLAB_PENDING else "failed"})
    else:
        for st in forge.pages(f"/commits/{sha}/status", key="statuses", strict=True):
            state = st["status"] if "status" in st else st.get("state")
            name, url = st.get("context"), st.get("target_url")
            if not (text(name) and text(state) and isinstance(url, str) and encodes(url)):
                raise Refused("a commit status on the commit lacks a context, state or URL as strings")
            runs.append({"name": name, "id": st.get("id"), "url": url, "state": state, "conclusion": state,
                         "result": "passed" if state in GITEA_PASS else "pending" if state in GITEA_PENDING else "failed"})
    return runs


def ci_repair(forge, kind, pr, number, merge_sha, runs, sha):
    """The --ci-repaired-by check: the merge commit's failed checks were made green by SHA, a later
    pull request's merge commit on the same base branch. Every condition is the forge's own answer,
    and only a present value of the expected type counts.
    Returns (the repaired_by record, with status passed or failed and the reason; the repair's evidence
    entries, or None when it is refused). Everything the repair puts into the output is built and
    encoded inside its boundary, so a failure while producing it refuses the repair too."""
    rep = {"sha": sha}
    step = "reading the merge commit's failed runs"
    try:
        # a repair is considered only when every run on the merge commit finished with a word its forge
        # documents: a sibling's failure never stands for a run that has not finished or cannot be read
        unfinished = [r for r in runs if r["result"] == "pending"]
        if unfinished:
            name = text(unfinished[0]["name"])
            raise Refused(f"the run {json.dumps(name) if name else '(without a name)'} on the merge commit has not finished "
                          "or reports a state its forge does not document; a repair is read only when every run "
                          "finished with a documented pass or failure")
        failed = [r["name"] for r in runs if r["result"] in ("failed", "failed: known flaky")]
        if not all(text(n) for n in failed):
            raise Refused("a run that failed on the merge commit has no name to look for on the commit")
        failed = rep["failed_on_merge_commit"] = sorted(set(failed))
        if sha == merge_sha:
            raise Refused("--ci-repaired-by names the merge commit itself")
        step = "reading the commit"
        url = rep["url"] = text(answer(forge, f"/git/commits/{sha}", "the commit --ci-repaired-by names").get("html_url"))
        if url is None:
            raise Refused("the forge gives no URL for the commit")
        step = "reading whether the commit descends from the merge commit"
        rep["descends_from_merge_commit"] = False
        rep["descends_basis"] = descends(forge, kind, merge_sha, sha)
        rep["descends_from_merge_commit"] = True
        step = "reading the pull requests of the commit"
        base = text(pr["base"].get("ref") if isinstance(pr.get("base"), dict) else None)
        if base is None:
            raise Refused("the forge gives no base branch for the pull request")
        pulls = [p for p in merged_pulls(forge, kind, sha)
                 if p["merged"] is True and integer(p["number"]) is not None and p["number"] != number
                 and text(p["base"]) == base and text(p["url"]) is not None
                 and (text(p["merged_sha"]) or "").lower() == sha]
        if not pulls:
            raise Refused(f"the commit is not the merge commit of another merged pull request into {base}")
        rep["pull_request"] = {"number": pulls[0]["number"], "url": pulls[0]["url"]}
        step = "reading the commit's CI"
        later = rep["runs"] = repair_runs(kind, sha, forge)
        if not later:
            raise Refused("the commit has no CI results")
        not_green = sorted({r["name"] for r in later if r["result"] != "passed"})
        if not_green:
            raise Refused("the commit's CI is not green: " + ", ".join(not_green))
        # a check that failed must have run again: on GitHub skipped and neutral pass, but did not run.
        # On GitLab the one check is the latest push pipeline, the same by its role, whatever its name.
        rerun = [n for n in failed if kind != "gitlab" and (not any(r["name"] == n for r in later)
                 or not all(r["conclusion"] == "success" for r in later if r["name"] == n))]
        if rerun:
            raise Refused("a check that failed on the merge commit did not run and succeed on the commit: "
                          + ", ".join(rerun))
        step = "building the repair's evidence"
        evidence = [{"kind": "post_merge_ci_repaired", "ref": u} for u in ci_evidence(later, url)]
        done = {**rep, "status": "passed"}
        json.dumps([done, evidence], ensure_ascii=False).encode("utf-8")  # all of it must reach the output
        return done, evidence
    except Refused as e:
        return {**rep, "status": "failed", "detail": str(e)}, None
    except (UsageError, Unavailable):
        raise  # a usage error and an outage keep their meaning, as for every check
    except NotFound:
        return {**rep, "status": "failed", "detail": f"the forge answered 404 while {step}"}, None
    except Exception as e:  # the repair fails closed: any other surprise in its reads or its output refuses it
        return {**rep, "status": "failed", "detail": f"{type(e).__name__} while {step}"}, None


def verify(args, forge, kind, number):
    checks = []
    pr = forge.get_or_none(f"/pulls/{number}")
    if pr is None:
        raise UsageError(f"pull request {number} was not found (or the token cannot see it)")
    if kind != "gitlab":  # GitLab's adapter reads its merge request's fields itself
        typed(pr, "state", "text", "the pull request's state")
        if typed(pr, "merged_by", "object", "the pull request's merged_by", nullable=True) is not None:
            typed(pr["merged_by"], "id", "integer", "the pull request's merged_by.id")
    head = (pr.get("head") or {}).get("sha", "").lower()
    merged = pr.get("merged")
    if not isinstance(merged, bool):
        raise Malformed("a forge answer is not of the shape it documents (the pull request's merged flag is not a boolean)")
    merged_at = pr.get("merged_at")
    merge_sha = (pr.get("merge_commit_sha") or "").lower()
    pr_url = pr.get("html_url") or ""

    # 1. reviewed head
    items = comment_items(forge, number)
    head_commit = read_commit((forge.get_or_none(f"/git/commits/{head}") if head else None) or {}, kind, whole=False)
    head_url = head_commit.get("html_url") or ""
    heads, short_at_head = head_abbreviations(args, forge, number, head)
    ready, reviews, ignored = check_reviews(items, head, merged_at, args.reviews, args.verdict,
                                            kind, args.review_authors, args.trust_any_author,
                                            short_at_head)
    unsatisfiable = any(r["status"] == "unsatisfiable" for r in reviews)
    waiting = sum(r["status"] == "pending" for r in reviews)  # could still turn READY on a retry
    status = ("passed" if ready >= args.required_reviews else "pending" if ready + waiting >= args.required_reviews
              else "failed" if unsatisfiable else "pending" if not merged and pr.get("state") == "open" else "failed")
    association = by_association(args, kind)
    reasons = unreadable_reasons(items, kind, association)
    status = reviews_after_unreadable(status, ready, args.required_reviews, reasons, unsatisfiable,
                                      spare_unreadable(items, kind, association))
    unreadable = reasons[0] if reasons and status == "pending" else None
    reviewed_heads = sorted({head if r["at_final_head"] else r["sha"] for r in reviews if r["status"] == "ready"})
    checks.append({"name": "reviewed_head", "status": status, "head_sha": head, "head_url": head_url,
                   "reviewed_heads": reviewed_heads,
                   "author_check": "disabled" if args.trust_any_author else "enabled",
                   "short_head_sha": "accepted" if args.accept_short_head_sha else "checked",
                   "required": args.required_reviews, "ready": ready, "reviews": reviews, "ignored": ignored})
    if unreadable:
        checks[-1]["detail"] = unreadable_detail(unreadable)

    # 2. merge
    user = pr.get("merged_by") or {}
    merge = {"name": "merge", "merged": merged, "merged_at": merged_at, "merge_commit_sha": merge_sha or None,
             "pr_url": pr_url, "merged_by": user.get("login")}
    if pr.get("merged_as"):
        merge["merged_as"] = pr["merged_as"]  # GitLab: merge commit, squash, or fast-forward
    if not merged:
        merge["status"] = "pending" if pr.get("state") == "open" else "failed"
        merge["detail"] = "not merged yet" if merge["status"] == "pending" else "closed without merging"
    elif user.get("login") is not None and text(user["login"]) is None:
        # every account rule compares the login, and a non-match passes --bot-account and the [bot]
        # suffix: one that is not a UTF-8 text is read as no account at all, before any rule
        merge.update(status="pending", account_type=UNREADABLE_ACCOUNT, merged_by=None,
                     account_type_basis="the merging account's login is not a text the forge documents",
                     detail="the forge sent the merging account's login in a shape it does not document, so it is "
                            "not known who merged: retry")
    else:
        acct, basis = account_type(user, kind, args.bot_accounts)
        merge.update(account_type=acct, account_type_basis=basis)
        problems = []
        if not merge_sha:
            problems.append("the forge reports no merge commit")
        if not user.get("login"):
            problems.append("the forge does not say who merged")
        if not when(merged_at):
            problems.append("the forge does not say when it was merged")
        if acct != "User" and acct != UNREADABLE_ACCOUNT and not args.allow_bot_merge:
            problems.append(f"merged by a {acct} account; a person is required")
        if args.mergers and (user.get("login") or "").lower() not in args.mergers:
            problems.append("the merging account is not in the --merger allowlist")
        merge["status"] = "failed" if problems else "passed"
        if problems:
            merge["detail"] = "; ".join(problems)
        elif acct == UNREADABLE_ACCOUNT and not args.allow_bot_merge:
            merge.update(status="pending", detail=f"{basis}, so it is not known whether a person merged: retry")
    checks.append(merge)

    if not merged or not merge_sha:
        why = "the pull request is not merged"
        checks.append({"name": "tree_equality", "status": merge["status"], "detail": why})
        checks.append({"name": "post_merge_ci", "status": merge["status"], "detail": why})
        return checks, pr_url, head_url, None, [], None

    # 3. merged content = reviewed content: equal trees, or else an equal patch identity
    merge_commit = read_commit(forge.get_or_none(f"/git/commits/{merge_sha}") or {}, kind)
    merge_url = merge_commit.get("html_url") or ""
    t_head, t_merge = tree_of(head_commit, kind), tree_of(merge_commit, kind)
    same = {"name": "tree_equality", "head_sha": head, "head_tree": t_head, "merge_commit_sha": merge_sha,
            "merge_commit_url": merge_url, "merge_tree": t_merge}
    if kind == "gitlab":
        # GitLab commits carry no tree id: equal trees are a straight compare with no diffs. A
        # fast-forward merge needs no rebase walk either: its base is the request's own.
        same_tree = bool(head) and forge.same_tree(head, merge_sha)
        same["tree_basis"] = "a straight compare of the head and the merged commit"
        rebase = None
    else:
        same_tree = bool(t_head) and t_head == t_merge
        rebase = once(lambda: rebase_base(forge, number, head, merge_commit))
    results = [merged_matches(kind, forge, number, reviewed, head, same_tree, merge_sha, merge_commit, rebase,
                              pr.get("merged_base"), heads, getattr(args, "repo", None))
               for reviewed in (reviewed_heads or [head])]
    worst = next((r for status in ("failed", "pending") for r in results if r["status"] == status), None)
    shown = worst or next((r for r in results if r["rule"] == "patch_identity"), results[0])
    same.update(shown, reviewed=results)
    if not worst:
        same["rule"] = "patch_identity" if any(r["rule"] == "patch_identity" for r in results) else "tree_equality"
    checks.append(same)

    # 4. post-merge CI
    runs = ci_results(kind, merge_sha, forge, set(args.known_flaky))
    repaired_evidence = None
    results = {r["result"] for r in runs}
    ci = {"name": "post_merge_ci", "merge_commit_sha": merge_sha, "runs": runs,
          "known_flaky_failures": [r["name"] for r in runs if r["result"] == "failed: known flaky"]}
    if "failed" in results or "failed: known flaky" in results:
        ci["status"] = "failed"
        if ci["known_flaky_failures"]:
            ci["detail"] = "failed: known flaky checks still count as failures; the delivery is not confirmed"
    elif not runs:
        ci["status"], ci["detail"] = "pending", "no CI results on the merge commit yet"
    elif "pending" in results:
        ci["status"], ci["detail"] = "pending", "CI is still running on the merge commit"
    else:
        ci["status"] = "passed"
    repaired_by = getattr(args, "ci_repaired_by", None)
    if repaired_by and ci["status"] == "failed":
        rep, repaired_evidence = ci_repair(forge, kind, pr, number, merge_sha, runs, repaired_by)
        ci["repaired_by"] = rep
        if rep["status"] == "passed":
            ci["status"] = "repaired"
            ci["detail"] = (f"the merge commit's CI failed, and the later merge commit {repaired_by} (--ci-repaired-by) "
                            "is green on every check, those that failed here included")
        else:
            ci["detail"] = f"the merge commit's CI failed, and --ci-repaired-by does not repair it: {rep['detail']}"
    elif repaired_by:
        ci["repaired_by"] = {"sha": repaired_by, "status": "not used",
                             "detail": "only a failed post-merge CI is read against --ci-repaired-by"}
    checks.append(ci)
    return checks, pr_url, head_url, merge_url, runs, repaired_evidence


def strict_comment(item, kind):
    """ITEM when every field of a comment that reaches a decision of the review read has the type
    the forge documents, else Refused naming the fields: the body (a string, empty allowed), the
    author (text), the creation time (a timestamp with its offset), on GitHub the author association
    (text) and on GitLab the system flag (a boolean). Every filter and trust rule of a strict read
    sees a comment only after this check, so a malformed comment refuses instead of being dropped."""
    created = item.get("created_at")
    fields = [("body", isinstance(item.get("body"), str)), ("author", text(item.get("author")) is not None),
              ("created_at", isinstance(created, str) and getattr(when(created), "tzinfo", None) is not None)]
    if kind == "github":
        fields.append(("author_association", text(item.get("association")) is not None))
    if kind == "gitlab":
        fields.append(("system", isinstance(item.get("system"), bool)))
    bad = [name for name, ok in fields if not ok]
    if bad:
        raise Refused(f"a comment's {', '.join(bad)} is not of the type the forge documents")
    return item


def comment_items(forge, number, formal=True, strict=False):
    """The pull request's comments in the shape check_reviews reads, and (FORMAL) its formal
    reviews, which are read only to say why they do not count (see FORMAL_REVIEW). STRICT: a page
    that is not a list of objects, or a comment that fails strict_comment, refuses (Refused)
    instead of counting as empty or being dropped."""
    items = [{"body": c.get("body"), "created_at": c.get("created_at"), "updated_at": c.get("updated_at"),
              "url": c.get("html_url"), "author": (c.get("user") or {}).get("login"),
              "association": c.get("author_association"), "system": c.get("system")}
             for c in forge.pages(f"/issues/{number}/comments", strict=strict)]
    if strict:
        items = [strict_comment(c, forge.kind) for c in items]
    if formal:
        items += [{"body": r.get("body"), "created_at": r.get("submitted_at"), "url": r.get("html_url"),
                   "author": (r.get("user") or {}).get("login"), "association": r.get("author_association"),
                   "formal": True}
                  for r in forge.pages(f"/pulls/{number}/reviews")]
    return items


def head_abbreviations(args, forge, number, head):
    """(heads, short_at_head): the pull request's heads, read at most once, and whether an
    abbreviation of the final head names it: only on request, or where the forge keeps every
    head and nothing else shares the abbreviation (GitLab's versions)."""
    heads = once(lambda: forge.pull_heads(number))
    def short_at_head(sha):
        if args.accept_short_head_sha:
            return True
        try:
            listed = heads()
        except Unavailable:
            return None  # unknown for now: the review is pending
        if listed is None:
            return False
        versions, everything = listed
        return head in versions and {s for s in everything if s.startswith(sha)} == {head}
    return heads, short_at_head


def once(read):
    """READ, called at most once: later calls return its result, or raise its Unavailable
    again, so a walk that could not be read is not repeated for every reviewed head."""
    outcome = []
    def call():
        if not outcome:
            try:
                outcome.append((read(), None))
            except Unavailable as e:
                outcome.append((None, e))
        value, error = outcome[0]
        if error:
            raise error
        return value
    return call


def merged_matches(kind, forge, number, reviewed, head, same_tree, merge_sha, merge_commit, rebase=None, base=None,
                   heads=None, repo=None):
    """Is the merged content the content reviewed at head REVIEWED? Rule tree_equality: the merge
    commit's tree is the reviewed (final) head's tree. Rule patch_identity, when the trees differ
    because the base moved after the review: the merge commit's change against its first parent
    has the same patch identity as the reviewed head's change against its merge base. A rebase
    merge of several commits reports its last rebased commit as the merge commit, so when that
    commit's change does not match, the change from the base the rebase landed on (REBASE(),
    see rebase_base) is compared instead. BASE, where the forge gives it (a GitLab fast-forward),
    replaces the first parent; False means the forge gave none where one is needed.

    An older head named by an abbreviated SHA is compared only as the one head of the pull request
    (HEADS(), on GitLab) that the SHA abbreviates, and fails where the forge keeps no list of
    heads: sent as it is, a branch or tag of that name would take its place (#73). A full SHA
    always names the commit."""
    result = {"reviewed_head": reviewed, "rule": None}
    final = bool(head) and reviewed == head  # reviewed_heads names a review of the final head by the full head
    if final and same_tree:
        return {**result, "status": "passed", "rule": "tree_equality"}
    if not final and len(reviewed) < 40:
        try:
            listed = heads() if heads else None
        except Unavailable as e:
            return {**result, "status": "pending",
                    "detail": f"the review names an abbreviated SHA, and the pull request's heads could not be read ({e})"}
        if listed is None:
            return {**result, "status": "failed",
                    "detail": f"the review names a head by the abbreviated SHA {reviewed}, and this forge keeps "
                              "no list of a pull request's past heads to expand it from (a branch or tag, or a commit "
                              "made to share the abbreviation, could take its place): name the full 40-digit SHA, or "
                              "re-review at the final head"}
        heads_only, everything = listed
        known = sorted({sha for sha in everything if sha.startswith(reviewed)})
        if len(known) != 1 or known[0] not in heads_only:
            return {**result, "status": "failed",
                    "detail": f"the review names the abbreviated SHA {reviewed}, which "
                              f"{'matches more than one commit' if len(known) > 1 else 'matches no head'} of this pull "
                              "request (a branch or tag could take its name): name the full 40-digit SHA, or re-review at the final head"}
        reviewed = known[0]
        result["reviewed_sha"] = reviewed
    if base is False:
        return {**result, "status": "failed",
                "detail": "the trees differ, and the forge does not say which base the fast-forward started from"}
    parent = base or next(iter(parents_of(merge_commit) if merge_commit else []), None)
    if not head or not parent:
        return {**result, "status": "failed",
                "detail": "the trees differ, and the merge commit has no parent to compare its change against"}
    matched = change_matches(kind, forge, number, reviewed, final, parent, merge_sha, result)
    if repo and not final and matched.get("forge_diff") == "unavailable":
        return git_matches(repo, reviewed, head, parent, same_tree, result)
    if rebase is None or matched["status"] != "failed" or "patch_identity" not in matched:
        return matched
    try:
        base, count = rebase()
    except Unavailable as e:
        return {**matched, "status": "pending",
                "detail": f"the merge commit's change is not the reviewed change, and whether it is the last "
                          f"commit of a rebase merge could not be read ({e})"}
    if not base:
        return matched
    rebased = change_matches(kind, forge, number, reviewed, final, base, merge_sha, result, rebased=True)
    return {**rebased, "rebased_commits": count}


def change_matches(kind, forge, number, reviewed, final, parent, merge_sha, result, rebased=False):
    """Compare the patch identity of the reviewed change with that of the merged change: the
    merge commit's change since PARENT (its first parent, or the base a rebase merge landed on)."""
    # Three-dot compare diffs from the merge base: of PARENT and the reviewed head, the reviewed
    # change; of PARENT and the merge commit, the merged change. Gitea serves them as raw diffs
    # with ?output=diff since 1.27; an older Gitea ignores the parameter and answers JSON, or
    # (before 1.22) has no compare endpoint at all.
    compare = (f"/compare/{parent}...{reviewed}", f"/compare/{parent}...{merge_sha}")
    gitea_compare = kind == "gitea" and (rebased or not final)
    if kind in ("github", "gitlab"):
        paths = compare
    elif not final:
        paths = tuple(path + "?output=diff" for path in compare)
    elif rebased:
        paths = (f"/pulls/{number}.diff", compare[1] + "?output=diff")
    else:
        paths = (f"/pulls/{number}.diff", f"/git/commits/{merge_sha}.diff")
    if final:
        no_compare_diff = {**result, "status": "failed",
                           "detail": "the merge is a rebase merge of several commits, and this Gitea's API returns "
                                     "no diff of their combined change (compare with ?output=diff needs Gitea 1.27 "
                                     "or later): the trees differ, so the merged content cannot be confirmed"}
    else:
        no_compare_diff = {**result, "status": "failed", "forge_diff": "unavailable",
                           "detail": "the review names an older head, and this Gitea's API returns no diff of an "
                                     "older head's change (compare with ?output=diff needs Gitea 1.27 or later): "
                                     "re-review at the final head"}
    try:
        texts = [forge.diff(path) for path in paths]
    except ValueError as e:  # GitLab: a compare entry with no text diff
        return {**result, "status": "failed", "detail": f"the trees differ, and the patch identity cannot be established: {e}"}
    except (Unavailable, NotFound) as e:
        if gitea_compare and isinstance(e, NotFound):
            return no_compare_diff
        why = str(e) if isinstance(e, Unavailable) else "the forge did not find it"
        return {**result, "status": "pending",
                "detail": f"the trees differ, and a diff for the patch identity could not be read ({why})"}
    if gitea_compare and any(t.lstrip().startswith(b"{") for t in texts):
        return no_compare_diff
    try:
        (was_reviewed, files), (merged, _) = (patch_identity(t) for t in texts)
    except ValueError as e:
        return {**result, "status": "failed", "detail": f"the trees differ, and the patch identity cannot be established: {e}"}
    result = {**result, "base_parent_sha": parent,
              "patch_identity": {"reviewed_change": was_reviewed, "merge_change": merged, "files": files}}
    if was_reviewed == merged:
        result.update(status="passed", rule="patch_identity")
    elif rebased:
        result.update(status="failed", detail="the trees differ, and the combined change of the rebase merge's commits "
                                              "is not the reviewed change")
    else:
        result.update(status="failed", detail="the trees differ, and the merge commit's change is not the reviewed change")
    return result


def rebase_base(forge, number, head, merge_commit):
    """(base, count) for a rebase merge of COUNT commits: the commit it landed on, the parent of
    its first rebased commit. (None, 0) when the merge is not one. The forge reports the last
    rebased commit as the merge commit; it counts as a rebase merge when the pull request's
    commits form one line of 2 to MAX_REBASED commits from its head, and that many commits
    ending at the merge commit each have one parent and carry the same commit messages in the
    same order."""
    try:
        listed = forge.pages(f"/pulls/{number}/commits")
    except NotFound:
        return None, 0
    if not 2 <= len(listed) <= MAX_REBASED:
        return None, 0
    # Ordered by the parent chain from the head, newest first: GitHub lists the commits oldest
    # first and Gitea newest first. A pull request whose commits are not one line is not read.
    by_sha = {(c.get("sha") or "").lower(): c for c in listed}
    commits, sha = [], head
    while sha in by_sha and len(commits) < len(listed):
        commits.append(by_sha[sha])
        sha = next(iter(parents_of(by_sha[sha])), "")
    if len(commits) != len(listed):
        return None, 0
    commit = merge_commit
    for i, pr_commit in enumerate(commits):
        if not commit:
            return None, 0
        parents = parents_of(commit)
        message = message_of(commit)
        if len(parents) != 1 or not message or message != message_of(pr_commit):
            return None, 0
        sha = parents[0]
        if i == len(commits) - 1:
            return sha, len(commits)
        commit = forge.get_or_none(f"/git/commits/{sha}") or {}
    return None, 0


def message_of(commit):
    """A commit's message: top level on GitHub's git/commits, under "commit" elsewhere. Optional
    text: absent or null reads as no message (real answers without it are in the fixtures), and a
    value of another type is Malformed."""
    message = typed(commit, "message", "string", "a commit's message", nullable=True, absent=True)
    if not message and commit.get("commit") is not None:
        message = typed(typed(commit, "commit", "object", "a commit's commit"), "message", "string",
                        "a commit's message", nullable=True, absent=True)
    return (message or "").strip()


def parents_of(commit):
    """A commit's parent SHAs, lower-cased: a list of objects, each with a full SHA. Absent or null
    is a commit without a parent, which the content check fails."""
    return [typed(p, "sha", "sha", "a commit's parent sha").lower()
            for p in typed(commit, "parents", "list", "a commit's parents", nullable=True, absent=True) or []]


def read_commit(commit, kind, whole=True):
    """COMMIT once its decision fields are of the types the forge documents (Malformed otherwise):
    the tree (not on GitLab, whose commits carry none) and, WHOLE, the parents and the message. An empty COMMIT
    (the forge does not know it) is left as it is."""
    if commit:
        tree_of(commit, kind)
        if whole:
            parents_of(commit)
            message_of(commit)
    return commit


def patch_identity(diff):
    """(digest, number of files) of a unified git diff, the same function for both forges.

    Kept, in order: each "diff --git" line, the mode, new/deleted file and rename/copy lines,
    and every hunk line: context, added, removed and "\\ No newline". Dropped: index lines,
    the ---/+++ lines, hunk headers with their line numbers, similarity scores and blank
    separator lines. Only CRLF line endings are normalised; the bytes are hashed as they are, never
    decoded, so text that is not UTF-8 keeps every byte. A change carried onto a newer base
    keeps its digest only when its hunks, context included, are unchanged; any changed line
    or context changes it. A binary or empty change has no identity (ValueError)."""
    if isinstance(diff, str):
        diff = diff.encode("utf-8")
    kept, files, in_hunk = [], 0, False
    for line in diff.replace(b"\r\n", b"\n").split(b"\n"):
        if line.startswith(b"diff --git "):
            files, in_hunk = files + 1, False
            kept.append(line)
        elif not files or not line:
            continue
        elif line.startswith(b"@@"):
            in_hunk = True
        elif in_hunk and line[:1] in (b" ", b"+", b"-", b"\\"):
            kept.append(line)
        elif not line.strip():
            continue
        elif line.startswith((b"Binary files ", b"GIT binary patch")):
            raise ValueError("the change includes a binary file")
        elif not line.startswith((b"index ", b"--- ", b"+++ ", b"similarity index ", b"dissimilarity index ")):
            kept.append(line)
    if not files:
        raise ValueError("the change is empty")
    return hashlib.sha256(b"\n".join(kept)).hexdigest(), files


# What git answers depends on the clone's local state as well as on the two SHAs. Each such input
# is pinned here, refused, or harmless (it can only make the identities differ or git fail):
# - the caller's environment: every GIT_* variable is dropped (GIT_DIR, GIT_WORK_TREE, the object
#   directories, GIT_CONFIG_*), and only the ones below are set;
# - system and global configuration and attributes are not read; the clone's own configuration is,
#   so every key that changes the diff's text is overridden by an option or a -c below;
# - replace refs, grafts and the commit-graph (a cache that git trusts for parents) are not used;
# - nothing is fetched: from git 2.46 GIT_NO_LAZY_FETCH stops every lazy fetch, so a partial clone
#   that lacks an object fails; an older git may ignore the variable, so there any partial-clone or
#   promisor setting refuses, whatever its value. Git decides both by its own exit status: the
#   helper never reads a setting's value.
# - a shallow clone is refused: its merge base is not the real one.
GIT_DIFF = ("diff", "--no-color", "--no-ext-diff", "--no-textconv", "--find-renames", "--unified=3",
            "--inter-hunk-context=0", "--diff-algorithm=myers", "--indent-heuristic", "--no-relative",
            "--ignore-submodules=none", "--submodule=short", "--src-prefix=a/", "--dst-prefix=b/",
            "-O" + os.devnull)  # no order file: git's own path order
GIT_CONFIG = ("--no-replace-objects", "-c", "core.quotePath=true", "-c", "diff.noprefix=false",
              "-c", "diff.mnemonicPrefix=false", "-c", "diff.relative=false", "-c", "diff.suppressBlankEmpty=false",
              "-c", "diff.renames=true", "-c", f"core.attributesFile={os.devnull}", "-c", "core.commitGraph=false",
              "-c", "core.fsmonitor=false")
GIT_ENV = {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1",
           "GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": os.devnull, "GIT_NO_LAZY_FETCH": "1",
           "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
GIT_TIMEOUT = 60


def git_env():
    """The process environment without the caller's GIT_* variables, plus GIT_ENV."""
    return {**{k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}, **GIT_ENV}


NO_LAZY_FETCH = (2, 46)  # from here every git honours GIT_NO_LAZY_FETCH; some older patch releases do too
PARTIAL_CLONE_KEYS = r"^(extensions\.partialclone|remote\..*\.(promisor|partialclonefilter))$"


def git_version(run):
    """(major, minor) of the git that runs, or None when its version cannot be read."""
    m = re.match(rb"git version (\d+)\.(\d+)", run("version").stdout)
    return (int(m[1]), int(m[2])) if m else None


def git_change_identity(repo, base, sha):
    """patch_identity of SHA's change against its merge base with BASE, as git computes it in the
    clone at REPO. Both are full SHAs the forge named. Nothing is fetched: a commit the clone lacks
    is a ValueError that says so, and so is a shallow clone, or, on a git older than 2.46, a clone
    with a partial-clone or promisor setting."""
    for c in (base, sha):
        if not re.fullmatch(r"[0-9a-f]{40}", c or ""):
            raise ValueError(f"{c!r} is not a full 40-digit SHA")

    def run(*args):
        try:
            return subprocess.run(["git", "-C", str(repo), *GIT_CONFIG, *args], capture_output=True,
                                  stdin=subprocess.DEVNULL, timeout=GIT_TIMEOUT, env=git_env())
        except FileNotFoundError:
            raise ValueError("git is not installed")
        except subprocess.TimeoutExpired:
            raise ValueError(f"git did not answer within {GIT_TIMEOUT} seconds")

    def git(*args):
        r = run(*args)
        if r.returncode != 0:
            raise ValueError(f"git {args[0]} failed in {repo}: "
                             + (r.stderr.decode("utf-8", "replace").strip().splitlines() or ["no message"])[-1])
        return r.stdout

    if git("rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ValueError(f"the clone at {repo} is shallow, so its merge base is not the real one: use a full clone")
    version = git_version(run)
    if version is None or version < NO_LAZY_FETCH:
        names = run("config", "-z", "--name-only", "--get-regexp", PARTIAL_CLONE_KEYS)
        if names.returncode not in (0, 1) or names.stdout:
            raise ValueError(f"the clone at {repo} has a partial-clone or promisor setting, and this git "
                             f"(older than 2.46, or of a version it does not report) cannot be relied on not to "
                             f"fetch: use a full clone without them, or git 2.46 or later")
    for c in (base, sha):
        if run("cat-file", "-e", f"{c}^{{commit}}").returncode != 0:
            raise ValueError(f"the commit {c} is not in the clone at {repo}: fetch it, then run again")
    merge_base = git("merge-base", base, sha).decode().strip()
    return patch_identity(git(*GIT_DIFF, merge_base, sha, "--"))[0]


def git_matches(repo, reviewed, head, parent, same_tree, result):
    """The rule patch_identity from git, for a review of an older head where the forge gives no
    diff: the merged content is the final head's by the forge's own tree equality, and git in the
    clone gives the reviewed head's change and the final head's change, each against its merge base
    with PARENT (the merge commit's first parent, as the forge names it), the same identity. Git's
    identity is never taken for the merged change itself."""
    result = {**result, "identity_source": "git", "base_parent_sha": parent}
    if not same_tree:
        return {**result, "status": "failed",
                "detail": "the forge gives no diff, and the merged tree is not the final head's: a review of an older "
                          "head carries over on git's identity only when the forge shows the merged content is the "
                          "final head's (equal trees); re-review at the final head"}
    try:
        was_reviewed, final_change = git_change_identity(repo, parent, reviewed), git_change_identity(repo, parent, head)
    except ValueError as e:
        return {**result, "status": "failed",
                "detail": f"the forge gives no diff, and git could not compute the patch identity ({e})"}
    result["patch_identity"] = {"reviewed_change": was_reviewed, "final_head_change": final_change}
    if was_reviewed == final_change:
        return {**result, "status": "passed", "rule": "patch_identity"}
    return {**result, "status": "failed",
            "detail": "the forge gives no diff, and in git the final head's change is not the reviewed change: "
                      "re-review at the final head"}


def tree_of(commit, kind):
    """The tree SHA: top level on GitHub's git/commits, under "commit" on Gitea's; None on GitLab,
    whose commits carry no tree id, and for a commit the forge does not know (empty)."""
    if kind == "gitlab" or not commit:
        return None
    holder = commit if kind == "github" else typed(commit, "commit", "object", "a Gitea commit's commit")
    return typed(typed(holder, "tree", "object", "a commit's tree"), "sha", "sha", "a commit's tree sha").lower()


def evidence_for(pr_url, head_url, merge_url, runs, repaired=None):
    """The evidence of a confirmed delivery. After a repair the merge commit's own runs are red, so
    they are not post_merge_ci evidence: the later commit's runs are, as post_merge_ci_repaired,
    the finished entries the repair built (REPAIRED)."""
    ev = [{"kind": "reviewed_head", "ref": head_url}, {"kind": "human_merge", "ref": pr_url}]
    if repaired:
        ev += repaired
    else:
        ev += [{"kind": "post_merge_ci", "ref": u} for u in ci_evidence(runs, merge_url)]
    if len(ev) > MAX_EVIDENCE or any(not text(e["ref"]) or len(e["ref"].encode()) > MAX_REF for e in ev):
        return None
    return ev


# ---------------------------------------------------------------- CLI

def build_parser():
    return add_arguments(ArgParser(prog="verify_delivery.py", description=__doc__.split("\n\n")[0],
                                   allow_abbrev=False))


def add_arguments(p):
    """The options of this check, on parser P (forge-gates adds them to its subcommands)."""
    p.add_argument("--pr", required=True, help="pull or merge request URL, owner/repo#N, or owner/repo with --number")
    p.add_argument("--number", type=int, help="pull request number when --pr is owner/repo")
    p.add_argument("--forge", choices=("github", "gitea", "gitlab"), help="forge type (default: from the URL; github for owner/repo)")
    p.add_argument("--api-base", help="REST API base, e.g. https://git.example.org/api/v1 (required for Gitea)")
    p.add_argument("--token-env", help="environment variable naming the token FILE (default GITHUB_TOKEN_FILE, GITEA_TOKEN_FILE or GITLAB_TOKEN_FILE)")
    p.add_argument("--forge-user", help="the user name the token is stored under in Git's credential helper (default: any)")
    p.add_argument("--anonymous", action="store_true", help="no token (public repositories; low rate limits)")
    p.add_argument("--review", action="append", default=[], metavar="NAME=REGEX",
                   help="a required review: a regex with a (?P<sha>...) group; replaces the defaults, repeatable")
    p.add_argument("--required-reviews", type=int, help="how many of the reviews must be READY (default: all)")
    p.add_argument("--external-review", choices=EXTERNAL_REVIEWS,
                   help="whether the project has an external review: required (the local and the external review) "
                        "or none (the local review only); default: both reviews, as before")
    p.add_argument("--verdict-pattern", default=DEFAULT_VERDICT, help="regex a review must match to count as READY")
    p.add_argument("--review-author", action="append", default=[], metavar="NAME=LOGIN",
                   help="an account whose comments may give review NAME; replaces the default for NAME, repeatable")
    p.add_argument("--trust-any-author", action="store_true",
                   help="accept a review from any author (only where just trusted accounts can comment); reported")
    p.add_argument("--accept-short-head-sha", action="store_true",
                   help="accept a review naming the final head by an abbreviated SHA (reviews posted before 1.32.1); reported")
    p.add_argument("--allow-bot-merge", action="store_true", help="accept a merge by a bot or app account")
    p.add_argument("--merger", action="append", default=[], help="allowlist of accounts that may merge, repeatable")
    p.add_argument("--bot-account", action="append", default=[], help="treat this account as a bot, repeatable")
    p.add_argument("--known-flaky", action="append", default=[], help="check/status name to report as known flaky, repeatable")
    p.add_argument("--ci-repaired-by", metavar="SHA",
                   help="the full SHA of a later pull request's merge commit whose green CI repairs the merge commit's "
                        "failed CI (verdict confirmed_after_repair); never inferred")
    p.add_argument("--repo", metavar="DIR",
                   help="a local clone: where the forge gives no diff, the patch identity that carries a review of an "
                        "older head over is computed by git there (never fetched; reported as identity_source git)")
    return p


class ArgParser(argparse.ArgumentParser):
    """Argument errors become a UsageError, so they too produce the JSON document. The message
    never repeats what was typed: a token pasted onto the command line must not be printed."""

    def error(self, message):
        if message.startswith("unrecognized arguments"):
            message = "unrecognized arguments (a token is never passed as an argument; see --token-env)"
        raise UsageError(re.sub(r"(invalid \w+ value|invalid choice): .*", r"\1", message))


def resolve(args, env, run=subprocess.run):
    required_given = args.required_reviews
    specs = []
    for item in args.review or []:
        name, sep, rx = item.partition("=")
        if not sep or not name or not rx:
            raise UsageError("--review takes NAME=REGEX")
        specs.append((name, rx))
    specs = specs or DEFAULT_REVIEWS
    compiled = []
    for name, rx in specs:
        try:
            pat = re.compile(rx)
        except re.error:
            raise UsageError("a --review pattern is not a valid regular expression")
        if "sha" not in pat.groupindex:
            raise UsageError("a --review pattern needs a (?P<sha>...) group")
        compiled.append((name, pat))
    args.reviews = compiled
    names = {name for name, _ in compiled}
    args.review_authors = {}
    for item in args.review_author:
        name, sep, login = item.partition("=")
        if not sep or not name or not login.strip():
            raise UsageError("--review-author takes NAME=LOGIN")
        if name not in names:
            raise UsageError("--review-author names a review that is not configured (see --review)")
        args.review_authors.setdefault(name, set()).add(login.strip().lower())
    if args.trust_any_author and args.review_authors:
        raise UsageError("give either --review-author or --trust-any-author, not both")
    args.required_reviews = len(compiled) if args.required_reviews is None else args.required_reviews
    if not 1 <= args.required_reviews <= len(compiled):
        raise UsageError(f"--required-reviews must be between 1 and {len(compiled)}")
    # What the caller configured, kept so a policy is applied to it, never to an earlier policy's result.
    args.configured = (compiled, bool(args.review), None if required_given is None else args.required_reviews,
                       {name: set(logins) for name, logins in args.review_authors.items()})
    if getattr(args, "external_review", None):
        apply_external_review(args, args.external_review)
    try:
        args.verdict = re.compile(args.verdict_pattern)
    except re.error:
        raise UsageError("--verdict-pattern is not a valid regular expression")
    if args.ci_repaired_by is not None:
        if not re.fullmatch(r"[0-9a-fA-F]{40}", args.ci_repaired_by):
            raise UsageError("--ci-repaired-by takes the full 40-digit SHA of a merge commit")
        args.ci_repaired_by = args.ci_repaired_by.lower()
    # Logins are case-insensitive on GitHub and Gitea: compared lowercased, as --review-author is.
    args.bot_accounts = {login.strip().lower() for login in args.bot_account}
    args.mergers = {login.strip().lower() for login in args.merger}
    kind, api_base, owner, repo, number = parse_ref(args.pr, args.number, args.forge, args.api_base)
    if not api_base:
        example = "https://gitlab.example.org/api/v4" if kind == "gitlab" else "https://git.example.org/api/v1"
        raise UsageError(f"--api-base is required for {'GitLab without a merge request URL' if kind == 'gitlab' else 'Gitea'} "
                         f"(for example {example})")
    if not api_base.startswith(("https://", "http://")):
        raise UsageError("--api-base must be an http(s) URL")
    if api_base.startswith("http://") and not args.anonymous:
        raise UsageError("a token is only sent over https: use an https --api-base (or --anonymous)")
    if args.forge_user is not None and (not args.forge_user or any(c in args.forge_user for c in "\r\n\0")):
        raise UsageError("--forge-user takes a user name on one line")
    token = None
    if not args.anonymous:
        var = args.token_env or {"github": "GITHUB_TOKEN_FILE", "gitlab": "GITLAB_TOKEN_FILE"}.get(kind, "GITEA_TOKEN_FILE")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", var):
            raise UsageError("--token-env takes the NAME of an environment variable, not a token")
        # A token can look like a variable name, so a --token-env value is never repeated.
        shown = "the variable named by --token-env" if args.token_env else var
        path = env.get(var)
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    token = f.read().strip()
            except OSError:
                raise UsageError(f"the token file named by {shown} cannot be read")
            if not token:
                raise UsageError(f"the token file named by {shown} is empty")
        elif args.token_env:
            raise UsageError(f"set {shown} to the path of a file holding a read-only token (or pass --anonymous)")
        else:
            host = credential_host(api_base)
            token = credential_token(host, args.forge_user, env, run)
            if not token:
                raise UsageError(f"no token for {host}: store one for https://{host} in Git's credential helper, "
                                 f"set {var} to the path of a file holding a read-only token, or pass --anonymous")
    return kind, api_base, owner, repo, number, token


def credential_host(api_base):
    """The host Git's credential helper keeps the token under: the API base's host and port, and
    github.com for https://api.github.com."""
    host = urllib.parse.urlsplit(api_base).netloc.rpartition("@")[2].lower()
    return "github.com" if host == "api.github.com" else host


def credential_token(host, user, env, run=subprocess.run):
    """The password Git's credential helper stores for https://HOST (under USER when given), or
    None. One `git credential fill`, with no shell, a timeout and every prompt switched off, so a
    missing entry fails instead of asking. The token travels on the helper's stdout, never on a
    command line, and is kept in memory only; git's stderr is discarded."""
    clean = {k: v for k, v in env.items() if k.upper() not in ("GIT_ASKPASS", "SSH_ASKPASS")}
    clean.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    query = f"protocol=https\nhost={host}\n" + (f"username={user}\n" if user else "") + "\n"
    try:
        r = run(["git", "-c", "core.askPass=", "-c", "credential.interactive=false", "credential", "fill"],
                input=query.encode("utf-8"), env=clean, capture_output=True, timeout=CREDENTIAL_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    fields = dict(line.partition("=")[::2] for line in (r.stdout or b"").decode("utf-8", "replace").splitlines())
    token = fields.get("password", "").strip()
    return token if token and not any(c.isspace() for c in token) else None


def emit(doc, stdout, token):
    text = json.dumps(doc, indent=2, sort_keys=False)
    if token and len(token) >= 8:
        text = text.replace(token, "***")  # defence in depth: nothing above ever includes it
    stdout.write(text + "\n")


def main(argv=None, env=None, stdout=None, stderr=None, opener=None, sleep=time.sleep, run=subprocess.run):
    env = os.environ if env is None else env
    stdout, stderr = stdout or sys.stdout, stderr or sys.stderr
    token = None
    try:
        try:
            args = build_parser().parse_args(argv)
        except SystemExit as e:  # --help
            return EXIT_USAGE if e.code else 0
        kind, api_base, owner, repo, number, token = resolve(args, env, run)
    except UsageError as e:
        doc, code = failure(e)
    else:
        doc, code = deliver(args, make_forge(token, kind, api_base, owner, repo, opener, sleep), kind, owner, repo, number)
    emit(doc, stdout, token)
    return code


def apply_external_review(args, policy, reviewer=None):
    """Set the reviews that must be READY from a project's external review POLICY, applied to what the
    caller configured (resolve keeps it in args.configured). A caller's own --review set must name a review
    local, and under none none named external. Under either policy a --required-reviews below the
    reviews it leaves is a usage error. none: the reviews without the one named
    external (when the caller named no reviews of its own), so the local review alone. required: every
    configured review, one of them named external; a --required-reviews below that would read fewer
    reviews than the policy and is a usage error. REVIEWER, the account the policy names for the
    external review, is the only author that review counts from: a --review-author naming another
    account for it, or --trust-any-author, is a usage error."""
    compiled, named, required, authors = args.configured
    authors = {name: set(logins) for name, logins in authors.items()}
    names = {name for name, _ in compiled}
    if named and "local" not in names:  # a caller's own set never drops the local review
        raise UsageError("a review policy requires the local review: --review configures no review named local")
    if named and policy == "none" and "external" in names:
        raise UsageError("no external review is done (external_review none): --review configures a review named external")
    if policy == "none":
        specs = compiled if named else [(name, pat) for name, pat in compiled if name != "external"]
        if required is not None and required < len(specs):  # the rule required has: the policy reads them all
            raise UsageError(f"no external review is done (external_review none): --required-reviews {required} "
                             f"would read fewer than the {len(specs)} reviews it leaves")
        required = len(specs)
    elif policy == "required":
        specs = compiled
        if "external" not in {name for name, _ in specs}:
            raise UsageError("the external review is required, and --review configures no review named external")
        if required is not None and required < len(specs):
            raise UsageError(f"the external review is required: --required-reviews {required} would read fewer than "
                             f"the {len(specs)} configured reviews")
        required = len(specs)
        if reviewer:
            login = reviewer.lower()
            if args.trust_any_author:
                raise UsageError(f"the external review is recorded as posted from {reviewer}: --trust-any-author "
                                 "would count it from any account")
            if authors.get("external", {login}) != {login}:
                raise UsageError(f"the external review is recorded as posted from {reviewer}: --review-author "
                                 "external names another account")
            authors["external"] = {login}
    else:
        raise UsageError(f"an external review policy is required or none, not {policy!r}")
    if not specs:
        raise UsageError("no review is left to require")
    args.reviews, args.required_reviews, args.review_authors = specs, required, authors


def make_forge(token, kind, api_base, owner, repo, opener=None, sleep=time.sleep):
    return (GitLabForge if kind == "gitlab" else Forge)(Http(token, kind, opener=opener, sleep=sleep), kind, api_base, owner, repo)


def failure(e):
    """(document, exit code) for a check stopped by E."""
    if isinstance(e, UsageError):
        return {"verdict": "not_confirmed", "error": {"kind": "usage", "message": str(e)}, "checks": []}, EXIT_USAGE
    if isinstance(e, Unavailable):
        kind = "malformed" if isinstance(e, Malformed) else "unavailable"
        return {"verdict": "pending", "error": {"kind": kind, "message": str(e)}, "checks": []}, EXIT_PENDING
    return ({"verdict": "not_confirmed", "error": {"kind": "not_found", "message": "a record the pull request refers to was not found"},
             "checks": []}, EXIT_NOT_CONFIRMED)


def deliver(args, forge, kind, owner, repo, number):
    """(document, exit code): the delivery verdict for pull request NUMBER, as main prints it."""
    try:
        checks, pr_url, head_url, merge_url, runs, repaired_evidence = verify(args, forge, kind, number)
    except (UsageError, Unavailable, NotFound) as e:
        return failure(e)
    except SHAPE_ERRORS as e:  # a malformed answer: pending, never passed and never a traceback
        return failure(malformed(e))
    statuses = {c["status"] for c in checks}
    verdict = ("not_confirmed" if "failed" in statuses else "pending" if "pending" in statuses
               else "confirmed_after_repair" if "repaired" in statuses else "confirmed")
    doc = {"verdict": verdict, "pr": {"forge": kind, "repo": f"{owner}/{repo}", "number": number, "url": pr_url},
           "checks": checks}
    if verdict in DELIVERED:
        evidence = evidence_for(pr_url, head_url, merge_url, runs, repaired_evidence if verdict != "confirmed" else None)
        if evidence is None:
            verdict = doc["verdict"] = "not_confirmed"
            doc["error"] = {"kind": "evidence", "message": "the evidence would not fit its limits (16 entries, 512 bytes "
                                                           "each, every reference text that encodes as UTF-8)"}
        else:
            doc["evidence"] = evidence
    return doc, EXIT_CONFIRMED if verdict in DELIVERED else EXIT_PENDING if verdict == "pending" else EXIT_NOT_CONFIRMED


if __name__ == "__main__":
    sys.exit(main())
