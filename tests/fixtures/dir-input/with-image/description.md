# [Bug] Dose summary chart renders blank in Firefox

The dose summary chart on the patient dashboard renders correctly in Chrome
but is completely blank in Firefox 126.

Steps: open any patient with treatment history; navigate to Dashboard tab.

Expected: bar chart showing dose history.
Actual: empty white rectangle where the chart should be. No console errors.

Acceptance Criteria:
- Chart must render correctly in Chrome 125+ and Firefox 126+.
- A cross-browser automated test must be added.