"""forge-gates and verify-delivery under a project's review gates record (aimem's
`aimem project gates show --json`): one test per cell of the table of commands by record states.

No network, no real git and no real aimem: CHECKOUT_RUN is a fake that answers git's questions about
a temporary checkout and aimem's record read, and the forge is the fake the contract tests use.

Run: python3 -m unittest tests/test_review_gates_record.py
"""
import io, json, os, pathlib, shutil, subprocess, tempfile, unittest
from unittest import mock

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
FAILED_LOOKUP = ("review gates unknown for this checkout's project (whether this directory is an aimem checkout could "
                 "not be read: {cause}): whether an external review is done is not recorded. {refused}A person sets it on "
                 "the hub host with `aimem project gates set --project P --external required --reviewer LOGIN` (or "
                 "`--external none`); for this run only, --external-review required may be passed. Stop and ask a "
                 "person; never retry with none")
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

# aimem's stderr for the failed reads of the table in the pull request's description (criterion 1),
# as v0.20.0 and v0.21.0 print them; each is exit 1 with nothing on stdout.
NO_GRANT = (b"aimem: the hub refused to read project widgets's review gates: token scope or current grant does not "
            b"permit reading this project's review gates; check the checkout's credential (aimem task-token "
            b"show-source); an operator reissues or re-grants it; no other credential is substituted; unknown, not "
            b"\"no external review\"\n")
HUB_DOWN = (b"aimem: project widgets's review gates could not be read: hub unreachable: Get \"https://127.0.0.1:50780/"
            b"v1/projects/widgets/review-gates\": dial tcp 127.0.0.1:50780: connectex: No connection could be made "
            b"because the target machine actively refused it.; unknown, not \"no external review\"\n")
OLD_HUB = (b"aimem: the hub refused to read project widgets's review gates: ordinary token is not authorized for this "
           b"endpoint; check the checkout's credential (aimem task-token show-source); an operator reissues or "
           b"re-grants it; no other credential is substituted; unknown, not \"no external review\"\n")
FORMER = {"external_review": "required", "source": "former", "project": PROJECT, "rule": "former", "why": "not set"}


def failed(stderr):
    """The stop line of a read that failed with STDERR, its first line cut as forge_gates cuts it."""
    line = stderr.decode().splitlines()[0]
    return bound("could not be read: " + (line[:fg.MAX_CAUSE] + "..." if len(line) > fg.MAX_CAUSE else line))


def version(text, code=0):
    return subprocess.CompletedProcess(["aimem", "--version"], code, stdout=text, stderr=b"")


