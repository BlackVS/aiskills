"""Every forge read of verify-delivery and of the gates, with each field of the answer absent, null or of
a wrong type: the run ends with its JSON document and a documented exit code, never a traceback. One
scenario per forge; the stand-in forges are the ones the other test modules use. No network."""
import copy
import io
import json
import re
import traceback
import unittest
import urllib.parse

from tests import test_forge_gates as tfg
from tests.test_forge_gates import setUpModule, tearDownModule  # noqa: F401 (no machine's checkout or aimem)
from tests import test_verify_delivery as tvd

vd, fg = tvd.vd, tfg.fg
MISSING = object()


def wrong(v):
    if isinstance(v, bool):
        return "false" if v is False else "true"
    if isinstance(v, str):
        return 123
    if isinstance(v, int):
        return "1"
    if isinstance(v, (dict, list)):
        return "x"
    return "x"


# Values Python reads as a number, as false or as empty: each is served where the field holds a value
# of another type (the same type would be a valid answer, not a malformed one).
TYPED = {"false": False, "true": True, "zero": 0, "str": "", "list": [], "dict": {}}


# value: the right type but not a value the forge documents, served only where a time or a state is
# read: a text that is not a time, and a state word no forge has.
TIME_KEYS = {"merged_at", "created_at", "updated_at", "submitted_at"}
STATE_KEYS = {"state", "status", "conclusion"}


def undocumented(key, v, form="value"):
    if not isinstance(v, str):
        return MISSING
    if key in TIME_KEYS:
        # beyond: the time as served with text after its offset ("Z:30" for a time in Z)
        # hour: the time with offset minutes of 60, which a parser reads as one hour more
        hour = re.sub(r"(?:Z|([+-]\d{2}):\d{2})$", lambda m: (m.group(1) or "+00") + ":60", v)
        return {"value": "unknown", "offsetless": "2026-09-28T10:00:00", "beyond": v + ":30", "hour": hour}[form]
    if form != "value":
        return MISSING
    if key in STATE_KEYS:
        return "unknown_state"
    return MISSING


def other_type(v, new):
    return type(v) is not type(new)


def apply(node, path, kind):
    """Mutate NODE at PATH ('*' = every element) in place; returns whether anything changed."""
    if not path:
        return False
    key, rest = path[0], path[1:]
    targets = []
    if key == "*":
        if isinstance(node, list):
            targets = list(range(len(node)))
    elif isinstance(node, dict) and key in node:
        targets = [key]
    elif isinstance(node, list) and key.isdigit() and int(key) < len(node):
        targets = [int(key)]  # one element alone
    hit = False
    for k in targets:
        if rest:
            hit |= apply(node[k], rest, kind)
            continue
        v = node[k]
        if kind == "absent":
            if isinstance(node, dict):
                del node[k]
            else:
                node[k] = MISSING
        elif kind == "null":
            node[k] = None
        elif kind == "wrong":
            node[k] = wrong(v)
        elif kind in TYPED:
            if not other_type(v, TYPED[kind]):
                continue
            node[k] = copy.deepcopy(TYPED[kind])
        elif kind == "unpaired":
            if not isinstance(v, str):
                continue
            node[k] = v + "\ud800"
        elif kind in ("value", "offsetless", "beyond", "hour"):
            new = undocumented(k, v, kind)
            if new is MISSING:
                continue
            node[k] = new
        hit = True
    if key == "*" and isinstance(node, list) and kind == "absent" and not rest:
        node[:] = [x for x in node if x is not MISSING]
    return hit


def whole(body, kind):
    if kind == "absent":
        return {} if isinstance(body, dict) else []
    if kind == "null":
        return None
    if kind == "wrong":
        return [] if isinstance(body, dict) else {}
    if kind in TYPED and other_type(body, TYPED[kind]):
        return copy.deepcopy(TYPED[kind])
    return MISSING


class Mutator:
    def __init__(self, inner, route, path, kind):
        self.inner, self.route, self.path, self.kind, self.hits = inner, re.compile(route), path, kind, 0

    def __call__(self, req, timeout=None):
        resp = self.inner(req, timeout)
        url = urllib.parse.urlsplit(req.full_url)
        where = url.path + ("?" + url.query if url.query else "")
        if req.get_method() != "GET" or not self.route.search(where):
            return resp
        raw = resp.read()
        try:
            body = json.loads(raw)
        except ValueError:
            return tvd.Response(resp.status, raw, dict(resp.headers.items()))
        if self.path == []:
            new = whole(body, self.kind)
            if new is MISSING:
                return tvd.Response(resp.status, raw, dict(resp.headers.items()))
            body = new
            self.hits += 1
        else:
            body = copy.deepcopy(body)
            if apply(body, self.path, self.kind):
                self.hits += 1
        return tvd.Response(resp.status, json.dumps(body).encode(), dict(resp.headers.items()))


def outcome(run):
    try:
        code, doc = run()
    except Exception as e:
        tb = traceback.extract_tb(e.__traceback__)
        return f"TRACEBACK {type(e).__name__} in {tb[-1].name}"
    if "verdict" in doc:
        bad = [c["name"] + ":" + c["status"] for c in doc.get("checks", []) if c["status"] not in ("passed",)]
        err = doc.get("error", {}).get("kind")
        return f"exit {code} {doc['verdict']}" + (f" error={err}" if err else "") + (f" [{', '.join(bad)}]" if bad else "")
    if "status" in doc:
        bad = [c["name"] + ":" + c["status"] for c in doc.get("checks", []) if c["status"] != "passed"]
        return f"exit {code} {doc['status']}" + (f" [{', '.join(bad)}]" if bad else "")
    return f"exit {code} error={doc.get('error', {}).get('kind')}"


