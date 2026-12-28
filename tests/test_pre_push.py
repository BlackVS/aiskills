"""forge_gates.py's pre-push review gate: record-review, pre-push, install-hook and uninstall-hook,
against scratch repositories with a local bare remote. The boundary tests push for real through
the hook git runs (on Windows through Git for Windows' sh), installed from a path with a space."""

import io, json, os, pathlib, shutil, subprocess, sys, tempfile, unittest

from tests.test_install import ROOT

sys.dont_write_bytecode = True  # no __pycache__ inside skills/: the installers copy the folder as it is
sys.path.insert(0, str(ROOT / "skills" / "forge-gates" / "scripts"))
import forge_gates as fg  # noqa: E402

ZERO = "0" * 40
TRAILER = "Claude-Session: https://claude.ai/code/session_01ABCDEFGHIJKLMNOPQRSTUVWX"


CLEAN, BLOCKER = "READY_FOR_HUMAN_MERGE", "RETURN_TO_IMPLEMENTATION"


def written_review(head, level="medium", verdict="clean"):
    """The text of a pre-push review of HEAD, as record-review reads it."""
    word = CLEAN if verdict == "clean" else BLOCKER
    return (f"[oh-code-review ({level}) review] reviewed at head {head}\n\nCURRENT OBJECTIVE\nA change.\n\nBLOCKERS\n- None\n\n"
            f"VERDICT\n{word}\n\nReview: oh-code-review ({level}) via a test, head {head}, {word}\n")


@unittest.skipUnless(shutil.which("git"), "no git")
class Repo(unittest.TestCase):
    """A work repository whose origin is a local bare repository holding its main."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="pre-push-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.globalcfg = self.tmp / "gitconfig"
        self.globalcfg.write_text("", encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if k != fg.SKIP_VAR}
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=str(self.globalcfg),
                        **{fg.WORDS_VAR: str(self.tmp / "no-private-words"),
                           fg.HOSTS_VAR: str(self.tmp / "no-private-hosts")})
        self.remote = self.tmp / "remote.git"
        self.work = self.tmp / "work"
        self.git_in(self.tmp, "init", "-q", "--bare", "-b", "main", str(self.remote))
        self.git_in(self.tmp, "init", "-q", "-b", "main", str(self.work))
        self.git("remote", "add", "origin", str(self.remote))
        self.base = self.commit("base")
        self.git("push", "-q", "origin", "main")

    def git_in(self, cwd, *args, check=True, env=None):
        p = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false",
                            *args], cwd=cwd, env=env or self.env, capture_output=True, text=True)
        if check:
            self.assertEqual(p.returncode, 0, p.stderr)
        return p

    def git(self, *args, **kw):
        p = self.git_in(self.work, *args, **kw)
        return p if not kw.get("check", True) else p.stdout.strip()

    def commit(self, message="change"):
        path = self.tmp / "msg"
        path.write_text(message, encoding="utf-8", newline="\n")
        self.git("commit", "-q", "--allow-empty", "-F", str(path))
        return self.git("rev-parse", "HEAD")

    def run_fg(self, *argv, stdin="", env=None):
        out, err = io.StringIO(), io.StringIO()

        def run(cmd, **kw):
            return subprocess.run(cmd, cwd=self.work, env=self.env, **kw)

        code = fg.main(list(argv), env=self.env if env is None else env, stdout=out, stderr=err, run=run,
                       stdin=io.StringIO(stdin))
        return code, json.loads(out.getvalue()), err.getvalue()

    def review_file(self, text):
        path = self.tmp / "review.md"
        path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return str(path)

    def record_args(self, head, level="medium", verdict="clean"):
        """record-review's arguments for a correct written review of HEAD (any name git resolves)."""
        review = self.review_file(written_review(self.git("rev-parse", head), level, verdict))
        return ("record-review", "--head", head, "--level", level, "--verdict", verdict, "--review-file", review)

    def record(self, head, level="medium", verdict="clean"):
        code, doc, _ = self.run_fg(*self.record_args(head, level, verdict))
        self.assertEqual(code, 0, doc)
        return doc

    def push_line(self, head, ref="refs/heads/feat", remote=ZERO):
        return f"{ref} {head} {ref} {remote}\n"

    def pre_push(self, *lines, env=None):
        return self.run_fg("pre-push", "origin", str(self.remote), stdin="".join(lines), env=env)

    def records(self):
        return pathlib.Path(self.git("rev-parse", "--path-format=absolute", "--git-common-dir")) / "aiskills" / "pre-push"


