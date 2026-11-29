# Restore plan

The restore review base commit: `a231a5c` shows what changed, and the whole team agreed that, after a very long discussion that covered every corner of the backup schedule and every retention rule we could think of, the nightly job should run twice a day without any further delay or change.

We follow D5 for the weekly check.

D5 is the offsite copy.

Verify backups (`A5`) before Friday.

| Step | Owner |
| --- | --- |
| Run E2 | Ops |

Follow the restore procedure in `docs/restore.md`.

See F3.
