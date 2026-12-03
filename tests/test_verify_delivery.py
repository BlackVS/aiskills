"""skills/verify-delivery/verify_delivery.py against recorded API responses
(tests/fixtures/verify_delivery/<forge>/), for GitHub, Gitea and GitLab. No network: a
fake opener serves the fixtures and records every request; no real clock: the
retry sleep is replaced and every timestamp comes from the fixtures.

Run: python3 -m unittest tests/test_verify_delivery.py
"""
import copy, datetime, email.message, io, json, os, pathlib, re, subprocess, sys, tempfile, unittest, urllib.error, urllib.parse
import urllib.request, urllib.response
from unittest import mock

from tests.test_install import ROOT

sys.dont_write_bytecode = True  # no __pycache__ inside skills/: the installers copy the folder as it is
sys.path.insert(0, str(ROOT / "skills" / "verify-delivery"))
import verify_delivery as vd  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "verify_delivery"
HELPER = ROOT / "tests" / "fixtures" / "credential_helper.py"
HEAD = "3f2a9c1e5b7d4a6f8e0c2b4d6f8a0c2e4b6d8f0a"
OLD = "0a1b2c3d4e5f60718293a4b5c6d7e8f901234567"
MERGE = "9b8c7d6e5f4a3b2c1d0e9f8a7b6c5d4e3f2a1b0c"
PARENT = "5e4d3c2b1a0f9e8d7c6b5a4f3e2d1c0b9a8f7e6d"  # the merge commit's first parent: the base it landed on
BASE = "1a3c5e7f9b2d4f6a8c0e2b4d6f8a1c3e5b7d9f0b"  # in a rebase merge, the base under the first rebased commit
C1 = "2d4f6a8c0e1b3d5f7a9c1e3b5d7f9a1c3e5b7d9f"  # the pull request's first commit; HEAD is its second
TOKEN = "fixture-placeholder-not-a-real-token"  # a fake value; the tests check it is never printed
FORGES = {
    "github": {"api": "https://api.github.com", "pr": "https://github.com/acme/widgets/pull/42", "args": [],
               "ci": "check_runs", "env": "GITHUB_TOKEN_FILE"},
    "gitea": {"api": "https://git.example.org/api/v1", "pr": "https://git.example.org/acme/widgets/pulls/42",
              "args": ["--api-base", "https://git.example.org/api/v1"], "ci": "status", "env": "GITEA_TOKEN_FILE",
              # Gitea has no author association: the default reviews need an allowlist there.
              "authors": ["--review-author", "local=author", "--review-author", "external=maintainer"]},
}


def git_env(tmp, helper=True, **extra):
    """An environment in which git reads no system or global configuration, so no real
    credential store is ever asked: only the fake helper answers, when HELPER is true. Its queries
    are logged to TMP/queries."""
    empty = tmp / "gitconfig"
    empty.write_text("")
    env = {k: v for k, v in os.environ.items()
           if not k.endswith("TOKEN_FILE") and not k.upper().startswith(("GIT_", "GCM_", "FAKE_CREDENTIAL_"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(empty), FAKE_CREDENTIAL_LOG=str(tmp / "queries"))
    # An empty credential.helper at command scope resets the list, so a helper the checkout itself
    # configures (repository scope) never runs either; the fake one, when wanted, comes after it.
    helpers = [""] + ([f'!"{pathlib.Path(sys.executable).as_posix()}" "{HELPER.as_posix()}"'] if helper else [])
    env["GIT_CONFIG_COUNT"] = str(len(helpers))
    for i, value in enumerate(helpers):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = "credential.helper", value
    env.update(extra)
    return env


def real_repo(tmp):
    """A clone with real commits for the patch identity git computes: B0 the base, O the change
    reviewed on it, T the base moved on (another file), H the same change on T (a base-only update
    of O), S a different change on T, M a squash merge of H onto T (H's tree, parent T). Returns
    (path, {name: SHA})."""
    repo = tmp / "clone"
    repo.mkdir()
    env = git_env(tmp, helper=False)

    def git(*args):
        r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=repo, env=env,
                           capture_output=True, text=True, check=True)
        return r.stdout.strip()

    def commit(message):
        git("add", "-A")
        git("commit", "-q", "-m", message)
        return git("rev-parse", "HEAD")

    def write(name, text):
        (repo / name).write_bytes(text.encode())

    git("init", "-q", "-b", "main")
    write("app.py", "def name(label):\n    label = label.strip()\n    return label\n")
    write("notes.txt", "one\n")
    shas = {"B0": commit("base")}
    git("checkout", "-q", "-b", "topic")
    write("app.py", "def name(label):\n    label = label.strip()\n    label = label.lower()\n    return label\n")
    shas["O"] = commit("the change")
    git("checkout", "-q", "main")
    write("notes.txt", "one\ntwo\n")
    shas["T"] = commit("the base moves on")
    git("checkout", "-q", "-b", "updated")
    git("cherry-pick", shas["O"])
    shas["H"] = git("rev-parse", "HEAD")
    git("checkout", "-q", "-b", "other", shas["T"])
    write("app.py", "def name(label):\n    label = label.strip()\n    label = label.upper()\n    return label\n")
    shas["S"] = commit("a different change")
    shas["M"] = git("commit-tree", f"{shas['H']}^{{tree}}", "-p", shas["T"], "-m", "the squash merge")
    return repo, shas


def git_queries(tmp):
    """The queries the fake helper read, oldest first."""
    log = tmp / "queries"
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


class Response:
    def __init__(self, status, body, headers=None):
        self.status, self._body = status, body
        self.headers = email.message.Message()
        for k, v in (headers or {}).items():
            self.headers[k] = v

    def read(self, n=-1):
        return self._body if n is None or n < 0 else self._body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeForge:
    """Serves one forge's fixtures by URL path; records each request."""

    def __init__(self, forge):
        self.forge, self.cfg = forge, FORGES[forge]
        self.data = {p.stem: json.loads(p.read_text()) for p in (FIXTURES / forge).glob("*.json")}
        self.diffs = {p.stem: p.read_text() for p in (FIXTURES / forge).glob("*.diff")}
        self.requests, self.overrides = [], {}

    def route(self, path):
        repo = "/repos/acme/widgets"
        return {f"{repo}/pulls/42": "pull", f"{repo}/issues/42/comments": "issue_comments",
                f"{repo}/pulls/42/reviews": "reviews", f"{repo}/git/commits/{HEAD}": "git_commit_head",
                f"{repo}/git/commits/{MERGE}": "git_commit_merge", f"{repo}/commits/{MERGE}/check-runs": "check_runs",
                f"{repo}/commits/{MERGE}/status": "status",
                # the two diffs of the patch identity rule
                f"{repo}/compare/{PARENT}...{HEAD}": "head_change", f"{repo}/compare/{PARENT}...{MERGE}": "merge_change",
                f"{repo}/compare/{PARENT}...{OLD}": "old_change",
                f"{repo}/pulls/42.diff": "head_change", f"{repo}/git/commits/{MERGE}.diff": "merge_change",
                # a rebase merge of the pull request's two commits: PARENT is the first rebased commit
                f"{repo}/pulls/42/commits": "pull_commits", f"{repo}/git/commits/{PARENT}": "git_commit_rebased",
                f"{repo}/compare/{BASE}...{HEAD}": "head_change", f"{repo}/compare/{BASE}...{OLD}": "old_change",
                f"{repo}/compare/{BASE}...{MERGE}": "rebase_change"}.get(path)

    def __call__(self, req, timeout=None):
        self.requests.append({"method": req.get_method(), "url": req.full_url, "headers": dict(req.header_items()),
                              "timeout": timeout})
        url = urllib.parse.urlsplit(req.full_url)
        path = url.path[len(urllib.parse.urlsplit(self.cfg["api"]).path):]
        if path in self.overrides:
            return self.overrides[path](req)
        name = self.route(path)
        if name in self.diffs:
            diff = self.diffs[name]
            return Response(200, diff if isinstance(diff, bytes) else diff.encode())
        if name is None or name not in self.data:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b'{"message":"Not Found"}'))
        return Response(200, json.dumps(self.data[name]).encode())


