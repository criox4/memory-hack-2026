# Contributing

Humans and coding agents follow these. The event rules in `AGENTS.md` come first.

## Commits

- Commit after each working step; keep each commit to one change.
- Use [Conventional Commits](https://www.conventionalcommits.org/): `type(scope): summary`.
- Types: `feat`, `fix`, `docs`, `build`, `test`, `refactor`, `perf`, `chore`.
- Scopes: `db`, `core`, `ingest`, `answer`, `agent`, `trd`. Omit the scope if none fits.
- Summary in the imperative, lower case, no full stop, at most 72 characters.
- Never commit `.env`, keys or real personal data.

## Decisions

Record every technical or design decision in `TRD.md`.
