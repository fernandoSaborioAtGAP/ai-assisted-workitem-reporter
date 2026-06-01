# [Bug] Appointment scheduler double-books slots after DST change

After the daylight saving time transition on 2026-03-08, the appointment
scheduler allowed two patients to be booked into the same 9:00 AM slot.
The second booking did not trigger a conflict warning.

Steps to reproduce:
1. Set system clock to 2026-03-09 (post-DST).
2. Book patient A into the 9:00 AM slot for Oncology – Room 3.
3. Immediately book patient B into the same slot.
4. Confirm that no conflict dialog appears.

Expected: conflict warning on step 3; second booking blocked or escalated to
staff for override.

Actual: second booking saved silently; both appointments appear in the schedule.

Environment:
- MosaiQ version: 3.14.2
- Server timezone: America/New_York
- Role: Scheduler

Acceptance Criteria:
- Double-booking must be prevented for all time slots year-round including DST
  boundaries.
- If a scheduling conflict is detected, the user must be shown a conflict dialog
  before the booking can proceed.
- Regression tests must cover UTC offset transitions (±1 hour).
