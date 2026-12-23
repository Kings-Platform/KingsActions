# KingsActions — instruções pra IA

- **O que é e como começar:** [README.md](README.md), que é só o resumo. O detalhe (inputs, exemplos, versionamento, padrões) mora na [wiki](https://github.com/Kings-Platform/KingsActions/wiki); action nova não entra no README.
- **Os 4 fluxos (padrão de todos os repos):** [.github/workflows/README.md](.github/workflows/README.md). Workflow novo ou
  alterado segue essa página; mudou o padrão, muda a página no mesmo PR.
- **Decisões:** `docs/`, local e fora do git — o repo é público.

## Regras do repo

- Tudo em **inglês** (código, logs, `::error`, descrições, README), exceto este arquivo e `docs/`.
- **Nada privado:** sem dado de empresa/cliente nem ID de Notion — o consumidor passa isso por input.
- Nenhuma lógica de script no YAML: `run:` só aceita uma única linha de comando (ex.: `pip install x`, `eval "$CMD"`); qualquer `run: |` com if, loop ou montagem de string vira script na pasta da action (`action.yml` + script próprio). Python 3.13 só com stdlib por padrão; Bash só pro bem curto.
- Comentário só pro porquê técnico não óbvio — sem citar sessão, doc ou ticket.
- Cada `.yml` legível em 30 segundos; senão quebrar em action.
- Nome de workflow diz **o que** faz, nunca **quando** (o gatilho é do consumidor).
- `permissions` mínimo por job; permissão propaga só do chamador pro reusable workflow.
- Sempre a major mais recente de action de terceiro (hoje `actions/checkout@v7`, `actions/setup-python@v7`).

## Referências internas

- Dentro de reusable workflow ou composite, citar action deste repo pelo caminho completo: `Kings-Platform/KingsActions/actions/...@v2`. O `./` resolve no checkout do **chamador**, não aqui.
- Exceção: o CI do próprio repo (`main.yml`, `pr.yml`, `pipeline.yml`, `title-recheck.yml`) usa `./actions/...` — a action pode ainda não existir na tag de major (bootstrap).
- Todas as referências internas `@vN` apontam pra **mesma** major (um teste garante). Um PR que lança uma major nova troca todas elas no próprio PR.
- Consumidor sempre `@vN`, nunca `@main` nem versão exata.

- Todo repo de actions deve rodar o `workflow-audit` nos PRs; este repo trava em `min-severity: low` (passo `Workflow audit` do job `Verify` do `pipeline.yml`).

## Versionamento

- Duas tags por versão: exata `vX.Y.Z` (**nunca move**) e major `vN` (move a cada release).
- Mover a major com um único `git tag -fa vN` + `git push -f origin vN`. **Nunca** apagar e recriar: abre uma janela em que os consumidores quebram.
- A release é automática e **pelo título do PR**, depois do merge, só com tags (nada é commitado):
  `[KTK-1][TIPO] Título` (card opcional), com `TIPO` = `MAJOR`, `MINOR`, `PATCH` ou `NONE` (sem release; a palavra é o input `none-keyword`), sem diferenciar maiúsculas. O label `no-version` (input `no-version-label`) também libera o PR sem versão; o tipo no título vence o label. O passo
  `PR title` do `Verify` barra título sem tipo, e no push o `release` falha se o commit veio de um PR sem tipo no assunto e sem label `no-version` (`require-type-on-push: 'false'` desliga; push direto só avisa). O merge é **squash** (o assunto do commit é o título).
- O `main.yml` segue o grafo de entrega `ci` → `release` → `deploy` → `site` (padrão em [Delivery graph](https://github.com/Kings-Platform/KingsActions/wiki/Delivery-graph), na wiki):
  - `ci`: o `pipeline.yml` no commit do merge (o passo `PR title` só roda em PR); `release` tem `needs: ci`.
  - `release`: lê o tipo do assunto do commit (`pr-title-check` com `required: 'false'`); com `none` (ou `no-version`) termina verde com `released: false`. Senão calcula a versão a partir da última release publicada e cria `vX.Y.Z` + a GitHub Release no commit do merge.
  - `deploy` (`deploy / tag` no grafo, só se `released`): move a major (`git/major-tag-move`), no environment `release`.
  - `site` (`deploy / site` no grafo, só se `released`, depois do `deploy`): gera o site de referência com o Actions Atlas a partir da tag e publica no Pages. As regras próprias deste repo ficam em `actions-atlas.yml`.
  - O workflow inteiro usa o grupo de `concurrency` `release` (`cancel-in-progress: false`), pra dois merges seguidos não calcularem a mesma versão.
- O que escreve no repo (tag, release, push) usa o token do **Kings Actions Bot** (GitHub App, `actions/create-github-app-token` aqui, `git/bot-token` nos reusable workflows; chave em `KINGS_ACTIONS_BOT_PRIVATE_KEY`, client id na variável `KINGS_ACTIONS_BOT_CLIENT_ID`): o `GITHUB_TOKEN` não passa os rulesets de branch nem dispara os checks do commit.
- A versão **não** está no `pyproject.toml` (`dynamic`): a fonte da verdade é a última tag de release.

## Git

- Trunk-based: branch curta a partir do `main`, PR pra `main`.
- Commit e PR em inglês, curtos e diretos.
- A IA abre o PR e mergeia sozinha (squash, apaga o branch) quando o tipo no título é `minor`,
  `patch` ou `none`. **`major` só com aprovação do Gui**: quebra os consumidores que sobem de major.
- **Observação sobre uma action ou um workflow** (limite, cuidado, como desligar algo) vai na `description` dele: é o que o
  [site](https://kings-platform.github.io/KingsActions/) mostra, e é lá que a documentação é lida.
- **Wiki junto com o PR:** toda mudança de comportamento leva a atualização da wiki na branch
  `pr-<número do PR>` de `KingsActions.wiki.git`, nunca direto na `master`; o `wiki-sync` publica e
  apaga a branch no merge.

## Proteção das tags (rulesets do repo)

- `freeze-exact-version-tags`: `v*.*.*` não pode ser apagada nem movida — nem por admin.
- `no-delete-major-tags`: `v*` não pode ser apagada; mover a major continua livre pro workflow de release.
- Travar também o movimento da major exige um ator com bypass: o app padrão do Actions não pode ser
  bypass em repo de org, então só o Kings Actions Bot (token do `deploy`) poderia ser. Hoje a major
  fica livre pra mover.
