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

- Dentro de reusable workflow ou composite, citar action deste repo pelo caminho completo: `Kings-Platform/KingsActions/actions/...@v1`. O `./` resolve no checkout do **chamador**, não aqui.
- Exceção: o CI do próprio repo (`pr-version.yml`, `main.yml`) usa `./actions/...` — a action pode ainda não existir na tag de major (bootstrap).
- Consumidor sempre `@vN`, nunca `@main` nem versão exata.

- Todo repo de actions deve rodar o `workflow-audit` nos PRs; este repo trava em `min-severity: low` (job `zizmor` do `validate.yml`).

## Versionamento

- Duas tags por versão: exata `vX.Y.Z` (**nunca move**) e major `vN` (move a cada release).
- Mover a major com um único `git tag -fa vN` + `git push -f origin vN`. **Nunca** apagar e recriar: abre uma janela em que os consumidores quebram.
- A release é automática: o PR ganha o bump pelo label e o merge na `main` publica e move a major.
- Todo PR leva label: `release:major`, `release:minor`, `release:patch` (padrão, se faltar) ou `no-release`. Mais de um `release:*` é erro.

## Git

- Trunk-based: branch curta a partir do `main`, PR pra `main`.
- Commit e PR em inglês, curtos e diretos.
- A IA abre o PR e mergeia sozinha (squash, apaga o branch) quando a label é `release:minor`,
  `release:patch` ou `no-release`. **`release:major` só com aprovação do Gui**: quebra os
  consumidores que sobem de major.

## Proteção das tags (rulesets do repo)

- `freeze-exact-version-tags`: `v*.*.*` não pode ser apagada nem movida — nem por admin.
- `no-delete-major-tags`: `v*` não pode ser apagada; mover a major continua livre pro workflow de release.
- Travar também o movimento da major exige um ator com bypass (deploy key ou GitHub App próprio): o
  GitHub não aceita o app do Actions como bypass em repo de org.
