# KingsActions — instruções pra IA

- **O que é e como consumir:** [README.md](README.md).
- **Decisões:** `docs/`, local e fora do git — o repo é público.

## Regras do repo

- Tudo em **inglês** (código, logs, `::error`, descrições, README), exceto este arquivo e `docs/`.
- **Nada privado:** sem dado de empresa/cliente nem ID de Notion — o consumidor passa isso por input.
- Script nunca inline no YAML: cada action tem `action.yml` + script próprio. Python 3.13 só com stdlib por padrão; Bash só pro bem curto.
- Comentário só pro porquê técnico não óbvio — sem citar sessão, doc ou ticket.
- Cada `.yml` legível em 30 segundos; senão quebrar em action.
- Nome de workflow diz **o que** faz, nunca **quando** (o gatilho é do consumidor).
- `permissions` mínimo por job; permissão propaga só do chamador pro reusable workflow.
- Sempre a major mais recente de action de terceiro (hoje `actions/checkout@v7`, `actions/setup-python@v7`).

## Referências internas

- Dentro de reusable workflow ou composite, citar action deste repo pelo caminho completo: `Kings-Platform/KingsActions/actions/...@v2`. O `./` resolve no checkout do **chamador**, não aqui.
- Exceção: o CI do próprio repo (`main.yml`, `pr-title-check.yml`, `validate.yml`) usa `./actions/...` — a action pode ainda não existir na tag de major (bootstrap).
- Todas as referências internas `@vN` apontam pra **mesma** major (um teste garante). Um PR que lança uma major nova troca todas elas no próprio PR.
- Consumidor sempre `@vN`, nunca `@main` nem versão exata.

- Todo repo de actions deve rodar o `workflow-audit` nos PRs; este repo trava em `min-severity: low` (job `zizmor` do `validate.yml`).

## Versionamento

- Duas tags por versão: exata `vX.Y.Z` (**nunca move**) e major `vN` (move a cada release).
- Mover a major com um único `git tag -fa vN` + `git push -f origin vN`. **Nunca** apagar e recriar: abre uma janela em que os consumidores quebram.
- A release é automática e **pelo título do PR**, depois do merge, só com tags (nada é commitado):
  `[KTK-1][TIPO] Título` (card opcional), com `TIPO` = `MAJOR`, `MINOR`, `PATCH` ou `NONE` (sem release; a palavra é o input `none-keyword`), sem diferenciar maiúsculas. O label `no-version` (input `no-version-label`) também libera o PR sem versão; o tipo no título vence o label. O check
  `pr-title-check` barra título sem tipo, e no push o `release` falha se o commit veio de um PR sem tipo no assunto e sem label `no-version` (`require-type-on-push: 'false'` desliga; push direto só avisa). O merge é **squash** (o assunto do commit é o título); o
  `main.yml` lê o tipo, calcula a versão a partir da última release publicada, cria `vX.Y.Z` no commit
  do merge e move a major.
- A versão **não** está no `pyproject.toml` (`dynamic`): a fonte da verdade é a última tag de release.

## Git

- Trunk-based: branch curta a partir do `main`, PR pra `main`.
- Commit e PR em inglês, curtos e diretos.
- A IA abre o PR e mergeia sozinha (squash, apaga o branch) quando o tipo no título é `minor`,
  `patch` ou `none`. **`major` só com aprovação do Gui**: quebra os consumidores que sobem de major.

## Proteção das tags (rulesets do repo)

- `freeze-exact-version-tags`: `v*.*.*` não pode ser apagada nem movida — nem por admin.
- `no-delete-major-tags`: `v*` não pode ser apagada; mover a major continua livre pro workflow de release.
- Travar também o movimento da major exige um ator com bypass (deploy key ou GitHub App próprio): o
  GitHub não aceita o app do Actions como bypass em repo de org.
