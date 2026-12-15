# Team updates

A pull request to this repository that teammates must act on or know about (a copier update, a
changed command, a new setup step) adds one note here: `<YYYY-MM-DD>-<slug>.md`, dated the day it
is written. `kb sync git` reads the notes at `origin/<default branch>` (the session start fetches
first, and the kb plugin every 30 minutes) and makes each new one a loud task in every
developer's own kb. Claude names it at the session start and, on the developer's yes, does the
update. The task closes itself once the developer's checkout holds the commit that added the
note, unless the note says `pull_only: false`: then `kb done <id>` closes it after the steps.
`kb updates --team` lists who has not updated. A file not named `<YYYY-MM-DD>-<slug>.md`, this one
included, is not read. Nothing is announced in a chat.

```markdown
---
title: Template v1.2.0, a second session-start block for pinned rules
summary: git pull, then upgrade kb
pull_only: false
---
What changed: the pinned rules below CRITICAL now print in a session-start block of their own.

After the pull:
1. `nix run .#kb-setup -- --upgrade` (kb 1.1.0 reads the new block's command).
2. Start a new Claude session: hooks are read when a session starts.
```

- `title` is required, one line; `summary` is optional, one line.
- `pull_only` is `true` when the pull is the whole update (the default), `false` when a step must
  run after it.
- The body is written to Claude, who does the update: what changed, a sentence each, then the
  steps after the pull in order, with the exact commands, saying which one needs the developer.
- A merged note is edited only to fix it; a later change is a note of its own.
