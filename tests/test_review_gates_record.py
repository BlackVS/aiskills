"""forge-gates and verify-delivery under a project's review gates record (aimem's
`aimem project gates show --json`): one test per cell of the table of commands by record states.

No network, no real git and no real aimem: CHECKOUT_RUN is a fake that answers git's questions about
a temporary checkout and aimem's record read, and the forge is the fake the contract tests use.

Run: python3 -m unittest tests/test_review_gates_record.py
"""
import io, json, os, pathlib, shutil, subprocess, tempfile, unittest

from tests import test_forge_gates as tfg
from tests import test_verify_delivery as tvd
from tests.test_forge_gates import setUpModule, tearDownModule  # noqa: F401 (no machine's checkout or aimem)

fg, vd = tfg.fg, tfg.vd
HEAD = tfg.HEAD
REMOTE = "https://github.com/acme/widgets.git"
PROJECT = "widgets"

# The exact lines, as a caller reads them.
UNKNOWN_BOUND = ("review gates unknown for project widgets ({cause}): whether an external review is done is not "
                 "recorded. {refused}A person sets it on the hub host with `aimem project gates set --project widgets "
                 "--external required --reviewer LOGIN` (or `--external none`); for this run only, --external-review "
                 "required may be passed. Stop and ask a person; never retry with none")
REFUSED_NONE = "This run's --external-review none is refused: only the record says none for an aimem project. "
UNKNOWN_UNBOUND = ("review gates unknown (this directory is no aimem checkout): whether an external review is done is "
                   "not recorded. For a repository that is no aimem project, pass --external-review required or "
                   "--external-review none for this run; for an aimem project, run in its checkout. Stop and ask a "
                   "person; never retry with none")
OLD_CLIENT = ("review gates unknown for project widgets (the installed aimem v0.19.0 does not know `aimem project "
              "gates`): this client cannot read the record. {refused}Upgrade the aimem client to v0.20.0 or later; for "
              "this run only, --external-review required may be passed. Stop and ask a person; never retry with none")
NONE_REQUEST = "project widgets records no external review (external_review none): no label is added"
NONE_REQUEST_OPTION = "this run's --external-review none names no external review: no label is added"
NONE_WAIT = "project widgets records no external review (external_review none): nothing to wait for"
NONE_GATES = "project widgets records no external review (external_review none): the local review and CI decide"


def bound(cause, refused=False):
    return UNKNOWN_BOUND.format(cause=cause, refused=REFUSED_NONE if refused else "")


def answer(status="set", external=None, reviewer=None, project=PROJECT, code=0, stderr=b"", raw=None):
    """aimem's answer to `aimem project gates show --json`."""
    if raw is None:
        doc = {"project": project, "status": status,
               "review_gates": None if status == "not_set" else {"external_review": external}}
        if reviewer is not None:
            doc["review_gates"]["external_reviewer"] = reviewer
        if status == "not_set":
            doc["note"] = 'not set: unknown, ask the person; never read it as "no external review"'
        raw = json.dumps(doc, indent=2).encode() + b"\n"
    return subprocess.CompletedProcess(["aimem"], code, stdout=raw if code == 0 else b"", stderr=stderr)


OLD_USAGE = b"aimem: usage: aimem project repo set --project <p> --kind github|gitea|gitlab --url <clone URL>\n"


def version(text, code=0):
    return subprocess.CompletedProcess(["aimem", "--version"], code, stdout=text, stderr=b"")


