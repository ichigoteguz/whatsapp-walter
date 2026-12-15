# Walter dashboard

Walter works on demand. These are screenshots of its actual interface using fictional data, not someone's connected account. The linked-device QR, real chat names, actual drafts, tokens, and private instructions are deliberately excluded.

| View | What it does |
| --- | --- |
| [Passkey sign-in](screenshots/sign-in.png) | Sign in on the same trusted dashboard address where you created the passkey. |
| [Overview](screenshots/overview.png) | Check the linked session, active work and last outcome for local API and ChatGPT transcriptions, and approvals needing attention. A status check does not open a chat. |
| [Outbox](screenshots/outbox.png) | Review the exact recipient, message, and quote target. Approval queues a draft; only **Sent confirmed** confirms delivery. Check WhatsApp before retrying an uncertain delivery. |
| [Connections: ChatGPT](screenshots/chatgpt-connection.png) | Manage the linked connector and its per-operation permissions. Use **Selected chats → Choose chats** to pick from five suggestions, load more, or type an exact name. |
| [Connections: Open WebUI](screenshots/open-webui-connection.png) | Create or manage the Open WebUI connector independently. Use the same chat picker and scoped rules. |
| [Instructions](screenshots/instructions.png) | Save private guidance for an exact chat name. It applies to managed Open WebUI reads of that chat; it does not grant permission. |
| [Settings](screenshots/settings.png) | Set the transcription endpoint, host-timezone override, retention, and global send/reply policy. |
| [Mobile navigation](screenshots/mobile.png) | Open **Menu** to switch views. On smaller phones the passkey form sits below the sign-in illustration. |

**Agent keys** issues or revokes keys for tools that call Walter directly. Copy a newly issued key once into the tool's secret storage; do not post it in a chat.

## How connector permissions combine

- For each supported operation choose **Off**, **Selected chats**, or **All chats**. **All chats** includes new chats for that operation only. Reading a chat does not grant Send or Reply. Audio and Media are additionally limited by Read access.
- In **Settings**, global Send or Reply set to **Off** blocks that operation. **Approve each** still requires approval even when the connector-specific checkbox is unchecked.
- An **Unavailable** operation means the relevant connector or relay has not advertised support. Changing a preference cannot make unavailable tools appear. In particular, don't assume a ChatGPT relay offers photos or video just because the bridge contains media code.
- ChatGPT uses a private hosted relay and local worker; Open WebUI and direct API clients can use a private local connection. Screenshots do not imply your selected client is already configured.

The [Open WebUI guide](open-webui.md), [ChatGPT guide](chatgpt.md), and [API reference](../API.md) describe the respective setup and limits.
