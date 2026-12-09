# Plan: multiple voice notes, in WhatsApp order

The agent's explicit chat-open request returns one visible window oldest first.
Capture the ordered message IDs before any download. Keep that order as the
batch manifest, including text, pictures, and video between the voice notes.
Use Walter's stable ID (mapped to the WhatsApp row ID within that chat) for
deduplication and for joining results back into their original slots. A later
arrival or a new fetch must not renumber a batch already in progress.

Process one or more selected voice IDs from the manifest. Return the ordered
list immediately. Download and transcribe notes independently with bounded
concurrency; one missing download should never hold up the other notes.
Each slot has its own state: waiting for WhatsApp, queued for transcription,
transcribing, ready, or failed. Retry missing downloads only within an explicit,
bounded batch request or a later agent call; never resume inbox surveillance.
If a row isn't currently visible, report it rather than substituting another.

Never sort by downloaded-file creation time, Walter import time, Parakeet
completion time, or the browser's localized date labels. A WhatsApp timestamp,
if reliably exposed, is optional display context, not the ordering key.
When paginating later, use overlapping message IDs as anchors. If there's no
overlap, report the gap instead of guessing the order of separate windows.

Acceptance: A voice note, a text, then a second voice note appear in that order.
Have note B complete before note A. B is usable right away; A remains a pending
slot before the text, and on success fills that original slot. Identical
display times, refresh/restart, repeats of the same ID, and failed downloads
must not reorder, duplicate, or drop messages.

Today the recent-message API already returns visible chat order and supports
separate requests for each stable item ID. A consolidated batch endpoint and
durable batch manifest are planned, not implemented in this version.
