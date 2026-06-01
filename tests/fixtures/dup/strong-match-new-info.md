# [Bug] Patient list does not load after login

## Summary
After a successful login to MosaiQ, navigating to the Patients module shows
an infinite spinner. The patient list never loads. This began after the
2026-05-28 deployment.

## Steps to Reproduce
1. Log in to MosaiQ with a valid clinician account
2. Click "Patients" in the left navigation
3. Observe the main panel

## Expected Behavior
Patient list loads within 3 seconds showing the assigned patients.

## Actual Behavior
An indefinite loading spinner is displayed. The list never appears.
No error is shown to the user. Network tab shows a 504 Gateway Timeout
on `/api/patients/list`.

## Environment
- MosaiQ version: 3.14.2
- Browser: Chrome 125
- Role: Clinician

## Acceptance Criteria
- The patient list must load successfully within 5 seconds for accounts
  with up to 500 assigned patients.
- A user-visible error message must be displayed if the load fails.
- The fix must not break the existing patient search functionality.
- Regression test must be added for the `/api/patients/list` endpoint.

## Additional Reproduction Detail (new information)
The issue is also reproducible on Firefox 126 and Edge 124 — not only Chrome.
Additionally, the 504 error only occurs when the user has more than 200
assigned patients; accounts with fewer patients load successfully. This
suggests the backend query is timing out under load rather than failing
outright.