class RecordRun:
    """CHECKOUT_RUN for one temporary checkout TOP: git answers its top, its common directory and its
    remotes for a directory inside it (and fails elsewhere); aimem gives ANSWER, or raises it."""

    def __init__(self, top, answer, remotes=(REMOTE,), common=None, version=version(b"aimem v0.20.0\n")):
        self.top, self.answer, self.remotes, self.common, self.calls = top, answer, remotes, common, []
        self.version = version

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        if cmd[:2] == ["aimem", "--version"]:
            if isinstance(self.version, BaseException):
                raise self.version
            return self.version
        if cmd[0] == "aimem":
            if isinstance(self.answer, BaseException):
                raise self.answer
            return self.answer
        where, args = pathlib.Path(cmd[2]).resolve(), cmd[3:]
        if not (where == self.top or self.top in where.parents):
            return subprocess.CompletedProcess(cmd, 128, stdout=b"", stderr=b"fatal: not a git repository")
        if args == ["rev-parse", "--show-toplevel"]:
            out = self.top.as_posix()
        elif args[:2] == ["rev-parse", "--path-format=absolute"]:
            out = (self.common or self.top / ".git").as_posix()
        elif args[:2] == ["config", "--get-regexp"]:
            if not self.remotes:
                return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"")
            out = "\n".join(f"remote.r{i}.url {u}" for i, u in enumerate(self.remotes))
        else:
            raise AssertionError(f"an unexpected git call: {cmd}")
        return subprocess.CompletedProcess(cmd, 0, stdout=out.encode() + b"\n", stderr=b"")


class Record:
    """A temporary checkout bound to PROJECT by its .aimem.json, and the fake that serves it."""
    forge = "github"

    def setUp(self):
        super().setUp()
        self.top = pathlib.Path(tempfile.mkdtemp(prefix="aimem-checkout-")).resolve()
        (self.top / ".git").mkdir()
        (self.top / ".aimem.json").write_text(json.dumps({"project": PROJECT, "hub": "example"}))
        self.saved_run = fg.CHECKOUT_RUN
        self.record(answer(status="not_set"))

    def tearDown(self):
        fg.CHECKOUT_RUN = self.saved_run
        shutil.rmtree(self.top, ignore_errors=True)
        super().tearDown()

    def record(self, ans, **kw):
        self.runner = fg.CHECKOUT_RUN = RecordRun(self.top, ans, **kw)

    def aimem_calls(self):
        return [c for c, _ in self.runner.calls if c[0] == "aimem"]

    def args(self, *extra, where=None):
        """The arguments of a run in the checkout (or WHERE): no policy option unless EXTRA names one."""
        base = tfg.Gates.ARGS[self.forge][:]
        if "--external-review" in base:
            i = base.index("--external-review")
            del base[i:i + 2]
        return [*base, "--repo", str(where or self.top), *extra]