class RecordRun:
    """CHECKOUT_RUN for one temporary checkout TOP: git answers its top, its common directory and its
    remotes for a directory inside it (and fails elsewhere); aimem gives ANSWER, or raises it."""

    def __init__(self, top, answer, remotes=(REMOTE,), common=None, version=version(b"aimem v0.20.0\n"), git_fails=None):
        self.top, self.answer, self.remotes, self.common, self.calls = top, answer, remotes, common, []
        self.version, self.git_fails = version, git_fails or {}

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
        for prefix, failure in self.git_fails.items():  # a git that fails, by the first arguments of its call
            if args[:len(prefix)] == list(prefix):
                if isinstance(failure, BaseException):
                    raise failure
                return subprocess.CompletedProcess(cmd, failure, stdout=b"", stderr=b"fatal: something else went wrong")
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

    def against_1_50(self, run):
        """RUN (returning code, document and summary line) in a not-set project, then again in a fresh
        fixture with the record logic off, which is release 1.50's path. The two must agree but for the
        document's review_gates and the summary line's former-rule note."""
        code, doc, line = run()
        text = self.err.getvalue() if isinstance(self, MergeCheckRecord) else self.output
        self.assertEqual(text.count("has no review gates record"), 1, "one line per command, not one per read")
        self.assertEqual([c for c in self.aimem_calls() if c[:2] != ["aimem", "--version"]],
                         [["aimem", "project", "gates", "show", "--json"]], "one read of the record")
        self.tearDown()
        self.setUp()
        with mock.patch.object(fg, "POLICY_COMMANDS", ()):
            code0, doc0, line0 = run()
        self.assertEqual(self.aimem_calls(), [], "release 1.50 reads no record")
        self.assertEqual(doc.pop("review_gates"), FORMER)
        self.assertEqual((code, doc), (code0, doc0))
        self.assertEqual(line, f"{line0}; {fg.former_line(PROJECT)}")
        self.assertNotIn("example", fg.former_line(PROJECT), "the line names no hub")
        return code, doc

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

    def request_line(self, *extra):
        code, doc = self.request(*extra)
        return code, doc, self.output.splitlines()[-1]

    def test_row_1_not_set_is_release_1_50(self):
        code, doc = self.against_1_50(self.request_line)
        self.assertEqual((code, doc["outcome"]), (0, "review_found"))

    def test_row_1_not_set_is_release_1_50_in_a_dry_run(self):
        code, doc = self.against_1_50(lambda: self.request_line("--dry-run"))
        self.assertEqual(code, 0, json.dumps(doc, indent=1))

    def test_row_3_a_cleared_record_answers_as_not_set(self):
        """The hub keeps no trace of a cleared record: its answer is row 1's, and so is the rule."""
        self.record(answer(status="not_set"))
        self.against_1_50(self.request_line)

    def test_row_4_a_token_without_a_grant_stops(self):
        self.record(answer(code=1, stderr=NO_GRANT))
        code, doc = self.request()
        self.assert_stopped(code, doc, failed(NO_GRANT))

    def test_row_5_a_hub_that_does_not_answer_stops(self):
        self.record(answer(code=1, stderr=HUB_DOWN))
        code, doc = self.request()
        self.assert_stopped(code, doc, failed(HUB_DOWN))

    def test_row_5_a_failed_read_stops_a_dry_run(self):
        self.record(answer(code=1, stderr=HUB_DOWN))
        code, doc = self.request("--dry-run")
        self.assert_stopped(code, doc, failed(HUB_DOWN))

    def test_row_6_a_client_older_than_v0_20_0_stops(self):
        self.record(answer(code=1, stderr=OLD_USAGE), version=version(b"aimem v0.19.0\n"))
        code, doc = self.request()
        self.assert_stopped(code, doc, OLD_CLIENT.format(refused=""))

    def test_row_7_a_project_the_hub_does_not_know_stops(self):
        self.record(answer(code=1, stderr=NO_GRANT))  # the hub answers it as row 4
        code, doc = self.request()
        self.assert_stopped(code, doc, failed(NO_GRANT))

    def test_row_8_a_hub_older_than_v0_20_0_stops(self):
        self.record(answer(code=1, stderr=OLD_HUB))
        code, doc = self.request()
        self.assert_stopped(code, doc, failed(OLD_HUB))

    def test_a_not_set_answer_for_another_project_stops(self):
        self.record(answer(status="not_set", project="other"))
        code, doc = self.request()
        self.assert_stopped(code, doc, bound("the answer is not one forge_gates can read"))

    def test_a_not_set_answer_with_review_gates_stops(self):
        raw = json.dumps({"project": PROJECT, "status": "not_set",
                          "review_gates": {"external_review": "none"}}).encode()
        self.record(answer(raw=raw))
        code, doc = self.request()
        self.assert_stopped(code, doc, bound("the answer is not one forge_gates can read"))

    def test_a_not_set_answer_without_review_gates_stops(self):
        """Only a review_gates member present and null is aimem's "no record"; an omitted one is no answer."""
        self.record(answer(raw=json.dumps({"project": PROJECT, "status": "not_set"}).encode()))
        code, doc = self.request()
        self.assert_stopped(code, doc, bound("the answer is not one forge_gates can read"))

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

    def test_a_failed_git_lookup_is_the_unknown_stop(self):
        """B1: a git that fails or times out in the lookup is not "outside a checkout": none is refused
        and required by option is accepted. git saying "not a git repository" stays the no-binding case."""
        for name, fails, cause in (
                ("the top times out", {("rev-parse", "--show-toplevel"): subprocess.TimeoutExpired(["git"], 60)},
                 "git did not answer in 60 seconds"),
                ("the top fails", {("rev-parse", "--show-toplevel"): 128}, "git exited 128"),
                ("git cannot run", {("rev-parse", "--show-toplevel"): PermissionError("denied")},
                 "git cannot run (PermissionError)"),
                ("the worktree lookup fails", {("rev-parse", "--path-format=absolute"): 128}, "git exited 128")):
            with self.subTest(case=name):
                self.fake.requests.clear()
                where = self.top / "sub"
                where.mkdir(exist_ok=True)
                (self.top / ".aimem.json").rename(self.top / "moved.json") if name.startswith("the worktree") else None
                self.record(answer(external="required", reviewer="example-bot"), git_fails=fails)
                code, doc = self.request("--external-review", "none", where=where)
                self.assert_stopped(code, doc, FAILED_LOOKUP.format(cause=cause, refused=REFUSED_NONE))
                self.assertEqual(self.aimem_calls(), [])
                if name.startswith("the worktree"):
                    (self.top / "moved.json").rename(self.top / ".aimem.json")
        self.record(answer(external="none"), git_fails={("rev-parse", "--show-toplevel"): 128})
        code, doc = self.request("--external-review", "required", where=self.top / "sub")
        self.assertEqual((code, doc["outcome"]), (0, "review_found"), "required by option is accepted there")

    def test_gates_names_a_failed_lookup_in_its_summary(self):
        """(a) of external return 2: required by option after a failed lookup says the lookup failed."""
        self.record(answer(external="none"), git_fails={("rev-parse", "--show-toplevel"): 128})
        (self.top / "sub").mkdir(exist_ok=True)
        code, doc = self.run_fg("gates", "--external-review", "required", args=self.args(where=self.top / "sub"))
        self.assertIn("this run's --external-review required names the external review (no aimem checkout read: "
                      "git exited 128)", self.output)

    def test_an_answer_with_a_member_given_twice_is_unreadable(self):
        """B6: two review_gates members (required, then none) never read as the last one."""
        doubled = (b'{"project": "widgets", "status": "set", "review_gates": {"external_review": "required", '
                   b'"external_reviewer": "maintainer"}, "review_gates": {"external_review": "none"}}')
        nested = (b'{"project": "widgets", "status": "set", "review_gates": {"external_review": "none", '
                  b'"external_review": "none"}}')
        deep = b'{"project": "widgets", "x": ' + b"[" * 100000 + b"]" * 100000 + b"}"
        nan = (b'{"project": "widgets", "status": "set", "review_gates": {"external_review": "none"}, "x": NaN}')
        for name, raw in (("two review_gates", doubled), ("a nested name twice", nested), ("nested too deep", deep),
                          ("NaN in an unused member", nan), ("Infinity", nan.replace(b"NaN", b"-Infinity"))):
            with self.subTest(case=name):
                self.fake.requests.clear()
                self.record(answer(raw=raw))
                code, doc = self.request()
                self.assert_stopped(code, doc, bound("the answer is not one forge_gates can read"))

    def test_the_stop_line_passes_through_the_token_scrub(self):
        """I3: aimem's error text in the stop line is scrubbed like every other line."""
        self.record(answer(code=1, stderr=b"aimem: the hub refused " + tfg.TOKEN.encode() + b"\n"))
        code, doc = self.request()
        self.assertEqual(code, 7)
        self.assertNotIn(tfg.TOKEN, self.output)
        self.assertIn("aimem: the hub refused ***", self.output)

    def test_request_review_waits_only_for_the_external_review(self):
        """B5: the label asks for the external review; another --wait-for is a usage error."""
        for ans in (answer(external="required", reviewer="example-bot"), answer(status="not_set")):
            with self.subTest(record=ans.stdout[:60]):
                self.fake.requests.clear()
                self.record(ans)
                code, doc = self.request("--wait-for", "local")
                self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))
                self.assertEqual(doc["error"]["message"], "request-review asks for the external review: --wait-for must be external")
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

    def test_a_wait_for_another_review_is_as_before_in_every_state(self):
        """B5: the record governs a wait only for the external review."""
        for name, ans in (("none", answer(external="none")), ("not set", answer(status="not_set")),
                          ("aimem absent", FileNotFoundError("aimem")),
                          ("required", answer(external="required", reviewer="example-bot"))):
            with self.subTest(record=name):
                self.fake.requests.clear()
                self.record(ans)
                code, doc = self.run_fg("wait-review", "--head", HEAD, "--wait-for", "local", "--timeout", "0",
                                        args=self.args())
                self.assertEqual((code, doc["outcome"], doc["wait_for"]), (0, "review_found", "local"), json.dumps(doc, indent=1))
                self.assertEqual(self.aimem_calls(), [], "the record is not read for another review")

    def test_a_malformed_head_is_a_usage_error_under_none(self):
        self.record(answer(external="none"))
        code, doc = self.run_fg("wait-review", "--head", "zz", "--timeout", "0", args=self.args())
        self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))

    def test_not_set_is_release_1_50(self):
        def run():
            code, doc = self.wait()
            return code, doc, self.output.splitlines()[-1]
        code, doc = self.against_1_50(run)
        self.assertEqual((code, doc["outcome"]), (0, "review_found"))

    def test_unknown_stops(self):
        self.record(answer(code=1, stderr=HUB_DOWN))
        code, doc = self.wait()
        self.assertEqual((code, doc["outcome"], doc["review_gates"]["detail"]), (7, "policy_unknown", failed(HUB_DOWN)))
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

    def gates_line(self):
        code, doc = self.gates()
        return code, doc, self.output.splitlines()[-1]

    def test_not_set_is_release_1_50(self):
        code, doc = self.against_1_50(self.gates_line)
        self.assertEqual((code, doc["status"]), (0, "ready"))

    def test_not_set_without_the_external_review_is_release_1_50(self):
        def run():
            self.comments[:] = [c for c in self.comments if "example-bot" not in c["body"]]
            self.publish_comments()
            return self.gates_line()
        code, doc = self.against_1_50(run)
        self.assertNotEqual(code, 0, "the external review is still required")

    def test_unknown_stops_before_any_forge_read(self):
        self.record(answer(code=1, stderr=HUB_DOWN))
        code, doc = self.gates()
        self.assertEqual((code, doc["status"], doc["ready"], doc["checks"]), (7, "policy_unknown", False, []))
        self.assertEqual(doc["review_gates"]["detail"], failed(HUB_DOWN))
        self.assertEqual(self.fake.requests, [], "nothing is read on the forge")
        self.assertEqual(self.output.splitlines()[-1], f"gates: {failed(HUB_DOWN)}")

    def test_option_none_over_an_unknown_record_stops(self):
        code, doc = self.gates("--external-review", "none")
        self.assertEqual((code, doc["review_gates"]["detail"]), (7, bound("not set", refused=True)))

    def test_a_set_without_local_names_its_remedy_not_the_record(self):
        """Not set: a --review set without a review named local is refused as under every set record, and
        the refusal names its remedy; no record would make it pass, so no gates command is named."""
        extra = ["--review", r"internal=(?m)^\[oh-code-review high\] reviewed at head (?P<sha>[0-9a-f]{7,40})",
                 "--review", r"external=(?m)^\[example-bot review\] reviewed at head (?P<sha>[0-9a-f]{7,40})"]
        message = ("a review policy requires the local review: --review configures no review named local: "
                   "name the local review `local` in --review")
        code, doc = self.gates(*extra)
        self.assertEqual((code, doc["error"]["kind"], doc["error"]["message"]), (2, "usage", message))
        self.assertEqual(self.fake.requests, [], "nothing is read on the forge")
        self.assertEqual(self.output.splitlines()[-1], f"gates: usage error: {message}")
        self.assertNotIn("aimem project gates set", self.output)

    def test_a_not_set_answer_without_review_gates_stops_before_any_forge_read(self):
        self.record(answer(raw=json.dumps({"project": PROJECT, "status": "not_set"}).encode()))
        code, doc = self.gates()
        self.assertEqual((code, doc["status"], doc["review_gates"]["detail"]),
                         (7, "policy_unknown", bound("the answer is not one forge_gates can read")))
        self.assertEqual(self.fake.requests, [], "nothing is read on the forge")

    def test_fewer_reviews_than_the_former_rule_asks_for_the_record(self):
        """Not set: asking for fewer reviews than the former rule is refused, and the refusal asks for the
        record and names the command that sets it, on the line and in the document, once."""
        ask = (". Project widgets has no review gates record, and without one no fewer reviews than the rule "
               "before 1.51.0 (the local and the external review) can be asked for. A person sets the record on "
               "the hub host with `aimem project gates set --project widgets --external required --reviewer "
               "LOGIN` (or `--external none`)")
        cases = {
            ("--required-reviews", "1"):
                "the external review is required: --required-reviews 1 would read fewer than the 2 configured reviews",
            ("--review", r"local=(?m)^\[oh-code-review high\] reviewed at head (?P<sha>[0-9a-f]{7,40})"):
                "the external review is required, and --review configures no review named external",
        }
        for extra, message in cases.items():
            with self.subTest(extra=extra):
                self.fake.requests.clear()
                code, doc = self.gates(*extra)
                self.assertEqual((code, doc["error"]["kind"], doc["error"]["message"]), (2, "usage", message + ask))
                self.assertEqual(self.fake.requests, [], "nothing is read on the forge")
                line = self.output.splitlines()[-1]
                self.assertTrue(line.endswith(message + ask), line)
                self.assertEqual(self.output.count("aimem project gates set"), 2, "once on the line, once in the document")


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

    def merge_check_line(self, **kw):
        code, doc = self.merge_check(**kw)
        return code, doc, self.err.getvalue().splitlines()[-1]

    def test_not_set_is_release_1_50(self):
        code, doc = self.against_1_50(self.merge_check_line)
        self.assertEqual((code, doc["verdict"]), (0, "confirmed"))

    def test_not_set_without_the_external_review_is_release_1_50(self):
        code, doc = self.against_1_50(lambda: self.merge_check_line(drop_external=True))
        self.assertNotEqual(code, 0, "the external review is still required")

    def test_unknown_stops_with_no_verdict(self):
        self.record(answer(code=1, stderr=HUB_DOWN))
        code, doc = self.merge_check()
        self.assertEqual((code, doc["verdict"], doc["error"]["message"]), (7, "policy_unknown", failed(HUB_DOWN)))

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



