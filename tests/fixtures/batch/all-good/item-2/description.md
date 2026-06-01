# [Bug] Monthly treatment report shows incorrect totals for multi-site patients

The Monthly Treatment Summary report displays incorrect cumulative dose totals
for patients who receive treatment at more than one facility. Doses from
secondary sites are either omitted entirely or double-counted depending on the
report date range selected.

Steps to reproduce:
1. Log in as a Reporting Analyst.
2. Navigate to Reports > Monthly Treatment Summary.
3. Select a date range that spans at least two calendar months.
4. Filter by a patient known to receive treatment at multiple sites.
5. Compare the "Total Dose (Gy)" column against manually calculated values from
   individual site records.

Expected: totals match the sum of all doses across all sites for the selected
period.

Actual: totals are incorrect — secondary site doses appear to be excluded when
the range spans a month boundary.

Environment:
- MosaiQ version: 3.14.2
- Role: Reporting Analyst

Acceptance Criteria:
- Cumulative dose totals must accurately reflect all sites for the selected
  date range.
- The report must display a per-site breakdown alongside the aggregate total.
- A regression test must cover multi-site patients with cross-month date ranges.
