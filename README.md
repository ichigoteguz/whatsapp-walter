# WhatsApp Walter

**Self-hosted WhatsApp voice-note transcription and AI bridging**

*Another 20-minute voice note has hit the inbox.*

Walter connects an AI to **your own WhatsApp Web session**. Ask for recent texts or voice-note transcripts when you need them. Walter does not watch your inbox. Sending is off unless you set it up.

![Walter, with his voice note on a tray](walter-icon.png)

[![Walter overview with fictional data](docs/screenshots/overview.png)](docs/dashboard.md)

[See all eight dashboard screenshots](docs/dashboard.md), including the sign-in tray, recent-chat picker, Outbox, and phone layout.

## Choose how to set it up

- **Install it yourself:** Follow the steps below. Start with text; you don’t need transcription software or a ChatGPT connector to get Walter running.
- **Have an AI install it:** Give an AI that can run commands on your computer the [AI installation guide](docs/ai-install.md). You’ll still create your own passkey and scan the WhatsApp QR code.

Copy this into your AI assistant:

> Install WhatsApp Walter on this computer from https://github.com/ichigoteguz/whatsapp-walter. Follow docs/ai-install.md. Start with the local, read-only setup. Ask me only for steps I need to do myself. Don’t read or send any WhatsApp messages during setup.

## Install the local bridge

### 1. Get Docker and the Walter files