class ForgeDestination(Record, unittest.TestCase):
    """B2 and B3: the remotes are compared with the forge the requests go to, under its URL root."""

    def policy(self, pr, api_base, kind="gitea", remotes=(REMOTE,), option=None):
        self.record(answer(external="none"), remotes=remotes)
        args = vd.argparse.Namespace(pr=pr, repo=str(self.top), external_review=option)
        return fg.review_policy(args, {}, kind, api_base, "acme", "widgets")

    def test_a_pull_request_url_on_another_forge_than_the_requests(self):
        policy, unknown = self.policy("https://git-a.example.org/acme/widgets/pulls/42", "https://git-b.example.org/api/v1",
                                      remotes=("https://git-a.example.org/acme/widgets.git",))
        self.assertIsNone(policy)
        self.assertEqual(unknown["cause"], "the checkout is not a clone of git-b.example.org/acme/widgets")
        self.assertEqual(self.aimem_calls(), [])

    def test_the_forge_the_requests_go_to(self):
        policy, unknown = self.policy("https://git-a.example.org/acme/widgets/pulls/42", "https://git-b.example.org/api/v1",
                                      remotes=("https://git-b.example.org/acme/widgets.git",))
        self.assertEqual((policy["external_review"], unknown), ("none", None))

    def test_a_forge_under_a_relative_url_root(self):
        for kind, base, remote in (
                ("gitlab", "https://gitlab.example.org/git/api/v4", "https://gitlab.example.org/git/acme/widgets.git"),
                ("gitlab", "https://gitlab.example.org/git/api/v4", "git@gitlab.example.org:acme/widgets.git"),
                ("gitea", "https://example.org/gitea/api/v1", "https://example.org/gitea/acme/widgets.git"),
                ("github", "https://ghe.example.org/api/v3", "https://ghe.example.org/acme/widgets.git"),
                ("github", "https://api.github.com", "https://github.com/acme/widgets.git")):
            with self.subTest(remote=remote):
                policy, unknown = self.policy("acme/widgets#42", base, kind=kind, remotes=(remote,))
                self.assertEqual((policy and policy["external_review"], unknown), ("none", None))

    def test_the_stop_names_a_port_that_is_not_443(self):
        policy, unknown = self.policy("acme/widgets#42", "https://git.example.org:9443/git/api/v1",
                                      remotes=("https://git.example.org/acme/widgets.git",))
        self.assertEqual(unknown["cause"], "the checkout is not a clone of git.example.org:9443/git/acme/widgets")

    def test_the_root_is_not_a_wildcard(self):
        policy, unknown = self.policy("acme/widgets#42", "https://gitlab.example.org/git/api/v4", kind="gitlab",
                                      remotes=("https://gitlab.example.org/other/acme/widgets.git",))
        self.assertIsNone(policy)


