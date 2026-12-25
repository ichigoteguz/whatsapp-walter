# Walter for Open WebUI

Open WebUI can reuse Walter's linked WhatsApp session without replacing the ChatGPT connection. Start read-only on one test chat.

1. In Walter, open **Connections → Open WebUI → Create Open WebUI connector key**. Copy the one-time Bearer key into the Open WebUI connector settings, not into a prompt. Keep the connection accessible only to your account.
2. In [Open WebUI's OpenAPI connector settings](https://docs.openwebui.com/features/tools/openapi-servers/), add a connector pointing to a private Walter base URL reachable from the Open WebUI backend. If both services share a private Docker network, use Walter's service name and port; the other container's `localhost` is not Walter. Don't expose the dashboard port or disable TLS verification.
3. Select **Bearer** authentication and leave **Forward cookies** off. In the advanced OpenAPI settings, select inline JSON and paste the [read and transcription schema](walter-open-webui.json). It does not expose writes. Some Open WebUI versions still try to fetch a schema for **Verify Connection**; verify in chat instead of making the bridge public.
4. In Walter, set **Read messages** to **Selected chats**, pick one named test chat, and save. Turn on **Transcribe audio** only if needed and allow the same chat under it. Read and Audio scope both apply. For video soundtrack transcription, enable Retrieve photos or video for the same chat as well.
5. Choose Walter in the chat's tools menu. For private information, prefer a local model. A hosted model may receive the selected chat data.

## Try it

- “Check Walter's configured chat scope. Don't open a conversation.”
- “Get ten recent messages from my test chat. It may be marked read. Summarize the text without transcribing anything.”
- “Transcribe the latest incoming voice note in my test chat. It may be marked read. If it is still processing, check the same item.”

The Open WebUI schema captions explain the exact tool sequence: look up the chat and the latest incoming voice note; start transcription with Walter's returned item ID and poll that same ID if pending. Never guess IDs, ask the user for an internal job or draft ID, or use a write endpoint to find a voice note. The direct API lists up to 25 currently visible messages; it does not guarantee full history or the hosted ChatGPT batch workflow. Preserve WhatsApp chat order and displayed sent times.

## Optional send and quoted reply

Enable only the needed action and chat in **Connections → Open WebUI**, and set the global action in **Settings**. Use the same managed connection key with the [draft schema](walter-open-webui-drafts.json) to expose draft operations, or explicitly combine the two schemas into one private OpenAPI connection. Don't import a duplicate tool just to try transcription. A quoted reply uses a verified item ID in the same chat; it doesn't require transcription. Draft in plain text, review exact spacing, and submit one draft. Reuse the same draft reference if checking an unclear result; never substitute a standalone send.

Approve an exact draft in the passkey-protected **Outbox** or use an owner-only remote method configured in advance. In **Connections → Open WebUI**, **Advanced: in-chat approval key** and phone enrollment have separate security setup. For native confirmation, an administrator can import the [native review tool](walter-open-webui-native-review.py) when its Python backend and Walter share localhost. Restrict the tool to the owner, set the exact Open WebUI user ID, and keep the separate approval key in server-side Tool settings. Never give that key to the model or the OpenAPI connector. A disconnected chat, timeout, or cancel does not authorize a send. See the [Open WebUI confirmation event](https://docs.openwebui.com/reference/plugins/events/). If delivery is uncertain, check WhatsApp before re-sending.

## Special instructions: fictional example

Under **Instructions**, save a guide for the exact chat name. It is stored in Walter's local data and returned only in authorized matching Open WebUI results. It does not grant permissions, authorize a send, or go into GitHub. For a fictional `Orchard Workshop` chat:

```text
Riley is me, the account owner. Address me as “you” when summarizing.
“The studio” usually means the rehearsal room. If unclear, say so.
Use original chat order, oldest first. Mark unclear words rather than guessing.
Summarize decisions and questions first. Draft a reply only when asked.
```

To disconnect Open WebUI, remove its connection and revoke only its key in Walter. This does not unlink WhatsApp or remove ChatGPT.