class RequestRecord(Record, tfg.Gates, unittest.TestCase):
    """request-review by each state of the record."""

    def setUp(self):
        super().setUp()
        del self.comments[2]  # no review of the head yet: the local one only
        self.publish_comments()
        self.pr["labels"] = []
        self.publish_pr()
        tfg.RequestContract.define_labels(self, "review-this", "hands-reviewing", "hands-reviewed")
        self.write_path = f"{self.repo}/issues/42/labels"
        self.fake.posts[self.write_path] = (200, [])
        self.clock.steps = [lambda: self.comment(tfg.review("example-bot", HEAD), minutes=3)]

    def request(self, *extra, where=None):
        return self.run_fg("request-review", "--head", HEAD, "--interval", "60", "--timeout", "600",
                           args=self.args(*extra, where=where))

    def writes(self):
        return [r for r in self.fake.requests if r["method"] != "GET"]

    def assert_stopped(self, code, doc, line):
        self.assertEqual((code, doc["outcome"]), (7, "policy_unknown"), json.dumps(doc, indent=1))
        self.assertEqual(doc["review_gates"]["detail"], line)
        self.assertEqual(self.output.splitlines()[-1], f"request-review: {line}")
        self.assertEqual(self.fake.requests, [], "nothing is read on the forge, and nothing is written")

    def test_required_adds_the_label_and_counts_the_recorded_account_only(self):
        self.record(answer(external="required", reviewer="maintainer"))
        code, doc = self.request()
        self.assertEqual((code, doc["outcome"]), (0, "review_found"), json.dumps(doc, indent=1))
        self.assertEqual(len(self.writes()), 1)
        self.assertEqual(doc["review"]["author"], "maintainer")
        self.assertEqual(self.aimem_calls(), [["aimem", "project", "gates", "show", "--json"]])

    def test_required_waits_past_another_accounts_review(self):
        self.record(answer(external="required", reviewer="hands-reviewer"))
        code, doc = self.request()
        self.assertEqual((code, doc["outcome"]), (4, "timeout"), "maintainer's review is not the recorded account's")
        self.assertEqual(len(self.writes()), 1)

    def test_none_refuses_and_adds_no_label(self):
        self.record(answer(external="none"))
        code, doc = self.request()
        self.assertEqual((code, doc["outcome"]), (3, "refused"))
        self.assertEqual(doc["checks"], [{"name": "review_gates", "status": "failed", "detail": NONE_REQUEST}])
        self.assertEqual(doc["review_gates"], {"external_review": "none", "external_reviewer": None,
                                               "source": "record", "project": PROJECT})
        self.assertEqual(self.writes(), [])
        self.assertIn(NONE_REQUEST, self.output)

    def test_none_refuses_in_a_dry_run_too(self):
        self.record(answer(external="none"))
        code, doc = self.request("--dry-run")
        self.assertEqual((code, doc["outcome"]), (3, "refused"))

    def test_not_set_stops(self):
        code, doc = self.request()
        self.assert_stopped(code, doc, bound("not set"))

    def test_not_set_stops_a_dry_run(self):
        code, doc = self.request("--dry-run")
        self.assert_stopped(code, doc, bound("not set"))

    def test_unreadable_answers_stop(self):
        cases = {
            "an error": (answer(code=1, stderr=b'aimem: hub "x" is unreachable\n'),
                         'could not be read: aimem: hub "x" is unreachable'),
            "an error without text": (answer(code=3), "could not be read: aimem exited 3"),
            "not JSON": (answer(raw=b"review gates for project widgets: none\n"),
                         "the answer is not one forge_gates can read"),
            "another project": (answer(external="none", project="other"), "the answer is not one forge_gates can read"),
            "an unknown value": (answer(external="optional"), "the answer is not one forge_gates can read"),
            "required without its account": (answer(external="required"),
                                             "the answer is not one forge_gates can read"),
            "required with no login": (answer(external="required", reviewer="two words"),
                                       "the answer is not one forge_gates can read"),
            "none with an account": (answer(external="none", reviewer="someone"),
                                     "the answer is not one forge_gates can read"),
            "not set with gates": (answer(raw=json.dumps({"project": PROJECT, "status": "not_set",
                                                          "review_gates": {"external_review": "none"}}).encode()),
                                   "the answer is not one forge_gates can read"),
            "a list": (answer(raw=b"[]"), "the answer is not one forge_gates can read"),
            "over the limit": (answer(raw=answer(external="none").stdout + b" " * fg.MAX_RECORD),
                               "the answer is not one forge_gates can read"),
            "a timeout": (subprocess.TimeoutExpired(["aimem"], fg.AIMEM_TIMEOUT),
                          f"could not be read: aimem did not answer in {fg.AIMEM_TIMEOUT} seconds"),
            "aimem cannot run": (PermissionError("denied"), "could not be read: aimem cannot run (PermissionError)"),
            "aimem absent": (FileNotFoundError("aimem"), "aimem is not installed"),
        }
        for name, (ans, cause) in cases.items():
            with self.subTest(case=name):
                self.fake.requests.clear()
                self.record(ans)
                code, doc = self.request()
                self.assert_stopped(code, doc, bound(cause))

    def test_a_client_older_than_the_record_stops_with_its_own_remedy(self):
        """aimem before v0.20.0 answers `project gates` with its usage text: the record may be set on the
        hub, so the line names the upgrade, never setting the record."""
        self.record(answer(code=1, stderr=OLD_USAGE), version=version(b"aimem v0.19.0\n"))
        code, doc = self.request()
        self.assert_stopped(code, doc, OLD_CLIENT.format(refused=""))
        self.fake.requests.clear()
        code, doc = self.request("--external-review", "none")
        self.assert_stopped(code, doc, OLD_CLIENT.format(refused=REFUSED_NONE))
        code, doc = self.request("--external-review", "required")
        self.assertEqual((code, doc["outcome"]), (0, "review_found"))

    def test_a_failure_of_a_current_or_unknown_client_keeps_the_aimem_error(self):
        for name, ver in (("v0.20.0", version(b"aimem v0.20.0\n")), ("a development build", version(b"aimem dev\n")),
                          ("v1.0.0", version(b"aimem v1.0.0\n")), ("no version", version(b"", code=2)),
                          ("version cannot run", FileNotFoundError("aimem"))):
            with self.subTest(client=name):
                self.fake.requests.clear()
                self.record(answer(code=1, stderr=OLD_USAGE), version=ver)
                code, doc = self.request()
                self.assert_stopped(code, doc, bound("could not be read: " + OLD_USAGE.decode().strip()))

    def test_a_malformed_head_is_a_usage_error_under_every_policy(self):
        for name, ans in (("none", answer(external="none")), ("required", answer(external="required", reviewer="example-bot")),
                          ("not set", answer(status="not_set"))):
            with self.subTest(record=name):
                self.fake.requests.clear()
                self.record(ans)
                code, doc = self.run_fg("request-review", "--head", "zz", "--dry-run", args=self.args())
                self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))
                self.assertEqual(self.writes(), [])

    def test_a_long_error_line_is_cut(self):
        self.record(answer(code=1, stderr=b"x" * 400 + b"\nsecond line"))
        code, doc = self.request()
        self.assert_stopped(code, doc, bound("could not be read: " + "x" * fg.MAX_CAUSE + "..."))

    def test_option_required_over_an_unknown_record(self):
        code, doc = self.request("--external-review", "required")
        self.assertEqual((code, doc["outcome"]), (0, "review_found"))
        self.assertEqual(self.writes()[0]["method"], "POST")

    def test_option_none_over_an_unknown_record_stops(self):
        for name, ans in (("not set", answer(status="not_set")), ("aimem absent", FileNotFoundError("aimem"))):
            with self.subTest(case=name):
                self.fake.requests.clear()
                self.record(ans)
                code, doc = self.request("--external-review", "none")
                self.assert_stopped(code, doc, bound("not set" if name == "not set" else "aimem is not installed",
                                                     refused=True))

    def test_option_none_in_a_checkout_of_another_repository_stops(self):
        """.aimem.json names a project whose record says none, the remotes name another repository:
        the record is never read, and none by option is refused."""
        self.record(answer(external="none"), remotes=("https://github.com/acme/other.git",))
        code, doc = self.request("--external-review", "none")
        self.assert_stopped(code, doc, bound("the checkout is not a clone of github.com/acme/widgets", refused=True))
        self.assertEqual(self.aimem_calls(), [], "the record of another repository's project is never read")

    def test_a_checkout_with_no_remote_stops(self):
        self.record(answer(external="none"), remotes=())
        code, doc = self.request()
        self.assert_stopped(code, doc, bound("the checkout is not a clone of github.com/acme/widgets"))

    def test_remote_forms_that_name_the_repository(self):
        for url in ("https://github.com/acme/widgets", "https://github.com/acme/widgets.git/",
                    "https://x-access-token@github.com/Acme/Widgets.git", "git@github.com:acme/widgets.git",
                    "ssh://git@github.com:22/acme/widgets.git"):
            with self.subTest(url=url):
                self.fake.requests.clear()
                self.record(answer(external="none"), remotes=("https://example.org/fork.git", url))
                code, doc = self.request()
                self.assertEqual((code, doc["outcome"]), (3, "refused"), json.dumps(doc, indent=1))

    def test_remote_forms_that_do_not(self):
        for url in ("https://gitlab.com/acme/widgets.git", "https://github.com/acme/widgets-two.git",
                    "https://github.com/other/widgets.git", "git@github.com:acme/widgets/extra.git", "C:/acme/widgets"):
            with self.subTest(url=url):
                self.fake.requests.clear()
                self.record(answer(external="none"), remotes=(url,))
                code, doc = self.request()
                self.assertEqual(code, 7)

    def test_a_binding_without_a_project_stops(self):
        (self.top / ".aimem.json").write_text(json.dumps({"hub": "example"}))
        code, doc = self.request("--external-review", "none")
        line = UNKNOWN_BOUND.replace("for project widgets", "for this checkout's project").replace(
            "--project widgets", "--project P").format(cause="its .aimem.json names no project", refused=REFUSED_NONE)
        self.assert_stopped(code, doc, line)

    def test_option_against_a_set_record(self):
        for record, option in (("required", "none"), ("none", "required")):
            with self.subTest(record=record, option=option):
                self.record(answer(external=record, reviewer="maintainer" if record == "required" else None))
                code, doc = self.request("--external-review", option)
                self.assertEqual(code, 2)
                self.assertEqual(doc["error"]["message"],
                                 f"--external-review {option} disagrees with project widgets's review gates record "
                                 f"(external_review {record}): the record decides")

    def test_an_option_that_agrees_with_the_record(self):
        self.record(answer(external="required", reviewer="maintainer"))
        code, doc = self.request("--external-review", "required")
        self.assertEqual((code, doc["outcome"]), (0, "review_found"))

    def test_options_that_would_read_fewer_reviews_than_the_record(self):
        self.record(answer(external="required", reviewer="maintainer"))
        cases = {
            ("--review-author", "external=someone-else"):
                "the external review is recorded as posted from maintainer: --review-author external names another account",
            ("--trust-any-author",):
                "the external review is recorded as posted from maintainer: --trust-any-author would count it from any account",
            ("--required-reviews", "1"):
                "the external review is required: --required-reviews 1 would read fewer than the 2 configured reviews",
            ("--review", r"local=(?m)^\[oh-code-review high\] reviewed at head (?P<sha>[0-9a-f]{7,40})"):
                "the external review is required, and --review configures no review named external",
        }
        for extra, message in cases.items():
            with self.subTest(extra=extra):
                code, doc = self.request(*extra)
                self.assertEqual((code, doc["error"]["message"]), (2, message))
                self.assertEqual(self.writes(), [])

    def test_the_same_account_by_option_is_accepted(self):
        self.record(answer(external="required", reviewer="Maintainer"))
        code, doc = self.request("--review-author", "external=maintainer")
        self.assertEqual((code, doc["outcome"]), (0, "review_found"))

    def test_no_aimem_checkout(self):
        plain = pathlib.Path(tempfile.mkdtemp(prefix="no-checkout-"))
        try:
            code, doc = self.request(where=plain)
            self.assert_stopped(code, doc, UNKNOWN_UNBOUND)
            self.assertEqual(self.aimem_calls(), [], "no aimem checkout: aimem is not asked")
            code, doc = self.request("--external-review", "none", where=plain)
            self.assertEqual((code, doc["checks"][0]["detail"]), (3, NONE_REQUEST_OPTION))
            self.assertEqual(doc["review_gates"], {"external_review": "none", "source": "option", "project": None})
            self.fake.requests.clear()
            code, doc = self.request("--external-review", "required", where=plain)
            self.assertEqual((code, doc["outcome"]), (0, "review_found"))
        finally:
            shutil.rmtree(plain, ignore_errors=True)

    def test_the_binding_is_found_as_aimem_finds_it(self):
        """In a subdirectory, the checkout's .aimem.json; in a linked worktree with none of its own, the
        main checkout's (through git's common directory)."""
        self.record(answer(external="none"))
        sub = self.top / "skills" / "deep"
        sub.mkdir(parents=True)
        code, doc = self.request(where=sub)
        self.assertEqual((code, doc["outcome"]), (3, "refused"))
        worktree = pathlib.Path(tempfile.mkdtemp(prefix="linked-")).resolve()
        try:
            (worktree / ".git").write_text("gitdir: elsewhere\n")
            self.fake.requests.clear()
            self.runner = fg.CHECKOUT_RUN = RecordRun(worktree, answer(external="none"), common=self.top / ".git")
            code, doc = self.request(where=worktree)
            self.assertEqual((code, doc["outcome"]), (3, "refused"), json.dumps(doc, indent=1))
            self.fake.requests.clear()
            (self.top / ".aimem.json").unlink()
            code, doc = self.request(where=worktree)
            self.assert_stopped(code, doc, UNKNOWN_UNBOUND)
        finally:
            shutil.rmtree(worktree, ignore_errors=True)

    def test_a_binding_above_the_checkout_governs_nothing(self):
        inner = self.top / "nested"
        (inner / ".git").mkdir(parents=True)
        self.runner = fg.CHECKOUT_RUN = RecordRun(inner, answer(external="none"))
        code, doc = self.request(where=inner)
        self.assert_stopped(code, doc, UNKNOWN_UNBOUND)