H, M, P, OLD = tvd.HEAD, tvd.MERGE, tvd.PARENT, tvd.OLD
VD_READS = {
    "pull": (r"/pulls/42$", [[], ["state"], ["merged"], ["merged_at"], ["merge_commit_sha"], ["html_url"],
                             ["head"], ["head", "sha"], ["merged_by"], ["merged_by", "login"], ["merged_by", "type"],
                             ["merged_by", "id"]]),
    "comments": (r"/issues/42/comments", [[], ["*"], ["*", "body"], ["*", "created_at"], ["*", "updated_at"],
                                          ["*", "html_url"], ["*", "user"], ["*", "user", "login"],
                                          ["*", "author_association"]]),
    "formal reviews": (r"/pulls/42/reviews", [[], ["*"], ["*", "body"], ["*", "submitted_at"], ["*", "html_url"],
                                              ["*", "user"], ["*", "author_association"]]),
    "head commit": (rf"/git/commits/{H}$", [[], ["html_url"], ["tree"], ["tree", "sha"], ["commit"], ["commit", "tree"],
                                            ["commit", "tree", "sha"]]),
    "merge commit": (rf"/git/commits/{M}$", [[], ["html_url"], ["tree"], ["tree", "sha"], ["commit"],
                                             ["commit", "tree"], ["commit", "tree", "sha"], ["parents"], ["parents", "*"],
                                             ["parents", "*", "sha"], ["message"], ["commit", "message"]]),
    "check runs": (rf"/commits/{M}/check-runs", [[], ["check_runs"], ["check_runs", "*"], ["check_runs", "*", "status"],
                                                 ["check_runs", "*", "conclusion"], ["check_runs", "*", "name"],
                                                 ["check_runs", "*", "html_url"]]),
    "statuses": (rf"/commits/{M}/status", [[], ["statuses"], ["statuses", "*"], ["statuses", "*", "status"],
                                           ["statuses", "*", "context"], ["statuses", "*", "target_url"]]),
    "pull commits": (r"/pulls/42/commits", [[], ["*"], ["*", "sha"], ["*", "parents"], ["*", "parents", "*", "sha"],
                                            ["*", "commit"], ["*", "commit", "message"], ["*", "message"]]),
    "rebased commit": (rf"/git/commits/{P}$", [[], ["parents"], ["parents", "*", "sha"], ["message"],
                                               ["commit", "message"]]),
}
SCENARIOS = {
    "confirmed": lambda t: None,
    "older head": lambda t: t.reviewed_only_at_older_head(),
    "rebase": lambda t: t.rebase_merge(),
    # the merge commit's CI failed and a later pull request's merge commit, green, repaired it
    "repair": lambda t: (t.ci_fail(), t.repair()),
    # the merge commit's CI still running (GitHub in_progress, Gitea pending), the later one green: pending,
    # and no repair
    "repair running": lambda t: (t.ci_fail(pending=True), t.repair()),
    # the pull request not merged yet: pending, and its state word decides
    "open": lambda t: t.fake.data["pull"].update(state="open", merged=False, merged_at=None, merged_by=None,
                                                 merge_commit_sha=None),
    # two checks failed on the merge commit; on the later commit the first succeeds and the second did
    # not run and succeed (GitHub: skipped; Gitea: absent). Refused as served: no mutation of one run alone
    # may open the repair
    "repair two failed": lambda t: (t.ci_fail(0), t.ci_fail(1), t.repair(later_ci=lambda runs: (
        runs[1].update(conclusion="skipped") if t.forge == "github" else runs.pop(1)))),
    # GitHub only: the merge commit's check run queued
    "repair queued": lambda t: (t.fake.data["check_runs"]["check_runs"][0].update(status="queued", conclusion=None),
                                t.repair()),
}
# unpaired: a text with a lone UTF-16 surrogate appended, which JSON escapes and Python reads but no
# UTF-8 text holds; served only where the field holds a text.
# offsetless: a time without its offset, served only where a time is read.
# beyond: a time with text after its offset, served only where a time is read.
# hour: a time whose offset minutes are 60 (read as one hour more), served only where a time is read.
KINDS = ("absent", "null", "wrong", *TYPED, "unpaired", "value", "offsetless", "beyond", "hour")


def vd_run(cls, scenario, mut, extra=()):
    t = cls("test_confirmed_delivery")
    t.setUp()
    try:
        SCENARIOS[scenario](t)
        opener = Mutator(t.fake, *mut) if mut else t.fake
        cfg = tvd.FORGES[t.forge]
        out = io.StringIO()

        def run():
            code = vd.main(["--pr", cfg["pr"], *cfg["args"], *cfg.get("authors", []), *extra], env={cfg["env"]: str(t.token_file)},
                           stdout=out, stderr=io.StringIO(), opener=opener, sleep=lambda s: None)
            return code, json.loads(out.getvalue())
        return outcome(run), (opener.hits if mut else None)
    finally:
        t.tearDown()


L = tvd.LATER
# --ci-repaired-by: the later merge commit, its ancestry, its pull request and its CI
REPAIR_READS = {
    # (of the later commit only html_url is read: its sha and tree are not listed)
    "later commit": (rf"/git/commits/{L}$", [[], ["html_url"]]),
    "ancestry": (rf"/compare/({M}\.\.\.{L}|{L}\.\.\.{M})", [[], ["status"], ["total_commits"], ["commits"]]),
    "later pull": (rf"/commits/{L}/pulls?([?]|$)", [[], ["*"], ["*", "number"], ["*", "state"], ["*", "merged"],
                                              ["*", "merged_at"], ["*", "merge_commit_sha"], ["*", "base"],
                                              ["*", "base", "ref"], ["*", "html_url"], ["number"], ["state"],
                                              ["merged"], ["merged_at"], ["merge_commit_sha"], ["base"],
                                              ["base", "ref"], ["html_url"]]),
    "later check runs": (rf"/commits/{L}/check-runs", [[], ["check_runs"], ["check_runs", "*"],
                                                       ["check_runs", "*", "status"], ["check_runs", "*", "conclusion"],
                                                       ["check_runs", "*", "name"], ["check_runs", "*", "html_url"]]),
    "later statuses": (rf"/commits/{L}/status", [[], ["statuses"], ["statuses", "*"], ["statuses", "*", "status"],
                                                 ["statuses", "*", "context"], ["statuses", "*", "target_url"]]),
}

# the merge commit's runs one at a time: a mutation of one run alone, its siblings as served
ONE_RUN_READS = {
    "one check run": (rf"/commits/{M}/check-runs", [["check_runs", i, *f] for i in ("0", "1")
                                                     for f in ([], ["status"], ["conclusion"], ["name"])]),
    "one status": (rf"/commits/{M}/status", [["statuses", i, *f] for i in ("0", "1")
                                             for f in ([], ["status"], ["context"])]),
}

GL_READS = {
    "merge request": (r"/merge_requests/\d+$", [[], ["state"], ["sha"], ["merge_commit_sha"], ["squash_commit_sha"],
                                                 ["diff_refs"], ["diff_refs", "base_sha"], ["merge_user"],
                                                 ["merge_user", "id"], ["merge_user", "username"], ["merged_at"],
                                                 ["web_url"], ["target_branch"]]),
    "user": (r"/users/\d+$", [[], ["bot"]]),
    "notes": (r"/notes\?", [[], ["*"], ["*", "body"], ["*", "created_at"], ["*", "updated_at"], ["*", "id"],
                            ["*", "author"], ["*", "author", "username"], ["*", "system"]]),
    "commit": (r"/repository/commits/[0-9a-f]+$", [[], ["id"], ["web_url"], ["parent_ids"], ["parent_ids", "*"],
                                                   ["message"]]),
    "compare": (r"/repository/compare\?", [[], ["diffs"], ["diffs", "*"], ["diffs", "*", "diff"], ["diffs", "*", "new_path"],
                                           ["diffs", "*", "old_path"], ["diffs", "*", "new_file"],
                                           ["diffs", "*", "renamed_file"], ["diffs", "*", "deleted_file"],
                                           ["diffs", "*", "a_mode"], ["diffs", "*", "b_mode"],
                                           ["diffs", "*", "too_large"], ["diffs", "*", "collapsed"], ["compare_timeout"]]),
    "pipelines": (r"/pipelines\?", [[], ["*"], ["*", "status"], ["*", "id"], ["*", "web_url"]]),
    "versions": (r"/versions", [[], ["*", "head_commit_sha"]]),
}
# merge_user deleted: merged_by names the merging account
GL_MERGED_BY_READS = {**GL_READS, "merge request": (GL_READS["merge request"][0], GL_READS["merge request"][1] + [
    ["merged_by"], ["merged_by", "id"], ["merged_by", "username"]])}
