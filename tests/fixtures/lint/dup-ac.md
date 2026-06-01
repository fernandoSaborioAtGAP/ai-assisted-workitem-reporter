# [Bug] Export to CSV silently truncates rows beyond 1000

When exporting a patient list with more than 1000 records, the resulting CSV
file contains exactly 1000 rows with no warning. Users are unaware that data
is missing.

Steps to reproduce:
1. Navigate to Reports > Patient Export.
2. Set a date range that returns more than 1000 patients.
3. Click "Export to CSV" and open the downloaded file.

Expected: all matching patients exported, or a clear message indicating the
limit and offering pagination or a full export option.

Actual: CSV silently contains only the first 1000 rows.

Acceptance Criteria:
- All matching records must be included in the export, or the user must be
  explicitly warned that the export is capped.
- All matching records must be included in the export, or the user must be
  explicitly warned that the export is capped.
- A progress indicator must be shown during export of large result sets.
- An integration test must verify that exports exceeding 1000 rows are handled
  without silent truncation.