class WaitRecord(Record, tfg.Gates, unittest.TestCase):
    """wait-review by each state of the record."""

    def wait(self, *extra):
        return self.run_fg("wait-review", "--head", HEAD, "--interval", "60", "--timeout", "600",
                           args=self.args(*extra))

    def test_required_finds_the_recorded_accounts_review(self):
        self.record(answer(external="required", reviewer="maintainer"))
        code, doc = self.wait()
        self.assertEqual((code, doc["outcome"], doc["review"]["author"]), (0, "review_found", "maintainer"))

    def test_required_ignores_another_accounts_review(self):
        self.record(answer(external="required", reviewer="hands-reviewer"))
        code, doc = self.wait()
        self.assertEqual((code, doc["outcome"]), (4, "timeout"))

    def test_none_has_nothing_to_wait_for(self):
        self.record(answer(external="none"))
        code, doc = self.wait()
        self.assertEqual((code, doc["outcome"], doc["reason"], doc["polls"]), (3, "refused", NONE_WAIT, 0))
        self.assertEqual(self.fake.requests, [])
        self.assertEqual(self.output.splitlines()[-1],
                         f"wait-review: refused for {HEAD[:12]} after 0 poll(s): {NONE_WAIT}")

    def test_a_malformed_head_is_a_usage_error_under_none(self):
        self.record(answer(external="none"))
        code, doc = self.run_fg("wait-review", "--head", "zz", "--timeout", "0", args=self.args())
        self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))

    def test_unknown_stops(self):
        code, doc = self.wait()
        self.assertEqual((code, doc["outcome"], doc["review_gates"]["detail"]), (7, "policy_unknown", bound("not set")))
        self.assertEqual(self.fake.requests, [])
        self.assertEqual(self.clock.sleeps, [])


