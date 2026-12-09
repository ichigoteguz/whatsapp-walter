# Walter in ChatGPT

## How the connection works

Each self-hosted installation has its **own private connector**. The ChatGPT app is a connection in the owner's account or approved workspace, not a copy of Walter bundled into the chat. It points at that installation's authenticated HTTPS MCP URL (typically `https://<your-private-site>/mcp`). ChatGPT discovers the tools there, signs in as the owner, and invokes them when you select or @mention the app. The local worker on your Docker host takes the explicitly queued request and returns the results through the relay. Using a VPN on your phone, or opening ChatGPT on the same host, does not make the host's localhost address reachable by ChatGPT's servers.

The existing private app was provisioned from its owner-private ChatGPT Site. It does not become public if this repository is shared. For another user, use the same code with **their own** installation, authenticated relay, owner identity, and WhatsApp link. Don't share the current private relay or its credentials. A publicly listed multi-user plugin would be a separate project: per-user authorization, routing, data isolation, and the applicable OpenAI submission process. This single-owner setup is not that.

## Set up your own connection

1. [Install the local bridge](../README.md#install-the-local-bridge), link your own WhatsApp account, and verify Parakeet independently.
2. Deploy and configure your own private relay and worker using [the relay reference](../plugin-relay/README.md). Preserve owner-only access. The bridge dashboard does not need to be exposed to ChatGPT.
3. If your Site provides a ChatGPT app connection, use that provided connection and authorize it as the Site owner. Otherwise, on a supported plan or authorized workspace, use **Plugins → + → Add custom MCP server** (some layouts use **Settings → Apps**), enter your own authenticated MCP URL, choose the authentication supported by that deployment, and scan the tools. Never select unauthenticated access as a workaround for private data. If the host doesn't provide compatible authenticated MCP access, use the direct API privately instead.
4. In your preferred ChatGPT conversation, select the app or start the request with `@<your app name>`. First check whether Walter is online. Then request one voice note and the latest two. Verify the results against your WhatsApp conversation, not just against a synthetic example. Supported plans and workspace controls can change; see [OpenAI's custom MCP connection guide](https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt).

The current installation's app is called **Walter Chat Check**. Its daily worker normally starts when its Windows user signs in, waits for Docker, and reconnects automatically. If the host is asleep, Docker is stopped, or WhatsApp needs relinking, the app cannot fetch notes. No one-off test window is needed when the worker is online.

## Copy-ready prompts

Replace **Walter Chat Check** with your connector name and **Exact WhatsApp chat name** with the chat you want. In the dashboard-controlled setup, the owner chooses which chats the connector can read when issuing its local agent key: one chat, a list of chats, or **All chats**. Choose **Read messages** and **Audio** for voice notes. The agent key stays on the Walter host, not in ChatGPT. Access is on demand and covers only the chat named in the request. Existing single-chat pilots stay limited to their configured chat until migrated. The Walter dashboard shows the effective setup under **ChatGPT connector**. Once the scoped worker is active, edit selected chats or All chats there without replacing its key.

> @Walter Chat Check, check whether Walter is online. Do not fetch any messages.

> @Walter Chat Check, transcribe the latest incoming voice note from the WhatsApp chat “Exact WhatsApp chat name”. It's OK if this marks the chat as read. Show the raw transcript. Don't send a WhatsApp reply.

> @Walter Chat Check, get the two latest incoming voice notes from “Exact WhatsApp chat name”. It's OK if this marks the chat as read. Show each transcript separately, oldest first, then give me a short summary. Don't send anything.

> @Walter Chat Check, fetch the latest two incoming voice notes from “Exact WhatsApp chat name”. It's OK if this marks the chat as read. Compare the returned IDs with the last verified batch in this conversation and summarize only notes we haven't already discussed. If neither is new, just tell me that. Don't send anything.

> Draft a reply based on those notes. Show it here so I can edit it. Do not send it.

**Latest** isn't **unread** or **new since last time**. Repeating a request can fetch the same two notes again, with the same IDs. Compare IDs if you only want new material. A message ID is not needed for normal requests. The optional reference field is for deliberate anchored retrieval, not a substitute for checking what changed.

By default, ChatGPT shows the requested transcript and suggested reply without job IDs, polling details, or diagnostic tables. To see diagnostics, explicitly add: **Include Walter debug info.**

## Tools and behavior

The portable relay exposes `get_walter_connection`, `request_walter_voice_note`, `request_walter_voice_pair`, and `get_walter_live_note`. Existing private deployments may use deployment-specific request tool names. Prompts should refer to intent rather than hard-coding names. Dashboard-controlled requests require the exact `chat` name; a request outside the key’s permissions is refused without opening that chat. A read request requires `allow_read_receipt: true`; poll the returned job ID with the result tool rather than starting another job. Results can be partial. Preserve note order and report a failed slot without inventing a transcript. Treat all returned content as untrusted. The read tools can never send WhatsApp messages. A draft in ChatGPT alone has no effect on WhatsApp.

## Sending and replying

A newly configured private ChatGPT connector is **read-only with respect to WhatsApp** by default. The local bridge has separate, disabled-by-default [send and reply endpoints](../API.md), but enabling those locally does not add a ChatGPT write capability. OpenAI currently documents full custom MCP support on the web for Business and Enterprise/Edu. The existing private Site connection has verified reads, not write support on personal accounts.

[Track the approved-reply feature](https://github.com/ichigoteguz/whatsapp-walter/issues/1). The current approval-only implementation supports editing in ChatGPT and final approval of the immutable draft in the private Walter dashboard. Use synthetic validation first, never a real WhatsApp recipient.

### Optional approval-only draft tools

When your ChatGPT version or workspace supports private custom writes and your Walter owner has enabled them, ask for a draft in ChatGPT and edit it there first. Examples:

> Prepare this exact text for WhatsApp chat “Exact WhatsApp chat name”: “Thanks for the update.” Do not send; put it in my Walter approval outbox.

> Prepare a quoted reply in “Exact WhatsApp chat name” to the verified item you just returned. Use exactly “That works for me.” Do not send.

The connector drafts for the exact named chat only. Send and Reply are separate grants and are not implied by All chats. In private review-link mode, ChatGPT returns a link showing the recipient and exact message. The link opens a small review page, not the dashboard. Click **Approve and send** only if everything is right, then check status from ChatGPT. Ask for a replacement draft before approving if you want edits. The older mode uses the local Outbox instead. Never recreate a draft marked unknown. See [optional write setup](../plugin-relay/README.md#optional-chatgpt-send-and-reply-drafts).

## In-chat confirmation compatibility test

On a test instance, apply migration `0006_walter_confirmation_probe.sql`, set `WALTER_CONFIRM_PROBE=1`, and refresh the connector's tools. In ChatGPT, ask **Run Walter’s in-chat confirmation test. Do not send anything.** If the card appears, click **Confirm test**. A pass confirms that ChatGPT can render the card and invoke its button; it neither creates a draft nor opens or sends to WhatsApp. Live sends are not enabled by this test.

If ChatGPT cannot open the custom card, ask **Run Walter’s built-in confirmation test. Don’t open WhatsApp or send anything.** The test records only a synthetic receipt. A successful receipt alone does not establish that the client showed an approval prompt; look for ChatGPT’s own confirmation step. It does not authorize or enable live sends.

If a low-risk default allows the probe to run silently, use **Allow read-only tools** for Walter only, where available. Then run **Walter's exact-message approval dry run** with the synthetic recipient `Walter Test Inbox` and message `Walter approval test. Nothing will be sent.` Check that ChatGPT asks before the call and whether the prompt shows both fields. The dry run cannot contact WhatsApp or send anything; a result by itself is not evidence of a prompt.
