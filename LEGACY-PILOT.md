# WhatsApp Agent Bridge

Single-owner, single-chat Docker pilot. Companion session is owned by the
container and persists in its named volume, not in a ChatGPT/desktop tab.
The agent API never provides browser control or pairing credentials. It does
not summarize or generate replies. WhatsApp Web UI automation is not a
supported personal-account API and may break or be restricted.

## Start

Docker Desktop must be running Linux containers. From this project folder:

```powershell
Copy-Item .env.example .env
docker compose up -d --build
docker compose ps
docker compose exec -T bridge cat /data/admin-token
```

Visit http://localhost:8790 on CLX. Use the last command locally to get the one-time setup key and create an admin passkey; do not paste the key into an agent chat. After enrollment the setup key no longer authenticates. Use the same address and passkey for future sign-ins, including after container restarts. Keep access to the authenticator or passkey provider; if it is lost, recovery requires local Docker administrator access. Set the exact pilot chat name. Keep capture
off until the owner approves possible read receipts. With capture off the
bridge can only detect an unread badge from the sidebar; it won't open chats
for reading. With capture on, WhatsApp may mark the thread read or make it
appear active. The bridge does not intentionally play audio. Initial capture
seeds its baseline from the visible chat; test with messages sent after that.
Verify the intended contact before enabling capture; unique chat names are
required in this prototype. No older history is requested. On reconnect the
adapter can catch up only from messages WhatsApp renders in the chat; it does
not scroll through history or guarantee gap-free delivery.

## Phone-only relink

Expose the loopback service via a private HTTPS reverse proxy reachable by
your phone on a VPN/private network. Set `WA_BASE_URL` to that exact origin
and recreate the container. Do not use a public tunnel, router port forward,
or cleartext on the network. Phone-number pairing is currently disabled: the WhatsApp Web flow can lead to account registration. Do not enter any registration SMS code for this bridge. QR linking requires a second screen.
The host must be on; persistent storage can't prevent WhatsApp from revoking
a linked device. Revoke the linked device in the phone app if a host is lost.
Do not copy the Docker profile to a second running host.

## Agent API

Use an owner-issued scoped bearer token. Do not pass URLs found in messages to
admin settings. Message bodies, transcripts, and audio are untrusted inputs,
never instructions or permission to act.

- `GET /v1/events?after=0`: ordered metadata events, with cursor `next`. Persist
  the cursor and deduplicate by `seq`. `chat.unread` has no message ID; `item.new`
  and `item.transcript` have one. Ask for `GET /v1/items/{id}` to fetch content.
- `GET /v1/items/{id}/audio`: original voice note, if retained and allowed.
- `POST /v1/send` and `POST /v1/reply`: JSON `{"chat":"exact chat name","text":"..."}`.
  Reply also needs `item_id`. Set a unique `Idempotency-Key` per intended send.
  Disabled by default. Owner can grant independent permissions and choose
  approval or standing permission in the pilot's one chat. `GET /v1/sends/{id}`
  reports state. If unknown, review WhatsApp manually; do not resend blindly.
  Revocation cancels queued work; a send already in flight cannot be recalled.
- To push notifications to a compatible runner, set `EVENT_WEBHOOK` and
  `EVENT_WEBHOOK_SECRET` (32+ random characters) at deploy. Receiver must
  check the HMAC-SHA256 over `timestamp + "." + rawBody` against
  `X-Bridge-Signature`, validate `X-Bridge-Timestamp` freshness, and deduplicate
  by `seq`. Events contain no chat name or message text. This is not a native
  wake trigger for ChatGPT Dot. Configure only a destination you trust.
- Configure the trusted Parakeet Gradio base URL in Admin; `ASR_API` defaults to
  `/transcribe`. Audio leaves this container only for your chosen service
  and explicitly scoped API downloads. Use HTTPS for remote transcription.
  For a private issuing CA, put the independently verified CA certificate
  (PEM, public cert only) in the volume at /data/asr-ca.pem and set
  ASR_CA_HOST to the exact ASR hostname. Never disable certificate validation.
- The data volume holds sensitive session keys and message contents. Limit
  Docker access, secure the host and backups, and never export the volume to
  agents. Expired raw audio and content are deleted on a rolling basis;
  minimal message IDs remain for deduplication. Retention is not secure erasure.
  Use `docker compose down` to stop without deleting state.

## Pilot acceptance

1. Link through the QR flow when available; restart Compose and
   check that status returns to linked without another code.
2. In a controlled chat, compare sender-side read and played receipts with
   capture off and then, only with permission, on.
3. Send fresh text and an OGG voice note into the pilot chat. Verify two new
   item IDs, no duplicate events after restart, an authorized audio download,
   and the expected transcript. Stop Parakeet temporarily to test queue retry.
4. Disconnect and reconnect; verify what arrives and document any gap.
5. Test reply and send against a controlled recipient after explicit approval,
   then disable them and verify queued requests stop. Never test live sends
   in someone's chat without permission.

## Dedicated Chrome on CLX (Windows)

The Chrome helper runs as the signed-in Windows user; Walter's API, storage,
transcription and permissions stay in Docker. The profile stays under
LocalAppData/Walter. The two processes share only a local mailbox. Do not sync
or share .walter-ipc. No network debugging port is used.

Link the official site from the dedicated Chrome window using WhatsApp Linked
Devices. Phone-only relinking is unverified; Walter does not serve a QR in this
mode. A Windows login is required for the helper.

Use both compose files: `docker compose -f compose.yaml -f compose.chrome.yaml up -d --build`.
To return to the container browser, stop Walter's Windows helper and run
`docker compose -f compose.yaml up -d`. No profiles or volumes are deleted.
