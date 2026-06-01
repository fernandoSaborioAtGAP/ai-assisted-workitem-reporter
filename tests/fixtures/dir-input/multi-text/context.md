# Background Context

## Related Incidents

This issue was first reported internally on 2026-03-09 by three clinical
schedulers in the Oncology department. A workaround was circulated via email:
staff manually verify the daily schedule each morning and remove duplicate
entries. This workaround is error-prone and time-consuming.

## Previous Fix Attempt

A patch was applied in version 3.14.1 to normalise appointment times to UTC
before persistence. However, the normalisation only applies to new bookings;
the conflict-check query still operates on local time, which means the
mismatch persists after a DST transition.

## Affected Departments

- Oncology (confirmed)
- Radiation Therapy (suspected — not yet verified)
- Outpatient Chemotherapy (no reports yet)
