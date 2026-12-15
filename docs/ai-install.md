# Install Walter for a user: AI agent runbook

Use this guide when someone points you to the [Walter repository](https://github.com/ichigoteguz/whatsapp-walter) and asks you to install it. It covers installation and safe verification, not how to use someone's messages. For that, see [Agent usage](agent-usage.md). For repo changes, follow [AGENTS.md](../AGENTS.md).

## 1. Pick the machine and the smallest setup

- Use the computer where the user wants Walter to run, not your own cloud sandbox. Check that you have terminal access to that machine. Verify the operating system, CPU architecture, `docker version`, and `docker compose version`. If Docker is missing, use [Docker’s installation instructions](https://docs.docker.com/get-started/get-docker/); tell the user which system-level steps or sign-ins require them. Never install or change a system prerequisite without their authorization.
- Check for an existing Walter install and for an existing listener on port 8790. If Walter is already installed, inspect its Compose project, overrides and volume names without displaying secrets. Preserve the project, volumes, browser mode and dashboard origin. Do not create a second worker against the same profile or replace settings just to get a clean install.
- Default to **local, read-only**. Do not enable remote exposure, convenience tunnels, monitoring, write permissions or external transcription unless the user asks. Leave their firewall and router alone. A text-only installation needs no speech service, API key in ChatGPT, or relay.

## 2. Install and verify the bridge

1. Clone the public repository into a user-approved folder or use the extracted GitHub source archive (see [manual install](../README.md#install-the-local-bridge)). Record the revision if available. Do not overwrite a nonempty folder or commit local settings. Defaults work without `.env`; if an alternate port is needed, set both `BRIDGE_PORT` and `WA_BASE_URL` before the user registers a passkey.
2. Start with the platform-specific command from the README. On supported x86-64 Windows or Linux the standard Compose files are `compose.yaml` and `compose.internal-chrome.yaml`; PowerShell 7 users on Windows can run `./scripts/start-walter.ps1` to pass through their timezone. Do not combine internal Chrome and legacy desktop Chrome. On Intel Mac, treat linking as unverified; on ARM, check base-image support first; do not claim linking works merely because the base Playwright image starts.
3. Inspect `docker compose ps` and check `GET /health` from the host. Expect HTTP 200; this confirms the bridge is running, **not** that WhatsApp, transcription or a connector works. Confirm that the dashboard is reachable on the intended local address and that Docker only publishes it to loopback. When diagnosing a failure, share only sanitized errors, never raw logs or environment output.

## 3. Hand the private steps to the user

- Ask the user to open the dashboard in their browser on the host. Provide the README’s local command for retrieving the setup key, but **do not run it into tool output, ask to receive the key, or read a screenshot containing it**. The user enters it locally and completes the passkey setup. If already provisioned, use the existing sign-in; never reset it to get around access.
- Ask the user to click **Show WhatsApp login page** and scan the QR with WhatsApp’s **Linked devices** scanner on their phone. Do not capture or forward the screenshot, ask for a WhatsApp SMS code, or copy the browser profile. The user can tell you what **Refresh connection status** shows; do not open a real WhatsApp chat to check linkage.

## 4. Connect only the features requested

- **Local or private HTTP client:** Have the user issue one revocable read key for a named chat under **Agent keys**, and store it in the client’s secret manager. The bridge uses a Bearer token on the trusted origin only, never in a URL or prompt. Verify authentication with `GET /v1/chats`; report whether the scope was correct without printing chat names. The [OpenAPI schema](walter-openapi.json) is read-only.
- **Regular ChatGPT:** This requires a separately hosted, owner-private authenticated MCP relay and local worker, not a localhost URL or a public bridge. Follow the [ChatGPT guide](chatgpt.md) and [relay deployment steps](../plugin-relay/README.md). For text-only, use the dedicated read key and the documented text-import flag. Use the provided status tool for the first check. If the account or hosting service cannot support a private, authenticated connection, report that separately and leave the local bridge working. Never bypass the limitation by making the Site or dashboard public.
- **Transcription:** Configure it only when requested. Use a real operator-approved HTTPS Parakeet/Gradio base URL reachable from inside Docker, with verifiable TLS. Confirm the endpoint accepts one uploaded audio file and returns one string. Test it first with a synthetic audio clip, not a private voice note. See [transcription setup](../README.md#add-voice-note-transcription-optional).
- **Sending or quoting:** Off by default. Don’t enable it as a setup test. If requested separately, follow the [private write setup](../plugin-relay/README.md#optional-chatgpt-send-and-reply-drafts), use separate named-chat privileges, and verify the approval flow with a synthetic dry run. Never send during installation or retry an uncertain delivery.

## 5. Report what actually works

Separate **installed**, **dashboard healthy**, **WhatsApp linked**, **client authenticated**, and **optional transcription/approval verified**. Say what was checked and what still needs the user. Only do a live read after the user explicitly authorizes a specific chat and understands it can be marked read. No messages, transcripts, tokens, QR codes or phone numbers belong in your report.

For maintenance, reuse the existing startup options and data volume. Never delete a Docker volume, reset a passkey, relink someone’s device, or restart an active send just to make a check pass.