# a review naming an earlier head by an abbreviated SHA: the versions and the commits decide
# (a version's id is not listed: no code reads it, only its head_commit_sha)
GL_ABBREV_READS = {**GL_READS, "versions": (r"/versions", [[], ["*"], ["*", "head_commit_sha"]]),
                   "mr commits": (r"/merge_requests/\d+/commits", [[], ["*"], ["*", "id"]])}
GL_REPAIR_READS = {
    # (a pipeline's sha is not listed: the forge filters the pipelines by ?sha=, and no code reads it)
    "pipelines": (r"/pipelines\?", [[], ["*"], ["*", "status"], ["*", "id"], ["*", "web_url"]]),
    "later merge requests": (rf"/repository/commits/{L}/merge_requests", [[], ["*"], ["*", "iid"], ["*", "state"],
                                                                         ["*", "merge_commit_sha"], ["*", "squash_commit_sha"],
                                                                         ["*", "sha"], ["*", "target_branch"], ["*", "web_url"]]),
    "later commit": (rf"/repository/commits/{L}$", [[], ["id"], ["web_url"], ["parent_ids"]]),
    # the merge commit's pipeline and the later one, each mutated alone
    "merge pipeline": (rf"/pipelines\?sha=(?!{L})", [[], ["*"], ["*", "status"], ["*", "id"], ["*", "web_url"]]),
    "later pipeline": (rf"/pipelines\?sha={L}", [[], ["*"], ["*", "status"], ["*", "id"], ["*", "web_url"]]),
    "merge base": (r"/repository/merge_base", [[], ["id"]]),
}


def renamed(t):
    """The merge commit request after its base moved, whose reviewed and merged change are the same
    pure rename: the content check rebuilds both diffs from an empty diff text, and a null one must
    not read as that (B3)."""
    t.base_moved()
    for body in [x["body"] for p, x in t.fake.answers.items() if "unidiff=true" in p]:
        body["diffs"] = [dict(body["diffs"][1], renamed_file=True, new_path="moved.py", diff="", too_large=False)]


def gl_run(name, mut, bot=()):
    t = tvd.GitLab("test_each_merge_strategy_is_confirmed")
    t.setUp()
    try:
        if name == "rename":
            renamed(t)
        elif name == "merged_by":
            # an older GitLab: no merge_user, the deprecated merged_by names the account
            t.load("fast_forward")
            del t.mr["merge_user"]
        elif name == "abbreviated":
            # the review names an earlier head by 8 digits; the versions hold it and the head
            head, earlier = t.fast_forward_of_an_earlier_review()
            note = t.fake.body("/merge_requests/3/notes")[0]
            note["body"] = note["body"].replace(earlier, earlier[:8])
            versions = [{"id": 1, "head_commit_sha": earlier}, {"id": 2, "head_commit_sha": head}]
            answer = lambda body: (lambda req: tvd.Response(200, json.dumps(body).encode()))
            t.fake.overrides["/merge_requests/3/versions"] = answer(versions)
            # one commit that does not share the abbreviation, so a mutation of the ids reaches the check
            t.fake.overrides["/merge_requests/3/commits"] = answer([{"id": "1" * 40}])
        elif name == "repair":
            r = tvd.GitLabRepair("test_a_later_green_merge_commit_repairs_the_pipeline")
            r.case = t
            r.mr = t.load("merge_commit")
            r.merged = r.mr["merge_commit_sha"]
            r.pipeline = t.fake.body(f"/pipelines?sha={r.merged}")[0]
            r.serve()
        elif name in ("repair pending", "repair running"):
            # the merge commit's pipeline not finished, the later one green: pending, and no repair
            r = tvd.GitLabRepair("test_a_later_green_merge_commit_repairs_the_pipeline")
            r.case = t
            r.mr = t.load("merge_commit")
            r.merged = r.mr["merge_commit_sha"]
            r.pipeline = t.fake.body(f"/pipelines?sha={r.merged}")[0]
            r.serve()
            state = name.split()[1]
            body = json.dumps([{**r.pipeline, "status": state}]).encode()
            t.fake.overrides[f"/pipelines?sha={r.merged}"] = lambda req: tvd.Response(200, body)
        elif name == "merge_commit_any_ci":
            # the merge commit request, with a green target-branch pipeline for every commit: a
            # merged commit read from the wrong field then reaches a verdict
            t.load("merge_commit")
            green = json.dumps(t.fake.body("/pipelines")).encode()
            t.fake.overrides = {"/pipelines": lambda req: tvd.Response(200, green)}
        else:
            t.load(name)
        opener = Mutator(t.fake, *mut) if mut else t.fake
        out = io.StringIO()
        extra = [] if name in ("fast_forward", "merged_by", "abbreviated") else ["--allow-bot-merge"]
        if name.startswith("repair"):
            extra += ["--ci-repaired-by", tvd.LATER]
        extra += list(bot)

        def run():
            code = vd.main(["--pr", f"https://gitlab.example.org/acme/widgets/-/merge_requests/{t.mr['iid']}",
                            "--required-reviews", "1", "--review-author", f"external={t.REVIEWER[t.name]}", *extra],
                           env={"GITLAB_TOKEN_FILE": str(t.token_file)}, stdout=out, opener=opener, sleep=lambda s: None)
            return code, json.loads(out.getvalue())
        return outcome(run), (opener.hits if mut else None)
    finally:
        t.tearDown()


GATE_READS = {
    "pull": (r"/pulls/42$", [[], ["state"], ["merged"], ["draft"], ["head"], ["head", "sha"], ["base"], ["base", "ref"],
                             ["title"], ["html_url"]]),
    "merge request": (r"/merge_requests/42$", [[], ["state"], ["draft"], ["sha"], ["target_branch"], ["title"],
                                               ["web_url"], ["head_pipeline"], ["head_pipeline", "sha"],
                                               ["head_pipeline", "status"], ["head_pipeline", "web_url"]]),
    "comments": (r"/issues/42/comments|/notes\?", [[], ["*"], ["*", "body"], ["*", "created_at"], ["*", "html_url"],
                                                    ["*", "user"], ["*", "user", "login"], ["*", "author"],
                                                    ["*", "author", "username"], ["*", "author_association"],
                                                    ["*", "system"], ["*", "id"]]),
    "formal reviews": (r"/pulls/42/reviews", [[], ["*"], ["*", "body"], ["*", "submitted_at"]]),
    "base branch": (r"/branches/main$", [[], ["commit"], ["commit", "sha"], ["commit", "id"]]),
    "check runs": (r"/check-runs", [[], ["check_runs"], ["check_runs", "*"], ["check_runs", "*", "status"],
                                    ["check_runs", "*", "conclusion"], ["check_runs", "*", "name"],
                                    ["check_runs", "*", "html_url"]]),
    "statuses": (r"/commits/[0-9a-f]+/status([?]|$)", [[], ["statuses"], ["statuses", "*"], ["statuses", "*", "state"],
                                                    ["statuses", "*", "status"], ["statuses", "*", "context"],
                                                    ["statuses", "*", "target_url"]]),
    "versions": (r"/versions([?]|$)", [[], ["*", "head_commit_sha"]]),
    "mr commits": (r"/merge_requests/42/commits([?]|$)", [[], ["*", "id"]]),
}
GATE_WIP_READS = {**GATE_READS, "merge request": (GATE_READS["merge request"][0],
                                                 GATE_READS["merge request"][1] + [["work_in_progress"]])}
