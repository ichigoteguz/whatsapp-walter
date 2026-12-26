# Walter in ChatGPT

Walter in ChatGPT is a private app connected to your own owner-only MCP relay and a local Walter worker. It is not installed automatically by Docker, and a ChatGPT window on your server doesn't give regular chats access to localhost. This repository does not publish anyone's connection, account, or keys.

Follow the [private relay setup](../plugin-relay/README.md) and connect **your** relay in ChatGPT. Use your supported private app/connector management surface, enter your relay's `/mcp` URL, and select Walter in the conversation you want to use. Refresh its tools after changing the relay version. If your workspace does not support that connection, use the local API or Open WebUI instead. Don't expose the dashboard to work around it.

Manage available operations in **Walter → Connections → ChatGPT**. Start with Read on one named chat. Each operation has its own scope. A migrated connector uses one local managed key; that key lives with the Windows/Linux worker, not in ChatGPT. The worker's relay secret is a separate transport credential, not a second ChatGPT grant. Media support depends on the relay version and worker capability and may display as **Unavailable**.

## Prompts you can copy

- “Use Walter to check whether the worker is online. Don't open any chat.”
- “Use Walter to import the latest 15 text messages from Test Inbox. It's okay if the chat is marked read. Put them in original WhatsApp order. Don't download or transcribe audio.”
- “Transcribe the last three incoming voice notes from Test Inbox, include intervening texts, and keep WhatsApp chat order. Tell me if anything failed.” The batch option supports 1–20 notes. Standalone text import supports 1–50 messages on a compatible hosted relay. For text import, if Walter returns `partial: true` or `truncated: true`, say the visible history is incomplete. Report what was found, but do not conclude that nobody sent another message. If a returned text has an unknown direction, keep it in chronological context and label the sender as unverified; don't silently drop it from the summary. For an evidenced one-to-one chat, Walter can use clear left/right bubble alignment when explicit direction markers are missing. On layouts with no chat address, Walter may use alignment for direction only if known incoming and outgoing bubbles corroborate it in the same pane. It does not infer group authorship from layout.
- “Draft a short reply to the latest incoming voice note in Test Inbox. Find the quoted target without downloading or transcribing; do not send or submit it yet.”
- “Prepare this exact text as a quoted reply to the verified target in Test Inbox. Show me the review link and wait.” To send a standalone message instead, say **new message**.

## Review and delivery

Edit the draft in ChatGPT before requesting approval. Preview it as literal plain text, keep intentional newlines, and pass only that text without Markdown fences. If exact text or destination changes after you've received a review link, replace the draft; the old link must not approve a different message.

Follow the owner-only review link or use Walter's local Outbox. An immediate Send or Reply tool may be available only when the connector and global settings both permit it; use it only for an explicit request to send the exact text. Never use it to work around approval. **Approve each** still wins over a connector checkbox. Approval is not delivery: check the existing draft ID and don't automatically retry an uncertain send.

Walter only opens chats on request. An open chat may be marked read. Transcription is opt-in and is not required to find a message to quote. Debug output isn't needed for normal use. Report what Walter actually found or could not verify, without exposing internal diagnostics unless requested.

## Optional transcript lifecycle hooks

Advanced private relay installations can enable [named command hooks](command-hooks.md) for explicitly requested transcripts, including actions that prepare an offline worker and owner-defined completion hooks. Existing retrieval behavior is unchanged when disabled. The owner chooses fixed commands and phases, not an AI-supplied shell command. Poll the original transcript request until completion.

For public media support, see the [optional media relay setup](../plugin-relay/README.md#optional-public-media-relay). Ask for the video soundtrack only when transcription is desired. To combine visual analysis and transcription of one video, use the verified `video_reference` returned by that visual request as `source_media_job_id`; do not select a different video. If separately enabled, named command hooks can also prepare a sleeping worker for explicit video soundtrack, text or other media requests. Defaults remain voice-note-only unless the owner changes the operations allowlist.