class GatesRecord(Record, tfg.Gates, unittest.TestCase):
    """gates by each state of the record."""

    def gates(self, *extra):
        return self.run_fg("gates", args=self.args(*extra))

    def test_required_counts_the_recorded_account(self):
        self.record(answer(external="required", reviewer="maintainer"))
        code, doc = self.gates()
        self.assertEqual((code, doc["status"]), (0, "ready"), json.dumps(doc, indent=1))
        self.assertEqual(doc["review_gates"], {"external_review": "required", "external_reviewer": "maintainer",
                                               "source": "record", "project": PROJECT})
        self.assertEqual(self.check(doc, "reviews")["required"], 2)

    def test_required_does_not_count_another_account(self):
        self.record(answer(external="required", reviewer="hands-reviewer"))
        code, doc = self.gates()
        reviews = self.check(doc, "reviews")
        self.assertEqual((code, doc["status"]), (3, "not_ready"), json.dumps(doc, indent=1))
        self.assertIn({"review": "external", "reason": "author not allowed", "author": "maintainer", "sha": HEAD,
                       "url": self.comments[2]["html_url"]}, reviews["ignored"])

    def test_none_decides_on_the_local_review_and_ci(self):
        self.record(answer(external="none"))
        code, doc = self.gates()
        reviews = self.check(doc, "reviews")
        self.assertEqual((code, doc["status"]), (0, "ready"), json.dumps(doc, indent=1))
        self.assertEqual((reviews["required"], [r["review"] for r in reviews["reviews"]]), (1, ["local"]))
        self.assertEqual(reviews["policy"], NONE_GATES)
        self.assertEqual(self.output.splitlines()[-1], f"gates: ready at {HEAD[:12]}: {NONE_GATES}")
        self.assertEqual(doc["review_gates"]["not_counted"],
                         [{"url": self.comments[2]["html_url"], "author": "maintainer"}])

    def test_none_without_a_local_review_is_not_ready(self):
        self.record(answer(external="none"))
        del self.comments[1]
        self.publish_comments()
        code, doc = self.gates()
        self.assertEqual((code, doc["status"]), (3, "not_ready"))

    def test_unknown_reports_the_checks_and_stops(self):
        code, doc = self.gates()
        self.assertEqual((code, doc["status"], doc["ready"]), (7, "policy_unknown", False))
        self.assertEqual(doc["review_gates"]["detail"], bound("not set"))
        self.assertEqual([c["name"] for c in doc["checks"]], ["state", "draft", "reviews", "ci"],
                         "the other checks are reported, as information")
        self.assertEqual(self.output.splitlines()[-1], f"gates: {bound('not set')}")

    def test_option_none_over_an_unknown_record_stops(self):
        code, doc = self.gates("--external-review", "none")
        self.assertEqual((code, doc["review_gates"]["detail"]), (7, bound("not set", refused=True)))