class PrePushCheck(Repo):
    def test_a_head_without_a_record_is_refused_with_the_command(self):
        head = self.commit()
        code, doc, err = self.pre_push(self.push_line(head))
        self.assertEqual((code, doc["outcome"]), (3, "refused"))
        self.assertEqual(doc["refs"][0]["status"], "refused")
        self.assertIn("no pre-push review is recorded", doc["refs"][0]["detail"])
        self.assertIn(f"record-review --head {head} --level medium --verdict clean", err)
        self.assertIn("after an amend, a rebase or an update from the base", err)

    def test_a_clean_medium_record_lets_the_head_through(self):
        head = self.commit()
        self.record(head)
        code, doc, _ = self.pre_push(self.push_line(head))
        self.assertEqual((code, doc["outcome"], doc["refs"][0]["status"]), (0, "clean", "reviewed"))

    def test_records_that_do_not_count(self):
        head = self.commit()
        for level, verdict, why in (("low", "clean", "below medium"), ("high", "blocker", "found a blocker")):
            self.record(head, level, verdict)
            code, doc, _ = self.pre_push(self.push_line(head))
            self.assertEqual(code, 3, (level, verdict))
            self.assertIn(why, doc["refs"][0]["detail"])
        # A record whose content names another commit.
        other = self.commit("other")
        self.record(other)
        (self.records() / f"{other}.json").replace(self.records() / f"{head}.json")
        code, doc, _ = self.pre_push(self.push_line(head))
        self.assertEqual(code, 3)
        self.assertIn("names another commit", doc["refs"][0]["detail"])

    def test_several_commits_need_only_the_head_recorded(self):
        self.commit("one")
        self.commit("two")
        head = self.commit("three")
        self.record(head)
        self.assertEqual(self.pre_push(self.push_line(head))[0], 0)

    def test_deletions_tags_and_pushes_that_add_no_commit_are_exempt(self):
        head = self.commit()
        code, doc, _ = self.pre_push(
            f"(delete) {ZERO} refs/heads/old {self.base}\n",
            self.push_line(head, "refs/tags/v1.0.0"),
            self.push_line(self.base, "refs/heads/fresh"),  # a new branch at the remote's main
            self.push_line(self.base, "refs/heads/main", remote=head),  # a branch moved back
        )
        self.assertEqual(code, 0, doc)
        self.assertEqual([r["status"] for r in doc["refs"]], ["exempt"] * 4)
        self.assertEqual([r["detail"] for r in doc["refs"]],
                         ["a deletion", "a tag", "it adds no commit the remote lacks", "it adds no commit the remote lacks"])

    def test_a_branch_ahead_of_a_pushed_one_counts_only_its_new_commits(self):
        first = self.commit("first")
        self.record(first)
        self.git("push", "-q", "origin", "HEAD:refs/heads/feat")
        head = self.commit("second")
        self.assertEqual(self.pre_push(self.push_line(head, remote=first))[0], 3)
        self.record(head)
        self.assertEqual(self.pre_push(self.push_line(head, remote=first))[0], 0)

    def test_a_session_link_in_a_new_commit_is_refused_even_when_reviewed(self):
        head = self.commit(f"fix\n\n{TRAILER}\n")
        self.record(head)
        code, doc, err = self.pre_push(self.push_line(head))
        self.assertEqual((code, doc["hits"]), (3, [{"source": f"commit {head}", "line": 3}]))
        self.assertNotIn("claude.ai", err)
        # A commit the remote already holds is not read again.
        self.assertEqual(self.pre_push(self.push_line(self.base, "refs/heads/x"))[0], 0)

    def test_a_push_to_a_url_does_not_read_history_already_pushed(self):
        # origin/main already holds an old commit with a session trailer.
        self.commit(f"old\n\n{TRAILER}\n")
        self.git("push", "-q", "origin", "main")
        head = self.commit("new")
        self.record(head)
        # git passes the URL as the remote's name when the push names a URL.
        out, err = io.StringIO(), io.StringIO()
        code = fg.main(["pre-push", str(self.remote), str(self.remote)], env=self.env, stdout=out, stderr=err,
                       run=lambda cmd, **kw: subprocess.run(cmd, cwd=self.work, env=self.env, **kw),
                       stdin=io.StringIO(self.push_line(head)))
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(json.loads(out.getvalue())["hits"], [])

    def test_the_skip_is_printed_recorded_and_named_by_the_next_check(self):
        skipped = self.commit("skipped")
        code, doc, err = self.pre_push(self.push_line(skipped), env=dict(self.env, **{fg.SKIP_VAR: "hotfix, reviewed after"}))
        self.assertEqual((code, doc["refs"][0]["status"]), (0, "skipped"))
        self.assertIn(f"pre-push review gate SKIPPED for {skipped}: hotfix, reviewed after", err)
        skip = json.loads((self.records() / f"{skipped}.skip.json").read_text(encoding="utf-8"))
        self.assertEqual((skip["head"], skip["reason"]), (skipped, "hotfix, reviewed after"))
        # The next push over a range that holds the skipped head names it, as check-links does.
        head = self.commit("next")
        self.record(head)
        code, doc, err = self.pre_push(self.push_line(head))
        self.assertEqual(code, 0)
        self.assertEqual([s["head"] for s in doc["skips"]], [skipped])
        self.assertIn(f"the push of {skipped} skipped the pre-push review gate", err)
        code, doc, err = self.run_fg("check-links", "--commits", f"{self.base}..HEAD")
        self.assertEqual((code, [s["reason"] for s in doc["skips"]]), (0, ["hotfix, reviewed after"]))

    def test_an_empty_skip_value_does_not_skip(self):
        head = self.commit()
        code, doc, err = self.pre_push(self.push_line(head), env=dict(self.env, **{fg.SKIP_VAR: "  "}))
        self.assertEqual((code, doc["refs"][0]["status"]), (3, "refused"))
        self.assertNotIn("SKIPPED", err)
        self.assertFalse((self.records() / f"{head}.skip.json").exists())

    def test_records_stay_out_of_git_status_and_bind_by_full_sha(self):
        head = self.commit()
        doc = self.record("HEAD")
        self.assertEqual(doc["record"]["head"], head)
        self.assertEqual(self.git("status", "--porcelain", "--ignored"), "")
        code, doc, _ = self.run_fg("record-review", "--head", "no-such-rev", "--level", "medium", "--verdict", "clean",
                                   "--review-file", self.review_file(written_review(head)))
        self.assertEqual((code, doc["error"]["kind"]), (2, "usage"))
        self.assertIn("no-such-rev is not a commit", doc["error"]["message"])


