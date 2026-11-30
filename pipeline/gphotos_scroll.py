"""Scroll the owner's Google Photos library in a visible Chrome window and save review-size copies.

  python gphotos_scroll.py [--max N]

A separate Chrome profile (WORK/gphotos/profile) is used; the owner signs in to Google in that window
themselves (no credentials are handled here) and the session persists for re-runs. The script waits for the
photo grid, scrolls from newest to oldest, records each item (id, aria-label with date and type, thumbnail
URL) to WORK/gphotos/items.jsonl and downloads a 1440 px copy to WORK/gphotos/img/<id>.jpg. Re-running
resumes: known items and existing files are skipped. Videos are recorded but not downloaded.
"""
import argparse
import json
import re
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from config import WORK

G = WORK / 'gphotos'
IMG = G / 'img'
ITEMS = G / 'items.jsonl'

COLLECT_JS = r'''
() => [...document.querySelectorAll('a[href*="/photo/"]')].map(a => {
  const bg = [...a.querySelectorAll('div')].map(d => d.style.backgroundImage).find(b => b && b.includes('usercontent'));
  return { href: a.getAttribute('href'), aria: a.getAttribute('aria-label') || '', bg: bg || '' };
})
'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--max', type=int, default=0, help='stop after this many items (0 = whole library)')
    ap.add_argument('--cdp', default='', help='attach to a normal Chrome started with --remote-debugging-port (e.g. http://127.0.0.1:9222); '
                    'Google refuses sign-in in browsers launched with automation, so the owner signs in there first')
    a = ap.parse_args()
    IMG.mkdir(parents=True, exist_ok=True)
    seen = {}
    if ITEMS.exists():
        for line in ITEMS.read_text().splitlines():
            r = json.loads(line)
            seen[r['id']] = r
    out = ITEMS.open('a')
    with sync_playwright() as pw:
        if a.cdp:
            browser = pw.chromium.connect_over_cdp(a.cdp)
            ctx = browser.contexts[0]
            page = next((pg for pg in ctx.pages if 'photos.google.com' in pg.url), None) or ctx.new_page()
            if 'photos.google.com' not in page.url:
                page.goto('https://photos.google.com/')
        else:
            ctx = pw.chromium.launch_persistent_context(str(G / 'profile'), channel='chrome', headless=False,
                                                        viewport={'width': 1400, 'height': 1000})
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto('https://photos.google.com/')
        print('Waiting for the photo grid. Sign in to Google in the Chrome window if asked.', flush=True)
        for _ in range(900):  # up to 30 minutes for the owner to sign in; any open tab with the grid will do
            ready = [pg for pg in ctx.pages if pg.url.startswith('https://photos.google.com')
                     and pg.locator('a[href*="/photo/"]').count() > 0]
            if ready:
                page = ready[0]
                page.bring_to_front()
                break
            time.sleep(2)
        else:
            print('Timed out waiting for the photo grid.', flush=True)
            return
        print('Grid found; scrolling.', flush=True)
        idle, n_new, last_report = 0, 0, time.time()
        while idle < 25 and (not a.max or len(seen) < a.max):
            items = page.evaluate(COLLECT_JS)
            fresh = 0
            for it in items:
                m = re.search(r'/photo/([A-Za-z0-9_-]+)', it['href'] or '')
                if not m or m.group(1) in seen:
                    continue
                url = re.search(r'url\("?([^")]+)"?\)', it['bg'] or '')
                rec = {'id': m.group(1), 'aria': it['aria'], 'thumb': url.group(1) if url else '',
                       'video': it['aria'].lower().startswith('video')}
                seen[rec['id']] = rec
                out.write(json.dumps(rec) + '\n')
                fresh += 1
                n_new += 1
                if rec['thumb'] and not rec['video']:
                    f = IMG / f'{rec["id"]}.jpg'
                    if not f.exists():
                        base = rec['thumb'].split('=')[0]
                        try:
                            r = ctx.request.get(base + '=w1440-h1440-no?authuser=0', timeout=30000)
                            if r.ok:
                                f.write_bytes(r.body())
                        except Exception as e:  # keep scrolling; a later run retries missing files
                            print('download failed', rec['id'], e, flush=True)
            out.flush()
            idle = 0 if fresh else idle + 1
            page.mouse.wheel(0, 2500)
            time.sleep(0.8 if fresh else 1.6)
            if time.time() - last_report > 30:
                print(f'{len(seen):,} items ({n_new:,} new this run); latest: {(items[-1]["aria"] if items else "")[:70]}', flush=True)
                last_report = time.time()
        print(f'DONE: {len(seen):,} items, {sum(1 for p in IMG.glob("*.jpg")):,} images saved', flush=True)
        if not a.cdp:
            ctx.close()


if __name__ == '__main__':
    main()
