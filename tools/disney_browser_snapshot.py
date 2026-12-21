#!/usr/bin/env python3
"""Save a partial Disney+ or Hulu snapshot from a selected profile’s visible activity."""

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from time import monotonic, sleep
from urllib.parse import urlencode, urlsplit


DISNEY = "https://www.disneyplus.com"
HOME_PATHS = ("/home", "/browse")
WATCHLIST_PATH = "/browse/watchlist"
VIEWING_SECTIONS = ("Continue Watching", "Watch Again")
CONTENT_PATH = re.compile(r"^/(?:browse/entity-|series/|movies?/|play/|video/)[\w/.-]+$")
HULU_COLLECTION = re.compile(r"^/hub/home/collection/[A-Za-z0-9_-]+$")


@dataclass(frozen=True)
class Provider:
    source: str
    label: str
    origin: str
    login: str
    home_paths: tuple
    saved_path: str
    content_path: re.Pattern
    profile_selector: str


DISNEY_PLUS = Provider("disney_plus", "Disney+", DISNEY, DISNEY + "/login", HOME_PATHS,
                       WATCHLIST_PATH, CONTENT_PATH, "#active-profile")
HULU_ORIGIN = "https://www.hulu.com"
HULU = Provider("hulu", "Hulu", HULU_ORIGIN,
                "https://auth.hulu.com/web/login?" + urlencode({"next": HULU_ORIGIN + "/hub/home"}),
                ("/hub/home",), "/my-stuff", re.compile(r"^/(?:series|movie|network|watch)/[\w/.-]+$"),
                'a[href="/my-stuff"]:visible,a[href="https://www.hulu.com/my-stuff"]:visible')
PROVIDERS = {provider.source: provider for provider in (DISNEY_PLUS, HULU)}

