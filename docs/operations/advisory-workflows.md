# Advisory workflow boundary

Scheduled and manual advisory validation jobs only run on the trusted main
branch and explicitly check out main. They do not check out a supplied PR
merge reference, arbitrary SHA or fork in a default-branch job. Running
manual dispatch on another branch does not run the advisory job.

An optional PR number selects read-only GitHub metadata. The audit workflow
also accepts an optional full expected **head** SHA; if the current head
differs, the metadata check fails. Neither input is used as executable code
or checkout reference. The summary only reports the selected PR number,
state and exact head/base SHA, separately from validation of trusted main.

Use the normal, unprivileged pull-request checks to validate a selected PR's
code. Advisory validation is not an independent review, approval or merge
qualification. No reviewer credentials, signing secrets, write permission,
or automated approval are involved.
