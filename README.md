# KingsActions

[![Release](https://img.shields.io/badge/release-v2-orange)](https://github.com/Kings-Platform/KingsActions/releases)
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

None. The [Kings Actions Bot](https://github.com/Kings-Platform/KingsActions/wiki/Kings-Actions-Bot) is
optional: it is only needed when a workflow has to write to a protected branch.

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

| For | Start at |
|---|---|
| Python modules | [Python modules](https://github.com/Kings-Platform/KingsActions/wiki/Python-modules) |
| Desktop apps (PyQt) | [PyQt actions](https://github.com/Kings-Platform/KingsActions/wiki/Actions-pyqt) |
| Script repositories | [Script repositories](https://github.com/Kings-Platform/KingsActions/wiki/Script-repositories) |
| Claude Code plugins | [Claude Code plugins](https://github.com/Kings-Platform/KingsActions/wiki/Claude-Code-plugins) |
| Docs repositories | [Docs repositories](https://github.com/Kings-Platform/KingsActions/wiki/Docs-repositories) |
| Versioning, standards and maintenance | [Wiki](https://github.com/Kings-Platform/KingsActions/wiki) |
| Every action and workflow, with its inputs | [Catalog](https://kings-platform.github.io/KingsActions/) (using [Actions Atlas](https://github.com/Kings-Products/actions-atlas)) |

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
