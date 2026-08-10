# Date picker shows yesterday's date after saving an appointment

## What happens

When a scheduler saves a new appointment, the date box on the appointment
detail panel redraws showing the day *before* the one that was just saved. The
saved record itself is correct — reopening the appointment from the list shows
the right date. Only the panel that stays on screen is wrong.

It has been reported by two schedulers at the Aarhus site since the 2026.1.3
upgrade. Neither had seen it on 2025.4.

## How to see it

1. Open the scheduling workspace and pick any existing patient.
2. Create a new appointment for tomorrow's date.
3. Press Save and leave the appointment panel open.
4. Look at the date box on the panel that is still on screen.

## Expected vs actual

- Expected: the date box keeps showing the date that was saved.
- Actual: the date box shows the previous day.

## Environment

- Build 2026.1.3
- Windows 11, Chrome 141
- Aarhus site, scheduler role

## Notes

The list view and the printed confirmation are both correct, so this looks like
a display refresh problem on the panel rather than bad data being stored.