class WrittenReview(Repo):
    """record-review writes the record only for a written review of the commit. Each test is a row, or
    rows, of the table in the pull request that brought --review-file (A: the file, B: the head,
    C: the header's spellings, D: what a refusal repeats)."""

    def setUp(self):
        super().setUp()
        self.head = self.commit()
        self.header = f"[oh-code-review (medium) review] reviewed at head {self.head}"
        self.path = self.records() / f"{self.head}.json"

    def call(self, text, level="medium", verdict="clean", head=None):
        return self.run_fg("record-review", "--head", head or self.head, "--level", level, "--verdict", verdict,
                           "--review-file", self.review_file(text))

    def refused(self, text, *says, **kw):
        """TEXT is refused with exit 3 and each of SAYS; no record is written and the hook refuses the push."""
        code, doc, err = self.call(text, **kw)
        self.assertEqual((code, doc["outcome"]), (3, "refused"), doc)
        for word in says:
            self.assertIn(word, doc["reason"])
            self.assertIn(word, err)
        self.assertFalse(self.path.exists())
        self.assertEqual(self.pre_push(self.push_line(self.head))[0], 3)
        return doc["reason"]

    def usage(self, says, *argv):
        code, doc, err = self.run_fg("record-review", "--head", self.head, "--level", "medium", "--verdict", "clean", *argv)
        self.assertEqual((code, doc["outcome"], doc.get("error", {}).get("kind")), (2, "error", "usage"))
        self.assertIn(says, doc["error"]["message"])
        self.assertIn(says, err)
        self.assertFalse(self.path.exists())

    def recorded(self, text, level="medium", verdict="clean", head=None):
        self.path.unlink(missing_ok=True)
        code, doc, _ = self.call(text, level, verdict, head)
        self.assertEqual((code, doc["outcome"]), (0, "recorded"), doc)
        record = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(doc["record"], record)
        self.assertEqual(pathlib.Path(doc["path"]).resolve(), self.path.resolve())
        self.assertEqual(sorted(record), ["head", "level", "time", "tool", "verdict"])  # the shape of 1.51
        self.assertEqual((record["head"], record["level"], record["verdict"]), (self.head, level, verdict))

    @property
    def END(self):
        return f"\nReview: oh-code-review (medium) via a test, head {self.head}, {CLEAN}\n"

    def text(self, header=None, verdict=CLEAN, level="medium"):
        end = self.END.replace("medium", level)
        end = end.replace(CLEAN, BLOCKER) if BLOCKER in verdict else end
        return f"{header or self.header}\n\nBLOCKERS\n- None\n\nVERDICT\n{verdict}\n{end}"

    def refused_for(self, text, says):
        """TEXT is refused, and SAYS begins the one problem it has: the row's rule alone decides."""
        problems = self.refused(text, says).split("nothing is recorded: ", 1)[1]
        self.assertTrue(problems.startswith(says) and "; " not in problems, problems)
        return problems

    def test_a1_no_review_file(self):
        self.usage("--review-file FILE")

    def test_a2_a_file_that_cannot_be_read(self):
        for path in (self.tmp / "absent.md", self.tmp):
            self.usage("the review file cannot be read", "--review-file", str(path))

    def test_a3_a_file_that_is_not_utf8(self):
        self.usage("the review file is not UTF-8 text", "--review-file", self.review_file(self.text().encode("utf-16")))

    def test_a4_an_empty_or_blank_file(self):
        for text in ("", " \n\t\n", "\ufeff\n"):
            self.refused(text, "the file is empty")

    def test_a5_line_1_is_no_review_header(self):
        for text in ("Looks good to me.\n", "\n" + self.text(), self.text(f"[hands-bot review] reviewed at head {self.head}"),
                     self.text("[oh-code-review (medium) review] reviewed at head HEAD"),
                     self.text(f"[oh-code-review (medium) review] reviewed at head {self.head[:6]}")):
            self.refused(text, "header: line 1 is not the header of a written review")
        self.refused("Looks good to me.\n", "header: ", "verdict: no VERDICT line")  # both are named

    def test_a6_a_review_of_another_commit(self):
        self.refused(written_review(self.base), f"header: it names another commit ({self.base[:12]})")

    def test_a7_an_abbreviated_sha(self):
        for n in (7, 12, len(self.head) - 1):
            self.refused(written_review(self.head[:n]), "header: it names the commit by the abbreviated SHA")

    def test_a8_no_verdict_line(self):
        self.refused(f"{self.header}\n\nBLOCKERS\n- None\n", "verdict: no VERDICT line")

    def test_a9_a_verdict_in_another_layout_twice_or_unknown(self):
        for line in (f"VERDICT: {CLEAN}", f"**VERDICT**\n{CLEAN}", f"## VERDICT\n{CLEAN}", f"> VERDICT\n{CLEAN}"):
            self.refused(f"{self.header}\n\n{line}\n", "verdict: line 3 is not a VERDICT line")
        self.refused(self.text() + f"\nVERDICT\n{CLEAN}\n", "verdict: more than one VERDICT line")
        for value in ("clean", CLEAN.lower(), f"{CLEAN} with notes", ""):
            self.refused(self.text(verdict=value), "verdict: the line after VERDICT must hold only one of")

    def test_a10_a_clean_review_is_recorded_and_the_hook_accepts_the_push(self):
        self.recorded(self.text())
        self.assertEqual(self.pre_push(self.push_line(self.head))[0], 0)

    def test_a11_a_review_with_a_blocker_is_recorded_as_one(self):
        self.recorded(self.text(verdict=BLOCKER), verdict="blocker")
        code, doc, _ = self.pre_push(self.push_line(self.head))
        self.assertEqual(code, 3)
        self.assertIn("found a blocker", doc["refs"][0]["detail"])

    def test_a12_the_file_and_the_verdict_option_disagree(self):
        self.refused(self.text(verdict=BLOCKER), f"verdict: the review says {BLOCKER}, --verdict says clean")
        self.refused(self.text(), f"verdict: the review says {CLEAN}, --verdict says blocker", verdict="blocker")

    def test_a12_the_last_line_disagrees(self):
        for own, last in ((CLEAN, BLOCKER), (BLOCKER, CLEAN)):
            text = self.text(verdict=own)
            text = text[:text.rindex(own)] + last + "\n"
            for option, word in (("clean", CLEAN), ("blocker", BLOCKER)):
                says = f"last line: it says {last}, --verdict says {option}" if last != word else f"verdict: the review says {own}"
                self.refused(text, says, verdict=option)

    def test_a8_the_verdict_of_a_pasted_review(self):
        """A review with no VERDICT of its own that holds another one whole: its own last line decides."""
        for commit in (self.base, self.head):
            for pasted, option in ((CLEAN, "clean"), (BLOCKER, "blocker")):
                other = written_review(commit, verdict=option)
                for text in (other, "```\n" + other, f"<!--\n{other}-->\n", "<!--\n" + other):
                    with self.subTest(commit=commit[:7], pasted=pasted, text=text[:5]):
                        whole = f"{self.bare()}The other review:\n\n{text}"
                        self.recorded(f"{whole}{self.END.replace(CLEAN, pasted)}", verdict=option)
                        self.path.unlink()
                        against = f"{whole}{self.END.replace(CLEAN, BLOCKER if pasted == CLEAN else CLEAN)}"
                        self.refused(against, "last line: it says ", verdict=option)
                        self.refused(against, "verdict: the review says ", verdict="blocker" if option == "clean" else "clean")

    def test_a13_a_review_that_could_not_run(self):
        for verdict in ("clean", "blocker"):
            self.refused(self.text(verdict="REVIEW_COULD_NOT_RUN"), "verdict: REVIEW_COULD_NOT_RUN: no review ran", verdict=verdict)

    def test_a14_the_header_level_differs_from_the_level_option(self):
        self.refused(written_review(self.head, "low"), "level: the header says low, --level says medium")
        self.refused(self.text(f"[oh-code-review medium] reviewed at head {self.head}"),
                     "level: the header says medium, --level says high", level="high")

    def test_a15_a_header_without_a_level(self):
        for level in ("medium", "high"):
            header = f"[oh-code-review review] reviewed at head {self.head}"
            self.recorded(self.text(header, level=level), level)

    CLEAN_HOLDS = "verdict: a review recorded as clean holds "

    def test_a9_a_contradicting_verdict_in_a_clean_file(self):
        for mark in ("__VERDICT__", "_VERDICT_", "## Verdict", "Verdict:", "1. VERDICT", "+ VERDICT", "| VERDICT |",
                     "<b>VERDICT</b>", "FINAL VERDICT", "The first pass said:"):
            for place in (self.text().replace("VERDICT\n", f"{mark}\n{BLOCKER}\n\nVERDICT\n", 1),
                          self.text().replace(self.END, f"\n{mark}\n{BLOCKER}\n{self.END}")):
                with self.subTest(mark=mark):
                    self.refused_for(place, self.CLEAN_HOLDS + BLOCKER)

    def test_a9_the_other_verdict_words_in_every_spelling(self):
        for word in (BLOCKER, "REVIEW_COULD_NOT_RUN"):
            for text in (word, word.lower(), word.replace("_", "\\_"), word.replace("_", " "), word.replace("_", "_\n"),
                         word.replace("_", "\n> "), f"`{word}`", f"__{word}__", f"**{word[:6]}**{word[6:]}", f"<b>{word}</b>.",
                         word.capitalize().replace("_", "-"), f"x{word}x"):
                with self.subTest(text=text):
                    self.refused_for(self.text().replace("- None", f"- None. {text}"), self.CLEAN_HOLDS + word)

    def test_a9_a_blocker_review_may_hold_every_verdict_word(self):
        text = self.text(verdict=BLOCKER).replace("- None", f"- It is not {CLEAN}, {BLOCKER} or REVIEW_COULD_NOT_RUN.")
        self.recorded(text, verdict="blocker")

    def test_a9_a_second_verdict_that_agrees_changes_nothing(self):
        self.recorded(self.text().replace("- None", f"- None\n\n__VERDICT__\n{CLEAN}"))

    OTHER_END = "last line: it names another commit"

    def other(self):
        """Another commit's review header."""
        return f"[oh-code-review (medium) review] reviewed at head {self.base}"

    def bare(self):
        """The first of two joined reviews: its header and no verdict of its own."""
        return f"{self.header}\n\nBLOCKERS\n- None\n\n"

    def test_a16_joined_to_a_review_of_another_commit(self):
        """Whatever the second header looks like, and with none; an earlier record stays as it was."""
        self.recorded(self.text())
        before = self.path.read_bytes(), self.path.stat().st_mtime_ns
        name = "[oh-code-review (medium) review]"
        for header in (self.other(), f"{name} __reviewed at head__ {self.base}", f"{name} **reviewed** at  head {self.base}",
                       f"[hands-bot review] reviewed at head {self.base}", f"# Review of {self.base}", ""):
            for first in (self.bare(), f"{self.header}\n\nNo findings.", f"{self.bare()}```\n$ run\nerror\n", self.header + " "):
                for mark in ("", "\ufeff"):
                    with self.subTest(header=header[:50], first=first[-12:], mark=ascii(mark)):
                        code, doc, _ = self.call(first + mark + written_review(self.base).replace(self.other(), header))
                        self.assertEqual((code, doc["outcome"]), (3, "refused"))
                        self.assertTrue(doc["reason"].split("nothing is recorded: ", 1)[1].startswith(self.OTHER_END), doc)
                        self.assertEqual((self.path.read_bytes(), self.path.stat().st_mtime_ns), before)

    def test_a16_cut_at_every_place_and_joined_to_a_review_of_another_commit(self):
        first = self.text()
        for second in (written_review(self.base), written_review(self.base).replace(self.other(), "")):
            for cut in range(len(first) + 1):
                problems = fg.written_review_problems(first[:cut] + second, self.head, "medium", "clean")
                self.assertTrue(any(p.startswith(self.OTHER_END) for p in problems), (cut, problems))
        self.refused(first + written_review(self.base), self.OTHER_END, "verdict: more than one VERDICT line")

    def test_a16_the_last_line_does_not_name_the_commit(self):
        end = self.END
        for n in (7, 12, len(self.head) - 1):
            self.refused_for(self.text().replace(end, end.replace(self.head, self.head[:n])), "last line: it names the commit by the abbreviated SHA")
        self.refused_for(self.text().replace(end, end.replace(self.head, self.base)), self.OTHER_END)
        for old, new in ((self.head, self.head + "0"), (self.head, self.head + "."), (self.head, self.head + " (final)"),
                         (self.head, self.head[:6]), (self.head, f"`{self.head}`"), (self.head, f"<{self.head}>"), (self.head, "HEAD"),
                         (", head ", ", head  "), (", head ", " head "), (", head ", ", Head "), (f", head {self.head}", ""),
                         (" a test,", " ,"), (f", {CLEAN}", ""), (f", {CLEAN}", f",  {CLEAN}"), (CLEAN, CLEAN.lower()),
                         (CLEAN, "clean"), (CLEAN, f"**{CLEAN}**"), (CLEAN, CLEAN + "."), (CLEAN, CLEAN + " with notes")):
            with self.subTest(new=new[-12:]):
                self.refused_for(self.text().replace(end, end.replace(old, new)), self.LAST)

    def test_a16_the_spellings_of_the_last_line_that_are_read(self):
        end = self.END
        for old, new in ((self.head, self.head.upper()), (CLEAN, CLEAN + " \t"), ("a test", "X, head of tools, head 1"),
                         ("a test", f"X, head {self.base}")):
            self.recorded(self.text().replace(end, end.replace(old, new)))

    def test_a16_another_reviews_header_is_cited_with_its_brackets(self):
        other = self.other()
        for line in (other, f"> {other}", f"The review {other} came first.", f"```\n{other}\n```"):
            self.recorded(self.text().replace("- None", f"- None\n\n{line}"))

    PLACE = "verdict: VERDICT must begin its line, with a blank line before it"
    AFTER = "verdict: a code fence stands after VERDICT"
    LAST = "last line: it must be: Review: oh-code-review (medium) via <client>, head <full SHA>, READY_FOR_HUMAN_MERGE"
    OWN = f"VERDICT\n{CLEAN}\n"

    def test_a17_the_only_verdict_stands_in_a_fenced_block(self):
        for fence in ("```", "~~~~"):
            self.refused_for(f"{self.bare()}{fence}\n\n{self.OWN}{fence}\n{self.END}", self.AFTER)
        self.refused(self.text() + f"```\nVERDICT\n{BLOCKER}\n```\n", "verdict: more than one VERDICT line")

    def test_a17_an_indented_example_under_a_finding(self):
        """The example of the second external review, as it was and with the attribution after it."""
        example = f"- Example output\n\n    ~~~text\n    VERDICT\n    {CLEAN}\n    ~~~\n"
        self.refused(self.bare() + example, self.PLACE, self.LAST)
        self.refused_for(self.bare() + example + self.END, self.PLACE)

    def test_a17_an_example_after_a_list_items_own_block(self):
        self.refused_for(f"{self.bare()}- ```\n  $ run\n  ```\n\n```\n\n{self.OWN}```\n{self.END}", self.AFTER)

    def test_a17_an_indented_block_without_a_fence(self):
        for indent in ("    ", "\t", " "):
            self.refused_for(f"{self.bare()}The output:\n\n{indent}VERDICT\n{indent}{CLEAN}\n{self.END}", self.PLACE)

    def test_a17_a_verdict_that_continues_a_quote_or_a_list_paragraph(self):
        for line in ("> The other review said", "- The other review said", "The other review said"):
            self.refused_for(f"{self.bare()}{line}\n{self.OWN}{self.END}", self.PLACE)

    def test_a17_white_space_that_markdown_does_not_read_as_blank(self):
        for space in ("\u00a0", "\u3000", "\f", "\v", "\u2028", "\x85"):
            with self.subTest(space=ascii(space)):
                self.refused_for(f"{self.bare()}> The other review said\n{space}\n{self.OWN}{self.END}", self.PLACE)
        self.recorded(self.text().replace("\nVERDICT\n", "\n \t\nVERDICT \t\n \t\n"))

    def test_a17_the_verdict_does_not_begin_its_line(self):
        for value in (f"  {CLEAN}", f"\t{CLEAN}", f"\u00a0\n{CLEAN}"):
            self.refused_for(self.text(verdict=value), "verdict: the verdict must begin the next line")

    def test_a17_a_fence_line_after_the_verdict(self):
        for fence in ("```", "~~~", "`````", "```text", "  ```", "     ```", "\t~~~", "> ```", ">```", "> > ~~~", "- ```", "* ```",
                      "+ ~~~", "1. ```", "12) ```", "- > 1. ```", "```code``` is why"):
            with self.subTest(fence=fence):
                self.refused_for(f"{self.bare()}{self.OWN}\n{fence}\n{self.END}", self.AFTER)

    def test_a17_broken_off_inside_an_example(self):
        self.refused_for(f"{self.bare()}```\n\n{self.OWN}", self.LAST)

    def test_a17_the_attribution_is_not_the_last_line(self):
        for end in ("", self.END + "\nMore.\n", self.END.replace("Review:", " Review:"), self.END.replace("Review:", "> Review:"),
                    self.END.replace(" via a test", ""), self.END + "\u00a0\n", self.END + "\f\n"):
            with self.subTest(end=ascii(end)):
                self.refused_for(f"{self.bare()}{self.OWN}{end}", self.LAST)
        self.recorded(self.text() + "\n \t\n")

    def test_a17_the_attribution_names_another_level(self):
        self.refused_for(self.text(level="high"), "level: the last line says high, --level says medium")
        self.refused_for(self.text(f"[oh-code-review review] reviewed at head {self.head}", level="low"),
                         "level: the last line says low, --level says medium")

    def test_a17_fenced_blocks_before_the_verdict(self):
        for block in ("```\nx\n```", "- ```\n  $ run\n  ```", "- x\n\n    ~~~text\n    y\n    ~~~", "> ```\n> z\n> ```", "```code``` is why"):
            with self.subTest(block=block):
                self.recorded(f"{self.bare()}{block}\n\n{self.OWN}{self.END}")

    def test_a_refusal_leaves_an_earlier_record_as_it_was(self):
        self.recorded(self.text())
        before = self.path.read_bytes(), self.path.stat().st_mtime_ns
        for text in ("", "prose\n", self.text(verdict=BLOCKER), self.text().replace("VERDICT", " VERDICT"),
                     self.text().replace(self.END, "\n```\n" + self.END), self.text().replace(self.END, ""), self.text(level="high"),
                     self.text().replace("- None", f"- None\n\n__VERDICT__\n{BLOCKER}"),
                     *(f"{self.bare()}{q} The other review said\r\ufeff\n{self.OWN}{self.END}" for q in ">-")):
            self.assertEqual(self.call(text)[0], 3)
        self.assertEqual(self.run_fg("record-review", "--head", self.head, "--level", "medium", "--verdict", "blocker")[0], 2)
        self.assertTrue(self.path.exists())
        self.assertEqual((self.path.read_bytes(), self.path.stat().st_mtime_ns), before)
        self.assertEqual([p.name for p in self.records().iterdir()], [self.path.name])

    def test_a_record_of_an_earlier_release_stays_valid(self):
        self.records().mkdir(parents=True)
        self.path.write_text(json.dumps({"head": self.head, "level": "medium", "verdict": "clean", "time": "2026-11-24T11:02:27Z",
                                         "tool": "forge_gates.py record-review"}, indent=2) + "\n", encoding="utf-8")
        self.assertEqual(self.pre_push(self.push_line(self.head))[0], 0)

    def test_b1_to_b3_the_head_by_any_name_git_resolves(self):
        self.recorded(self.text(), head="HEAD")  # on a branch
        self.git("checkout", "-q", "--detach")
        self.recorded(self.text(), head="HEAD")
        self.git("branch", "feat", self.head)
        self.git("checkout", "-q", "main")
        self.commit("later")  # the reviewed commit is not checked out any more
        for name in (self.head, self.head[:10], "feat"):
            self.recorded(self.text(), head=name)
        self.path.unlink()
        self.refused(self.text(), "header: it names another commit", head="HEAD")

    def test_c1_the_sha_in_upper_or_mixed_case(self):
        for sha in (self.head.upper(), self.head[:20].upper() + self.head[20:]):
            self.recorded(self.text(f"[oh-code-review (medium) review] reviewed at head {sha}"))

    def test_c2_c3_whitespace_and_words_after_the_sha(self):
        for tail in ("  ", "\t", " (main..HEAD)"):
            self.recorded(self.text(self.header + tail))
        self.recorded(self.text().replace("\n", "\r\n"))

    def test_c4_spaces_before_or_inside_the_header(self):
        for header in (" " + self.header, self.header.replace("at head ", "at head  "), self.header.replace("] ", "]  ", 1)):
            self.refused(self.text(header), "header: line 1 is not the header")

    def test_c5_c6_characters_joined_to_the_sha(self):
        for tail in ("a", "0" * 24, "-x", ".", "/x", "g"):
            self.refused(self.text(self.header + tail), "header: line 1 is not the header")

    def test_c7_a_byte_order_mark_before_the_header(self):
        self.recorded("\ufeff" + self.text())

    def test_c7_a_byte_order_mark_before_a_later_header(self):
        self.refused_for(self.bare() + "\ufeff" + written_review(self.base), self.OTHER_END)

    def test_c7_a_byte_order_mark_before_a_verdict_line(self):
        self.refused(self.text() + f"\n\ufeffVERDICT\n{CLEAN}\n", "verdict: more than one VERDICT line")
        self.recorded(self.text().replace("VERDICT", "\ufeffVERDICT"))

    def test_c7_a_byte_order_mark_before_the_verdict(self):
        self.refused(self.text(verdict="\ufeff" + BLOCKER), f"verdict: the review says {BLOCKER}, --verdict says clean")
        self.recorded(self.text(verdict="\ufeff" + CLEAN))

    def test_c7_a_byte_order_mark_inside_a_line_break(self):
        for line in ("> The other review said", "- The other review said"):
            for end in ("\r\ufeff\n", "\r\n\ufeff", "\ufeff\r\n", "\r\ufeff"):
                with self.subTest(line=line[0], end=ascii(end)):
                    self.refused_for((self.bare() + line + end + self.OWN + self.END).encode(), self.PLACE)

    def marked_everywhere(self, text, answer):
        """The rules read TEXT whatever its line ends are and wherever a mark stands; then ANSWER asks the command
        itself, with a mark between any two characters."""
        for end in ("\n", "\r\n", "\r"):
            file = text.replace("\n", end)
            for i in range(len(file) + 1):
                marked = self.review_file((file[:i] + "\ufeff" + file[i:]).encode())
                self.assertEqual(fg.read_review(marked), text, (end, i))
            answer("\ufeff".join(file).encode())

    def test_c7_a_complete_review_with_a_mark_at_every_place(self):
        self.marked_everywhere(self.text(), self.recorded)

    def test_c7_a_quoted_verdict_with_a_mark_at_every_place(self):
        quoted = self.text().replace("\n\nVERDICT", "\n\n> The other review said\nVERDICT")
        self.marked_everywhere(quoted, lambda file: self.refused_for(file, self.PLACE))

    def test_c8_every_form_and_level(self):
        for level in fg.LEVELS:
            self.recorded(self.text(f"[oh-code-review ({level}) review] reviewed at head {self.head}", level=level), level)
            self.recorded(self.text(f"[oh-code-review {level}] reviewed at head {self.head}", level=level), level)

    def test_c9_a_level_that_does_not_exist(self):
        for form in ("(extreme) review", "extreme", "(MEDIUM) review", "() review"):
            self.refused(self.text(f"[oh-code-review {form}] reviewed at head {self.head}"), "header: line 1 is not the header")

    def test_d1_a_refusal_repeats_no_other_text_of_the_file(self):
        shapes = [self.refused("prose\n"), self.refused(written_review(self.base))]
        long = "x" * 200000
        self.assertEqual(self.refused(long + "\n"), shapes[0])
        self.assertEqual(self.refused("\x1b[31mred\x07\x00 secret-text\n"), shapes[0])
        self.assertEqual(self.refused(written_review(self.base).replace(self.base, f"{self.base} \x1b[31m{long}", 1)), shapes[1])
        last = self.refused_for(self.text().replace(self.END, self.END.replace("a test", f"\x1b[31m{long}") + "secret-text"), self.LAST)
        self.assertTrue(last.endswith(f"head <full SHA>, {CLEAN}"), last[-80:])
        self.assertNotIn(self.base[:13], shapes[1])  # its first 12 digits only
        reason = self.refused(self.text(verdict="\x1b[31msecret-text"))
        self.assertNotIn("secret-text", reason)
        self.assertNotIn("\x1b", reason)
        self.assertNotIn("review.md", reason)


