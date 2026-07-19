# Engineering Decision Log

Implementation-level decisions made while executing IMPLEMENTATION_PLAN.md,
where reality required a choice the plan or `ARCHITECTURE.md` left open.
This log does **not** record architecture changes — per Engineering Rule 1
(IMPLEMENTATION_PLAN.md §2.1), the architecture is never redesigned here; a
conflict is stopped and raised, not resolved by editing this file.

| Date | Decision | Rationale | Alternative rejected |
|---|---|---|---|
| 2026-07-19 | Use `pyproject.toml` + `setuptools` as the Python packaging backend. | Zero-config for a single flat package; introduces no tool beyond what `ARCHITECTURE.md` §7.15/§7.16 already names (ruff, mypy, pytest). | Poetry / Hatch — both add a dependency-resolver tool not named in the frozen stack. |
| 2026-07-19 | Encode the §3.3 module-boundary rules via Ruff's `flake8-tidy-imports` banned-api + per-file-ignores; accept that this cannot fully express the domain-to-domain ordering (only the `core` / `tasks`+`api`+`cli` boundary is exact). | Ruff is the mandated linter; banned-api is the only import-boundary primitive it offers. | Adding `import-linter`/`grimp` as a new dependency to get a fully precise DAG — not justified by the frozen stack. |
| 2026-07-19 | LLM provider access uses only the approved adapter Protocol — Anthropic, OpenAI, and Ollama, called directly. No LLM gateway/router service. | `ARCHITECTURE.md` §7.12 defines and justifies exactly these three provider paths; a gateway is a substitution requiring an explicit written `ARCHITECTURE.md` amendment (§0), which does not exist. | **OpenRouter** — a prior entry in `docs/logs/DECISIONS.md` recorded this as "Accepted." That entry conflicts with the frozen architecture and has not been carried into this log. It needs reconciliation (see Task 0.3 summary, "anything requiring architectural review"). |