GATE_SCENARIOS = {"ready": lambda t: None, "older head": None, "no draft field": None}


def gate_run(cls, scenario, mut):
    t = cls("test_ready_head")
    t.setUp()
    try:
        if scenario == "older head":
            # the external review READY only at OLD, and OLD's change is the head's: carried over
            t.comments[2]["body"] = tfg.review("example-bot", tfg.OLD)
            t.comments[0]["body"] = tfg.review("example-bot", tfg.OLD, "RETURN_TO_IMPLEMENTATION").replace(
                tfg.OLD, "0" * 40)
            t.set_diff(tfg.OLD, tfg.HEAD_DIFF)
            t.publish_comments()
        elif scenario == "no draft field":
            # a Gitea that sends no draft field: the title decides whether the head is a draft; on
            # GitLab, an older server: work_in_progress decides
            del t.pr["draft"]
            t.publish_pr()
        opener = Mutator(t.fake, *mut) if mut else t.fake
        out = io.StringIO()
        env = {t.ENV[t.forge]: str(t.token_file)}

        def run():
            code = fg.main(["gates", "--pr", t.PR[t.forge], *t.ARGS[t.forge]], env=env, stdout=out,
                           stderr=io.StringIO(), opener=opener, sleep=t.clock.sleep, clock=t.clock, run=t.gh)
            return code, json.loads(out.getvalue())
        return outcome(run), (opener.hits if mut else None)
    finally:
        t.tearDown()


# The mutations that may still end in exit 0, each with its reason. Every other mutation of a field
# this sweep reads must not: a decision field the forge sent in another shape than it documents
# leaves its check pending or failed. An entry that no longer ends in exit 0 fails the sweep too, so
# the list stays the list of what is left. Kinds: a = absent, n = null, w = wrong, and the values of
# another type a reader could take for a number, false or empty: f = false, t = true, z = 0, s = "",
# l = [], d = {}; u = a text with an unpaired surrogate; v = the right type but a value the forge does not
# document (a text that is not a time, a state word no forge has); o = a time without its offset; and
# b = a time with text after its offset.
ALL, AN, A, N = "anwftzsld", "an", "a", "n"
DISPLAY = "only shown in the report, never part of a decision"
NOT_COUNTED = "formal reviews are listed as ignored and never counted"
EMPTY_LIST = "an empty list is a valid answer; the CI is then read from the other listing of the same head, which is green"
TITLE_DISPLAY = "the forge sends its draft flag, so the title is only shown"
NO_PARENT = ("optional: absent, null or an empty list is a commit without a parent, which the content check fails "
             "(the skill's documented rule, pinned by test_no_identity_for_binary_or_parentless_merges); with equal trees "
             "the parent is not needed")
NO_MESSAGE = ("optional text: absent or null reads as no message, since recorded fixtures of real answers lack it; "
              "only the rebase walk reads it")
NULLABLE_SHA = ("nullable in GitLab's documentation, the key always sent: null is no such commit (a fast-forward "
                "has neither), and an absent key is malformed")
NO_BASE = ("nullable, the key always sent: without a recorded base a fast-forward is compared only when the reviewed head is the merged "
           "head, as the skill documents")
TOKEN_BOT = ("may be absent: GitLab gives the bot flag only to a token that may read it; without it the account type is "
             "unknown, which only --allow-bot-merge (this run) accepts")
TIMEOUT = "GitLab sends compare_timeout only on some versions: absent reads as no timeout, and null or another type is refused"
OPTIONAL_FLAG = ("sent only by some versions: absent reads as not set, and the diff text is still read; the diff "
                 "here is not empty, so the empty-diff rule is not in play")
LATER_PULL_GITEA = ("Gitea's pull request of a commit is merged by its merged flag, whose mutations do not pass; "
                    "this field is not read")
GITEA_DESCENT = "Gitea's descent is decided by total_commits, whose mutations do not pass; the commits list is not read"
FORMAL_TIME = ("formal reviews are never counted; their submitted_at is read only to order the review selection, "
               "where a formal review goes to the ignored list wherever it falls "
               "(test_a_formal_reviews_time_decides_nothing)")
MERGED_STATE = ("a merged pull request is decided by its merged flag; for one not merged, an undocumented state word "
                "reads as failed, never open (the vd-github-open and vd-gitea-open runs, where it ends in exit 3)")
LATER_PULL_GITHUB_TIME = ("GitHub's pull request of a commit is merged only by merged_at read as a time with its offset, "
                          "whose mutations do not pass; this field is not read")