class CustomReviewSets(unittest.TestCase):
    """B4: under a policy a caller's own --review set must name local; under required also external;
    under none a set naming external is a usage error. Without a policy, nothing changes."""
    LOCAL = r"\[oh-code-review review\] reviewed at head (?P<sha>[0-9a-f]{7,40})"
    EXTERNAL = r"\[bot review\] reviewed at head (?P<sha>[0-9a-f]{7,40})"

    def check(self, policy, reviews, message=None):
        args = argparse_args(reviews)
        if message is None:
            vd.apply_external_review(args, policy, None)
            return args
        with self.assertRaises(vd.UsageError) as e:
            vd.apply_external_review(args, policy, None)
        self.assertEqual(str(e.exception), message)

    def test_required(self):
        self.check("required", [f"external={self.EXTERNAL}"],
                   "a review policy requires the local review: --review configures no review named local")
        self.check("required", [f"local={self.LOCAL}"],
                   "the external review is required, and --review configures no review named external")
        args = self.check("required", [f"local={self.LOCAL}", f"external={self.EXTERNAL}"])
        self.assertEqual((sorted(n for n, _ in args.reviews), args.required_reviews), (["external", "local"], 2))

    def test_none(self):
        self.check("none", [f"external={self.EXTERNAL}"],
                   "a review policy requires the local review: --review configures no review named local")
        self.check("none", [f"local={self.LOCAL}", f"external={self.EXTERNAL}"],
                   "no external review is done (external_review none): --review configures a review named external")
        args = self.check("none", [f"local={self.LOCAL}"])
        self.assertEqual(([n for n, _ in args.reviews], args.required_reviews), (["local"], 1))


