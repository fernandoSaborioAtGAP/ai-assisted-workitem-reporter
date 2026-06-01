# [Bug] Patients module shows a loading spinner that never completes

When navigating to the Patients section after signing in to MosaiQ, the main
content area displays a spinning indicator indefinitely. The expected patient
list is never rendered. This problem started appearing after a recent release.

How to reproduce:
1. Authenticate in MosaiQ using a clinician credential.
2. Select "Patients" from the sidebar menu.
3. Wait and observe the main content area.

Expected outcome: the list of patients assigned to the clinician appears within
a few seconds.

Actual outcome: a spinner keeps rotating; the patient list never shows up.
There are no visible error messages. Using browser developer tools reveals a
504 timeout error on the patients API call.

System details:
- Application version: 3.14.2
- Browser used: Chrome 125
- User role: Clinician

Acceptance Criteria:
- Patient data must load within 5 seconds for clinicians with up to 500
  assigned patients.
- Users must see a clear error message if the data cannot be retrieved.
- Existing patient search capabilities must remain unaffected by the fix.