class Install(Repo):
    def hooks(self):
        return pathlib.Path(self.git("rev-parse", "--path-format=absolute", "--git-path", "hooks"))

    def test_a_foreign_pre_push_hook_is_left_as_it_is(self):
        hook = self.hooks() / "pre-push"
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="\n")
        for command in ("install-hook", "uninstall-hook"):
            code, doc, err = self.run_fg(command, "--repo", str(self.work))
            self.assertEqual((code, doc["outcome"]), (3, "refused"), command)
            self.assertIn(str(hook), err)
        self.assertEqual(hook.read_text(encoding="utf-8"), "#!/bin/sh\nexit 0\n")

    def test_a_global_or_system_hooks_path_needs_the_flag(self):
        shared = self.tmp / "shared hooks"
        self.globalcfg.write_text(f"[core]\n\thooksPath = {shared.as_posix()}\n", encoding="utf-8")
        code, doc, err = self.run_fg("install-hook", "--repo", str(self.work))
        self.assertEqual((code, doc["outcome"]), (3, "refused"))
        self.assertIn("core.hooksPath is set in the global git configuration", err)
        self.assertIn("--shared-hooks-path", err)
        self.assertFalse(shared.exists())
        code, doc, _ = self.run_fg("install-hook", "--repo", str(self.work), "--shared-hooks-path")
        self.assertEqual((code, doc["outcome"]), (0, "installed"))
        self.assertTrue((shared / "pre-push").exists())
        self.assertEqual(self.run_fg("uninstall-hook", "--repo", str(self.work))[1]["outcome"], "removed")

    def test_a_repository_hooks_path_needs_no_flag(self):
        self.git("config", "core.hooksPath", "githooks")
        code, doc, _ = self.run_fg("install-hook", "--repo", str(self.work))
        self.assertEqual((code, doc["outcome"]), (0, "installed"))
        self.assertTrue((self.work / "githooks" / "pre-push").exists())

    def test_install_again_updates_and_uninstall_twice_is_absent(self):
        self.assertEqual(self.run_fg("install-hook", "--repo", str(self.work))[1]["outcome"], "installed")
        self.assertEqual(self.run_fg("install-hook", "--repo", str(self.work))[1]["outcome"], "updated")
        self.assertEqual(self.run_fg("uninstall-hook", "--repo", str(self.work))[1]["outcome"], "removed")
        self.assertEqual(self.run_fg("uninstall-hook", "--repo", str(self.work))[1]["outcome"], "absent")