def argparse_args(reviews, *extra):
    """verify-delivery's arguments with the caller's own --review set, resolved as its main resolves them."""
    argv = ["--pr", "acme/widgets#42", "--anonymous", *extra]
    for r in reviews:
        argv += ["--review", r]
    parser = vd.argparse.ArgumentParser()
    vd.add_arguments(parser)
    args = parser.parse_args(argv)
    vd.resolve(args, {})
    return args


# The remote forms, by whether they name the repository acme/widgets on the forge the requests go to.
# (API base, remote, match). The description's table is this one.
REMOTE_FORMS = [
    # no URL root: https://git.example.org/api/v1 (host git.example.org, port 443)
    ("https://git.example.org/api/v1", "https://git.example.org/acme/widgets.git", True),
    ("https://git.example.org/api/v1", "https://git.example.org/acme/widgets", True),
    ("https://git.example.org/api/v1", "https://git.example.org/acme/widgets/", True),
    ("https://git.example.org/api/v1", "https://git.example.org/acme/widgets.git/", True),
    ("https://git.example.org/api/v1", "HTTPS://Git.Example.ORG/Acme/Widgets.GIT", True),
    ("https://git.example.org/api/v1", "https://user@git.example.org/acme/widgets.git", True),
    ("https://git.example.org/api/v1", "https://user:secret@git.example.org/acme/widgets.git", True),
    ("https://git.example.org/api/v1", "https://git.example.org:443/acme/widgets.git", True),
    ("https://git.example.org/api/v1", "https://git.example.org/acme/widgets.git?x=1#top", True),
    ("https://git.example.org/api/v1", "https://git.example.org:8443/acme/widgets.git", False),
    ("https://git.example.org/api/v1", "http://git.example.org/acme/widgets.git", False),
    ("https://git.example.org/api/v1", "ssh://git@git.example.org/acme/widgets.git", True),
    ("https://git.example.org/api/v1", "ssh://git@git.example.org:2222/acme/widgets.git", True),
    ("https://git.example.org/api/v1", "git@git.example.org:acme/widgets.git", True),
    ("https://git.example.org/api/v1", "git.example.org:acme/widgets.git", True),
    ("https://git.example.org/api/v1", "git+ssh://git@git.example.org/acme/widgets.git", True),
    ("https://git.example.org/api/v1", "ssh+git://git@git.example.org/acme/widgets.git", True),
    ("https://git.example.org/api/v1", "SSH://git@git.example.org/acme/widgets.git", True),
    ("https://git.example.org/api/v1", "https://git.example.org:/acme/widgets.git", True),
    ("https://git.example.org/api/v1", "git@git.example.org:2222/acme/widgets.git", False),
    ("https://git.example.org/api/v1", "https://git.example.org./acme/widgets.git", False),
    ("https://Git.Example.ORG/api/v1", "https://git.example.org/acme/widgets.git", True),
    ("https://git.example.org/api/v1", "git://git.example.org/acme/widgets.git", False),
    ("https://git.example.org/api/v1", "file:///srv/git/acme/widgets.git", False),
    ("https://git.example.org/api/v1", "/srv/git/acme/widgets.git", False),
    ("https://git.example.org/api/v1", "https://other.example.org/acme/widgets.git", False),
    ("https://git.example.org/api/v1", "https://git.example.org/acme/widgets-fork.git", False),
    ("https://git.example.org/api/v1", "https://git.example.org/other/acme/widgets.git", False),
    ("https://git.example.org/api/v1", "https://git.example.org/acme//widgets.git", False),
    ("https://git.example.org/api/v1", "https://git.example.org:notaport/acme/widgets.git", False),
    # an API on another port: https://git.example.org:9443/api/v1
    ("https://git.example.org:9443/api/v1", "https://git.example.org:9443/acme/widgets.git", True),
    ("https://git.example.org:9443/api/v1", "https://git.example.org:8443/acme/widgets.git", False),
    ("https://git.example.org:9443/api/v1", "https://git.example.org/acme/widgets.git", False),
    ("https://git.example.org:9443/api/v1", "ssh://git@git.example.org:22/acme/widgets.git", True),
    # an API over http: http://git.example.org/api/v1 (port 80)
    ("http://git.example.org/api/v1", "http://git.example.org/acme/widgets.git", True),
    ("http://git.example.org/api/v1", "https://git.example.org/acme/widgets.git", False),
    # a URL root: https://example.org/git/api/v4
    ("https://example.org/git/api/v4", "https://example.org/git/acme/widgets.git", True),
    ("https://example.org/git/api/v4/", "https://example.org/git/acme/widgets.git", True),
    ("https://example.org/git/api/v4", "https://example.org/GIT/acme/widgets.git", True),
    ("https://example.org/git/api/v4", "https://example.org/acme/widgets.git", False),
    ("https://example.org/git/api/v4", "https://example.org/other/acme/widgets.git", False),
    ("https://example.org/git/api/v4", "git@example.org:acme/widgets.git", True),
    ("https://example.org/git/api/v4", "git@example.org:git/acme/widgets.git", True),
    ("https://example.org/git/api/v4", "ssh://git@example.org/git/acme/widgets.git", True),
    ("https://example.org/git/api/v4", "ssh://git@example.org/other/acme/widgets.git", False),
    ("https://example.org/a/b/api/v4", "https://example.org/a/b/acme/widgets.git", True),
    ("https://example.org/a/b/api/v4", "https://example.org/b/acme/widgets.git", False),
    # GitHub: the API host names github.com
    ("https://api.github.com", "https://github.com/acme/widgets.git", True),
    ("https://api.github.com", "git@github.com:acme/widgets.git", True),
    ("https://api.github.com", "https://api.github.com/acme/widgets.git", False),
    ("https://api.github.com", "https://github.example.org/acme/widgets.git", False),
    # GitHub Enterprise: /api/v3 is no URL root
    ("https://ghe.example.org/api/v3", "https://ghe.example.org/acme/widgets.git", True),
    # an IPv6 host
    ("https://[::1]:3000/api/v1", "https://[::1]:3000/acme/widgets.git", True),
    ("https://[::1]:3000/api/v1", "https://[::1]/acme/widgets.git", False),
    ("https://[::1]:3000/api/v1", "git@[::1]:acme/widgets.git", False),
]


