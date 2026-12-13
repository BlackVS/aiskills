# Working on this repository (for coding agents)

This repository is **public**. Read this before changing anything.

## What it is

A versioned set of agent skills (`skills/`), ready-to-fill prompts
(`prompts/`), the review-gates block the installers write into agent
instructions (`agents/review-gates.md`), the installers (`install.sh`,
`install.ps1`, and the one-line `boot.sh`, `boot.ps1`), and the review-hook
consumer for OpenHands deployments (`consumers/openhands-review-hook/`). The
`README.md` explains each part; `NOTICE.md` says which license covers which
files.

## Nothing private goes into the repository

Everything committed or posted here is published. That covers files, file
names, commit messages, PR descriptions, review comments, changelog entries
and quoted logs or commands. Never include:

- private hostnames, domains or IP addresses, or the names of private
  organizations, bots, machines, hubs, deployments or backends;
- credential names, token variable names that identify a private setup, or
  credential file paths;
- session or conversation URLs.

Describe environments generically instead: "the private Gitea", "a hands
deployment", "site A". The files in `consumers/openhands-review-hook/sites/`
are neutral examples; a real deployment's site file, with its real hosts and
bot account, stays in that deployment's private configuration. When unsure
whether a name is public, leave it out.

## Versioning

The set is versioned as a whole. Every change that ships bumps `VERSION` and
adds a `CHANGELOG.md` entry in the same commit (major: a skill renamed or
removed, or installer flags changed; minor: a new skill, prompt or installer
feature; patch: a content fix). Unreleased work goes under `## [Unreleased]`.
A change a hands site must act on also gets a row in
`consumers/openhands-review-hook/UPDATING.md`.

Releases: a release is a `vX.Y.Z` tag on a commit of `main`, made after the
PR that rolls `## [Unreleased]` into `## [X.Y.Z]` and sets `VERSION` has
merged: run the Release workflow on `main` with the version (it creates the
tag; this is how an agent releases, since it cannot push tags) or push the
tag. Before the tag, run the CI workflow by hand on `main` with
`os` `["macos-latest"]` and `ref` the full SHA of the commit to release (the
release preparation's merge commit); tag only once that run is green.
From bash:

```sh
gh workflow run ci.yml --ref main -f os='["macos-latest"]' -f ref=<full SHA>
```

Windows PowerShell 5.1 drops the inner double quotes of that `os` value, and
the run then fails as a workflow file issue with no jobs. There, escape them:

```powershell
gh workflow run ci.yml --ref main -f os='[\"macos-latest\"]' -f ref=<full SHA>
```

A red
run gets a fix pull request and no tag is spent: the release workflow's own
macOS jobs then only repeat a check that has passed. `.github/workflows/release.yml` (steps in `.github/release.sh`, tested by
`tests/test_release.py`) refuses a commit that is not on `main`, a version
that does not match `VERSION` and a missing changelog section, and publishes
the section as the release notes. The one-liners install the latest release
by default, so an unreleased change reaches users only through a release.

## Checks before every commit

```sh
python3 -m unittest discover -s . -p "test_*.py" -t .              # installers, boot, changelog, skills
python3 -m unittest discover -s consumers/openhands-review-hook/runtime -p "test_*.py"
python3 consumers/openhands-review-hook/render.py --check          # every example site renders
```

The boot tests install from a local archive (`AI_SKILLS_ARCHIVE`) and run
under both bash and PowerShell when both are present. A change to what gets
installed (installers, skills, prompts, the gates block) is also checked
against the real clients by `python3 .github/check-clients.py` (needs npm and
network; the Clients workflow runs it on such PRs). `.gitattributes` forces
LF for shell scripts and Markdown, and PowerShell scripts are stored with LF
too; keep them that way. A file that starts with `#!` is stored executable
(`git update-index --chmod=+x FILE` where the file system has no mode bits):
the release archives keep Git's modes, `tests/test_release.py` checks the
tree, and the release refuses a commit with a script that is not.

## Upstream skills

`skills/oh-*/` are derived from OpenHands/extensions (MIT, see `UPSTREAM.txt`
and `NOTICE.md`). Keep the `oh-` prefix, keep the MIT notice in
`LICENSES/MIT-OpenHands.txt`, and record a new upstream sync in
`UPSTREAM.txt`. A new file added under an `oh-*` skill is local work; list it
in the `NOTICE.md` table.

## Review and merge

Changes go through pull requests on GitHub. `main` is PR-only (a ruleset
rejects direct pushes and requires the CI checks; `.github/rulesets/` holds
the rulesets as importable JSON), and release tags cannot be moved.
The required checks run on Linux and Windows. macOS runs only in the
release workflow, which calls CI's tests and one-liner jobs on
`macos-latest` at the commit it releases and publishes nothing if they
fail: GitHub's macOS runners can go unassigned for long stretches, and a
Mac-only break should stop a release, never a merge. A change that only
macOS would exercise is tested on a Mac before the push. The review gates are the ones the
set itself defines in `agents/review-gates.md`, with the `oh-code-review`
skill:

- before every push: a review at level **medium**, every finding fixed or
  explicitly waived before the push;
- before merge: a review at level **high**, posted to the PR, plus the
  external reviewer where one is configured (the `review-this` label). A new
  commit or a rebase makes both stale, except a base-only update whose patch
  identity is unchanged (see `agents/review-gates.md`).

Open a PR as a draft with a `WIP: ` title prefix, and mark it ready (dropping
the prefix in the same step) only when both gates are green at the current
head. The merge stays with the maintainer. Repository-specific review
context lives in `.agents/skills/custom-codereview-guide/SKILL.md`; the
reviewer reads it before every review.
