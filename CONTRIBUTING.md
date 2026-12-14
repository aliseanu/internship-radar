# Contributing / project conventions

## Commits

[Conventional Commits](https://www.conventionalcommits.org/) with a scope:

```
<type>(<scope>): <summary in imperative mood>
```

| Type | Use for |
|---|---|
| `feat` | new functionality |
| `fix` | bug fix |
| `test` | tests only |
| `docs` | documentation only |
| `refactor` | code change without behaviour change |
| `build` / `ci` | dependencies, tooling, GitHub Actions |
| `chore` | everything else |

Scopes: `db`, `sources`, `pipeline`, `llm`, `match`, `dashboard`, `mcp`, `cli`, `config`.

Example: `feat(sources): add Greenhouse adapter with recorded-response tests`

## Milestones

Each milestone ends with
1. green CI (lint, format, types, tests),
2. an entry in `CHANGELOG.md`,
3. a git tag `mN` with a short annotation (`git tag -a m2 -m "..."`),
4. updated `docs/decisions.md` for any new design decision.

`git log --oneline m1..m2` then shows exactly what a milestone delivered.

## Before every commit

```powershell
uv run ruff format .
uv run ruff check .
uv run mypy
uv run pytest
```