class BoundaryBase(Repo):
    """A real git push through the hook, installed from a copy of the skill under a path with a space."""

    def setUp(self):
        super().setUp()
        skills = self.tmp / "skills dir" / "skills"
        shutil.copytree(ROOT / "skills" / "forge-gates" / "scripts", skills / "forge-gates" / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "skills" / "verify-delivery", skills / "verify-delivery",
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.fg = skills / "forge-gates" / "scripts" / "forge_gates.py"

    def tool(self, *argv):
        return subprocess.run([sys.executable, str(self.fg), *argv], cwd=self.work, env=self.env,
                              capture_output=True, text=True)

    def push(self, env=None):
        return self.git_in(self.work, "push", "origin", "HEAD:refs/heads/feat", check=False, env=env)


class Boundary(BoundaryBase):
    def test_the_hook_refuses_until_the_head_is_recorded(self):
        p = self.tool("install-hook")
        self.assertEqual(p.returncode, 0, p.stderr)
        hook = (self.work / ".git" / "hooks" / "pre-push").read_text(encoding="utf-8")
        self.assertIn(self.fg.resolve().as_posix(), hook)

        head = self.commit("one")
        p = self.push()
        self.assertNotEqual(p.returncode, 0, p.stderr)
        self.assertIn(f"record-review --head {head}", p.stderr)
        self.assertIn("skills dir", p.stderr)  # the command names the installed copy
        self.assertIn("--verdict clean --review-file FILE", p.stderr)
        self.assertIn(f"line 1 is: [oh-code-review (medium) review] reviewed at head {head}", p.stderr)
        self.assertIn(f"and whose last line is: Review: oh-code-review (medium) via <client>, head {head}, {CLEAN}\n", p.stderr)
        self.assertIn("run alone, never chained with another", p.stderr)

        p = self.tool("record-review", "--head", head, "--level", "medium", "--verdict", "clean")  # 1.51's call
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertNotEqual(self.push().returncode, 0)
        self.assertEqual(self.tool(*self.record_args(head)).returncode, 0)
        p = self.push()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(self.git_in(self.tmp, "--git-dir", str(self.remote), "rev-parse", "feat").stdout.strip(), head)

        self.commit("two")  # a new commit on top is refused again
        self.assertNotEqual(self.push().returncode, 0)
        p = self.push(env=dict(self.env, **{fg.SKIP_VAR: "a person's reason"}))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("pre-push review gate SKIPPED", p.stderr)

        self.commit("three")
        self.assertEqual(self.tool("uninstall-hook").returncode, 0)
        self.assertEqual(self.push().returncode, 0)  # no hook, no gate

    def test_a_moved_script_fails_closed(self):
        self.assertEqual(self.tool("install-hook").returncode, 0)
        shutil.rmtree(self.fg.parent)
        self.commit()
        p = self.push()
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("is missing: install forge-gates and run its install-hook again", p.stderr)


if __name__ == "__main__":
    unittest.main()