class GiteaRecord(Record, tfg.Gates, unittest.TestCase):
    """On Gitea the recorded account is the external review's allowlist: no --review-author external
    is needed, and another account's review is not counted."""
    forge = "gitea"

    def setUp(self):
        super().setUp()
        self.runner.remotes = ("https://git.example.org/acme/widgets.git",)

    def test_the_record_is_the_allowlist(self):
        self.record(answer(external="required", reviewer="maintainer"),
                    remotes=("https://git.example.org/acme/widgets.git",))
        args = ["--api-base", "https://git.example.org/api/v1", "--review-author", "local=author",
                "--repo", str(self.top)]
        code, doc = self.run_fg("wait-review", "--head", HEAD, "--interval", "60", "--timeout", "600", args=args)
        self.assertEqual((code, doc["outcome"]), (0, "review_found"), json.dumps(doc, indent=1))


class MergeCheckRecord(Record, unittest.TestCase):
    """merge-check reads the record; verify_delivery.py alone takes the option and reads no aimem."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="forge-gates-"))
        (self.tmp / "token").write_text(tvd.TOKEN + "\n")
        super().setUp()

    def tearDown(self):
        super().tearDown()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_main(self, main, *extra, drop_external=False):
        cfg = tvd.FORGES["github"]
        fake = tvd.FakeForge("github")
        if drop_external:
            fake.data["issue_comments"] = [c for c in fake.data["issue_comments"]
                                           if not (c["body"].startswith("[example-bot") and tvd.HEAD in c["body"])]
        out, self.err = io.StringIO(), io.StringIO()
        code = main(["--pr", cfg["pr"], *extra], env={cfg["env"]: str(self.tmp / "token")}, stdout=out,
                    stderr=self.err, opener=fake, sleep=lambda s: None)
        return code, json.loads(out.getvalue())

    def merge_check(self, *extra, **kw):
        def main(argv, **k):
            return fg.main(["merge-check", *argv], **k)
        return self.run_main(main, "--repo", str(self.top), *extra, **kw)

    def test_the_line_names_a_policy_from_the_option_and_the_document_stays_verify_deliverys(self):
        code, doc = self.merge_check("--external-review", "required")
        self.assertNotIn("review_gates", doc)
        self.assertEqual(self.err.getvalue().splitlines()[-1], f"merge-check: {doc['verdict']}; this run's --external-review "
                         "required names the external review (the record of project widgets: not set)")

    def test_unknown_stops_with_no_verdict(self):
        code, doc = self.merge_check()
        self.assertEqual((code, doc["verdict"], doc["error"]["message"]), (7, "policy_unknown", bound("not set")))

    def test_none_confirms_on_the_local_review(self):
        self.record(answer(external="none"))
        code, doc = self.merge_check(drop_external=True)
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"), json.dumps(doc, indent=1))

    def test_required_needs_the_external_review(self):
        self.record(answer(external="required", reviewer="maintainer"))
        self.assertEqual(self.merge_check()[0], 0)
        code, doc = self.merge_check(drop_external=True)
        self.assertNotEqual(code, 0)

    def test_verify_delivery_alone(self):
        fg.CHECKOUT_RUN = None  # it never reads a checkout or aimem
        cases = (((), True, 3), (("--external-review", "required"), True, 3),
                 (("--external-review", "none"), True, 0), ((), False, 0))
        for extra, drop, code in cases:
            with self.subTest(extra=extra, drop=drop):
                self.assertEqual(self.run_main(vd.main, *extra, drop_external=drop)[0], code)

    def test_verify_delivery_none_requires_the_local_review(self):
        code, doc = self.run_main(vd.main, "--external-review", "none", drop_external=True)
        reviews = next(c for c in doc["checks"] if c["name"] == "reviewed_head")
        self.assertEqual(([r["review"] for r in reviews["reviews"]], code), (["local"], 0), json.dumps(reviews))


if __name__ == "__main__":
    unittest.main()