class Verify:
    forge = None

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="verify-delivery-"))
        self.token_file = self.tmp / "token"
        self.token_file.write_text(TOKEN + "\n")
        self.fake = FakeForge(self.forge)
        self.sleeps = []

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_vd(self, *extra, env=None, opener=None, authors=None):
        cfg = FORGES[self.forge]
        out, err = io.StringIO(), io.StringIO()
        env = {cfg["env"]: str(self.token_file)} if env is None else env
        authors = cfg.get("authors", []) if authors is None else authors
        code = vd.main(["--pr", cfg["pr"], *cfg["args"], *authors, *extra], env=env, stdout=out, stderr=err,
                       opener=opener or self.fake, sleep=self.sleeps.append)
        self.assertNotIn(TOKEN, out.getvalue() + err.getvalue(), "the token never appears in output")
        return code, json.loads(out.getvalue())

    def check(self, doc, name):
        return next(c for c in doc["checks"] if c["name"] == name)

    # ---- helpers that edit the recorded responses
    def comments(self):
        return self.fake.data["issue_comments"]

    def drop_external_at_head(self):
        self.fake.data["issue_comments"] = [c for c in self.comments() if not
                                            (c["body"].startswith("[example-bot") and HEAD in c["body"])]

    def ci_fail(self, name_index=0, pending=False):
        if self.forge == "github":
            run = self.fake.data["check_runs"]["check_runs"][name_index]
            run.update(status="in_progress", conclusion=None) if pending else run.update(conclusion="failure")
            return run["name"]
        st = self.fake.data["status"]["statuses"][name_index]
        st["status"] = "pending" if pending else "failure"
        return st["context"]

    # ---- the cases
    def test_confirmed_delivery(self):
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        self.assertEqual([c["status"] for c in doc["checks"]], ["passed"] * 4)
        kinds = [e["kind"] for e in doc["evidence"]]
        self.assertEqual(kinds[:2], ["reviewed_head", "human_merge"])
        self.assertTrue(set(kinds) == {"reviewed_head", "human_merge", "post_merge_ci"})
        self.assertLessEqual(len(doc["evidence"]), 16)
        self.assertTrue(all(len(e["ref"].encode()) <= 512 for e in doc["evidence"]))
        ev = {e["kind"]: e["ref"] for e in doc["evidence"]}
        self.assertTrue(ev["reviewed_head"].endswith(f"/commit/{HEAD}"))
        self.assertTrue(ev["human_merge"].endswith("/42"))
        ci = [e["ref"] for e in doc["evidence"] if e["kind"] == "post_merge_ci"]
        self.assertEqual(len(ci), len(set(ci)), "one ref per CI run, not per job")
        self.assertTrue(all("/job/" not in u for u in ci))
        merge = self.check(doc, "merge")
        self.assertEqual((merge["merged_by"], merge["account_type"], merge["merge_commit_sha"]), ("maintainer", "User", MERGE))
        reviewed = self.check(doc, "reviewed_head")
        self.assertEqual({r["review"]: r["status"] for r in reviewed["reviews"]}, {"local": "ready", "external": "ready"})
        self.assertIn("names an older or different head", [i["reason"] for i in reviewed["ignored"]])

    def test_read_only_and_token_in_header_only(self):
        self.run_vd()
        self.assertTrue(self.fake.requests)
        self.assertEqual({r["method"] for r in self.fake.requests}, {"GET"}, "every request is a GET")
        auth = {r["headers"].get("Authorization") for r in self.fake.requests}
        self.assertEqual(len(auth), 1)
        self.assertIn(TOKEN, auth.pop(), "the token goes in the Authorization header")
        self.assertTrue(all(TOKEN not in r["url"] for r in self.fake.requests), "never in a URL")
        self.assertTrue(all(r["timeout"] for r in self.fake.requests), "every request has a timeout")

    def test_older_head_review_that_is_not_ready(self):
        self.drop_external_at_head()  # the external review left names the older head: RETURN_TO_IMPLEMENTATION
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        reviewed = self.check(doc, "reviewed_head")
        self.assertEqual(reviewed["status"], "failed")
        external = {r["review"]: r for r in reviewed["reviews"]}["external"]
        self.assertEqual((external["status"], external["sha"], external["at_final_head"]), ("not_ready", OLD, False))
        self.assertNotIn("evidence", doc)

    def test_older_head_review_is_ignored_when_the_final_head_is_reviewed(self):
        code, doc = self.run_vd()
        reviewed = self.check(doc, "reviewed_head")
        self.assertIn((OLD, "names an older or different head"), [(i["sha"], i["reason"]) for i in reviewed["ignored"]])
        self.assertTrue(all(r["at_final_head"] for r in reviewed["reviews"]))
        self.assertEqual(reviewed["reviewed_heads"], [HEAD])

    def test_missing_external_review(self):
        self.fake.data["issue_comments"] = [c for c in self.comments() if not c["body"].startswith("[example-bot")]
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        self.assertEqual(self.check(doc, "reviewed_head")["ready"], 1)

    def test_review_not_ready_at_head(self):
        for c in self.comments():
            if c["body"].startswith("[example-bot") and HEAD in c["body"]:
                c["body"] = c["body"].replace("READY_FOR_HUMAN_MERGE", "RETURN_TO_IMPLEMENTATION")
        code, doc = self.run_vd()
        self.assertEqual(code, 3)
        self.assertEqual({r["review"]: r["status"] for r in self.check(doc, "reviewed_head")["reviews"]}["external"], "not_ready")

    def test_review_posted_after_merge_does_not_count(self):
        for c in self.comments():
            if c["body"].startswith("[example-bot") and HEAD in c["body"]:
                c["created_at"] = "2026-09-27T14:00:00Z"  # after the merge at 13:30Z
        code, doc = self.run_vd()
        self.assertEqual(code, 3)
        self.assertIn("posted after the merge", [i["reason"] for i in self.check(doc, "reviewed_head")["ignored"]])

    def test_review_edited_after_merge_does_not_count(self):
        for c in self.comments():
            if c["body"].startswith("[example-bot") and HEAD in c["body"]:
                c["updated_at"] = "2026-09-27T15:00:00Z"
        code, doc = self.run_vd()
        self.assertEqual(code, 3)
        self.assertIn("edited after the merge", [i["reason"] for i in self.check(doc, "reviewed_head")["ignored"]])

    def test_token_only_over_https(self):
        base = FORGES[self.forge]["api"].replace("https://", "http://")
        code, doc = self.run_vd("--api-base", base)
        self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))
        self.assertEqual(self.fake.requests, [], "nothing was sent")

    def test_required_count_is_configurable(self):
        self.drop_external_at_head()
        code, doc = self.run_vd("--required-reviews", "1")
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"))

    def test_custom_review_pattern(self):
        self.comments().append({"id": 5, "user": {"login": "qa"}, "created_at": "2026-09-27T13:20:00Z",
                                "updated_at": "2026-09-27T13:20:00Z",
                                "html_url": "https://example.invalid/c/5",
                                "body": f"QA passed at {HEAD}\n\nVERDICT\nREADY_FOR_HUMAN_MERGE\n"})
        code, doc = self.run_vd("--review", r"qa=QA passed at (?P<sha>[0-9a-f]{7,40})", authors=["--review-author", "qa=qa"])
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"))
        self.assertEqual([r["review"] for r in self.check(doc, "reviewed_head")["reviews"]], ["qa"])

    def test_a_review_pattern_must_capture_a_commit_sha(self):
        self.comments().append({"id": 6, "user": {"login": "qa"}, "author_association": "MEMBER",
                                "created_at": "2026-09-27T13:20:00Z", "updated_at": "2026-09-27T13:20:00Z",
                                "html_url": "https://example.invalid/c/6",
                                "body": "QA passed at ../../elsewhere\n\nVERDICT\nREADY_FOR_HUMAN_MERGE\n"})
        code, doc = self.run_vd("--review", r"qa=QA passed at (?P<sha>\S*)", authors=["--review-author", "qa=qa"])
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        reviewed = self.check(doc, "reviewed_head")
        self.assertIn("does not name a commit SHA (7 to 40 hex digits)", [i["reason"] for i in reviewed["ignored"]])
        self.assertFalse(any("elsewhere" in r["url"] for r in self.fake.requests))

    def test_bot_merge(self):
        if self.forge == "github":
            self.fake.data["pull"]["merged_by"] = {"login": "merge-helper[bot]", "id": 9, "type": "Bot"}
        else:
            self.fake.data["pull"]["merged_by"] = {"id": -2, "login": "actions"}
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        merge = self.check(doc, "merge")
        self.assertEqual((merge["status"], merge["account_type"]), ("failed", "Bot"))
        code, doc = self.run_vd("--allow-bot-merge")
        self.assertEqual(code, 0, "an explicit opt-in accepts it")

    def test_bot_account_flag_and_merger_allowlist(self):
        code, doc = self.run_vd("--bot-account", "maintainer")
        self.assertEqual((code, self.check(doc, "merge")["account_type"]), (3, "Bot"))
        code, doc = self.run_vd("--merger", "someone-else")
        self.assertEqual(code, 3)
        self.assertIn("allowlist", self.check(doc, "merge")["detail"])
        code, _ = self.run_vd("--merger", "maintainer")
        self.assertEqual(code, 0)

    def test_formal_review_never_counts(self):
        # A formal review can be edited after the merge without a recorded edit time (GitHub's REST
        # API has none), so only comments count: a READY one is listed as ignored, with the reason.
        external = next(c for c in self.comments() if c["body"].startswith("[example-bot") and HEAD in c["body"])
        self.drop_external_at_head()
        self.fake.data["reviews"] = [{"id": 99, "user": dict(external["user"]), "state": "APPROVED", "body": external["body"],
                                      "submitted_at": external["created_at"], "html_url": "https://example.org/review/99",
                                      "author_association": "OWNER"}]
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        reviewed = self.check(doc, "reviewed_head")
        self.assertNotEqual({r["review"]: r["status"] for r in reviewed["reviews"]}["external"], "ready")
        [formal] = [i for i in reviewed["ignored"] if i["url"] == "https://example.org/review/99"]
        self.assertIn("a formal pull-request review, not a comment", formal["reason"])
        self.assertNotIn("evidence", doc)

    def test_a_formal_reviews_time_decides_nothing(self):
        """The formal review's submitted_at is read only by the review selection's order, and a formal review
        goes to the ignored list whatever its place: a time that is not one (none, no offset, text after
        it) ends exactly as a valid time does, both where the head's only READY review is a formal one and
        where a newer RETURN is a formal one beside READY comments."""
        if self.forge != "github":
            self.skipTest("only GitHub's formal reviews are read")
        external = next(c for c in self.comments() if c["body"].startswith("[example-bot") and HEAD in c["body"])

        def outcome(baseline, submitted_at):
            self.fake = FakeForge(self.forge)
            body = external["body"]
            if baseline == "only READY is formal":
                self.drop_external_at_head()
            else:
                body = body.replace("READY_FOR_HUMAN_MERGE", "RETURN_TO_IMPLEMENTATION")
            self.fake.data["reviews"] = [{"id": 99, "user": dict(external["user"]), "state": "COMMENTED", "body": body,
                                          "submitted_at": submitted_at, "html_url": "https://example.org/review/99",
                                          "author_association": "OWNER"}]
            code, doc = self.run_vd()
            reviewed = self.check(doc, "reviewed_head")
            formal = [i["reason"] for i in reviewed["ignored"] if i["url"] == "https://example.org/review/99"]
            return code, doc["verdict"], [c["status"] for c in doc["checks"]], reviewed["reviews"], formal

        valid = "2026-09-27T13:10:00Z"  # after every comment, before the merge (13:30)
        for baseline, expected in (("only READY is formal", (3, "not_confirmed")), ("a newer RETURN is formal", (0, "confirmed"))):
            want = outcome(baseline, valid)
            self.assertEqual(want[:2], expected)
            self.assertEqual(len(want[4]), 1)
            for stamp in ("2026-09-27T13:10:00", "2026-09-27T13:10:00Z:30", "2026-09-27T13:10:00+00:00:30",
                          "2026-09-27T13:10:00+00:60", "unknown", None):
                with self.subTest(baseline=baseline, submitted_at=stamp):
                    self.assertEqual(outcome(baseline, stamp), want)

    def test_merger_and_bot_account_logins_ignore_case(self):
        # logins are case-insensitive on both forges, as --review-author already treats them
        code, _ = self.run_vd("--merger", "MAINTAINER")
        self.assertEqual(code, 0, "an allowlisted merger in other case is accepted")
        code, doc = self.run_vd("--bot-account", "Maintainer")
        self.assertEqual((code, self.check(doc, "merge")["account_type"]), (3, "Bot"))
        self.fake.data["pull"]["merged_by"]["login"] = "MainTainer"  # the forge reports another case
        code, _ = self.run_vd("--merger", "maintainer")
        self.assertEqual(code, 0, "the forge's case does not matter either")
        code, doc = self.run_vd("--bot-account", "maintainer")
        self.assertEqual((code, self.check(doc, "merge")["account_type"]), (3, "Bot"))
        code, doc = self.run_vd("--merger", "someone-else")
        self.assertIn("allowlist", self.check(doc, "merge")["detail"])

    def test_a_merger_login_that_is_not_text_is_no_account(self):
        # the external review's reproduction on this forge: a lone surrogate after the login listed
        # with --bot-account no longer matches it, and must not leave a person behind
        self.fake.data["pull"]["merged_by"]["login"] = "maintainer\ud800"
        for args in (["--bot-account", "maintainer"], [], ["--allow-bot-merge"], ["--merger", "maintainer"]):
            with self.subTest(args=args):
                code, doc = self.run_vd(*args)
                self.assertEqual((code, doc["verdict"]), (4, "pending"), json.dumps(doc, indent=1))
                merge = self.check(doc, "merge")
                self.assertEqual((merge["status"], merge["account_type"], merge["merged_by"]), ("pending", "unreadable", None))
                self.assertNotIn("evidence", doc)

    def test_tree_mismatch(self):
        merge = self.fake.data["git_commit_merge"]
        (merge.get("tree") or merge["commit"]["tree"])["sha"] = "1" * 40
        # ...and the merged change is not the reviewed one: it carries an extra line.
        self.fake.diffs["merge_change"] = self.fake.diffs["merge_change"].replace(
            "+    return label\n", "+    return label\n+    print('unreviewed')\n")
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        self.assertEqual(self.check(doc, "tree_equality")["status"], "failed")

    def test_ci_pending(self):
        self.ci_fail(pending=True)
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"))
        self.assertEqual(self.check(doc, "post_merge_ci")["status"], "pending")
        self.assertNotIn("evidence", doc)

    def test_no_ci_yet_is_pending(self):
        if self.forge == "github":
            self.fake.data["check_runs"] = {"total_count": 0, "check_runs": []}
        else:
            self.fake.data["status"] = {"state": "", "statuses": []}
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"))

    # ---- answers not of the shape the forge documents: pending or failed, never a traceback
    def test_a_malformed_answer_is_pending_with_its_kind(self):
        self.fake.data["pull"]["head"] = "x"
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"], doc["error"]["kind"]), (4, "pending", "malformed"), json.dumps(doc))
        self.assertIn("not of the shape it documents", doc["error"]["message"])

    def test_a_comment_without_its_text_makes_the_reviews_pending(self):
        # a newer comment that cannot be read may be a RETURN that supersedes the READY review
        c = copy.deepcopy(self.comments()[-1])
        c.update(id=99, body=None)
        self.comments().append(c)
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"), json.dumps(doc))
        reviewed = self.check(doc, "reviewed_head")
        self.assertEqual(reviewed["status"], "pending")
        self.assertIn("without its text", reviewed["detail"])

    def test_an_unreadable_merge_time_fails_the_merge(self):
        self.fake.data["pull"]["merged_at"] = 123
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"), json.dumps(doc))
        merge = self.check(doc, "merge")
        self.assertEqual(merge["status"], "failed")
        self.assertIn("the forge does not say when it was merged", json.dumps(merge))

    def test_null_statuses_read_as_no_ci_yet(self):
        if self.forge != "gitea":
            self.skipTest("Gitea's answer")
        self.fake.data["status"] = {"state": "", "statuses": None}
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"), json.dumps(doc))
        self.assertNotIn("error", doc)
        self.assertEqual(self.check(doc, "post_merge_ci")["status"], "pending")

    def test_a_run_url_that_is_not_text_is_not_evidence(self):
        if self.forge == "github":
            self.fake.data["check_runs"]["check_runs"][0]["html_url"] = 123
        else:
            self.fake.data["status"]["statuses"][0]["target_url"] = 123
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc))
        self.assertTrue(all(isinstance(e["ref"], str) for e in doc["evidence"]), doc["evidence"])

    def test_ci_failed(self):
        name = self.ci_fail()
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        ci = self.check(doc, "post_merge_ci")
        self.assertEqual(ci["status"], "failed")
        self.assertEqual([r["result"] for r in ci["runs"] if r["name"] == name], ["failed"])

    def test_known_flaky_failure_is_reported_and_not_confirmed(self):
        name = self.ci_fail()
        code, doc = self.run_vd("--known-flaky", name)
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"), "known flaky still blocks")
        ci = self.check(doc, "post_merge_ci")
        self.assertEqual(ci["known_flaky_failures"], [name])
        self.assertEqual([r["result"] for r in ci["runs"] if r["name"] == name], ["failed: known flaky"])
        self.assertIn("not confirmed", ci["detail"])

    def test_failure_outranks_pending(self):
        self.ci_fail(0)
        self.ci_fail(1, pending=True)
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))

    def test_open_pr_is_pending(self):
        pr = self.fake.data["pull"]
        pr.update(state="open", merged=False, merged_at=None, merge_commit_sha=None, merged_by=None)
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"))

    def test_closed_without_merge(self):
        pr = self.fake.data["pull"]
        pr.update(state="closed", merged=False, merged_at=None, merge_commit_sha=None, merged_by=None)
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))

    def test_api_unavailable_retries_once(self):
        def down(req, timeout=None):
            self.fake.requests.append({"url": req.full_url})
            raise urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))
        code, doc = self.run_vd(opener=down)
        self.assertEqual((code, doc["verdict"]), (4, "pending"))
        self.assertEqual(doc["error"]["kind"], "unavailable")
        self.assertEqual(len(self.fake.requests), 2, "exactly one retry")
        self.assertEqual(self.sleeps, [1])

    def test_server_error_is_retryable_without_retry(self):
        path = urllib.parse.urlsplit(FORGES[self.forge]["api"]).path
        self.fake.overrides["/repos/acme/widgets/pulls/42"] = lambda req: (_ for _ in ()).throw(
            urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, io.BytesIO(b"")))
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"))
        self.assertEqual(len(self.fake.requests), 1, "no retry on an HTTP error")

    def test_rate_limit_is_retryable(self):
        self.fake.overrides["/repos/acme/widgets/pulls/42"] = lambda req: (_ for _ in ()).throw(
            urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"")))
        self.assertEqual(self.run_vd()[0], 4)

    def test_token_never_printed_even_when_the_forge_echoes_it(self):
        self.fake.overrides["/repos/acme/widgets/pulls/42"] = lambda req: (_ for _ in ()).throw(
            urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(f'{{"message":"bad {TOKEN}"}}'.encode())))
        code, doc = self.run_vd()  # run_vd asserts the token is absent from stdout and stderr
        self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))

    def page(self, path, key, first, second, next_host=None):
        """Serve a listing as two pages; the first page's next link points at
        next_host (default: the API's own host)."""
        api = FORGES[self.forge]["api"]
        base = next_host or api
        seen = []

        def paged(req):
            seen.append(req.full_url)
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query)
            items = second if "page" in q else first
            wrapped = {"status": "statuses", "check_runs": "check_runs"}.get(key)
            body = {**self.fake.data[key], wrapped: items} if wrapped else items
            link = {} if "page" in q else {"Link": f'<{base}/repos/acme/widgets{path}?page=2>; rel="next"'}
            return Response(200, json.dumps(body).encode(), link)
        self.fake.overrides["/repos/acme/widgets" + path] = paged
        return seen

    def newer_return_at_head(self):
        """A copy of the external READY review at the head, a minute later and not READY."""
        orig = next(c for c in self.comments() if c["body"].startswith("[example-bot") and HEAD in c["body"])
        later = (vd.when(orig["created_at"]) + datetime.timedelta(minutes=1)).isoformat()
        return {**orig, "id": 99, "created_at": later, "updated_at": later,
                "body": orig["body"].replace("READY_FOR_HUMAN_MERGE", "RETURN_TO_IMPLEMENTATION")}

    def test_pagination_reads_every_page(self):
        seen = self.page("/issues/42/comments", "issue_comments", self.comments(), [self.newer_return_at_head()])
        code, doc = self.run_vd()
        self.assertEqual(len(seen), 2, "both pages were read")
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"), "the newer review on page 2 counts")

    def test_an_unfollowable_next_page_is_never_confirmed(self):
        # Page 2 would hold a newer not-READY review; its link points off the API host.
        seen = self.page("/issues/42/comments", "issue_comments", self.comments(), [self.newer_return_at_head()],
                         next_host="https://elsewhere.example.net")
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"], doc["error"]["kind"]), (2, "not_confirmed", "usage"))
        self.assertNotIn("evidence", doc)
        self.assertEqual(len(seen), 1)
        self.assertFalse(any("elsewhere.example.net" in r["url"] for r in self.fake.requests), "never followed off-host")

    def test_ci_on_an_unfollowable_next_page_is_never_confirmed(self):
        github = self.forge == "github"
        key, field = ("check_runs", "check_runs") if github else ("status", "statuses")
        path = f"/commits/{MERGE}/" + ("check-runs" if github else "status")
        runs = self.fake.data[key][field]
        failed = {**runs[0], "id": 99, **({"conclusion": "failure"} if github else {"status": "failure"})}
        self.page(path, key, runs, [failed])
        code, doc = self.run_vd()
        self.assertEqual((code, self.check(doc, "post_merge_ci")["status"]), (3, "failed"), "page 2 was read")
        self.page(path, key, runs, [failed], next_host="https://elsewhere.example.net")
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (2, "not_confirmed"))
        self.assertNotIn("evidence", doc)

    def test_redirects_are_not_followed(self):
        class Redirecting(urllib.request.BaseHandler):
            handler_order = 100  # ahead of the real https handler: nothing leaves the process
            seen = []

            def https_open(self, req):
                self.seen.append((req.full_url, req.get_header("Authorization")))
                headers = email.message.Message()
                headers["Location"] = "http://elsewhere.example.net/steal"
                resp = urllib.response.addinfourl(io.BytesIO(b""), headers, req.full_url, 302)
                resp.msg = "Found"
                return resp
        handler = Redirecting()
        code, doc = self.run_vd(opener=vd.default_opener(handler))
        self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))
        self.assertIn("redirect", doc["error"]["message"])
        self.assertEqual(len(handler.seen), 1, "the redirect target was never requested")

    # ---- merged content: tree equality, or the patch identity after a base-only update
    def base_only_update(self):
        """The base moved after the review: the merge commit's tree differs from the head's."""
        merge = self.fake.data["git_commit_merge"]
        (merge.get("commit") or merge)["tree"]["sha"] = "6f5e4d3c2b1a0f9e8d7c6b5a4f3e2d1c0b9a8f7e"

    def diff_requests(self):
        return [r for r in self.fake.requests if "/compare/" in r["url"] or r["url"].endswith(".diff")]

    def test_tree_equality_passes_without_reading_diffs(self):
        code, doc = self.run_vd()
        same = self.check(doc, "tree_equality")
        self.assertEqual((code, same["status"], same["rule"]), (0, "passed", "tree_equality"))
        self.assertNotIn("patch_identity", same)
        self.assertEqual(self.diff_requests(), [], "diffs are only read when the trees differ")

    def test_base_only_update_passes_on_patch_identity(self):
        self.base_only_update()
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        same = self.check(doc, "tree_equality")
        self.assertEqual((same["status"], same["rule"], same["base_parent_sha"]), ("passed", "patch_identity", PARENT))
        ids = same["patch_identity"]
        self.assertEqual((ids["reviewed_change"], ids["files"]), (ids["merge_change"], 2))
        self.assertNotEqual(self.fake.diffs["head_change"], self.fake.diffs["merge_change"],
                            "the fixtures differ in index lines and hunk positions")
        requests = self.diff_requests()
        self.assertEqual(len(requests), 2)
        self.assertTrue(all(r["method"] == "GET" for r in requests))
        if self.forge == "github":
            self.assertTrue(all(r["headers"].get("Accept") == "application/vnd.github.diff" for r in requests))

    def assert_changed_line_fails(self):
        self.fake = FakeForge(self.forge)
        self.base_only_update()
        diff = self.fake.diffs["merge_change"]
        self.fake.diffs["merge_change"] = diff.replace("+    label = name.strip()", "+    label = name.lstrip()")
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        self.assertNotIn("evidence", doc)
        same = self.check(doc, "tree_equality")
        self.assertEqual((same["status"], same["rule"]), ("failed", None))
        self.assertNotEqual(same["patch_identity"]["reviewed_change"], same["patch_identity"]["merge_change"])

    def test_one_changed_line_fails(self):
        self.assert_changed_line_fails()

    def test_the_same_line_at_another_position_does_not_match(self):
        """An identical added line at a different place in the same file is another change."""
        self.base_only_update()
        diff = self.fake.diffs["merge_change"]
        moved = diff.replace("     name = widget.name\n-    return name\n", "-    return name\n     name = widget.name\n")
        self.assertNotEqual(moved, diff)
        self.fake.diffs["merge_change"] = moved
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        self.assertEqual(self.check(doc, "tree_equality")["status"], "failed")

    def test_changed_context_on_the_new_base_does_not_match(self):
        """The conservative outcome: context the base changed next to the hunk is not the reviewed patch."""
        self.base_only_update()
        self.fake.diffs["merge_change"] = self.fake.diffs["merge_change"].replace(
            '     """Render a widget."""\n', '     """Render a widget as text."""\n')
        code, doc = self.run_vd()
        self.assertEqual((code, self.check(doc, "tree_equality")["status"]), (3, "failed"))

    def test_diffs_that_differ_only_in_an_invalid_byte_do_not_match(self):
        self.base_only_update()
        for name, byte in (("head_change", b"\xe9"), ("merge_change", b"\xea")):
            self.fake.diffs[name] = self.fake.diffs[name].encode().replace(b"label = name.strip()",
                                                                           b"label = name.strip() # " + byte)
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        ids = self.check(doc, "tree_equality")["patch_identity"]
        self.assertNotEqual(ids["reviewed_change"], ids["merge_change"])
        # The same invalid byte on both sides is the same change: nothing is lost in decoding.
        self.fake.diffs["merge_change"] = self.fake.diffs["merge_change"].replace(b"# \xea", b"# \xe9")
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"))

    def test_an_oversized_error_body_is_not_read_in_full(self):
        class Endless(io.RawIOBase):
            """An error body that never ends; counts what was read from it."""
            read_bytes = 0

            def readable(self):
                return True

            def readinto(self, b):
                Endless.read_bytes += len(b)
                b[:] = b"x" * len(b)
                return len(b)
        path = "/repos/acme/widgets/pulls/42"
        self.fake.overrides[path] = lambda req: (_ for _ in ()).throw(
            urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, io.BufferedReader(Endless())))
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"))
        self.assertLessEqual(Endless.read_bytes, vd.MAX_ERROR + io.DEFAULT_BUFFER_SIZE)

    def test_an_oversized_json_response_is_pending(self):
        with mock.patch.object(vd, "MAX_JSON", 64):
            code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"))
        self.assertIn("larger than 64 bytes", doc["error"]["message"])

    def test_seeded_fault_identity_that_ignores_content(self):
        """A patch identity that looked only at the file list must let the changed line through."""
        def files_only(diff):
            lines = [l for l in bytes(diff).splitlines() if l.startswith(b"diff --git ")]
            return b"|".join(lines).decode(), len(lines)
        with mock.patch.object(vd, "patch_identity", files_only):
            with self.assertRaises(AssertionError):
                self.assert_changed_line_fails()

    def test_unreadable_diff_is_pending(self):
        merge_diff = "/repos/acme/widgets" + (f"/compare/{PARENT}...{MERGE}" if self.forge == "github"
                                              else f"/git/commits/{MERGE}.diff")
        cases = {
            "not found": lambda: self.fake.diffs.pop("merge_change"),
            "server error": lambda: self.fake.overrides.__setitem__(merge_diff, lambda req: (_ for _ in ()).throw(
                urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, io.BytesIO(b"")))),
        }
        for name, break_it in cases.items():
            with self.subTest(name):
                self.fake = FakeForge(self.forge)
                self.base_only_update()
                break_it()
                code, doc = self.run_vd()
                self.assertEqual((code, doc["verdict"]), (4, "pending"))
                self.assertNotIn("evidence", doc)
                same = self.check(doc, "tree_equality")
                self.assertEqual((same["status"], same["rule"]), ("pending", None))
        with self.subTest("larger than the limit"):
            self.fake = FakeForge(self.forge)
            self.base_only_update()
            with mock.patch.object(vd, "MAX_DIFF", 64):
                code, doc = self.run_vd()
            self.assertEqual((code, self.check(doc, "tree_equality")["status"]), (4, "pending"))
            self.assertIn("larger than 64 bytes", self.check(doc, "tree_equality")["detail"])

    def test_no_identity_for_binary_or_parentless_merges(self):
        self.base_only_update()
        self.fake.diffs["merge_change"] += "diff --git a/logo.png b/logo.png\nBinary files a/logo.png and b/logo.png differ\n"
        code, doc = self.run_vd()
        self.assertEqual((code, self.check(doc, "tree_equality")["status"]), (3, "failed"))
        self.assertIn("binary", self.check(doc, "tree_equality")["detail"])
        self.fake = FakeForge(self.forge)
        self.base_only_update()
        self.fake.data["git_commit_merge"].pop("parents")
        code, doc = self.run_vd()
        self.assertEqual((code, self.check(doc, "tree_equality")["status"]), (3, "failed"))
        self.assertEqual(self.diff_requests(), [])

    # ---- a rebase merge of several commits onto a moved base
    def rebase_merge(self):
        """The pull request's two commits were rebased onto a moved base: the merge commit is the
        last rebased commit, so its change against its first parent is that commit's change only."""
        self.base_only_update()
        merge = self.fake.data["git_commit_merge"]
        (merge.get("commit") or merge)["message"] = "Add a render test\n"
        self.fake.diffs["merge_change"] = self.fake.diffs["rebase_last_commit"]

    def rebase_requests(self):
        return [urllib.parse.urlsplit(r["url"]) for r in self.fake.requests
                if f"/git/commits/{PARENT}" in r["url"] or f"/compare/{BASE}..." in r["url"]]

    def test_rebase_merge_of_two_commits_onto_a_moved_base(self):
        self.rebase_merge()
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        same = self.check(doc, "tree_equality")
        self.assertEqual((same["status"], same["rule"], same["base_parent_sha"], same["rebased_commits"]),
                         ("passed", "patch_identity", BASE, 2))
        self.assertEqual(same["patch_identity"]["reviewed_change"], same["patch_identity"]["merge_change"])
        compared = [u for u in self.rebase_requests() if "/compare/" in u.path]
        self.assertEqual([u.path.rsplit("/compare/")[1] for u in compared],
                         [f"{BASE}...{HEAD}", f"{BASE}...{MERGE}"] if self.forge == "github" else [f"{BASE}...{MERGE}"])
        if self.forge == "gitea":
            self.assertEqual({u.query for u in compared}, {"output=diff"})

    def test_last_commit_of_a_rebase_alone_is_not_the_reviewed_change(self):
        """Seeded fault: without reading from the rebase's base, the last commit's change never matches."""
        self.rebase_merge()
        with mock.patch.object(vd, "rebase_base", lambda *a: (None, 0)):
            code, doc = self.run_vd()
        self.assertEqual((code, self.check(doc, "tree_equality")["status"]), (3, "failed"))

    def test_a_changed_line_in_a_rebase_merge_fails(self):
        self.rebase_merge()
        self.fake.diffs["rebase_change"] = self.fake.diffs["rebase_change"].replace("name.strip()", "name.lstrip()")
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        same = self.check(doc, "tree_equality")
        self.assertEqual((same["status"], same["base_parent_sha"], same["rebased_commits"]), ("failed", BASE, 2))
        self.assertIn("the combined change of the rebase merge's commits is not the reviewed change", same["detail"])

    def pr_commit(self, sha):
        return next(c for c in self.fake.data["pull_commits"] if c["sha"] == sha)

    def test_a_rebase_merge_is_read_whatever_order_the_commits_are_listed_in(self):
        """GitHub lists a pull request's commits oldest first, Gitea newest first (the fixtures)."""
        for order in ("as recorded", "reversed"):
            with self.subTest(order):
                self.fake = FakeForge(self.forge)
                self.rebase_merge()
                if order == "reversed":
                    self.fake.data["pull_commits"].reverse()
                code, doc = self.run_vd()
                self.assertEqual((code, self.check(doc, "tree_equality")["rebased_commits"]), (0, 2))

    def test_a_merge_that_is_not_the_rebased_pull_request_is_not_read_as_one(self):
        merge = lambda: self.fake.data["git_commit_merge"].get("commit") or self.fake.data["git_commit_merge"]
        extra = {"sha": "6a8c0e2b4d6f8a0c2e4b6d8f0a2c4e6b8d0f2a4c", "commit": {"message": "Start the label"},
                 "parents": [{"sha": "8e0a2c4e6b8d0f2a4c6e8b0d2f4a6c8e0b2d4f6a"}]}
        cases = {
            "the merge commit's message is not the head's": lambda: merge().update(message="Squashed change\n"),
            "an earlier message differs": lambda: self.pr_commit(C1)["commit"].update(message="Another change"),
            "an earlier rebased commit has two parents": lambda: self.fake.data["git_commit_rebased"]["parents"].append(
                {"sha": OLD}),
            "the pull request has one commit": lambda: self.fake.data["pull_commits"].remove(self.pr_commit(C1)),
            "the pull request has more commits than the merge": lambda: (
                self.fake.data["pull_commits"].append(extra), self.pr_commit(C1).update(parents=[{"sha": extra["sha"]}])),
            "the commits are not one line from the head": lambda: self.fake.data["pull_commits"].append(extra),
            "the head is not among the commits": lambda: self.pr_commit(HEAD).update(sha=OLD),
            "the commits are not listed": lambda: self.fake.data.pop("pull_commits"),
        }
        for name, edit in cases.items():
            with self.subTest(name):
                self.fake = FakeForge(self.forge)
                self.rebase_merge()
                edit()
                code, doc = self.run_vd()
                self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
                same = self.check(doc, "tree_equality")
                self.assertEqual((same["status"], same["base_parent_sha"]), ("failed", PARENT))
                self.assertNotIn("rebased_commits", same)
                self.assertEqual([u for u in self.rebase_requests() if "/compare/" in u.path], [])

    def test_a_rebase_longer_than_the_bound_is_not_walked(self):
        self.rebase_merge()
        with mock.patch.object(vd, "MAX_REBASED", 1):
            code, doc = self.run_vd()
        self.assertEqual((code, self.check(doc, "tree_equality")["status"]), (3, "failed"))
        self.assertEqual(self.rebase_requests(), [])

    def test_an_unreadable_rebase_is_pending(self):
        self.rebase_merge()
        self.fake.overrides = {"/repos/acme/widgets/pulls/42/commits": lambda req: (_ for _ in ()).throw(
            urllib.error.HTTPError(req.full_url, 503, "Unavailable", {}, io.BytesIO(b"{}")))}
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"))
        self.assertIn("rebase merge could not be read", self.check(doc, "tree_equality")["detail"])

    @staticmethod
    def unavailable(req):
        raise urllib.error.HTTPError(req.full_url, 503, "Unavailable", {}, io.BytesIO(b"{}"))

    def test_an_unreadable_rebase_walk_is_read_once(self):
        """Two reviewed heads both miss on the first parent; the walk that fails is not repeated."""
        listing = "/repos/acme/widgets/pulls/42/commits"
        reads = {}
        for heads in ("final head only", "final and older head"):
            self.fake = FakeForge(self.forge)
            self.rebase_merge()
            if heads == "final and older head":
                self.reviewed_only_at_older_head()
            self.fake.overrides = {listing: self.unavailable}
            code, doc = self.run_vd()
            self.assertEqual((code, doc["verdict"]), (4, "pending"), heads)
            self.assertEqual(len(self.check(doc, "tree_equality")["reviewed"]), 1 if heads == "final head only" else 2)
            reads[heads] = sum(urllib.parse.urlsplit(r["url"]).path.endswith(listing) for r in self.fake.requests)
        self.assertGreater(reads["final head only"], 0)
        self.assertEqual(reads["final and older head"], reads["final head only"])

    def test_an_unreadable_compare_of_a_rebase_merge_is_pending(self):
        answers = {"unavailable": self.unavailable}
        if self.forge == "github":  # on Gitea a missing compare means a Gitea before 1.22 (a failure that says so)
            answers["not found"] = lambda req: (_ for _ in ()).throw(
                urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}")))
        for name, answer in answers.items():
            with self.subTest(name):
                self.fake = FakeForge(self.forge)
                self.rebase_merge()
                self.fake.overrides = {f"/repos/acme/widgets/compare/{BASE}...{MERGE}": answer}
                code, doc = self.run_vd()
                self.assertEqual((code, doc["verdict"]), (4, "pending"))
                same = self.check(doc, "tree_equality")
                self.assertEqual((same["status"], same["rebased_commits"]), ("pending", 2))
                self.assertIn("could not be read", same["detail"])

    def test_a_rebase_merge_reviewed_at_an_older_head(self):
        self.rebase_merge()
        self.reviewed_only_at_older_head()
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        rebased = {r["reviewed_head"]: (r["rule"], r.get("rebased_commits")) for r in self.check(doc, "tree_equality")["reviewed"]}
        self.assertEqual(rebased, {HEAD: ("patch_identity", 2), OLD: ("patch_identity", 2)})
        self.assertEqual(sum(f"/git/commits/{PARENT}" in u.path for u in self.rebase_requests()), 1,
                         "the rebase is walked once for every reviewed head")

    def reviewed_only_at_older_head(self):
        """The external review READY at OLD, none at the final head: the branch was only updated
        from its base after that review, so the review still stands for the merged change."""
        self.drop_external_at_head()
        c = next(c for c in self.comments() if OLD in c["body"])
        c["body"] = c["body"].replace("RETURN_TO_IMPLEMENTATION", "READY_FOR_HUMAN_MERGE")

    def test_an_abbreviated_older_head_must_be_named_in_full(self):
        # a short SHA sent as it is would name a branch or tag of that name first (#73), and this
        # forge's commit list loses a head that was force-pushed away, so a commit made to share the
        # abbreviation could stand alone in it: an older head needs its full SHA here
        self.reviewed_only_at_older_head()
        c = next(c for c in self.comments() if OLD in c["body"])
        c["body"] = c["body"].replace(OLD, OLD[:7])
        commits = self.fake.data["pull_commits"]
        commits.append({**copy.deepcopy(commits[0]), "sha": OLD[:7] + "f" * 33})  # a twin in the list
        code, doc = self.run_vd()
        same = self.check(doc, "tree_equality")
        self.assertEqual((code, same["status"], same["reviewed_head"]), (3, "failed", OLD[:7]))
        self.assertIn("name the full 40-digit SHA", same["detail"])
        self.assertFalse(any(OLD[:7] in r["url"] for r in self.fake.requests), "neither sent nor expanded")
        c["body"] = c["body"].replace(OLD[:7], OLD)
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), "the full SHA carries the review over as before")
        c["body"] = c["body"].replace(OLD, OLD[:39])  # one digit short is still abbreviated
        code, doc = self.run_vd()
        self.assertIn("name the full 40-digit SHA", self.check(doc, "tree_equality")["detail"])

    def local_review(self):
        return next(c for c in self.comments() if c["body"].startswith("[oh-code-review"))

    def test_the_local_review_is_recognised_in_each_header_form_members_post(self):
        # #89: the levelled form of the fixture, the short levelled form and the level-less form
        body = self.local_review()["body"]
        for header in ("[oh-code-review high]", "[oh-code-review ultra]", "[oh-code-review review]"):
            with self.subTest(header):
                self.local_review()["body"] = body.replace("[oh-code-review (high) review]", header, 1)
                code, doc = self.run_vd()
                self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
                local = {r["review"]: r for r in self.check(doc, "reviewed_head")["reviews"]}["local"]
                self.assertEqual((local["status"], local["url"]), ("ready", self.local_review()["html_url"]))
        for header in ("[oh-code-review medium]", "[oh-code-review (low) review]"):
            with self.subTest(header):  # below high: not the pre-merge review, and not an external one either
                self.local_review()["body"] = body.replace("[oh-code-review (high) review]", header, 1)
                code, doc = self.run_vd()
                self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
                self.assertEqual({r["review"]: r["status"] for r in self.check(doc, "reviewed_head")["reviews"]}["local"],
                                 "missing")

    def test_a_short_sha_at_the_final_head_needs_the_full_sha(self):
        # a commit made to share the reviewed head's abbreviation, force-pushed after the review,
        # would inherit it (#75): this forge keeps no list of heads to rule that out, so such a
        # review of the head is never READY
        self.local_review()["body"] = self.local_review()["body"].replace(HEAD, HEAD[:7])
        code, doc = self.run_vd()
        reviewed = self.check(doc, "reviewed_head")
        local = {r["review"]: r for r in reviewed["reviews"]}["local"]
        self.assertEqual((code, reviewed["status"], local["status"], local["at_final_head"]), (3, "failed", "not_ready", True))
        self.assertIn("name the full 40-digit SHA, or pass --accept-short-head-sha", local["detail"])
        self.assertNotIn("evidence", doc)
        self.assertEqual(reviewed["short_head_sha"], "checked")
        code, doc = self.run_vd("--accept-short-head-sha")  # reviews posted before 1.32.1, on request
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        self.assertEqual(self.check(doc, "reviewed_head")["short_head_sha"], "accepted")

    def test_a_newer_short_sha_review_of_the_head_still_supersedes(self):
        # READY at the full head, then RETURN_TO_IMPLEMENTATION naming the head by a short SHA:
        # the newer verdict stands, as it did before #75
        full = self.local_review()
        later = (vd.when(full["created_at"]) + datetime.timedelta(minutes=5)).isoformat()
        self.comments().append({**full, "id": 77, "created_at": later, "updated_at": later,
                                "body": full["body"].replace("READY_FOR_HUMAN_MERGE", "RETURN_TO_IMPLEMENTATION")
                                .replace(HEAD, HEAD[:7])})
        code, doc = self.run_vd()
        local = {r["review"]: r for r in self.check(doc, "reviewed_head")["reviews"]}["local"]
        self.assertEqual((code, local["status"], local["sha"]), (3, "not_ready", HEAD[:7]))
        self.comments()[-1]["body"] = full["body"].replace(HEAD, HEAD[:7])  # and a newer short READY cannot count
        code, doc = self.run_vd()
        self.assertEqual(code, 3)

    def test_the_opt_in_covers_only_an_abbreviation_of_the_final_head(self):
        # --accept-short-head-sha never makes a review of another head count for the final one
        self.reviewed_only_at_older_head()
        c = next(c for c in self.comments() if OLD in c["body"])
        c["body"] = c["body"].replace(OLD, OLD[:7])
        code, doc = self.run_vd("--accept-short-head-sha")
        external = {r["review"]: r for r in self.check(doc, "reviewed_head")["reviews"]}["external"]
        self.assertEqual((code, external["at_final_head"], external["sha"]), (3, False, OLD[:7]))
        self.assertIn("name the full 40-digit SHA", self.check(doc, "tree_equality")["detail"])

    # ---- who posted the review
    def external_at_head(self):
        return next(c for c in self.comments() if c["body"].startswith("[example-bot") and HEAD in c["body"])

    def forged(self, login="stranger", association="NONE", minutes=5, verdict="READY_FOR_HUMAN_MERGE"):
        """A copy of the external READY review at the head, posted later by another account."""
        orig = self.external_at_head()
        later = (vd.when(orig["created_at"]) + datetime.timedelta(minutes=minutes)).isoformat()
        c = {**orig, "id": 70 + minutes, "user": {"login": login, "id": 700}, "created_at": later, "updated_at": later,
             "html_url": f"https://example.invalid/c/forged-{minutes}",
             "body": orig["body"].replace("READY_FOR_HUMAN_MERGE", verdict)}
        if self.forge == "github":
            c["author_association"] = association
        else:
            c.pop("author_association", None)
        return c

    def replace_external_with_forged(self, **kw):
        forged = self.forged(**kw)
        self.drop_external_at_head()
        self.comments().append(forged)
        return forged

    def assert_forgery_refused(self, association):
        self.fake = FakeForge(self.forge)
        forged = self.replace_external_with_forged(association=association)
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        self.assertNotIn("evidence", doc)
        reviewed = self.check(doc, "reviewed_head")
        self.assertEqual(reviewed["author_check"], "enabled")
        # Not counted: what remains for "external" is the trusted review of an older head, not READY.
        self.assertNotEqual({r["review"]: r["status"] for r in reviewed["reviews"]}["external"], "ready")
        why = [i for i in reviewed["ignored"] if i["url"] == forged["html_url"] and i["review"] == "external"]
        expected = f"author association {association} not trusted" if self.forge == "github" else "author not allowed"
        self.assertEqual([(i["reason"], i["author"]) for i in why], [(expected, "stranger")])

    def test_forged_review_is_not_counted(self):
        for association in ("NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR"):
            with self.subTest(association=association):
                self.assert_forgery_refused(association)

    def test_allowlisted_login_passes(self):
        # On GitHub this is also an allowlisted NONE author: the list overrides the association default.
        self.replace_external_with_forged(association="NONE")
        code, doc = self.run_vd(authors=["--review-author", "local=author", "--review-author", "external=Stranger"])
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        external = {r["review"]: r for r in self.check(doc, "reviewed_head")["reviews"]}["external"]
        self.assertEqual((external["author"], external["author_rule"]), ("stranger", "allowlist"))

    def test_allowlist_excludes_accounts_not_on_it(self):
        # The external review is by "maintainer" (OWNER on GitHub); a list without it rejects it.
        code, doc = self.run_vd(authors=["--review-author", "local=author", "--review-author", "external=someone-else"])
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        reviewed = self.check(doc, "reviewed_head")
        self.assertIn(("author not allowed", "maintainer"),
                      [(i["reason"], i["author"]) for i in reviewed["ignored"] if i["review"] == "external"])

    def test_untrusted_newer_comment_does_not_displace_a_trusted_one(self):
        orig = self.external_at_head()
        self.comments().append(self.forged(verdict="RETURN_TO_IMPLEMENTATION"))
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        external = {r["review"]: r for r in self.check(doc, "reviewed_head")["reviews"]}["external"]
        self.assertEqual(external["url"], orig["html_url"])

    def test_trust_any_author_is_explicit_and_reported(self):
        self.replace_external_with_forged()
        code, doc = self.run_vd("--trust-any-author", authors=[])
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        reviewed = self.check(doc, "reviewed_head")
        self.assertEqual(reviewed["author_check"], "disabled")
        self.assertEqual({r["author_rule"] for r in reviewed["reviews"]}, {"disabled"})

    def test_seeded_fault_without_the_author_check_a_forgery_passes(self):
        """Removing the author check must make the forged-review test fail."""
        with mock.patch.object(vd, "author_verdict", lambda *a, **k: None):
            with self.assertRaises(AssertionError):
                self.assert_forgery_refused("NONE")

    def test_review_author_usage(self):
        for bad in (["--review-author", "external"], ["--review-author", "nosuchreview=someone"],
                    ["--review-author", "external=someone", "--trust-any-author"]):
            with self.subTest(args=bad):
                code, doc = self.run_vd(*bad, authors=[])
                self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))

    def test_usage_errors(self):
        code, doc = self.run_vd(env=git_env(self.tmp, helper=False))
        self.assertEqual((code, doc["error"]["kind"]), (2, "usage"), "no token file and no stored credential")
        code, doc = self.run_vd(env={FORGES[self.forge]["env"]: str(self.tmp / "missing")})
        self.assertEqual(code, 2)
        self.assertNotIn(str(self.tmp), json.dumps(doc), "the token path is not echoed")
        code, doc = self.run_vd("--review", "x=no sha group")
        self.assertEqual(code, 2)
        code, doc = self.run_vd("--required-reviews", "3")
        self.assertEqual(code, 2)
        leaks = (["--token", TOKEN], ["--token-env", TOKEN], [TOKEN], ["--forge", TOKEN], ["--number", TOKEN],
                 ["--review", f"{TOKEN}=x"], ["--review", f"{TOKEN}=("], ["--review", f"x=({TOKEN}"],
                 ["--verdict-pattern", f"({TOKEN}"], ["--review-author", f"{TOKEN}=x"], ["--review-author", TOKEN])
        for leak in leaks:
            with self.subTest(args=leak[0]):
                code, doc = self.run_vd(*leak)  # run_vd asserts the token is not echoed
                self.assertEqual(code, 2, "there is no way to pass a token as an argument")
        # A token can look like a variable name; it is still never repeated.
        ident = "ghp_" + "A1b2C3d4" * 4
        out = io.StringIO()
        code = vd.main(["--pr", FORGES[self.forge]["pr"], *FORGES[self.forge]["args"], "--token-env", ident],
                       env={}, stdout=out, stderr=io.StringIO(), opener=self.fake)
        self.assertEqual(code, 2)
        self.assertNotIn(ident, out.getvalue())

    def test_pr_not_found(self):
        self.fake.data.pop("pull")
        code, doc = self.run_vd()
        self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))


