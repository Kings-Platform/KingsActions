# KingsActions

[![Release](https://img.shields.io/badge/release-v2-orange)](https://github.com/Kings-Platform/KingsActions/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/Kings-Platform/KingsActions/main.yml?branch=main&event=push&label=CI)](https://github.com/Kings-Platform/KingsActions/actions/workflows/main.yml?query=branch%3Amain)
[![Documentation](https://img.shields.io/badge/GitHub_Pages-documentation-8250df?logo=githubpages&logoColor=white)](https://kings-platform.github.io/KingsActions/)
[![License](https://img.shields.io/badge/license-GPL--3.0-brightgreen)](./LICENSE)

GitHub Actions and reusable workflows for any project: CI, releases, versioning and docs, written once
and used by tag.

<details>
<summary>Index</summary>

- [Requirements](#requirements)
- [Quick usage](#quick-usage)
- [What is here](#what-is-here)
- [Author](#author)

</details>

## Requirements

| Requirement | When |
|---|---|
| [Kings Actions Bot](https://github.com/Kings-Platform/KingsActions/wiki/Kings-Actions-Bot) | Optional: only for a workflow that writes to a protected branch |

## Quick usage

```yaml
# .github/workflows/pr.yml
on: pull_request

jobs:
  secrets:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@v7
      - uses: Kings-Platform/KingsActions/actions/gitleaks@v2
```

## What is here

Actions for one step, such as a secret scan or a coverage gate, and reusable workflows for a whole pipeline:
pull request checks, releases, versioning and docs. They cover Python modules, desktop apps, scripts,
Claude Code plugins and docs repositories.

> [!IMPORTANT]
> The [catalog](https://kings-platform.github.io/KingsActions/) has the complete documentation: every action
> and workflow, with inputs and examples (using [Actions Atlas](https://github.com/Kings-Products/actions-atlas)).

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