# Read rendered cards and their labels. Keep the browser's cookies, storage,
# forms and request data out of the snapshot.
READ_COLLECTIONS = r"""(request) => {
    const [expectedPath, advance, source] = Array.isArray(request) ? request : [request, false];
    const hulu = source === 'hulu';
    const hosts = hulu ? ['www.hulu.com', 'hulu.com'] : ['www.disneyplus.com', 'disneyplus.com'];
    const path = location.pathname.replace(/\/$/, '');
    if (location.protocol !== 'https:' || location.port || !hosts.includes(location.hostname)
        || path !== expectedPath) return null;
    const savedPath = hulu ? '/my-stuff' : '/browse/watchlist';
    const huluCollection = /^\/hub\/home\/collection\/[A-Za-z0-9_-]+$/;
    const headings = 'h1,h2,h3,h4,[role=heading]';
    const visible = element => element.getClientRects().length > 0
        && getComputedStyle(element).visibility === 'visible';
    const label = element => (element?.innerText || element?.getAttribute('aria-label') || '').trim();
    const cleanTitle = value => value?.replace(/\s*Select for details on this title\.?\s*$/i, '').trim();
    const titleFor = link => [hulu ? label(link).split('\n')[0] : label(link), link.querySelector('img[alt]')?.alt, link.title]
        .map(value => cleanTitle(value)?.replace(/^Cover art for (.+)\.$/i, '$1'))
        .find(value => value && !/^(play|watch|details|more info)$/i.test(value));
    const content = hulu ? /^\/(?:series|movie|network|watch)\// : /^\/(?:browse\/entity-|series\/|movies?\/|play\/|video\/)/;
    function linksIn(root) {
        const links = [...root.querySelectorAll('a[href]')];
        if (root.matches('a[href]')) links.unshift(root);
        return links.filter(link => link.origin === location.origin && content.test(link.pathname) && visible(link));
    }
    const rows = [];
    const sections = [];
    let collectionPath;

    function readCards(root, section) {
        const cards = new Map();
        for (const link of linksIn(root)) {
            const wrapper = link.closest(hulu ? '[data-testid*=tile],[data-testid*=card],li,article' :
                '[data-testid=cw-set-item-wrapper],[data-testid=set-item],li,article');
            const parent = link.parentElement;
            const card = wrapper && root.contains(wrapper) ? wrapper :
                hulu && parent && root.contains(parent) && linksIn(parent).length === 1 ? parent : link;
            if (!cards.has(card)) cards.set(card, []);
            cards.get(card).push(link);
        }
        for (const [card, links] of cards) {
            const named = links.find(link => titleFor(link));
            const playable = link => link.pathname.startsWith(hulu ? '/watch/' : '/play/');
            const playback = links.find(playable);
            const contentLink = links.find(link => !playable(link));
            const destination = path === savedPath ? contentLink || named || playback : playback || contentLink || named;
            const metadata = card.querySelector('[data-testid=cw-set-item-metadata]');
            const text = visible(metadata || card) ? (metadata?.innerText || (hulu ? card.innerText : '') || '') : '';
            const lines = text.split(/\n/).map(s => s.trim()).filter(Boolean);
            const episode = lines.find(line => /^S\d+(?::|\s+)E\d+/i.test(line));
            const remaining = lines.find(line => /remaining$/i.test(line));
            const title = cleanTitle(lines.find(line => line !== episode && line !== remaining
                && !/^(play|watch|details|more info|remove)$/i.test(line))) || (named && titleFor(named));
            if (!title || !destination) continue;
            const meter = card.querySelector('progress[value]');
            let progress = meter && visible(meter) && meter.max > 0 ? 100 * meter.value / meter.max : undefined;
            if (hulu && progress === undefined) {
                for (const node of [card, ...card.querySelectorAll('[alt],[aria-label],[aria-valuetext]')].filter(visible)) {
                    const announcement = ['alt', 'aria-label', 'aria-valuetext'].map(key => node.getAttribute(key) || '').join(' ');
                    const percent = announcement.match(/\b(\d+(?:\.\d+)?)%\s*(?:progressed|watched|complete)\b/i);
                    if (percent) { progress = Number(percent[1]); break; }
                }
            }
            if (hulu && path === savedPath) {
                rows.push({section, title, href: destination.pathname, detail: text.trim()});
                continue;
            }
            rows.push({section, title, href: destination.pathname, episode, remaining, progress});
        }
    }

    let emptyWatchlist = false;
    if (path === savedPath) {
        const main = document.querySelector('main,[role=main]') || document.body;
        const savedLabel = hulu ? 'My Stuff' : 'Watchlist';
        const foundHeading = [...main.querySelectorAll(headings)]
            .some(node => visible(node) && label(node).toLowerCase() === savedLabel.toLowerCase());
        emptyWatchlist = hulu ? /my stuff(?: is|’s|'s) empty/i.test(main.innerText || '') :
            /(?:watchlist is empty|nothing on your watchlist|haven.t added anything to your watchlist)/i.test(main.innerText || '');
        const cards = [...main.querySelectorAll(hulu ? '[data-testid=my-stuff-tile]' : '[data-testid=set-item]')].filter(visible);
        if (foundHeading || cards.length || emptyWatchlist) {
            sections.push(savedLabel);
            for (const card of cards) {
                const heading = hulu && card.closest('[data-testid=my-stuff-tiles]')?.parentElement?.querySelector('h2');
                const section = heading && visible(heading) ? label(heading) || savedLabel : savedLabel;
                if (!sections.includes(section)) sections.push(section);
                readCards(card, section);
            }
        }
    } else if (hulu && huluCollection.test(path)) {
        const collection = document.querySelector('[data-testid=l2-content]');
        const title = [...document.querySelectorAll(headings)]
            .some(node => visible(node) && label(node).toLowerCase() === 'continue watching');
        if (collection && visible(collection) && title) {
            sections.push('Continue Watching');
            readCards(collection, 'Continue Watching');
        }
    } else {
        const allowed = new Map([['continue watching', 'Continue Watching'], ['watch again', 'Watch Again']]);
        if (hulu) allowed.set('keep watching', 'Keep Watching');
        for (const heading of document.querySelectorAll(headings)) {
            const section = allowed.get(label(heading).toLowerCase());
            if (!section || !visible(heading)) continue;
            sections.push(section);
            const discover = hulu && section === 'Continue Watching';
            let read = false;
            for (let root = heading.parentElement; root && !root.matches('body,main,[role=main]'); root = root.parentElement) {
                const otherHeading = [...root.querySelectorAll(headings)]
                    .some(node => node !== heading && visible(node) && label(node) !== label(heading));
                if (otherHeading) break;
                if (discover && !collectionPath) {
                    const viewAll = [...root.querySelectorAll('a[data-testid=viewAllLink]')].find(link =>
                        visible(link) && /^view all$/i.test(label(link)) && link.origin === location.origin
                        && huluCollection.test(link.pathname));
                    if (viewAll) collectionPath = viewAll.pathname;
                }
                if (!read && linksIn(root).length) {
                    readCards(root, section);
                    read = true;
                }
                if (read && (!discover || collectionPath)) break;
            }
        }
    }
    let viewport;
    if (advance) {
        const scroller = document.scrollingElement;
        if (scroller && scroller.clientHeight > 0) {
            const {scrollTop: top, scrollHeight: height, clientHeight: extent} = scroller;
            viewport = {top, height, extent};
            if (top + extent < height - 2) {
                scroller.scrollBy({top: Math.max(1, Math.floor(extent * 0.85)), behavior: 'instant'});
            }
        }
    }
    return {sections, rows, emptyWatchlist, viewport, collectionPath};
}"""


