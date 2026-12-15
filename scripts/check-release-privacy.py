"""Check staged/tracked Git index contents for common privacy mistakes."""
import re
import subprocess
import sys
from pathlib import PurePosixPath

blocked_dirs = {'data', 'profile', 'browser-profile', '.vpn-local', '.walter-ipc',
                '.walter-venv', '__pycache__', 'downloads', 'transcripts'}
blocked_exts = {'.sqlite', '.sqlite3', '.db', '.db-wal', '.db-shm', '.pem', '.key',
                '.pfx', '.p12', '.log', '.ogg', '.mp3', '.wav', '.m4a', '.mp4', '.zip'}
local_ip = re.compile(rb'\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2[0-9]|3[01])\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3})\b')
network_examples = {b'10.0.0.0', b'172.16.0.0', b'192.168.0.0'}
key_material = re.compile(rb'(?:gh[pousr]_[A-Za-z0-9]{28,}|sk-(?:proj-)?[A-Za-z0-9_-]{24,}|-----BEGIN [A-Z ]*PRIVATE KEY-----|xox[baprs]-[A-Za-z0-9-]{12,}|AKIA[A-Z0-9]{16})')
private_site = re.compile(rb'https?://(?:[A-Za-z0-9-]+\.)+chatgpt\.site\b')

screenshot_names = {
    'sign-in', 'overview', 'chatgpt-connection', 'open-webui-connection',
    'outbox', 'instructions', 'settings', 'mobile',
}
screenshot_paths = {f'docs/screenshots/{name}.png' for name in screenshot_names}
# Exact names and basic PNG structure are defense in depth. Review screenshot
# pixels separately: the index checker cannot detect private text in a picture.
def screenshot_ok(data):
    if not data.startswith(b'\x89PNG\r\n\x1a\n') or len(data) > 2_000_000:
        return False
    off, seen = 8, set()
    while off + 12 <= len(data):
        length = int.from_bytes(data[off:off + 4], 'big')
        kind = data[off + 4:off + 8]
        end = off + 12 + length
        if end > len(data) or kind not in {b'IHDR', b'IDAT', b'IEND', b'sRGB', b'gAMA', b'cHRM', b'pHYs'}:
            return False
        if kind == b'IEND':
            return end == len(data) and length == 0 and {b'IHDR', b'IDAT'} <= seen
        seen.add(kind)
        off = end
    return False


def main():
    errors = []
    rows = subprocess.check_output(['git', 'ls-files', '-z', '--stage']).split(b'\0')
    for row in filter(None, rows):
        meta, path = row.split(b'\t', 1)
        mode, ident, stage = meta.split()
        p = PurePosixPath(path.decode('utf-8', 'surrogateescape'))
        name = p.name.lower()
        if (mode in (b'120000', b'160000') or stage != b'0' or
            blocked_dirs.intersection(x.lower() for x in p.parts) or
            p.suffix.lower() in blocked_exts or
            (name.startswith('.env') and name != '.env.example') or
            name.startswith(('chat-live-', 'chat-sample-')) or
            name in {'admin-token', 'compose.windowless-clx.yaml'} or 'dpapi' in name):
            errors.append((p, 'local configuration, record, or unreviewed path'))
            continue
        data = subprocess.check_output(['git', 'cat-file', 'blob', ident.decode('ascii')])
        if p.as_posix() == 'scripts/check-release-privacy.py':
            continue
        if p.as_posix() in screenshot_paths:
            if not screenshot_ok(data):
                errors.append((p, 'screenshot is not a metadata-free documentation PNG'))
            continue
        if b'\0' in data:
            if p.as_posix() not in {'walter-icon.png', 'walter-icon-transparent.png', 'docs/art/Walter-mascot-character-sheet.png'}:
                errors.append((p, 'review this binary before publishing'))
            continue
        if (key_material.search(data) or private_site.search(data) or
                set(local_ip.findall(data)) - network_examples):
            errors.append((p, 'possible credential or private endpoint'))
    for path, why in errors:
        print(f'{path}: {why}', file=sys.stderr)
    if not errors:
        print('Release privacy checks passed.')
    return bool(errors)

if __name__ == '__main__':
    raise SystemExit(main())