LATER = "7c6b5a4f3e2d1c0b9a8f7e6d5c4b3a2f1e0d9c8b"  # a later pull request's merge commit, for --ci-repaired-by


class RepairCases:
    """--ci-repaired-by on GitHub and Gitea: the merge commit's CI failed, and LATER, the merge
    commit of pull request 43 on the same base branch, is green. Each condition is answered by the
    forge: the ancestry by the compare API, the pull request by the forge's pull requests of a
    commit, the checks by the later commit's own check runs or statuses."""

    def repair(self, descends=True, pulls=None, later_ci=None):
        """Serve LATER: its commit, its ancestry, its pull request and (LATER_CI edits) its CI."""
        repo = "/repos/acme/widgets"
        url = f"{self.fake.cfg['pr'].rsplit('/', 2)[0]}/commit/{LATER}"
        pull = {"number": 43, "html_url": self.fake.cfg["pr"][:-2] + "43", "state": "closed", "merged": True,
                "merged_at": "2026-09-28T10:00:00Z", "merge_commit_sha": LATER, "base": {"ref": "main"}}
        if pulls is not None:
            pulls(pull)
        ci = FakeForge(self.forge).data[FORGES[self.forge]["ci"]]  # the recorded, green CI
        runs = ci["check_runs"] if self.forge == "github" else ci["statuses"]
        for r in runs:
            if self.forge == "github":
                r["html_url"] = r["html_url"].replace("/runs/500", "/runs/600")
            else:
                r["target_url"] = r["target_url"].replace("/runs/31", "/runs/47")
        if later_ci:
            later_ci(runs)
        answer = lambda body: (lambda req: Response(200, json.dumps(body).encode()))
        missing = lambda req: (_ for _ in ()).throw(urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}")))
        o = self.fake.overrides
        o[f"{repo}/git/commits/{LATER}"] = answer({"sha": LATER, "html_url": url, "tree": {"sha": "e" * 40}})
        if self.forge == "github":
            o[f"{repo}/compare/{MERGE}...{LATER}"] = answer({"status": "ahead" if descends else "diverged"})
            o[f"{repo}/commits/{LATER}/pulls"] = answer([pull] if pull.get("number") else [])
            o[f"{repo}/commits/{LATER}/check-runs"] = answer(ci)
        else:
            o[f"{repo}/compare/{LATER}...{MERGE}"] = answer({"total_commits": 0 if descends else 2, "commits": []})
            o[f"{repo}/commits/{LATER}/pull"] = answer(pull) if pull.get("number") else missing
            o[f"{repo}/commits/{LATER}/status"] = answer(ci)
        return url

    def failed_with_repair(self, **kw):
        failed = self.ci_fail()
        url = self.repair(**kw)
        code, doc = self.run_vd("--ci-repaired-by", LATER)
        return failed, url, code, doc

    def assert_not_repaired(self, code, doc, words):
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"), json.dumps(doc, indent=1))
        ci = self.check(doc, "post_merge_ci")
        self.assertEqual((ci["status"], ci["repaired_by"]["status"]), ("failed", "failed"))
        self.assertIn(words, ci["repaired_by"]["detail"])
        self.assertIn("does not repair it", ci["detail"])
        self.assertNotIn("evidence", doc)

    def test_a_later_green_merge_commit_repairs_the_post_merge_ci(self):
        failed, url, code, doc = self.failed_with_repair()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed_after_repair"), json.dumps(doc, indent=1))
        self.assertEqual([c["status"] for c in doc["checks"]], ["passed"] * 3 + ["repaired"])
        ci = self.check(doc, "post_merge_ci")
        # the merge commit's own red run stays listed
        self.assertEqual([r["result"] for r in ci["runs"] if r["name"] == failed], ["failed"])
        rep = ci["repaired_by"]
        self.assertEqual((rep["status"], rep["sha"], rep["url"], rep["failed_on_merge_commit"]),
                         ("passed", LATER, url, [failed]))
        self.assertEqual(rep["pull_request"]["number"], 43)
        self.assertTrue(rep["descends_from_merge_commit"])
        self.assertEqual({r["result"] for r in rep["runs"]}, {"passed"})
        kinds = [e["kind"] for e in doc["evidence"]]
        self.assertEqual(kinds[:2], ["reviewed_head", "human_merge"])
        self.assertEqual(set(kinds[2:]), {"post_merge_ci_repaired"}, "the red merge commit's runs are no post_merge_ci evidence")
        later = "/runs/600" if self.forge == "github" else "/runs/47"
        self.assertTrue(all(later in e["ref"] for e in doc["evidence"][2:]))
        self.assertLessEqual(len(doc["evidence"]), 16)
        self.assertTrue(all(len(e["ref"].encode()) <= 512 for e in doc["evidence"]))

    def test_without_the_flag_a_red_merge_commit_stays_not_confirmed(self):
        self.ci_fail()
        self.repair()  # a repairing commit exists, but nobody named it
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        ci = self.check(doc, "post_merge_ci")
        self.assertEqual(ci["status"], "failed")
        self.assertNotIn("repaired_by", ci)
        self.assertNotIn("evidence", doc)
        self.assertFalse([r for r in self.fake.requests if LATER in r["url"]], "nothing about the later commit is read")

    def test_a_commit_that_does_not_descend_from_the_merge_commit(self):
        _, _, code, doc = self.failed_with_repair(descends=False)
        self.assert_not_repaired(code, doc, "does not descend from the merge commit")
        self.assertFalse(self.check(doc, "post_merge_ci")["repaired_by"]["descends_from_merge_commit"])

    def test_a_commit_that_is_no_pull_requests_merge_commit(self):
        cases = {"no pull request": lambda p: p.clear(),
                 "a commit inside a pull request": lambda p: p.update(merge_commit_sha="d" * 40),
                 "an unmerged pull request": lambda p: p.update(merged=False, merged_at=None),
                 # GitHub's listing says merged only by a merge time: any other text, or a time
                 # without its offset, is no such time (the external review's case)
                 "an unmerged pull request with a merge time that is no time": lambda p: p.update(merged=False, merged_at="unknown"),
                 "an unmerged pull request with a merge time without its offset": lambda p: p.update(merged=False, merged_at="2026-09-28T10:00:00"),
                 # text after the Z or after the offset is no time either (the seventh return's case)
                 "an unmerged pull request with text after the merge time's Z": lambda p: p.update(merged=False, merged_at="2026-09-28T10:00:00Z:30"),
                 "an unmerged pull request with text after the merge time's offset": lambda p: p.update(merged=False, merged_at="2026-09-28T10:00:00+00:00:30"),
                 # an offset whose minutes are 60, which the parser reads as one hour more (the eighth return's case)
                 "an unmerged pull request with offset minutes of 60": lambda p: p.update(merged=False, merged_at="2026-09-28T10:00:00+00:60"),
                 "the delivered pull request itself": lambda p: p.update(number=42),
                 "another base branch": lambda p: p.update(base={"ref": "release"})}
        for name, edit in cases.items():
            with self.subTest(name):
                self.fake = FakeForge(self.forge)
                _, _, code, doc = self.failed_with_repair(pulls=edit)
                self.assert_not_repaired(code, doc, "is not the merge commit of another merged pull request into main")

    def test_a_ci_state_the_forge_does_not_document_is_pending_and_never_repaired(self):
        # the external review's case: only the merge commit's answer is malformed, and the later commit's CI
        # is green. A value the forge does not document is no failure it reported: check 4 is pending, and
        # the later commit repairs nothing
        if self.forge == "github":
            cases = {"a completed run without a conclusion": dict(status="completed", conclusion=None),
                     "a completed run whose conclusion is no word GitHub has": dict(status="completed", conclusion="unknown_state"),
                     "a status word GitHub does not have": dict(status="unknown_state", conclusion="failure")}
        else:
            cases = {"a status of null": dict(status=None), "a status word Gitea does not have": dict(status="unknown_state")}
        for name, edit in cases.items():
            with self.subTest(name):
                self.fake = FakeForge(self.forge)
                runs = (self.fake.data["check_runs"]["check_runs"] if self.forge == "github"
                        else self.fake.data["status"]["statuses"])
                runs[0].update(edit)
                self.repair()
                code, doc = self.run_vd("--ci-repaired-by", LATER)
                ci = self.check(doc, "post_merge_ci")
                self.assertEqual((code, doc["verdict"], ci["status"], ci["repaired_by"]["status"]),
                                 (4, "pending", "pending", "not used"), json.dumps(doc, indent=1))
                self.assertNotIn("evidence", doc)

    def test_a_run_not_finished_or_unreadable_beside_a_failure_refuses_the_repair(self):
        """The seventh return's case: two checks failed on the merge commit, and the later commit makes the first
        succeed while the second did not run and succeed there. A repair is considered only when every run on the
        merge commit finished with a documented word: one that has not, or cannot be read, refuses it, and
        check 4 keeps its result (failed)."""
        def second(edit_github, edit_gitea):
            return lambda: self.fake.data["check_runs"]["check_runs"][1].update(edit_github) if self.forge == "github"                 else self.fake.data["status"]["statuses"][1].update(edit_gitea)
        cases = {"an unreadable conclusion": second(dict(conclusion=None), dict(status=None)),
                 "a state its forge does not document": second(dict(conclusion="unknown_state"), dict(status="unknown_state")),
                 "a run still in progress": second(dict(status="in_progress", conclusion=None), dict(status="pending"))}
        later = (lambda runs: runs[1].update(conclusion="skipped")) if self.forge == "github" else (lambda runs: runs.pop(1))
        for name, spoil in cases.items():
            with self.subTest(name):
                self.fake = FakeForge(self.forge)
                self.ci_fail(0)
                self.ci_fail(1)
                spoil()
                self.repair(later_ci=later)
                code, doc = self.run_vd("--ci-repaired-by", LATER)
                self.assert_not_repaired(code, doc, "on the merge commit has not finished or reports a state its forge does not document")
        with self.subTest("as served, the second failure is still refused"):
            self.fake = FakeForge(self.forge)
            self.ci_fail(0)
            self.ci_fail(1)
            self.repair(later_ci=later)
            code, doc = self.run_vd("--ci-repaired-by", LATER)
            self.assertEqual((code, self.check(doc, "post_merge_ci")["repaired_by"]["status"]), (3, "failed"))
        with self.subTest("no documented failure, one run unreadable: pending, no repair"):
            self.fake = FakeForge(self.forge)
            second(dict(conclusion=None), dict(status=None))()
            self.repair()
            code, doc = self.run_vd("--ci-repaired-by", LATER)
            ci = self.check(doc, "post_merge_ci")
            self.assertEqual((code, ci["status"], ci["repaired_by"]["status"]), (4, "pending", "not used"), json.dumps(doc, indent=1))

    def test_a_failed_check_still_failing_or_absent_on_the_later_commit(self):
        def still(runs):
            runs[0].update(conclusion="failure") if self.forge == "github" else runs[0].update(status="failure")

        cases = {"still failing": (still, "is not green"), "absent": (lambda runs: runs.pop(0), "did not run and succeed on the commit")}
        for name, (edit, words) in cases.items():
            with self.subTest(name):
                self.fake = FakeForge(self.forge)
                failed, _, code, doc = self.failed_with_repair(later_ci=edit)
                self.assert_not_repaired(code, doc, words)
                self.assertIn(failed, self.check(doc, "post_merge_ci")["repaired_by"]["detail"])

    def test_a_red_or_unfinished_run_on_the_later_commit(self):
        def red(runs):
            runs[-1].update(conclusion="failure") if self.forge == "github" else runs[-1].update(status="error")

        def running(runs):
            runs[-1].update(status="in_progress", conclusion=None) if self.forge == "github" else runs[-1].update(status="pending")

        for name, edit in (("red", red), ("still running", running), ("no CI at all", lambda runs: runs.clear())):
            with self.subTest(name):
                self.fake = FakeForge(self.forge)
                _, _, code, doc = self.failed_with_repair(later_ci=edit)
                self.assert_not_repaired(code, doc, "has no CI results" if name == "no CI at all" else "is not green")

    def test_a_failed_check_must_run_again_not_be_skipped(self):
        """Skipped and neutral pass on GitHub, but a check that failed has to run and succeed again."""
        if self.forge != "github":
            self.skipTest("only GitHub passes a check that did not run")
        for conclusion in ("skipped", "neutral"):
            with self.subTest(conclusion):
                self.fake = FakeForge(self.forge)
                failed, _, code, doc = self.failed_with_repair(later_ci=lambda runs: runs[0].update(conclusion=conclusion))
                self.assert_not_repaired(code, doc, "did not run and succeed on the commit: " + failed)

    def test_two_runs_under_the_failed_name_one_of_them_red(self):
        def twice(runs):
            red = copy.deepcopy(runs[0])
            red.update(conclusion="failure", id=999) if self.forge == "github" else red.update(status="failure", id=999)
            runs.append(red)

        failed, _, code, doc = self.failed_with_repair(later_ci=twice)
        self.assert_not_repaired(code, doc, "is not green: " + failed)

    def test_only_a_present_value_of_the_expected_type_is_evidence(self):
        """Each field of a forge answer the repair reads: absent, null or of another type refuses."""
        repo = "/repos/acme/widgets"
        serve = lambda body: (lambda req: Response(200, json.dumps(body).encode()))
        compare = f"{repo}/compare/{MERGE}...{LATER}" if self.forge == "github" else f"{repo}/compare/{LATER}...{MERGE}"
        pulls = f"{repo}/commits/{LATER}/pulls" if self.forge == "github" else f"{repo}/commits/{LATER}/pull"
        listing = (lambda pull: serve([pull])) if self.forge == "github" else serve
        ci = f"{repo}/commits/{LATER}/check-runs" if self.forge == "github" else f"{repo}/commits/{LATER}/status"
        ci_key = "check_runs" if self.forge == "github" else "statuses"
        name_key = "name" if self.forge == "github" else "context"
        later_ci = FakeForge(self.forge).data[FORGES[self.forge]["ci"]]
        pull = {"number": 43, "html_url": "https://example.org/pulls/43", "state": "closed", "merged": True,
                "merged_at": "2026-09-28T10:00:00Z", "merge_commit_sha": LATER, "base": {"ref": "main"}}
        cases = {
            "the commit is not an object": ({f"{repo}/git/commits/{LATER}": serve([LATER])}, "is not an object"),
            "the commit has no URL": ({f"{repo}/git/commits/{LATER}": serve({"sha": LATER})}, "gives no URL for the commit"),
            "the commit's URL is a number": ({f"{repo}/git/commits/{LATER}": serve({"sha": LATER, "html_url": 7})},
                                             "gives no URL for the commit"),
            "the compare is empty": ({compare: serve({})}, "does not descend"),
            "the compare is a list": ({compare: serve([])}, "is not an object" if self.forge == "github" else "does not descend"),
            "the pull request's base is absent": (None, "gives no base branch for the pull request"),
            "the pull request listing is not a list": ({pulls: serve("43")}, "is not the merge commit of another"),
            "the pull request listing is a number": ({pulls: serve(43)}, "is not the merge commit of another"),
            "a listed pull request is not an object": ({pulls: serve(["43"]) if self.forge == "github" else serve("43")},
                                                       "is not the merge commit of another"),
            "the pull request has no number": ({pulls: listing({k: v for k, v in pull.items() if k != "number"})},
                                               "is not the merge commit of another"),
            "its number is a string": ({pulls: listing({**pull, "number": "43"})}, "is not the merge commit of another"),
            "its number is a boolean": ({pulls: listing({**pull, "number": True})}, "is not the merge commit of another"),
            "it has no base": ({pulls: listing({k: v for k, v in pull.items() if k != "base"})},
                               "is not the merge commit of another"),
            "its base is a string": ({pulls: listing({**pull, "base": "main"})}, "is not the merge commit of another"),
            "it has no URL": ({pulls: listing({k: v for k, v in pull.items() if k != "html_url"})},
                              "is not the merge commit of another"),
            "its merge commit is not a string": ({pulls: listing({**pull, "merge_commit_sha": 7})},
                                                 "is not the merge commit of another"),
            "its merged flag is a string": ({pulls: listing({**pull, "merged": "true", "merged_at": None})},
                                            "is not the merge commit of another"),
            "a later run has no name": ({ci: serve({**later_ci, ci_key: [{**r, name_key: None} for r in later_ci[ci_key]]})},
                                        "as strings"),
            "a later run's URL is a number": ({ci: serve({**later_ci, ci_key: [{**r, "html_url": 7, "target_url": 7}
                                                                               for r in later_ci[ci_key]]})},
                                              "as strings"),
            "a later run's URL is false": ({ci: serve({**later_ci, ci_key: [{**r, "html_url": False, "target_url": False}
                                                                            for r in later_ci[ci_key]]})},
                                           "as strings"),
            "a later run is not an object": ({ci: serve({**later_ci, ci_key: ["run"]})}, "is not a list of objects"),
            "the CI page has no list": ({ci: serve({})}, "is not a list of objects"),
            "the later CI is not found": ({ci: lambda req: (_ for _ in ()).throw(urllib.error.HTTPError(
                req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}")))}, "the forge answered 404 while reading the commit's CI"),
        }
        if self.forge == "github":
            cases["the compare status is absent"] = ({compare: serve({"ahead_by": 1})}, "does not descend")
            cases["the compare status is not a string"] = ({compare: serve({"status": 1})}, "does not descend")
        else:
            cases["the commit count is a string"] = ({compare: serve({"total_commits": "0", "commits": []})}, "does not descend")
            cases["the commit count is null"] = ({compare: serve({"total_commits": None, "commits": []})}, "does not descend")
            cases["the commit count is false"] = ({compare: serve({"total_commits": False, "commits": []})}, "does not descend")
        for name, (overrides, words) in cases.items():
            with self.subTest(name):
                self.fake = FakeForge(self.forge)
                self.ci_fail()
                self.repair()
                if overrides is None:
                    del self.fake.data["pull"]["base"]
                else:
                    self.fake.overrides.update(overrides)
                code, doc = self.run_vd("--ci-repaired-by", LATER)
                self.assert_not_repaired(code, doc, words)

    def test_a_string_that_does_not_encode_refuses(self):
        """JSON can carry a lone surrogate, which no output can: such a string is no evidence."""
        repo = "/repos/acme/widgets"
        serve = lambda body: (lambda req: Response(200, json.dumps(body).encode()))
        ci = f"{repo}/commits/{LATER}/check-runs" if self.forge == "github" else f"{repo}/commits/{LATER}/status"
        ci_key, name_key = ("check_runs", "name") if self.forge == "github" else ("statuses", "context")
        url_key = "html_url" if self.forge == "github" else "target_url"
        later_ci = FakeForge(self.forge).data[FORGES[self.forge]["ci"]]
        bad = "\ud800"
        cases = {"a later run's URL": ({ci: serve({**later_ci, ci_key: [{**r, url_key: r[url_key] + bad} for r in later_ci[ci_key]]})},
                                       "as strings"),
                 "a later run's name": ({ci: serve({**later_ci, ci_key: [{**r, name_key: r[name_key] + bad} for r in later_ci[ci_key]]})},
                                        "as strings"),
                 "the commit's URL": ({f"{repo}/git/commits/{LATER}": serve({"sha": LATER, "html_url": "https://example.org/c" + bad})},
                                      "gives no URL for the commit")}
        for name, (overrides, words) in cases.items():
            with self.subTest(name):
                self.fake = FakeForge(self.forge)
                self.ci_fail()
                self.repair()
                self.fake.overrides.update(overrides)
                code, doc = self.run_vd("--ci-repaired-by", LATER)
                self.assert_not_repaired(code, doc, words)
                self.assertTrue(self.check(doc, "post_merge_ci")["runs"])

    def test_a_failure_while_building_the_repairs_evidence_refuses(self):
        self.ci_fail()
        self.repair()
        with mock.patch.object(vd, "ci_evidence", side_effect=UnicodeEncodeError("utf-8", "x", 0, 1, "surrogate")):
            code, doc = self.run_vd("--ci-repaired-by", LATER)
        self.assert_not_repaired(code, doc, "UnicodeEncodeError while building the repair's evidence")
        self.assertTrue(self.check(doc, "post_merge_ci")["runs"])

    def test_a_second_ci_page_without_its_list_refuses(self):
        """The first page holds the green rerun; the second, which the forge links to, has no list."""
        ci_path = "/repos/acme/widgets/commits/" + LATER + ("/check-runs" if self.forge == "github" else "/status")
        later_ci = FakeForge(self.forge).data[FORGES[self.forge]["ci"]]
        api = FORGES[self.forge]["api"]

        def paged(req):
            if "page=2" in req.full_url:
                return Response(200, b"{}")
            return Response(200, json.dumps(later_ci).encode(), {"Link": f'<{api}{ci_path}?page=2>; rel="next"'})

        self.ci_fail()
        self.repair()
        self.fake.overrides[ci_path] = paged
        code, doc = self.run_vd("--ci-repaired-by", LATER)
        self.assert_not_repaired(code, doc, "is not a list of objects")
        self.assertTrue(any("page=2" in r["url"] for r in self.fake.requests), "the second page was read")

    def test_the_merge_commits_own_ci_read_is_the_same_with_the_flag(self):
        """Check 4's reading of the merge commit is untouched: byte for byte, with and without the flag."""
        self.ci_fail()
        self.repair()
        _, without = self.run_vd()
        _, with_flag = self.run_vd("--ci-repaired-by", LATER)
        own = lambda doc: json.dumps({k: v for k, v in self.check(doc, "post_merge_ci").items()
                                      if k in ("merge_commit_sha", "runs", "known_flaky_failures")}, sort_keys=True)
        self.assertEqual(own(with_flag), own(without))
        self.assertEqual([c for c in without["checks"] if c["name"] != "post_merge_ci"],
                         [c for c in with_flag["checks"] if c["name"] != "post_merge_ci"])

    def test_any_other_exception_in_a_repair_read_refuses(self):
        for error in (LookupError("x"), ValueError("x"), AttributeError("x")):
            with self.subTest(type(error).__name__):
                self.fake = FakeForge(self.forge)
                self.ci_fail()
                self.repair()
                with mock.patch.object(vd, "merged_pulls", side_effect=error):
                    code, doc = self.run_vd("--ci-repaired-by", LATER)
                self.assert_not_repaired(code, doc, f"{type(error).__name__} while reading the pull requests of the commit")
                ci = self.check(doc, "post_merge_ci")
                self.assertTrue(ci["runs"], "the merge commit's runs stay listed")

    def test_an_outage_or_usage_error_in_a_repair_read_keeps_its_meaning(self):
        for error, code_, verdict in ((vd.Unavailable("the forge is down"), 4, "pending"),
                                      (vd.UsageError("another host"), 2, "not_confirmed")):
            with self.subTest(type(error).__name__):
                self.fake = FakeForge(self.forge)
                self.ci_fail()
                self.repair()
                with mock.patch.object(vd, "repair_runs", side_effect=error):
                    code, doc = self.run_vd("--ci-repaired-by", LATER)
                self.assertEqual((code, doc["verdict"]), (code_, verdict))
                self.assertNotIn("evidence", doc)

    def test_a_failed_run_on_the_merge_commit_without_a_name(self):
        if self.forge == "github":
            self.fake.data["check_runs"]["check_runs"][0].update(conclusion="failure", name=None)
        else:
            self.fake.data["status"]["statuses"][0].update(status="failure", context=None)
        self.repair()
        code, doc = self.run_vd("--ci-repaired-by", LATER)
        self.assert_not_repaired(code, doc, "has no name to look for on the commit")

    def test_the_flag_changes_nothing_when_the_merge_commit_is_green(self):
        self.repair()
        code, doc = self.run_vd("--ci-repaired-by", LATER)
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"))
        ci = self.check(doc, "post_merge_ci")
        self.assertEqual((ci["status"], ci["repaired_by"]["status"]), ("passed", "not used"))
        self.assertEqual({e["kind"] for e in doc["evidence"]}, {"reviewed_head", "human_merge", "post_merge_ci"})

    def test_the_flag_naming_the_merge_commit_itself(self):
        self.ci_fail()
        code, doc = self.run_vd("--ci-repaired-by", MERGE)
        self.assert_not_repaired(code, doc, "names the merge commit itself")

    def test_the_flag_takes_a_full_sha(self):
        for value in (LATER[:12], "main", LATER + "0"):
            with self.subTest(value):
                code, doc = self.run_vd("--ci-repaired-by", value)
                self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))
                self.assertIn("full 40-digit SHA", doc["error"]["message"])


class GitHub(Verify, RepairCases, unittest.TestCase):
    forge = "github"

    def test_review_at_an_older_head_carries_over_a_base_only_update(self):
        self.reviewed_only_at_older_head()
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        reviewed = self.check(doc, "reviewed_head")
        self.assertEqual(sorted(reviewed["reviewed_heads"]), sorted([HEAD, OLD]))
        same = self.check(doc, "tree_equality")
        self.assertEqual((same["status"], same["rule"]), ("passed", "patch_identity"))
        rules = {r["reviewed_head"]: r["rule"] for r in same["reviewed"]}
        self.assertEqual(rules, {HEAD: "tree_equality", OLD: "patch_identity"})
        self.assertTrue(any(r["url"].endswith(f"/compare/{PARENT}...{OLD}") for r in self.fake.requests))

    def test_review_at_an_older_head_does_not_cover_a_later_change(self):
        self.reviewed_only_at_older_head()
        # What was reviewed at OLD lacks a line the merged change has: a commit after the review.
        self.fake.diffs["old_change"] = self.fake.diffs["old_change"].replace("+    return label\n", "")
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        same = self.check(doc, "tree_equality")
        self.assertEqual((same["status"], same["reviewed_head"]), ("failed", OLD))
        self.assertNotIn("evidence", doc)

    def test_association_default_and_missing_association(self):
        code, doc = self.run_vd()
        self.assertEqual({r["author_rule"] for r in self.check(doc, "reviewed_head")["reviews"]}, {"association"})
        forged = self.replace_external_with_forged()
        forged.pop("author_association")
        # GitHub sends the association on every comment: without it the comment is unreadable, and with
        # the local review READY it could still make up the two required, so the result is pending.
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"))
        check = self.check(doc, "reviewed_head")
        self.assertIn("author association missing not trusted", [i["reason"] for i in check["ignored"]])
        self.assertIn("a person opens the comments on the forge", check["detail"])
        # Where it could not make up the count (the local review no longer READY), the check fails as before.
        for c in self.comments():
            if c["body"].startswith("[oh-code-review"):
                c["body"] = c["body"].replace("READY_FOR_HUMAN_MERGE", "RETURN_TO_IMPLEMENTATION")
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        self.assertIn("author association missing not trusted",
                      [i["reason"] for i in self.check(doc, "reviewed_head")["ignored"]])


    def test_a_missing_association_holds_only_a_review_trusted_by_it(self):
        # B4: the external review is trusted by its author list and the local one by association. The
        # external comment without its association is judged by its author alone.
        external = next(c for c in self.comments() if c["body"].startswith("[example-bot") and HEAD in c["body"])
        external.pop("author_association")
        code, doc = self.run_vd("--review-author", "external=maintainer")
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        # The reverse: a comment whose text matches the review trusted by association, without it,
        # still holds the check pending.
        next(c for c in self.comments() if c["body"].startswith("[oh-code-review")).pop("author_association")
        code, doc = self.run_vd("--review-author", "external=maintainer")
        self.assertEqual((code, doc["verdict"]), (4, "pending"), json.dumps(doc, indent=1))
        self.assertIn("without its author association", self.check(doc, "reviewed_head")["detail"])

    def test_an_unreadable_ready_review_is_not_counted_twice(self):
        # Two reviews required and only one READY, whose own edit time is unreadable: it cannot supply the
        # missing one as well, so the check fails instead of waiting for a retry.
        self.drop_external_at_head()
        local = next(c for c in self.comments() if c["body"].startswith("[oh-code-review"))
        local["updated_at"] = None
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"), json.dumps(doc, indent=1))
        self.assertEqual(self.check(doc, "reviewed_head")["status"], "failed")


class Gitea(Verify, RepairCases, unittest.TestCase):
    forge = "gitea"

    # ---- a Gitea before 1.27 gives no compare diff; with --repo, git computes the identity
    def on_real_commits(self, reviewed="O"):
        """The fixtures moved onto real_repo's commits: final head H, merge commit M on T, and only
        an external review of the older head REVIEWED, READY. The compare API answers JSON, as a
        Gitea before 1.27 does."""
        self.clone, shas = real_repo(self.tmp)
        names = {HEAD: shas["H"], OLD: shas[reviewed], PARENT: shas["T"], MERGE: shas["M"]}
        data = json.dumps(self.fake.data)
        for fake, real in names.items():
            data = data.replace(fake, real)
        self.fake.data = json.loads(data)
        patcher = mock.patch.multiple(sys.modules[__name__], HEAD=shas["H"], OLD=shas[reviewed], PARENT=shas["T"],
                                      MERGE=shas["M"])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.reviewed_only_at_older_head()
        json_answer = lambda req: Response(200, b'{"total_commits":1,"commits":[]}')
        self.fake.overrides = {f"/repos/acme/widgets/compare/{shas['T']}...{sha}": json_answer
                               for sha in (shas[reviewed], shas["M"])}
        return shas

    def test_an_older_gitea_carries_a_review_over_on_gits_identity_with_repo(self):
        shas = self.on_real_commits()
        code, doc = self.run_vd("--repo", str(self.clone))
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        same = self.check(doc, "tree_equality")
        self.assertEqual((same["status"], same["rule"]), ("passed", "patch_identity"))
        old = next(r for r in same["reviewed"] if r["reviewed_head"] == shas["O"])
        self.assertEqual((old["status"], old["identity_source"], old["base_parent_sha"]), ("passed", "git", shas["T"]))
        self.assertEqual(old["patch_identity"]["reviewed_change"], old["patch_identity"]["final_head_change"])
        self.assertNotIn("merge_change", old["patch_identity"], "git's identity is never taken for the merged change")

    def test_without_repo_an_older_gitea_still_asks_for_a_re_review(self):
        self.on_real_commits()
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        self.assertIn("needs Gitea 1.27 or later", self.check(doc, "tree_equality")["detail"])

    def test_gits_identity_does_not_carry_a_different_change(self):
        shas = self.on_real_commits(reviewed="S")
        code, doc = self.run_vd("--repo", str(self.clone))
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        same = self.check(doc, "tree_equality")
        self.assertEqual((same["status"], same["reviewed_head"], same["identity_source"]), ("failed", shas["S"], "git"))
        self.assertIn("is not the reviewed change", same["detail"])

    def test_gits_identity_needs_the_forges_equal_trees(self):
        self.on_real_commits()
        self.fake.data["git_commit_merge"]["commit"]["tree"]["sha"] = "f" * 40
        code, doc = self.run_vd("--repo", str(self.clone))
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        same = self.check(doc, "tree_equality")
        self.assertEqual(same["status"], "failed")
        self.assertIn("equal trees", same["detail"])

    def test_a_clone_without_the_commits_is_not_enough(self):
        self.on_real_commits()
        empty = self.tmp / "empty"
        empty.mkdir()
        subprocess.run(["git", "init", "-q", str(empty)], env=git_env(self.tmp, helper=False), check=True)
        code, doc = self.run_vd("--repo", str(empty))
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        detail = self.check(doc, "tree_equality")["detail"]
        self.assertIn("is not in the clone", detail)
        self.assertIn("fetch it", detail)

    def test_review_at_an_older_head_carries_over_a_base_only_update(self):
        # Gitea 1.27+ serves the compare diff with ?output=diff (observed on gitea.com, 1.27.0+dev,
        # 2026-10-02: its patch identity equals that of git's own three-dot diff)
        self.reviewed_only_at_older_head()
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        same = self.check(doc, "tree_equality")
        self.assertEqual((same["status"], same["rule"]), ("passed", "patch_identity"))
        self.assertEqual({r["reviewed_head"]: r["rule"] for r in same["reviewed"]}, {HEAD: "tree_equality", OLD: "patch_identity"})
        compares = [r for r in self.fake.requests if "/compare/" in r["url"]]
        self.assertEqual([urllib.parse.urlsplit(r["url"]).path.split("/compare/")[1] for r in compares],
                         [f"{PARENT}...{OLD}", f"{PARENT}...{MERGE}"])
        self.assertTrue(all(urllib.parse.urlsplit(r["url"]).query == "output=diff" for r in compares))
        self.assertTrue(all(r["headers"].get("Accept") == "text/plain" for r in compares))

    def test_review_at_an_older_head_does_not_cover_a_later_change(self):
        self.reviewed_only_at_older_head()
        self.fake.diffs["old_change"] = self.fake.diffs["old_change"].replace("+    return label\n", "")
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        same = self.check(doc, "tree_equality")
        self.assertEqual((same["status"], same["reviewed_head"]), ("failed", OLD))
        self.assertIn("is not the reviewed change", same["detail"])

    def test_review_at_an_older_head_on_a_gitea_without_the_compare_diff(self):
        # before 1.27 the parameter is ignored and the compare endpoint answers JSON; before 1.22
        # there is no compare endpoint: either way the review cannot be carried over, and says why
        older = {"json": lambda req: Response(200, b'{"total_commits":1,"commits":[]}'),
                 "missing": lambda req: (_ for _ in ()).throw(urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}")))}
        cases = [(name, f"{PARENT}...{OLD}", answer) for name, answer in older.items()]
        cases.append(("json for the merge commit only", f"{PARENT}...{MERGE}", older["json"]))
        for name, compared, answer in cases:
            with self.subTest(name):
                self.reviewed_only_at_older_head()
                self.fake.overrides = {f"/repos/acme/widgets/compare/{compared}": answer}
                code, doc = self.run_vd()
                self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
                same = self.check(doc, "tree_equality")
                self.assertEqual((same["status"], same["reviewed_head"]), ("failed", OLD))
                self.assertIn("needs Gitea 1.27 or later", same["detail"])
                self.assertIn("re-review at the final head", same["detail"])
                self.assertNotIn("evidence", doc)

    def test_rebase_merge_on_a_gitea_without_the_compare_diff(self):
        """The combined change of a rebase merge is read only from the compare diff (Gitea 1.27+)."""
        older = {"json": lambda req: Response(200, b'{"total_commits":2,"commits":[]}'),
                 "missing": lambda req: (_ for _ in ()).throw(urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}")))}
        for name, answer in older.items():
            with self.subTest(name):
                self.fake = FakeForge(self.forge)
                self.rebase_merge()
                self.fake.overrides = {f"/repos/acme/widgets/compare/{BASE}...{MERGE}": answer}
                code, doc = self.run_vd()
                self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
                same = self.check(doc, "tree_equality")
                self.assertEqual((same["status"], same["rebased_commits"]), ("failed", 2))
                self.assertIn("rebase merge of several commits", same["detail"])
                self.assertIn("needs Gitea 1.27 or later", same["detail"])

    def test_without_an_allowlist_the_reviews_cannot_be_satisfied(self):
        code, doc = self.run_vd(authors=[])
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        self.assertNotIn("evidence", doc)
        reviewed = self.check(doc, "reviewed_head")
        self.assertEqual({r["status"] for r in reviewed["reviews"]}, {"unsatisfiable"})
        self.assertTrue(all("allowlist is required on Gitea" in r["detail"] for r in reviewed["reviews"]))
        # Not something waiting helps with: an open PR is refused too, not left pending.
        self.fake.data["pull"].update(state="open", merged=False, merged_at=None, merged_by=None, merge_commit_sha=None)
        code, doc = self.run_vd(authors=[])
        self.assertEqual((code, self.check(doc, "reviewed_head")["status"]), (3, "failed"))

    def test_with_an_allowlist_the_reviews_pass(self):
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"))
        self.assertEqual({r["author_rule"] for r in self.check(doc, "reviewed_head")["reviews"]}, {"allowlist"})

    def test_api_base_is_required(self):
        out = io.StringIO()
        code = vd.main(["--pr", FORGES["gitea"]["pr"]], env={"GITEA_TOKEN_FILE": str(self.token_file)},
                       stdout=out, opener=self.fake)
        self.assertEqual(code, 2)
        self.assertIn("--api-base", json.loads(out.getvalue())["error"]["message"])
        self.assertEqual(self.fake.requests, [])



GITLAB = FIXTURES / "gitlab"
GITLAB_API = "https://gitlab.example.org/api/v4"
GITLAB_PROJECT = "/projects/acme%2Fwidgets"


class FakeGitLab:
    """Serves the exchanges recorded from a live run on gitlab.com (2026-10-05), one fixture per
    merge strategy, with the project, accounts, ids and commit SHAs replaced by placeholders.
    A request is matched on its path and query, as recorded; anything else answers 404."""

    def __init__(self, name):
        self.answers = {x["path"]: x for x in json.loads((GITLAB / f"{name}.json").read_text())}
        self.requests, self.overrides = [], {}

    def body(self, prefix):
        """The recorded answer to the one request whose path and query start with PREFIX."""
        [x] = [x for path, x in self.answers.items() if path.startswith(GITLAB_PROJECT + prefix) or path.startswith(prefix)]
        return x["body"]

    def __call__(self, req, timeout=None):
        self.requests.append({"method": req.get_method(), "url": req.full_url, "headers": dict(req.header_items()),
                              "timeout": timeout})
        url = urllib.parse.urlsplit(req.full_url)
        path = url.path[len("/api/v4"):] + ("?" + url.query if url.query else "")
        for prefix, answer in self.overrides.items():
            if path.startswith(GITLAB_PROJECT + prefix) or path.startswith(prefix):
                return answer(req)
        x = self.answers.get(path)
        if x is None:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b'{"message":"404 Not Found"}'))
        return Response(x["status"], json.dumps(x["body"]).encode())


class GitLab(unittest.TestCase):
    """The GitLab adapter (#54) on recorded merge requests: a merge commit and a squash, both
    merged by a project access token's bot account, and a fast-forward merged by a person. Each
    has one review note by the merging account and a green push pipeline on the target branch."""

    REVIEWER = {"merge_commit": "project_1001_bot_example", "squash": "project_1001_bot_example",
                "fast_forward": "maintainer"}

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="verify-delivery-"))
        self.token_file = self.tmp / "token"
        self.token_file.write_text(TOKEN + "\n")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def load(self, name):
        self.name, self.fake = name, FakeGitLab(name)
        [self.mr] = [x["body"] for path, x in self.fake.answers.items() if re.fullmatch(r".*/merge_requests/\d+", path)]
        return self.mr

    def run_vd(self, *extra, reviewer=None, env=None):
        out = io.StringIO()
        iid = self.mr["iid"]
        args = ["--pr", f"https://gitlab.example.org/acme/widgets/-/merge_requests/{iid}", "--required-reviews", "1",
                "--review-author", f"external={reviewer or self.REVIEWER[self.name]}", *extra]
        env = {"GITLAB_TOKEN_FILE": str(self.token_file)} if env is None else env
        code = vd.main(args, env=env, stdout=out, opener=self.fake, sleep=lambda s: None)
        self.assertNotIn(TOKEN, out.getvalue())
        return code, json.loads(out.getvalue())

    def check(self, doc, name):
        return next(c for c in doc["checks"] if c["name"] == name)

    def paths(self):
        return [urllib.parse.urlsplit(r["url"]).path[len("/api/v4"):] for r in self.fake.requests]

    def test_each_merge_strategy_is_confirmed(self):
        cases = {"merge_commit": ("merge commit", "Bot", ["--allow-bot-merge"]),
                 "squash": ("squash and merge commit", "Bot", ["--allow-bot-merge"]),
                 "fast_forward": ("fast-forward", "User", [])}
        for name, (merged_as, account, extra) in cases.items():
            with self.subTest(name):
                mr = self.load(name)
                code, doc = self.run_vd(*extra)
                self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
                merge = self.check(doc, "merge")
                self.assertEqual((merge["merged_as"], merge["account_type"]), (merged_as, account))
                self.assertEqual(merge["account_type_basis"], "GitLab user bot flag")
                merged = mr["merge_commit_sha"] or mr["squash_commit_sha"] or mr["sha"]
                self.assertEqual(merge["merge_commit_sha"], merged)
                same = self.check(doc, "tree_equality")
                self.assertEqual((same["status"], same["rule"]), ("passed", "tree_equality"))
                self.assertEqual(doc["pr"], {"forge": "gitlab", "repo": "acme/widgets", "number": mr["iid"], "url": mr["web_url"]})
                ev = {e["kind"]: e["ref"] for e in doc["evidence"]}
                self.assertEqual(ev["human_merge"], mr["web_url"])
                self.assertIn("/-/pipelines/", ev["post_merge_ci"])

    def test_a_bot_merge_needs_the_opt_in(self):
        self.load("merge_commit")
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        merge = self.check(doc, "merge")
        self.assertEqual((merge["status"], merge["account_type"]), ("failed", "Bot"))

    def test_a_merger_id_of_another_type_is_never_read_as_a_number(self):
        # B1: true is not the id 1. Without --allow-bot-merge the account's type decides, and user 1 is a
        # person here: read as 1, the merge would pass as that person's.
        self.load("fast_forward")
        self.mr["merge_user"]["id"] = True
        person = {"id": 1, "username": "someone-else", "bot": False}
        self.fake.overrides = {"/users/1": lambda req: Response(200, json.dumps(person).encode())}
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"), json.dumps(doc, indent=1))
        self.assertIn("merge_user.id is not an integer", json.dumps(doc))
        # a bot flag of another type is never read as false either (the user record's own type)
        self.load("fast_forward")
        user = self.mr["merge_user"]["id"]
        record = {"id": user, "username": self.mr["merge_user"]["username"], "bot": "false"}
        self.fake.overrides = {f"/users/{user}": lambda req: Response(200, json.dumps(record).encode())}
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"), json.dumps(doc, indent=1))
        self.assertIn("bot flag is not a boolean", json.dumps(doc))

    def test_a_merge_commit_sha_of_another_type_is_not_a_fast_forward(self):
        # B2: false is not "no merge commit". Read as one, the head would stand in for the merged commit
        # and the content check would compare the head with itself.
        self.load("merge_commit")
        self.mr["merge_commit_sha"] = False
        code, doc = self.run_vd("--allow-bot-merge")
        self.assertEqual((code, doc["verdict"]), (4, "pending"), json.dumps(doc, indent=1))
        self.assertIn("merge_commit_sha is not a full SHA", json.dumps(doc))
        self.load("squash")
        self.mr["squash_commit_sha"] = 0
        code, doc = self.run_vd("--allow-bot-merge")
        self.assertEqual(code, 4)

    def test_a_null_diff_is_not_a_pure_rename(self):
        # B3: a renamed file with diff null is not the empty diff of a pure rename (which keeps its identity)
        self.load("merge_commit")
        reviewed, _ = [x["body"] for p, x in self.fake.answers.items() if "unidiff=true" in p]
        rename = dict(reviewed["diffs"][1], renamed_file=True, new_path="moved.py", diff="", too_large=False)
        self.assertIn(b"rename from", vd.gitlab_diff([rename]))
        for value in (None, False, 0, [], {}):
            with self.subTest(diff=value), self.assertRaises(vd.Malformed):
                vd.gitlab_diff([dict(rename, diff=value)])

    def test_an_absent_merge_commit_sha_is_not_a_fast_forward(self):
        # GitLab always sends both SHAs, null for none: an absent key is malformed even where every
        # commit has green CI, so the head is never verified against itself. Null stays a fast-forward.
        self.load("merge_commit")
        green = json.dumps(self.fake.body("/pipelines")).encode()
        self.fake.overrides = {"/pipelines": lambda req: Response(200, green)}
        del self.mr["merge_commit_sha"]
        code, doc = self.run_vd("--allow-bot-merge")
        self.assertEqual((code, doc["verdict"]), (4, "pending"), json.dumps(doc, indent=1))
        self.assertIn("merge_commit_sha is not a full SHA", json.dumps(doc))
        self.load("fast_forward")
        self.assertIsNone(self.mr["merge_commit_sha"])
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))

    def test_an_empty_diff_is_complete_only_with_both_size_flags_false(self):
        # B2: a pure rename's empty diff is the whole change only where GitLab says, with the booleans
        # false, that it neither found the file too large nor collapsed it. Beside an empty diff, either
        # flag absent, null or of another type leaves the file without an identity.
        self.load("merge_commit")
        reviewed, _ = [x["body"] for p, x in self.fake.answers.items() if "unidiff=true" in p]
        rename = dict(reviewed["diffs"][1], renamed_file=True, new_path="moved.py", diff="", too_large=False, collapsed=False)
        self.assertIn(b"rename from", vd.gitlab_diff([rename]))
        for flag in ("too_large", "collapsed"):
            for value in ("absent", None, 0, "", [], {}, True):
                broken = {k: v for k, v in rename.items() if k != flag} if value == "absent" else dict(rename, **{flag: value})
                with self.subTest(flag=flag, value=value), self.assertRaises((ValueError, vd.Malformed)):
                    vd.gitlab_diff([broken])
        # beside a diff with hunks an older server's missing collapsed is fine
        edit = {k: v for k, v in reviewed["diffs"][0].items() if k != "collapsed"}
        self.assertTrue(vd.gitlab_diff([edit]))

    def test_a_file_mode_is_octal_text(self):
        # B3: the mode builds the header the identity hashes, so 100644 and "100644" must not read alike
        self.load("merge_commit")
        reviewed, _ = [x["body"] for p, x in self.fake.answers.items() if "unidiff=true" in p]
        added = next(d for d in reviewed["diffs"] if d["new_file"])
        self.assertIn(b"new file mode 100644", vd.gitlab_diff([added]))
        for field in ("a_mode", "b_mode"):
            for value in (100644, None, True, "", "10064x", []):
                with self.subTest(field=field, value=value), self.assertRaises(vd.Malformed):
                    vd.gitlab_diff([dict(added, **{field: value})])
            with self.subTest(field=field, value="absent"), self.assertRaises(vd.Malformed):
                vd.gitlab_diff([{k: v for k, v in added.items() if k != field}])

    def test_a_merged_request_names_its_merger_in_one_of_two_fields(self):
        # merge_user came beside the deprecated merged_by, so either may be absent; both absent on a
        # merged request is malformed, never "no merger"
        self.load("merge_commit")
        del self.mr["merged_by"]
        code, doc = self.run_vd("--allow-bot-merge")
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        del self.mr["merge_user"]
        code, doc = self.run_vd("--allow-bot-merge")
        self.assertEqual((code, doc["verdict"]), (4, "pending"), json.dumps(doc, indent=1))
        self.assertIn("neither merge_user nor merged_by", json.dumps(doc))

    def test_a_merger_username_that_is_not_text_is_no_account(self):
        # the external review's reproduction: the fast-forward request, its merger listed with
        # --bot-account, and only merge_user.username changed by a JSON-escaped lone surrogate
        self.load("fast_forward")
        code, doc = self.run_vd("--bot-account", "maintainer")
        self.assertEqual((code, self.check(doc, "merge")["account_type"]), (3, "Bot"))
        self.mr["merge_user"]["username"] += "\ud800"
        for args in (["--bot-account", "maintainer"], [], ["--allow-bot-merge"]):
            with self.subTest(args=args):
                code, doc = self.run_vd(*args)
                self.assertEqual((code, doc["verdict"]), (4, "pending"), json.dumps(doc, indent=1))
                merge = self.check(doc, "merge")
                self.assertEqual((merge["status"], merge["account_type"]), ("pending", "unreadable"))

    def test_without_a_bot_flag_the_merger_is_not_taken_for_a_person(self):
        # the flag is on the user record only, and it needs a token: without it, the account is unknown
        self.load("fast_forward")
        user = self.mr["merge_user"]["id"]
        for name, answer in {"no flag": lambda req: Response(200, json.dumps({"id": user, "username": "maintainer"}).encode()),
                             "no record": lambda req: (_ for _ in ()).throw(
                                 urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}")))}.items():
            with self.subTest(name):
                self.fake.overrides = {f"/users/{user}": answer}
                code, doc = self.run_vd()
                self.assertEqual(code, 3)
                merge = self.check(doc, "merge")
                self.assertEqual((merge["account_type"], merge["status"]), ("unknown", "failed"))

    def test_fast_forward_is_its_own_merged_commit(self):
        # no merge commit: the head is what landed, so no compare is needed for the trees
        self.load("fast_forward")
        self.assertIsNone(self.mr["merge_commit_sha"])
        self.run_vd()
        self.assertFalse(any("/compare" in p for p in self.paths()), self.paths())

    def test_requests_are_read_only_with_the_token_in_a_bearer_header(self):
        self.load("merge_commit")
        self.run_vd("--allow-bot-merge")
        self.assertEqual({r["method"] for r in self.fake.requests}, {"GET"})
        self.assertEqual({r["headers"].get("Authorization") for r in self.fake.requests}, {f"Bearer {TOKEN}"})
        self.assertTrue(all(TOKEN not in r["url"] for r in self.fake.requests))
        self.assertTrue(all(r["url"].startswith(GITLAB_API + "/") for r in self.fake.requests), "only the API host")
        self.assertTrue(all(p.startswith((GITLAB_PROJECT + "/", "/users/")) for p in self.paths()))

    def test_only_the_latest_target_branch_push_pipeline_counts(self):
        self.load("fast_forward")
        self.run_vd()
        [ci] = [r["url"] for r in self.fake.requests if "/pipelines" in r["url"]]
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(ci).query)
        self.assertEqual((query["ref"], query["source"], query["sort"]), ([self.mr["target_branch"]], ["push"], ["desc"]))
        pipelines = self.fake.body("/pipelines")
        self.assertEqual(len(pipelines), 1, "the branch pipeline on the same commit is not listed")
        for status, (code, result) in {"failed": (3, "failed"), "canceled": (3, "failed"), "running": (4, "pending"),
                                       "manual": (4, "pending"), "canceling": (4, "pending"),
                                       "skipped": (3, "failed")}.items():
            with self.subTest(status):
                older = {**pipelines[0], "id": 1, "status": "failed"}  # an earlier run: only the latest counts
                latest = {**pipelines[0], "status": status}
                self.fake.overrides = {"/pipelines": lambda req, body=[latest, older]: Response(200, json.dumps(body).encode())}
                got, doc = self.run_vd()
                ci = self.check(doc, "post_merge_ci")
                self.assertEqual((got, [r["result"] for r in ci["runs"]]), (code, [result]))
        self.fake.overrides = {"/pipelines": lambda req: Response(200, b"[]")}
        code, doc = self.run_vd()
        self.assertEqual((code, self.check(doc, "post_merge_ci")["status"]), (4, "pending"))

    def test_system_notes_are_skipped_and_reviews_link_to_their_note(self):
        self.load("squash")
        notes = self.fake.body("/merge_requests/2/notes")
        self.assertTrue(any(n["system"] for n in notes), "the recording has a system note")
        code, doc = self.run_vd("--allow-bot-merge")
        review = {r["review"]: r for r in self.check(doc, "reviewed_head")["reviews"]}["external"]
        [note] = [n for n in notes if not n["system"]]
        self.assertEqual(review["url"], f"{self.mr['web_url']}#note_{note['id']}")
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(next(r["url"] for r in self.fake.requests if "/notes" in r["url"])).query)
        self.assertEqual((query["sort"], query["order_by"]), (["asc"], ["created_at"]))

    def fast_forward_of_an_earlier_review(self):
        """The fast-forward request, reviewed only at an earlier head, with two commits: the trees differ."""
        self.load("fast_forward")
        head, earlier = self.mr["sha"], "e" * 40
        self.fake.body(f"/repository/commits/{head}")["parent_ids"] = ["c" * 40]
        note = self.fake.body("/merge_requests/3/notes")[0]
        note["body"] = note["body"].replace(head, earlier)
        change = {"compare_timeout": False, "diffs": [{"old_path": "README.md", "new_path": "README.md", "a_mode": "100644",
                                                       "b_mode": "100644", "diff": "@@ -1 +1 @@\n-a\n+b\n", "too_large": False,
                                                       "new_file": False, "renamed_file": False, "deleted_file": False,
                                                       "collapsed": False}]}
        self.fake.overrides = {"/repository/compare": lambda req: Response(200, json.dumps(change).encode())}
        return head, earlier

    def test_a_fast_forward_of_the_reviewed_head_needs_no_base(self):
        self.load("fast_forward")
        self.mr["diff_refs"] = None
        code, doc = self.run_vd()
        self.assertEqual((code, self.check(doc, "tree_equality")["rule"]), (0, "tree_equality"))

    def test_a_fast_forward_without_a_base_is_not_compared_from_its_first_parent(self):
        for name, edit in {"no diff_refs": lambda mr: mr.update(diff_refs=None),
                           "merge commit is the head": lambda mr: mr.update(merge_commit_sha=mr["sha"], diff_refs=None)}.items():
            with self.subTest(name):
                self.fast_forward_of_an_earlier_review()
                edit(self.mr)
                code, doc = self.run_vd()
                same = self.check(doc, "tree_equality")
                self.assertEqual((code, same["status"]), (3, "failed"))
                self.assertIn("which base the fast-forward started from", same["detail"])
                self.assertEqual(self.check(doc, "merge")["merged_as"], "fast-forward")
                self.assertFalse(any("/compare" in r["url"] for r in self.fake.requests), "never from the first parent")

    def test_an_abbreviated_earlier_head_is_found_among_the_versions(self):
        # GitLab keeps a version per push, a force-push included: an earlier head named by a short
        # SHA is expanded from them (#73)
        head, earlier = self.fast_forward_of_an_earlier_review()
        note = self.fake.body("/merge_requests/3/notes")[0]
        note["body"] = note["body"].replace(earlier, earlier[:8])
        code, doc = self.run_vd()  # no versions list: nothing to expand from
        self.assertEqual(code, 3)
        self.assertIn("keeps no list of a pull request's past heads", self.check(doc, "tree_equality")["detail"])
        versions = [{"id": 2, "head_commit_sha": head}]
        commits = []
        self.fake.overrides["/merge_requests/3/versions"] = lambda req: Response(200, json.dumps(versions).encode())
        self.fake.overrides["/merge_requests/3/commits"] = lambda req: Response(200, json.dumps(commits).encode())
        code, doc = self.run_vd()
        self.assertIn("matches no head", self.check(doc, "tree_equality")["detail"])
        commits.append({"id": earlier})  # only among the commits: a commit, never a pushed head
        code, doc = self.run_vd()
        self.assertIn("matches no head", self.check(doc, "tree_equality")["detail"])
        self.fake.overrides["/merge_requests/3/versions"] = lambda req: (_ for _ in ()).throw(
            urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, io.BytesIO(b"")))
        code, doc = self.run_vd()  # the heads cannot be read now: pending, not failed
        same = self.check(doc, "tree_equality")
        self.assertEqual((code, same["status"]), (4, "pending"))
        self.assertIn("heads could not be read", same["detail"])
        self.fake.overrides["/merge_requests/3/versions"] = lambda req: Response(200, json.dumps(versions).encode())
        commits.clear()
        versions.insert(0, {"id": 1, "head_commit_sha": earlier})
        self.fake.requests.clear()
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        compares = [urllib.parse.parse_qs(urllib.parse.urlsplit(r["url"]).query) for r in self.fake.requests if "/compare" in r["url"]]
        self.assertIn([earlier], [q["to"] for q in compares], "compared by the full SHA")
        # a commit made to share the abbreviation, with the reviewed head pushed away: the versions
        # still hold that head, so the short SHA is ambiguous, never the twin's
        twin = earlier[:8] + "1" * 32
        commits.append({"id": twin})  # a twin among the commits makes the abbreviation ambiguous
        code, doc = self.run_vd()
        self.assertEqual(code, 3)
        self.assertIn("matches more than one commit", self.check(doc, "tree_equality")["detail"])

    def test_a_short_sha_at_the_final_head_counts_when_the_versions_make_it_unique(self):
        self.load("fast_forward")
        head = self.mr["sha"]
        note = self.fake.body("/merge_requests/3/notes")[0]
        note["body"] = note["body"].replace(head, head[:8])
        def external(doc):
            return {r["review"]: r for r in self.check(doc, "reviewed_head")["reviews"]}["external"]
        code, doc = self.run_vd()  # no versions list: a review of the head that cannot count
        self.assertEqual((code, external(doc)["status"]), (3, "not_ready"))
        self.assertIn("abbreviated SHA", external(doc)["detail"])
        versions, commits = [{"id": 1, "head_commit_sha": head}], [{"id": head}]
        self.fake.overrides["/merge_requests/3/versions"] = lambda req: Response(200, json.dumps(versions).encode())
        self.fake.overrides["/merge_requests/3/commits"] = lambda req: Response(200, json.dumps(commits).encode())
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        self.assertEqual((external(doc)["status"], external(doc)["at_final_head"]), ("ready", True))
        versions.insert(0, {"id": 0, "head_commit_sha": head[:8] + "2" * 32})  # the reviewed head, pushed away
        code, doc = self.run_vd()
        self.assertEqual((code, external(doc)["status"]), (3, "not_ready"), "the head is not the only commit with that abbreviation")
        self.fake.overrides["/merge_requests/3/versions"] = lambda req: (_ for _ in ()).throw(
            urllib.error.HTTPError(req.full_url, 503, "Service Unavailable", {}, io.BytesIO(b"")))
        code, doc = self.run_vd()  # the heads cannot be read now: pending (retry), every check still reported
        self.assertEqual((code, external(doc)["status"], self.check(doc, "reviewed_head")["status"]), (4, "pending", "pending"),
                         "the unsatisfiable local review is not needed for --required-reviews 1")
        self.assertIn("could not be read now", external(doc)["detail"])
        code, doc = self.run_vd("--required-reviews", "2", "--review-author", "local=maintainer")
        self.assertEqual((code, self.check(doc, "reviewed_head")["status"]), (3, "failed"),
                         "a pending review that cannot make up the count is no reason to wait")
        note["body"] = note["body"].replace("READY_FOR_HUMAN_MERGE", "RETURN_TO_IMPLEMENTATION")
        code, doc = self.run_vd()  # a retry cannot make it READY: failed, not pending
        self.assertEqual((code, external(doc)["status"]), (3, "not_ready"))
        self.assertNotIn("detail", external(doc), "the opt-in would not change a RETURN_TO_IMPLEMENTATION")
        self.assertEqual([c["name"] for c in doc["checks"]], ["reviewed_head", "merge", "tree_equality", "post_merge_ci"])

    def test_a_system_note_never_counts_as_a_review(self):
        # GitLab writes system notes itself; one shaped like a review is still not a review
        self.load("fast_forward")
        notes = self.fake.body("/merge_requests/3/notes")
        notes[0]["system"] = True
        code, doc = self.run_vd()
        self.assertEqual(code, 3)
        self.assertEqual({r["review"]: r["status"] for r in self.check(doc, "reviewed_head")["reviews"]}["external"], "missing")

    def test_a_system_flag_that_is_not_a_boolean_makes_the_reviews_pending(self):
        # a note is dropped as a system note only when the flag is true; "false" as text is neither
        self.load("fast_forward")
        self.fake.body("/merge_requests/3/notes")[0]["system"] = "false"
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (4, "pending"), json.dumps(doc))
        reviewed = self.check(doc, "reviewed_head")
        self.assertEqual(reviewed["status"], "pending")
        self.assertIn("system flag", reviewed["detail"])

    def test_a_fast_forward_compares_from_the_requests_base(self):
        # a review of an earlier head, then a fast-forward of a request with two commits: the
        # merged change starts at the request's base, not at the head's first parent
        head, earlier = self.fast_forward_of_an_earlier_review()
        base = self.mr["diff_refs"]["base_sha"]
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        same = self.check(doc, "tree_equality")
        self.assertEqual((same["rule"], same["base_parent_sha"]), ("patch_identity", base))
        compares = [urllib.parse.parse_qs(urllib.parse.urlsplit(r["url"]).query) for r in self.fake.requests if "/compare" in r["url"]]
        self.assertEqual([(q["from"], q["to"]) for q in compares], [([base], [earlier]), ([base], [head])])

    def test_a_note_edited_after_the_merge_does_not_count(self):
        # observed: editing a note moves updated_at and keeps created_at
        self.load("fast_forward")
        notes = self.fake.body("/merge_requests/3/notes")
        notes[0]["updated_at"] = "2027-01-01T00:00:00.000Z"
        code, doc = self.run_vd()
        self.assertEqual(code, 3)
        self.assertIn("edited after the merge", [i["reason"] for i in self.check(doc, "reviewed_head")["ignored"]])

    def test_without_an_allowlist_the_reviews_cannot_be_satisfied(self):
        self.load("fast_forward")
        out = io.StringIO()
        vd.main(["--pr", f"https://gitlab.example.org/acme/widgets/-/merge_requests/3", "--required-reviews", "1"],
                env={"GITLAB_TOKEN_FILE": str(self.token_file)}, stdout=out, opener=self.fake)
        reviews = self.check(json.loads(out.getvalue()), "reviewed_head")["reviews"]
        self.assertEqual({r["status"] for r in reviews}, {"unsatisfiable"})
        self.assertTrue(all("allowlist is required on GitLab" in r["detail"] for r in reviews))

    def test_an_older_gitlab_names_the_merger_in_merged_by(self):
        self.load("fast_forward")
        self.mr["merged_by"], self.mr["merge_user"] = self.mr["merge_user"], None
        code, doc = self.run_vd()
        self.assertEqual((code, self.check(doc, "merge")["merged_by"]), (0, "maintainer"))

    def test_open_and_closed_requests(self):
        for state, (code, verdict) in {"opened": (4, "pending"), "locked": (4, "pending"),
                                       "closed": (3, "not_confirmed")}.items():
            with self.subTest(state):
                self.load("fast_forward")
                self.mr.update(state=state, merged_at=None, merge_user=None, merged_by=None)
                got, doc = self.run_vd()
                self.assertEqual((got, doc["verdict"]), (code, verdict))

    def base_moved(self):
        """The merge commit request, as if the target had moved after the review: a straight
        compare of the head and the merge commit lists a change, so the trees differ."""
        self.load("merge_commit")
        straight = next(x for p, x in self.fake.answers.items() if "straight=true" in p)
        straight["body"]["diffs"] = [{"old_path": "other.txt", "new_path": "other.txt", "a_mode": "100644", "b_mode": "100644",
                                      "new_file": False, "renamed_file": False, "deleted_file": False,
                                      "too_large": False, "collapsed": False, "diff": "@@ -1 +1 @@\n-a\n+b\n"}]
        return [x["body"] for p, x in self.fake.answers.items() if "unidiff=true" in p]

    def test_the_patch_identity_carries_a_review_over_a_moved_base(self):
        self.base_moved()
        code, doc = self.run_vd("--allow-bot-merge")
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))
        same = self.check(doc, "tree_equality")
        self.assertEqual((same["status"], same["rule"]), ("passed", "patch_identity"))
        self.assertEqual(same["base_parent_sha"], self.mr["diff_refs"]["base_sha"])
        self.assertEqual(same["patch_identity"]["files"], 7)

    def test_a_merged_change_that_is_not_the_reviewed_one_fails(self):
        reviewed, merged = self.base_moved()
        merged["diffs"][0]["diff"] += "+unreviewed\n"
        code, doc = self.run_vd("--allow-bot-merge")
        self.assertEqual((code, self.check(doc, "tree_equality")["status"]), (3, "failed"))

    def test_a_change_without_a_text_diff_has_no_identity(self):
        cases = {"binary": ("Binary files a/x and b/x differ\n", "binary file"),  # GitLab writes git's line
                 "no text": ("", "no text diff"),
                 "bytes replaced": ("@@ -1 +1 @@\n-a\n+caf\ufffd\n", "bytes replaced")}
        for name, (text, why) in cases.items():
            with self.subTest(name):
                reviewed, merged = self.base_moved()
                merged["diffs"][0]["diff"] = text
                code, doc = self.run_vd("--allow-bot-merge")
                same = self.check(doc, "tree_equality")
                self.assertEqual((code, same["status"]), (3, "failed"))
                self.assertIn(why, same["detail"])

    def test_a_change_past_the_diff_limits_fails_and_is_not_retried(self):
        # compare_timeout is GitLab's overflow flag: lasting, so failed, never pending
        reviewed, merged = self.base_moved()
        for body in [x["body"] for p, x in self.fake.answers.items() if "/compare" in p]:
            body["compare_timeout"] = True
        code, doc = self.run_vd("--allow-bot-merge")
        same = self.check(doc, "tree_equality")
        self.assertEqual((code, doc["verdict"], same["status"]), (3, "not_confirmed", "failed"))
        self.assertIn("diff limits", same["detail"])
        self.assertEqual(self.check(doc, "post_merge_ci")["status"], "passed", "the other checks still report")

    def test_the_rebuilt_diff_has_the_identity_of_the_raw_diff(self):
        # GitLab's compare entries carry the hunks without git's header lines; rebuilt, they hash
        # like the merge request's raw diff (GET .../raw_diffs, recorded with the same placeholders)
        self.load("merge_commit")
        reviewed, _ = [x["body"] for p, x in self.fake.answers.items() if "unidiff=true" in p]
        raw = (GITLAB / "merge_commit_raw.diff").read_bytes()
        self.assertEqual(vd.patch_identity(vd.gitlab_diff(reviewed["diffs"])), vd.patch_identity(raw))
        moved = [dict(d, old_path="a/" + d["old_path"], new_path="a/" + d["new_path"]) for d in reviewed["diffs"]]
        self.assertNotEqual(vd.patch_identity(vd.gitlab_diff(moved)), vd.patch_identity(raw))
        mode = [dict(reviewed["diffs"][1], b_mode="100755")]
        self.assertIn(b"old mode 100644\nnew mode 100755", vd.gitlab_diff(mode))
        rename = [dict(reviewed["diffs"][1], renamed_file=True, new_path="moved.py", diff="")]
        self.assertIn(b"rename from", vd.gitlab_diff(rename), "a pure rename has an identity")
        before_18_4 = [{k: v for k, v in rename[0].items() if k not in ("too_large", "collapsed")}]
        with self.assertRaises(ValueError, msg="without too_large, a renamed large file looks like a pure rename"):
            vd.gitlab_diff(before_18_4)
        for broken in (dict(reviewed["diffs"][1], collapsed=True), dict(reviewed["diffs"][1], diff=""),
                       dict(rename[0], too_large=True)):  # a renamed file whose large change GitLab left out
            with self.assertRaises(ValueError):
                vd.gitlab_diff([broken])
        # deleting a file and emptying it differ only in the mode line
        hunk = "@@ -1 +0,0 @@\n-a\n"
        common = {"old_path": "f", "new_path": "f", "a_mode": "100644", "diff": hunk, "too_large": False,
                  "new_file": False, "renamed_file": False, "deleted_file": False, "collapsed": False}
        deleted = vd.gitlab_diff([dict(common, b_mode="0", deleted_file=True)])
        emptied = vd.gitlab_diff([dict(common, b_mode="100644")])
        self.assertIn(b"deleted file mode 100644", deleted)
        self.assertNotEqual(vd.patch_identity(deleted), vd.patch_identity(emptied))

    def test_paths_are_quoted_as_git_quotes_them(self):
        # A path with a newline must not carry a header line of its own: unquoted, "x\nindex A" and
        # "x\nindex B" would put an index line (dropped by the identity) in the diff, so edits to two
        # different files would hash alike; and a binary file's notice must never be cut off by a path
        # holding "\n@@". Such a path, or one with replaced bytes, has no identity at all.
        def entry(path):
            return {"old_path": path, "new_path": path, "a_mode": "100644", "b_mode": "100644",
                    "new_file": False, "renamed_file": False, "deleted_file": False,
                    "too_large": False, "collapsed": False,
                    "diff": f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-a\n+b\n"}
        binary = dict(entry("x\n@@ y"), diff="Binary files a/x\n@@ y and b/x\n@@ y differ\n")
        headers_only = dict(entry("x"), diff="--- a/x\n+++ b/x\n", too_large=False)  # text, but no hunk
        for broken in (entry("x\nindex A"), entry("tab\there"), entry("del\x7f"), entry("caf\ufffd"), binary,
                       dict(entry("ok"), old_path="was\nhere", renamed_file=True), headers_only):
            with self.subTest(path=broken["old_path"]), self.assertRaises(ValueError):
                vd.gitlab_diff([broken])
        # git's own form (core.quotePath): octal bytes past ASCII, C escapes, plain paths unquoted
        self.assertEqual(vd.git_path("a/", "caf\u00e9.txt"), '"a/caf\\303\\251.txt"')
        self.assertEqual(vd.git_path("", 'say "hi"\\'), '"say \\"hi\\"\\\\"')
        self.assertEqual(vd.git_path("a/", "docs/a b (c).py"), "a/docs/a b (c).py")
        renamed = dict(entry('new "name"'), old_path="old", renamed_file=True)
        self.assertIn(b'rename to "new \\"name\\""', vd.gitlab_diff([renamed]))
        self.assertTrue(vd.gitlab_diff([entry("caf\u00e9.txt")]).startswith(b'diff --git "a/caf\\303\\251.txt"'))

    def test_references(self):
        api = "https://gitlab.example.org/api/v4"
        self.assertEqual(vd.parse_ref("https://gitlab.example.org/acme/widgets/-/merge_requests/3", None, None, None),
                         ("gitlab", api, "acme", "widgets", 3))
        self.assertEqual(vd.parse_ref("https://gitlab.example.org/acme/team/widgets/-/merge_requests/3/diffs?x=1", None, None, None),
                         ("gitlab", api, "acme/team", "widgets", 3))
        self.assertEqual(vd.parse_ref("acme/team/widgets!5", None, "gitlab", api), ("gitlab", api, "acme/team", "widgets", 5))
        self.assertEqual(vd.parse_ref("https://host.example/git/acme/widgets/-/merge_requests/3", None, None,
                                      "https://host.example/git/api/v4"),
                         ("gitlab", "https://host.example/git/api/v4", "acme", "widgets", 3), "a relative URL root")
        for bad, forge in (("acme/team/widgets#5", None), ("https://gitlab.example.org/acme/widgets/-/merge_requests/3", "github"),
                           ("acme/widgets!5", "github"), ("acme/widgets!5", None), ("acme/widgets#5", "gitlab")):
            with self.subTest(bad), self.assertRaises(vd.UsageError):
                vd.parse_ref(bad, None, forge, None)
        forge = vd.GitLabForge(None, "gitlab", api, "acme/team", "widgets")
        self.assertEqual(forge.repo_path, "/projects/acme%2Fteam%2Fwidgets")
        out = io.StringIO()
        code = vd.main(["--pr", "acme/widgets!5", "--forge", "gitlab"], env={"GITLAB_TOKEN_FILE": str(self.token_file)}, stdout=out)
        self.assertEqual(code, 2)
        self.assertIn("--api-base is required for GitLab without a merge request URL", json.loads(out.getvalue())["error"]["message"])


class GitLabRepair(unittest.TestCase):
    """--ci-repaired-by on GitLab, on the recorded merge commit: its pipeline is made red, and LATER
    is the merge commit of merge request 2 into the same target branch. GitLab answers the ancestry
    (its merge base), the merge request (the merge requests of a commit) and the pipeline."""

    def setUp(self):
        self.case = GitLab()
        self.case.setUp()
        self.mr = self.case.load("merge_commit")
        self.merged = self.mr["merge_commit_sha"]
        self.pipeline = self.case.fake.body(f"/pipelines?sha={self.merged}")[0]

    def tearDown(self):
        self.case.tearDown()

    def serve(self, merge_base=None, requests=None, pipelines=None):
        answer = lambda body: (lambda req: Response(200, json.dumps(body).encode()))
        later_mr = {"iid": 2, "state": "merged", "merge_commit_sha": LATER, "squash_commit_sha": None, "sha": "f" * 40,
                    "target_branch": self.mr["target_branch"], "web_url": self.mr["web_url"][:-1] + "2"}
        green = {**self.pipeline, "id": 9002, "sha": LATER, "web_url": self.pipeline["web_url"][:-4] + "9002"}
        self.case.fake.overrides = {
            f"/pipelines?sha={self.merged}": answer([{**self.pipeline, "status": "failed"}]),
            f"/repository/commits/{LATER}/merge_requests": answer([later_mr] if requests is None else requests(later_mr)),
            f"/repository/commits/{LATER}": answer({"id": LATER, "web_url": "https://gitlab.example.org/acme/widgets/-/commit/" + LATER,
                                                    "parent_ids": [self.merged]}),
            "/repository/merge_base": answer({"id": self.merged if merge_base is None else merge_base}),
            f"/pipelines?sha={LATER}": answer([green] if pipelines is None else pipelines(green)),
        }
        return green

    def run_vd(self, *extra):
        return self.case.run_vd("--allow-bot-merge", *extra)

    def test_a_later_green_merge_commit_repairs_the_pipeline(self):
        green = self.serve()
        code, doc = self.run_vd("--ci-repaired-by", LATER)
        self.assertEqual((code, doc["verdict"]), (0, "confirmed_after_repair"), json.dumps(doc, indent=1))
        ci = self.case.check(doc, "post_merge_ci")
        self.assertEqual((ci["status"], [r["result"] for r in ci["runs"]]), ("repaired", ["failed"]))
        self.assertEqual((ci["repaired_by"]["status"], ci["repaired_by"]["pull_request"]["number"]), ("passed", 2))
        self.assertEqual([e for e in doc["evidence"] if e["kind"].startswith("post_merge_ci")],
                         [{"kind": "post_merge_ci_repaired", "ref": green["web_url"]}])
        asked = [urllib.parse.unquote(r["url"]) for r in self.case.fake.requests]
        self.assertTrue(any(f"/repository/merge_base?refs[]={self.merged}&refs[]={LATER}" in u for u in asked))

    def test_a_pipeline_status_gitlab_does_not_document_is_pending_and_never_repaired(self):
        # only the merge commit's pipeline is malformed, and the later one is green: no failure GitLab
        # reported, so check 4 is pending and the later commit repairs nothing
        for status in (None, "unknown_state"):
            with self.subTest(status=status):
                self.serve()
                body = json.dumps([{**self.pipeline, "status": status}]).encode()
                self.case.fake.overrides[f"/pipelines?sha={self.merged}"] = lambda req, body=body: Response(200, body)
                code, doc = self.run_vd("--ci-repaired-by", LATER)
                ci = self.case.check(doc, "post_merge_ci")
                self.assertEqual((code, doc["verdict"], ci["status"], ci["repaired_by"]["status"]),
                                 (4, "pending", "pending", "not used"), json.dumps(doc, indent=1))
                self.assertNotIn("evidence", doc)

    def test_without_the_flag_a_red_pipeline_stays_not_confirmed(self):
        self.serve()
        code, doc = self.run_vd()
        self.assertEqual((code, doc["verdict"], self.case.check(doc, "post_merge_ci")["status"]), (3, "not_confirmed", "failed"))
        self.assertNotIn("evidence", doc)

    def assert_refused(self, words, **serve):
        self.serve(**serve)
        code, doc = self.run_vd("--ci-repaired-by", LATER)
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"), json.dumps(doc, indent=1))
        rep = self.case.check(doc, "post_merge_ci")["repaired_by"]
        self.assertEqual(rep["status"], "failed")
        self.assertIn(words, rep["detail"])
        self.assertNotIn("evidence", doc)

    def test_a_commit_that_does_not_descend_from_the_merge_commit(self):
        self.assert_refused("does not descend from the merge commit", merge_base="a" * 40)

    def test_a_commit_that_is_no_merge_requests_merged_commit(self):
        cases = {"none": lambda mr: [], "a commit inside it": lambda mr: [{**mr, "merge_commit_sha": "d" * 40}],
                 "still open": lambda mr: [{**mr, "state": "opened"}], "this one": lambda mr: [{**mr, "iid": self.mr["iid"]}],
                 "another target": lambda mr: [{**mr, "target_branch": "release"}]}
        for name, requests in cases.items():
            with self.subTest(name):
                self.assert_refused("is not the merge commit of another merged pull request", requests=requests)

    def test_only_a_present_value_of_the_expected_type_is_evidence(self):
        cases = {"the merge base has no id": ({"merge_base": {}}, "does not descend"),
                 "the merge base id is a number": ({"merge_base": {"id": 7}}, "does not descend"),
                 "the merge base is a list": ({"merge_base": []}, "does not descend"),
                 "the iid is a string": ({"requests": lambda mr: [{**mr, "iid": "2"}]}, "is not the merge commit of another"),
                 "no iid": ({"requests": lambda mr: [{k: v for k, v in mr.items() if k != "iid"}]}, "is not the merge commit of another"),
                 "no target branch": ({"requests": lambda mr: [{**mr, "target_branch": None}]}, "is not the merge commit of another"),
                 "no web URL": ({"requests": lambda mr: [{**mr, "web_url": None}]}, "is not the merge commit of another"),
                 "the listing holds a string": ({"requests": lambda mr: ["2"]}, "is not the merge commit of another"),
                 "the pipeline's URL is a number": ({"pipelines": lambda p: [{**p, "web_url": 7}]}, "lacks a status or URL as strings"),
                 "the pipeline's URL is false": ({"pipelines": lambda p: [{**p, "web_url": False}]}, "lacks a status or URL as strings"),
                 "the pipeline's status is null": ({"pipelines": lambda p: [{**p, "status": None}]}, "lacks a status or URL as strings"),
                 "the pipeline's URL does not encode": ({"pipelines": lambda p: [{**p, "web_url": p["web_url"] + "\ud800"}]},
                                                        "lacks a status or URL as strings"),
                 "the pipeline listing holds a string": ({"pipelines": lambda p: ["pipeline"]}, "is not a list of objects")}
        for name, (serve, words) in cases.items():
            with self.subTest(name):
                merge_base = serve.pop("merge_base", None)
                self.serve(**serve)
                if merge_base is not None:
                    self.case.fake.overrides["/repository/merge_base"] = lambda req, b=merge_base: Response(200, json.dumps(b).encode())
                code, doc = self.run_vd("--ci-repaired-by", LATER)
                self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"), name)
                self.assertIn(words, self.case.check(doc, "post_merge_ci")["repaired_by"]["detail"])

    def test_the_pipeline_is_matched_by_its_role_not_its_name(self):
        """GitLab's one result is the latest push pipeline for the target branch; its name is not compared."""
        for name in (None, "another pipeline"):
            with self.subTest(name):
                self.serve(pipelines=lambda p, n=name: [{**p, "name": n}])
                code, doc = self.run_vd("--ci-repaired-by", LATER)
                self.assertEqual((code, doc["verdict"]), (0, "confirmed_after_repair"), json.dumps(doc, indent=1))
        self.assertIsNone(self.pipeline.get("name"), "the recorded pipelines carry no name")
        # a named pipeline that failed is repaired by the later commit's pipeline, named or not
        self.serve(pipelines=lambda p: [{**p, "name": None}])
        self.case.fake.overrides[f"/pipelines?sha={self.merged}"] = (
            lambda req: Response(200, json.dumps([{**self.pipeline, "status": "failed", "name": "release"}]).encode()))
        code, doc = self.run_vd("--ci-repaired-by", LATER)
        self.assertEqual((code, doc["verdict"]), (0, "confirmed_after_repair"), json.dumps(doc, indent=1))
        self.assertEqual(self.case.check(doc, "post_merge_ci")["repaired_by"]["failed_on_merge_commit"], ["release"])

    def test_a_commit_answer_that_is_not_an_object_refuses(self):
        self.serve()
        self.case.fake.overrides[f"/repository/commits/{LATER}"] = lambda req: Response(200, b"[]")
        code, doc = self.run_vd("--ci-repaired-by", LATER)
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        ci = self.case.check(doc, "post_merge_ci")
        self.assertEqual(ci["repaired_by"]["detail"], "AttributeError while reading the commit")
        self.assertEqual([r["result"] for r in ci["runs"]], ["failed"])
        self.assertNotIn("evidence", doc)

    def test_the_later_pipelines_not_found(self):
        self.serve()
        self.case.fake.overrides[f"/pipelines?sha={LATER}"] = lambda req: (_ for _ in ()).throw(
            urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}")))
        code, doc = self.run_vd("--ci-repaired-by", LATER)
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        ci = self.case.check(doc, "post_merge_ci")
        self.assertIn("the forge answered 404 while reading the commit's CI", ci["repaired_by"]["detail"])
        self.assertTrue(ci["runs"])
        self.assertNotIn("evidence", doc)

    def test_the_merged_commit_is_read_as_check_2_reads_it(self):
        """A merge commit equal to the head with a distinct squash commit: the squash commit is the merged one."""
        both = lambda mr, merged: [{**mr, "merge_commit_sha": mr["sha"], "squash_commit_sha": merged}]
        self.serve(requests=lambda mr: both(mr, LATER))
        code, doc = self.run_vd("--ci-repaired-by", LATER)
        self.assertEqual((code, doc["verdict"]), (0, "confirmed_after_repair"), json.dumps(doc, indent=1))
        # and the head, which a merge commit equal to it would have named, is not the merged commit
        self.serve(requests=lambda mr: [{**mr, "sha": LATER, "merge_commit_sha": LATER, "squash_commit_sha": "c" * 40}])
        code, doc = self.run_vd("--ci-repaired-by", LATER)
        self.assertEqual((code, doc["verdict"]), (3, "not_confirmed"))
        self.assertIn("is not the merge commit of another", self.case.check(doc, "post_merge_ci")["repaired_by"]["detail"])

    def test_the_failed_pipeline_still_failing_or_absent(self):
        # GitLab's one result is the latest pipeline: its name is the check that failed
        cases = {"still failing": (lambda p: [{**p, "status": "failed"}], "is not green"),

                 "still running": (lambda p: [{**p, "status": "running"}], "is not green"),
                 "none": (lambda p: [], "has no CI results")}
        for name, (pipelines, words) in cases.items():
            with self.subTest(name):
                self.assert_refused(words, pipelines=pipelines)


class Times(unittest.TestCase):
    """`when` reads a time only where it ends in Z or in an offset of hours and minutes, with nothing after it,
    and only where the time read, written back in the form it was read in, is the text."""

    def test_each_forges_real_forms_still_read(self):
        utc = datetime.timezone.utc
        cases = {"2026-09-28T10:00:00Z": datetime.datetime(2026, 9, 28, 10, tzinfo=utc),  # GitHub
                 "2026-09-28T12:00:00+02:00": datetime.datetime(2026, 9, 28, 10, tzinfo=utc),  # Gitea
                 "2026-09-28T07:00:00-03:00": datetime.datetime(2026, 9, 28, 10, tzinfo=utc),  # Gitea, west of UTC
                 "2026-09-28T10:00:00.000Z": datetime.datetime(2026, 9, 28, 10, tzinfo=utc),  # GitLab
                 "2026-09-28T10:00:00.000+00:00": datetime.datetime(2026, 9, 28, 10, tzinfo=utc),  # GitLab
                 "2026-09-28T10:00:00.5Z": datetime.datetime(2026, 9, 28, 10, 0, 0, 500000, tzinfo=utc)}
        for stamp, expected in cases.items():
            with self.subTest(stamp):
                t = vd.when(stamp)
                self.assertEqual(t, expected)
                self.assertIsNotNone(t.tzinfo)

    def test_text_after_the_offset_or_no_offset_is_no_time(self):
        for stamp in ("2026-09-28T10:00:00Z:30", "2026-09-28T10:00:00+00:00:30", "2026-09-28T10:00:00ZZ",
                      "2026-09-28T10:00:00Z ", " 2026-09-28T10:00:00Z", "2026-09-28T10:00:00", "2026-09-28",
                      "2026-09-28T10:00:00+0200", "2026-09-28T10:00:00.1234567Z", "٢026-09-28T10:00:00Z",
                      "unknown", "", None, 1732445194):
            with self.subTest(stamp=stamp):
                self.assertIsNone(vd.when(stamp))

    def test_a_form_the_parser_normalises_or_forgives_is_no_time(self):
        for stamp in ("2026-09-28T10:00:00+00:60",  # the eighth return's case: read as +01:00
                      "2026-09-28T10:00:00-00:60", "2026-09-28T10:00:00+05:99", "2026-09-28T10:00:00+24:00",
                      "2026-09-28T10:00:00-00:00", "2026-09-28T24:00:00Z", "2026-09-28T23:59:60Z",
                      "2026-09-28T10:60:00Z", "2026-13-01T10:00:00Z", "2026-02-30T10:00:00Z",
                      "2026-09-28T10:00:00z", "2026-09-28t10:00:00Z", "2026-09-28 10:00:00Z"):
            with self.subTest(stamp=stamp):
                self.assertIsNone(vd.when(stamp))

    def test_the_last_offset_and_fraction_digits_still_read(self):
        utc = datetime.timezone.utc
        for stamp, expected in {"2026-09-28T10:00:00+23:59": datetime.datetime(2026, 9, 27, 10, 1, tzinfo=utc),
                                "2026-09-28T10:00:00-23:59": datetime.datetime(2026, 9, 29, 9, 59, tzinfo=utc),
                                "2026-09-28T10:00:00.120Z": datetime.datetime(2026, 9, 28, 10, 0, 0, 120000, tzinfo=utc),
                                "2026-09-28T10:00:00.123456-01:30": datetime.datetime(2026, 9, 28, 11, 30, 0, 123456, tzinfo=utc)}.items():
            with self.subTest(stamp):
                self.assertEqual(vd.when(stamp), expected)


class CredentialStore(unittest.TestCase):
    """The token's three sources, in order: the token file, Git's credential helper (a fake one,
    run by the real git), --anonymous or a usage error naming all three."""

    STORED = "stored-fixture-placeholder-token"  # what the fake helper hands out
    CFG = FORGES["gitea"]

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="verify-delivery-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.token_file = self.tmp / "token"
        self.token_file.write_text(TOKEN + "\n")
        self.fake = FakeForge("gitea")

    def env(self, host="git.example.org", **extra):
        return git_env(self.tmp, FAKE_CREDENTIAL_HOST=host, FAKE_CREDENTIAL_TOKEN=self.STORED, **extra)

    def run_vd(self, *extra, env, run=subprocess.run):
        out = io.StringIO()
        code = vd.main(["--pr", self.CFG["pr"], *self.CFG["args"], *self.CFG["authors"], *extra], env=env, stdout=out,
                       stderr=io.StringIO(), opener=self.fake, sleep=lambda s: None, run=run)
        self.assertNotIn(self.STORED, out.getvalue(), "the stored token never appears in the output")
        self.assertNotIn(TOKEN, out.getvalue())
        return code, json.loads(out.getvalue())

    def sent(self):
        return {r["headers"].get("Authorization") for r in self.fake.requests}

    def test_token_file_comes_first(self):
        code, doc = self.run_vd(env=self.env(GITEA_TOKEN_FILE=str(self.token_file)))
        self.assertEqual(code, 0, json.dumps(doc))
        self.assertEqual(self.sent(), {f"token {TOKEN}"})
        self.assertEqual(git_queries(self.tmp), [], "the credential helper is not asked when a token file is set")

    def test_credential_helper_without_a_token_file(self):
        code, doc = self.run_vd(env=self.env())
        self.assertEqual(code, 0, json.dumps(doc))
        self.assertEqual(self.sent(), {f"token {self.STORED}"})
        self.assertEqual(git_queries(self.tmp), [{"protocol": "https", "host": "git.example.org"}])

    def test_forge_user_is_asked_for(self):
        code, doc = self.run_vd("--forge-user", "reader", env=self.env())
        self.assertEqual(code, 0, json.dumps(doc))
        self.assertEqual(git_queries(self.tmp), [{"protocol": "https", "host": "git.example.org", "username": "reader"}])
        code, doc = self.run_vd("--forge-user", "someone-else", env=self.env())
        self.assertEqual((code, doc["error"]["kind"]), (2, "usage"), "no token stored under that user name")

    def test_nothing_stored_is_a_usage_error_naming_the_three_sources(self):
        for env in (self.env(host="other.example.org"), git_env(self.tmp, helper=False)):
            with self.subTest(helper="FAKE_CREDENTIAL_HOST" in env):
                code, doc = self.run_vd(env=env)
                self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))
                for source in ("credential helper", "GITEA_TOKEN_FILE", "--anonymous"):
                    self.assertIn(source, doc["error"]["message"])
                self.assertEqual(self.fake.requests, [], "nothing is sent without a token")

    def test_anonymous_and_token_env_never_ask_the_helper(self):
        code, doc = self.run_vd("--anonymous", env=self.env())
        self.assertEqual(code, 0, json.dumps(doc))
        self.assertEqual(self.sent(), {None})
        code, doc = self.run_vd("--token-env", "MY_TOKEN_FILE", env=self.env())
        self.assertEqual((code, doc["error"]["kind"]), (2, "usage"), "a named variable that is unset is an error")
        self.assertEqual(git_queries(self.tmp), [])

    def test_git_runs_once_without_a_shell_or_a_prompt(self):
        calls = []

        def run(cmd, **kw):
            calls.append((cmd, kw))
            return subprocess.CompletedProcess(cmd, 0, stdout=f"username=x\npassword={self.STORED}\n".encode(), stderr=b"")

        env = {"GIT_ASKPASS": "/usr/bin/askpass-gui", "SSH_ASKPASS": "/usr/bin/askpass-gui", "PATH": os.environ.get("PATH", "")}
        code, doc = self.run_vd(env=env, run=run)
        self.assertEqual(code, 0, json.dumps(doc))
        [(cmd, kw)] = calls
        self.assertEqual(cmd, ["git", "-c", "core.askPass=", "-c", "credential.interactive=false", "credential", "fill"])
        self.assertNotIn("shell", kw)
        self.assertEqual((kw["env"]["GIT_TERMINAL_PROMPT"], kw["env"]["GCM_INTERACTIVE"]), ("0", "never"))
        self.assertNotIn("GIT_ASKPASS", kw["env"])
        self.assertNotIn("SSH_ASKPASS", kw["env"])
        self.assertEqual(kw["input"], b"protocol=https\nhost=git.example.org\n\n")
        self.assertEqual(kw["timeout"], vd.CREDENTIAL_TIMEOUT)

    def test_a_failing_or_missing_git_is_no_token(self):
        for result in (FileNotFoundError(), subprocess.TimeoutExpired("git", 30),
                       subprocess.CompletedProcess([], 128, stdout=b"", stderr=b"fatal: could not read Username"),
                       subprocess.CompletedProcess([], 0, stdout=b"username=x\npassword=has space\n", stderr=b"")):
            def run(cmd, **kw):
                if isinstance(result, BaseException):
                    raise result
                return result
            with self.subTest(result=type(result).__name__):
                self.assertIsNone(vd.credential_token("git.example.org", None, {}, run))

    def test_credential_host_is_the_api_host(self):
        for api, host in (("https://api.github.com", "github.com"), ("https://ghe.example.org/api/v3", "ghe.example.org"),
                          ("https://git.example.org:3000/api/v1", "git.example.org:3000"),
                          ("https://gitlab.example.org/root/api/v4", "gitlab.example.org")):
            with self.subTest(api=api):
                self.assertEqual(vd.credential_host(api), host)

    def test_a_helper_of_the_checkout_never_runs(self):
        repo = self.tmp / "repo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True, env=git_env(self.tmp, helper=False))
        marker = self.tmp / "local-helper-ran"
        subprocess.run(["git", "-C", str(repo), "config", "credential.helper", f"!touch '{marker.as_posix()}'"],
                       check=True, env=git_env(self.tmp, helper=False))
        for helper in (True, False):
            with self.subTest(fake_helper=helper):
                env = self.env() if helper else git_env(self.tmp, helper=False)
                token = vd.credential_token("git.example.org", None, env,
                                            lambda cmd, **kw: subprocess.run(cmd, cwd=repo, **kw))
                self.assertEqual(token, self.STORED if helper else None)
                self.assertFalse(marker.exists(), "the checkout's own credential.helper ran")

    def test_bad_forge_user(self):
        for bad in ("", "a\nhost=evil.example.org"):
            with self.subTest(user=bad):
                code, doc = self.run_vd("--forge-user", bad, env=self.env())
                self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))
                self.assertEqual(git_queries(self.tmp), [])


