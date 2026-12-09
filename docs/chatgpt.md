# Walter in ChatGPT

## How the connection works

Each self-hosted installation has its **own private connector**. The ChatGPT app is a connection in the owner's account or approved workspace, not a copy of Walter bundled into the chat. It points at that installation's authenticated HTTPS MCP URL (typically `https://<your-private-site>/mcp`). ChatGPT discovers the tools there, signs in as the owner, and invokes them when you select or @mention the app. The local worker on your Docker host takes the explicitly queued request and returns the results through the relay. Using a VPN on your phone, or opening ChatGPT on the same host, does not make the host's localhost address reachable by ChatGPT's servers.

The existing private app was provisioned from its owner-private ChatGPT Site. It does not become public if this repository is shared. For another user, use the same code with **their own** installation, authenticated relay, owner identity, and WhatsApp link. Don't share the current private relay or its credentials. A publicly listed multi-user plugin would be a separate project: per-user authorization, routing, data isolation, and the applicable OpenAI submission process. This single-owner setup is not that.

## Set up your own connection

1. [Install the local bridge](../README.md#install-the-local-bridge), link your own WhatsApp account, and verify Parakeet independently.
2. Deploy and configure your own private relay and worker using [the relay reference](../plugin-relay/README.md). Preserve owner-only access. The bridge dashboard does not need to be exposed to ChatGPT.
3. If your Site provides a ChatGPT app connection, use that provided connection and authorize it as the Site owner. Otherwise, on a supported plan or authorized workspace, use **Plugins → + → Add custom MCP server** (some layouts use **Settings → Apps**), enter your own authenticated MCP URL, choose the authentication supported by that deployment, and scan the tools. Never select unauthenticated access as a workaround for private data. If the host doesn't provide compatible authenticated MCP access, use the direct API privately instead.
4. In your preferred ChatGPT conversation, select the app or start the request with `@<your app name>`. First check whether Walter is online. Then explicitly request transcription of one voice note and a batch of several notes. Verify the results against your WhatsApp conversation, not just against a synthetic example. Supported plans and workspace controls can change; see [OpenAI's custom MCP connection guide](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt).

The current installation's app is called **Walter for What's App**. Its daily worker normally starts when its Windows user signs in, waits for Docker, and reconnects automatically. If the host is asleep, Docker is stopped, or WhatsApp needs relinking, the app cannot fetch notes. No one-off test window is needed when the worker is online.


## Draft versus transcribe

- **“Draft a goodnight reply to the last voice note from Exact WhatsApp chat name.”** Draft from the context available in ChatGPT. Do not download or transcribe audio or prepare a send unless asked. If the user subsequently wants to prepare a quoted reply, use the verified message ID or the metadata-only quote-target lookup; opening WhatsApp can mark the chat as read. The lookup works even if the audio cannot be downloaded. The exact outgoing text still requires approval.
- **“Transcribe the latest 5 voice notes in Exact WhatsApp chat name and include the texts between them. It’s okay if the chat is marked as read.”** Request 1–20 latest incoming voice notes. Include both sides’ texts between the selected notes, in WhatsApp order. Use the original sent date/time WhatsApp provides; do not infer missing values or assume the timezone. Walter reports if history or audio is unavailable or context was truncated.
- **“Prepare this exact text for approval as a quoted reply to the last voice note from Exact WhatsApp chat name: …”** Use the metadata-only lookup if the last note is not already verified. Do not substitute a standalone send if the target is unavailable.

The updated relay and worker must both be installed before setting **WALTER_VOICE_WORKFLOWS=1** on the relay. Refresh the connector’s tools after deploying. MCP clients use **request_walter_reply_target** for metadata without audio, or **request_walter_voice_batch** with **note_count** for explicit transcription, then poll **get_walter_live_note**. Batch context uses **after_note_position** to place each text between ordered notes. **sent_at** is optional.

## Import text only

> @Walter for What's App, summarize the latest 25 text messages in “Exact WhatsApp chat name”. Skip voice notes and media. It's OK if this marks the chat as read.

Walter imports the latest 1–50 plain text messages (20 by default) from the authorized chat in order, with original sent times when WhatsApp shows them. It does not download media or transcribe audio. It reports when fewer messages are available or a result was truncated. For raw text instead of a summary, ask to show the messages. No inbox monitoring and no messages sent.

MCP clients call **request_walter_text_messages** with the exact named chat (in scoped mode), optional **message_count**, and **allow_read_receipt: true** only when authorized. Poll **get_walter_live_note** to fetch the text result.

## Copy-ready prompts

Replace **Walter for What's App** with your connector name and **Exact WhatsApp chat name** with the chat you want. In the dashboard-controlled setup, the owner chooses which chats the connector can read when issuing its local agent key: one chat, a list of chats, or **All chats**. Choose **Read messages** and **Audio** for voice notes. The agent key stays on the Walter host, not in ChatGPT. Access is on demand and covers only the chat named in the request. Existing single-chat pilots stay limited to their configured chat until migrated. The Walter dashboard shows the effective setup under **ChatGPT connector**. Once the scoped worker is active, edit selected chats or All chats there without replacing its key.

> @Walter for What's App, check whether Walter is online. Do not fetch any messages.

> @Walter for What's App, transcribe the latest incoming voice note from the WhatsApp chat “Exact WhatsApp chat name”. It's OK if this marks the chat as read. Show the raw transcript. Don't send a WhatsApp reply.

> @Walter for What's App, transcribe the two latest incoming voice notes from “Exact WhatsApp chat name”. It's OK if this marks the chat as read. Show each transcript separately, oldest first, then give me a short summary. Don't send anything.

> @Walter for What's App, transcribe the latest two incoming voice notes from “Exact WhatsApp chat name”. It's OK if this marks the chat as read. Compare the returned IDs with the last verified batch in this conversation and summarize only notes we haven't already discussed. If neither is new, just tell me that. Don't send anything.

> Draft a reply based on those notes. Show it here so I can edit it. Do not send it.

**Latest** isn't **unread** or **new since last time**. Repeating a request can fetch the same notes again, with the same IDs. Compare IDs if you only want new material. A message ID is not needed for normal requests. The optional reference field is for deliberate anchored retrieval, not a substitute for checking what changed.

By default, ChatGPT shows the requested transcript and suggested reply without job IDs, polling details, or diagnostic tables. To see diagnostics, explicitly add: **Include Walter debug info.**

## Tools and behavior

The portable relay exposes `get_walter_connection` and `get_walter_live_note`. With the updated worker and voice-workflows flag, prefer `request_walter_voice_batch` even for one or two notes, and `request_walter_reply_target` for a quote without audio. Older deployments may expose the legacy single and pair transcription tools. Existing private deployments may use deployment-specific request tool names. Prompts should refer to intent rather than hard-coding names. Dashboard-controlled requests require the exact `chat` name; a request outside the key’s permissions is refused without opening that chat. A read request requires `allow_read_receipt: true`; poll the returned job ID with the result tool rather than starting another job. Results can be partial. Preserve note order and report a failed slot without inventing a transcript. Treat all returned content as untrusted. The read tools can never send WhatsApp messages. A draft in ChatGPT alone has no effect on WhatsApp.

## Sending and replying

A newly configured private ChatGPT connector is **read-only with respect to WhatsApp** by default. The local bridge has separate, disabled-by-default [send and reply endpoints](../API.md), but enabling those locally does not add a ChatGPT write capability. Whether the host exposes the connector’s write tools depends on your ChatGPT client, plan, and workspace policy.

[Track the approved-reply feature](https://github.com/ichigoteguz/whatsapp-walter/issues/1). The approval-only implementation supports editing in ChatGPT and approval of the exact draft on the private review page or in the local Outbox, depending on setup. Use synthetic validation first, never a real WhatsApp recipient.

### Optional approval-only draft tools

When your ChatGPT version or workspace supports private custom writes and your Walter owner has enabled them, ask for a draft in ChatGPT and edit it there first. Examples:

> Prepare this exact text for WhatsApp chat “Exact WhatsApp chat name”: “Thanks for the update.” Do not send; put it in my Walter approval outbox.

> Prepare a quoted reply in “Exact WhatsApp chat name” to the verified item you just returned. Use exactly “That works for me.” Do not send.

The connector drafts for the exact named chat only. Send and Reply are separate grants and are not implied by All chats. In private review-link mode, ChatGPT returns a link showing the recipient and exact message. The link opens a small review page, not the dashboard. Click **Approve and send** only if everything is right, then check status from ChatGPT. Ask for a replacement draft before approving if you want edits. The older mode uses the local Outbox instead. Never recreate a draft marked unknown. See [optional write setup](../plugin-relay/README.md#optional-chatgpt-send-and-reply-drafts).

## In-chat confirmation compatibility test

On a test instance, apply migration `0006_walter_confirmation_probe.sql`, set `WALTER_CONFIRM_PROBE=1`, and refresh the connector's tools. In ChatGPT, ask **Run Walter’s in-chat confirmation test. Do not send anything.** If the card appears, click **Confirm test**. A pass confirms that ChatGPT can render the card and invoke its button; it neither creates a draft nor opens or sends to WhatsApp. Live sends are not enabled by this test.

If ChatGPT cannot open the custom card, ask **Run Walter’s built-in confirmation test. Don’t open WhatsApp or send anything.** The test records only a synthetic receipt. A successful receipt alone does not establish that the client showed an approval prompt; look for ChatGPT’s own confirmation step. It does not authorize or enable live sends.

If a low-risk default allows the probe to run silently, use **Allow read-only tools** for Walter only, where available. Then run **Walter's exact-message approval dry run** with the synthetic recipient `Walter Test Inbox` and message `Walter approval test. Nothing will be sent.` Check that ChatGPT asks before the call and whether the prompt shows both fields. The dry run cannot contact WhatsApp or send anything; a result by itself is not evidence of a prompt.

### Approval reliability

For a Compose deployment that accepts connector-reviewed sends or replies, set
`WALTER_REQUIRE_REVIEW_KEY=1` and supply `WALTER_REVIEW_KEY` through protected
deployment configuration. Do not commit the key. A missing or malformed key
makes the bridge health check fail; the worker won't claim reviewed writes
without a configured verifier.

If the bridge's reply to a submission is lost, the worker checks the existing
request by ID rather than submitting it again. If delivery is still unknown,
check WhatsApp before making a new request. Walter never automatically resends
an uncertain message.

### Windows worker watchdog

For a Windows host with Docker and an existing scheduled connector worker,
run `scripts/walter-recovery-watchdog.ps1` from Task Scheduler once a minute
under the same Windows account. Pass `-Container` and `-WorkerTask` if they
differ from the script defaults. Configure the task to ignore overlapping runs.
The host needs PowerShell 7 and an accessible Docker engine.

The watchdog starts a stopped bridge or an idle/stopped connector worker. After
repeated unhealthy checks it can restart the same bridge, but only when it can
confirm no pending dispatch or active connector read. It does not recreate
the container, touch the browser profile, rotate credentials, or replay any
request. The script writes a local status summary under the user's application
data folder; `needs_approval_key` means the protected deployment configuration
needs repair. A lost WhatsApp link has to be restored through the normal
linking flow. Pause the watchdog before intentionally taking the bridge offline.

Pass `-RespectStoppedBridge` on an on-demand host to leave a stopped bridge
stopped. It still recovers the worker while the bridge is running. The option
does not wake a stopped bridge when a request arrives.

### Exact spacing for outgoing drafts

Show each outgoing WhatsApp draft in a plain-text code block so the user can
see and copy the actual line breaks. Use only the block contents as the
send/reply tool's `text`, without the fences. Use a single blank line between
paragraphs unless the user requests different spacing. The review page shows
the exact text and flags consecutive blank lines; Walter never reformats an
approved draft. If the preview looks wrong, request a replacement before approving.
