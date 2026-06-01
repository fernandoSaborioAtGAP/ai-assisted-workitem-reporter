# [Bug] Login page does not redirect after session timeout on mobile browsers

When a user's session expires while using MosaiQ on a mobile browser (Safari
iOS, Chrome Android), the application displays a blank white screen instead of
redirecting to the login page. The user must manually navigate to the login URL
to resume work.

Steps to reproduce:
1. Log in on a mobile browser (Safari iOS 17 or Chrome Android 124).
2. Leave the application idle for 30 minutes (session timeout period).
3. Attempt any action (e.g., navigate to Patients).

Expected: automatic redirect to the login page with a "session expired" notice.

Actual: blank white screen; no redirect; no message.

Environment:
- MosaiQ version: 3.14.2
- Browsers affected: Safari iOS 17, Chrome Android 124
- Not reproduced on desktop Chrome 125

Acceptance Criteria:
- Session expiry must redirect to the login page on all supported browsers
  including mobile.
- A "Your session has expired. Please log in again." message must be displayed
  on the login page after redirect.
- Automated browser tests must cover the session-expiry redirect flow on at
  least one mobile viewport.
