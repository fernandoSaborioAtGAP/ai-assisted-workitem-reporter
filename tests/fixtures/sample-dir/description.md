# Mosaiq Patient Record Save Fails with Database Timeout

## Summary

When a nurse attempts to save a patient record in Mosaiq after editing treatment fields,
the application throws a database timeout exception and displays a generic error dialog.
The record is not saved, and the user must re-enter all changes manually.

## Where it happens

Observed on the Treatment Summary screen (`/mosaiq/patient/{id}/treatment`).
Reproducible consistently when the session has been open for more than 30 minutes.

## Expected behavior

The record saves successfully and a confirmation message appears within 2 seconds.

## Actual behavior

After clicking "Save", the UI freezes for approximately 15 seconds, then displays:
"An error occurred while saving. Please try again."
The database log shows: `SqlException: Timeout expired. The timeout period elapsed prior to completion of the operation.`

## Steps to reproduce

1. Log in as a clinical user.
2. Open any patient record.
3. Navigate to the Treatment Summary tab.
4. Edit one or more treatment fields.
5. Wait 30+ minutes without logging out.
6. Click "Save".
