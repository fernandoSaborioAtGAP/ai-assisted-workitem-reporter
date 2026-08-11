<!--
Call site: workitem_agent.witypes.resolve_prompt() via compose_extract_prompt()
Expected output: a field-rule block interpolated into extract_shell.md
Placeholders replaced before sending: (none)
version: 1.0.4
last_modified: 2026-08-11
-->

**repro_steps**
- A list of strings, each one action a person performs, in the order they perform it.
- **Derive every step solely from what the input states or directly implies. Do not invent a step to make the sequence look complete.**
- Start from a stated precondition ("Open the patient chart for an existing patient") rather than from the failure itself.
- Write one action per item, in the imperative: "Enter a valid username and password", "Press the Ok button". Do not number them — the field renders as a list.
- The final step should be the one at which the wrong behaviour becomes visible, so a reader knows when to start looking.
- Minimum 1 step. Each step must be at least 5 words.
- If the input describes the failure but never says how to get there, write the smallest honest sequence its narrative supports rather than padding with plausible-sounding setup.
- Steps only. The background belongs in `description`, what should have happened in `expected_behavior`, and the symptoms in `actual_behavior` — all three are rendered alongside these steps, so repeating them here just duplicates them on the form.
