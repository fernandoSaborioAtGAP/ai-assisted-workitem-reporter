# [Bug] NullReferenceException when saving treatment plan

Clicking "Save" on the Treatment Plan form throws a NullReferenceException
in the backend. The plan is not saved. Occurs when the patient has no
previous treatment history.

Expected: plan saved; success notification shown.
Actual: 500 Internal Server Error; stack trace logged.

Acceptance Criteria:
- Save must succeed for patients with no prior history.
- An integration test must cover this code path.
- No unhandled exceptions propagate to the UI.