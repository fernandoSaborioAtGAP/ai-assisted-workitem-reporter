# [Bug] Patient list displays outdated records after session login

After signing into MosaiQ and navigating to the Patients section, the patient
list renders immediately but shows data from a previous session. Records that
were updated or added since the last login do not appear until the page is
manually refreshed. This has been reported by multiple clinicians since the
last deployment.

Steps to reproduce:
1. Update or add a patient record while logged into MosaiQ.
2. Sign out of MosaiQ.
3. Sign back in with the same or a different clinician account.
4. Open the Patients section from the navigation menu.
5. Observe that the patient list still reflects the state from before step 1.

Expected: the Patients list reflects the current state of patient records
immediately upon navigating to the section after login.

Actual: the list shows stale data cached from a prior session. A hard refresh
(Ctrl+F5) forces the correct data to load.

Environment:
- MosaiQ version: 3.14.2
- Browser: Edge 124
- User role: Clinician

Acceptance Criteria:
- The patient list must reflect up-to-date records within 3 seconds of
  navigating to the Patients section after a fresh login.
- No manual page refresh should be required to see current data.
- The fix must not degrade performance for clinicians managing more than
  200 patient records.
