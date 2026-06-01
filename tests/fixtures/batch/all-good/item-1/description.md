# [Bug] Appointment scheduling fails to send confirmation email

When a new appointment is booked for a patient, the system saves the
appointment correctly but does not send the confirmation email to the patient
or the assigned clinician. This has been occurring since the 2026-05-20
deployment.

Steps to reproduce:
1. Log in as a Scheduler.
2. Book a new appointment for any patient.
3. Confirm the appointment is saved in the schedule.
4. Check the patient's email — no confirmation received.

Expected: a confirmation email is sent to the patient and the clinician
immediately after a successful booking.

Actual: no email is sent. No error is displayed in the UI. SMTP logs show the
message was never enqueued.

Environment:
- MosaiQ version: 3.14.2
- Email provider: SendGrid
- Role: Scheduler

Acceptance Criteria:
- A confirmation email must be sent to the patient and clinician within
  60 seconds of a successful booking.
- If the email service is unavailable, the booking must still succeed and the
  failure must be logged for retry.
- An integration test must verify email dispatch for new appointments.
