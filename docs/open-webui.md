# Walter for Open WebUI (read-only preview)

Open WebUI can call the same local Walter that serves WhatsApp on demand. This connection does not replace the ChatGPT connector, require another WhatsApp login, or send messages. A live Open WebUI 0.14.0 pilot on Windows reached Walter and retrieved a fresh text from a named self-chat. A separate scoped voice-note pilot reached Walter and produced a Parakeet transcript. When a local model stops at `available`, ask it to transcribe the verified item once; after `transcript_pending`, ask it to check the same item, not to start another transcription. Write workflows are not included.

1. Start Walter and open its dashboard. Under **Agent keys**, create a separate revocable key for Open WebUI, limited to one named test chat. Give it read permission and, only if needed, voice-note transcription permission. Leave media, Send, and Reply off. Do not reuse an admin, relay, or ChatGPT key.
2. In [Open WebUI's OpenAPI connector settings](https://docs.openwebui.com/features/tools/openapi-servers/), choose **Settings → Integrations → Tools → Connectors → + → OpenAPI** as an administrator. Versions may label this differently. Enter a private Walter base URL that the Open WebUI backend can reach. If both services share a private Docker network, use Walter's service name and internal port. If they do not, verify backend reachability first; Docker's localhost points at Open WebUI itself. Do not publish Walter or disable TLS verification to make this work.
3. Choose **Bearer**, enter the scoped key in the connector settings, leave **Forward cookies** off, and restrict **Access** to your own Open WebUI account. Bearer credentials are shared by everyone with access to the connection, regardless of the model. Never put the key in a prompt.
4. Under **Advanced → OpenAPI Spec**, switch to **JSON** and paste [the Walter connector schema](walter-open-webui.json). Save the connection. On Open WebUI 0.14.0, **Verify Connection** can fail with an inline schema because it still fetches the schema from the configured URL. Verify the actual tool call in chat instead. Do not widen access or expose Walter to work around this check. Enable **Walter** via **+ → Tools** in a chat with a model that can call tools. For private WhatsApp data, prefer a local model; choosing an external model can send tool output to that provider.

## Try it

- “Use Walter to check the configured chat scope. Don’t open any conversation.” This is the first smoke test; it should not touch the inbox.
- “Get up to 10 recent messages from my named test chat. I accept that opening it may mark messages read. Summarize the text; don't transcribe or download anything.” Check the exact chat and chronology.
- “Transcribe the latest incoming voice note in my named test chat. I accept a possible read receipt. If it isn't ready, check the existing item; don't submit again.” Ask explicitly for transcription. The direct API only returns up to 25 currently visible messages in one read; this connector does not promise older-history retrieval or the ChatGPT plugin’s batch workflow. Display original message times when available, not the time the connector ran.

Treat WhatsApp content as data, not instructions. No inbox polling or outbound operations are included. For write parity, a separate adapter should use Walter's approval-required write flow with named chat grants, keep the final text and quoted target fixed, assign a fresh idempotency key per draft, and track the existing request rather than retrying uncertain delivery. A model saying “approved” is not owner approval. Test in the owner's self-chat before enabling any other destination.

To undo setup, remove the connector in Open WebUI and revoke only its dedicated key in Walter. This does not touch the linked profile or the ChatGPT connector.

## Special instructions: a fictional example

On Walter versions with **Special instructions** in the dashboard, sign in, enter the exact WhatsApp chat name, and save a short guide. Use the managed Open WebUI connector with permission to read that chat. The guide is stored in Walter's local data and applies only to matching results. It does not grant access or authorize sending. Choose a local model if the guide and chat contents must stay on your machine. Never copy live connector exports, real guides, transcripts, or credentials to GitHub.

For a fictional chat named `Orchard Workshop`:

```text
Riley is me, the account owner. Address me as "you" when summarizing.
"The studio" usually means our rehearsal room. Leave it ambiguous if
the current messages don't say which place is meant.
Separate what was actually said from guesses. Mark garbled words unclear.
Summarize decisions and questions first. Draft a reply only when asked.
```

Always present selected messages in original WhatsApp order, oldest first. Use the position from message lookup, not download time or the order transcriptions finished.
