# Optional named command hooks

Walter's private MCP relay can coordinate owner-defined actions before, alongside, or after an explicit voice-note transcription request. The owner may explicitly extend that scope to video soundtrack transcription, text imports, and photo/video retrieval or visual analysis. This is opt-in infrastructure for advanced self-hosted installs, not a remote shell, not a new WhatsApp permission, and not an agent-operated power switch. No command is configured by default. Status checks, result polls, quote lookups, drafts, sends and approvals never start hooks. Text and media requests do not run hooks unless their operation is explicitly enabled.

The command controller is intentionally separate from the transcription worker. Run it on an always-online, owner-controlled host; a process on a sleeping computer cannot wake that same computer. Use a dedicated unprivileged OS account and fixed, reviewed executable files/scripts. Give that account only the permissions its configured actions need. Do not configure an unrestricted shell, arbitrary template arguments, a privileged general-purpose command runner, a downloader, or a script that interprets untrusted text. No chat content, transcription, model-written command line, account token, or output is passed between the relay and the commands.

## Install

1. Back up your private relay and apply migrations through `0111_walter_command_media.sql` in numeric order before deploying the matching server bundle (including `0009_walter_media.sql`, even when public media tools remain disabled). On existing deployments, drain pending jobs and commands before the additive parent-kind migration, which preserves existing command state. The updated relay uses the new schema even when hooks are disabled. Leave the private Site owner-only.
2. Independently generate a 32-byte random controller token as 64 lowercase hex characters and hash that **ASCII string** with SHA-256. Set `WALTER_COMMAND_HASH` to the resulting lowercase hex in the relay's protected server configuration. Never reuse the worker token; only the separate controller gets the raw token. Use the same verified owner identity and private host transport as the regular relay. Rotate the credential to revoke controller access; do not place tokens or local command paths in source control.
3. Set `WALTER_COMMAND_POLICY` to an owner-reviewed JSON object. Each phase has an array of permitted named IDs (up to 20, lower-case letters/digits/underscore/hyphen, start with a letter); optional defaults name one ID from that phase. A default is standing owner opt-in to run that action for every explicit request in the selected operation scopes. Omit a default or set it to null if only on-demand action is wanted. Optional `operations` is an allowlist; omission preserves the original voice-note-only behavior. Valid entries: `voice_note`, `video_audio`, `text`, and `media` (ordinary photo/video retrieval or visual analysis). An explicit command override cannot widen this list.

```json
{
  "operations": ["voice_note", "video_audio"],
  "before": ["prepare-worker"],
  "alongside": ["record-request"],
  "after": ["arm-idle-check"],
  "defaults": {
    "before": "prepare-worker",
    "after": "arm-idle-check"
  },
  "offline_wait_seconds": 180
}
```

4. Run `plugin-relay/worker/commands.py` on your always-online controller using a trusted secret provider, passing a single JSON object through stdin. The raw token and optional 43-character private Site credential stay in protected local storage, not ChatGPT. Configure one fixed executable and argv per command, an exact phase, and a 1–120 second timeout. The same command ID cannot represent different phases on this controller; use separate IDs if needed.

```json
{
  "relay_url": "https://private-relay.example.test",
  "command_token": "<protected-controller-token>",
  "site": "<optional-protected-site-credential>",
  "commands": {
    "prepare-worker": {
      "argv": ["/opt/walter-actions/prepare-worker"],
      "phase": "before",
      "timeout_seconds": 120
    },
    "record-request": {
      "argv": ["/opt/walter-actions/record-request"],
      "phase": "alongside",
      "timeout_seconds": 10
    },
    "arm-idle-check": {
      "argv": ["/opt/walter-actions/arm-idle-check"],
      "phase": "after",
      "timeout_seconds": 10
    }
  }
}
```

```sh
protected-secret-provider | python3 plugin-relay/worker/commands.py
```

The example executable names are placeholders, not commands included with Walter. Implement and audit the actual local actions yourself. On Windows use a fixed absolute executable (.exe) rather than batch files. Commands must finish, must not spawn untracked background children, and should be safe to interrupt. POSIX timeout handling terminates the command's process group; Windows terminates the direct child. Use the OS service supervisor for the long-running controller itself; one script runs at a time. Standard input is closed and stdout/stderr are discarded. The process environment is limited to ordinary OS variables and the verified correlation metadata `WALTER_JOB_ID`, `WALTER_COMMAND_ID`, `WALTER_COMMAND_PHASE`, `WALTER_WORKER_STATE`. No connector tokens or message data are injected.

5. Refresh the private MCP app's tools if supported. The normal voice batch tool accepts an optional `command_hooks` object containing explicit allowed IDs or null (to suppress a default), plus `allow_commands: true` only for an owner-requested override. For example, an explicit request for one recent note plus the configured `record-request` action can use:

```json
{
  "chat": "Test Inbox",
  "note_count": 1,
  "allow_read_receipt": true,
  "allow_commands": true,
  "command_hooks": {"alongside": "record-request"}
}
```

Mandatory read scope and possible read receipts are unchanged. A before action may run before the sleeping worker can evaluate its own chat-level read scope; it never grants access, and the worker still rejects unauthorized chats. This feature changes only the explicitly enabled private MCP read/transcript request paths, not the direct local HTTP API or arbitrary third-party apps. For the optional public media relay, follow [Media setup](../plugin-relay/README.md#optional-public-media-relay); video soundtrack still requires Read + Media + Audio, and ordinary media requires Read + Media. Offline media requests may queue while worker-published scope is stale only when the before hook is configured; fresh known denials still deny. Current scope must authorize the exact chat before claim, local worker permission is checked, and current scope is checked again before releasing a result. An existing verified video reference is preserved; no replacement is selected.

## Sequence, failures, and status

- The owner request creates a single read or transcript job and optional per-phase hooks. Repeating an identical still-active request reuses the job rather than rerunning hooks. Voice/text and media parents have separate kind-scoped command records. Media deduplication applies to explicitly enabled operation scopes; an existing audio/video reference is part of the deduplication identity. Changing its commands while it is active is rejected. Continue polling the existing job ID.
- **Before:** completes successfully before the worker claims. If the worker is offline, a before hook and a fresh controller heartbeat allow bounded queuing while the worker comes online. `offline_wait_seconds` is 30–240 seconds, in addition to the ordinary 45-second voice/text or 120-second media claim window. The configured action must finish and the worker must report online; failed/expired hooks cannot open the chat. A link-required worker still needs linking.
- **Alongside:** becomes eligible as soon as the worker claims and can execute independently of transcription. If the worker finishes before the controller polls, it remains eligible afterward (the after action still waits for its terminal outcome). If transcription never starts, it is skipped.
- **After:** becomes eligible once the transcript is terminal (success, failure, or expiry) and earlier requested command phases are terminal. It does not delay or overwrite the transcript. Treat failed/skipped/expired actions as such; do not automatically repeat them.
- Controller jobs are claimed at most once. A timeout or lost completion is a failed/unknown outcome, never a reason to execute the same action again. If a controller crashes after taking an action, local owner-controlled state must reconcile what actually happened. No executable paths, stdout, stderr, or message content are returned to ChatGPT. A result shows the known phase states; `get_walter_command_status` checks a still-retained job without executing anything. Use `parent_kind: media` for a media/soundtrack job, otherwise `note`. Keep command IDs and local failure labels generic.
- To stop: stop the controller; remove the policy and controller hash from private configuration, or rotate the token. Pending before hooks then fail closed rather than opening a chat. Existing processes may already have performed an action, so inspect the owner-controlled host state. Do not enable public access as a workaround.

The always-online controller uses private authenticated POST endpoints under `/relay/commands/`. The separate raw token is sent as `X-Walter-Command`; if the Site requires its edge credential, also send `OAI-Sites-Authorization: Bearer ...`. All endpoints accept JSON. `presence`, `claim`, and `status` take `{}`; `complete` accepts only the claimed job ID, phase, claim ID and succeeded/failed state. Use `status` for a local inactivity guard; it contains worker state and counts of active transcript, write, media and command jobs, no content. A missing/unknown count is null. Fail closed when any required status is unknown, stale or nonzero.

## Example: wake an on-demand host and return to sleep

A household AI workstation is sometimes asleep while an always-online small server remains reachable. An owner chooses a fixed before action on that small server to check the workstation, send a wake packet **only if actually asleep**, and wait for its worker to become ready. The normal transcript request waits for the worker and completes on the same job. A fixed after action signals a separate local inactivity guard to begin/restart a 30-minute timer. This guard is an owner-supplied policy, not an automatic built-in sleep behavior.

Only the guard which actually initiated and verified that wake may later request sleep; retain a bounded local wake-ownership lease, never claim ownership simply because Walter was offline, and never sleep a computer that was already awake. Clear or defer ownership on manual interaction, another wake, other AI/server workload, uncertain status, pending requests, restart or loss of telemetry. Check local workload and recent interactive activity independently, check all relay job counts, honor the owner's override, and require fresh observations immediately before sleeping. A completed transcript or empty relay queue by itself is not proof that the computer is idle or available to sleep. Use only authenticated, narrowly scoped LAN control to wake or sleep; never expose an unrestricted power endpoint or remote shell. Test controlled wake/sleep with a harmless fixture before enabling defaults.

## Synthetic tests

```sh
node --test plugin-relay/dist/server/test-commands.mjs plugin-relay/dist/server/test-command-media.mjs plugin-relay/dist/server/test-media.mjs
(cd plugin-relay/worker && python3 -m unittest -v test_commands)
```

Tests use synthetic contacts, fixtures and commands; they never touch WhatsApp or actually wake/sleep a device.
