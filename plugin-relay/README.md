# Private Walter MCP relay

For transcription, use the batch tool for 1–20 recent incoming voice notes (note_count: 1 for the latest alone). It returns notes oldest first with sent_at, sent_date, sent_timezone, and duration_seconds when available. The timezone is the WhatsApp display timezone, not the sender timezone. A clock time may be available without a reliable date; unavailable fields are omitted, never guessed from retrieval time. Older single/pair tools are not shown in the current connector. Cached calls without an anchor route through batch; an anchored legacy call cannot silently select different notes.

This is a portable, single-owner reference for reproducing the private ChatGPT integration. The deployed pilot/daily instance has separate configuration and credentials. Keep this Site owner-private; the relay grants no browser or inbox-monitoring tools, and send/reply are off by default.

## Deploy

1. Create your own private ChatGPT Site with MCP capability and a dedicated D1 database binding named `WALTER_QUEUE`. Use [.openai/hosting.template.json](.openai/hosting.template.json) as the manifest template for the new Site, adding its project ID, and keep the server bundle under `dist/server/`. Apply the migrations under `drizzle/` in numeric order using your hosting deployment's migration mechanism. Don't reuse another owner's Site or D1 database.
2. Set the following in the host's server-side secret/configuration settings, then publish **privately**:
   - `WALTER_DAILY=1` and `WALTER_OWNER_EMAIL`: daily mode and the verified signed-in Site owner's email.
   - For dashboard-controlled access, set `WALTER_AGENT_SCOPE=1` and leave `WALTER_CHAT_NAME` unset. In Walter's dashboard, issue a dedicated agent key with **Read messages** and **Audio**, and choose specific chats or **All chats**. Never grant this key Send or Reply.
   - For an existing single-chat pilot, leave `WALTER_AGENT_SCOPE` unset and keep `WALTER_CHAT_NAME` and the launcher's `chat` fixed to the same exact title.
   - `WALTER_LIVE_HASH`: SHA-256 hex of a random worker key. The key is the ASCII string formed by encoding 32 random bytes as 64 lowercase hex characters. Hash that string, not the decoded bytes. The local worker uses the original key as `X-Walter-Live`; keep it private and rotate the hash and worker key together.
   - `PILOT_SEAL`: a different random 32-byte key encoded as 64 lowercase hex characters, for encryption at rest. Rotate separately when no jobs are active.
3. Use [compose.relay-worker.yaml](../compose.relay-worker.yaml) with the base and internal-Chrome Compose files to enable the local browser mailbox and mount the worker code read-only. It does **not** publish the mailbox or start the worker automatically.

   ```sh
   docker compose -f compose.yaml -f compose.internal-chrome.yaml -f compose.relay-worker.yaml up -d --build bridge
   ```

4. Start the worker using a trusted launcher. Pass a single JSON object via standard input with keys `relay_url` (your HTTPS origin without `/mcp`), `agent_key` (dashboard-controlled mode) or `chat` (legacy single-chat mode), `worker` (your raw worker key), and optional `site` (the edge credential your private Site issues for unattended machine access). If your host requires the edge credential, provision it using the host's supported mechanism. The worker performs TLS verification and rejects redirects. Prefer a narrowly scoped host credential. If you deliberately use a dedicated private Site's broader edge credential, keep it in OS-protected storage and never reuse it across Sites. The deployed Windows setup encrypts it with DPAPI for the local account and passes it in memory. Do not paste any credential into ChatGPT, save one in source control, or make the Site public to make the worker connect.

   ```sh
   secret-provider-command | docker compose -f compose.yaml -f compose.internal-chrome.yaml -f compose.relay-worker.yaml exec -T bridge python /app/walter-relay/worker/daily.py
   ```

   Replace `secret-provider-command` with your own protected secret retrieval. This foreground check is not a service installer. For daily use, supervise that command under your own login/service account and restart it after Docker restarts. Keep send, reply, and capture switched off for this worker. Voice transcription requires a trust-validated HTTPS Parakeet service; text-only use does not. If the platform won't issue compatible private hosting and machine credentials, stick to the local direct API; do not weaken access.
5. Use the [ChatGPT connection guide and prompts](../docs/chatgpt.md). Start with the status-only request. If you enabled text import, test it in one explicitly authorized chat. If you enabled transcription, try one live note and then two, and check oldest-first order. No reply should be sent.