class VerdictPattern(unittest.TestCase):
    """The default verdict pattern: READY_FOR_HUMAN_MERGE as the first non-blank line after VERDICT."""

    HEADER = f"[hands-bot review] reviewed at head {HEAD}\n\nBLOCKERS\n- None\n\n"

    def ready(self, body):
        return re.search(vd.DEFAULT_VERDICT, body) is not None

    def test_layouts_that_count(self):
        for name, tail in (("direct", "VERDICT\nREADY_FOR_HUMAN_MERGE\nNo blockers.\n"),
                           ("one blank line, as hands wrote it on 2026-10-27",
                            "VERDICT\n\nREADY_FOR_HUMAN_MERGE\n\nNo blockers; the observations do not block.\n"),
                           ("two blank lines, one with spaces", "VERDICT\n\n   \nREADY_FOR_HUMAN_MERGE\n"),
                           ("indented", "  VERDICT  \n\t\n  READY_FOR_HUMAN_MERGE\n")):
            for crlf in (False, True):
                body = self.HEADER + tail
                with self.subTest(name, crlf=crlf):
                    self.assertTrue(self.ready(body.replace("\n", "\r\n") if crlf else body))

    def test_layouts_that_do_not(self):
        for name, tail in (("prose first", "VERDICT\nNot ready yet.\nREADY_FOR_HUMAN_MERGE\n"),
                           ("another verdict", "VERDICT\n\nRETURN_TO_IMPLEMENTATION\n\nREADY_FOR_HUMAN_MERGE later\n"),
                           ("same line", "VERDICT READY_FOR_HUMAN_MERGE\n"),
                           ("longer word", "VERDICT\n\nREADY_FOR_HUMAN_MERGE_LATER\n")):
            with self.subTest(name):
                self.assertFalse(self.ready(self.HEADER + tail))


