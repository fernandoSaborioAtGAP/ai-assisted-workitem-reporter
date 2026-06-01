# [Feature] Generate printable treatment summary PDF per patient visit

Clinicians need a one-click way to generate a clean, printable PDF summarising
the patient's treatment data for a given visit: diagnosis, prescribed dose,
medications administered, and attending physician signature block.

Currently this requires manually exporting data from three separate screens and
formatting it in Word, which takes 10–15 minutes per patient and is error-prone.

User story: As a clinician, I want to generate a visit summary PDF in one click
so that I can hand it to the patient or include it in a referral package without
manual formatting.

Acceptance Criteria:
- A "Print Visit Summary" button must be available on the Visit Detail screen.
- The generated PDF must include: patient name, MRN, visit date, diagnosis,
  prescribed dose, medications administered, and a signature block with the
  attending physician's name.
- PDF generation must complete within 5 seconds for visits with up to 20
  medication line items.
- The PDF layout must be reviewed and approved by at least one clinician before
  release.
- An automated test must verify that the PDF contains the required fields for a
  sample visit.
