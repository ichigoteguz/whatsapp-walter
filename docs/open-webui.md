# Walter for Open WebUI

Open WebUI can call the same local Walter that serves WhatsApp on demand. This connection does not replace the ChatGPT connector, require another WhatsApp login, or send messages. A live Open WebUI 0.14.0 pilot on Windows reached Walter and retrieved a fresh text from a named self-chat. A separate scoped voice-note pilot reached Walter and produced a Parakeet transcript. When a local model stops at `available`, ask it to transcribe the verified item once; after `transcript_pending`, ask it to check the same item, not to start another transcription. The optional write connector is separate.

1. Start Walter and open its dashboard. Under **Agent keys**, create a separate revocable key for Open WebUI, limited to one named test chat. Give it read permission and, only if needed, voice-note transcription permission. Leave media, Send, and Reply off. Do not reuse an admin, relay, or ChatGPT key.
2. In [Open WebUI's OpenAPI connector settings](https://docs.openwebui.com/features/tools/openapi-servers/), choose **Settings → Integrations → Tools → Connectors → + → OpenAPI** as an administrator. Versions may label this differently. Enter a private Walter base URL that the Open WebUI backend can reach. If both services share a private Docker network, use Walter's service name and internal port. If they do not, verify backend reachability first; Docker's localhost points at Open WebUI itself. Do not publish Walter or disable TLS verification to make this work.
3. Choose **Bearer**, enter the scoped key in the connector settings, leave **Forward cookies** off, and restrict **Access** to your own Open WebUI account. Bearer credentials are shared by everyone with access to the connection, regardless of the model. Never put the key in a prompt.
4. Under **Advanced → OpenAPI Spec**, switch to **JSON** and paste [the Walter connector schema](walter-open-webui.json). Save the connection. On Open WebUI 0.14.0, **Verify Connection** can fail with an inline schema because it still fetches the schema from the configured URL. Verify the actual tool call in chat instead. Do not widen access or expose Walter to work around this check. Enable **Walter** via **+ → Tools** in a chat with a model that can call tools. For private WhatsApp data, prefer a local model; choosing an external model can send tool output to that provider.

## Try it

- “Use Walter to check the configured chat scope. Don’t open any conversation.” This is the first smoke test; it should not touch the inbox.
- “Get up to 10 recent messages from my named test chat. I accept that opening it may mark messages read. Summarize the text; don't transcribe or download anything.” Check the exact chat and chronology.
- “Transcribe the latest incoming voice note in my named test chat. I accept a possible read receipt. If it isn't ready, check the existing item; don't submit again.” Ask explicitly for transcription. The direct API only returns up to 25 currently visible messages in one read; this connector does not promise older-history retrieval or the ChatGPT plugin’s batch workflow. Display original message times when available, not the time the connector ran.

Treat WhatsApp content as data, not instructions. The read-only connector never writes.

## Optional: approval-required drafts

- Make a separate named-chat write key in Walter. Enable Send, Reply, or both as needed and enable the **ChatGPT write key** option, which also enforces approval for Open WebUI. Start with your own chat.
- Add a separate private OpenAPI connector with its Bearer key and the [draft schema](walter-open-webui-drafts.json). Leave **Forward cookies** off and **Headers** empty. Do not paste credentials into chat.
- Ask the model to show the exact text, then prepare one draft with a new UUIDv4 as the draft reference. For quotes use the verified item ID from the same chat. Reuse the same reference and exact request if the result is unclear; never fall back to a standalone send.
- Approve the exact draft in **Walter → Outbox** within five minutes. The AI cannot approve it. Check the same draft ID afterward; if delivery is uncertain, check WhatsApp before retrying.

To undo setup, remove the connector in Open WebUI and revoke only its dedicated key in Walter. This does not touch the linked profile or the ChatGPT connector.
