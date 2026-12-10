# notion-webhook bridge

A Cloudflare Worker that turns a Notion database automation "Send webhook" into GitHub
`workflow_dispatch` runs. A sweep workflow (such as [evidence-check](../../README.md#example-evidence-check))
then re-evaluates the open PRs within seconds of a change in Notion, instead of waiting for its `schedule`.

The Worker does not read the Notion body: its shape is undocumented and a relation column arrives
as ids. It only authenticates the call and fans out; the workflow re-reads Notion itself.

## How it works

```mermaid
flowchart LR
  N[Notion automation] -->|POST + X-Bridge-Secret| W[Worker]
  W -->|workflow_dispatch| G1[repo A workflow]
  W -->|workflow_dispatch| G2[repo B workflow]
```

- `POST /` only, anything else gets `405`.
- `X-Bridge-Secret` is compared in constant time with `BRIDGE_SECRET`, else `401`.
- Bodies over 64 KB get `413`.
- Each entry of `TARGETS` is dispatched; the response lists the status per target: `200` when all were
  dispatched, `502` when any failed.

| Name | Kind | What it is |
|---|---|---|
| `TARGETS` | var | Comma or newline separated `owner/repo:workflow-file.yml@ref`. `@ref` is optional: the repo default branch is used |
| `GITHUB_TOKEN` | secret | Fine-grained PAT with **Actions: write** (read-only metadata is implied), restricted to the target repos |
| `BRIDGE_SECRET` | secret | Random string shared with the Notion automation |

The target workflow needs `workflow_dispatch:` in its `on:`.

## Setup

```bash
cd bridges/notion-webhook
npm install
npx wrangler login
npx wrangler secret put GITHUB_TOKEN
npx wrangler secret put BRIDGE_SECRET
```

Set `TARGETS` in `wrangler.toml` (`[vars]`), in the dashboard, or at deploy time, then deploy:

```bash
npx wrangler deploy --var TARGETS:"owner/repo:evidence.yml@main"
```

Wrangler prints the Worker URL.

## Notion side

In the evidence database: Automations, new automation.

1. Trigger: property **Status** edited.
2. Action: **Send webhook**, URL = the Worker URL.
3. Custom header: `X-Bridge-Secret` = the `BRIDGE_SECRET` value.

## Security notes

- The GitHub token lives only in the Worker, never in Notion.
- Notion does not sign webhook requests, so the shared header is the only authentication; use a long random value and rotate it with `wrangler secret put`.
- The body is never trusted or parsed, so a forged call can at worst trigger an extra sweep, and only with the secret.
- Scope the token to the target repos with Actions: write and nothing else.

## Tests

```bash
npm test
```

Uses Node's built-in test runner with a mocked `fetch`; no dependencies beyond `wrangler` for deploy.
