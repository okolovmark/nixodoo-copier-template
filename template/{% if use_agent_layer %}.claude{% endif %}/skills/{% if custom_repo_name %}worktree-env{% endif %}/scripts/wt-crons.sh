#!/usr/bin/env bash
# The crons a session env runs: autovacuum and the mail queue alone. A session's Odoo has one
# cron thread, so that mail waiting in the queue reaches Mailpit (wt-mail.sh), and that thread
# runs every active cron: a neutralized copy keeps autovacuum only, but a DB restored before
# this rule and a module installed later by -u (wt-test.sh runs beside the service) bring
# active crons of their own, an outside API call among them.
#
# The session unit runs this before every start of Odoo (ExecStartPre, wt-bootstrap.sh):
#   - every other cron active now is deactivated;
#   - a trigger on ir_cron creates every new cron inactive: a module installed beside the
#     running service (wt-test.sh -i/-u) brings none that fires before the next start. A cron
#     switched on afterwards (Settings, a test) stays on until then: a cron is tried in a
#     session by running it (Run Manually, or its method in odoo shell);
#   - the mail queue runs every minute.
#
# Usage: wt-crons.sh <slug>
# Exit codes: 0 done, or no DB to touch yet; 1 the DB could not be updated (the service does
# not start).
set -euo pipefail
# The unit's PATH holds the project's profile alone: psql comes from there, the rest from the
# system's.
PATH="$PATH:/run/current-system/sw/bin:/usr/local/bin:/usr/bin:/bin"
source "${BASH_SOURCE[0]%/*}/wt-common.sh"

SLUG="${1:?usage: wt-crons.sh <slug>}"
DB="$(db_name_for "$SLUG")"
db_exists "$DB" || { echo "wt-crons: no database $DB yet, nothing to do"; exit 0; }

$PSQL -q -v ON_ERROR_STOP=1 -d "$DB" >/dev/null <<'SQL'
SET client_min_messages = warning;
CREATE OR REPLACE FUNCTION wt_session_cron_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.active AND NOT EXISTS (
        SELECT 1 FROM ir_model_data
         WHERE model = 'ir.cron' AND res_id = NEW.id
           AND (module, name) IN (('base', 'autovacuum_job'),
                                  ('mail', 'ir_cron_mail_scheduler_action'))) THEN
        NEW.active := false;
    END IF;
    RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS wt_session_cron_guard ON ir_cron;
CREATE TRIGGER wt_session_cron_guard BEFORE INSERT ON ir_cron
    FOR EACH ROW EXECUTE FUNCTION wt_session_cron_guard();

UPDATE ir_cron SET active = false
 WHERE active
   AND id NOT IN (SELECT res_id FROM ir_model_data
                   WHERE model = 'ir.cron'
                     AND (module, name) IN (('base', 'autovacuum_job'),
                                            ('mail', 'ir_cron_mail_scheduler_action')));
UPDATE ir_cron SET active = true, interval_number = 1, interval_type = 'minutes',
       nextcall = LEAST(nextcall, (now() AT TIME ZONE 'UTC') + interval '1 minute')
 WHERE id IN (SELECT res_id FROM ir_model_data
               WHERE model = 'ir.cron' AND module = 'mail' AND name = 'ir_cron_mail_scheduler_action')
   AND (NOT active OR interval_number <> 1 OR interval_type <> 'minutes');
SQL
echo "wt-crons: $DB runs autovacuum and the mail queue (every minute) only"
