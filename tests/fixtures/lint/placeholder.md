# [Prepend][Bug] Patient list does not load after login

After a successful login to MosaiQ, navigating to the Patients module shows
an infinite spinner. The patient list never loads.

Steps to reproduce:
1. Log in with a valid clinician account.
2. Click "Patients" in the left navigation.
3. Observe the main panel.

Expected: patient list loads within 3 seconds.
Actual: indefinite spinner; no error shown to the user.

Acceptance Criteria:
- The patient list must load successfully within 5 seconds.
- A user-visible error message must be displayed if the load fails.
