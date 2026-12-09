"""Run only as the signed-in Windows desktop user, not as administrator."""
import argparse
import msvcrt
import time
from pathlib import Path
from browser import Browser
from host_browser import serve_one, prune


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--ipc', required=True, type=Path)
    parser.add_argument('--profile', required=True, type=Path)
    opts = parser.parse_args()
    root = opts.ipc.resolve()
    if not root.is_dir() or Path.home().resolve() not in root.parents:
        parser.error('The project-local mailbox must already exist')
    profile = opts.profile.resolve()
    permitted = (Path.home()/'AppData'/'Local'/'Walter').resolve()
    if profile.parent != permitted:
        parser.error('Only a dedicated profile under LocalAppData/Walter is allowed')
    permitted.mkdir(exist_ok=True)
    with (permitted/'chrome-helper.lock').open('a+b') as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        browser = Browser(root, profile=profile, chrome=True)
        cleanup_at = 0
        retry_at = 0
        try:
            while True:
                now = time.monotonic()
                if (not browser.page or browser.page.is_closed()) and now >= retry_at:
                    try:
                        browser.close()
                        browser.start()
                    except Exception:
                        browser.close()
                        retry_at = time.monotonic() + 12
                if now >= cleanup_at:
                    prune(root)
                    cleanup_at = now + 30
                if not serve_one(root, browser):
                    if browser.page and not browser.page.is_closed():
                        browser.page.wait_for_timeout(140)
                    else:
                        time.sleep(.20)
        finally:
            browser.close()


if __name__ == '__main__':
    main()
