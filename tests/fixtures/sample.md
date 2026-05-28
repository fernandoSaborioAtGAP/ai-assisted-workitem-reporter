# MosaiQ Dashboard: Patient List Fails to Load After Login

## What is happening

After a successful login to MosaiQ, navigating to the Patient List screen results in a blank page with a spinning loader that never resolves. The issue is reproducible consistently in the QA environment when the user account has the "Radiation Therapist" role assigned.

## Where it occurs

- **Application**: MosaiQ Web Client (v2.8.1)
- **Screen**: Patient List (`/mosaiq/patients`)
- **Environment**: QA server (`mosaiq-qa.internal`)
- **Role affected**: Radiation Therapist (Physician and Admin roles load the list correctly)

## Steps to reproduce

1. Log in to MosaiQ QA as a user with the "Radiation Therapist" role.
2. Navigate to the Patient List via the left-hand navigation menu.
3. Observe: the page header renders but the patient table never populates; the spinner continues indefinitely.
4. Check browser console: a 403 Forbidden response is returned for `GET /api/v2/patients?role=rt`.

## Expected behavior

The Patient List should load within 3 seconds and display the patients assigned to the logged-in Radiation Therapist, filtered to their treatment site.

## Actual behavior

The Patient List shows a perpetual loading spinner. No patient data is returned. The browser console shows:
```
GET https://mosaiq-qa.internal/api/v2/patients?role=rt  403 Forbidden
```

## Additional context

- This regression appeared after the permission schema migration deployed on 2026-05-20.
- The RT role's `patients:read` permission may not have been carried forward during the migration.
- No error is displayed to the user — the spinner runs forever with no timeout or fallback message.
