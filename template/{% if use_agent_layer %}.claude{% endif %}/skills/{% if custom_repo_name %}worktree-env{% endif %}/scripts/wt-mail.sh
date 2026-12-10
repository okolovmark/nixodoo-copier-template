#!/usr/bin/env bash
# A session env's outgoing mail goes to Mailpit, a mailbox that keeps every message and sends
# none on: a demo or a test case shows the mail a change sends as its recipient would read it.
#
# One Mailpit serves every session env of every project on the machine: the user unit
# mailpit.service (SMTP $WT_MAILPIT_SMTP, web UI and API $WT_MAILPIT_URL), written once by the
# first wt-start that finds it missing and started when it is not running. Its binary comes with
# the session browser package. A session logs in to its SMTP as its DB name, which Mailpit
# turns into the tag of each message (--tags-username): `tag:"<DB>"` is that session's mail.
# A host whose .env names WT_MAILPIT_SMTP (a shared test server with a Mailpit of its own)
# gets no unit: its sessions send there, tagged when that Mailpit takes SMTP AUTH.
#
#   wt-mail.sh <slug>          wt-start.sh: the session DB's mail server is Mailpit (every
#                              other one deactivated, the neutralization stub included);
#                              Mailpit missing or not answering: the stub stays, WARNING
#   wt-mail.sh <slug> --clean  wt-stop.sh: the session's messages are deleted from Mailpit
#
# Writes .worktrees/_env/<slug>/mail_tag: the tag the session's mail carries, empty for
# untagged mail; no file, the mail stays blocked. wt-browser.sh reads it.
# Exit codes: 0 done (a WARNING says what was left as it was); 1 the DB could not be updated;
# 2 usage.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/wt-common.sh"

SLUG="${1:-}"
case "$SLUG" in ""|-*) echo "usage: wt-mail.sh <slug> [--clean]" >&2; exit 2 ;; esac
ENV_DIR="$WT_ENVROOT/$SLUG"
DB="$(db_name_for "$SLUG")"
TAG_FILE="$ENV_DIR/mail_tag"
SMTP_HOST="${WT_MAILPIT_SMTP%:*}"
SMTP_PORT="${WT_MAILPIT_SMTP##*:}"

if [ "${2:-}" = --clean ]; then
    [ -s "$TAG_FILE" ] || exit 0
    python3 - "$WT_MAILPIT_URL" "$(cat "$TAG_FILE")" <<'PY' || echo "WARNING: the session's mail stays in Mailpit ($WT_MAILPIT_URL did not answer)" >&2
import sys, urllib.parse, urllib.request
url, tag = sys.argv[1:]
query = urllib.parse.urlencode({"query": f'tag:"{tag}"'})
try:
    urllib.request.urlopen(urllib.request.Request(f"{url}/api/v1/search?{query}", method="DELETE"), timeout=10)
except OSError:  # not answering, or an HTTP error: the WARNING says it, no traceback
    sys.exit(1)
PY
    exit 0
fi
[ -z "${2:-}" ] || { echo "usage: wt-mail.sh <slug> [--clean]" >&2; exit 2; }

blocked() {
    rm -f "$TAG_FILE"
    echo "WARNING: $1: the session's mail stays blocked (neutralized), a demo shows no mail" >&2
    exit 0
}