class DefaultReviews(unittest.TestCase):
    """Which default review a header line counts as (#89)."""

    def counts_as(self, header, before="", after=""):
        line = f"{before}{header} reviewed at head {'a' * 40}{after}\n\nVERDICT\nREADY_FOR_HUMAN_MERGE\n"
        return [name for name, pattern in vd.DEFAULT_REVIEWS if re.search(pattern, line)]

    def test_each_local_form_counts_as_the_local_review_only(self):
        for level in ("high", "max", "ultra"):
            self.assertEqual(self.counts_as(f"[oh-code-review ({level}) review]"), ["local"])
            self.assertEqual(self.counts_as(f"[oh-code-review {level}]"), ["local"])
        self.assertEqual(self.counts_as("[oh-code-review review]"), ["local"])

    def test_a_lower_level_or_another_shape_counts_as_neither(self):
        for header in ("[oh-code-review medium]", "[oh-code-review (low) review]", "[oh-code-review]",
                       "[oh-code-review high review]", "[oh-code-review-x review]"):
            with self.subTest(header):
                self.assertEqual(self.counts_as(header), [])
        for before, after in (("> ", ""), ("  ", ""), ("", "xyz")):  # quoted or indented; a longer word than a SHA
            with self.subTest(before=before, after=after):
                self.assertEqual(self.counts_as("[oh-code-review high]", before, after), [])
                self.assertEqual(self.counts_as("[example-bot review]", before, after), [])

    def test_another_reviewer_counts_as_the_external_review_only(self):
        self.assertEqual(self.counts_as("[example-bot review]"), ["external"])
        self.assertEqual(self.counts_as("[hands-bot review]"), ["external"])
        self.assertEqual(self.counts_as("[oh-code-reviewer review]"), ["external"])  # another name, not the skill