class RemoteForms(unittest.TestCase):
    """B1 of external return 2: the comparison is closed over the table of remote forms."""

    def test_every_form(self):
        for api, remote, match in REMOTE_FORMS:
            with self.subTest(api=api, remote=remote):
                key = fg.pr_repo(None, "gitea", api, "acme", "widgets")
                with mock.patch.object(fg, "git_line", return_value=f"remote.origin.url {remote}"):
                    self.assertEqual(fg.clone_of(".", key), match)

    def test_one_matching_remote_among_others(self):
        key = fg.pr_repo(None, "gitea", "https://git.example.org/api/v1", "acme", "widgets")
        out = "remote.fork.url https://git.example.org:8443/acme/widgets.git\nremote.origin.url git@git.example.org:acme/widgets.git"
        with mock.patch.object(fg, "git_line", return_value=out):
            self.assertTrue(fg.clone_of(".", key))


class PolicyThreshold(unittest.TestCase):
    """B2 of external return 2: under either policy, --required-reviews below the reviews it leaves is
    a usage error, so a custom set under none needs every review READY."""
    LOCAL = r"\[oh-code-review review\] reviewed at head (?P<sha>[0-9a-f]{7,40})"
    QA = r"\[qa review\] reviewed at head (?P<sha>[0-9a-f]{7,40})"

    def test_none_with_a_threshold_below_the_set(self):
        args = argparse_args([f"local={self.LOCAL}", f"qa={self.QA}"], "--required-reviews", "1")
        with self.assertRaises(vd.UsageError) as e:
            vd.apply_external_review(args, "none", None)
        self.assertEqual(str(e.exception), "no external review is done (external_review none): --required-reviews 1 "
                                           "would read fewer than the 2 reviews it leaves")

    def test_none_with_the_whole_set(self):
        for extra in ([], ["--required-reviews", "2"]):
            args = argparse_args([f"local={self.LOCAL}", f"qa={self.QA}"], *extra)
            vd.apply_external_review(args, "none", None)
            self.assertEqual(args.required_reviews, 2)

    def test_none_with_the_default_set(self):
        args = argparse_args([], "--required-reviews", "1")
        vd.apply_external_review(args, "none", None)
        self.assertEqual(([n for n, _ in args.reviews], args.required_reviews), (["local"], 1))


if __name__ == "__main__":
    unittest.main()
