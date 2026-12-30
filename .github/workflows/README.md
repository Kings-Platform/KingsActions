# Workflows — the four flows

Every repository of the platform has at most four moments when GitHub Actions runs, and **one workflow
per moment**. This page is the standard; the inputs of each reusable workflow are in the
[catalog](https://kings-platform.github.io/KingsActions/) and in the [wiki](https://github.com/Kings-Platform/KingsActions/wiki).

- [1. Pre-merge](#1-pre-merge)
- [2. Merge into develop or an epic](#2-merge-into-develop-or-an-epic)
- [3. Merge into main](#3-merge-into-main)
- [4. Dev version](#4-dev-version)
- [What each part is for](#what-each-part-is-for)
- [Adding a check](#adding-a-check)
- [What stays outside](#what-stays-outside)

| Moment | Trigger | Flow |
|---|---|---|
| Pre-merge | A pull request, on each push | Verify → CI → Result |
| `develop` / `epic/**` | A merge into the branch | Code standardize |
| `main` | A merge into the branch | Verify → CI → Release → Deploy |
| Dev version | By hand, from any branch | Verify → CI (can be skipped) → Pre-release → Dev deploy |

A repository without one of the moments just doesn't have its workflow: plugins have no `develop`, a
docs repository releases nothing.

## 1. Pre-merge

```mermaid
flowchart LR
  V[Verify] --> T[Tests] --> R[Result]
  V --> E[Other CI jobs] --> R
  V -.->|release PR only| I[Installer check] -.-> R
```

A PR starts **one** workflow, never several. `Result` is the only required check of the repository.
Jobs that cost money or need a person (eval, evidence) don't run on drafts. A job that only some PRs
need, such as an app's installer build and test (`installer-check`), carries an `if` on the branch and
is listed in `allow-skipped` of `Result`, which then counts it as passing only when it was skipped:

```yaml
  installer:
    needs: verify
    if: ${{ startsWith(github.head_ref, 'release/') && github.base_ref == 'main' }}
```

The whole example is in [installer-check](https://github.com/Kings-Platform/KingsActions/wiki/Workflow-installer-check#usage). A job that waits for an outside
approval (evidence) is a job of this workflow like the others; what changes outside is re-run job by job, see
[What stays outside](#what-stays-outside).

## 2. Merge into develop or an epic

```mermaid
flowchart LR
  S[Code standardize]
```

One job: it formats the code and, as its last step, commits the result as the bot. It never runs on
`main`: the bot's commit would leave `main` ahead of every other branch and land after the release tag.

## 3. Merge into main

```mermaid
flowchart LR
  V[Verify] --> C[CI] --> R[Release] --> D[Deploy]
```

- CI runs again on the merged commit, and a failure never releases. What only makes sense on a PR
  (title, secret scan, dependency review, evidence, snapshots, eval) doesn't run here
- The release type comes from the PR title. With `NONE`, the workflow ends green after CI
- Deploy takes the release to where it is consumed:

| Project | Deploy |
|---|---|
| Python module | PyPI |
| Swift package | Nothing to upload: the tag is what SPM reads |
| App | The installer on the GitHub Release, published only after the real installer was installed, started and uninstalled (`installer-test`) |
| Workers | Cloudflare |
| Actions | Moves the major tag |
| Static site | GitHub Pages, from the release tag (`site-publish` action in the caller's own job, or the one-job workflow) |
| Plugins, scripts | The GitHub Release |

There is no way to skip CI on an official version, and an app's CI runs only when the version changed, so
an unchanged `main` spends none. The boxes, their permissions and the concurrency
rules are in [Delivery graph standard](https://github.com/Kings-Platform/KingsActions/wiki/Delivery-graph).

## 4. Dev version

```mermaid
flowchart LR
  V[Verify] --> C["CI (can be skipped)"] --> P[Pre-release] --> D[Dev deploy]
```

The same path as an official version, started by hand. The run has a **skip CI** option (`skip-ci`), off
by default, for when a build has to reach QA before its tests are ready. A version made that way opens
its release notes with a warning that CI was skipped and who started the run. An app with an installer
has a second, independent option, `skip-installer-test`, with the same warning in the notes; `skip-ci`
never skips the installer test. Verify always runs, and
without the option a failed or cancelled CI never releases.

An app's CI is opt-in (`ci: true`): a caller that does not turn it on behaves as before, and `skip-ci`
has nothing to skip while `ci` is off. Because a job after a skipped one is skipped too unless its `if`
has a status function, every job after CI tests its ancestors with `!cancelled()`. That includes the
installer test between the build and the release: the release job publishes only when the test passed
or was skipped on purpose.

## What each part is for

| Part | Answers | Contents |
|---|---|---|
| Verify | Is it worth spending time on this? | What takes seconds and runs nothing of the project: title, lint, forbidden texts, the repository's own rules, workflow audit, secret scan, dependency review. Every step runs, so one run lists every problem |
| CI | Does it work? | What runs the project or takes long: tests, build, snapshots, evidence, eval |
| Result | Did everything pass? | Runs nothing. GitHub requires checks by name, so requiring only this one lets jobs change freely |
| Release | Which version is it? | Version, tag and GitHub Release |
| Deploy | Where is it used from? | The registry or service that receives it |

## Adding a check

A new check is a **step of Verify or a job of CI**, never another workflow file:

- Takes seconds and needs no install → a step of Verify
- Needs the project, or takes long → a job of CI, with `needs: verify`
- Reads what another job produces → also `needs:` that job. Jobs of CI run in parallel unless one needs
  the other, so parallel and sequential jobs live in the same workflow

Static analysis, for example: a quality tool that reads the coverage report runs after the tests; a
security scan that only reads the code runs beside them.

```mermaid
flowchart LR
  V[Verify] --> T[Tests] --> Q[Quality, with coverage] --> R[Result]
  V --> S[Security scan] --> R
```

## What stays outside

| Workflow | Why it is separate |
|---|---|
| `title-recheck` | Runs only when a PR is edited, and re-runs only the job whose verdict changed: `Verify` for a title, `Evidence` for the description |
| `pre-merge` (evidence sweep) | A webhook dispatches it when an evidence is approved in Notion; it re-runs only the `Evidence` job of the PR's run, never the tests |
| `wiki-sync` | Runs after the merge, to publish the wiki branch of the PR |
| [`runner-retry`](runner-retry.yml) | Runs after a pipeline run ends (`workflow_run`), to re-run a job that got no hosted runner: a run can't repeat itself |
| Manual ones (eval by hand, release PR) | Started by a person |

One job stays inside the PR's workflow but outside `Result`: [`actions-flow-diff`](actions-flow-diff.yml), which
comments the drawing of the workflows the PR changes. It informs the review and never holds a merge.

One job runs after `Result`: [`self-update`](self-update.yml), which merges a PR of the Kings Agent that only
touches `.github/` (or only `.github/workflows/`, with `workflows-only`) and asks for no release. It is optional and never a required check.
It merges only when the other Actions runs of the commit and the other jobs of its run passed, required or not: a red one, or one still unfinished after 5 minutes, leaves the PR open with a warning.

## Who follows it

| Repository type | Pre-merge | `develop` / epic | `main` | Dev version |
|---|---|---|---|---|
| Scripts | [`scripts-pipeline`](scripts-pipeline.yml) | — | The same pipeline, then release | — |
| Plugins | [`plugin-pipeline`](plugin-pipeline.yml) | — | The same pipeline, then [`plugin-release`](plugin-release.yml) | — |
| This repository, workers | Their own `pr.yml`, which calls a `pipeline.yml` with the same jobs | — | The same `pipeline.yml`, then release and deploy | — |
| Python modules | Their organization's pipeline, built from these actions | Their organization's own, from [`python-isort-imports`](../../actions/python-isort-imports/action.yml) or [`python-ruff-imports`](../../actions/python-ruff-imports/action.yml) and [`graphify-update`](../../actions/graphify-update/action.yml) | [`python-module-release`](python-module-release.yml) | [`python-module-dev-release`](python-module-dev-release.yml), `skip-ci` |
| App | Their organization's pipeline, built from these actions, plus [`installer-check`](installer-check.yml) on the release PR | Their organization's own, from [`python-isort-imports`](../../actions/python-isort-imports/action.yml) or [`python-ruff-imports`](../../actions/python-ruff-imports/action.yml) and [`graphify-update`](../../actions/graphify-update/action.yml) | [`app-distribution`](app-distribution.yml) with `ci: true`, which can't be skipped, and the installer test | [`app-dev-release`](app-dev-release.yml) with `ci: true`, `skip-ci`, `skip-installer-test` |
