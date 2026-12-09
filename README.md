# WhatsApp Walter

*Another 20-minute voice note has hit the inbox.*

Walter connects your AI to your own linked WhatsApp Web session. It fetches messages and transcribes voice notes **on demand**, without watching your inbox. The ChatGPT connector is read-only by default, with optional, approval-only sending and quoted replies.

## What you can do

- **Import text without media.** Ask the ChatGPT connector for the latest 1–50 text messages in an authorized chat, in WhatsApp order, with sent times when available.
- **Transcribe only when asked.** Request the latest 1–20 incoming voice notes, optionally with the text between them. Walter uses Parakeet and returns the notes oldest first. “Latest” can include notes you’ve already seen.
- **Draft, send, or quote a message.** Edit a draft in ChatGPT. With write access enabled, approve the final text before Walter sends it. A quoted reply to a voice note does not require downloading or transcribing it.
- **Use another AI client.** The private HTTP API supports recent messages and scoped access to attachments, transcription, sending, and replying. Its limits and item IDs differ from the ChatGPT connector’s.

Opening a chat can mark it as read. Drafting in ChatGPT alone does not open WhatsApp or send anything.

![Walter, with his voice note on a tray](walter-icon.png)

## Install the local bridge

Requirements: Docker with Compose v2, an existing WhatsApp account and phone, and an HTTPS Parakeet/Gradio service if you want transcription. Keep the dashboard and API on loopback or on an authenticated private HTTPS/VPN path.

1. Clone this repository into a folder on the Docker host, then copy `.env.example` to `.env`. The default dashboard origin is `http://localhost:8790`. If you change the port or private HTTPS hostname, set `WA_BASE_URL` to match **before** creating your passkey. Don't expose the Docker port directly to the internet.
2. Start the recommended windowless Chrome setup. On Windows, run `./scripts/start-walter.ps1` from PowerShell 7 to pass through the host timezone automatically. On Linux, set the [host timezone](#timezone) before running this command from the repository root:

   ```sh
   docker compose -f compose.yaml -f compose.internal-chrome.yaml up -d --build bridge
   ```

   It runs Chrome inside a virtual display. The browser does not need a desktop window. The base Compose file alone uses the default Playwright browser; don't combine the internal and external Chrome overrides.
3. On the host, open `http://localhost:8790/`. Retrieve the one-time setup key **locally**:

   ```sh
   docker compose -f compose.yaml -f compose.internal-chrome.yaml exec -T bridge cat /data/admin-token
   ```

   Use it only to create the dashboard passkey. Do not paste it into an AI chat. Use the same dashboard origin for future sign-ins.
4. Open the full WhatsApp login page from Walter. On your phone, go to **Linked devices → Link a device** and scan the QR. Keep that tab private. When linked, a normal container restart should preserve the browser data volume. Never use `docker compose down -v` for a routine restart. Phone-number/SMS pairing is not supported by this build.
5. In the dashboard, set your HTTPS transcription URL. The default Gradio API name is `/transcribe`; set `ASR_API` if yours differs. The service must be reachable from inside Docker, where `localhost` refers to the container. Use certificate verification; for a private CA, set `ASR_CA_HOST` to the exact hostname and install the trusted CA as `/data/asr-ca.pem` in the private volume.

### Connect an AI

- **ChatGPT:** [Private connector setup and copy-ready prompts](docs/chatgpt.md). Each install connects to its own private relay. You don't paste a Walter admin key or agent key into ChatGPT.
- **Other AI clients:** [Agent instructions](docs/agent-usage.md), [HTTP API reference](API.md), and [read-only OpenAPI description](docs/walter-openapi.json). The direct HTTP API works for clients that can reach the bridge over a private route. It uses a separate, revocable agent token.

### Send and reply from ChatGPT (optional)

Configure the [private relay and worker](plugin-relay/README.md#optional-chatgpt-send-and-reply-drafts) before enabling writes. In the Walter dashboard, enable the desired operation under **On-demand settings** and issue a dedicated **ChatGPT write key**. **Send** starts a new message; **Reply** quotes a verified message in the same chat. They’re separate grants for explicitly named chats. **All chats** is a read scope, not permission to write. Keep the keys on your host, not in ChatGPT or Git.

1. Ask for a draft in a plain-text code block and edit it in ChatGPT. Ask for transcription separately if you need the voice note’s contents.
2. Ask Walter to prepare the final text for approval. For a quoted reply, it can look up the voice note’s message reference without fetching the audio.
3. If private review links are enabled, review the recipient and exact text on the read-only review page, then approve. Otherwise, use Walter’s local **Outbox**. If the spacing or wording is wrong, return to ChatGPT and request a replacement before approving. Walter does not reformat approved text.
4. Check the existing request’s status. Approval is not proof the message was sent. If Walter reports an unknown outcome, check WhatsApp before retrying. Walter never automatically resends an uncertain message.

### Timezone

The Docker browser uses the host's IANA timezone from `WA_HOST_TIMEZONE`
(or `TZ` if supplied). Docker Desktop runs in a VM, so start Walter with
`./scripts/start-walter.ps1` from PowerShell 7 on Windows to detect the Windows
timezone automatically. On Linux, pass the host's timezone when starting
Compose (for example, `export TZ="$(timedatectl show -p Timezone --value)"` on
systemd hosts). An unconfigured UTC container falls back to UTC.

In **On-demand settings → Message timezone override**, leave the field blank
to use the host, or choose a timezone such as `America/New_York`. Saving
reopens Walter's browser with the same linked profile and applies the zone to
future requests. Displayed message timestamps include the selected zone;
Walter leaves missing timestamps absent. The legacy external Chrome helper
uses its Windows timezone and does not have an override.

### Upgrade and troubleshoot

Use the same Compose files, project name, volumes, and dashboard origin as your existing install. First update files, then rerun the build/start command above. Do not copy a logged-in browser profile across browser runtimes. The external Windows Chrome helper is an optional legacy path, not required for a new installation.

The worker processes requests only when called. No inbox polling or always-on watchdog is required. The host and Docker must be reachable when a request arrives; Walter cannot wake a sleeping or powered-off host.

If startup fails, check `docker compose ... ps`, then open the dashboard. If asked to relink, use the normal WhatsApp linked-device QR flow. If a note is absent or a download is unavailable, report that rather than selecting unrelated media or playing the note to force retrieval. Check reachability and TLS from the container if transcription fails.

The Docker build runs the automated bridge and browser-fixture tests. The private installation has completed live voice-note transcription and an approved self-send through regular ChatGPT. WhatsApp Web changes can still interrupt a download or prevent a quoted reply from being confirmed; the dashboard and request status are the places to check. The portable reference is not a turnkey hosted service and does not include that installation's credentials, database, browser profile, private endpoints, or transcripts.

[Character sheet](docs/art/Walter-mascot-character-sheet.png)

## Contributing safely

Use synthetic fixtures and review the [release privacy checklist](docs/release-privacy.md) before pushing changes.
