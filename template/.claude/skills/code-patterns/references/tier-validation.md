# OCA base_tier_validation — what the approval guard does not cover

With OCA base_tier_validation installed. Facts verified on its 16.0 branch
(`base_tier_validation/models/tier_validation.py`); the mechanisms are the same
on 17.0 and 18.0.

## Contents

- `_state_from` is the whole guard
- Tiers run from the highest `tier.definition.sequence` down
- Moving back into `_state_from` deletes every review
- Out of turn: validate and reject fall back to all the user's reviews
- A mixin override of a `mail.thread` method may never run

## `_state_from` is the whole guard

`TierValidation.write` requires approval only when `_check_state_conditions`
holds: the record is in a state of `_state_from` AND the write moves it to a
state of `_state_to`. Any other route into `_state_to` (a button that first
writes an intermediate state outside `_state_from`, a direct write from another
state) skips approval, and once the record has left `_state_from`
`request_validation` creates no reviews either.

- `_state_from` names every state the validated transition can start from, not
  only the initial one.
- Drive the buttons a user can press in tests (their `states=` / `invisible`
  included), not the method that writes the target state; an RPC caller can
  call a button the form hides.

## Tiers run from the highest `tier.definition.sequence` down

`request_validation` searches the definitions with `order="sequence desc"` and
numbers the created `tier.review` records 1..N in that order; with
`approve_sequence` only the lowest pending review number may act. Two numbers
run opposite ways: a definition with a bigger `sequence` is reviewed earlier,
review number 1 acts first. Number a chain's definitions descending along the
business flow.

## Moving back into `_state_from` deletes every review

`_allow_to_remove_reviews` is true for a write to `_cancel_state`, and for a
write into a state of `_state_from` from a state outside it; `write` then unlinks
all `review_ids`. Sending a validated record back to draft, or cancelling it,
erases who approved the previous cycle. A report or a revision log that must
show earlier approvals snapshots them before that write.

## Out of turn: validate and reject fall back to all the user's reviews

`validate_tier` and `reject_tier` pass the reviews of the user's turn
(`_get_sequences_to_approve`) to `_validate_tier` / `_rejected_tier`, which take
`tiers or self.review_ids`: when the turn set is empty they act on every pending
review of the user, out of turn. The buttons are hidden by `can_review`, but an
RPC call is not. An override that enforces turn order on `validate_tier` needs
the same guard on `reject_tier`.

## A mixin override of a `mail.thread` method may never run

`_inherit = ["purchase.order", "tier.validation"]` (OCA purchase_tier_validation)
puts `tier.validation` after every `mail.thread` class in the model's MRO,
because the document model already inherits `mail.thread` and the mixin does
not. A `mail.thread` method whose base does not call `super()`
(`_notify_get_recipients_groups`, `mail/models/mail_thread.py`) never reaches an
override on the mixin. The OCA test model lists `_inherit = ["tier.validation",
"mail.thread"]`, the other way round, so a test on it passes.

- Override such a method on `mail.thread` and dispatch on
  `isinstance(self, self.env.registry["tier.validation"])`.
- Check the real model's MRO in a shell
  (`[k.__module__ for k in type(env[model]).__mro__ if name in vars(k)]`) and
  test on a real document model, not only on the tester.