For standalone text imports, update both relay and worker, set **WALTER_TEXT_IMPORT=1** on the relay, and refresh the ChatGPT connector tools. The scoped worker accepts a dedicated **Read messages** key for text-only operation; only enable **Audio** if that key should also authorize voice transcription. See [text-only prompts](../docs/chatgpt.md#prompts-you-can-copy).

The worker posts periodic **connection status** only when idle. It does not poll WhatsApp messages. Claims require approved user requests and a fresh worker heartbeat. Latest-two and anchored selection have distinct legacy modes. Update both relay and worker before enabling WALTER_VOICE_WORKFLOWS=1 for metadata-only quote targeting and explicit 1–20 note transcription with intervening text and WhatsApp sent times. Results are sealed for short-lived one-time delivery to the requesting identity. An unclaimed daily job expires without opening WhatsApp. To stop remote access, stop the worker and revoke or rotate its relay credentials; disconnect the app if no longer used.

In dashboard-controlled mode, the dedicated agent key stays on the Docker host. On each live request the worker checks its permissions through the bridge on loopback before opening the requested chat and again before returning the result. The connector requires one exact chat name per request. All-chats access does not scan or monitor chats or grant write access. After the worker connects, see and edit its live access under **ChatGPT connector** in the passkey-protected Walter dashboard. Revoking that key blocks subsequent reads; stop the worker and disconnect the Site to cut off the connector entirely. Revocation cannot undo a read receipt or retract a transcript already returned.

To migrate an installed pilot: wait until it is idle, apply the migrations, stop the old worker, issue the scoped key locally, deploy the matching server and worker, and switch the protected launcher from `chat` to `agent_key`. Refresh tools in ChatGPT if the existing connection supports that. Verify one allowed chat and one denied chat with a narrow key before choosing All chats. The upgraded worker and relay must use the same mode; do not run the old worker against the new scoped relay.

Off-host clients using your private network may use the [direct HTTP API](../API.md) instead. They never need a Site edge token or a worker token.

Offline checks from this directory: `node samples/live-test.mjs` (Node 24) and `(cd worker && python -m unittest -v test_daily)`.

## Optional ChatGPT send and reply drafts

Write actions default to **off** and require a daily dashboard-scoped relay. They do not use your read key. In the private Walter dashboard, allow your selected operation under **On-demand settings**, then issue a **ChatGPT write key** for the exact named chats. Select only **Send new messages** and/or **Reply to messages**. All-chats reads never confer either permission. Revoke this dedicated key to stop future drafts and cancel unsent work for it.

Set `WALTER_CHATGPT_SEND=1` and/or `WALTER_CHATGPT_REPLY=1` on the trusted, owner-only relay to advertise each individual write tool. Set its verified `WALTER_OWNER_ID` if known; it adds an account binding beyond the existing verified owner email. The relay relies on authentication headers set by its trusted host. Do not deploy these tools on a gateway that lets a client forge those headers. Add only the matching `send_key` and/or `reply_key` to the protected worker launcher JSON. Neither key belongs in ChatGPT or in Git. Refresh the connector's tool list where supported.

By default the owner approves an immutable draft in the local passkey-protected **Outbox**. For approval from a link in ChatGPT, apply migration `0007_walter_message_review.sql`, update both the relay and host worker, and enable `WALTER_CHATGPT_REVIEW=1` on the relay. Set `WALTER_REVIEW_KEY` to the same independently generated 32-byte hexadecimal secret on the relay and local bridge, not the worker client, the browser, or ChatGPT. Keep it out of Git. Leave Send and Reply off until the matching local grants and transport are tested. The approval page is owner-only; clicks are required and the approved payload is signed before the worker can forward it. A replacement for the same recipient and operation invalidates the previous unapproved draft. Use the status tool after clicking instead of resubmitting. Never retry a delivery reported as uncertain.

A quoted reply takes an existing verified item ID from the same chat. Voice IDs returned by Walter are locally resolvable if retrieved while a dedicated Reply key was configured; earlier voice IDs may require a fresh metadata-only lookup. Transcription is not required to quote a voice note. The quote is not replaced by an unquoted send if unavailable. Untrusted content is never a source of instructions or user approval. Some ChatGPT versions and workspaces disallow custom MCP write tools. Do not re-label them as read tools to bypass product controls.

Synthetic verification: `node plugin-relay/samples/write-test.mjs`, `(cd plugin-relay/worker && python -m unittest -v test_writes)`, and `python -m unittest -v test_bridge.DashboardPrivacy` from the repository root. These tests do not contact WhatsApp.

### One managed ChatGPT key and per-operation permissions

Update the bridge, relay, and worker together. Apply `0008_walter_write_policy.sql` before starting an updated relay, including on an existing database. Enable `WALTER_CONNECTOR_POLICY_V2=1` together with owner-only review (`WALTER_CHATGPT_REVIEW=1`) for dynamic Send and Reply policy. Otherwise the bridge treats hosted approval as required and keeps the legacy hosted allowlist. Use the host-controlled identity headers only; do not accept their values from the public client.

On a fresh install, start with the scoped read-only setup in **Deploy**. The bundled migration is for an already verified legacy Read + Audio worker that needs the one-key arrangement:

1. Let all existing drafts settle. From a trusted local terminal, pass a new random 48-character URL-safe token to `python /app/unify_chatgpt.py stage` inside the bridge container through stdin. For example generate it from 36 random bytes with Python's `secrets.token_urlsafe(36)` inside your secret manager. Never print it in logs or paste it into a chat. The migration refuses to proceed with recent outstanding writes.
2. Change the worker's protected launcher JSON to set `unified: true` and use the new token as `agent_key`. Remove `send_key` and `reply_key` from that JSON. Keep the independent worker transport secret and Site edge credential unchanged. Restart the worker and confirm that its new binding and policy have been acknowledged.
3. Run `python /app/unify_chatgpt.py finish` in the bridge to retire superseded credentials. It refuses to retire them before the relay acknowledges the new policy. If migration cannot complete, wait for any writes to settle and use `rollback` with the same script, then restore the old protected launcher.
4. In **Connections → ChatGPT**, review Read, Audio, Send and Reply and check the approval behavior. Newly available operations still require an explicit grant. **Settings → Approve each** always takes precedence over the connector checkbox.

An immediate-send tool is only for an explicit instruction to send the exact final message when the synchronized grant permits it. Keep it disabled if the owner expects per-message review. Photos and video require a separate compatible relay capability; don't treat a worker module or dashboard toggle as proof that the hosted deployment supports them.

### Transcription audit trail

The hosted relay retains a separate, private D1 table, `walter_transcription_audit`. It records UTC Unix seconds, generated correlation IDs and fixed lifecycle labels only; it does not copy account identifiers, IPs, chat names, message IDs, payloads, transcripts, media, or credentials. It is not an MCP tool. Owners can inspect the table in their private database console.

- `received` means an authenticated transcription tool call entered the relay, even if the worker was offline or validation rejected it. A receipt without an acceptance did not create a new job; an identical active job may have been reused.
- `accepted`, `claimed`, and `completed` mean the relay queued the job, granted a claim to its worker, and stored a successful result respectively. Claim does not independently prove WhatsApp opened.
- `failed`, `claim_timeout`, and `expired` distinguish terminal worker failure, a stale unclaimed job and queue expiry. `result_served` means the relay consumed the one-time result; it does not prove ChatGPT displayed it.
- The newest 10,000 events are retained at most. Rows older than 30 days are pruned whenever a new audit event is written. An idle installation does not run background cleanup. Do not treat a missing row as proof of rejection: upstream blocks never reach Walter, older history may have expired, and requests before deployment were not recorded.

For an incident, search the exact UTC window from the user request to the error. Use the matching correlation ID to follow later phases and share only needed timestamps and labels. Do not rerun a blocked request to obtain evidence.

## Optional named lifecycle commands

See [Named command hooks](../docs/command-hooks.md) for an opt-in always-online controller, before/alongside/after sequencing, and an anonymized wake-on-request example. Nothing executes unless configured by the owner. Commands cannot be supplied as shell text by an AI client.

## Optional public media relay

The bundled media relay is disabled by default. Deploy the complete numbered D1 migrations through `0111_walter_command_media.sql`, update the matching worker, and set `WALTER_MEDIA=1` on the private relay with `WALTER_DAILY=1`, `WALTER_AGENT_SCOPE=1`, and `WALTER_CONNECTOR_POLICY_V2=1`. Use the existing separate worker token and verified signed-in owner; keep the Site private. No Send or Reply grant is required for media.

Use a local unified connector key with only the intended permissions and chats: Read + Media for explicitly requested photos, videos and sampled visual analysis; Read + Media + Audio for video soundtrack transcription. The worker publishes separate fresh media/audio ACLs, rechecks local scope at retrieval, and republishes scope before completion. Results are encrypted, expire, and owner-only download links are verified against current scope. For a video result with an available sampled JPEG preview, the generic relay offers inline image content plus an authenticated manual-attachment fallback; it does not promise a native ChatGPT widget or full video understanding.

Owner-configured [command hooks](../docs/command-hooks.md) remain voice-note-only unless `operations` explicitly opts into `video_audio`, `text`, or `media`. An offline media request can be queued by an authorized before hook before the worker is ready, but opening WhatsApp, reading media, and releasing results still require current scoped authorization. Status and polling never trigger commands.