def route(url, provider=DISNEY_PLUS):
    parts = urlsplit(url)
    host = urlsplit(provider.origin).netloc
    if parts.scheme == "https" and parts.netloc in (host, host.removeprefix("www.")):
        return parts.path.rstrip("/")
    return None


def normalize_page(path, evidence, provider=DISNEY_PLUS):
    saved = path == provider.saved_path
    hulu = provider.source == "hulu"
    observed = evidence.get("sections", [])
    if saved and hulu:
        present = list(dict.fromkeys(observed))
    else:
        sections = ("Watchlist",) if saved else VIEWING_SECTIONS + (("Keep Watching",) if hulu else ())
        present = [section for section in sections if section in observed]
    viewing = {}
    watchlist = {}
    for row in evidence.get("rows", []):
        section = row.get("section")
        href = row.get("href", "")
        title = row.get("title", "").strip()
        if section not in present or not title or not provider.content_path.fullmatch(href):
            continue
        url = provider.origin + href
        if saved:
            placement = {"id": href, "title": title, "url": url}
            if hulu:
                placement.update(category=section, detail=row.get("detail", ""))
            watchlist.setdefault((section, href) if hulu else href, placement)
            continue
        item = {"title": title, "href": url, "from": path, "section": section}
        for field in ("episode", "remaining"):
            if isinstance(row.get(field), str) and row[field].strip():
                item[field] = row[field].strip()
        progress = row.get("progress")
        if type(progress) in (float, int) and 0 <= progress <= 100:
            item["progress"] = progress
        viewing.setdefault((section, href), item)
    covered = bool(viewing or watchlist or (saved and evidence.get("emptyWatchlist") is True))
    return {"path": path, "covered": covered, "sections": present,
            "items": list(viewing.values()), "watchlist": list(watchlist.values())}


def read_page(page, path, provider=DISNEY_PLUS):
    if path in provider.home_paths or (provider.source == "hulu" and HULU_COLLECTION.fullmatch(path)):
        return scan_viewing(page, path, provider)
    deadline = monotonic() + 8
    while True:
        request = [path, False, provider.source] if provider.source == "hulu" else path
        snapshot = normalize_page(path, page.evaluate(READ_COLLECTIONS, request) or {}, provider)
        if snapshot["covered"] or monotonic() >= deadline:
            return snapshot
        sleep(0.25)


def scan_viewing(page, path, provider):
    # Keep cards already seen when the browser replaces a row higher on the page.
    started = monotonic()
    sections = set()
    rows = {}
    bottom = None
    collection_path = None
    request = [path, True, provider.source]
    while True:
        evidence = page.evaluate(READ_COLLECTIONS, request) or {}
        sections.update(evidence.get("sections", []))
        for row in evidence.get("rows", []):
            rows.setdefault((row["section"], row["href"]), row)
        displayed_collection = evidence.get("collectionPath")
        if provider.source == "hulu" and displayed_collection and HULU_COLLECTION.fullmatch(displayed_collection):
            collection_path = displayed_collection

        now = monotonic()
        viewport = evidence.get("viewport")
        if viewport and viewport["top"] + viewport["extent"] >= viewport["height"] - 2:
            observation = (viewport["top"], viewport["extent"], viewport["height"], len(sections), len(rows))
            if bottom is None or observation != bottom[0]:
                bottom = (observation, now)
            elif now - bottom[1] >= 1.5 and (rows or now - started >= 4):
                break
        else:
            bottom = None
        if now - started >= 25:
            break
        sleep(0.25)
    snapshot = normalize_page(path, {"sections": sections, "rows": rows.values()}, provider)
    if collection_path:
        snapshot["collection_path"] = collection_path
    return snapshot