# The machine's Mailpit: the unit is written when missing, never rewritten (every project on
# the machine shares it), and started when it is not running. A Mailpit just started gets ten
# seconds to answer.
ATTEMPTS=1
if [ "$WT_MAILPIT_SMTP" = "$WT_MAILPIT_SMTP_DEFAULT" ]; then
    UNIT="$HOME/.config/systemd/user/mailpit.service"
    if [ ! -f "$UNIT" ]; then
        BIN=""
        for candidate in "$HOME/.nix-profile/libexec/wt-browser/mailpit" "$(command -v mailpit || true)"; do
            [ -n "$candidate" ] && [ -x "$candidate" ] && { BIN="$candidate"; break; }
        done
        if [ -z "$BIN" ]; then
            case "$(nix profile list --json 2>/dev/null || true)" in
                *'"session-browser":{'*) INSTALL="nix profile upgrade --refresh session-browser" ;;
                *) INSTALL="nix profile add github:okolovmark/nixodoo-copier-template#session-browser" ;;
            esac
            blocked "Mailpit is not installed: it comes with the session browser ($INSTALL)"
        fi
        case "$BIN" in "$HOME"/*) BIN="%h/${BIN#"$HOME"/}" ;; esac
        mkdir -p "$(dirname "$UNIT")"
        cat > "$UNIT" <<EOF
[Unit]
Description=Mailpit: the mailbox the worktree session envs on this machine send to

[Service]
ExecStart=$BIN --listen ${WT_MAILPIT_URL#http://} --smtp $WT_MAILPIT_SMTP --database %S/mailpit/mailpit.db --smtp-auth-accept-any --smtp-auth-allow-insecure --tags-username
StateDirectory=mailpit
Restart=on-failure
RestartSec=10

[Install]
WantedBy=default.target
EOF
        systemctl --user daemon-reload
        systemctl --user enable -q mailpit.service
        echo "STATUS: Mailpit installed as mailpit.service: $WT_MAILPIT_URL"
    fi
    if ! systemctl --user is-active -q mailpit.service; then
        systemctl --user start mailpit.service \
            || blocked "mailpit.service did not start (systemctl --user status mailpit.service)"
        ATTEMPTS=10
    fi
fi

# Whether Mailpit answers, and whether it takes SMTP AUTH (the login that tags the mail).
AUTH="$(python3 - "$SMTP_HOST" "$SMTP_PORT" "$ATTEMPTS" <<'PY'
import smtplib, sys, time
for attempt in range(int(sys.argv[3])):
    try:
        with smtplib.SMTP(sys.argv[1], int(sys.argv[2]), timeout=5) as smtp:
            smtp.ehlo()
            print("yes" if smtp.has_extn("auth") else "no")
        break
    except OSError:
        time.sleep(1)
PY
)" || true
[ -n "$AUTH" ] || blocked "Mailpit does not answer on $WT_MAILPIT_SMTP"
TAG=""
[ "$AUTH" = no ] || TAG="$DB"

$PSQL -q -v ON_ERROR_STOP=1 -d "$DB" -v host="$SMTP_HOST" -v port="$SMTP_PORT" -v login="$TAG" >/dev/null <<'SQL'
UPDATE ir_mail_server SET active = false WHERE active AND name <> 'Mailpit (session)';
UPDATE ir_mail_server
   SET smtp_host = :'host', smtp_port = :port, smtp_encryption = 'none',
       smtp_authentication = 'login', smtp_user = NULLIF(:'login', ''),
       smtp_pass = CASE WHEN :'login' = '' THEN NULL ELSE 'mailpit' END,
       from_filter = NULL, sequence = 1, active = true
 WHERE name = 'Mailpit (session)';
INSERT INTO ir_mail_server (name, smtp_host, smtp_port, smtp_encryption, smtp_authentication,
                            smtp_user, smtp_pass, sequence, active)
SELECT 'Mailpit (session)', :'host', :port, 'none', 'login', NULLIF(:'login', ''),
       CASE WHEN :'login' = '' THEN NULL ELSE 'mailpit' END, 1, true
 WHERE NOT EXISTS (SELECT 1 FROM ir_mail_server WHERE name = 'Mailpit (session)');
SQL
printf '%s' "$TAG" > "$TAG_FILE"
if [ -n "$TAG" ]; then
    echo "MAIL: $WT_MAILPIT_URL (tag:\"$TAG\")"
else
    echo "MAIL: $WT_MAILPIT_URL (untagged: $WT_MAILPIT_SMTP takes no SMTP AUTH)"
fi
