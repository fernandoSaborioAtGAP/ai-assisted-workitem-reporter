# [Feature] Add colour-blind-friendly theme option to the UI

The current MosaiQ colour scheme uses red and green to distinguish status
indicators (e.g., "Active" vs "Inactive" patient status, dose warning levels).
This is inaccessible for users with red-green colour blindness, which affects
approximately 8% of male users.

Requested by the Accessibility Working Group following an internal audit
(2026-04-15).

Proposed solution: add a "Colour-blind friendly" toggle in User Preferences
that swaps the red/green palette for a blue/orange palette across all status
indicators and charts.

Acceptance Criteria:
- A "Colour-blind friendly" toggle must be available in User Preferences.
- When enabled, all red/green status indicators must use an alternative palette
  that passes WCAG 2.1 AA contrast requirements.
- The preference must persist across sessions.
- A visual regression test must verify the palette swap for at least three
  key indicator types (patient status, dose warning, appointment status).
