# Expiring media transport for ChatGPT (review only)

The staged media modules retrieve one verified recent incoming photo or video from an exact, owner-authorized WhatsApp chat. The requested type must match; the worker does not guess or open another chat. If the requested chat is opened, WhatsApp may mark it as read.

## Deployment prerequisites

Keep the signed-in owner allowlist and the existing private connector audience. This transport requires a managed connector key with distinct Read and Media scopes, a worker that reports their intersection on a short lease, and the matching migration and routes in the hosted relay. This review branch ships the transport and fixtures, **not** a default activation or upgrade of existing public installations.

- Read and Media both need to cover a chat. Keep entirely new capabilities off on migration.
- An authenticated worker may retrieve at most 8 MiB. Small supported photos can be shown inline. Larger supported photos and videos use an owner-only download link for up to five minutes. Files are encrypted in temporary relay storage and access is checked again on download. The link does not contain a credential.
- Issuing one managed ChatGPT connector key does not combine it with a separate Open WebUI key, the hosted worker authentication, or the relay encryption material. Retire legacy read/write keys only after the new worker proves scope and policy synchronization.
- Keep Send and Reply independently scoped. Immediate dispatch still needs an explicit request and effective policy permission; never turn a draft into an automatic send. When application or global policy requires approval, an unchecked connector preference cannot bypass it.

The fixture tests use a synthetic photo and video, a synthetic allowlist, and in-memory storage. No WhatsApp account, relay configuration, or private guide is part of this patch.
