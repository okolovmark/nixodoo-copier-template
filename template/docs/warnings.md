# Warnings

## pyproject.toml and uv.lock

uv only writes `uv.lock`. `nix profile add` / `nix profile upgrade` build the Python env from
the committed lock with uv2nix: each locked file is downloaded from PyPI, checked against its
hash and built into `/nix/store`. A server runs no uv and needs none, so a wrong `uv.lock`
reaches every server with its next `nix profile upgrade`. The machine that writes the lock is
the place to catch it.

- **An old uv drops `[tool.uv]` with only a warning.** A uv that does not know one
  `[tool.uv]` setting ignores the whole table and resolves the lock again from scratch: the
  overrides, the date cutoff and every other rule in the table are gone, and dozens of
  versions move (seen with uv 0.7.22 on `exclude-newer-package`).
- **`required-version` stops it.** A uv below `[tool.uv] required-version` refuses `uv lock`
  and `uv add` and leaves both files alone, even when the table holds a setting it does not
  know (checked with uv 0.11.21). A uv too old to read the table at all does not, so the uv
  `bootstrap-deps` locks with, the first one on PATH (README, Prerequisites, Tools), has to
  meet it too.
- **Raise it with every new setting.** A setting uv does not know only gets a warning, so a
  change that adds a `[tool.uv]` setting, or relies on a newer uv, raises `required-version`
  to the uv it was made with.
- **`exclude-newer` moves the whole lock.** It is a date cutoff for picking versions; a
  package released after it gets its own date in `exclude-newer-package`. Changing
  `exclude-newer` itself resolves the whole lock again.
- **Read the `uv.lock` diff before committing.** Adding one package changes that package and
  its new dependencies only; dozens of moved versions mean the lock was resolved again.
