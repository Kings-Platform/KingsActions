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
- [Validation](#validation)
- [Workflows and actions](#workflows-and-actions)
- [Author](#author)

## Requirements

| Language | Version |
|---|---|
| ![Python](https://img.shields.io/badge/Python-3776AB?logo=python&logoColor=white) | 3.13, standard library only |
| ![Node.js](https://img.shields.io/badge/Node.js-5FA04E?logo=nodedotjs&logoColor=white) | 24, only for the [bridges](#bridges) (no runtime dependencies) |

## Structure

| Path | What it is |
|---|---|
| `.github/workflows/` | Reusable workflows (`on: workflow_call`) that orchestrate the composite actions. `pr-version.yml` and `main.yml` are this repo's own CI, not for consumers |
| `bridges/` | Deployable services that sit outside GitHub Actions and trigger workflows (see [Bridges](#bridges)) |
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
    uses: Kings-Platform/KingsActions/.github/workflows/publish-release.yml@v1
    with:
      tag-prefix: v
```

Permissions propagate from the caller to the reusable workflow, never the other way around: a
reusable workflow can only use what the caller's workflow granted.

## Versioning

Trunk-based: PRs go straight to `main`. Every version has two tags, like `actions/checkout`:

| Tag | Example | Behavior |
|---|---|---|
| Exact | `v1.2.0` | Never moves |
| Major | `v1` | Moves to every compatible release |

Consumers reference the major tag (`@v1`), never `@main` or an exact version. Releases are
automatic: each PR to `main` gets its version bumped from its label (`release:major`,
`release:minor`, `release:patch`; default patch; `no-release` skips), and the merge publishes the
release and moves the major tag.

## Validation

Every PR runs [`validate.yml`](.github/workflows/validate.yml): actionlint over the workflows,
`compileall` over the actions and the unit tests in `tests/`. To run the tests locally (standard
library only):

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
    <td><a href=".github/workflows/app-distribution.yml">app-distribution</a></td>
    <td>Checks the branch and the version, builds the Windows <code>.exe</code> with Nuitka, zips it and publishes the release <code>&lt;tag-prefix&gt;&lt;version&gt;</code> with it as an asset. Nuitka options are inputs.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/app-snapshot.yml">app-snapshot</a></td>
    <td>Builds the Windows <code>.exe</code> and publishes it as a pre-release tagged <code>x.y.z.&lt;run&gt;-SNAPSHOT</code>, to validate a branch without releasing.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/code-standardize.yml">code-standardize</a></td>
    <td>Sorts Python imports with isort, updates the graphify graph and commits the result.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/evidence-check.yml">evidence-check</a></td>
    <td>Publishes a check run that is green only when every Notion evidence page linked in the PR description is approved. Evaluates the PR of a <code>pull_request</code> event, or sweeps the open PRs on <code>schedule</code> and <code>workflow_dispatch</code>.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/pr-release.yml">pr-release</a></td>
    <td>Creates the <code>release/&lt;version&gt;</code> branch with the bumped version and badge, and opens its PR.</td>
  </tr>
  <tr>
    <td><a href=".github/workflows/publish-release.yml">publish-release</a></td>
    <td>Checks the branch and the version and publishes the release <code>&lt;tag-prefix&gt;&lt;version&gt;</code>. Outputs <code>changed</code> and <code>version</code>.</td>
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
    <td><a href="actions/check-version/action.yml">check-version</a></td>
    <td>Compares the pyproject.toml version with the latest published release.</td>
  </tr>
  <tr>
    <td><a href="actions/version-bump/action.yml">version-bump</a></td>
    <td>Writes the next version into pyproject.toml, computed from the latest published release.</td>
  </tr>
  <tr>
    <td><a href="actions/release-label/action.yml">release-label</a></td>
    <td>Turns a PR's labels into a bump type (<code>release:*</code>) and a skip flag (<code>no-release</code>).</td>
  </tr>
  <tr>
    <td><a href="actions/git/branch-check/action.yml">git/branch-check</a></td>
    <td>Fails the run when it is not on the expected branch.</td>
  </tr>
  <tr>
    <td><a href="actions/git/commit-bot/action.yml">git/commit-bot</a></td>
    <td>Sets the bot identity, commits what changed and pushes.</td>
  </tr>
  <tr>
    <td><a href="actions/git/release-publish/action.yml">git/release-publish</a></td>
    <td>Creates or reuses a release, fills its notes and uploads an optional asset.</td>
  </tr>
  <tr>
    <td><a href="actions/git/major-tag-move/action.yml">git/major-tag-move</a></td>
    <td>Moves the major tag (<code>v1</code>) to the published version with a single forced push.</td>
  </tr>
  <tr>
    <td><a href="actions/build/action.yml">build</a></td>
    <td>Runs the repo's own build script (<code>build.bat</code>/<code>build.sh</code>) and exposes the Python of the venv it created.</td>
  </tr>
  <tr>
    <td><a href="actions/app-build/action.yml">app-build</a></td>
    <td>Builds the app <code>.exe</code> on Windows: Python, Nuitka cache, the build script and Nuitka.</td>
  </tr>
  <tr>
    <td><a href="actions/nuitka/action.yml">nuitka</a></td>
    <td>Builds the <code>.exe</code> with Nuitka from the entry module metadata (<code>__app_name__</code>, <code>__version__</code>, ...). Plugins, console mode, data and extra arguments are inputs.</td>
  </tr>
  <tr>
    <td><a href="actions/snapshot-version/action.yml">snapshot-version</a></td>
    <td>Builds the snapshot tag <code>x.y.z.&lt;run&gt;-SNAPSHOT</code> from the pyproject.toml version.</td>
  </tr>
  <tr>
    <td><a href="actions/to-zip/action.yml">to-zip</a></td>
    <td>Compresses a file into a <code>.zip</code> next to it.</td>
  </tr>
  <tr>
    <td><a href="actions/isort-fix/action.yml">isort-fix</a></td>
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
    <td>Creates a tag on the current commit, moving it when it already exists.</td>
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
    <td><a href="actions/zizmor/action.yml">zizmor</a></td>
    <td>Installs a pinned zizmor and audits workflows and actions offline, with annotations; the config is the input, the caller's <code>zizmor.yml</code> or the bundled default.</td>
  </tr>
  <tr>
    <td><a href="actions/evidence-check/action.yml">evidence-check</a></td>
    <td>Reads the Notion evidence pages linked in a PR description and creates a check run (success only when all are in the approved status). Section, properties, status, escape label and base branch are inputs.</td>
  </tr>
</table>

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
    uses: Kings-Platform/KingsActions/.github/workflows/workflow-audit.yml@v1
```

| Input | Default | What it does |
|---|---|---|
| `min-severity` | `high` | Lowest severity that fails the job: `informational`, `low`, `medium` or `high`. Findings below it are still not reported, so start at `high` and tighten to `low` once clean |
| `config` | `''` | zizmor config path. Empty = the repo's own `zizmor.yml` or `.github/zizmor.yml`, else the default policy bundled with the action (first-party actions may use a moving major tag, anything else must be pinned by SHA) |
| `path` | `.` | Path to audit |
| `version` | `1.33.1` | zizmor version to install |

### Example: evidence check

`evidence-check` makes a PR check depend on Notion: it is green only when every evidence page linked
in the PR description is approved. The description needs a markdown section (heading = input
`section`) with the Notion page links; a PR without links fails, unless it carries the `skip-label`.

A linked page that is not an evidence is **ignored**: one the integration cannot read (404/403) or
that lives outside `data-source-id` (a task card, a tracker page). It emits a `::warning` and is
listed in the check summary as "ignored (not an evidence)". The check fails only when no evidence
remains after ignoring, or when any remaining evidence is not approved. Evidence rows show the
page's unique ID when it has one (`EVD-7 — <title>`). Prefer keeping tracker and card links in their
own section, so the evidence section holds only evidence.

```yaml
# <consumer>/.github/workflows/evidence.yml
on:
  pull_request:
    types: [opened, edited, synchronize, reopened, labeled, unlabeled, ready_for_review, converted_to_draft]
  schedule:
    - cron: '*/15 * * * *'
  workflow_dispatch:

permissions:
  checks: write
  pull-requests: read
  contents: read

jobs:
  evidence:
    uses: Kings-Platform/KingsActions/.github/workflows/evidence-check.yml@v1
    with:
      data-source-id: <evidence database data source id>
      approved-status: Approved
    secrets:
      notion-token: ${{ secrets.NOTION_EVIDENCE_TOKEN }}
```

| Input | Default | What it does |
|---|---|---|
| `data-source-id` | required | Data source of the evidence database; a linked page from anywhere else is ignored |
| `check-name` | `evidence-approved` | Name of the check run, the name to require in branch protection |
| `section` | `Evidence` | Heading of the PR description section that holds the links (pass a translated heading if needed) |
| `status-property` | `Status` | Status property of the evidence page (`status` or `select` type) |
| `approved-status` | `Approved` | Value that counts as approved |
| `pr-property` | `''` | Optional property that must reference the PR URL. Skipped with a warning when the API does not return it as text (relation, unsupported types) |
| `skip-label` | `no-evidence` | PR label that turns the check green with "skipped by label" |
| `base` | `''` | Sweep only the open PRs targeting this branch |
| `skip-drafts` | `'true'` | Draft PRs are not evaluated: the check run is `neutral` ("Draft — not evaluated") and Notion is not called. Pass `'false'` to evaluate them |

A draft PR cannot be merged, so the `neutral` conclusion never unblocks a merge. Add `ready_for_review`
and `converted_to_draft` to the `pull_request` types so the check is re-published when the draft
state changes.

The `notion-token` secret is a read-only Notion integration shared with the evidence database. On
`pull_request` the PR of the event is evaluated; on `schedule` and `workflow_dispatch` every open PR
is, which is how an approval made in Notion reaches the check. Each run creates a new check run on
the PR head commit, and GitHub shows the latest one.

> [!NOTE]
> - To make it required, add the check name to the branch protection (or ruleset) of the target branch.
> - Scheduled workflows only run from the default branch, and GitHub disables schedules after 60 days without repo activity.
> - Commits pushed with `GITHUB_TOKEN` do not trigger workflows; the sweep covers them.
> - PRs from forks get a read-only token and no secrets, so the check cannot be published for them.

To get the sweep to react in seconds instead of waiting for the next `schedule`, a
[Notion webhook bridge](#bridges) can fire the `workflow_dispatch` when the evidence Status changes.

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
    uses: Kings-Platform/KingsActions/.github/workflows/app-distribution.yml@v1
    with:
      tag-prefix: v
      build-args: build
      plugins: pyqt6
      console-mode: disable
      include-data-dir: '{entry}/assets={entry}/assets'
      include-package-data: tzdata
      extra-args: '--include-module=my_plugin'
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
| `extra-args` | `''` | Extra shell-quoted Nuitka arguments |
| `clear-cache` | `false` | Clears the Nuitka cache before building |

### Bridges

<table>
  <tr>
    <th>Name</th>
    <th>Description</th>
  </tr>
  <tr>
    <td><a href="bridges/notion-webhook/README.md">notion-webhook</a></td>
    <td>Cloudflare Worker that turns a Notion database automation "Send webhook" into GitHub <code>workflow_dispatch</code> runs, so a sweep workflow such as evidence-check re-evaluates within seconds.</td>
  </tr>
</table>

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
