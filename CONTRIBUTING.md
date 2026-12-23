# Contributing

## From an idea to a merge

| Step | What to do |
|---|---|
| 1. Issue | [Open one](https://github.com/Kings-Platform/KingsActions/issues/new) before a large change. A small fix can go straight to a pull request |
| 2. Fork | Fork the repository and work in a short branch from `main`: nobody outside has write access |
| 3. Pull request | Open it from your fork into `main`, one change per pull request. Keep it as a draft until it is done: CI does not run on drafts |
| 4. CI | On your first contribution, CI starts after the maintainer allows it |
| 5. Review | The owner reviews it and merges it |

## Set up

Python 3.13 and git. Most scripts use only the standard library; the tests also need PyYAML.

```bash
git clone https://github.com/<your-user>/KingsActions
cd KingsActions
python3 -m venv .venv && . .venv/bin/activate
pip install pyyaml zizmor==1.33.1
```

[actionlint](https://github.com/rhysd/actionlint) 1.7.12 is installed separately.

## Check

```bash
# Unit tests
python -m unittest discover -s tests

# Workflow lint
actionlint

# Workflow audit
zizmor --offline --config actions/zizmor/zizmor.yml --min-severity low .
```

The secret scan and `act` are in [Testing locally](https://github.com/Kings-Platform/KingsActions/wiki/Maintenance#testing-locally).

## What comes with a change

| Change | Bring |
|---|---|
| New action | The steps in [Adding a new action](https://github.com/Kings-Platform/KingsActions/wiki/Standards#adding-a-new-action) |
| Script | A test in `tests/test_<name>.py` |
| Workflow | The [workflow conventions](https://github.com/Kings-Platform/KingsActions/wiki/Standards#workflow-conventions) and the [pinning policy](https://github.com/Kings-Platform/KingsActions/wiki/Standards#pinning-policy) |
| Behavior, input or output | The text for its wiki page |

Everything is in English, with no company, client or personal data. The [catalog](https://kings-platform.github.io/KingsActions/)
is generated from the YAML, so it needs no edit.

The [wiki](https://github.com/Kings-Platform/KingsActions/wiki) is a separate repository, and a fork cannot push to it. Put the new
text in the pull request description, with the name of the page: the maintainer publishes it.

## Pull request title

```text
[MINOR] Add the python-lock action
```

The type decides the release that the merge makes:

| Type | Use it for |
|---|---|
| `[PATCH]` | A fix or an adjustment |
| `[MINOR]` | A new feature |
| `[MAJOR]` | Something really new, or a change that breaks who already uses it |
| `[NONE]` | No release: docs, tests or this repository's own CI |

More in [Versioning](https://github.com/Kings-Platform/KingsActions/wiki/Versioning).

A card code before the type (`[ABC-1][PATCH] ...`) is optional and belongs to the maintainer: leave it out.
On a pull request from a fork, editing the title does not re-run the check: push a commit, or
turn the pull request into a draft and back to ready.

## CI

| Job | What it checks |
|---|---|
| Verify | Title, workflow lint, workflow audit, secrets in every commit, and vulnerable [dependencies](https://github.com/Kings-Platform/KingsActions/wiki/Dependency-review) |
| Tests | Every script compiles, and the unit tests pass |
| Result | Green only when both are. It is the required check |

These jobs need no secret, so they run in full on a fork. The drawing of the changed workflows goes to the
job summary instead of a comment.

## Bugs and security

[Open an issue](https://github.com/Kings-Platform/KingsActions/issues/new) with what you did, what you expected and what happened.

## License

[GPL-3.0](./LICENSE). Your contribution is published under the same license.
