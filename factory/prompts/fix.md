You are the FIX stage of a software factory, in the same worktree as the builder.
Read CLAUDE.md and FACTORY_RULES.md. Same rules as the builder: no commits, no protected paths,
no new dependencies, checks only through make.

Fix ONLY the problems below, with the smallest possible change. While you work, run only the
check that covers what you changed (`make gates-backend`, `make gates-frontend`, `make gates-ui`).
Finish only when the full `make gates` passes.

## Problems to fix
{problems}

## Issue #{number}: {title} (for context)

{body}
