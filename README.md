# KingsActions

![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-2088FF?logo=githubactions&logoColor=white)
![Language](https://img.shields.io/badge/language-Python-blue?logo=python)
![Language](https://img.shields.io/badge/language-Bash-4EAA25?logo=gnubash&logoColor=white)
[![License](https://img.shields.io/badge/license-GPL--3.0-brightgreen)](./LICENSE)

</br>

A central repository of generic [GitHub Actions](https://docs.github.com/actions) for any project:
composite actions and reusable workflows, written once and consumed by tag.

- Improve reuse: a release flow, a branch check or a bot commit lives in one place.
- Improve focus: this repo says *what* runs; each consumer decides *when*.

#### Index

- [Requirements](#requirements)
- [Structure](#structure)
- [Standards](#standards)
- [How to consume](#how-to-consume)
- [Versioning](#versioning)
  - [Pre-release versions](#pre-release-versions)
- [Migrating from v1](#migrating-from-v1)
- [Validation](#validation)
- [Workflows and actions](#workflows-and-actions)
- [UI snapshot tests](#ui-snapshot-tests)
- [Wiki sync](#wiki-sync)
- [Static sites (GitHub Pages)](#static-sites-github-pages)
- [Python modules](#python-modules)
- [PyQt apps](#pyqt-apps)
- [Script repositories](#script-repositories)
  - [One workflow per PR](#one-workflow-per-pr)
- [Docs repositories](#docs-repositories)
- [Claude Code plugins](#claude-code-plugins)
  - [One workflow per PR](#one-workflow-per-pr-1)
- [Author](#author)

## Requirements

| Language | Version |
|---|---|
| ![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) | 3.13, standard library only |

## Structure

> [!NOTE]
> When each workflow runs in a repository (pre-merge, `develop`/epic, `main`, dev version):
> [the four flows](.github/workflows/README.md).

| Path | What it is |
|---|---|
| `.github/workflows/` | Reusable workflows (`on: workflow_call`) that orchestrate the composite actions. `main.yml` (release), `pr.yml`, `pipeline.yml` and `title-recheck.yml` are this repo's own CI, not for consumers |
| `actions/` | Composite actions, one folder per action, each with an `action.yml` and its own script |
| `actions/git/` | Composite actions for git and GitHub operations (branch, tag, commit, PR, release) |

## Standards

| Language | When to use |
|---|---|
| ![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) | Default |
| ![Bash](https://img.shields.io/badge/Bash-4EAA25?logo=gnubash&logoColor=white) | Very short scripts |

> [!NOTE]
> Scripts never live inline in the YAML: each action folder holds its script next to `action.yml`.

## How to consume

The consumer declares its own trigger and permissions in a thin workflow and calls the reusable
workflow. This repo does not know *when* to run, only *what* to do.

```yaml
# <consumer>/.github/workflows/release.yml
on:
  push:
    branches: [main]
    paths: ['pyproject.toml']

permissions:
  contents: write
  pull-requests: read

jobs:
  release:
    uses: Kings-Platform/KingsActions/.github/workflows/publish-release.yml@v2
    with:
      tag-prefix: v
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}
```

Permissions propagate from the caller to the reusable workflow, never the other way around: a
reusable workflow can only use what the caller's workflow granted.

### Writing as the Kings Actions Bot

Branches such as `main`, `develop` and `epic/**` are protected by rulesets that require status
checks, and only the **Kings Actions Bot** GitHub App may bypass them. Every workflow here that
writes to the repo (pushes a commit, creates a tag or a release, opens a PR) does it with a token
minted from that App by [`git/bot-token`](actions/git/bot-token/action.yml), for two reasons:

- A push made with the default `GITHUB_TOKEN` is rejected by those rulesets.
- A push or a PR made with `GITHUB_TOKEN` never starts other workflows, so the required checks of
  a bot commit would stay pending forever. An App token starts them.

The App id is the organization variable `KINGS_ACTIONS_BOT_CLIENT_ID` (variables resolve from the
caller). A reusable workflow does not see the caller's secrets, so the caller passes the private key
as the optional secret `actions-bot-private-key`:

```yaml
# <consumer>/.github/workflows/release.yml
jobs:
  release:
    uses: Kings-Platform/KingsActions/.github/workflows/plugin-release.yml@v2
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}
```

The secret is optional on `app-distribution`, `app-dev-release`, `plugin-release`,
`pr-release`, `publish-release` and `python-module-release`. Without it they fall back to the
default token and behave as before, so existing callers keep working but hit the rulesets. The
token is minted only in the jobs that write, with the narrowest permissions they need, and is
revoked when the job ends. This repo's own `main.yml` uses `secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY`
directly.

`plugin-pipeline`, `scripts-pipeline` and `self-update` take the same optional secret only to merge a
CI-only PR: without it they merge nothing.

## Versioning

Trunk-based: PRs go straight to `main`. Every version has two tags, like `actions/checkout`:

| Tag | Example | Behavior |
|---|---|---|
| Exact | `v2.1.0` | Never moves |
| Major | `v2` | Moves to every compatible release |

Consumers reference the major tag (`@v2`), never `@main` or an exact version.

Releases are decided by the **PR title** and happen after the merge, tags only: nothing is
committed to the repo. The title is `[CARD-1][TYPE] Title`, where the card bracket is optional and
`TYPE` is `MAJOR`, `MINOR`, `PATCH` or `NONE` (no release), case-insensitive:

```text
[KTK-143][MINOR] Add the pr-title check
[PATCH] Fix the tag lookup
[KTK-150][NONE] Reword the README
```

The no-release word is the input `none-keyword` (default `NONE`), for example `NO-VER`. A PR
without a type in the title still passes when it carries the label `no-version` (input
`no-version-label`): it merges without a new version. The title wins when both are present. The
check reads the labels from the API, so it needs `pull-requests: read`.

| Step | What happens |
|---|---|
| PR | The `PR title` step of `Verify` in [`pipeline.yml`](.github/workflows/pipeline.yml) fails a PR with neither a valid type in the title nor the `no-version` label; [`title-recheck`](.github/workflows/title-recheck.yml) re-runs it when a title edit flips the verdict |
| Merge | Squash-merge, so the commit subject is the PR title (`… (#13)`); a single-commit PR uses its own commit subject unless the repo's squash default is "Pull request title", so keep the two equal. [`main.yml`](.github/workflows/main.yml) reads the type from it |
| Release | `none`, the `no-version` label of the merged PR (looked up from the commit) or a direct push with no type: nothing is published. A merge from a PR with neither a type in the subject nor the label **fails the release job** (see below). Otherwise the next version is the latest published release plus the type, the release `vX.Y.Z` is created on the merged commit and the major tag moves (or is created, on a new major) |

A merge that carries no type must not skip its release silently, so on a `push` event the release
step fails when the commit came from a pull request whose squash subject has no type and which has no
`no-version` label. The message names the PR and the ways out: put `[MAJOR|MINOR|PATCH|NONE]` in the
subject, or add the label to the PR and re-run the job (labels are read live). The PR's *current*
title is deliberately not accepted: the merged subject is what the release came from, and editing
the title afterwards does not change the commit, so the run fails and says so; to release that merge
anyway, run the workflow manually with a release type (`plugin-release`, `python-module-release`) or
merge a follow-up PR. A direct push (no PR) keeps today's behavior: no release and a warning. The
guard needs `pull-requests: read` (the release jobs have it) and is on by default; the input
`require-type-on-push: 'false'` of [`pr-title-check`](actions/pr-title-check/action.yml) turns it
off. Reverts and any other commit made in the GitHub UI go through a PR too, so they need a type as well.

The latest release tag is the single source of truth: `pyproject.toml` has no version, and a
re-run of the release job after a partial failure reuses the version already on the commit. Only a
squash merge works: the subject of a merge commit (`Merge pull request …`) has no type. Releasing a
new major also means changing every internal `@vN` reference in the same PR; a unit test fails
while they disagree.

The check is one reusable piece: the action `pr-title-check` is what this repo's own `pr.yml`, the
post-merge parser in `main.yml` and the reusable workflow `pr-title.yml` all run, so they cannot
diverge. A consumer that wants it adds the workflow as an optional job of its own `pre-merge`:

```yaml
# <consumer>/.github/workflows/pre-merge.yml
on:
  pull_request:
    types: [opened, edited, synchronize, reopened, labeled, unlabeled]

permissions:
  pull-requests: read

jobs:
  pr-title:
    uses: Kings-Platform/KingsActions/.github/workflows/pr-title.yml@v2
    # with:
    #   none-keyword: NO-VER
    #   no-version-label: no-version
    #   pattern: '^(?P<type>MAJOR|MINOR|PATCH|NO-VER): \S'  # needs the named group `type`
```

### Pre-release versions

A dev build (a dev release of a branch, a manual run) is versioned `X.Y.Z-dev.N`:

| Part | Meaning |
|---|---|
| `X.Y.Z` | The **next** version: the latest release plus one patch (`0.0.1` when nothing was released). Never the current one |
| `N` | `GITHUB_RUN_NUMBER`, which only grows per workflow, so the highest `N` is the latest build |

It is a SemVer pre-release, which is why it is the standard: npm, SPM, Cargo and Go read it as is,
and PEP 440 normalizes it to `X.Y.Z.devN` (what the Python tools and PyPI show). It always sorts
after the last release and before the next one (`1.2.3` < `1.2.4-dev.5` < `1.2.4`), and
[`check-version`](actions/check-version/action.yml), [`version-bump`](actions/version-bump/action.yml)
and the release workflows ignore it, because they recognize `x.y.z` only. Where only numbers are
accepted (the Windows file version, the Apple `CFBundleVersion`) use the numeric form `X.Y.Z.N`.

[`dev-version`](actions/dev-version/action.yml) builds all of them: `tag` (`X.Y.Z-dev.N`),
`python` (`X.Y.Z.devN`), `numeric` (`X.Y.Z.N`), `next` and `version` (the latest release). Its input
`source` picks the base: `pyproject` (the static `project.version`), `tags` (the highest release
tag, ignoring pre-release and suffixed tags) or `auto` (pyproject when it has a static version, the
tags otherwise).
Its input `skip-ci` (boolean, `false` by default) skips the `ci` job and makes the pre-release anyway, for a build
that has to reach QA before its tests are ready. The pre-release notes then **start with a warning**
that CI was skipped and who started the run (`github.actor`), so whoever installs it knows. Without
it, a failed or cancelled `ci` never builds. The caller can offer it as a `workflow_dispatch` input:

```yaml
# <consumer>/.github/workflows/dev-release.yml
on:
  workflow_dispatch:
    inputs:
      skip-ci:
        description: Make the dev release without running the CI first
        type: boolean
        default: false
```

and pass `skip-ci: ${{ inputs.skip-ci }}` in the `with:` of the job below.

`bump` (`patch` by default, `minor` or `major`) picks how the next version is derived
from the base: `1.2.3` gives `1.2.4`, `1.3.0` or `2.0.0`. `app-dev-release` (and its alias
`app-snapshot`) and `python-module-dev-release` take the same `bump` input. A dev release of a branch
that will become a major, e.g. an epic, uses `bump: major` → `2.0.0-dev.N`.

## Migrating from v1

Breaking changes for consumers that move from `@v1` to `@v2`:

| Change | What to do |
|---|---|
| `evidence-check` publishes no check run; the job itself is the gate | Require the **job** (of your own workflow) in the branch protection instead of the `evidence-approved` check |
| `evidence-check` input `check-name` removed | Delete it from `with:` (a reusable workflow rejects unknown inputs) |
| `evidence-check` permissions: `checks: write` no longer needed; `actions: write` is | Grant `actions: write`, `pull-requests: read`, `contents: read` |
| `evidence-check` with no evidence link passes by default (v1 failed) | Pass `require-evidence: 'true'` to keep the old rule |
| `evidence-check` input `pr-property` now fails when the property is missing or unreadable (v1 approved with a warning) | Use a `url` or `rich_text` property |
| `evidence-check` fails the job on Notion or GitHub errors (outage, bad token) | Nothing: it used to report "not approved" |
| Actions `release-label` and the `release:*` labels are gone | Put the type in the PR title |
| `version-bump` no longer writes `pyproject.toml`; outputs `version` and `reused` (no `changed`) | Read the version from its output |
| `check-version` fails when `gh release list` fails (it used to assume no release) | Give the job `GH_TOKEN` and `contents: read` |
| `release-publish`, `publish-release` and `app-distribution` create the tag on the triggering commit (`target`) | Nothing, unless the release was meant to come from the default branch tip |
| `tag-create` moves a tag with a forced push instead of deleting it first | Nothing |
| `isort` and `graphifyy` installs are pinned | Nothing |

## Validation

Every PR that is ready for review runs one workflow, [`pr.yml`](.github/workflows/pr.yml), which calls
the graph in [`pipeline.yml`](.github/workflows/pipeline.yml): `Verify` (the title carries a
release type, actionlint over the workflows, a zizmor audit, a gitleaks secret scan, a [dependency review](#a-red-dependency-review)), then `Tests`
(`compileall` over the actions and the unit tests in `tests/`), then `Result`, reported as
`pipeline / Result`, the one check to require. Nothing runs on a draft, so that check stays absent
until the PR is marked ready.
`main.yml` calls `pipeline.yml` as its `ci` box. [`title-recheck.yml`](.github/workflows/title-recheck.yml) re-runs `Verify`
when a title edit changes the verdict. To run the tests locally (standard library only):

```bash
python -m unittest discover -s tests
```

Workflows and actions are audited for security issues with [zizmor](https://docs.zizmor.sh). The
default policy lives in [`actions/zizmor/zizmor.yml`](actions/zizmor/zizmor.yml): first-party
actions (`actions/*`, `Kings-Platform/*`) may use a moving major tag, anything else must be pinned
by commit SHA. To audit locally:

```bash
zizmor --offline --config actions/zizmor/zizmor.yml --min-severity low .
```

A finding that cannot be fixed gets an inline `# zizmor: ignore[<rule>]` with the reason in the
line above.

CodeQL runs through GitHub's default setup, with no workflow file. What it leaves out is in
[`.github/codeql-config.yml`](.github/codeql-config.yml): GitHub reads it because the repository's
custom property `github-codeql-config-file` has the value `./.github/codeql-config.yml`.

Every PR is also scanned for secrets by [`actions/gitleaks`](actions/gitleaks/action.yml), commit by
commit: a secret removed later in the same PR was already public, so it still fails. Revoke and
replace a real one. A fake value takes a `gitleaks:allow` comment on its line, or its fingerprint
(shown in the annotation) in `.gitleaksignore` when an earlier commit already has the line. A
repo's own `.gitleaks.toml` applies. To scan your branch locally:

```bash
gitleaks git --redact --log-opts="--text --remerge-diff origin/main..HEAD" .
```

### A red `Dependency review`

`plugin-pipeline`, `scripts-pipeline` and this repository's own CI run
[`dependency-review-action`](https://github.com/actions/dependency-review-action) in `Verify` on pull
requests. It reads only what the pull request adds or changes, and only high and critical
vulnerabilities fail, in any scope (runtime, development or unknown): a CI-only tool also runs with the
repository's token. It needs a public repository or GitHub Advanced Security.

- **Catches:** an exact version (`==`), a range whose versions are all vulnerable, `package-lock.json`,
  `uv.lock`, an action used by exact tag (`@v40.0.0`) or by a major tag whose versions are all vulnerable
- **Does not see:** a dependency with no version, an open range (`>=x`), an action pinned by SHA, a major
  tag (`@v4`) with only some vulnerable versions

When it is red, move to the patched version shown in the job summary. When the log shows an API error
instead of a vulnerability, re-run the job. No input covers a false alarm or an accepted risk: talk to
the owner.

Workflows and actions can also be tested locally with [`act`](https://github.com/nektos/act), which runs
the jobs in a Docker container simulating the runner:

```bash
act -l              # list the jobs
act -j <job>        # run one job
```

Flows that create real artifacts (releases, tags, binaries) are validated in a sandbox fork of the
consumer, never directly in a production repo.

## Workflows and actions

### Workflows

<table>
  <tr>
    <th>Name</th>
    <th>Description</th>
  </tr>
  <tr>
    <td><a href=".github/workflows/actions-flow-diff.yml">actions-flow-diff</a></td>
    <td>Draws the workflows a PR changes as flowcharts with <a href="https://github.com/Kings-Products/actions-atlas">Actions Atlas</a>, with what was added, changed or removed, and keeps them in one comment of the PR. Never a required check. See <a href="#example-actions-flow-diff">Actions flow diff</a>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/app-distribution.yml">app-distribution</a></td>
    <td>Checks the branch and the version, builds the Windows <code>.exe</code> with Nuitka, zips it and publishes the release <code>&lt;tag-prefix&gt;&lt;version&gt;</code> with it as an asset. Nuitka options are inputs. With <code>installer: true</code> it ships the Inno Setup installer zip plus a signed <code>latest.json</code> instead, after testing the real installer: it is installed, started, updated over the previous release and uninstalled, and a failing test never publishes; there is no way to skip it. See <a href="#example-windows-installer-and-signed-manifest">the example</a> and <a href="#installer-test">Installer test</a>. With <code>ci: true</code> it runs the <code>pyqt-app-ci</code> checks before the build, in the same job and only when the version changed, and a failing CI never builds or publishes; there is no way to skip it (see <a href="#app-ci-before-the-build">the example</a>).</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/app-dev-release.yml">app-dev-release</a></td>
    <td>Builds the Windows <code>.exe</code> and publishes it as a pre-release tagged <code>X.Y.Z-dev.&lt;run&gt;</code>, to validate a branch without releasing. Same <code>installer</code> option, with a <code>dev</code> channel manifest and the same installer test; <code>skip-installer-test</code> publishes anyway and the release notes then open with a warning. With <code>ci: true</code> it runs <code>pyqt-app-ci</code> first; <code>skip-ci</code> builds anyway and the release notes then open with a warning (see <a href="#app-ci-before-the-build">the example</a>). <code>skip-ci</code> does not skip the installer test.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/installer-check.yml">installer-check</a></td>
    <td>Builds the installer like the release workflows do and runs the installer test on it, publishing nothing and needing no secret, to put in a pull request pipeline next to the tests (see <a href="#installer-test">Installer test</a>). Uses the Nuitka cache of the release builds. With <code>installer-artifact</code> it also keeps the tested setup <code>.exe</code> as an artifact of that name and exposes its <code>installer-sha256</code> and <code>installer-name</code>, so a later job can install that very file.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/app-snapshot.yml">app-snapshot</a></td>
    <td>Old name of <code>app-dev-release</code>: same inputs (<code>ci</code>, <code>skip-ci</code> and <code>skip-installer-test</code> included) and secret, calls it. Alias kept until the next major.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/dev-dependency-check.yml">dev-dependency-check</a></td>
    <td>Fails when <code>pyproject.toml</code> pins a pre-release dependency (<code>-dev</code> or <code>.devN</code> forms, plus optional <code>extra-patterns</code>). Runs only when the PR base matches <code>base-refs</code> (<code>main</code> and <code>release/*</code> by default), so call it on every PR. Runs the <a href="actions/dev-dependency-check/action.yml">dev-dependency-check</a> action.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/docs-ci.yml">docs-ci</a></td>
    <td>Checks a Markdown-only docs repo, with no network: local links and heading anchors with lychee (offline) and structure with markdownlint-cli2, each job switched by an input. A repo's own markdownlint config wins over the light default. See <a href="#docs-repositories">Docs repositories</a>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/docs-eval.yml">docs-eval</a></td>
    <td>Has Claude answer the eval cases kept in a docs repo from its own files and judges each answer against the points it must state, with a hard cost ceiling. Skips cases whose sources do not exist yet and, on a PR, runs only the cases touched by it. Spends API credit; informative unless <code>fail-on-error</code>. See <a href="#docs-repositories">Docs repositories</a>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/evidence-check.yml">evidence-check</a></td>
    <td>Fails the job unless every Notion evidence page linked in the PR description is approved. Evaluates the PR of a <code>pull_request</code> event, or sweeps the open PRs on <code>schedule</code> and <code>workflow_dispatch</code> and re-runs the caller workflow's run (or, with <code>rerun-job</code>, only the evidence job) of each PR whose result is stale. Optionally writes the PR link (and a relation) on each evidence page.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/plugin-ci.yml">plugin-ci</a></td>
    <td><b>Superseded by <code>plugin-pipeline</code></b>, kept working for current consumers. Checks Claude Code plugins without credentials: <code>claude plugin validate</code> (strict by default) on the marketplace and each plugin, <code>plugin-lint</code> (optionally with private names from a secret) and the repo's Python tests when the folder exists.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/plugin-eval.yml">plugin-eval</a></td>
    <td>Runs <code>claude plugin eval</code> on one plugin with a hard cost ceiling and uploads the report as an artifact. Spends API credit: needs the <code>anthropic-api-key</code> or <code>claude-code-oauth-token</code> secret; the caller decides when it runs.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/plugin-release.yml">plugin-release</a></td>
    <td>Runs <code>plugin-ci</code> (or not, with <code>ci: false</code> after a <code>plugin-pipeline</code> job), then releases each Claude Code plugin changed by a push with its own tag sequence (<code>x.y.z-&lt;suffix&gt;</code>): one bot commit with every <code>plugin.json</code> version and the <code>RELEASES.md</code> rows, then one release per plugin on that commit. Type from the squash subject, or <code>release-type</code> on a manual run.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/plugin-pipeline.yml">plugin-pipeline</a></td>
    <td>The whole PR (and push) pipeline of a Claude Code plugin repository as one graph: <code>Verify</code> (PR title, validate, lint, workflow audit, secret scan, dependency review, eval scope) and <code>Python</code> (<code>python-quality</code>) in parallel, then <code>Eval (&lt;plugin&gt;)</code> on a matrix of plugins (spends Claude quota; never for a draft, a fork or a PR that changes nothing under <code>eval-paths</code>), then <code>Result</code>, the one job to require, then the optional <code>Self-update</code>. See <a href="#one-workflow-per-pr-1">One workflow per PR</a> under Claude Code plugins.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/python-quality.yml">python-quality</a></td>
    <td>The Python checks of any repo type as one job: <code>ruff</code> lint (and optionally format) with the repo's own Ruff config, then the <code>unittest</code> folder when it holds <code>.py</code> files. Lint is opt-in. Called by <code>plugin-pipeline</code>; another language gets its own <code>&lt;lang&gt;-quality</code>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/pr-title.yml">pr-title</a></td>
    <td>Fails when the PR title has no release type (<code>[CARD-1][MINOR] Title</code>) and has no <code>no-version</code> label. The pattern, the keyword and the label are inputs.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/pr-release.yml">pr-release</a></td>
    <td>Creates the <code>release/&lt;version&gt;</code> branch with the bumped version and badge, and opens its PR against <code>target</code>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/publish-release.yml">publish-release</a></td>
    <td>Checks the branch and the version and publishes the release <code>&lt;tag-prefix&gt;&lt;version&gt;</code>. Outputs <code>changed</code> and <code>version</code>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/python-module-ci.yml">python-module-ci</a></td>
    <td>Checks a Python module on a matrix of Python versions and runners: <code>python-check</code>, optional ruff, <code>python-unit-test</code> (Qt optional) and an optional package-build smoke test. See <a href="#python-modules">Python modules</a>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/pyqt-app-ci.yml">pyqt-app-ci</a></td>
    <td>Fast checks for a PyQt desktop app on one pinned runner: install, compile, <code>import-all</code>, smoke tests, ruff and unit tests. The smoke and unit-test steps skip with a notice while their folder does not exist. See <a href="#pyqt-apps">PyQt apps</a>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/python-module-release.yml">python-module-release</a></td>
    <td>Runs <code>python-module-ci</code>, then reads the release type, tags and publishes the GitHub Release, builds the package from that tag, checks its version, attaches the files to the release and uploads them as the <code>python-dist</code> artifact. Does not publish to PyPI (the caller does, see <a href="#python-modules">Python modules</a>).</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/python-module-dev-release.yml">python-module-dev-release</a></td>
    <td>Runs <code>python-module-ci</code> on a manual run, then tags the commit <code>X.Y.Z-dev.&lt;run&gt;</code>, creates a GitHub pre-release, builds the package from that tag, checks its version, attaches the files and uploads them as the <code>python-dist</code> artifact. <code>skip-ci</code> makes the pre-release without the CI, with a warning at the top of its notes. Never published to PyPI: consumers install it from the pre-release (see <a href="#dev-release">Python modules</a>).</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/pr-title-recheck.yml">pr-title-recheck</a></td>
    <td>Helper for <code>scripts-pipeline</code> and <code>plugin-pipeline</code>: after a PR edit, re-runs the pipeline's <code>Verify</code> job when the title's validity changed and, with <code>data-source-id</code>, only the evidence job when the evidence verdict changed, so no new commit is needed. Never a required check. See <a href="#one-workflow-per-pr">One workflow per PR</a>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/scripts-ci.yml">scripts-ci</a></td>
    <td><b>Superseded by <code>scripts-pipeline</code></b>, kept working for current consumers. Checks a repo of scripts on a matrix of runners (Linux and macOS by default): <code>shell-lint</code>, <code>text-guard</code>, <code>shell-unit-test</code>, <code>python-check</code> and <code>node-unit-test</code>, each switched and configured by inputs, then an optional repo script of its own.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/scripts-pipeline.yml">scripts-pipeline</a></td>
    <td>The whole PR (and push) pipeline of a script repository as one graph: <code>Verify</code> (PR title, shell lint, text guard, extra script, workflow audit, secret scan, dependency review), then <code>Tests</code> on a matrix of runners (bats, Python, Node, extra script off Linux), then <code>Result</code>, the one job to require, then the optional <code>Self-update</code>. See <a href="#one-workflow-per-pr">One workflow per PR</a>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/self-update.yml">self-update</a></td>
    <td>Last job of a PR pipeline: merges a PR of the Kings Agent that only touches <code>.github/</code> (or only its <code>workflows/</code>, with <code>workflows-only</code>) and asks for no release, once the required check passed in the same run. Built into <code>plugin-pipeline</code> and <code>scripts-pipeline</code>. Never a required check. See <a href="#example-auto-merge-for-ci-only-pull-requests">Auto-merge for CI-only pull requests</a>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/site-build.yml">site-build</a></td>
    <td>Builds a static site (command, site folder, install, Qt, wiki texts as inputs) and uploads it as a short-lived artifact; never publishes. One job of a PR pipeline. See <a href="#static-sites-github-pages">Static sites</a>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/site-publish.yml">site-publish</a></td>
    <td>The <code>deploy</code> box for a static site as one job (the <a href="actions/site-publish/action.yml">site-publish</a> action in a single job): checks Pages is on, builds the release tag after the wiki sync and deploys it with <code>actions/deploy-pages</code>. Never enables Pages. See <a href="#static-sites-github-pages">Static sites</a>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/ui-snapshot.yml">ui-snapshot</a></td>
    <td>Runs the UI snapshot tests of a PR and reads their JSON report: new images become baselines automatically (proved by a second run), changed ones fail the job and wait for an accept checkbox in a sticky PR comment. See <a href="#ui-snapshot-tests">UI snapshot tests</a>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/ui-snapshot-accept.yml">ui-snapshot-accept</a></td>
    <td>Accepts the changes listed in the sticky comment (or every image, with the <code>snapshots:all</code> label): checks who asks and which branch, regenerates the baselines, proves them with a second run and commits them as the bot.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/wiki-sync.yml">wiki-sync</a></td>
    <td>Merges the wiki branch <code>pr-&lt;number&gt;</code> of a merged PR into the wiki default branch as the bot and deletes it; does nothing when the branch does not exist. See <a href="#wiki-sync">Wiki sync</a>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/workflow-audit.yml">workflow-audit</a></td>
    <td>Audits the repo's workflows and actions with zizmor and fails on findings at or above a severity. Severity, config, path and zizmor version are inputs.</td>
  </tr>
</table>

### Actions

<table>
  <tr>
    <th>Name</th>
    <th>Description</th>
  </tr>
  <tr>
    <td><a href="actions/assets-check/action.yml">assets-check</a></td>
    <td>Checks the tracked files of asset folders under a <code>root</code>: SVGs well-formed with no script, event handler, entity or external reference, file names matching a pattern (license and readme files allowed), a size limit and no merge conflict markers. See <a href="#example-assets-check">Example: assets check</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/check-version/action.yml">check-version</a></td>
    <td>Compares the pyproject.toml version with the latest published release (drafts and pre-releases do not count); fails when the release list cannot be read.</td>
  </tr>
  <tr>
    <td><a href="actions/dev-dependency-check/action.yml">dev-dependency-check</a></td>
    <td>Fails (one <code>::error</code> per requirement) when a <code>[project].dependencies</code> or <code>optional-dependencies</code> entry has a version spec matching a pre-release pattern. <code>patterns</code> (regexes, one per line) default to the <code>-dev</code> and <code>.devN</code> forms and replace them when set; <code>extra-patterns</code> are added to whatever <code>patterns</code> is. Only the version spec is matched, never the package name. With <code>base-ref</code> set (the PR base) the check is skipped unless it matches <code>base-refs</code> (default <code>main</code> and <code>release/*</code>).</td>
  </tr>
  <tr>
    <td><a href="actions/version-bump/action.yml">version-bump</a></td>
    <td>Computes the next version from the latest published release tag plus a bump type. Writes nothing; reuses the version already on the commit on a re-run. With <code>tag-suffix</code> (e.g. <code>-ab</code>, tags like <code>1.2.0-ab</code>) each suffix is its own version sequence, for repos that release several components.</td>
  </tr>
  <tr>
    <td><a href="actions/releases-file/action.yml">releases-file</a></td>
    <td>Keeps a <code>RELEASES.md</code> table with the current release of each component of a multi-component repo. Writes the file only: commit it together with the run's other bot changes.</td>
  </tr>
  <tr>
    <td><a href="actions/plugin-lint/action.yml">plugin-lint</a></td>
    <td>Checks Claude Code plugins: skill and agent frontmatter (name matches the file, description, agent tools and model), relative Markdown links, <code>${CLAUDE_PLUGIN_ROOT}</code> paths and, optionally, private names (reported by file and line only).</td>
  </tr>
  <tr>
    <td><a href="actions/plugin-validate/action.yml">plugin-validate</a></td>
    <td>Runs <code>claude plugin validate</code> on the repo root and each local plugin of the marketplace. Needs the Claude Code CLI; no credential.</td>
  </tr>
  <tr>
    <td><a href="actions/plugin-version-set/action.yml">plugin-version-set</a></td>
    <td>Writes <code>version</code> into a plugin's <code>.claude-plugin/plugin.json</code>, keeping key order and format. Writes the file only.</td>
  </tr>
  <tr>
    <td><a href="actions/plugin-release-plan/action.yml">plugin-release-plan</a></td>
    <td>Lists the plugins to release (changed between two commits, or chosen by name) with their tag suffix, as JSON.</td>
  </tr>
  <tr>
    <td><a href="actions/plugin-release-prepare/action.yml">plugin-release-prepare</a></td>
    <td>Computes each planned plugin's next version, writes <code>plugin.json</code> and <code>RELEASES.md</code> and returns the release-commit message; on a re-run reuses the release commit already pushed.</td>
  </tr>
  <tr>
    <td><a href="actions/eval-scope/action.yml">eval-scope</a></td>
    <td>Decides, without a checkout, whether a PR is worth an eval: a <code>pull_request</code> that is not a draft, comes from the same repository and changes a file under the given globs (read from the API). Output <code>run</code>.</td>
  </tr>
  <tr>
    <td><a href="actions/plugin-eval-usage/action.yml">plugin-eval-usage</a></td>
    <td>Reports the tokens and the cost of a <code>claude plugin eval</code> run as a notice, a step summary table and outputs. Never fails the job.</td>
  </tr>
  <tr>
    <td><a href="actions/plugin-eval/action.yml">plugin-eval</a></td>
    <td>Runs <code>claude plugin eval</code> on one plugin with a cost ceiling, writing the HTML report and JSON result. Fails when no credential is set.</td>
  </tr>
  <tr>
    <td><a href="actions/jobs-result/action.yml">jobs-result</a></td>
    <td>Final gate of a job graph: takes <code>toJSON(needs)</code> and fails unless every needed job succeeded; a skipped job passes only when listed in <code>allow-skipped</code>. Writes a summary table. Safe to require as the only status check.</td>
  </tr>
  <tr>
    <td><a href="actions/pr-title-check/action.yml">pr-title-check</a></td>
    <td>Reads the release type (<code>major</code>, <code>minor</code>, <code>patch</code>, <code>none</code>) from a PR title or a squash commit subject and fails when it has none. On a push event it also fails a merged PR whose subject has no type and which lacks the label, even with <code>required: 'false'</code> (input <code>require-type-on-push</code>). <code>live-title: 'true'</code> reads the current title through the API from <code>pr-number</code>, because a re-run reuses the stale event payload.</td>
  </tr>
  <tr>
    <td><a href="actions/pr-title-recheck/action.yml">pr-title-recheck</a></td>
    <td>On a title edit, compares the live title's validity with what the latest pipeline run's <code>PR title</code> step concluded and re-runs that run's <code>Verify</code> job (and its dependents) when they differ. Waits for a run in progress, skips body edits and fork PRs (the evidence recheck of the workflow is separate).</td>
  </tr>
  <tr>
    <td><a href="actions/ci-self-update/action.yml">ci-self-update</a></td>
    <td>Merges a PR directly when it is CI-only: it targets the default branch (sync PRs into other branches are left alone), it changes at least one file, every changed path, renames included, is one of <code>allowed-paths</code> or inside one, the author of the PR and of every commit in it is in <code>allowed-authors</code>, its head is still the commit the pipeline tested (<code>head-sha</code>, the event's head by default), it is not a draft and the title asks for no release. Anything else is left alone, silently. Takes <code>pr-number</code>. It is the last job of a PR pipeline, so it does not read the required check: it runs only after the job that gates the merge succeeded. Needs a token that writes pull requests and merges past the ruleset (a GitHub App token). See <a href="#example-auto-merge-for-ci-only-pull-requests">the example</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/gitflow-sync-open/action.yml">gitflow-sync-open</a></td>
    <td>Opens, or brings up to date, the PR that carries <code>source</code> (default <code>main</code>) back into <code>target</code> (default <code>develop</code>), to be merged with a merge commit. Run on push to the source. Does nothing when the target already contains the source. Creates <code>branch</code> at the source tip, or moves it there only when it has no commit that is absent from the source, or the target already has them (a branch where someone resolved a conflict that was not merged yet is never overwritten). Reuses the open PR, else opens one (not a draft, body in Portuguese); <code>labels</code> must already exist. Then waits a bounded time for <code>mergeable</code>: on a conflict, which runs no <code>pull_request</code> workflow, it comments once (hidden marker, mentions <code>notify</code>) and warns. Outputs <code>pr-number</code> and <code>conflict</code>. Needs a GitHub App token. See <a href="#example-gitflow-sync">the example</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/gitflow-sync-merge/action.yml">gitflow-sync-merge</a></td>
    <td>Last job of the PR pipeline: merges the sync PR with a merge commit (<code>--admin</code>, pinned to the head SHA) only when it is open, not a draft, targets <code>target</code>, the author is in <code>allowed-authors</code>, it comes from the same repository, has at least one commit and every commit of its head is already on <code>source</code>. Any refusal is a notice with the reason; data that cannot be read is an error and nothing is merged. Needs a GitHub App token that is a bypass actor of the ruleset. See <a href="#example-gitflow-sync">the example</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/job-rerun/action.yml">job-rerun</a></td>
    <td>Re-runs one job (<code>job</code>) of the latest <code>pull_request</code> run of a workflow (<code>workflow</code>) for the PR's head commit, so an event the run could not see, such as a label edit, counts without a new commit. Waits for a run in progress up to <code>wait-seconds</code>; with no run, no such job or a fork PR it only logs a notice. Needs only <code>actions: write</code>.</td>
  </tr>
  <tr>
    <td><a href="actions/artifact-link/action.yml">artifact-link</a></td>
    <td>Publishes the link of an uploaded single-file artifact (<code>actions/upload-artifact</code> with <code>archive: false</code>, whose <code>artifact-url</code> opens in the browser) to the run summary and to one sticky PR comment per <code>key</code> (hidden marker) that lists every round, newest first: link, PR head commit and result (<code>status</code>, in Portuguese). The same URL replaces its row; the table keeps 30 rows. Only a bot's comment with the marker is edited. An empty <code>url</code> only prints a notice; an empty <code>pr-number</code> writes only the summary. Needs <code>pull-requests: write</code>. See <a href="#example-artifact-link">the example</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/git/branch-check/action.yml">git/branch-check</a></td>
    <td>Fails the run when it is not on the expected branch.</td>
  </tr>
  <tr>
    <td><a href="actions/git/commit-bot/action.yml">git/commit-bot</a></td>
    <td>Commits what changed as the Kings Actions Bot (inputs <code>name</code> and <code>email</code> override the author) and pushes with the checkout's credentials (the checkout must carry the <a href="actions/git/bot-token/action.yml">git/bot-token</a> token).</td>
  </tr>
  <tr>
    <td><a href="actions/git/bot-token/action.yml">git/bot-token</a></td>
    <td>Mints a Kings Actions Bot installation token (default token when no private key is given). See <a href="#writing-as-the-kings-actions-bot">Writing as the Kings Actions Bot</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/pages-check/action.yml">pages-check</a></td>
    <td>Fails with what to enable when GitHub Pages is off or published from a branch instead of GitHub Actions. Read-only: never enables or changes Pages.</td>
  </tr>
  <tr>
    <td><a href="actions/site-build/action.yml">site-build</a></td>
    <td>Builds a static site: Python, Qt libraries, install, optional wiki checkout and wait, the build command with extra environment, a check that <code>site-dir</code> has files, then a normal artifact and/or the GitHub Pages artifact. See <a href="#static-sites-github-pages">Static sites</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/site-publish/action.yml">site-publish</a></td>
    <td>The steps of a static site release in the caller's own job: checkout of the release tag, <code>pages-check</code>, <code>site-build</code>, <code>actions/deploy-pages</code>, and a notice with the published URL. Output <code>page-url</code>. See <a href="#static-sites-github-pages">Static sites</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/wiki-checkout/action.yml">wiki-checkout</a></td>
    <td>Clones the repository's wiki and exports its path in an environment variable (<code>DOCS_WIKI</code>); with a PR number it prefers the wiki branch <code>pr-&lt;number&gt;</code> when it exists.</td>
  </tr>
  <tr>
    <td><a href="actions/wiki-wait/action.yml">wiki-wait</a></td>
    <td>Waits, bounded, until the wiki branch of a merged PR is gone (its texts were published); fails after <code>timeout-seconds</code> saying which PR and run to check.</td>
  </tr>
  <tr>
    <td><a href="actions/wiki-merge/action.yml">wiki-merge</a></td>
    <td>Merges the wiki branch of a PR (<code>pr-&lt;number&gt;</code>, prefix is an input) into the wiki default branch with a merge commit and deletes it. A notice and no change when the branch is missing; a conflict fails and pushes nothing. The token goes to git through the environment, never in a URL or argument. See <a href="#wiki-sync">Wiki sync</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/git/release-publish/action.yml">git/release-publish</a></td>
    <td>Creates or reuses a release, fills its notes (with an optional <code>footer</code>) and uploads optional assets (one path per line). Output <code>created</code>: <code>'true'</code> when this run created the release, <code>'false'</code> when it already existed. Uses the <code>GH_TOKEN</code> of the caller (the bot token).</td>
  </tr>
  <tr>
    <td><a href="actions/git/major-tag-move/action.yml">git/major-tag-move</a></td>
    <td>Moves the major tag (<code>v2</code>) to the published version with a single forced push, with the checkout's credentials. Tagger is the Kings Actions Bot (<code>name</code>/<code>email</code> inputs).</td>
  </tr>
  <tr>
    <td><a href="actions/build/action.yml">build</a></td>
    <td>Runs the repo's own build script (<code>build.bat</code>/<code>build.sh</code>) and exposes the Python of the venv it created.</td>
  </tr>
  <tr>
    <td><a href="actions/app-build/action.yml">app-build</a></td>
    <td>Builds the app <code>.exe</code> on Windows: Python, Nuitka cache, the build script and Nuitka. <code>mode</code> picks <code>onefile</code> (default) or <code>standalone</code>; outputs <code>exe-path</code>, <code>dist-path</code>, <code>app-name</code>.</td>
  </tr>
  <tr>
    <td><a href="actions/nuitka/action.yml">nuitka</a></td>
    <td>Builds the <code>.exe</code> with Nuitka from the entry module metadata (<code>__app_name__</code>, <code>__version__</code>, ...). Plugins, console mode, data and extra arguments are inputs. <code>mode</code>: <code>onefile</code> (default) or <code>standalone</code> (folder <code>dist/&lt;app-name&gt;</code> with <code>&lt;app-name&gt;.exe</code> inside). Outputs <code>exe-path</code>, <code>dist-path</code>, <code>app-name</code>.</td>
  </tr>
  <tr>
    <td><a href="actions/inno-setup/action.yml">inno-setup</a></td>
    <td>Packages a Nuitka standalone folder into a per-user Windows installer with Inno Setup 6 (no admin rights, in-place upgrades by <code>app-id</code>, Start menu and optional desktop shortcut, uninstaller in Apps &amp; features). Installs Inno Setup when missing. The app must hold the mutex <code>&lt;app-name&gt;Mutex</code>; silent updates wait for it. Output <code>installer-path</code>. See <a href="#example-windows-installer">Example: Windows installer</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/release-manifest/action.yml">release-manifest</a></td>
    <td>Writes <code>latest.json</code> for a release asset: version, channel, URL, sha256, size, time, notes and an Ed25519 signature over the canonical JSON of the other fields. Signs with <code>openssl</code>; the key comes from a secret. Output <code>manifest-path</code>. See <a href="#example-windows-installer-and-signed-manifest">Example: Windows installer and signed manifest</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/installer-test/action.yml">installer-test</a></td>
    <td>Tests the real Windows installer on a Windows runner: silent per-user install and footprint, the installed app started and watched for a titled window and no error dialog, an optional update over a previous installer while the app runs, a silent uninstall that leaves user data alone. Logs, events and screenshots are always uploaded. See <a href="#installer-test">Installer test</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/installer-previous/action.yml">installer-previous</a></td>
    <td>Finds the latest published release that ships an installer (a <code>.zip</code> next to <code>latest.json</code>), checks the zip against the manifest's sha256 and unpacks the installer for <code>installer-test</code>. Succeeds with <code>found: false</code> when there is none. Outputs <code>found</code>, <code>setup-path</code>, <code>version</code>.</td>
  </tr>
  <tr>
    <td><a href="actions/installer-inputs/action.yml">installer-inputs</a></td>
    <td>Fails early when an installer release lacks the <code>app-id</code> or the signing-key secret. Used by the app workflows when <code>installer</code> is true.</td>
  </tr>
  <tr>
    <td><a href="actions/app-ci-inputs/action.yml">app-ci-inputs</a></td>
    <td>Fails early when the app's CI is on (<code>ci: true</code>) but <code>runs-on</code> or <code>package</code> is empty. Does nothing while the CI is off.</td>
  </tr>
  <tr>
    <td><a href="actions/pyqt-app-ci/action.yml">pyqt-app-ci</a></td>
    <td>The fast checks of a PyQt app (install, compile, import every module, smoke tests, ruff, unit tests) as steps, after the caller's checkout. Used by the <code>pyqt-app-ci</code> workflow and by <code>app-distribution</code>, so both run the very same checks. See <a href="#pyqt-apps">PyQt apps</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/dev-release-notes/action.yml">dev-release-notes</a></td>
    <td>Writes the release notes of a dev build (branch, commit, run). With <code>ci-skipped: true</code> they open with a warning that CI was skipped and who started the run (<code>github.actor</code>). Output <code>notes</code>, for <code>git/release-publish</code>.</td>
  </tr>
  <tr>
    <td><a href="actions/snapshot-report/action.yml">snapshot-report</a></td>
    <td>Works on the UI snapshot report: <code>classify</code> (outputs and step summary), <code>verify</code> (every story is <code>same</code>), <code>publish</code> (images to the orphan branch <code>snapshots-preview</code> and the sticky PR comment, optional label), <code>guard</code> (may the accept flow run?) and <code>accepted</code> (closes the comment). See <a href="#ui-snapshot-tests">UI snapshot tests</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/snapshot-commit/action.yml">snapshot-commit</a></td>
    <td>Commits and pushes only the files under the <code>baselines</code> folder, as the Kings Actions Bot. No-op when nothing changed. Outputs <code>changed</code> and <code>sha</code>.</td>
  </tr>
  <tr>
    <td><a href="actions/dev-version/action.yml">dev-version</a></td>
    <td>Builds the pre-release version <code>X.Y.Z-dev.&lt;run&gt;</code> (X.Y.Z = the next version) from the pyproject.toml version or the release tags, plus its PEP 440 and all-numeric forms. See <a href="#pre-release-versions">Pre-release versions</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/snapshot-version/action.yml">snapshot-version</a></td>
    <td>Old name of <code>dev-version</code>: identical inputs and outputs, same script. Alias kept until the next major.</td>
  </tr>
  <tr>
    <td><a href="actions/to-zip/action.yml">to-zip</a></td>
    <td>Compresses a file or a folder into a <code>.zip</code> next to it (a folder keeps its own name as the top-level entry).</td>
  </tr>
  <tr>
    <td><a href="actions/python-isort-imports/action.yml">python-isort-imports</a> (alias <code>isort-fix</code>, deprecated)</td>
    <td>Sorts Python imports with isort and reports how many files changed.</td>
  </tr>
  <tr>
    <td><a href="actions/graphify-update/action.yml">graphify-update</a></td>
    <td>Updates the knowledge graph with graphify, forcing the rebuild when the update is refused.</td>
  </tr>
  <tr>
    <td><a href="actions/git/badge-update/action.yml">git/badge-update</a></td>
    <td>Updates the version badge (any color) and the release link in the README.</td>
  </tr>
  <tr>
    <td><a href="actions/git/branch-release/action.yml">git/branch-release</a></td>
    <td>Computes the bump, creates <code>release/&lt;version&gt;</code> and bumps pyproject.toml. Idempotent.</td>
  </tr>
  <tr>
    <td><a href="actions/git/pr-ensure/action.yml">git/pr-ensure</a></td>
    <td>Creates the PR of a branch, or reuses/reopens the existing one.</td>
  </tr>
  <tr>
    <td><a href="actions/git/tag-create/action.yml">git/tag-create</a></td>
    <td>Creates a tag on the current commit, moving it with a forced push when it already exists. Tagger is the Kings Actions Bot (<code>name</code>/<code>email</code> inputs).</td>
  </tr>
  <tr>
    <td><a href="actions/git/tag-delete/action.yml">git/tag-delete</a></td>
    <td>Deletes the test tag of a published version (pattern is an input, default <code>{major}.{minor}-Test</code>).</td>
  </tr>
  <tr>
    <td><a href="actions/git/actions-notice/action.yml">git/actions-notice</a></td>
    <td>Emits a notice annotation when the message is set.</td>
  </tr>
  <tr>
    <td><a href="actions/git/actions-cache-clear/action.yml">git/actions-cache-clear</a></td>
    <td>Deletes an Actions cache entry by key.</td>
  </tr>
  <tr>
    <td><a href="actions/python-ruff-lint/action.yml">python-ruff-lint</a> (alias <code>ruff</code>, deprecated)</td>
    <td>Installs a pinned Ruff and lints the caller's Python with annotations, using the caller's own Ruff config; optionally checks the formatting.</td>
  </tr>
  <tr>
    <td><a href="actions/python-ruff-imports/action.yml">python-ruff-imports</a></td>
    <td>Sorts Python imports with a pinned Ruff (<code>ruff check --select I --fix</code>) and the caller's Ruff config; outputs <code>changed</code> and <code>count</code>, like <code>python-isort-imports</code>.</td>
  </tr>
  <tr>
    <td><a href="actions/python-ruff-format/action.yml">python-ruff-format</a></td>
    <td>Formats Python files with a pinned Ruff (<code>ruff format</code>, the whole file, Black-compatible); outputs <code>changed</code> and <code>count</code> of the files it changed.</td>
  </tr>
  <tr>
    <td><a href="actions/openapi-lint/action.yml">openapi-lint</a></td>
    <td>Lints an OpenAPI description with a pinned Redocly CLI and GitHub annotations, using the caller's own <code>redocly.yaml</code> when there is one.</td>
  </tr>
  <tr>
    <td><a href="actions/openapi-compatibility/action.yml">openapi-compatibility</a></td>
    <td>Fails on breaking changes of an OpenAPI description against the latest <code>X.Y.Z</code> release tag, with a checksum-verified oasdiff over specs bundled by a pinned Redocly CLI; skips with a notice when there is no tag or the spec is new.</td>
  </tr>
  <tr>
    <td><a href="actions/zizmor/action.yml">zizmor</a></td>
    <td>Installs a pinned zizmor and audits workflows and actions offline, with annotations; the config is the input, the caller's <code>zizmor.yml</code> or the bundled default.</td>
  </tr>
  <tr>
    <td><a href="actions/gitleaks/action.yml">gitleaks</a></td>
    <td>Installs a pinned, checksum-verified gitleaks (Linux) and scans every commit of a pull request, or the checkout's history on other events, with redacted error annotations; the caller's <code>.gitleaks.toml</code> and <code>.gitleaksignore</code> apply.</td>
  </tr>
  <tr>
    <td><a href="actions/docs-ci-config/action.yml">docs-ci-config</a></td>
    <td>Resolves the settings of the docs checks: lychee arguments for an offline link and anchor check, the markdownlint globs and the markdownlint config (the caller's own, else the light default shipped in the action folder).</td>
  </tr>
  <tr>
    <td><a href="actions/docs-eval/action.yml">docs-eval</a></td>
    <td>Answers and judges the eval cases of a docs repo with the Claude CLI (read-only tools), writing a job summary table and a JSON result. Fails when no credential is set.</td>
  </tr>
  <tr>
    <td><a href="actions/evidence-check/action.yml">evidence-check</a></td>
    <td>Reads the Notion evidence pages linked in a PR description and fails unless all are in the approved status; the sweep re-runs stale runs of the caller workflow, or only its evidence job (<code>rerun-job</code>). Section, properties, status, escape label, base branch and workflow are inputs; <code>notion-sync</code> adds the optional step that fills the PR on the evidence.</td>
  </tr>
  <tr>
    <td><a href="actions/shell-lint/action.yml">shell-lint</a></td>
    <td>Lints shell scripts (found by extension or shebang): <code>bash -n</code> (plus <code>/bin/bash</code> 3.2 on macOS), shellcheck, forbidden regexes with a bash 3.2 preset, a required shebang, and merge conflict markers in every tracked text file.</td>
  </tr>
  <tr>
    <td><a href="actions/python-check/action.yml">python-check</a></td>
    <td>Sets up Python, optionally installs a requirements file, compiles every <code>.py</code> (annotated syntax errors) and runs <code>unittest discover</code> on a folder.</td>
  </tr>
  <tr>
    <td><a href="actions/bats-run/action.yml">bats-run</a></td>
    <td><b>Alias of shell-unit-test, to be removed at the next major.</b> Installs bats-core, bats-support, bats-assert and bats-file at pinned tags (<code>BATS_LIB_PATH</code> exported) and runs a folder of <code>.bats</code> tests, with a TAP file and a pass/fail job summary.</td>
  </tr>
  <tr>
    <td><a href="actions/node-test/action.yml">node-test</a></td>
    <td><b>Alias of node-unit-test, to be removed at the next major.</b> Sets up Node, runs <code>npm ci</code> where a lockfile exists, <code>node --check</code> on given folders and <code>node --test</code> on a tests folder.</td>
  </tr>
  <tr>
    <td><a href="actions/python-unit-test/action.yml">python-unit-test</a></td>
    <td>Sets up Python, installs the project (<code>.[test]</code> by default), runs pytest or unittest (auto-detected), writes a passed/failed/skipped table to the job summary and uploads files (e.g. image diffs) when the tests fail. <code>qt: true</code> installs the Qt runtime libraries on Linux and sets <code>QT_QPA_PLATFORM=offscreen</code>.</td>
  </tr>
  <tr>
    <td><a href="actions/import-all/action.yml">import-all</a></td>
    <td>Imports every module of a Python package in-process and fails if any import raises, printing each traceback. <code>exclude</code> skips module globs; <code>__main__</code> modules are always skipped; <code>QT_QPA_PLATFORM</code> is only set when <code>qt-platform</code> says so.</td>
  </tr>
  <tr>
    <td><a href="actions/optional-pytest/action.yml">optional-pytest</a></td>
    <td>Runs pytest on a folder when it exists and has tests; otherwise skips with a <code>::notice::</code> and succeeds. Supports <code>ignore</code> paths, a kill <code>timeout</code> and a real (unset) or chosen <code>QT_QPA_PLATFORM</code>.</td>
  </tr>
  <tr>
    <td><a href="actions/coverage-gate/action.yml">coverage-gate</a></td>
    <td>Test coverage gate around a pytest run that happens anyway. <code>part: enable</code> turns pytest-cov on when the project configures coverage; <code>part: check</code> judges the lines a pull request adds or changes (diff-cover, against the merge base) and the total, and writes both numbers and the lines without tests to the job summary and as annotations. See <a href="#example-coverage-gate">Example: coverage gate</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/python-package-build/action.yml">python-package-build</a></td>
    <td>Builds the wheel and sdist with <code>python -m build</code> and uploads them as an artifact. Fails early on a shallow checkout or when tags exist but none is reachable from the commit, when the backend reads the version from git (hatch-vcs, setuptools-scm); a repository with no tag at all builds with a warning (its first release, version <code>0.1.dev</code>). Can check the built files carry an expected version. Outputs <code>dist-dir</code>, <code>version</code> and <code>files</code>.</td>
  </tr>
  <tr>
    <td><a href="actions/python-lock/action.yml">python-lock</a></td>
    <td>Limits every later <code>pip install</code> of the job to the versions in the project's <code>uv.lock</code>, through <code>PIP_CONSTRAINT</code>; uv only reads the lock. Fails when the lock is out of date, does nothing without one. Outputs <code>locked</code>. See <a href="#locked-versions-uvlock">Locked versions</a>.</td>
  </tr>
  <tr>
    <td><a href="actions/shell-unit-test/action.yml">shell-unit-test</a></td>
    <td>New name of <code>bats-run</code>: identical inputs and outputs, same script. <code>bats-run</code> is an alias kept until the next major.</td>
  </tr>
  <tr>
    <td><a href="actions/node-unit-test/action.yml">node-unit-test</a></td>
    <td>New name of <code>node-test</code>: identical inputs, same script. <code>node-test</code> is an alias kept until the next major.</td>
  </tr>
  <tr>
    <td><a href="actions/text-guard/action.yml">text-guard</a></td>
    <td>Fails when a private name (from a secret) appears in a tracked text file; reports file and line only, never the name.</td>
  </tr>
</table>

### Example: assets check

[`assets-check`](actions/assets-check/action.yml) is read-only and runs from any job after a checkout
(it uses the runner's `python3`, nothing to set up). For each folder it checks the tracked files:
SVGs well-formed with no script, event handler, entity or external reference; file names matching
`name-pattern` (lowercase kebab-case by default; `LICENSE*`, `OFL*` and `README*` files, such as a
font's `OFL.txt`, are always allowed); `max-size-mb`; and merge conflict markers. `root` (default `.`)
is the folder that holds the asset folders, and `folders` (default `auto`: every top-level folder of
`root`) limits them.

```yaml
- uses: actions/checkout@v7
  with: {persist-credentials: false}
- uses: Kings-Platform/KingsActions/actions/assets-check@v2
  with:
    root: resources
```

### Example: coverage gate

[`coverage-gate`](actions/coverage-gate/action.yml) wraps the tests the job already runs, so they run once. The
project opts in by configuring coverage (a `[tool.coverage]` table in `pyproject.toml`, or a `.coveragerc`),
which also says what to measure and omit; without one, both parts skip with a notice.

```yaml
- uses: actions/checkout@v7
  with: {fetch-depth: 0, persist-credentials: false}   # diff-cover needs the history
- run: python -m pip install -e ".[test]"
- uses: Kings-Platform/KingsActions/actions/coverage-gate@v2
  with: {part: enable, base-ref: ${{ github.base_ref }}}                                 # sets PYTEST_ADDOPTS for every pytest run after it
- uses: Kings-Platform/KingsActions/actions/optional-pytest@v2
  with: {path: tests}
- uses: Kings-Platform/KingsActions/actions/coverage-gate@v2
  with:
    part: check
    base-ref: ${{ github.base_ref }}
    min-new-code: '80'
    min-total: '80'
```

| Input | Default | What it does |
|---|---|---|
| `part` | | `enable` before the tests, `check` after them |
| `base-ref` | `''` | Base branch of the pull request. Empty (a push) skips the check |
| `min-new-code` | `80` | Minimum coverage, in percent, of the lines the PR adds or changes |
| `min-total` | `80` | Minimum total coverage (lines and branches, as coverage.py counts) |
| `pytest-cov-version`, `diff-cover-version` | pinned | Tool versions installed by `enable` and `check` |
| `working-directory` | `.` | Folder of the project |

- The new lines are `git diff origin/<base>...HEAD`: the diff against the merge base, so a branch that is behind its
  base is not judged for the base's lines. On a `pull_request` checkout (the merge commit) that is exactly the PR's
  own change. A PR that changes no measured file passes the new-code limit.
- `[tool.coverage.run] relative_files = true` is needed when the tests run on a different OS than the report is read.
- On a pull request, `enable` fails when the base branch has the coverage configuration and the PR does not (read with
  `git show origin/<base>:pyproject.toml`), so deleting it cannot switch the gate off; with neither, it skips. `check`
  fails when the tests left no coverage data (e.g. `--no-cov` or `-p no:cov` in `addopts`): no data is red, never green.
  Pass `base-ref` to both parts.
- The limits are only the inputs: the project's `fail_under` and any `[tool.diff_cover]` table are never read, so a
  project cannot move them (a reusable workflow that hardcodes the inputs keeps them out of the caller's hands too).
- The summary lists what the project's coverage configuration omits, so a widened `omit` is visible in review.
- The job summary has both numbers and the new lines without tests; when the gate fails, those lines are annotated on
  the PR (up to 10 ranges, the summary lists all). It writes nothing to the PR and needs no permission.

### Example: workflow audit (zizmor)

`workflow-audit` runs [zizmor](https://docs.zizmor.sh) on the caller's checkout, offline, and
annotates the findings in the PR. Any repo can gate its PRs with it:

```yaml
# <consumer>/.github/workflows/audit.yml
on:
  pull_request:

permissions:
  contents: read

jobs:
  audit:
    uses: Kings-Platform/KingsActions/.github/workflows/workflow-audit.yml@v2
```

| Input | Default | What it does |
|---|---|---|
| `min-severity` | `high` | Lowest severity that fails the job: `informational`, `low`, `medium` or `high`. Findings below it are still not reported, so start at `high` and tighten to `low` once clean |
| `config` | `''` | zizmor config path. Empty = the repo's own `zizmor.yml` or `.github/zizmor.yml`, else the default policy bundled with the action (first-party actions may use a moving major tag, anything else must be pinned by SHA) |
| `path` | `.` | Path to audit |
| `version` | `1.33.1` | zizmor version to install |

### Example: actions flow diff

`actions-flow-diff` compares the PR with its base branch and draws every workflow that changed as a
Mermaid flowchart, in one comment kept up to date on each push. A PR that changes no workflow gets no
comment. The drawing comes from the YAML, through
[Actions Atlas](https://github.com/Kings-Products/actions-atlas): no AI and no secret.

It is a job of the PR workflow, beside the pipeline:

```yaml
# <consumer>/.github/workflows/pr.yml
jobs:
  actions-flow-diff:
    if: ${{ github.event.pull_request.draft != true }}
    permissions:
      contents: read
      pull-requests: write
    uses: Kings-Platform/KingsActions/.github/workflows/actions-flow-diff.yml@v2
```

Don't make it a required check, and don't put it in the `needs` of the job that is: a drawing that
fails must not hold a merge. A change inside a composite action does not show, only the workflow files.

> [!NOTE]
> When another workflow calls this `pr.yml` (`workflow_call`), its calling job must grant
> `pull-requests: write` too: GitHub checks the permissions of every nested job before any `if`, and
> refuses to start the run.

### Example: re-run one job

`job-rerun` makes an event the run could not see count without a new commit: it finds the latest
`pull_request` run of a workflow for the PR's head commit, waits for it to finish and re-runs one job.
It suits a job that reads live PR data (labels, for instance) when that data changes after the run.

```yaml
# <consumer>/.github/workflows/recheck.yml
on:
  pull_request:
    types: [labeled, unlabeled]

permissions: {}

jobs:
  rerun:
    if: ${{ github.event.label.name == 'needs-docs' }}
    runs-on: ubuntu-latest
    permissions:
      actions: write
    steps:
      - uses: Kings-Platform/KingsActions/actions/job-rerun@v2
        with:
          workflow: pr.yml
          job: Docs
```

Inside a called workflow a job is named `<caller job> / <job>`; `job` matches the last part. `head-sha`
and `head-repository` default to the triggering pull request's; the action skips a fork PR, a missing run
and a missing job with a notice, and fails only on an API error.

### Example: auto-merge for CI-only pull requests

`ci-self-update` merges a pull request into the default branch that only touches `.github/` and whose PR and commits are all by an allowed author, with no
label. The GitHub App merges it directly with `--admin` (`gh` applies the ruleset bypass only with it, and GitHub's own auto-merge never does). Run it as the
last job of the PR pipeline, after the job that is the required check: the run itself proves the check is green, so
there is no `workflow_run` workflow (it only fires for workflows already on the default branch, and zizmor rejects
it). A PR that does not qualify is left alone, silently. A temporary failure of GitHub (a 5xx, a rate limit, a timeout, a
base branch that another merge just moved) is tried again up to three times.

`plugin-pipeline` and `scripts-pipeline` already end with this job: pass them the secret
`actions-bot-private-key` to turn it on. A pipeline of the repository's own calls the
[`self-update`](.github/workflows/self-update.yml) workflow, which uses the Kings Actions Bot and accepts only
PRs of the Kings Agent. With `workflows-only: true` it accepts only
`.github/workflows/`, for a repository that keeps code elsewhere in `.github/`:

```yaml
# last job of the PR pipeline
  self-update:
    name: Self-update
    needs: [result]   # the job that is the required check
    if: ${{ !cancelled() && needs.result.result == 'success' && github.event_name == 'pull_request' }}
    permissions: {}
    uses: Kings-Platform/KingsActions/.github/workflows/self-update.yml@v2
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}
```

With another bot or other authors, use the action:

```yaml
# last job of the PR pipeline
  self-update:
    name: Self-update
    needs: [result]   # the job that is the required check
    if: ${{ !cancelled() && needs.result.result == 'success' && github.event_name == 'pull_request' }}
    runs-on: ubuntu-latest
    permissions:
      pull-requests: read
    steps:
      - id: app
        uses: actions/create-github-app-token@v3
        with:
          client-id: ${{ vars.BOT_CLIENT_ID }}
          private-key: ${{ secrets.BOT_PRIVATE_KEY }}
          permission-pull-requests: write
          permission-contents: write

      - uses: Kings-Platform/KingsActions/actions/ci-self-update@v2
        with:
          pr-number: ${{ github.event.pull_request.number }}
          allowed-authors: kings-agent[bot]   # required: logins whose PRs may be merged
          github-token: ${{ steps.app.outputs.token }}
```

The action names no organization or bot: the App comes from the token and the authors from `allowed-authors`. The
bot's App needs `Pull requests` and `Contents` write on the repository and must be a bypass actor of the branch
ruleset (`pull_request` mode). The pipeline's `Result` stays the only required check; `Self-update` is not one.

### Example: gitflow sync

`gitflow-sync-open` and `gitflow-sync-merge` carry `main` back into `develop` with a merge commit, with no human. The first runs
on push to `main`; the second is the last job of the PR pipeline and merges only a PR that carries nothing that is not already on
`main`, so a PR where someone resolved a conflict stays for a person. Both use a GitHub App token; the App must be a bypass actor
of the `develop` ruleset, and the sync branch needs no protection.

```yaml
# workflow on push to main
jobs:
  sync:
    runs-on: ubuntu-latest
    permissions: {}
    steps:
      - id: app
        uses: actions/create-github-app-token@v3
        with:
          client-id: ${{ vars.BOT_CLIENT_ID }}
          private-key: ${{ secrets.BOT_PRIVATE_KEY }}
          permission-contents: write
          permission-pull-requests: write
          permission-issues: write

      - uses: Kings-Platform/KingsActions/actions/gitflow-sync-open@v2
        with:
          labels: sync   # optional, must exist
          notify: octocat   # optional login, mentioned on a conflict
          github-token: ${{ steps.app.outputs.token }}

# last job of the pull request pipeline, after the job that is the required check
  sync-merge:
    needs: [result]
    if: ${{ success() && github.event_name == 'pull_request' && github.base_ref == 'develop' }}
    runs-on: ubuntu-latest
    permissions:
      pull-requests: read
    steps:
      - id: app
        uses: actions/create-github-app-token@v3
        with:
          client-id: ${{ vars.BOT_CLIENT_ID }}
          private-key: ${{ secrets.BOT_PRIVATE_KEY }}
          permission-pull-requests: write
          permission-contents: write

      - uses: Kings-Platform/KingsActions/actions/gitflow-sync-merge@v2
        with:
          pr-number: ${{ github.event.pull_request.number }}
          allowed-authors: my-bot[bot]
          github-token: ${{ steps.app.outputs.token }}
```

### Example: artifact link

`artifact-link` gives a reviewer the browsable link of an uploaded HTML file, in the run summary and in one PR
comment that lists every round. The caller adds its own run suffix to `text`; the action uses it as given.

```yaml
    permissions:
      pull-requests: write
    steps:
      - id: upload
        uses: actions/upload-artifact@v7
        with:
          path: evidence.html
          archive: false
          if-no-files-found: ignore

      - uses: actions/setup-python@v7
        with:
          python-version: '3.13'

      - uses: Kings-Platform/KingsActions/actions/artifact-link@v2
        with:
          url: ${{ steps.upload.outputs.artifact-url }}   # empty when nothing was uploaded: a notice, no error
          text: "Regression evidence - 6.1.0 - #${{ github.run_number }}"
          title: Regression evidence
          key: regression   # one comment per key: lowercase letters, digits and hyphens
          status: ${{ job.status }}
```

### Example: evidence check

`evidence-check` makes a PR gate depend on Notion: its job fails when a Notion evidence page linked
in the PR description is not approved. The description needs a markdown section (heading = input
`section`) with the links. Rules, in order:

| Case | Result |
|---|---|
| Draft PR (`skip-drafts`) | Passes with a notice, Notion is not called |
| PR carries the `skip-label` | Passes |
| No evidence link in the section | Passes, unless `require-evidence: 'true'` |
| Every linked evidence approved | Passes |
| Any linked evidence missing, pending or not referencing the PR | **Fails** |
| Notion or GitHub unreachable, bad token | **Fails as an error**, never as "not approved" |

A linked page that is not an evidence is **ignored**: one the integration cannot read (404/403) or
that lives outside `data-source-id` (a task card, a tracker page). It emits a `::warning` and is
listed in the job summary by id only, as "ignored (not an evidence)". Evidence rows show the page's
unique ID when it has one (`EVD-7 — <title>`). Prefer keeping tracker and card links in their own
section.

The evidence is **one job of the PR workflow** (`pr.yml`, see [the four flows](.github/workflows/README.md)),
beside the tests, and `Result` waits for it, so the result shows on the PR itself. Three small pieces
make it work; the first is the gate, the other two keep it current without repeating the tests.

**(a) The job in `pr.yml`.** It evaluates the PR (read fresh from the API, not from the event snapshot):

```yaml
# <consumer>/.github/workflows/pr.yml (next to verify, tests and result)
  evidence:
    name: Evidence
    needs: verify    # not worth a Notion call while Verify is red; skipped, it is left alone by the sweep
    # The merge into main runs the same file, and a push has no description to read.
    if: ${{ github.event_name == 'pull_request' }}
    permissions:
      actions: write
      pull-requests: read
      contents: read
    uses: Kings-Platform/KingsActions/.github/workflows/evidence-check.yml@v2
    with:
      data-source-id: <evidence database data source id>
      approved-status: Approved
    secrets:
      notion-token: ${{ secrets.NOTION_EVIDENCE_TOKEN }}

  result:
    needs: [verify, tests, evidence]   # and allow-skipped: evidence, for the run on main
```

The job shows in the PR checks as `Evidence / evidence` (caller job name, then the job of the reusable
workflow). `Result` stays the only required check.

**(b) The sweep, a file that only dispatches.** A webhook (or a Notion automation) dispatches the
workflow file `pre-merge.yml` when an evidence is approved. The sweep runs from the default branch,
finds the PR's runs of the PR workflow, reads the **conclusion of the evidence job** in the latest
attempt (not the run's, which mixes the tests) and re-runs only that job, plus the jobs that need it
(`Result`), through `POST /actions/jobs/{id}/rerun`. The tests are not repeated:

```yaml
# <consumer>/.github/workflows/pre-merge.yml
name: pre-merge

on:
  workflow_dispatch:  # what the webhook triggers; there is no pull_request here

permissions: {}

jobs:
  evidence:
    permissions:
      actions: write
      pull-requests: read
      contents: read
    uses: Kings-Platform/KingsActions/.github/workflows/evidence-check.yml@v2
    with:
      data-source-id: <evidence database data source id>
      rerun-workflow: pr.yml
      rerun-job: Evidence
    secrets:
      notion-token: ${{ secrets.NOTION_EVIDENCE_TOKEN }}
```

While some branches still carry the previous layout (the evidence as a job of a `pre-merge.yml` that
also ran on `pull_request`), list both files: `rerun-workflow: pr.yml, pre-merge.yml`. Each PR is
served by the run its branch has; a file with no run for the commit (or that does not exist) is
skipped. The previous layout's job is `evidence / evidence`, which `rerun-job: Evidence` also finds
(see the table). Drop `pre-merge.yml` from the list once no open PR uses it.

**(c) The edited helper.** A PR description edit fires no workflow of the PR, so a link added after
the checks ran would wait for the next push. The same file that calls
[`pr-title-recheck`](.github/workflows/pr-title-recheck.yml) on `edited` also rechecks the evidence
when `data-source-id` is given: it evaluates the PR (labels as they are now) and re-runs the evidence
job only when its conclusion differs from the verdict, waiting for a run still in progress
(`wait-seconds`). It runs after the title job, so a Verify re-run has finished first:

```yaml
# <consumer>/.github/workflows/title-recheck.yml
name: title-recheck
on:
  pull_request:
    types: [edited]
permissions: {}
jobs:
  recheck:
    permissions:
      actions: write
      pull-requests: read
    uses: Kings-Platform/KingsActions/.github/workflows/pr-title-recheck.yml@v2
    with:
      workflow: pr.yml
      data-source-id: <evidence database data source id>
      rerun-workflow: pr.yml, pre-merge.yml
      rerun-job: Evidence
    secrets:
      notion-token: ${{ secrets.NOTION_EVIDENCE_TOKEN }}
```

The evidence inputs of the helper (`section`, `status-property`, `approved-status`, `pr-property`,
`skip-label`, `require-evidence`, `skip-drafts`) are the ones of `evidence-check` and must match what
(a) passes. Without `data-source-id` the helper is the title recheck it always was.

**Labels.** The `skip-label` is read live at each evaluation, but nothing listens to label events: a
consumer that did would start an extra workflow every time a PR is opened with labels. After adding
or removing the label, re-run the `Evidence` job by hand, or edit the description (any edit): the
helper re-evaluates with the label as it is now.

Without `rerun-job` nothing changes for a consumer that keeps the evidence as a job of its own workflow
(`pre-merge`, running on `pull_request` and `workflow_dispatch`): the sweep compares the **run's**
conclusion and re-runs the whole run.

On `pull_request` the job evaluates the PR. On `workflow_dispatch` and `schedule` it sweeps the open
PRs instead and, for each non-draft PR of the repo (forks are skipped), finds the `pull_request` runs
of `rerun-workflow` for the PR's head commit and compares the evaluation with their conclusion (the
conclusion of `rerun-job` in the latest attempt, when set). That is how an approval made in Notion
reaches the PR. The sweep never fails because a PR is not approved, only on real errors. A re-run
needs the run to be complete, so the sweep (the one dispatched by the Notion webhook included, and
a sweep of one PR with `pr-number`) first judges every PR whose runs are finished, then polls the
others together every 15 s, up to `wait-seconds` in all (default 1200, shared by the whole sweep;
`0` does not wait). Each poll reads the PR again: a push brings new runs to judge, a closed PR is
dropped. This is how an approval that arrives while the PR's run is still in `Tests` reaches an
`Evidence` job that already failed. A PR still waiting at the deadline gets a warning. No input is
needed to get this. Skipped,
with a log line: a PR with no run yet, a job skipped because an earlier job
failed (there is no verdict to correct until that is fixed) and a run too old to be re-run (a
warning). A run with no job of that name is a warning.

| Input | Default | What it does |
|---|---|---|
| `data-source-id` | required | Data source of the evidence database; a linked page from anywhere else is ignored |
| `section` | `Evidence` | Heading of the PR description section that holds the links (pass a translated heading if needed) |
| `status-property` | `Status` | Status property of the evidence page (`status` or `select` type) |
| `approved-status` | `Approved` | Value that counts as approved |
| `pr-property` | `''` | Optional property that must reference the PR URL (`url`, `rich_text` or `title`; the PR number is matched exactly). An evidence whose property is missing or unreadable is not approved |
| `skip-label` | `no-evidence` | PR label that passes the job with "skipped by label" |
| `require-evidence` | `'false'` | `'true'` fails a PR with no evidence link in the section |
| `skip-drafts` | `'true'` | Draft PRs are not evaluated. Add `ready_for_review` and `converted_to_draft` to the `pull_request` types so the job runs again when the draft state changes |
| `base` | `''` | Sweep only the open PRs targeting this branch |
| `rerun-workflow` | `''` | File name of the workflow whose runs the sweep re-runs, or a comma separated list (`pr.yml, pre-merge.yml`) for branches on different layouts; a listed file that does not exist is skipped. Empty = the workflow that is running (`GITHUB_WORKFLOW_REF`, which names the caller, not this repo's reusable workflow) |
| `rerun-job` | `''` | Name of the evidence job in that workflow. Set: the sweep judges that job's conclusion and re-runs only it and its dependents. Matched by ` / ` segments, ignoring case, so `Evidence` finds `Evidence`, `Evidence / evidence`, `pipeline / Evidence / evidence` and the previous layout's `evidence / evidence`. Empty = judge and re-run the whole run |

The `notion-token` secret is a read-only Notion integration shared with the evidence database.

#### Optional step 2: fill the PR on the evidence

With `notion-sync: 'true'` a second step runs after the verification (even when it failed: the link
is useful regardless of approval) and writes the PR on every evidence page found in the PR's
section. Only an **empty** property is filled: the first PR keeps the evidence when a later one (an
epic merged to its base) cites it too. To move an evidence to another PR, clear the property. It runs only on `pull_request` events, never in the sweep, and **never fails the job**: a
Notion error becomes a `::warning` and a line in the job summary, the verification decides pass or
fail.

| Input / secret | Default | What it does |
|---|---|---|
| `notion-sync` | `'false'` | `'true'` turns the step on |
| `pr-url-property` | `PR` | `url` property of the evidence page that receives the PR link |
| `pr-relation-property` | `''` | Relation property that receives the matching page of a synced PR table; empty = only the URL. The target is read from the evidence database schema and searched by its `PR Number` property (when several repositories share the table, the page whose title equals the PR title wins). Not found: a warning, no relation is set. Existing relations are kept |
| `notion-sync-token` (secret) | none | Notion integration with **write** access to the evidence database; required when `notion-sync` is `'true'` |

```yaml
jobs:
  evidence:
    uses: Kings-Platform/KingsActions/.github/workflows/evidence-check.yml@v2
    with:
      data-source-id: <evidence database data source id>
      notion-sync: 'true'
      pr-relation-property: GitHub
    secrets:
      notion-token: ${{ secrets.NOTION_EVIDENCE_TOKEN }}
      notion-sync-token: ${{ secrets.NOTION_EVIDENCE_SYNC_TOKEN }}
```

> [!NOTE]
> - `Result` is what to require. A consumer that gates on the evidence job itself adds its name in the PR checks (`Evidence / evidence`).
> - Re-running needs `actions: write` in the caller; without it the sweep fails with a message that says so.
> - Scheduled workflows only run from the default branch, and GitHub disables schedules after 60 days without repo activity.
> - Commits pushed with `GITHUB_TOKEN` do not trigger workflows; the sweep covers them.
> - PRs from forks get a read-only token and no secrets, so the job cannot evaluate them.

To react in seconds when the evidence Status changes, a webhook can call `workflow_dispatch`; see
[`webhook-dispatch`](https://github.com/Kings-Platform/KingsWorkers/tree/main/workers/webhook-dispatch)
in Kings-Platform/KingsWorkers.

### Example: dev release, release PR and code standardization

Permissions propagate from the caller, so each caller grants what the workflow needs:

| Workflow | Caller permissions | Inputs |
|---|---|---|
| `app-dev-release` | `contents: write`, `actions: write` | `bump` (`patch`, `minor` or `major`) and the same Nuitka inputs as `app-distribution` (`tag-prefix`, `build-args`, `plugins`, `console-mode`, `include-data-dir`, `include-package-data`, `extra-args`, `clear-cache`), plus `ci`, `skip-ci` and the CI inputs ([below](#app-ci-before-the-build)). Publishes a pre-release `X.Y.Z-dev.<run>` ([format](#pre-release-versions)) on the triggering commit |
| `pr-release` | `contents: write`, `pull-requests: write` | `branch` and `bump` (required), `target` (`main`), `tag-prefix` (`''`), `badge-color` (`orange`) |

Both take the optional secret `actions-bot-private-key` (see [Writing as the Kings Actions
Bot](#writing-as-the-kings-actions-bot)). With it, `pr-release` opens the PR as the bot, so the PR's
checks run and the repo setting **Allow GitHub Actions to create and approve pull requests** is not
needed (and the caller grants `pull-requests: write` only for the fallback). Without it the workflow
uses `GITHUB_TOKEN`: that setting must be on, and commits and PRs it creates do not trigger other
workflows.

### Example: build and release a Windows app

`app-distribution` builds the executable with Nuitka and publishes it. The entry module (the
pyproject.toml project name) must expose `__app_name__`, `__version__`, `__icon_win__`,
`__company__`, `__description__` and `__copyright__`; every Nuitka option is an input.

```yaml
# <consumer>/.github/workflows/release.yml
on:
  push:
    branches: [main]
    paths: ['pyproject.toml']

permissions:
  contents: write
  pull-requests: read
  actions: write

jobs:
  release:
    uses: Kings-Platform/KingsActions/.github/workflows/app-distribution.yml@v2
    with:
      tag-prefix: v
      build-args: build
      plugins: pyqt6
      console-mode: disable
      include-data-dir: '{entry}/assets={entry}/assets'
      include-package-data: tzdata
      extra-args: '--include-module=my_plugin'
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}
```

| Input | Default | What it does |
|---|---|---|
| `tag-prefix` | `''` | Prefix of the tag and release name |
| `test-tag-pattern` | `{major}.{minor}-Test` | Test tag deleted after publishing (empty = none) |
| `build-args` | `''` | Argument for the repo's `build.bat`/`build.sh` |
| `plugins` | `''` | Space-separated Nuitka plugins |
| `console-mode` | `disable` | `--windows-console-mode` value |
| `include-data-dir` | `''` | Space-separated `<source>=<target>` dirs; `{entry}` is the entry module name |
| `include-package-data` | `''` | Space-separated packages whose data files to embed |
| `extra-args` | `''` | Extra Nuitka arguments, POSIX shell-quoted on every OS: quote values with spaces and use forward slashes in paths |
| `clear-cache` | `false` | Clears the Nuitka cache before building |
| `installer` | `false` | Ships an installer and a signed manifest instead of the bare `.exe`, after testing it (see [below](#example-windows-installer-and-signed-manifest)) |
| `app-id` | `''` | Stable GUID of the app for the installer. Required when `installer` is `true` |
| `installer-test-update`, `installer-test-seconds`, `installer-test-window-title`, `installer-test-allow-dialog`, `installer-test-error-title`, `installer-test-user-data-dir`, `installer-test-app-log` | see [Installer test](#installer-test) | Tune the installer test; the defaults need nothing from the app |
| `ci` | `false` | Runs `pyqt-app-ci` before the build, when the version changed. Cannot be skipped. Also takes the CI inputs (`runs-on` and `package` required then, [details](#app-ci-before-the-build)) |

Outputs, for a job that runs after the release (for instance [`site-publish`](#static-sites-github-pages)):

| Output | Value |
|---|---|
| `released` | `'true'` only when this run published the release. Empty when nothing was published (version unchanged, CI red, installer test failed or skipped); `'false'` when the release already existed and was reused |
| `tag` | The tag this run created (`<tag-prefix><version>`); empty when nothing was published |

### App CI before the build

`app-distribution`, `app-dev-release` and `app-snapshot` can run [`pyqt-app-ci`](#pyqt-apps) before the
build. It is **opt-in** with `ci: true` and off by default, so a caller that does not set it behaves as
before; turning it on by default would add a CI run (and a way to fail) to every consumer. `ci` is a job
between the first one and the build, so the graph reads `validation` → `ci` → build → publish (the dev
release calls its first job `dev-version`). `app-distribution` has no separate `ci` job: it runs the
[`pyqt-app-ci` action](actions/pyqt-app-ci/action.yml) as the first steps of its Windows build job, on the
`runs-on` runner, so the checks and the build share one runner. The CI inputs keep the names, types and defaults of
`pyqt-app-ci` (`timeout`, `python-version`, `install`, `import-exclude`, `smoke-tests`, `smoke-timeout`,
`tests`, `ruff`, `ruff-version`); its two required ones, `runs-on` and `package`, are empty by default
and required **when `ci` is true** (the first job fails before any build when one is missing). The runner
is the caller's choice: use a Windows one (`windows-2025`), where Qt has its real platform.

| Workflow | CI | Skipping it |
|---|---|---|
| `app-distribution` | Only when the version changed: with nothing to publish, no CI is spent. A failing or cancelled CI never builds or publishes | Not possible once `ci` is on |
| `app-dev-release`, `app-snapshot` | Before the build. A failing or cancelled CI never builds | `skip-ci: true` skips the CI and builds anyway. The pre-release notes then start with a warning that CI was skipped and who started the run |

`skip-ci` does nothing while `ci` is off (there was no CI to skip, so there is no warning either).
`pyqt-app-ci` replaces an older run of the same workflow and ref only on a pull request, so on `main` a
merge's CI finishes; GitHub still drops a run that is *pending* behind two newer ones.

```yaml
# <consumer>/.github/workflows/dev-release.yml
on:
  workflow_dispatch:
    inputs:
      skip-ci:
        description: Build the dev release without running the CI first
        type: boolean
        default: false

permissions: {}

jobs:
  dev-release:
    permissions:
      contents: write
      actions: write
    uses: Kings-Platform/KingsActions/.github/workflows/app-dev-release.yml@v2
    with:
      tag-prefix: v
      plugins: pyqt6
      ci: true
      skip-ci: ${{ inputs.skip-ci }}
      runs-on: windows-2025
      package: my_app
      install: .[test]
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}
```

```yaml
# <consumer>/.github/workflows/release.yml (the official version: no skip option)
jobs:
  release:
    permissions:
      contents: write
      pull-requests: read
      actions: write
    uses: Kings-Platform/KingsActions/.github/workflows/app-distribution.yml@v2
    with:
      tag-prefix: v
      plugins: pyqt6
      ci: true
      runs-on: windows-2025
      package: my_app
      install: .[test]
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}
```

The `ci` job's permissions are `contents: read`; the caller's are the same or wider, so nothing else
changes. A job after a skipped `ci` would be skipped too by GitHub's implicit `success()`, so every job
after `ci` tests its ancestors with `!cancelled()` instead (as in `plugin-release`'s `deploy`).

### Example: Windows installer

`inno-setup` turns the standalone folder from `nuitka` into a per-user installer: no admin rights,
installed under `%LOCALAPPDATA%\Programs\<app-name>`, registered in Apps & features. A silent
install (`/SILENT`) relaunches the app afterwards; an interactive one offers to launch it.

```yaml
- id: nuitka
  uses: Kings-Platform/KingsActions/actions/nuitka@v2
  with:
    mode: standalone

- id: installer
  uses: Kings-Platform/KingsActions/actions/inno-setup@v2
  with:
    dist-path: ${{ steps.nuitka.outputs.dist-path }}
    app-name: My App
    version: 1.2.3
    publisher: Acme
    app-id: A1B2C3D4-0000-4000-8000-000000000000
    icon: assets/icon.ico
```

| Input | Default | What it does |
|---|---|---|
| `dist-path` | required | Folder to package |
| `app-name`, `version`, `publisher` | required | Shown by the installer and in Apps & features |
| `app-id` | required | Stable GUID, the same in every release: it is what makes a new installer upgrade the old one in place |
| `exe-name` | `<app-name>.exe` | Main executable inside the folder |
| `icon` | `''` | `.ico` of the installer |
| `output-dir` | `dist/installer` | Where the installer is written |
| `desktop-icon` | `true` | Offers a desktop shortcut |
| `mutex-wait-seconds` | `15` | How long a silent install waits for the running app to release its mutex |
| `relaunch-args` | `--relaunched` | Arguments of the relaunch after a silent install (empty = none) |
| `inno-version` | `''` | Inno Setup version to install when missing (empty = latest) |

Outputs: `installer-path`, `installer-name` (the file name) and `installer-sha256` (lowercase hex).

**What the app must do for in-place updates.** `AppMutex=<app-name>Mutex` alone is not enough:
under `/SUPPRESSMSGBOXES` Setup aborts when it finds the app running instead of waiting. The
installer therefore has a `[Code]` `InitializeSetup` that polls the mutex for `mutex-wait-seconds`,
and the app has to cooperate:

1. At startup, create the mutex `<app-name>Mutex` with `CreateMutexW` and keep it for the life of
   the process.
2. To update, launch the downloaded installer with
   `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /LOG=<file>` through
   `CreateProcess` (not ShellExecute) with `DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`. Try
   `CREATE_BREAKAWAY_FROM_JOB` first and repeat without it on `OSError` (it is denied inside some
   job objects).
3. Remove the `Zone.Identifier` stream (`path + ":Zone.Identifier"`, ignoring "not found") before
   launching, then quit right away. Setup waits for the mutex, installs and relaunches the app with
   `relaunch-args`.

### Example: Windows installer and signed manifest

`app-distribution`, `app-dev-release` (and its alias `app-snapshot`) take `installer: true`. The
default `false` keeps today's behaviour. With it, the workflow:

1. builds with Nuitka `mode: standalone` and packages the folder with `inno-setup` (publisher is the
   entry module's `__company__`, `app-id` is the input);
2. tests that installer for real, on a second Windows runner ([Installer test](#installer-test)); a
   failure stops here and nothing is published;
3. zips the installer as `<app-name> <version>.zip`;
4. writes `latest.json` with `release-manifest`;
5. publishes both files as assets of the release.

```yaml
jobs:
  release:
    uses: Kings-Platform/KingsActions/.github/workflows/app-distribution.yml@v2
    with:
      installer: true
      app-id: A1B2C3D4-0000-4000-8000-000000000000
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}
      release-signing-key: ${{ secrets.RELEASE_SIGNING_KEY }}
```

`app-id` and the secret `release-signing-key` are required when `installer` is `true`; the
workflow fails in its first job otherwise. `app-distribution` writes the `stable` channel manifest.
`app-dev-release` writes a `dev` one and attaches it to the pre-release only: GitHub's `latest`
release ignores pre-releases, so `releases/latest/download/latest.json` keeps serving the stable
manifest.

`latest.json`:

```json
{
  "version": "1.2.3",
  "channel": "stable",
  "url": "https://github.com/<owner>/<repo>/releases/download/v1.2.3/My.App.1.2.3.zip",
  "sha256": "<hex>",
  "size": 12345678,
  "published_at": "2026-01-02T03:04:05Z",
  "notes": "",
  "signature": "<base64>"
}
```

**Signature rule (what the app verifies).** `signature` is the base64 of the Ed25519 signature
over the UTF-8 bytes of the canonical JSON of **all the other fields**: the object without
`signature`, keys sorted, no spaces (`separators=(",", ":")`), non-ASCII characters written as is
(`ensure_ascii=False`). In Python:

```python
fields = {k: v for k, v in manifest.items() if k != "signature"}
message = json.dumps(fields, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
public_key.verify(base64.b64decode(manifest["signature"]), message)  # cryptography Ed25519PublicKey
```

The app embeds the public key; after verifying, it compares the downloaded asset with `sha256`
and `size`.

`release-manifest` inputs:

| Input | Default | What it does |
|---|---|---|
| `asset-path` | required | The zip: hashed for `sha256` and `size`. `latest.json` is written next to it |
| `version` | required | Release version |
| `asset-url` | required | Public download URL of the asset. `{file}` stands for the asset name as GitHub serves it (spaces become dots) |
| `channel` | `stable` | Update channel |
| `notes` | `''` | Notes shown by the app |
| `signing-key` | required | Ed25519 private key, PEM or base64 of the raw 32-byte seed. Pass it from a secret |

The key goes through a `0600` temp file to `openssl pkeyutl -sign -rawin` (OpenSSL 3+, on every
GitHub-hosted runner): no `pip install`, so no network or extra dependency in the signing step. A
missing or invalid key fails with `::error title=release-manifest::`. Generate a key with
`openssl genpkey -algorithm ed25519`; the public key is `openssl pkey -in key.pem -pubout`.

### Installer test

A green Nuitka build says nothing about whether the app starts: package data missing from the `.exe`,
a DLL that was not bundled or a wrong version in the installer all pass the build. With
`installer: true`, `app-dev-release` adds a job, `installer-test`, between the build and
`release-publish`. It downloads the `exe` artifact, the very file `release-publish` then renames, zips
and publishes, and runs [`installer-test`](actions/installer-test/action.yml) on it. `app-distribution`
runs the same action as a step of its single Windows job, on the installer the build step just made
and before that file is uploaded. In both, nothing is published unless it passes, and an official
release has no way to skip it.

```text
validation -> app-distribution (ci, build, installer, test) -> release-publish   (app-distribution)
dev-version -> ci -> build -> installer-test -> release-publish     (app-dev-release)
```

The test runs these steps in order; the first one that fails ends the run (the rest are marked
skipped), the job names the step in an `::error` and a table with the time of each step goes to the job
summary:

| Step | What it checks |
|---|---|
| `install` | Silent per-user install (`/VERYSILENT /SUPPRESSMSGBOXES /NORESTART`). The folder `%LOCALAPPDATA%\Programs\<app-name>`, the executable, the uninstall entry in **HKCU** with `DisplayVersion` equal to `version`, the Start menu shortcut. **Nothing** in HKLM (by `app-id` and by `DisplayName`) or in Program Files |
| `start` | Starts the installed executable. For `alive-seconds` it must stay alive, with at least one top-level window with a title, **no error window** and no hung window, and no `Application Error` event in the Windows log for its executable. A screenshot is saved |
| `update` | Only with a previous installer. Clears the machine, installs the previous version, starts it, runs the new installer detached with the updater's exact silent flags while the app runs, closes the app as the updater does when it quits, and waits for the `DisplayVersion` to become the new one **and** the app to be running again (relaunched by the installer). The relaunched app goes through the same window checks |
| `uninstall` | Silent uninstall. The install folder (no file left behind) and the uninstall entry are gone, and the user data outside the install folder is untouched: a marker file put in `%APPDATA%\<app-name>` (or `installer-test-user-data-dir`) and every file that was there still exist |

Every step has a bounded time: `step-timeout` (180 s) for an install or uninstall, `update-timeout`
(120 s) for the update, `alive-seconds` for the start. The report (`installer-test-report` artifact,
always uploaded) has the Inno `/LOG` of each install, the Application events (`events.xml`), the list
of windows seen (`windows-*.json`), the app's stdout and stderr, the app's own log when
`installer-test-app-log` is set, the screenshots and `installer-test.json`. Processes are stopped and the app
uninstalled at the end whatever happened.

**Telling an error dialog from the app.** A frozen executable that cannot find its files usually
does not crash: it shows a message box and waits, so "the process is alive" proves nothing. Each
visible window of the app (any process started from the install folder) is classified, and a
Windows Error Reporting window (`WerFault.exe`) is always an error:

| Window | Verdict |
|---|---|
| Title matches `installer-test-window-title` | The main window |
| Title matches `installer-test-allow-dialog` | Expected, ignored |
| Native dialog (class `#32770`): what Windows and the Nuitka bootstrap show | Error, with the dialog's text in the message |
| Title or dialog text matches the error list (`error`, `fatal`, `exception`, `traceback`, `failed`, `cannot`, `unable`, `crash`, `stopped working`, `not responding`, `missing`, `not found`, `could not`; replace it with `installer-test-error-title`) | Error |
| A dialog-like window: owned by another window, a modal frame or no minimise and maximise box (a `QMessageBox` titled with the app name, for one) | Error: an unexpected dialog at startup |
| Any other window with a title | The main window |

The test needs at least one main window and no error window. The three expected knobs for an app
with a first-run dialog or an unusual title are `installer-test-window-title` (what the main window
is called) and `installer-test-allow-dialog` (which dialogs are fine).

**The previous version.** [`installer-previous`](actions/installer-previous/action.yml) takes the
latest published release that has a `.zip` and a `latest.json` (it checks the zip against the sha256
in the manifest and unpacks the installer). `app-distribution` looks at official releases only;
`app-dev-release` also at pre-releases, since a tester updates from whatever was published last. When
there is none, the step prints a notice and the update test is skipped; `installer-test-update: false`
turns it off. The previous version must differ from the new one, or the update cannot be proven.

**Turning it off on a dev version.** `app-dev-release` has `skip-installer-test` (off by default). It
publishes the pre-release without the test, and the release notes then open with a warning that says
the installer was not tested and who started the run (`skip-ci` has the same warning for the CI).
`skip-ci` does not skip this test: the two are independent. `app-distribution` has no such input.

```yaml
# <consumer>/.github/workflows/release.yml: the defaults need nothing more
jobs:
  release:
    uses: Kings-Platform/KingsActions/.github/workflows/app-distribution.yml@v2
    with:
      installer: true
      app-id: A1B2C3D4-0000-4000-8000-000000000000
      # Only when the defaults do not fit the app:
      installer-test-window-title: '^My App'
      installer-test-seconds: 20
      installer-test-app-log: '%APPDATA%\My App\app.log'
```

The graph guards against GitHub's implicit `success()`: when `ci` is skipped (off, `skip-ci`, an
unchanged version), the jobs after it would be skipped too, so `installer-test` and `release-publish`
test their ancestors by hand with `!cancelled()`. `release-publish` publishes when the build passed and
either there is no installer, the test was skipped on purpose (`skip-installer-test`) or it passed;
a failed, cancelled or skipped-by-accident test never publishes. `tests/test_ci_gates.py` runs the
graphs through every combination.

#### In a pull request: `installer-check`

A Nuitka build takes minutes, so it does not belong on every pull request. The reusable workflow
[`installer-check.yml`](.github/workflows/installer-check.yml) builds the installer as the release does
and runs the same test on it, with nothing published and no secret. It restores the Nuitka cache the
release builds saved on the base branch, so a release PR pays for the changed files only. Run it on the
release PR (`release/*` into `main`), in parallel with the tests, and let `Result` treat it as skipped
everywhere else:

```yaml
# <consumer>/.github/workflows/pr.yml
jobs:
  verify: ...
  tests:
    needs: verify
    ...
  installer:
    needs: verify
    if: ${{ startsWith(github.head_ref, 'release/') && github.base_ref == 'main' }}
    permissions:
      contents: read
    uses: Kings-Platform/KingsActions/.github/workflows/installer-check.yml@v2
    with:
      app-id: A1B2C3D4-0000-4000-8000-000000000000
      plugins: pyqt6
      include-package-data: tzdata
  result:
    needs: [verify, tests, installer]
    if: ${{ always() }}
    runs-on: ubuntu-latest
    steps:
      - uses: Kings-Platform/KingsActions/actions/jobs-result@v2
        with:
          needs: ${{ toJSON(needs) }}
          allow-skipped: installer
```

To hand the tested installer to a later job (a regression that installs and drives the app, for instance), set
`installer-artifact` to the artifact name. The `.exe` is uploaded after the test passed, and the workflow
outputs `installer-name` and `installer-sha256` (lowercase hex) so the next job can check it downloaded the
file that was tested. Empty (the default) keeps nothing and the outputs stay filled anyway.

```yaml
  installer:
    uses: Kings-Platform/KingsActions/.github/workflows/installer-check.yml@v2
    with:
      app-id: A1B2C3D4-0000-4000-8000-000000000000
      installer-artifact: installer
  regression:
    needs: installer
    runs-on: windows-latest
    steps:
      - uses: actions/download-artifact@v8
        with:
          name: installer
      - run: python check.py "${{ needs.installer.outputs.installer-name }}" "${{ needs.installer.outputs.installer-sha256 }}"
```

`installer-check` takes the same build inputs as the release workflows (`plugins`, `include-data-dir`,
`include-package-data`, `extra-args`, ...) and the `installer-test-*` ones; copy them from the release
caller so the PR builds what the release builds. `version` is only what the test installer carries
(`0.0.0` by default).

`Result` is the one required check, so a skipped job has to count as passing, but only this one:
`allow-skipped: installer` lists it, while `verify` and `tests` still fail `Result` when skipped. That
is safe because every ancestor of `installer` (`verify`) is also a `needs` of `Result`: when `verify`
fails, `installer` is skipped and `Result` still goes red through `verify`. A failed or cancelled
`installer` fails `Result` as usual. A job that needs `installer` would be skipped with it by the
implicit `success()`; none does here, and one that should run anyway needs `!cancelled()` in its `if`.

</br>

---

## Delivery graph standard

> [!NOTE]
> This is the detail of flows 3 and 4 of [the four flows](.github/workflows/README.md), the standard every
> repository follows.

Every workflow that delivers on a push to `main` shows the same boxes, in this order:
`ci` → `release` → `deploy`. A repository with a static site has one more deploy box, `deploy / site`; each box
is then named after where it takes the release, as in `deploy / tag` and `deploy / package`.

| Box | What it does | Permissions |
|---|---|---|
| `ci` | Lint, tests and build check of that commit. `release` has `needs: ci`, so a failing check never releases | `contents: read` |
| `release` | Its **first step** reads the release type from the PR title or label (`pr-title-check`, `required: 'false'`; a merged PR with no type and no label still fails it, see [Versioning](#versioning)). Every later step has an `if:` on `major`, `minor` or `patch`, so with `none` (or a direct push with no type) the job ends **green** at that step with `released: 'false'`. Otherwise it computes the version and creates the tag and the GitHub Release (plugins: also the single bot commit with `plugin.json` and `RELEASES.md`). Outputs `released`, `version` and `tag` | `contents: write` |
| `deploy` | `needs: release` and `if: needs.release.outputs.released == 'true'`. Takes the release to where it is consumed: per-plugin GitHub Releases, the package on PyPI, the moved major tag | what the target needs |

Every workflow starts with `permissions: {}` at the top; each job grants only what it needs. The
release is serialized with a `concurrency` group and `cancel-in-progress: false`, so a merge never
cancels a release in flight; where the group sits differs:

| Workflow | Group | Level |
|---|---|---|
| `main` (this repo) | `release` | Workflow: covers `ci`, `release`, `deploy / tag` and `deploy / site`; the last two set none |
| `plugin-release` | `plugin-release-<repo>` on `release`; `plugin-deploy-<repo>-<suffix>` on each `deploy` matrix entry | Job |
| `python-module-release` | `python-module-release-<repo>` on `release` (it has no `deploy` job) | Job |
| `python-module-dev-release` | none: a manual run, and the run number keeps each pre-release unique | n/a |
| `app-dev-release` | none: a manual run, same reason | n/a |

The `release` and `deploy` groups also set `queue: max`, so consecutive runs wait in order instead of a
pending one being replaced. actionlint 1.7.12 rejects the key, so `.github/actionlint.yaml` ignores
that one message until a release knows it.
Every `deploy`
declares an `environment` with `name` and `url` (the release page or the package page), created on
first use without protection rules; `plugin-release` takes the name as the optional `environment`
input (default `release`).

A repo with nothing to deploy stops at `ci` → `release`. There is no separate `plan` job, and no
job mixes testing with version, tag, release or publish.

PyPI is the exception to "reusable workflows own the boxes": trusted publishing cannot run in a
reusable workflow, so [`python-module-release`](#release) has only `ci` and `release`, and the
**caller** adds the `deploy` job (example below).

| Workflow | Graph |
|---|---|
| `main` (this repo) | `ci` ([`pipeline`](.github/workflows/pipeline.yml)) → `release` → `deploy / tag` (`major-tag-move`) → `deploy / site` (`site-publish`) |
| `plugin-release` | `ci` ([`plugin-ci`](.github/workflows/plugin-ci.yml)) → `release` (one bot commit) → `deploy` (matrix: tag and Release of each plugin) |
| `python-module-release` | `ci` ([`python-module-ci`](.github/workflows/python-module-ci.yml)) → `release`; the caller adds `deploy` (PyPI) |
| `python-module-dev-release` | `ci` (skippable with `skip-ci`) → `dev-release` (tag, pre-release, package); no PyPI deploy |
| `site-publish` | The `deploy` box of a caller, after its `release` job: one job, `site`: check Pages is on → [`site-build`](actions/site-build/action.yml) on the release tag → deploy to Pages. Skipped unless `released` is `'true'`. A caller that wants its own job name uses the [`site-publish` action](actions/site-publish/action.yml) instead |
| `app-distribution` | `validation` (branch and version) → `app-distribution` (one Windows job, only when the version changed: the [`pyqt-app-ci`](actions/pyqt-app-ci/action.yml) steps with `ci`, opt-in and unskippable, then build, installer and its test with `installer`, unskippable) → `release-publish`. Partly on the standard: the build and the release are still separate jobs; the workflow exposes `released` and `tag` |
| `app-dev-release`, `app-snapshot` | `dev-version` → `ci` (opt-in, skippable with `skip-ci`) → build → `installer-test` (with `installer`, skippable with `skip-installer-test`) → `release-publish`. Same caveat |
| `publish-release`, `pr-release` | Not on the standard yet: check and publish in one job, or a release branch, a separate decision |

The nested `ci` call runs on the same commit and counts toward the caller's check names
(`release / ci / ...`). GitHub allows up to ten levels of nested reusable workflows, and a nested
workflow's token permissions can only be the same or narrower than the caller's.

</br>

---

## UI snapshot tests

Two reusable workflows compare the images a UI test run renders against the baselines committed in
the repo. They know nothing about the toolkit or the language: the caller passes the commands, and
the test run reports through a JSON file.

### Report contract

The `test-command` writes the report (default `snapshot-report.json`); paths are relative to the repo root.

```json
{
  "version": 1,
  "baselines": "tests/snapshots",
  "stories": [
    {"id": "ds_button/primary-hover", "status": "changed",
     "expected": "tests/snapshots/ds_button/primary-hover.png",
     "obtained": "out/ds_button/primary-hover.png",
     "diff": "out/ds_button/primary-hover.diff.png"}
  ]
}
```

`status` is `same`, `new` (no baseline yet), `changed` or `error`. An `id` uses letters, digits and
`_ . - /` only. The test command may exit non-zero when images changed: the workflow reads the report
anyway. When `SNAPSHOT_IDS` (comma-separated) is set, it must test only those ids.

### Flow

| Report | `ui-snapshot` does |
|---|---|
| all `same` | Passes. A stale sticky comment that still asks for acceptance is reset |
| only `new` | Runs `generate-command` for the new ids, re-runs `test-command` for them (all must be `same`), commits only the `baselines` folder as the bot (the push runs CI again), adds the label `new-components` and comments the new images |
| any `changed` or `error` | Generates nothing, fails the job, and upserts one sticky comment (marker `<!-- ui-snapshot -->`) with before, after and diff images, the new ones and the checkbox `- [ ] Aceitar as alterações acima` that carries the ids in a hidden `<!-- snapshot-ids: ... -->` |

It always writes the job summary, and uploads the images of anything not `same` as the artifact
`ui-snapshot` (7 days; a re-run of the job replaces it). The comment images are committed to the orphan branch `snapshots-preview`
under `<pr>/<run>/<id>/`, read through `raw.githubusercontent.com` (private repos do not render
them). PRs from forks are only compared and reported: nothing is pushed or commented.

`ui-snapshot-accept` runs when someone ticks the checkbox or adds a label: `snapshots:accept`
accepts the ids of the sticky comment, `snapshots:all` regenerates every image. It checks that the
actor has write, maintain or admin permission, that the edited comment is the bot's sticky comment
and was just ticked, and that the PR head is in the same repo and not `main`, `develop` or
`epic/**`. Then it regenerates, proves the result with a second run, commits the baselines as the
bot, rewrites the comment as "aceitas no commit <sha>" and removes the label.

### Inputs

Both workflows take the same inputs and the optional secret `actions-bot-private-key` (see [Writing
as the Kings Actions Bot](#writing-as-the-kings-actions-bot)); the caller grants `contents: write`,
`pull-requests: write` and `issues: write`.

| Input | Default | |
|---|---|---|
| `runs-on` | required | Runner label. Pin the image (e.g. `windows-2025`): baselines depend on the OS and fonts |
| `setup-command` | `''` | Shell run before the tests (dependencies, font check). Empty = skip |
| `test-command` | required | Runs the tests and writes the report; honours `SNAPSHOT_IDS` |
| `generate-command` | required | Regenerates baselines from `SNAPSHOT_IDS` (comma-separated) and `SNAPSHOT_MODE` (`ids` or `all`) |
| `baselines` | `tests/snapshots` | The only folder that is ever committed |
| `report` | `snapshot-report.json` | Report path |

The commands run with `bash -e` through `eval` (Git Bash on Windows runners); for PowerShell, call
it from the command (`pwsh -File ...`). Python 3.13 is set up first, so `python` works in all of them.

### Callers

```yaml
# <consumer>/.github/workflows/ui-snapshot.yml
name: ui-snapshot
on:
  pull_request:
jobs:
  snapshot:
    permissions:
      contents: write
      pull-requests: write
      issues: write
    uses: Kings-Platform/KingsActions/.github/workflows/ui-snapshot.yml@v2
    with:
      runs-on: windows-2025
      setup-command: |
        python -m pip install -e .[test]
      test-command: python -m pytest tests/ui
      generate-command: python tools/generate_snapshots.py
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}
```

```yaml
# <consumer>/.github/workflows/ui-snapshot-accept.yml
name: ui-snapshot-accept
on:
  issue_comment:
    types: [edited]
  pull_request:
    types: [labeled]
jobs:
  accept:
    if: >-
      (github.event_name == 'issue_comment' && github.event.issue.pull_request) ||
      (github.event_name == 'pull_request' && startsWith(github.event.label.name, 'snapshots:'))
    permissions:
      contents: write
      pull-requests: write
      issues: write
    uses: Kings-Platform/KingsActions/.github/workflows/ui-snapshot-accept.yml@v2
    with:
      runs-on: windows-2025
      setup-command: |
        python -m pip install -e .[test]
      test-command: python -m pytest tests/ui
      generate-command: python tools/generate_snapshots.py
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}
```

An `issue_comment` run always uses the workflow file of the default branch, so the accept caller
must be merged there before the checkbox works. The accept job runs the PR branch's test code with
the bot token: that is why only people with write access can start it.

## Wiki sync

A GitHub wiki is a separate git repository (`<repo>.wiki.git`) with no pull requests, and only its
default branch is rendered. So a wiki change for PR `#N` is prepared on a wiki branch named `pr-N`
(the prefix is the `branch-prefix` input of `wiki-merge`). When PR `#N` is merged, `wiki-sync` merges
that branch into the wiki default branch with a merge commit (`Merge wiki for #N`), pushes it and
deletes the branch. With no `pr-N` branch it does nothing. On a conflict it fails and pushes nothing.

```yaml
# <consumer>/.github/workflows/wiki-sync.yml
on:
  pull_request:
    branches: [main]
    types: [closed]

permissions: {}

jobs:
  wiki-sync:
    if: github.event.pull_request.merged == true
    permissions:
      contents: write
    uses: Kings-Platform/KingsActions/.github/workflows/wiki-sync.yml@v2
    with:
      pr-number: ${{ github.event.pull_request.number }}
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}
```

The workflow checks out nothing, so no PR code runs. The wiki must be enabled and have at least one
page. The bot token comes from [`git/bot-token`](actions/git/bot-token/action.yml).

## Static sites (GitHub Pages)

Reusable workflows and actions build a static site and publish it to GitHub Pages; nothing in them is specific
to a site generator. The command, the folder it writes and the install are inputs, Python is the only
runtime, and `qt: true` makes a Qt-based generator run headless.

| Piece | What it does |
|---|---|
| [`site-build`](.github/workflows/site-build.yml) | One job of a pull request pipeline: checks out the full history, builds, uploads the site as a normal artifact (3 days) for a person to open. Never publishes |
| [`site-publish`](.github/workflows/site-publish.yml) | The `deploy` box after a release as one job that runs the action below. The job is named `site / site` in the graph; use the action to name it yourself |
| [`site-publish`](actions/site-publish/action.yml) (action) | The release steps in the caller's job: checkout of the tag → `pages-check` → `site-build` → `actions/deploy-pages` → a notice with the URL. Output `page-url` |
| [`site-build`](actions/site-build/action.yml) (action) | The build behind both: Python, Qt libraries, install, wiki, command, check that the folder has files and no HTML page is empty, uploads |
| [`wiki-checkout`](actions/wiki-checkout/action.yml) | Clones the wiki and exports its path; in a PR it prefers the wiki branch `pr-<number>` |
| [`wiki-wait`](actions/wiki-wait/action.yml) | Waits, bounded, until the wiki branch of the merged PR is gone (`wiki-sync` published it) |
| [`pages-check`](actions/pages-check/action.yml) | Fails with what to enable when Pages is off; read-only |

The build command's exit code is the verdict: a generator that exits non-zero on a broken link or a
warning fails the job (and the PR). The check that `site-dir` exists and is not empty catches a command
that exits `0` without building.

The build runs on Linux by default. `runs-on` picks another runner, for a generator that draws images whose
fonts must match others already made there (e.g. `windows-2025`); on Windows the command runs in `cmd`.
`site-publish` is one job, so `runs-on` is the runner of the whole publish, check and deploy included.

### Texts from the wiki

With `wiki: true` the build clones `<repository>.wiki.git` and exports the folder in the variable
`wiki-env` (default `DOCS_WIKI`), so the generator reads the texts from there:

- **In a PR** the wiki branch `pr-<number>` is used when it exists, else the published branch. That is the
  branch where [Wiki sync](#wiki-sync) expects the PR's wiki changes, so the PR's site already shows the
  texts the PR brings.
- **After a release** `wiki-sync` runs on `pull_request: closed`, in parallel with the release, so the
  published wiki may still lack the merge's texts. With `wiki-wait: true` (the default of `site-publish`)
  the build first finds the merged PR of the pushed commit, then polls the wiki until `pr-<number>` is gone.
  `wiki-merge` pushes the default branch before it deletes the branch, so "gone" means "published". A
  commit with no PR, or a PR without a wiki branch, returns at once. After `wiki-wait-timeout` seconds
  (default 600) it fails and names the PR: a wiki merge conflict keeps the branch, and re-running the job
  after fixing it is enough.

The wiki is cloned with the job's `GITHUB_TOKEN` (`contents: read`), which also works for a private
repository.

### Pull request job

```yaml
# <consumer>/.github/workflows/pr.yml (next to verify, tests and result)
jobs:
  docs-site:
    permissions:
      contents: read
      pull-requests: read
    uses: Kings-Platform/KingsActions/.github/workflows/site-build.yml@v2
    with:
      install: -e ".[docs]"
      command: python -m docs_site
      site-dir: build/docs-site/site
      qt: true
      wiki: true
      # env: |                   # extra environment, one KEY=value per line
      #   SOME_FLAG=1
      # runs-on: windows-2025
      # python-version: '3.13'
      # working-directory: .
      # artifact-name: site      # retention-days: '3'

  result:
    needs: [verify, tests, docs-site]
```

Add the job to the `needs` of `Result`, so a broken site blocks the merge like any other check. The
site is in the run's artifacts as `site`.

### Publish after the release

The recommended shape puts the publishing logic in the caller's own job, through the `site-publish`
action, so the run graph shows exactly two parallel cards, each one job: `deploy / package` and
`deploy / site`, each with its published URL (`environment.url`).

```yaml
# <consumer>/.github/workflows/release.yml (the release job stays as it is)
jobs:
  release:
    uses: Kings-Platform/KingsActions/.github/workflows/python-module-release.yml@v2
    # ...

  package:
    name: deploy / package
    needs: release
    if: needs.release.outputs.released == 'true'
    runs-on: ubuntu-latest
    environment:
      name: pypi
      url: https://pypi.org/project/<package>/${{ needs.release.outputs.version }}/
    permissions:
      id-token: write
    steps:
      # download the distribution and publish it with pypa/gh-action-pypi-publish
      # ...

  site:
    name: deploy / site
    needs: release
    if: needs.release.outputs.released == 'true'
    runs-on: ubuntu-latest        # or windows-2025
    environment:
      name: github-pages
      url: ${{ steps.site.outputs.page-url }}
    concurrency:
      group: pages-deploy
      cancel-in-progress: false
    permissions:
      contents: read
      pull-requests: read
      pages: write
      id-token: write
    steps:
      - id: site
        uses: Kings-Platform/KingsActions/actions/site-publish@v2
        with:
          tag: ${{ needs.release.outputs.tag }}
          install: -e ".[docs]"
          command: python -m docs_site
          site-dir: build/docs-site/site
          qt: true
          wiki: true
```

With `tag` the action builds from `refs/tags/<tag>`, never from `main`. With `ref` instead (a branch, a tag or
a SHA) it publishes without a release, for a manual run that fixes a text; one of the two is required. The `release` job here is any job with the
outputs `released` and `tag` (the Python module, plugin and script flows have them). The action ends with
a notice annotation, `deploy / site: Published at <url>`.

Trade-off of one job: the build runs with the Pages permissions (`pages: write`, `id-token: write`)
instead of read-only ones, and a deploy that fails re-runs the build with it, because a job re-runs
whole. The three-job layout (check, build, deploy) kept the build read-only and re-ran only the deploy,
but its graph shows the nested names (`site / check`, ...) because only a job in the caller can have an
exact name.

Callers that accept the nested names can still call the reusable workflow, which is one job running this
action:

```yaml
  site:
    needs: release
    permissions:
      contents: read
      pull-requests: read
      pages: write
      id-token: write
    uses: Kings-Platform/KingsActions/.github/workflows/site-publish.yml@v2
    with:
      released: ${{ needs.release.outputs.released }}
      tag: ${{ needs.release.outputs.tag }}
      command: python -m docs_site
      site-dir: build/docs-site/site
```

### What the owner enables

Nothing here enables Pages, creates an environment or touches a ruleset: the workflow only
reads the setting and fails when it is wrong. The owner of the **consumer** repository does, once:

| Where | What |
|---|---|
| Settings → Pages → Build and deployment → Source | `GitHub Actions` |
| Environment `github-pages` | Created by GitHub on the first deployment; optionally add a protection rule before it (the default allows the default branch only, which is where the publish runs) |

Without the first, the check step fails before any build with a message that names the settings page.

### Why the deploy can live in a shared action

PyPI trusted publishing cannot run in a reusable workflow, because PyPI matches the workflow file. The
`deploy-pages` documentation describes no such match for Pages, only the branch or ref claim, so the deploy
can be shared. The reusable-workflow route (`site-publish.yml`) rests on these points:

- `actions/deploy-pages` needs `pages: write` and `id-token: write` on the job and, by default, the
  `github-pages` environment ([deploy-pages README](https://github.com/actions/deploy-pages#security-considerations)).
  The OIDC token it sends carries the claim of the branch or ref running the workflow, which for a
  called workflow is the caller's ([OIDC with reusable workflows](https://docs.github.com/actions/how-tos/secure-your-work/security-harden-deployments/oidc-with-reusable-workflows):
  "The `workflow`, `ref`, and other attributes describe the caller workflow, while `job_workflow_ref`
  refers to the called workflow").
- For a reusable workflow outside the caller's organization, `id-token: write` must be set explicitly at
  the calling job ([OIDC reference](https://docs.github.com/actions/reference/security/oidc#reusable-workflows)),
  and a called workflow's permissions can only equal or narrow the caller's. That is why the example grants
  both Pages permissions on the calling job.
- A job of a reusable workflow may set `environment`; the environment belongs to the caller's repository
  ([reuse workflows](https://docs.github.com/actions/how-tos/reuse-automations/reuse-workflows)).

GitHub documents each part, but no page states the combination (a Pages deploy from a composite action
of another organization). A composite action runs in the caller's job, so the job's permissions,
environment and OIDC claims are the caller's own; only a real deployment proves it.

## Python modules

Three reusable workflows cover a Python package that is released to GitHub (and PyPI) by tag: nothing
in them is specific to one project, and Qt is optional (`qt: true` for PyQt6/PySide6 tests).

### CI

```yaml
# <consumer>/.github/workflows/ci.yml
on:
  pull_request:

permissions:
  contents: read

jobs:
  ci:
    uses: Kings-Platform/KingsActions/.github/workflows/python-module-ci.yml@v2
    with:
      python-versions: '["3.13"]'
      os: '["ubuntu-latest", "macos-latest"]'
      ruff: true
      qt: true                          # Qt runtime libs on Linux + QT_QPA_PLATFORM=offscreen
      artifacts: tests/**/diff_*.png    # uploaded only when the tests fail
      build-check: true                 # builds the package once, without publishing
```

`install` (default `.[test]`) is the `pip install` target, so test dependencies live in an extra of
`pyproject.toml`. The runner is pytest when it is importable after the install or a pytest config
exists, otherwise `unittest`. The checkout has the full history because a version read from git
tags needs it.

### Locked versions (`uv.lock`)

[`python-lock`](actions/python-lock/action.yml) makes a job install the versions the project locked
with [uv](https://docs.astral.sh/uv/), while pip keeps installing. It exports `uv.lock` as a
constraints file and sets `PIP_CONSTRAINT` for the next steps; a `PIP_CONSTRAINT` the job already has
is kept. Without a `uv.lock` in `working-directory` it logs one line, outputs `locked=false` and
installs nothing. Call it after Python is set up and before the first `pip install`:

```yaml
steps:
  - uses: actions/checkout@v7
    with:
      persist-credentials: false
  - uses: actions/setup-python@v7
    with:
      python-version: '3.13'
  - uses: Kings-Platform/KingsActions/actions/python-lock@v2
  - run: python -m pip install '.[test]'
```

| Input | Default | Description |
|---|---|---|
| `working-directory` | `.` | Folder that holds `uv.lock`; parent folders are not searched |
| `uv-version` | `0.14.0` | uv, installed in a virtual environment of its own |

An out of date lock fails the step: run `uv lock` and commit `uv.lock`.

- Set `requires-python` in `pyproject.toml`. Without it uv takes the running Python's, so a good lock
  looks out of date on another version (the step warns, or fails saying so).
- Only versions are locked: pip checks neither the lock's hashes nor its index.
- Not limited: packages that are not in the lock, and packages the lock takes from git (named in a notice).
- Local paths and workspace members are left out; their dependencies are in.
- Build dependencies (`build-system.requires`): pip's own isolated builds stop getting `PIP_CONSTRAINT`
  from 26.2. `python -m build` (1.6.1 with pip 26.3.1) still passes it to its build environment.
- All extras and dependency groups are exported, so a project with `tool.uv.conflicts` fails.
- A pinned tool at a version other than the locked one (for example Ruff) conflicts. Install it with
  the variable empty:

```yaml
  - run: python -m pip install 'ruff==0.17.7'
    env:
      PIP_CONSTRAINT: ''
```

### Dev dependency guard

`dev-dependency-check` keeps a pre-release build (`==1.2.0-dev.3`, `>=2.0.0.dev1`) out of the
branches that ship. Call it on every PR: it reads `github.base_ref` itself and does nothing unless
the base is in `base-refs` (default `main` and `release/*`).

```yaml
# <consumer>/.github/workflows/dev-dependency-check.yml
on:
  pull_request:

permissions:
  contents: read

jobs:
  dev-dependency-check:
    uses: Kings-Platform/KingsActions/.github/workflows/dev-dependency-check.yml@v2
    with:
      extra-patterns: '\.charlie'     # added to the defaults; `patterns` would replace them
```

### Release

The workflow runs `ci` (the [CI](#ci) workflow, with the same inputs: `python-versions`, `os`, `ruff`,
`install`, `qt`, `build-check`, ...) and then `release`, which reads the type first. The type comes from the squash-merge subject (`[MINOR] Title`, as in [Versioning](#versioning)) or
from `release-type` on a manual run. The workflow tags the commit (`tag-prefix` empty gives
`1.0.0`), creates the GitHub Release with the PR body as notes, builds the package **from that tag**
(a git-versioned backend such as hatch-vcs needs the tag to exist) and fails when the built files
do not carry the release version. The wheel and sdist are attached to the release and uploaded as
the artifact `python-dist`. A re-run reuses the tag and the release.

Publishing to PyPI is the caller's job: PyPI trusted publishing does not work from a reusable
workflow ([PyPI troubleshooting](https://docs.pypi.org/trusted-publishers/troubleshooting/):
"Reusable workflows cannot currently be used as the workflow in a Trusted Publisher";
[pypa/gh-action-pypi-publish](https://github.com/pypa/gh-action-pypi-publish#trusted-publishing):
"Trusted publishing cannot be used from within a reusable workflow at this time"). So the caller
adds the `deploy` job, which reads the outputs of the release job:

```yaml
# <consumer>/.github/workflows/release.yml
on:
  push:
    branches: [main]

permissions: {}

jobs:
  release:
    uses: Kings-Platform/KingsActions/.github/workflows/python-module-release.yml@v2
    permissions:
      contents: write
      pull-requests: read
    # with:
    #   tag-prefix: v          # default: tags without prefix (1.0.0)
    #   working-directory: .
    #   release-type: minor    # manual run only
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}

  deploy:
    needs: release
    if: needs.release.outputs.released == 'true'
    runs-on: ubuntu-latest
    environment:                 # TestPyPI: another environment and repository-url below
      name: pypi
      url: https://pypi.org/project/<package>/${{ needs.release.outputs.version }}
    concurrency:
      group: pypi-deploy
      cancel-in-progress: false
      queue: max                 # consecutive merges publish in order
    permissions:
      id-token: write
    steps:
      - uses: actions/download-artifact@v8
        with:
          name: python-dist
          path: dist
      - uses: pypa/gh-action-pypi-publish@7245906fb61fa33a13554f9d5fb856fe61758086  # v1.14.3
        with:
          skip-existing: true     # a re-run must not fail on a version already on PyPI
          # repository-url: https://test.pypi.org/legacy/
```

Pin the pypa action by its commit SHA like any third-party action and keep it up to date.

PyPI trusted publisher (project settings, Publishing, GitHub), the values are the **caller's**:

| Field | Value |
|---|---|
| Owner | the owner of the consumer repository |
| Repository name | the consumer repository |
| Workflow name | the caller file that contains the `deploy` job, e.g. `release.yml` |
| Environment name | `pypi` (the `environment:` of the job; create it in the repo settings, optionally with required reviewers) |

For a new project, create it as a *pending publisher* on PyPI, so the first release creates the project.

### Dev release

`python-module-dev-release` delivers a dev build of any branch: `ci` → `dev-release`, plus the caller's
`deploy`. The caller triggers it with `workflow_dispatch`; it takes the same inputs as the release
(minus `release-type`). The `dev-release` job reads the highest release tag, adds one patch and the
run number (`1.2.3` released gives `1.2.4-dev.17`, see [Pre-release versions](#pre-release-versions)),
creates that tag on the dispatched commit and a GitHub **pre-release**, builds the package **from
the tag**, fails when the built files do not carry `1.2.4.dev17` (the PEP 440 form), attaches them to
the pre-release and uploads them as `python-dist`. The package version must therefore come from the
git tag (hatch-vcs, setuptools-scm); a static `version` in `pyproject.toml` fails the check. Outputs:
`version` (`1.2.4-dev.17`) and `tag` (with the prefix).

`bump` (`patch` by default, `minor` or `major`) picks how the next version is derived from the latest
release, as in [`dev-version`](actions/dev-version/action.yml): `1.2.3` released gives `1.2.4-dev.N`,
`1.3.0-dev.N` or `2.0.0-dev.N`. A dev release of a branch that will become a major, e.g. an epic,
uses `bump: major` → `2.0.0-dev.N`.

A module versioned by hatch-vcs must make the version **ignore pre-release tags**. Otherwise, after
the first dev release the tag `1.2.4-dev.17` is the nearest tag, and every later build of any branch
fails with `choosing custom numbers for the .devX distance is not supported`. Pass the pattern of the
release tags to `git describe` and exclude everything with a suffix:

```toml
# pyproject.toml
[tool.hatch.version]
source = "vcs"

[tool.hatch.version.raw-options]
git_describe_command = ["git", "describe", "--dirty", "--tags", "--long", "--match", "[0-9]*.[0-9]*.[0-9]*", "--exclude", "*-*"]
```

With a tag prefix, put it in `--match` (e.g. `"v[0-9]*.[0-9]*.[0-9]*"`) and use `"--exclude", "v*-*"`.
Tested with hatchling 1.33.0, hatch-vcs 0.5.0 and setuptools-scm 10.3.4 (`scm.git.describe_command`
is accepted there too, with the same effect). The dev-release build itself is pinned with
`SETUPTOOLS_SCM_PRETEND_VERSION`, so it still carries `1.2.4.dev17` although the tag is ignored.

```yaml
# <consumer>/.github/workflows/dev-release.yml
on:
  workflow_dispatch:

permissions: {}

jobs:
  dev-release:
    uses: Kings-Platform/KingsActions/.github/workflows/python-module-dev-release.yml@v2
    permissions:
      contents: write
    # with: the same as python-module-release (tag-prefix, working-directory, ruff, qt, ...)
    with:
      skip-ci: ${{ inputs.skip-ci }}
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}

```

Dev releases are not published to PyPI: the PyPI index stays with real releases. A consumer installs a
dev release straight from the GitHub pre-release, either the attached wheel or the tag:

```bash
pip install "<package> @ https://github.com/<owner>/<repo>/releases/download/1.2.4-dev.17/<package>-1.2.4.dev17-py3-none-any.whl"
pip install "<package> @ git+https://github.com/<owner>/<repo>@1.2.4-dev.17"
```

## PyQt apps

`pyqt-app-ci` is the fast pull request check of a PyQt desktop app. It runs on one runner the caller
pins (`runs-on`, e.g. `windows-2025`, where Qt has its real platform) and stops at the first step
that fails, cheapest first:

| Step | What it catches |
|---|---|
| Install (`pip install -e <install>`) | Broken `pyproject.toml`, unsatisfiable or missing dependencies |
| Compile (`python-check`) | Syntax errors in the package |
| Import every module (`import-all`) | Missing dependency, wrong import path, an error at module level, in any module, including the ones no test touches |
| Smoke tests (`optional-pytest`) | The app starting up on the real Qt platform (`PYTHONFAULTHANDLER=1`, `QT_QPA_PLATFORM` unset, killed after `smoke-timeout`) |
| Lint (`ruff check <package>`, pinned version) | Lint errors; off with `ruff: false` |
| Unit tests (`optional-pytest`) | Failing tests; the smoke folder is left out |

**Bypass:** the smoke and unit-test steps skip with a `::notice::` and succeed when their folder does
not exist (or holds no test), so the workflow can be wired before the tests are written. A folder
that exists is never bypassed: a failing test fails the job.

```yaml
# <consumer>/.github/workflows/app-ci.yml
on:
  pull_request:

permissions: {}

jobs:
  ci:
    permissions:
      contents: read
    uses: Kings-Platform/KingsActions/.github/workflows/pyqt-app-ci.yml@v2
    with:
      runs-on: windows-2025
      package: my_app
      install: .[test]                 # `.` when there is no test extra
      import-exclude: |                # modules that must not be imported in CI
        my_app.legacy.*
```

The Python version is `python-version` when set, else the file `.python-version`, else 3.13. The pip
cache is keyed on `pyproject.toml`. The job times out after `timeout` minutes (default 15).

## Script repositories

> **Superseded:** new script repositories use [`scripts-pipeline`](#one-workflow-per-pr). The text below
> describes [`scripts-ci`](.github/workflows/scripts-ci.yml), which keeps working for the repos that
> still call it; its inputs are a subset of the pipeline's.

[`scripts-ci`](.github/workflows/scripts-ci.yml) runs one job per runner of `os` (default
`["ubuntu-latest", "macos-latest"]`, so BSD tools and the macOS `/bin/bash` 3.2 are covered). Every
part has defaults and skips itself when there is nothing to check: a repo passes only what it needs.

A bash-heavy repo that must run on macOS bash 3.2, with bats tests and a repo check of its own:

```yaml
# <consumer>/.github/workflows/ci.yml
name: ci
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
jobs:
  scripts:
    uses: Kings-Platform/KingsActions/.github/workflows/scripts-ci.yml@v2
    with:
      bash32-portable: true
      forbid-echo-e: true
      shebang: '^#!/bin/bash$'
      bats-tests-dir: tests
      node: true
      node-check-paths: Scripts
      extra-script: scripts/ci-checks.sh
    secrets:
      private-names: ${{ secrets.PRIVATE_NAMES }}
```

A Python repo with a few shell helpers, on Linux only:

```yaml
jobs:
  scripts:
    uses: Kings-Platform/KingsActions/.github/workflows/scripts-ci.yml@v2
    with:
      os: '["ubuntu-latest"]'
      bats: false
      python-tests-dir: tests
      python-requirements: requirements.txt
```

| Input | Default | What it does |
|---|---|---|
| `os` | `["ubuntu-latest", "macos-latest"]` | JSON list of runners, one job each |
| `paths` / `exclude` | `.` / `node_modules`, `.git`, `venv`, `.venv` | What `shell-lint`, `text-guard` and `python-check` scan (dirs, files or globs, one per line) |
| `shell-lint` | `true` | Turns `shell-lint` on |
| `shell` | `bash` | Shell for `-n` and shellcheck |
| `syntax-check` | `true` | `<shell> -n` on each script; on macOS also `/bin/bash` (3.2) |
| `shellcheck-severity` | `warning` | Minimum shellcheck severity; empty = skip. Installed when missing |
| `forbidden` | `''` | Regexes forbidden in script lines (comments ignored) |
| `bash32-portable` | `false` | Adds `declare -A`, `mapfile`, `readarray`, `${x,,}`, `${x^^}`, `local -n` and `&>>` to `forbidden` |
| `forbid-echo-e` | `false` | Adds `echo -e` |
| `shebang` | `''` | Regex the first line of every script must match |
| `conflict-markers` | `true` | Fails on `<<<<<<<` / `>>>>>>>` (and `=======` between them) in any tracked text file |
| `bats` / `bats-tests-dir` / `bats-filter` / `bats-jobs` | `true` / `tests` / `''` / `1` | bats tests; no `.bats` file = skipped. Tests use `bats_load_library bats-assert` |
| `python` / `python-version` | `true` / `3.13` | Compiles every `.py` |
| `python-tests-dir` / `python-pattern` / `python-requirements` | `''` / `test*.py` / `''` | `unittest discover` and a requirements file to install first |
| `node` / `node-version` | `false` / `lts/*` | Turns `node-unit-test` on |
| `node-install` / `node-check-paths` / `node-tests-dir` | `''` / `''` / `tests` | `npm ci` folder, `node --check` folders, `node --test` folder |
| `extra-script` / `extra-script-shell` | `''` / `bash` | A repo script run last |
| secret `private-names` | none | `text-guard` names; skipped when unset |

Shell files are the `.sh`/`.bash` files plus extensionless files with a `sh`/`bash`/`dash`/`ksh`
shebang. Only tracked files are scanned. Every action can also be used on its own.

### One workflow per PR

Opening a PR fires **one** workflow, and its jobs form one graph (the same idea as the
[delivery graph](#delivery-graph-standard), applied to the PR):

```text
Verify  ->  Tests (ubuntu-latest) \
            Tests (macos-latest)   >->  Result  ->  Self-update
```

| Job | Runs | What it does |
|---|---|---|
| `Verify` (Linux) | Always | Steps: `PR title` (PR events, input `pr-title`), `Shell lint`, `Text guard`, `Extra script`, `Workflow audit` (zizmor, input `audit`), `Secret scan` (PR events, [`gitleaks`](actions/gitleaks/action.yml), no input turns it off), `Dependency review` (PR events, see [A red `Dependency review`](#a-red-dependency-review)). Every step runs even when an earlier one failed, so one run lists every problem; the job fails if any step did |
| `Tests (<os>)` | Only after `Verify` passed | One job per runner of `os`. Steps: `Shell syntax` (non-Linux: the macOS `/bin/bash` 3.2 check that `Verify` cannot do), `Bats`, `Python`, `Node`, `Extra script` (non-Linux only, Linux ran it in `Verify`). Also all steps run despite a failure |
| `Result` | Always (`if: always()`) | [`jobs-result`](actions/jobs-result/action.yml) over `toJSON(needs)`: green only when `Verify` and every `Tests` leg succeeded. A failed, cancelled **or skipped** job is red, so `Tests` skipped because `Verify` failed cannot pass |
| `Self-update` | After a green `Result`, on a PR | Merges a CI-only PR of the Kings Agent when the caller passes `actions-bot-private-key`, see [Auto-merge](#example-auto-merge-for-ci-only-pull-requests). Never a required check |

**The one required check is `<caller job id> / Result`.** Inside a called workflow every check is
named `<job id of the caller> / <job name>` (this repo's own `main.yml` shows `ci / python`), so with
the caller job `pipeline` below the required check is **`pipeline / Result`**. Require only that one:
the other jobs are visible in the graph but need no rule, and adding or renaming a matrix leg never
touches the ruleset. Do not put `paths:` filters on the PR workflow: a required check that never
starts blocks the PR forever.

What stays outside the graph:

- **Release.** It runs on `push` to `main` and calls the same pipeline first (`needs: ci`, as in the
  [delivery graph](#delivery-graph-standard)); the `PR title` step is skipped there and `pr-title-check`
  reads the squash subject instead.
- **The title recheck.** Editing a PR title does not start the PR workflow (and a re-run of it would
  reuse the old event payload). `PR title` therefore reads the title live through the API
  (`pr-title-check` input `live-title`), and a tiny workflow on `pull_request: edited` calls
  [`pr-title-recheck`](.github/workflows/pr-title-recheck.yml): it finds the latest run of the PR
  workflow for the head commit, and **only when the title's validity differs** from what that run's
  `PR title` step concluded it re-runs the `Verify` job and its dependents (`Tests`, `Result`, `Self-update`). A
  title that stays valid, or a body edit (no `changes.title` in the event), does nothing to `Verify` (a
  body edit can still flip the evidence, see [Example: evidence check](#example-evidence-check)); a run still
  in progress is waited for (`wait-seconds`, default 1200). It needs `actions: write` and
  `pull-requests: read`, and is **never a required check**: it is a helper that may show red only
  when the API fails. Fork PRs are skipped (their token cannot re-run).

Consumer, in three small files:

```yaml
# <consumer>/.github/workflows/pr.yml
name: pr
on:
  pull_request:
    branches: [main]
permissions: {}
jobs:
  pipeline:
    permissions:
      contents: read
      pull-requests: read
    uses: Kings-Platform/KingsActions/.github/workflows/scripts-pipeline.yml@v2
    with:
      bash32-portable: true
      forbid-echo-e: true
      shebang: '^#!/bin/bash$'
      bats-tests-dir: tests
      python-tests-dir: tests
      node: true
      node-check-paths: Scripts
      extra-script: tests/ci/repo-checks.sh
      audit-min-severity: low
    secrets:
      private-names: ${{ secrets.PRIVATE_NAMES }}
```

```yaml
# <consumer>/.github/workflows/title-recheck.yml
name: title-recheck
on:
  pull_request:
    types: [edited]
permissions: {}
jobs:
  recheck:
    permissions:
      actions: write
      pull-requests: read
    uses: Kings-Platform/KingsActions/.github/workflows/pr-title-recheck.yml@v2
    with:
      workflow: pr.yml
```

```yaml
# <consumer>/.github/workflows/release.yml (the ci job; the release job stays as it is)
on:
  push:
    branches: [main]
permissions: {}
jobs:
  ci:
    permissions:
      contents: read
      pull-requests: read
    uses: Kings-Platform/KingsActions/.github/workflows/scripts-pipeline.yml@v2
    with:
      # the same `with:` and secrets as pr.yml
      bash32-portable: true
    secrets:
      private-names: ${{ secrets.PRIVATE_NAMES }}
  release:
    needs: ci
    # ...
```

Both callers must grant `pull-requests: read`: the pipeline's `Verify` job asks for it, and a called
workflow can never hold more than its caller (a missing grant fails the run at startup, even on
push where the title step is skipped). If the repo overrides the title `pattern`, `none-keyword` or
`no-version-label`, pass the same values to the recheck.

| Input | Default | What it does |
|---|---|---|
| everything of [`scripts-ci`](#script-repositories) | same | Same names, defaults and meaning, except that `shell-lint` runs once in `Verify` on Linux |
| `python-lint` / `python-format` | `false` / `false` | Ruff lint, and the `ruff format --check` too, in the `Python` job |
| `pr-title` | `true` | Turns the `PR title` step on (pull_request events only) |
| `pr-title-pattern` / `pr-title-none-keyword` / `pr-title-no-version-label` | `''` / `NONE` / `no-version` | The `pr-title-check` inputs of the same name |
| `audit` | `true` | Turns the `Workflow audit` step off with `false` |
| `audit-min-severity` / `audit-config` | `high` / `''` | The `zizmor` inputs `min-severity` and `config` |
| secret `private-names` | none | `text-guard` names; skipped when unset |
| secret `actions-bot-private-key` | none | Turns the [`Self-update`](#example-auto-merge-for-ci-only-pull-requests) job on; without it nothing is merged |

#### Migrating from scripts-ci, pr-title and workflow-audit

1. Add `pr.yml` and `title-recheck.yml` above, and switch the `ci` job of `release.yml` to
   `scripts-pipeline` (same `with:`; add `pull-requests: read`; set `audit-min-severity` to what
   `workflow-audit` used).
2. Delete the old `ci.yml` (or keep it only if something else calls it), `pr-title.yml` and
   `workflow-audit.yml`. `release.yml` no longer needs `ci.yml` with `workflow_call`.
3. Change the **required checks** of the ruleset: remove `scripts / ...` (one per runner),
   `pr-title` and `audit / audit`, add `pipeline / Result`. The migration PR's own run produces the new
   check, so add it there while the old ones still pass; once merged, remove the old names (open PRs
   need a rebase onto the new workflows to produce `pipeline / Result`).
4. Check the graph on a PR: break the title, fix it (no push) and watch `Verify` re-run.


## Docs repositories

[`docs-ci`](.github/workflows/docs-ci.yml) checks a repo that is only Markdown (no code, no deploy). It
makes no network call, so it cannot flake on an outside site. Two jobs, each with `contents: read` and a
checkout without credentials:

- `links`: [lychee](https://github.com/lycheeverse/lychee) with `--offline --include-fragments`. Relative
  links to files and `#heading` anchors (in the same file or another) must resolve; `http(s)` links are
  not requested.
- `markdownlint`: [markdownlint-cli2](https://github.com/DavidAnson/markdownlint-cli2). When the repo has
  its own config (`.markdownlint-cli2.*` or `.markdownlint.*`) it is the only one used; otherwise the
  default of [`docs-ci-config`](actions/docs-ci-config/markdownlint.jsonc) applies: every rule on except
  `MD013` (line length), `MD033` (inline HTML), `MD041` (first line a heading) and `MD060` (table
  column alignment), with `MD024` only for sibling headings. Heading levels, list style, fenced code language (`MD040`), trailing spaces
  and table shape stay enforced.

```yaml
# <consumer>/.github/workflows/docs-ci.yml
name: docs-ci
on:
  pull_request:
permissions:
  contents: read
jobs:
  docs:
    uses: Kings-Platform/KingsActions/.github/workflows/docs-ci.yml@v2
    with:
      exclude: |
        drafts/**
```

| Input | Default | What it does |
|---|---|---|
| `links` | `true` | Turns the offline link and anchor check on |
| `lint` | `true` | Turns markdownlint on |
| `paths` | `**/*.md` | Markdown globs to check, one per line |
| `exclude` | `''` | Globs to skip, one per line (for the link check they become `--exclude-path` regexes) |

### Plan or API credit

`plugin-eval`, `docs-eval` and `plugin-pipeline` take both credentials and use one:

| `CLAUDE_BILLING` (repository or organization **variable**) | Credential used | Who pays |
|---|---|---|
| unset, or anything but `api` | `claude-code-oauth-token`; without it, `anthropic-api-key` | The Claude plan's usage limits |
| `api` | `anthropic-api-key` | The API credit of its Console organization |

Pass both secrets once and change the variable to switch; no workflow changes. With `api` and no API
key the eval fails, it never falls back to the plan.

### Docs eval

[`docs-eval`](.github/workflows/docs-eval.yml) checks that the docs are enough to answer real questions.
The repo keeps its cases in `evals/*.yaml`, each file a list:

```yaml
- id: flow-stacked-base
  area: flow
  question: "Which branch does a stacked PR start from?"
  expected:            # points the answer must state
    - "It starts from the parent branch, not from main"
  sources:             # globs, relative to the repo root, of the docs that must be enough to answer
    - "flow/**/*.md"
```

For each case, the model answers reading only a copy of the repo without the cases folder (`Read`, `Grep`, `Glob`,
no settings, no MCP) and a
second call judges the answer against `expected` (paraphrase passes, a contradiction fails). That repeats
`runs` times and the case passes with `min-pass` passing runs.

- A case whose `sources` match no file is reported as `skipped`, not as a failure (docs not migrated yet).
- With `changed-only` on a pull request, only the cases whose sources, or whose case file, changed since the
  PR base run; elsewhere every case runs.
- Once `max-cost-usd` is spent no new call starts; the cases left are reported as `not-run`.
- The job summary has one row per case and the totals; `result.json` is uploaded as the `docs-eval-report` artifact.
- A failed case or the ceiling only turns the job red when `fail-on-error` is `true`.

```yaml
# <consumer>/.github/workflows/docs-eval.yml
name: docs-eval
on:
  pull_request:
permissions: {}
jobs:
  eval:
    permissions:
      contents: read
    uses: Kings-Platform/KingsActions/.github/workflows/docs-eval.yml@v2
    with:
      model: haiku          # 'sonnet' is the opt-in
    secrets:
      claude-code-oauth-token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

| Input | Default | What it does |
|---|---|---|
| `model` | `haiku` | Model that answers the questions |
| `judge-model` | `haiku` | Model that judges the answers |
| `runs` | `3` | Answer-and-judge runs per case |
| `min-pass` | `2` | Passing runs a case needs |
| `parallel` | `4` | Cases evaluated at the same time |
| `cases-dir` | `evals` | Directory with the case files |
| `changed-only` | `true` | On a PR, run only the cases touched by it |
| `max-cost-usd` | `'2'` | Hard cost ceiling in USD |
| `fail-on-error` | `false` | Turn the job red on a failed case or the ceiling |

> [!WARNING]
> Every run spends credit. Keep the trigger narrow (a PR touching the docs or the cases) and prefer `haiku`.

## Claude Code plugins

For repos with a marketplace at `.claude-plugin/marketplace.json` (local plugins with `source: ./plugins/<name>`, or `./` for a single-plugin repo).
Each plugin has its own tag sequence `x.y.z-<suffix>` (e.g. `1.2.0-core`); the release type comes from the PR title, as everywhere else.

### One workflow per PR

Opening a PR fires **one** workflow, and its jobs form one graph (the same idea as the
[script repositories](#one-workflow-per-pr), with the plugin checks and the eval):

```text
Verify ─┬─>  Eval (plugins/a) \
Python ─┘    Eval (plugins/b)  >->  Result  ->  Self-update
```

| Job | Runs | What it does |
|---|---|---|
| `Verify` (Linux) | Always | Steps: `PR title` (PR events, input `pr-title`), `Setup Node`, `Install Claude Code`, `Validate plugins` (`claude plugin validate`, `strict`), `Lint plugins` (`plugin-lint`, with the `private-names` secret), `Workflow audit` (zizmor, input `audit`), `Secret scan` (PR events, [`gitleaks`](actions/gitleaks/action.yml), no input turns it off), `Dependency review` (PR events, see [A red `Dependency review`](#a-red-dependency-review)), `Eval scope`. Every step runs even when an earlier one failed, so one run lists every problem; the job fails if any step did |
| `Python` | Always, in parallel with `Verify` | Calls [`python-quality`](.github/workflows/python-quality.yml): `Ruff` (inputs `python-lint`, `python-format`, with the repo's own Ruff config), then `Tests` (when the `python-tests` folder has `.py` files) |
| `Eval (<plugin>)` | Only after `Verify` and `Python` passed, and only when `Eval scope` said so | One job per entry of `plugins`, each calling [`plugin-eval`](.github/workflows/plugin-eval.yml): cost ceiling, usage report and report artifact included |
| `Result` | Always (`if: always()`) | [`jobs-result`](actions/jobs-result/action.yml) over `toJSON(needs)`, with `allow-skipped: eval`. `Eval` may be skipped; any other skipped, failed or cancelled job is red |
| `Self-update` | After a green `Result`, on a PR | Merges a CI-only PR of the Kings Agent when the caller passes `actions-bot-private-key`, see [Auto-merge](#example-auto-merge-for-ci-only-pull-requests). Never a required check |

The eval spends the owner's Claude quota, so `Eval scope` ([`eval-scope`](actions/eval-scope/action.yml))
lets it run only when **all** of these hold: input `eval` is `true`, the event is a `pull_request`,
the PR is not a draft, it comes from the same repository (a fork gets no secrets) and it changes a
file matching `eval-paths`. The changed files are read from the API, so no history is fetched and no
`paths:` filter is needed on the workflow (a required check behind a `paths:` filter that never starts
blocks the PR forever). A skipped `Eval` still leaves `Result` green; an `Eval` skipped because
`Verify` failed leaves `Verify` red, so `Result` is red too, and a cancelled `Eval` is red as well. On
a push (the release) there is no scope and no eval.

The consumer's trigger lists the types that matter: `opened`, `synchronize`, `reopened` and
`ready_for_review` (a draft that becomes ready fires a new run, which is the one that evals). A newer
push to the PR cancels the run still going, eval included, so quota is not spent on a superseded
commit. Names: with the caller job `pipeline` the checks are `pipeline / Verify`,
`pipeline / Eval (<plugin>) / eval` (a called workflow nests one level more) and `pipeline / Result`.

**The one required check is `<caller job id> / Result`**, so `pipeline / Result` below.

What stays outside the graph:

- **The labeler.** It needs `pull-requests: write`, which the pipeline never asks for. Keep it as an
  extra job of the same `pr.yml`: it runs in parallel, is not part of `Result`, and the workflow still
  fires once per PR.
- **The release.** `release.yml` calls the same pipeline first (a `ci` job), then `plugin-release`
  with `ci: false`; the `PR title`, `Secret scan`, `Dependency review` and `Eval scope` steps are skipped on a push.
- **The title recheck.** Same as for scripts: [`pr-title-recheck`](.github/workflows/pr-title-recheck.yml)
  on `pull_request: edited` re-runs `Verify` (and with it `Eval`, which runs only if it is now in
  scope and Verify turned green) when the title's validity changed. Re-running the `Verify` job of a
  called workflow through the API works and re-runs its dependents (checked on the script pilot).

Consumer, in four small files:

```yaml
# <consumer>/.github/workflows/pr.yml
name: pr
on:
  pull_request:
    branches: [main]
    types: [opened, synchronize, reopened, ready_for_review]
permissions: {}
jobs:
  pipeline:
    permissions:
      contents: read
      pull-requests: read
    uses: Kings-Platform/KingsActions/.github/workflows/plugin-pipeline.yml@v2
    with:
      audit-min-severity: low
      eval: true
      eval-paths: plugins/**
      plugins: '["plugins/kings-core", "plugins/kings-swift"]'
      eval-max-cost-usd: '10'
    secrets:
      private-names: ${{ secrets.PRIVATE_NAMES }}
      claude-code-oauth-token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}

  # The labeler is the consumer's own job: it needs pull-requests: write, which the pipeline never gets.
  label:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
    steps:
      - uses: actions/labeler@v7
        with:
          sync-labels: true
```

```yaml
# <consumer>/.github/workflows/title-recheck.yml
name: title-recheck
on:
  pull_request:
    types: [edited]
permissions: {}
jobs:
  recheck:
    permissions:
      actions: write
      pull-requests: read
    uses: Kings-Platform/KingsActions/.github/workflows/pr-title-recheck.yml@v2
    with:
      workflow: pr.yml
```

```yaml
# <consumer>/.github/workflows/release.yml
name: release
on:
  push:
    branches: [main]
  workflow_dispatch:
    inputs:
      release-type:
        type: choice
        options: [patch, minor, major]
      plugins:
        description: Plugin names (empty = all)
        type: string
        default: ''
permissions: {}
jobs:
  ci:
    permissions:
      contents: read
      pull-requests: read
    uses: Kings-Platform/KingsActions/.github/workflows/plugin-pipeline.yml@v2
    secrets:
      private-names: ${{ secrets.PRIVATE_NAMES }}
  release:
    needs: ci
    permissions:
      contents: write
      pull-requests: read
    uses: Kings-Platform/KingsActions/.github/workflows/plugin-release.yml@v2
    with:
      ci: false
      suffixes: |
        kings-core=core
        kings-swift=swift
      release-type: ${{ inputs.release-type }}
      plugins: ${{ inputs.plugins }}
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}
```

```yaml
# <consumer>/.github/workflows/eval.yml (manual only: the PR eval lives in pr.yml)
name: eval
on:
  workflow_dispatch:
    inputs:
      plugin:
        description: Plugin directory
        type: string
        default: plugins/kings-core
      max-cost-usd:
        type: string
        default: '10'
permissions: {}
jobs:
  eval:
    permissions:
      contents: read
    uses: Kings-Platform/KingsActions/.github/workflows/plugin-eval.yml@v2
    with:
      plugin: ${{ inputs.plugin }}
      max-cost-usd: ${{ inputs.max-cost-usd }}
    secrets:
      claude-code-oauth-token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

Both pipeline callers must grant `pull-requests: read` (the `Verify` job asks for it, and a called
workflow can never hold more than its caller, even on a push where the title step is skipped). If
the repo overrides `pr-title-pattern`, `pr-title-none-keyword` or `pr-title-no-version-label`, pass
the same values to the recheck.

| Input | Default | What it does |
|---|---|---|
| `strict` / `python-tests` | `true` / `tests` | Same as [`plugin-ci`](.github/workflows/plugin-ci.yml) |
| `pr-title` | `true` | Turns the `PR title` step on (pull_request events only) |
| `pr-title-pattern` / `pr-title-none-keyword` / `pr-title-no-version-label` | `''` / `NONE` / `no-version` | The `pr-title-check` inputs of the same name |
| `audit` | `true` | Turns the `Workflow audit` step off with `false` |
| `audit-min-severity` / `audit-config` | `high` / `''` | The `zizmor` inputs `min-severity` and `config` |
| `eval` | `false` | Turns the `Eval` jobs on. It spends quota, so it is opt-in |
| `eval-paths` | `''` | Globs (one per line; `*` stays inside a folder, `**` crosses) of the files that justify an eval. Empty = any changed file |
| `plugins` | `["."]` | JSON list of plugin directories, one `Eval` job each |
| `eval-max-cost-usd` / `eval-threshold` / `eval-case` / `eval-tag` / `eval-ablation` / `eval-runs` / `eval-model` / `eval-judge-model` | `2` / `''` / `''` / `''` / `none` / `1` / `''` / `''` | The [`plugin-eval`](.github/workflows/plugin-eval.yml) inputs `max-cost-usd`, `threshold`, `case`, `tag`, `ablation`, `runs`, `model` and `judge-model`; the cost ceiling is per plugin |
| secret `private-names` | none | `plugin-lint` names; skipped when unset |
| secrets `anthropic-api-key` / `claude-code-oauth-token` | none | The eval credential: one of them, or both and [the variable chooses](#plan-or-api-credit) |
| secret `actions-bot-private-key` | none | Turns the [`Self-update`](#example-auto-merge-for-ci-only-pull-requests) job on; without it nothing is merged |

#### Migrating from plugin-ci, plugin-eval, pr-title and workflow-audit

1. Add `pr.yml` and `title-recheck.yml` above (the `with:` of `pr.yml` carries what `eval.yml` had:
   the plugin list as `plugins`, the `paths:` as `eval-paths`, the cost ceiling), switch `release.yml`
   to the `ci` job plus `plugin-release` with `ci: false`, and reduce `eval.yml` to the manual
   `workflow_dispatch` one. Keep the `label` job in `pr.yml` and delete `labels.yml`.
2. Delete `pre-merge.yml`, `pr-title.yml` and `workflow-audit.yml`. The eval's old `run-eval` label
   trigger is gone: push, or mark the PR ready, to run it again (or run `eval.yml` by hand).
3. Change the **required checks** of the ruleset: remove `plugins / ...` (`plugin-ci`), `pr-title` and
   `audit / audit`, add `pipeline / Result`. The migration PR's own run produces the new check, so add
   it there while the old ones still pass; once merged, remove the old names (open PRs need a rebase
   onto the new workflows to produce `pipeline / Result`).
4. Check the graph on a PR: break the title, fix it (no push) and watch `Verify` re-run; open a
   draft and see `Eval` skipped with `Result` green; mark it ready and see the eval run.

### Separate workflows (`plugin-ci`)

> **Superseded:** new plugin repositories use [`plugin-pipeline`](#one-workflow-per-pr-1). The text
> below describes [`plugin-ci`](.github/workflows/plugin-ci.yml) and [`plugin-eval`](.github/workflows/plugin-eval.yml)
> as separate workflows, which keep working for the repos that still call them.

```yaml
# <consumer>/.github/workflows/pre-merge.yml
name: pre-merge
on:
  pull_request:
    branches: [main]
jobs:
  title:
    permissions:
      pull-requests: read
    uses: Kings-Platform/KingsActions/.github/workflows/pr-title.yml@v2
  plugins:
    permissions:
      contents: read
    uses: Kings-Platform/KingsActions/.github/workflows/plugin-ci.yml@v2
    secrets:
      private-names: ${{ secrets.PRIVATE_NAMES }}  # optional
```

```yaml
# <consumer>/.github/workflows/release.yml
name: release
on:
  push:
    branches: [main]
  workflow_dispatch:
    inputs:
      release-type:
        type: choice
        options: [patch, minor, major]
      plugins:
        description: Plugin names (empty = all)
        type: string
        default: ''
jobs:
  release:
    permissions:
      contents: write
      pull-requests: read
    uses: Kings-Platform/KingsActions/.github/workflows/plugin-release.yml@v2
    with:
      suffixes: |
        kings-core=core
        kings-swift=swift
      release-type: ${{ inputs.release-type }}
      plugins: ${{ inputs.plugins }}
    secrets:
      actions-bot-private-key: ${{ secrets.KINGS_ACTIONS_BOT_PRIVATE_KEY }}
```

> [!NOTE]
> `ci` runs `plugin-ci` first, so `strict`, `python-tests` and the optional `private-names` secret are also inputs of the release (same defaults). The `release` job pushes one bot commit (`[skip ci]`) to `main` with the new `plugin.json` versions and `RELEASES.md`, and tags that commit. The push is made as the Kings Actions Bot (pass `actions-bot-private-key`, see [Writing as the Kings Actions Bot](#writing-as-the-kings-actions-bot)); without it the default token is used, and a ruleset that requires status checks on `main` rejects it. A plugin changed by the push without a suffix fails the run.

```yaml
# <consumer>/.github/workflows/eval.yml
name: eval
on:
  workflow_dispatch:
    inputs:
      plugin:
        type: string
        default: plugins/kings-core
      max-cost-usd:
        type: string
        default: '2'
jobs:
  eval:
    permissions:
      contents: read
    uses: Kings-Platform/KingsActions/.github/workflows/plugin-eval.yml@v2
    with:
      plugin: ${{ inputs.plugin }}
      max-cost-usd: ${{ inputs.max-cost-usd }}
      ablation: none      # default; 'with-without' also runs each case without the plugin
      runs: '1'           # runs per case
      model: ''           # agent model, empty = CLI default
      judge-model: ''     # judge model, empty = CLI default
    secrets:
      claude-code-oauth-token: ${{ secrets.CLAUDE_CODE_OAUTH_TOKEN }}
```

Every run, even one stopped by the cost ceiling or a failing score, ends with a usage report from
[`plugin-eval-usage`](actions/plugin-eval-usage/action.yml), read from the eval's `--json` result:

- A notice: `Eval usage: 1,266,967 tokens used (input 1,234,567 · output 2,000 · cache read 30,000 · cache write 400) ≈ US$ 1.23`,
  with ` (stopped: cost_ceiling)` appended to a partial run.
- A step summary table: score, runs and errors per case, a total row with tokens and cost, the overall score and the duration.
- Outputs `tokens` and `cost-usd`.

The cost is the CLI's list-price estimate, judge calls included. Tokens are not a documented field of the
result: the action takes them from the result when present and otherwise from the transcripts written
during the eval; with neither it says `Token count not reported` instead of estimating.

> [!WARNING]
> Every eval run spends credit. Trigger it by hand (`workflow_dispatch`) or from a label such as `run-eval` (`on: pull_request: types: [labeled]` with `if: github.event.label.name == 'run-eval'`), never on every push.

</br>

---

## Author

<table>
    <tr>
        <td align="center">
            <a href="https://github.com/Gui25Reis">
                <img src="https://avatars1.githubusercontent.com/u/48360732" width="100px;" alt="Gui Reis's profile picture at GitHub"/><br>
                <sub>
                    <b>Gui Reis</b>
                </sub>
            </a>
        </td>
    </tr>
</table>