def make_snapshot(pages, provider=DISNEY_PLUS):
    shortfalls = [{"endpoint": "viewing_history", "reason": "Only visible activity collections were read",
                   "data_types": ["viewing"]}]
    for page in pages:
        if not page["covered"]:
            is_watchlist = page["path"] == provider.saved_path
            shortfalls.append({"endpoint": page["path"], "reason": "Could not verify a visible collection",
                               "data_types": ["watchlist" if is_watchlist else "viewing"]})
    provider_slug = "disney" if provider.source == "disney_plus" else provider.source
    return {"schema": f"written-{provider_slug}-browser-snapshot-v1", "source": provider.source,
            "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "coverage": "partial", "history_scope": "visible_activity_collections",
            "pages": pages, "shortfalls": shortfalls}


def selected_profile_page(context, browser_error, wait_for_home, provider=DISNEY_PLUS):
    prompt = f"Sign in to {provider.label} in Chrome, select one profile, and open Home."
    if not wait_for_home:
        input(prompt + " Press Enter here when ready. ")
    else:
        print(prompt + " The snapshot starts when that profile’s Home opens.", file=sys.stderr, flush=True)
    deadline = monotonic() + (360 if wait_for_home else 0)
    while True:
        for tab in reversed(context.pages):
            if route(tab.url, provider) not in provider.home_paths:
                continue
            try:
                if not wait_for_home or tab.locator(provider.profile_selector).first.is_visible():
                    return tab
            except browser_error:
                continue
        if not context.pages or monotonic() >= deadline:
            raise RuntimeError(f"A selected {provider.label} profile’s Home didn’t open in the isolated Chrome window.")
        sleep(0.25)


def capture(playwright, browser_error, wait_for_home, provider=DISNEY_PLUS):
    browser = playwright.chromium.launch(channel="chrome", headless=False)
    context = browser.new_context()
    try:
        page = context.new_page()
        page.goto(provider.login, wait_until="domcontentloaded")
        page = selected_profile_page(context, browser_error, wait_for_home, provider)
        home = read_page(page, route(page.url, provider), provider)
        collection_path = home.pop("collection_path", None)
        if provider.source == "hulu" and collection_path and HULU_COLLECTION.fullmatch(collection_path):
            try:
                page.goto(provider.origin + collection_path, wait_until="domcontentloaded", timeout=12000)
                collection = read_page(page, collection_path, provider)
                if collection["covered"]:
                    home = collection
            except browser_error:
                pass  # The scoped Home collection stays available as a fallback.
        try:
            page.goto(provider.origin + provider.saved_path, wait_until="domcontentloaded", timeout=12000)
            watchlist = read_page(page, provider.saved_path, provider)
        except browser_error:
            watchlist = normalize_page(provider.saved_path, {}, provider)
        return make_snapshot([home, watchlist], provider)
    finally:
        context.close()
        browser.close()


def save_snapshot(path, snapshot):
    handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".written-streaming-", delete=False)
    temporary_path = Path(handle.name)
    try:
        with handle as output:
            json.dump(snapshot, output, ensure_ascii=False, indent=2)
            output.write("\n")
        os.link(temporary_path, path)
    finally:
        temporary_path.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Path for a new, private JSON file")
    parser.add_argument("--provider", choices=PROVIDERS, default=DISNEY_PLUS.source)
    parser.add_argument("--wait-for-home", action="store_true", help="Start after the selected profile’s Home opens")
    args = parser.parse_args()
    provider = PROVIDERS[args.provider]
    if args.output.exists():
        parser.exit(1, "Choose a new output path.\n")
    try:
        from playwright.sync_api import Error as BrowserError, sync_playwright
    except ImportError:
        parser.exit(1, "The pilot requires Python Playwright and desktop Google Chrome. Install Playwright in a separate environment before running it.\n")
    try:
        with sync_playwright() as playwright:
            snapshot = capture(playwright, BrowserError, args.wait_for_home, provider)
        save_snapshot(args.output, snapshot)
    except (EOFError, KeyboardInterrupt):
        parser.exit(1, f"{provider.label} snapshot cancelled.\n")
    except BrowserError:
        parser.exit(1, f"Could not open or read {provider.label} in desktop Google Chrome.\n")
    except RuntimeError as error:
        parser.exit(1, f"{error}\n")
    except OSError as error:
        parser.exit(1, f"Could not save the {provider.label} snapshot. {error}\n")
    print(f"Saved partial {provider.label} snapshot to {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