ANCESTRY = "ancestry is decided by merge_base, never by the later commit's parents"
MERGED_BY = "GitLab's merged_by, which it sends beside merge_user, names the same account (one of the two must be sent)"
ALLOWED = {
    ("vd-github", "comments", "*.html_url"): ("anwftzldu", DISPLAY),
    ("vd-github", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("vd-github", "formal reviews", "*"): (A, NOT_COUNTED),
    ("vd-github", "formal reviews", "*.body"): ("anfzldu", NOT_COUNTED),
    ("vd-github", "formal reviews", "*.submitted_at"): ("anwftzlduvobh", FORMAL_TIME),
    ("vd-github", "formal reviews", "*.html_url"): ("anwftzldu", NOT_COUNTED),
    ("vd-github", "formal reviews", "*.user"): ("anfzsl", NOT_COUNTED),
    ("vd-github", "formal reviews", "*.author_association"): ("anwftzldu", NOT_COUNTED),
    ("vd-github", "merge commit", "html_url"): ("anwftzldu", DISPLAY),
    ("vd-github", "merge commit", "parents"): (AN, NO_PARENT),
    ("vd-github", "merge commit", "parents.*"): (A, NO_PARENT),
    ("vd-github", "check runs", "check_runs.*.name"): ("anwftzldu", DISPLAY),
    ("vd-github", "check runs", "check_runs.*.html_url"): ("anwftzldu", DISPLAY),
    ("vd-gitea", "comments", "*.html_url"): ("anwftzldu", DISPLAY),
    ("vd-gitea", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("vd-gitea", "merge commit", "html_url"): ("anwftzldu", DISPLAY),
    ("vd-gitea", "merge commit", "parents"): (AN, NO_PARENT),
    ("vd-gitea", "merge commit", "parents.*"): (A, NO_PARENT),
    ("vd-gitea", "merge commit", "commit.message"): (AN, NO_MESSAGE),
    ("vd-gitea", "statuses", "statuses.*.context"): ("anwftzldu", DISPLAY),
    ("vd-gitea", "statuses", "statuses.*.target_url"): ("anwftzldu", DISPLAY),
    ("vd-gitlab", "merge request", "squash_commit_sha"): (N, NULLABLE_SHA),
    ("vd-gitlab", "merge request", "diff_refs"): (N, NO_BASE),
    ("vd-gitlab", "merge request", "diff_refs.base_sha"): (N, NO_BASE),
    ("vd-gitlab", "merge request", "merge_user"): (AN, MERGED_BY),
    ("vd-gitlab", "user", "(whole answer)"): (A, TOKEN_BOT),
    ("vd-gitlab", "user", "bot"): (A, TOKEN_BOT),
    ("vd-gitlab", "notes", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab", "commit", "parent_ids"): (AN, NO_PARENT),
    ("vd-gitlab", "commit", "parent_ids.*"): (A, NO_PARENT),
    ("vd-gitlab", "commit", "message"): (AN, NO_MESSAGE),
    ("vd-gitlab", "compare", "compare_timeout"): (A, TIMEOUT),
    ("vd-gitlab", "pipelines", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab", "pipelines", "*.web_url"): ("anwftzldu", DISPLAY),
    ("vd-gitlab-rename", "compare", "diffs.*"): (A, "no diffs is a valid answer: a straight compare without them is equal trees, and the reviewed and merged changes are then both empty"),
    ("vd-gitlab-rename", "compare", "compare_timeout"): (A, TIMEOUT),
    ("vd-gitlab-any-ci", "merge request", "merge_commit_sha"): (N, NULLABLE_SHA + "; null is the documented fast-forward"),
    ("vd-gitlab-any-ci", "merge request", "squash_commit_sha"): (N, NULLABLE_SHA),
    ("vd-gitlab-any-ci", "merge request", "diff_refs"): (N, NO_BASE),
    ("vd-gitlab-any-ci", "merge request", "diff_refs.base_sha"): (N, NO_BASE),
    ("vd-gitlab-any-ci", "merge request", "merge_user"): (AN, MERGED_BY),
    ("vd-gitlab-person", "merge request", "merge_commit_sha"): (N, NULLABLE_SHA),
    ("vd-gitlab-person", "merge request", "squash_commit_sha"): (N, NULLABLE_SHA),
    ("vd-gitlab-person", "merge request", "diff_refs"): (N, NO_BASE),
    ("vd-gitlab-person", "merge request", "diff_refs.base_sha"): (N, NO_BASE),
    ("vd-gitlab-person", "merge request", "merge_user"): (AN, MERGED_BY),
    ("vd-gitlab-person", "notes", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-person", "commit", "parent_ids"): (AN, NO_PARENT),
    ("vd-gitlab-person", "commit", "parent_ids.*"): (A, NO_PARENT),
    ("vd-gitlab-person", "commit", "message"): (AN, NO_MESSAGE),
    ("vd-gitlab-person", "pipelines", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-person", "pipelines", "*.web_url"): ("anwftzldu", DISPLAY),
    ("gates-github", "pull", "title"): ("anwftzldu", TITLE_DISPLAY),
    ("gates-github", "pull", "html_url"): ("anwftzldu", DISPLAY),
    ("gates-github", "comments", "*.id"): ("anwftsld", DISPLAY),
    ("gates-github", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("gates-github", "check runs", "check_runs.*"): (A, EMPTY_LIST),
    ("gates-github", "check runs", "check_runs.*.name"): ("anwftzldu", DISPLAY),
    ("gates-github", "check runs", "check_runs.*.html_url"): ("anwftzldu", DISPLAY),
    ("gates-github", "statuses", "statuses.*"): (A, EMPTY_LIST),
    ("gates-github", "statuses", "statuses.*.context"): ("anwftzldu", DISPLAY),
    ("gates-github", "statuses", "statuses.*.target_url"): ("anwftzldu", DISPLAY),
    ("gates-gitea", "pull", "draft"): (A, "a Gitea without the field is read from the title (a WIP: or Draft: prefix), as the skill documents"),
    ("gates-gitea", "pull", "title"): ("anwftzldu", TITLE_DISPLAY),
    ("gates-gitea", "pull", "html_url"): ("anwftzldu", DISPLAY),
    ("gates-gitea", "comments", "*.id"): ("anwftsld", DISPLAY),
    ("gates-gitea", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("gates-gitea", "statuses", "statuses.*.context"): ("anwftzldu", DISPLAY),
    ("gates-gitea", "statuses", "statuses.*.target_url"): ("anwftzldu", DISPLAY),
    ("gates-gitea-no-draft", "pull", "html_url"): ("anwftzldu", DISPLAY),
    ("gates-gitea-no-draft", "comments", "*.id"): ("anwftsld", DISPLAY),
    ("gates-gitea-no-draft", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("gates-gitea-no-draft", "statuses", "statuses.*.context"): ("anwftzldu", DISPLAY),
    ("gates-gitea-no-draft", "statuses", "statuses.*.target_url"): ("anwftzldu", DISPLAY),
    ("gates-gitlab", "merge request", "draft"): (AN, "GitLab sends the deprecated work_in_progress beside it, a boolean with the same value, and an older server sends draft null"),
    ("gates-gitlab", "merge request", "title"): ("anwftzldu", TITLE_DISPLAY),
    ("gates-gitlab", "merge request", "web_url"): ("anwftzld", DISPLAY),
    ("gates-gitlab", "merge request", "head_pipeline.web_url"): ("anwftzldu", DISPLAY),
    ("gates-gitlab", "comments", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-abbreviated", "compare", "compare_timeout"): (A, TIMEOUT),
    ("vd-gitlab-abbreviated", "compare", "diffs.*.collapsed"): (A, OPTIONAL_FLAG),
    ("vd-gitlab-abbreviated", "compare", "diffs.*.too_large"): (A, OPTIONAL_FLAG),
    ("vd-gitlab-repair", "later commit", "parent_ids"): (AN, ANCESTRY),
    ("vd-gitlab-repair", "later merge requests", "*.squash_commit_sha"): (N, NULLABLE_SHA),
    ("gates-gitea-older", "comments", "*.id"): ("anwftsld", DISPLAY),
    ("gates-gitea-older", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("gates-gitea-older", "pull", "draft"): (A, "a Gitea without the field is read from the title (a WIP: or Draft: prefix), as the skill documents"),
    ("gates-gitea-older", "pull", "html_url"): ("anwftzldu", DISPLAY),
    ("gates-gitea-older", "pull", "title"): ("anwftzldu", TITLE_DISPLAY),
    ("gates-gitea-older", "statuses", "statuses.*.context"): ("anwftzldu", DISPLAY),
    ("gates-gitea-older", "statuses", "statuses.*.target_url"): ("anwftzldu", DISPLAY),
    ("gates-github-older", "check runs", "check_runs.*"): (A, EMPTY_LIST),
    ("gates-github-older", "check runs", "check_runs.*.html_url"): ("anwftzldu", DISPLAY),
    ("gates-github-older", "check runs", "check_runs.*.name"): ("anwftzldu", DISPLAY),
    ("gates-github-older", "comments", "*.id"): ("anwftsld", DISPLAY),
    ("gates-github-older", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("gates-github-older", "pull", "html_url"): ("anwftzldu", DISPLAY),
    ("gates-github-older", "pull", "title"): ("anwftzldu", TITLE_DISPLAY),
    ("gates-github-older", "statuses", "statuses.*"): (A, EMPTY_LIST),
    ("gates-github-older", "statuses", "statuses.*.context"): ("anwftzldu", DISPLAY),
    ("gates-github-older", "statuses", "statuses.*.target_url"): ("anwftzldu", DISPLAY),
    ("gates-gitlab-older", "comments", "*.id"): ("anwftsld", DISPLAY),
    ("gates-gitlab-older", "merge request", "draft"): (AN, "GitLab sends the deprecated work_in_progress beside it, a boolean with the same value, and an older server sends draft null"),
    ("gates-gitlab-older", "merge request", "head_pipeline.web_url"): ("anwftzldu", DISPLAY),
    ("gates-gitlab-older", "merge request", "title"): ("anwftzldu", TITLE_DISPLAY),
    ("gates-gitlab-older", "merge request", "web_url"): ("anwftzld", DISPLAY),
    ("gates-gitlab-wip", "comments", "*.id"): ("anwftsld", DISPLAY),
    ("gates-gitlab-wip", "merge request", "head_pipeline.web_url"): ("anwftzldu", DISPLAY),
    ("gates-gitlab-wip", "merge request", "title"): ("anwftzldu", TITLE_DISPLAY),
    ("gates-gitlab-wip", "merge request", "web_url"): ("anwftzld", DISPLAY),
    ("vd-gitea-older-head", "comments", "*.html_url"): ("anwftzldu", DISPLAY),
    ("vd-gitea-older-head", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("vd-gitea-older-head", "merge commit", "commit.message"): (AN, NO_MESSAGE),
    ("vd-gitea-older-head", "merge commit", "html_url"): ("anwftzldu", DISPLAY),
    ("vd-gitea-older-head", "statuses", "statuses.*.context"): ("anwftzldu", DISPLAY),
    ("vd-gitea-older-head", "statuses", "statuses.*.target_url"): ("anwftzldu", DISPLAY),
    ("vd-gitea-rebase", "comments", "*.html_url"): ("anwftzldu", DISPLAY),
    ("vd-gitea-rebase", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("vd-gitea-rebase", "merge commit", "html_url"): ("anwftzldu", DISPLAY),
    ("vd-gitea-rebase", "statuses", "statuses.*.context"): ("anwftzldu", DISPLAY),
    ("vd-gitea-rebase", "statuses", "statuses.*.target_url"): ("anwftzldu", DISPLAY),
    ("vd-gitea-repair", "comments", "*.html_url"): ("anwftzldu", DISPLAY),
    ("vd-gitea-repair", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("vd-gitea-repair", "merge commit", "commit.message"): (AN, NO_MESSAGE),
    ("vd-gitea-repair", "merge commit", "html_url"): ("anwftzldu", DISPLAY),
    ("vd-gitea-repair", "merge commit", "parents"): (AN, NO_PARENT),
    ("vd-gitea-repair", "merge commit", "parents.*"): (A, NO_PARENT),
    ("vd-gitea-repair", "statuses", "statuses.*.target_url"): ("anwftzldu", DISPLAY),
    ("vd-github-older-head", "check runs", "check_runs.*.html_url"): ("anwftzldu", DISPLAY),
    ("vd-github-older-head", "check runs", "check_runs.*.name"): ("anwftzldu", DISPLAY),
    ("vd-github-older-head", "comments", "*.html_url"): ("anwftzldu", DISPLAY),
    ("vd-github-older-head", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("vd-github-older-head", "formal reviews", "*"): (A, NOT_COUNTED),
    ("vd-github-older-head", "formal reviews", "*.author_association"): ("anwftzldu", NOT_COUNTED),
    ("vd-github-older-head", "formal reviews", "*.body"): ("anfzldu", NOT_COUNTED),
    ("vd-github-older-head", "formal reviews", "*.html_url"): ("anwftzldu", NOT_COUNTED),
    ("vd-github-older-head", "formal reviews", "*.submitted_at"): ("anwftzlduvobh", FORMAL_TIME),
    ("vd-github-older-head", "formal reviews", "*.user"): ("anfzsl", NOT_COUNTED),
    ("vd-github-older-head", "merge commit", "html_url"): ("anwftzldu", DISPLAY),
    ("vd-github-rebase", "check runs", "check_runs.*.html_url"): ("anwftzldu", DISPLAY),
    ("vd-github-rebase", "check runs", "check_runs.*.name"): ("anwftzldu", DISPLAY),
    ("vd-github-rebase", "comments", "*.html_url"): ("anwftzldu", DISPLAY),
    ("vd-github-rebase", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("vd-github-rebase", "formal reviews", "*"): (A, NOT_COUNTED),
    ("vd-github-rebase", "formal reviews", "*.author_association"): ("anwftzldu", NOT_COUNTED),
    ("vd-github-rebase", "formal reviews", "*.body"): ("anfzldu", NOT_COUNTED),
    ("vd-github-rebase", "formal reviews", "*.html_url"): ("anwftzldu", NOT_COUNTED),
    ("vd-github-rebase", "formal reviews", "*.submitted_at"): ("anwftzlduvobh", FORMAL_TIME),
    ("vd-github-rebase", "formal reviews", "*.user"): ("anfzsl", NOT_COUNTED),
    ("vd-github-rebase", "merge commit", "html_url"): ("anwftzldu", DISPLAY),
    ("vd-github-repair", "check runs", "check_runs.*.html_url"): ("anwftzldu", DISPLAY),
    ("vd-github-repair", "comments", "*.html_url"): ("anwftzldu", DISPLAY),
    ("vd-github-repair", "formal reviews", "(whole answer)"): (A, NOT_COUNTED),
    ("vd-github-repair", "formal reviews", "*"): (A, NOT_COUNTED),
    ("vd-github-repair", "formal reviews", "*.author_association"): ("anwftzldu", NOT_COUNTED),
    ("vd-github-repair", "formal reviews", "*.body"): ("anfzldu", NOT_COUNTED),
    ("vd-github-repair", "formal reviews", "*.html_url"): ("anwftzldu", NOT_COUNTED),
    ("vd-github-repair", "formal reviews", "*.submitted_at"): ("anwftzlduvobh", FORMAL_TIME),
    ("vd-github-repair", "formal reviews", "*.user"): ("anfzsl", NOT_COUNTED),
    ("vd-github-repair", "merge commit", "html_url"): ("anwftzldu", DISPLAY),
    ("vd-github-repair", "merge commit", "parents"): (AN, NO_PARENT),
    ("vd-github-repair", "merge commit", "parents.*"): (A, NO_PARENT),
    ("vd-gitlab-abbreviated", "commit", "message"): (AN, NO_MESSAGE),
    ("vd-gitlab-abbreviated", "commit", "parent_ids"): (AN, NO_PARENT),
    ("vd-gitlab-abbreviated", "commit", "parent_ids.*"): (A, NO_PARENT),
    ("vd-gitlab-abbreviated", "merge request", "merge_commit_sha"): (N, NULLABLE_SHA),
    ("vd-gitlab-abbreviated", "merge request", "merge_user"): (AN, MERGED_BY),
    ("vd-gitlab-abbreviated", "merge request", "squash_commit_sha"): (N, NULLABLE_SHA),
    ("vd-gitlab-abbreviated", "notes", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-abbreviated", "pipelines", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-abbreviated", "pipelines", "*.web_url"): ("anwftzldu", DISPLAY),
    ("vd-gitlab-merged-by", "commit", "message"): (AN, NO_MESSAGE),
    ("vd-gitlab-merged-by", "commit", "parent_ids"): (AN, NO_PARENT),
    ("vd-gitlab-merged-by", "commit", "parent_ids.*"): (A, NO_PARENT),
    ("vd-gitlab-merged-by", "merge request", "diff_refs"): (N, NO_BASE),
    ("vd-gitlab-merged-by", "merge request", "diff_refs.base_sha"): (N, NO_BASE),
    ("vd-gitlab-merged-by", "merge request", "merge_commit_sha"): (N, NULLABLE_SHA),
    ("vd-gitlab-merged-by", "merge request", "squash_commit_sha"): (N, NULLABLE_SHA),
    ("vd-gitlab-merged-by", "notes", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-merged-by", "pipelines", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-merged-by", "pipelines", "*.web_url"): ("anwftzldu", DISPLAY),
    ("vd-gitlab-repair", "commit", "message"): (AN, NO_MESSAGE),
    ("vd-gitlab-repair", "commit", "parent_ids"): (AN, NO_PARENT),
    ("vd-gitlab-repair", "commit", "parent_ids.*"): (A, NO_PARENT),
    ("vd-gitlab-repair", "compare", "compare_timeout"): (A, TIMEOUT),
    ("vd-gitlab-repair", "merge request", "diff_refs"): (N, NO_BASE),
    ("vd-gitlab-repair", "merge request", "diff_refs.base_sha"): (N, NO_BASE),
    ("vd-gitlab-repair", "merge request", "merge_user"): (AN, MERGED_BY),
    ("vd-gitlab-repair", "merge request", "squash_commit_sha"): (N, NULLABLE_SHA),
    ("vd-gitlab-repair", "notes", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-repair", "pipelines", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-repair", "user", "(whole answer)"): (A, TOKEN_BOT),
    ("vd-gitlab-repair", "user", "bot"): (A, TOKEN_BOT),
    ("vd-gitlab-squash", "commit", "message"): (AN, NO_MESSAGE),
    ("vd-gitlab-squash", "commit", "parent_ids"): (AN, NO_PARENT),
    ("vd-gitlab-squash", "commit", "parent_ids.*"): (A, NO_PARENT),
    ("vd-gitlab-squash", "compare", "compare_timeout"): (A, TIMEOUT),
    ("vd-gitlab-squash", "merge request", "diff_refs"): (N, NO_BASE),
    ("vd-gitlab-squash", "merge request", "diff_refs.base_sha"): (N, NO_BASE),
    ("vd-gitlab-squash", "merge request", "merge_user"): (AN, MERGED_BY),
    ("vd-gitlab-squash", "merge request", "squash_commit_sha"): (N, NULLABLE_SHA),
    ("vd-gitlab-squash", "notes", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-squash", "pipelines", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-squash", "pipelines", "*.web_url"): ("anwftzldu", DISPLAY),
    ("vd-gitlab-squash", "user", "(whole answer)"): (A, TOKEN_BOT),
    ("vd-gitlab-squash", "user", "bot"): (A, TOKEN_BOT),
    ("vd-gitlab-abbreviated", "mr commits", "(whole answer)"): (A, "an empty commits list the forge sent is a valid answer: no commit shares the abbreviation"),
    ("vd-gitea-repair", "later pull", "state"): ("anwftzlduv", LATER_PULL_GITEA),
    ("vd-gitea-repair", "later pull", "merged_at"): ("anwftzlduvobh", LATER_PULL_GITEA),
    ("vd-gitea-repair", "ancestry", "commits"): ("anwftzsd", GITEA_DESCENT),
    ("vd-gitea", "pull", "state"): ("v", MERGED_STATE),
    ("vd-gitea-older-head", "pull", "state"): ("v", MERGED_STATE),
    ("vd-gitea-rebase", "pull", "state"): ("v", MERGED_STATE),
    ("vd-gitea-repair", "pull", "state"): ("v", MERGED_STATE),
    ("vd-github", "pull", "state"): ("v", MERGED_STATE),
    ("vd-github-older-head", "pull", "state"): ("v", MERGED_STATE),
    ("vd-github-rebase", "pull", "state"): ("v", MERGED_STATE),
    ("vd-github-repair", "pull", "state"): ("v", MERGED_STATE),
    ("vd-github-repair", "later pull", "*.merged"): ("anwzsld", LATER_PULL_GITHUB_TIME),
    ("vd-github-repair", "later pull", "*.state"): ("anwftzlduv", LATER_PULL_GITHUB_TIME),
    ("vd-gitlab-abbreviated", "mr commits", "*"): ("a", "every commit deleted is the empty commits list, a valid answer: no commit shares the abbreviation"),
    ("vd-gitlab-repair", "later pipeline", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-repair", "merge pipeline", "*.id"): ("anwftsld", DISPLAY),
    ("vd-gitlab-repair", "merge pipeline", "*.web_url"): ("anwftzldu", DISPLAY),
}


def sweep(test, name, run, reads):
    """Run each mutation of READS through RUN: every outcome is a document, none a traceback, and none
    ends in exit 0 unless ALLOWED names the field and the kind with its reason."""
    base, _ = run(None)
    test.assertFalse(base.startswith("TRACEBACK"), base)
    hit, passed = 0, set()
    for read, (route, paths) in reads.items():
        for path in paths:
            field = ".".join(path) or "(whole answer)"
            kinds, reason = ALLOWED.get((name, read, field), ("", None))
            for kind in KINDS:
                with test.subTest(run=name, read=read, field=field, kind=kind):
                    res, hits = run((route, path, kind))
                    hit += bool(hits)
                    test.assertNotIn("TRACEBACK", res)
                    test.assertRegex(res, r"^exit [0234] ")
                    if hits and res.startswith("exit 0"):
                        passed.add((read, field, kind[0]))
                        test.assertIn(kind[0], kinds, f"a mutated decision field ended in exit 0: {res}")
    test.assertGreater(hit, 20, "the sweep mutated almost nothing: the routes no longer match the stand-in forge")
    for (run_name, read, field), (kinds, reason) in ALLOWED.items():
        if run_name == name:
            for k in kinds:
                with test.subTest(run=name, read=read, field=field, kind=k, allowed=reason):
                    test.assertIn((read, field, k), passed, "an allowed mutation no longer ends in exit 0: drop it")


BOT = ("--bot-account", "maintainer")


class MalformedAnswers(unittest.TestCase):
    def test_verify_delivery_github(self):
        sweep(self, "vd-github", lambda m: vd_run(tvd.GitHub, "confirmed", m), VD_READS)

    def test_verify_delivery_gitea(self):
        sweep(self, "vd-gitea", lambda m: vd_run(tvd.Gitea, "confirmed", m), VD_READS)

    def test_verify_delivery_gitlab(self):
        sweep(self, "vd-gitlab", lambda m: gl_run("merge_commit", m), GL_READS)

    def test_verify_delivery_gitlab_rename(self):
        # a pure rename's diff is the empty string: null is not one (B3)
        sweep(self, "vd-gitlab-rename", lambda m: gl_run("rename", m), {"compare": GL_READS["compare"]})

    def test_verify_delivery_gitlab_any_ci(self):
        # every commit has green CI: the merged commit must come from the merge commit field
        sweep(self, "vd-gitlab-any-ci", lambda m: gl_run("merge_commit_any_ci", m), {"merge request": GL_READS["merge request"]})

    def test_verify_delivery_gitlab_person_merge(self):
        # without --allow-bot-merge: the merging account's type decides
        sweep(self, "vd-gitlab-person", lambda m: gl_run("fast_forward", m), GL_READS)

    # --bot-account names the merging account: the delivery is not confirmed, and no mutation of a
    # text may make the account another one, so a non-match never passes.
    def test_verify_delivery_not_merged(self):
        # a pull request not merged yet is pending: no mutation may confirm it, and its state word decides
        for name, cls in (("github", tvd.GitHub), ("gitea", tvd.Gitea)):
            with self.subTest(forge=name):
                sweep(self, f"vd-{name}-open", lambda m, cls=cls: vd_run(cls, "open", m), VD_READS)

    def test_verify_delivery_github_bot_account(self):
        sweep(self, "vd-github-bot", lambda m: vd_run(tvd.GitHub, "confirmed", m, BOT), VD_READS)

    def test_verify_delivery_gitea_bot_account(self):
        sweep(self, "vd-gitea-bot", lambda m: vd_run(tvd.Gitea, "confirmed", m, BOT), VD_READS)

    def test_verify_delivery_gitlab_bot_account(self):
        sweep(self, "vd-gitlab-bot", lambda m: gl_run("fast_forward", m, BOT), GL_READS)

    def test_gates_github(self):
        sweep(self, "gates-github", lambda m: gate_run(tfg.GitHubGates, "ready", m), GATE_READS)

    def test_gates_gitea(self):
        sweep(self, "gates-gitea", lambda m: gate_run(tfg.GiteaGates, "ready", m), GATE_READS)

    def test_gates_gitea_without_the_draft_field(self):
        # the title is a decision field here: every kind is served to it
        sweep(self, "gates-gitea-no-draft", lambda m: gate_run(tfg.GiteaGates, "no draft field", m), GATE_READS)

    def test_gates_gitlab(self):
        sweep(self, "gates-gitlab", lambda m: gate_run(tfg.GitLabGates, "ready", m), GATE_READS)

    # The fallbacks: each run reaches a value read only when another is absent.
    def test_gates_gitlab_work_in_progress(self):
        sweep(self, "gates-gitlab-wip", lambda m: gate_run(tfg.GitLabGates, "no draft field", m), GATE_WIP_READS)

    def test_gates_older_head(self):
        for name, cls in (("github", tfg.GitHubGates), ("gitea", tfg.GiteaGates), ("gitlab", tfg.GitLabGates)):
            with self.subTest(forge=name):
                sweep(self, f"gates-{name}-older", lambda m, cls=cls: gate_run(cls, "older head", m), GATE_READS)

    def test_verify_delivery_gitlab_merged_by(self):
        sweep(self, "vd-gitlab-merged-by", lambda m: gl_run("merged_by", m), GL_MERGED_BY_READS)
        sweep(self, "vd-gitlab-merged-by-bot", lambda m: gl_run("merged_by", m, BOT), GL_MERGED_BY_READS)

    def test_verify_delivery_gitlab_squash(self):
        sweep(self, "vd-gitlab-squash", lambda m: gl_run("squash", m), GL_READS)

    def test_verify_delivery_older_head_and_rebase(self):
        for name, cls in (("github", tvd.GitHub), ("gitea", tvd.Gitea)):
            for scenario in ("older head", "rebase"):
                with self.subTest(forge=name, scenario=scenario):
                    sweep(self, f"vd-{name}-{scenario.replace(' ', '-')}",
                          lambda m, cls=cls, scenario=scenario: vd_run(cls, scenario, m), VD_READS)

    def test_verify_delivery_gitlab_abbreviated(self):
        sweep(self, "vd-gitlab-abbreviated", lambda m: gl_run("abbreviated", m), GL_ABBREV_READS)

    def test_verify_delivery_ci_repaired_by(self):
        for name, cls in (("github", tvd.GitHub), ("gitea", tvd.Gitea)):
            with self.subTest(forge=name):
                sweep(self, f"vd-{name}-repair",
                      lambda m, cls=cls: vd_run(cls, "repair", m, ("--ci-repaired-by", tvd.LATER)),
                      {**VD_READS, **REPAIR_READS})
        sweep(self, "vd-gitlab-repair", lambda m: gl_run("repair", m), {**GL_READS, **GL_REPAIR_READS})

    def test_verify_delivery_ci_repaired_by_two_failed_checks(self):
        # two checks failed on the merge commit and the later commit does not make both succeed: refused.
        # A mutation of one of them alone must not open the repair on the other's failure
        for name, cls in (("github", tvd.GitHub), ("gitea", tvd.Gitea)):
            with self.subTest(forge=name):
                sweep(self, f"vd-{name}-repair-two", lambda m, cls=cls: vd_run(cls, "repair two failed", m, ("--ci-repaired-by", tvd.LATER)),
                      {**VD_READS, **REPAIR_READS, **ONE_RUN_READS})

    def test_verify_delivery_ci_repaired_by_from_an_unfinished_run(self):
        # the merge commit's CI has not finished: the delivery is pending, and no mutation of one answer may
        # turn it into a failure that the later green commit then repairs
        runs = [("vd-github-repair-running", lambda m: vd_run(tvd.GitHub, "repair running", m, ("--ci-repaired-by", tvd.LATER))),
                ("vd-github-repair-queued", lambda m: vd_run(tvd.GitHub, "repair queued", m, ("--ci-repaired-by", tvd.LATER))),
                ("vd-gitea-repair-pending", lambda m: vd_run(tvd.Gitea, "repair running", m, ("--ci-repaired-by", tvd.LATER)))]
        for name, run in runs:
            with self.subTest(run=name):
                sweep(self, name, run, {**VD_READS, **REPAIR_READS})
        for state in ("pending", "running"):
            with self.subTest(run=f"vd-gitlab-repair-{state}"):
                sweep(self, f"vd-gitlab-repair-{state}", lambda m, state=state: gl_run(f"repair {state}", m),
                      {**GL_READS, **GL_REPAIR_READS})


if __name__ == "__main__":
    unittest.main()
