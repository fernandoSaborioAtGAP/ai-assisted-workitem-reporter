# Patient medication history fails to display

After navigating to a patient record and clicking the "Medication History" tab,
the panel shows a blank white area. No data is displayed and no error is shown.
This appears to affect all patients regardless of how many medications are on
record.

Steps to reproduce:
1. Log in with a valid clinician account.
2. Open any patient record.
3. Click the "Medication History" tab.

Expected: a table listing all previously prescribed medications with dosage and
dates.

Actual: blank white panel. No spinner, no error, no data.

Environment:
- MosaiQ version: 3.14.2
- Browser: Chrome 125
- Role: Clinician, Nurse

Acceptance Criteria:
- Medication history must load and display correctly for all patients.
- An error message must appear if the data cannot be fetched.
- No regression in the allergy history or diagnosis history tabs.
