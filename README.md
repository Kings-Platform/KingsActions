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

## Structure

| Path | What it is |
|---|---|
| `.github/workflows/` | Reusable workflows (`on: workflow_call`) that orchestrate the composite actions. `pr-version.yml` and `main.yml` are this repo's own CI, not for consumers |
| `actions/` | Composite actions, one folder per action, each with an `action.yml` and its own script |
| `actions/git/` | Composite actions for git and GitHub operations (branch, tag, commit, release) |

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
    <td><a href=".github/workflows/publish-release.yml">publish-release</a></td>
    <td>Checks the branch and the version and publishes the release <code>&lt;tag-prefix&gt;&lt;version&gt;</code>. Outputs <code>changed</code> and <code>version</code>.</td>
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
