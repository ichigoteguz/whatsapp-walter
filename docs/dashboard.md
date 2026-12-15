# Walter dashboard

Walter is an on-demand service. Use **Overview** to see connection state, the latest transcription, and pending approvals without opening a chat. “Idle” means Walter is waiting for a request, not that it is disconnected. A failed refresh leaves the last successful timestamp visible.

- **Outbox:** Filter by status or source. Open a row to review the exact recipient, quote target, and message, then approve or cancel where allowed. Approval queues the message; look for **Sent confirmed**. For **Delivery uncertain**, check WhatsApp before trying again. Never replay simply because approval succeeded.
- **Connections:** Use the WhatsApp tab to link the device and the ChatGPT tab to manage its existing scopes. Dedicated Chrome linking still takes place in its original browser. Other connectors can use scoped agent keys where supported.
- **Agent keys:** Open the key creation form, select permissions and chats, then copy the one-time key; do not paste it into chats or documentation. Revoke old keys here.
- **Settings:** Manage the transcription endpoint, time zone, retention, and global send/reply behavior.

The dashboard does not add a new approval route or require dashboard access to use an existing connector. Open WebUI policy controls and private per-chat guides need corresponding backend support; this public branch does not expose controls for functionality its backend does not provide.

Use the navigation links directly (for example, `#outbox` or `#connections/whatsapp`). Authenticated requests remain protected by the existing passkey session. The 25-row default response from `GET /admin/sends` is unchanged; the dashboard uses paginated results with `dashboard=1`.

The browser test (`python test_dashboard.py`, run from the project root with Playwright Chromium installed) uses synthetic drafts; it does not link a device, transcribe a note, or send a message.

The sign-in page uses the original Walter mascot artwork and a serving-tray motif. On phones the passkey button appears above the decorative art; the dashboard and its authentication behavior are unchanged.
