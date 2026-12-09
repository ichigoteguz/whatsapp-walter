# Working on Walter

If the user asked you to install Walter rather than change its source, follow the [AI installation runbook](docs/ai-install.md). For an already installed bridge, see [Agent usage](docs/agent-usage.md).

Keep the public source repository separate from any local installation. Use synthetic chat names, transcripts, and endpoints in examples and tests. Never commit deployment settings, data files, linked browser profiles, chat history, device-linking images, logs, private hostnames or addresses, key material, real contact information, or account tokens. Keep environment and credential files in local or OS-protected storage. Stage named source files only; do not push or merge an installation's Git history into this repository.

Before committing, review the staged changes and run `python scripts/check-release-privacy.py`. The check catches common slips; it does not replace reviewing content, images, issue attachments, and commit metadata. See [Release privacy](docs/release-privacy.md).