- Install and open [Docker Desktop](https://docs.docker.com/get-started/get-docker/) on Windows or Mac. On Linux, use Docker Desktop or [Docker Engine](https://docs.docker.com/engine/install/) with [Docker Compose v2](https://docs.docker.com/compose/install/linux/).
- On this GitHub page, click **Code → Download ZIP**, then extract it to a folder you can find. [GitHub’s download guide](https://docs.github.com/en/repositories/working-with-files/using-files/downloading-source-code-archives) shows where to find it. If you already use Git, cloning is fine too.
- Open a terminal in the extracted folder, the one containing `compose.yaml`. The default setup does not require an `.env` file. For custom settings, copy `.env.example` to `.env` and edit the copy.

### 2. Start Walter

**Windows on an Intel or AMD PC:** If you have [PowerShell 7](https://learn.microsoft.com/en-us/powershell/scripting/install/installing-powershell-on-windows), run this from the Walter folder. It also picks up your Windows timezone:

```powershell
./scripts/start-walter.ps1
```

**x86-64 Linux, or Windows without PowerShell 7:** Run this instead. It uses Chrome inside Docker, so no browser window needs to stay open:

```sh
docker compose -f compose.yaml -f compose.internal-chrome.yaml up -d --build bridge
```

**Intel Mac:** Docker Desktop can try the same x86-64 Compose command above. WhatsApp linking on Intel Mac has not been verified here.

**Apple Silicon and other ARM hosts:** The bundled Google Chrome option is x86-64 only. If Docker supports the base image on your platform, you can try Walter’s built-in Playwright browser with `docker compose up -d --build bridge`. A successful build does not guarantee WhatsApp linking on your platform. Keep using the same startup option for later commands and upgrades.

The first build can take a few minutes. When it finishes, open [the Walter dashboard](http://localhost:8790/) in a browser **on the computer running Docker**.

### 3. Create your passkey and link WhatsApp

1. Get the one-time setup key in your local terminal. If you used the base browser above, omit `-f compose.yaml -f compose.internal-chrome.yaml`:

   ```sh
   docker compose -f compose.yaml -f compose.internal-chrome.yaml exec -T bridge cat /data/admin-token
   ```

2. Enter the key into Walter’s dashboard to create your passkey. **Don’t paste the key into an AI chat.** Use the same dashboard address next time.
3. Click **Show WhatsApp login page**. On your phone, open WhatsApp → **Linked devices → Link a device**, then scan the QR code displayed on your computer. If it expires, show a fresh one. [WhatsApp’s linked-device help](https://faq.whatsapp.com/378279804439436/) covers phone-side steps. Keep the QR private. This build does not support SMS pairing.
4. Click **Refresh connection status** to confirm it’s linked. Nothing is sent by linking. Walter keeps the linked browser profile in a Docker volume, so a normal restart doesn’t require pairing again.

### 4. Connect your AI

| If you want to use… | Start here |
| --- | --- |
| **An AI with command or HTTP access to your computer** | Issue a **Read messages and transcripts** key for one named test chat under **Agent keys** in Walter. Use the [agent usage guide](docs/agent-usage.md). Keep the key in the client’s secret storage, not in a prompt. |
| **ChatGPT with Walter as a selectable app** | Follow the [private ChatGPT connector guide](docs/chatgpt.md) and [relay setup](plugin-relay/README.md). This is a separate setup, not included in the Docker quick start. Running ChatGPT on the same PC does not give normal ChatGPT chats access to localhost. |
| **Open WebUI** | Use the [Open WebUI guide](docs/open-webui.md). It can use Walter over a private connection; no separate WhatsApp sign-in is needed. |
| **Another developer tool or client** | Use the [HTTP API reference](API.md) and [read-only OpenAPI schema](docs/walter-openapi.json) over a private route. |

For your first check, ask for **connection status only**; that doesn’t open a chat. Opening a real conversation can mark it read, so approve a read test only when you're ready.

## Add voice-note transcription (optional)

Walter doesn’t install a speech model. To transcribe voice notes, it needs an HTTPS transcription service reachable from inside Docker. [NVIDIA’s Parakeet model page](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) explains the speech model. [Gradio’s API guide](https://www.gradio.app/guides/view-api-page) explains how to inspect the callable endpoint on a Gradio app. The model page alone isn’t a service URL.

1. In your Gradio service’s **Use via API** page, check that it accepts an uploaded audio file and returns one plain-text transcript. Walter defaults to `/transcribe`; if yours has a different API name, set `ASR_API` in `.env` and start Walter again with the same Compose options.
2. In Walter’s dashboard, enter the service’s **HTTPS Parakeet URL** and save. Use the service’s base URL, not the API path. From inside Docker, `localhost` points back to the Walter container, not to the computer running Parakeet. Keep certificate verification enabled. For a private certificate authority, use the [troubleshooting notes below](#troubleshooting-and-upgrades).
3. Enable **Download and transcribe voice notes** only for the agent that needs it. Test one note from a chat you’re comfortable opening. In the configured ChatGPT connector you can ask for 1–20 latest incoming voice notes and the text between them. Repeating “latest” can return notes you’ve already seen.

Text-only imports in the configured ChatGPT connector can fetch the latest 1–50 text messages, with original sent times when available. These limits are for the connector, not the direct API.

## Send and reply (optional)

Under **Settings**, allow the operation, then use **Connections** to grant it to your chosen connector and chat scope. **Send** starts a new message; **Reply** quotes a verified message in the same chat. Start with **Approve each** and your own test chat. Availability depends on the connector and its configuration.

See [ChatGPT setup and copy-ready prompts](docs/chatgpt.md), [Open WebUI setup](docs/open-webui.md), and [what permissions actually allow](docs/dashboard.md#how-connector-permissions-combine). A draft is not sent just because it was approved; check for **Sent confirmed** and never blindly retry an uncertain send.

## Troubleshooting and upgrades

- **Dashboard won’t open:** Make sure Docker is running, then run `docker compose ps` from the Walter folder to check the bridge. If 8790 is already in use, set `BRIDGE_PORT` and the matching `WA_BASE_URL` in `.env` **before** creating your passkey.
- **QR pairing or downloading fails:** Show a fresh QR and use WhatsApp’s **Linked devices** scanner. If a voice note has no available download, Walter reports that instead of playing it or substituting another note.
- **Transcription fails:** Check the HTTPS address, Gradio API name, and network access from the Walter container. For a private CA, set `ASR_CA_HOST` to the exact service hostname and install its trusted CA certificate as `/data/asr-ca.pem` in Walter’s private Docker volume.
- **Message time is wrong:** In **Settings → Time & retention → Message timezone override**, choose an IANA timezone such as `America/New_York`. Blank uses the host zone supplied at startup. The Windows launcher detects it; on Linux set `TZ` or `WA_HOST_TIMEZONE` before starting Compose. An unconfigured container falls back to UTC. The legacy external Chrome helper uses Windows time and does not support the override.
- **Upgrading:** Keep the same folder (or Compose project name), settings, browser mode, Docker volume and dashboard address. Update the files and rerun your original startup command. Don’t use `docker compose down -v` for a normal restart or upgrade: it deletes stored data.

Walter works on demand. It doesn’t need a watchdog or inbox polling, but your computer and Docker must be running to answer a request. Keep the dashboard on localhost or behind an authenticated private HTTPS/VPN connection. Never publish the Docker port directly.

[Character sheet](docs/art/Walter-mascot-character-sheet.png) · [Contributing and release privacy](docs/release-privacy.md)

## Dashboard

The [dashboard guide](docs/dashboard.md) covers device linking, connector access, agent keys, and how to tell a queued draft from a confirmed send.

## Open WebUI

Use the [Open WebUI setup guide](docs/open-webui.md) for private read-only access and, optionally, a separate connector that prepares drafts for owner approval.

### Optional transcript lifecycle integration

For an owner-configured private relay, [named command hooks](docs/command-hooks.md) can prepare an offline worker, run a companion action, or notify a local inactivity guard when the transcript completes. Disabled by default; the separate always-online controller only executes fixed locally configured command IDs.