class References(unittest.TestCase):
    def test_patch_identity_is_canonical(self):
        diff = ("diff --git a/f.txt b/f.txt\nindex 1111111..2222222 100644\n--- a/f.txt\n+++ b/f.txt\n"
                "@@ -1,3 +1,3 @@ top\n a\n-b\n+B\n c\n\\ No newline at end of file\n")
        same = (diff.replace("index 1111111..2222222", "index 3333333333..4444444444")
                    .replace("@@ -1,3 +1,3 @@ top", "@@ -40,3 +40,3 @@ elsewhere")
                    .replace("\n", "\r\n"))
        self.assertEqual(vd.patch_identity(diff), vd.patch_identity(same))
        self.assertEqual(vd.patch_identity(diff), vd.patch_identity(diff.encode()), "text and bytes hash alike")
        self.assertNotEqual(vd.patch_identity(diff.replace("+B\n", "+B\r+x\n")),
                            vd.patch_identity(diff.replace("+B\n", "+B\n+x\n")), "a lone CR is content, not a line end")
        for changed in (diff.replace("+B", "+C"), diff.replace(" a\n", " other context\n"),
                        diff.replace(" a\n-b\n", "-b\n a\n"), diff.replace("-b", "-x"), diff.replace("f.txt", "g.txt"),
                        diff.replace("-b\n+B", "+B\n-b"), diff.replace("-b", "--- b"),
                        diff.replace("\\ No newline at end of file\n", ""),
                        diff.replace("index 1111111..2222222 100644", "old mode 100644\nnew mode 100755\nindex 1..2")):
            self.assertNotEqual(vd.patch_identity(diff), vd.patch_identity(changed), changed)
        self.assertEqual(vd.patch_identity(diff)[1], 1)
        self.assertEqual(vd.patch_identity(diff), vd.patch_identity(diff.replace("\ndiff", "\n\ndiff") + "\n\n"),
                         "blank separator lines do not count")
        for no_identity in ("", "not a diff\n", "diff --git a/p b/p\nBinary files a/p and b/p differ\n"):
            with self.assertRaises(ValueError):
                vd.patch_identity(no_identity)

    def test_parse(self):
        self.assertEqual(vd.parse_ref("https://github.com/acme/widgets/pull/42", None, None, None),
                         ("github", "https://api.github.com", "acme", "widgets", 42))
        self.assertEqual(vd.parse_ref("https://git.example.org/acme/widgets/pulls/7", None, None, "https://git.example.org/api/v1"),
                         ("gitea", "https://git.example.org/api/v1", "acme", "widgets", 7))
        self.assertEqual(vd.parse_ref("acme/widgets#9", None, None, None)[3:], ("widgets", 9))
        self.assertEqual(vd.parse_ref("acme/widgets", 11, "gitea", "https://g.example/api/v1")[0::4], ("gitea", 11))
        self.assertEqual(vd.parse_ref("https://ghe.example.com/acme/widgets/pull/3", None, None, None)[1],
                         "https://ghe.example.com/api/v3")
        self.assertEqual(vd.parse_ref("https://github.com/acme/widgets/pull/42/files?w=1", None, None, None)[4], 42)
        for bad in ("widgets", "acme/widgets", "ftp://x/y/z/pull/1"):
            with self.subTest(bad=bad), self.assertRaises(vd.UsageError):
                vd.parse_ref(bad, None, None, None)

    def test_ci_evidence_falls_back_when_too_many(self):
        runs = [{"url": f"https://example.invalid/actions/runs/{i}/job/{i}"} for i in range(20)]
        self.assertEqual(vd.ci_evidence(runs, "https://example.invalid/commit/abc"), ["https://example.invalid/commit/abc"])

    def test_standalone_script_runs(self):
        script = ROOT / "skills" / "verify-delivery" / "verify_delivery.py"
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="verify-delivery-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        env = git_env(tmp, helper=False, PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, str(script), "--help"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run([sys.executable, str(script), "--pr", "acme/widgets#1"], capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 2)  # no token file, nothing stored: usage error, before any request
        self.assertEqual(json.loads(r.stdout)["verdict"], "not_confirmed")


