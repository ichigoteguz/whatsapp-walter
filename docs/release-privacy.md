# Release privacy

The public repo contains reusable source, synthetic fixtures, and branding only. A public code change does not publish any running Walter instance, ChatGPT connector, WhatsApp data, or user credentials.

- Keep local data, credentials, deployment overrides, and browser profiles out of the public checkout and never merge deployment history into it.
- Use documentation-only addresses (`192.0.2.0/24`, `198.51.100.0/24`, or `203.0.113.0/24`), loopback, or example domains. Never publish screenshots of a live dashboard, WhatsApp chats, or a pairing page. Screenshot refreshes use a disposable browser serving the real UI with fictional API fixtures, no connection to WhatsApp, and no credentials, QR codes, browser chrome, or text metadata. Check what the pixels show before staging each named documentation PNG.
- Review `git diff --cached` and run `python scripts/check-release-privacy.py` before pushing. Only stage specifically reviewed source files.
- Revoke or rotate an accidentally exposed secret immediately. Removing it from the newest commit is not enough. Resolve affected Git history as well.

For public bug reports, reproduce with test data. Remove tokens, contact names, phone numbers, private URLs, IP addresses, and transcripts from attachments and logs before posting.