class GitIdentity(unittest.TestCase):
    """git_change_identity on real commits. The same change on a moved base keeps its identity and
    another change does not; the clone's local state (configuration, the caller's environment,
    replace refs, grafts, submodule settings) cannot change what it computes, and a clone that would
    fetch or has no real merge base is refused."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="git-identity-"))
        self.repo, self.shas = real_repo(self.tmp)
        self.env = git_env(self.tmp, helper=False)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, *args, repo=None):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              cwd=repo or self.repo, env=self.env, capture_output=True, text=True,
                              check=True).stdout.strip()

    def identity(self, base, sha, repo=None):
        return vd.git_change_identity(repo or self.repo, self.shas.get(base, base), self.shas.get(sha, sha))

    def test_a_base_only_update_keeps_the_identity(self):
        self.assertEqual(self.identity("B0", "O"), self.identity("T", "H"))
        self.assertNotEqual(self.identity("T", "H"), self.identity("T", "S"))

    def test_the_clones_configuration_does_not_change_the_identity(self):
        # B0..H changes two files, so an order file that reverses git's own order would show
        clean = self.identity("B0", "H")
        order = self.tmp / "order"
        order.write_bytes(b"notes.txt\napp.py\n")
        attributes = self.tmp / "attributes"
        attributes.write_bytes(b"*.py binary\n")
        for key, value in [("diff.noprefix", "true"), ("diff.mnemonicPrefix", "true"), ("diff.context", "1"),
                           ("diff.interHunkContext", "5"), ("diff.algorithm", "histogram"), ("diff.renames", "false"),
                           ("diff.orderFile", order.as_posix()), ("diff.suppressBlankEmpty", "true"),
                           ("diff.relative", "true"), ("core.quotePath", "false"), ("diff.external", "false"),
                           ("core.attributesFile", attributes.as_posix()), ("diff.ignoreSubmodules", "all")]:
            self.git("config", "--local", key, value)
        self.assertEqual(self.identity("B0", "H"), clean)

    def test_a_diff_driver_from_the_clones_attributes_does_not_change_the_identity(self):
        # info/attributes (and a tracked .gitattributes) cannot be switched off by an option: a diff
        # driver's command, textconv and algorithm are overridden, its funcname is only hunk-header text
        clean = self.identity("B0", "H")
        info = self.repo / ".git" / "info"
        info.mkdir(exist_ok=True)
        (info / "attributes").write_bytes(b"*.py diff=py\n*.txt diff=py\n")
        for key, value in [("diff.py.command", "false"), ("diff.py.textconv", "false"),
                           ("diff.py.algorithm", "patience"), ("diff.py.xfuncname", "^(.*)$")]:
            self.git("config", "--local", key, value)
        self.assertEqual(self.identity("B0", "H"), clean)

    def test_the_callers_git_environment_is_not_used(self):
        clean = self.identity("T", "H")
        other = self.tmp / "other"
        other.mkdir()
        subprocess.run(["git", "init", "-q", str(other)], env=self.env, check=True)
        noisy = {"GIT_DIR": str(other / ".git"), "GIT_CONFIG_PARAMETERS": "'diff.noprefix'='true'",
                 "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "diff.context", "GIT_CONFIG_VALUE_0": "0",
                 "GIT_OBJECT_DIRECTORY": str(other / ".git" / "objects"), "GIT_NO_REPLACE_OBJECTS": ""}
        with mock.patch.dict(os.environ, noisy):
            self.assertEqual(self.identity("T", "H"), clean)

    def test_a_changed_submodule_is_part_of_the_change(self):
        # the final head makes the reviewed edit and also moves a submodule pointer: not the same change
        self.git("checkout", "-q", "--detach", self.shas["H"])
        self.git("update-index", "--add", "--cacheinfo", f"160000,{self.shas['B0']},vendor")
        self.git("commit", "-q", "-m", "and a submodule")
        with_gitlink = self.git("rev-parse", "HEAD")
        self.git("config", "--local", "diff.ignoreSubmodules", "all")
        (self.repo / ".gitmodules").write_bytes(b'[submodule "vendor"]\n\tpath = vendor\n\turl = ./vendor\n\tignore = all\n')
        self.assertNotEqual(self.identity("T", with_gitlink), self.identity("T", "H"))

    def test_replace_refs_do_not_substitute_a_commit(self):
        different = self.identity("T", "S")
        self.git("replace", self.shas["S"], self.shas["H"])
        self.assertEqual(self.git("rev-parse", f"{self.shas['S']}^{{tree}}"), self.git("rev-parse", f"{self.shas['H']}^{{tree}}"),
                         "the replace ref is in force for plain git")
        self.assertEqual(self.identity("T", "S"), different)
        self.assertNotEqual(self.identity("T", "S"), self.identity("T", "H"))

    def test_grafts_do_not_move_the_merge_base(self):
        clean = self.identity("T", "H")
        grafts = self.repo / ".git" / "info" / "grafts"
        grafts.parent.mkdir(exist_ok=True)
        grafts.write_bytes(f"{self.shas['H']} {self.shas['B0']}\n".encode())
        self.assertEqual(self.identity("T", "H"), clean)

    def test_a_shallow_clone_is_refused(self):
        # depth 2 holds both H and its parent T, so only the refusal can stop it
        clone = self.tmp / "depth-2"
        subprocess.run(["git", "clone", "-q", "--depth", "2", "--no-local", "--branch", "updated",
                        self.repo.resolve().as_uri(), str(clone)], env=self.env, check=True, capture_output=True)
        with self.assertRaisesRegex(ValueError, "is shallow, so its merge base is not the real one"):
            self.identity("T", "H", repo=clone)

    def configured_clone(self, name, entries):
        """A full clone of the repository with ENTRIES ((key, value), ...) added to its configuration."""
        clone = self.tmp / name
        subprocess.run(["git", "clone", "-q", "--no-local", self.repo.resolve().as_uri(), str(clone)],
                       env=self.env, check=True, capture_output=True)
        for key, value in entries:
            self.git("config", "--local", "--add", key, value, repo=clone)
        return clone

    PARTIAL_SETTINGS = {
        "promisor true": [("remote.origin.promisor", "true")],
        "promisor true then false": [("remote.origin.promisor", "true"), ("remote.origin.promisor", "false")],
        "promisor false": [("remote.origin.promisor", "false")],
        "promisor unreadable": [("remote.origin.promisor", "maybe")],
        "a remote named with U+00A0, promisor false": [("remote.team\u00a0backup.promisor", "false")],
        "partialclonefilter": [("remote.origin.partialclonefilter", "blob:none")],
        "extensions.partialClone": [("extensions.partialClone", "origin")],
    }

    OLD_GITS = (b"git version 2.45.9\n", b"git version 2.44.0\n", b"git version 2.44.0.windows.1\n",
                b"git version 2.39.5 (Apple Git-154)\n", b"git version 1.9.0\n", b"something else\n")
    NEW_GITS = (b"git version 2.46.0\n", b"git version 2.49.0.windows.1\n", b"git version 2.50.1 (Apple Git-155)\n")

    def as_git(self, version):
        """Run the helper as if git reported VERSION (the real parser reads it)."""
        parsed = vd.git_version(lambda *a: subprocess.CompletedProcess(a, 0, version, b""))
        return mock.patch.object(vd, "git_version", return_value=parsed)

    def test_before_git_2_46_any_partial_clone_setting_refuses(self):
        # an older git may ignore GIT_NO_LAZY_FETCH (2.44.0 and 2.45.0 do): whether git prints a matching
        # key decides, whatever its value, so a full clone with promisor=false is refused there (to the
        # safe side); so is a git whose version does not read
        clones = {name: self.configured_clone(f"old-{n}", entries) for n, (name, entries) in enumerate(self.PARTIAL_SETTINGS.items())}
        for version in self.OLD_GITS:
            for name, clone in clones.items():
                with self.subTest(version=version, setting=name), self.as_git(version):
                    with self.assertRaisesRegex(ValueError, "partial-clone or promisor setting"):
                        self.identity("T", "H", repo=clone)

    def test_from_git_2_46_settings_alone_refuse_nothing(self):
        # GIT_NO_LAZY_FETCH stops every lazy fetch, so a clone holding all the objects gives its
        # identity, whatever the settings say; the helper reads none of them
        clean = self.identity("T", "H")
        clones = {name: self.configured_clone(f"new-{n}", entries) for n, (name, entries) in enumerate(self.PARTIAL_SETTINGS.items())}
        for version in self.NEW_GITS:
            for name, clone in clones.items():
                with self.subTest(version=version, setting=name), self.as_git(version):
                    if name == "promisor unreadable":  # git itself fails on it: unknown, by git's exit status
                        with self.assertRaisesRegex(ValueError, "bad boolean"):
                            self.identity("T", "H", repo=clone)
                    else:
                        self.assertEqual(self.identity("T", "H", repo=clone), clean)

    def test_a_real_partial_clone_fetches_nothing(self):
        # a blob:none clone lacks the blobs of the change: with this git (2.46 or later) the diff
        # fails, the identity is unknown, and the blob is still missing afterwards
        version = vd.git_version(lambda *a: subprocess.run(["git", *a], capture_output=True, env=self.env))
        if version is None or version < vd.NO_LAZY_FETCH:
            self.skipTest("needs git 2.46 or later")
        self.git("config", "uploadpack.allowFilter", "true")
        clone = self.tmp / "partial"
        subprocess.run(["git", "clone", "-q", "--no-checkout", "--filter=blob:none", "--no-local",
                        self.repo.resolve().as_uri(), str(clone)], env=self.env, check=True, capture_output=True)
        blob = self.git("rev-parse", f"{self.shas['H']}:app.py")
        missing = lambda: subprocess.run(["git", "cat-file", "-e", blob], cwd=clone, capture_output=True,
                                         env={**self.env, "GIT_NO_LAZY_FETCH": "1"}).returncode != 0
        self.assertTrue(missing(), "the clone lacks the blob")
        with self.assertRaisesRegex(ValueError, "git diff failed"):
            self.identity("T", "H", repo=clone)
        self.assertTrue(missing(), "nothing was fetched")

    def test_only_full_shas_and_commits_in_the_clone(self):
        with self.assertRaisesRegex(ValueError, "full 40-digit SHA"):
            vd.git_change_identity(self.repo, self.shas["T"], self.shas["H"][:12])
        with self.assertRaisesRegex(ValueError, "not in the clone"):
            vd.git_change_identity(self.repo, self.shas["T"], "e" * 40)

    def test_git_missing_or_slow_is_not_reported_as_a_missing_commit(self):
        for error, text in [(FileNotFoundError(), "git is not installed"),
                            (subprocess.TimeoutExpired("git", 60), "did not answer")]:
            with self.subTest(text), mock.patch.object(vd.subprocess, "run", side_effect=error):
                with self.assertRaises(ValueError) as caught:
                    self.identity("T", "H")
                self.assertIn(text, str(caught.exception))
                self.assertNotIn("fetch it", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
