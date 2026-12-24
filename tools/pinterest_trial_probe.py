#!/usr/bin/env python3
"""Check Pinterest Trial read access and print counts without saving API data."""

import collections
import getpass
import json
import os
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener


API = "https://api.pinterest.com/v5"


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        return None


def fetch(opener, token, path, route, requests):
    request = Request(f"{API}{path}", headers={
        "Accept": "application/json",
        "Authorization": f"Bearer {token}",
    })
    requests[route] += 1
    try:
        with opener.open(request, timeout=20) as response:
            payload = json.load(response)
    except HTTPError as error:
        raise ValueError(f"{route} returned HTTP {error.code}") from None
    except (URLError, TimeoutError, UnicodeError, json.JSONDecodeError):
        raise ValueError(f"{route} did not return a readable response") from None
    if not isinstance(payload, dict):
        raise ValueError(f"{route} returned an invalid response")
    return payload


def pages(opener, token, path, route, requests):
    query = {"page_size": 250}
    seen_bookmarks = set()
    while True:
        payload = fetch(opener, token, f"{path}?{urlencode(query)}", route, requests)
        if not isinstance(payload.get("items"), list):
            raise ValueError(f"{route} returned an invalid page")
        for item in payload["items"]:
            if not isinstance(item, dict) or not re.fullmatch(r"[0-9]{1,18}", str(item.get("id"))):
                raise ValueError(f"{route} returned an item without a valid ID")
            yield item
        bookmark = payload.get("bookmark")
        if bookmark is None or bookmark == "":
            return
        if not isinstance(bookmark, str) or bookmark in seen_bookmarks:
            raise ValueError(f"{route} returned an invalid or repeated bookmark")
        seen_bookmarks.add(bookmark)
        query["bookmark"] = bookmark


def probe(token, opener, *, excluded_username=None):
    requests = collections.Counter()
    account = {}
    boards = set()
    board_sections = set()
    memberships = set()
    pins = set()
    pins_with_parent = set()

    def count_pins(board_id, path, route):
        for pin in pages(opener, token, path, route, requests):
            pin_id = str(pin["id"])
            memberships.add((board_id, pin_id))
            pins.add(pin_id)
            if pin.get("parent_pin_id"):
                pins_with_parent.add(pin_id)

    error = None
    try:
        identity = fetch(opener, token, "/user_account", "user_account", requests)
        if not isinstance(identity.get("username"), str) or not identity["username"]:
            raise ValueError("user_account did not identify the token's Pinterest account")
        account = {key: identity.get(key) for key in (
            "username", "account_type", "business_name", "board_count", "pin_count"
        )}
        if account["username"] == excluded_username:
            raise ValueError("OAuth authorized Written's business account instead of the personal account")
        for board in pages(opener, token, "/boards", "boards", requests):
            boards.add(str(board["id"]))
        for board_id in sorted(boards):
            board_path = f"/boards/{board_id}"
            count_pins(board_id, f"{board_path}/pins", "board_pins")
            section_path = f"{board_path}/sections"
            for section in pages(opener, token, section_path, "sections", requests):
                section_id = str(section["id"])
                if (board_id, section_id) not in board_sections:
                    board_sections.add((board_id, section_id))
                    count_pins(board_id, f"{section_path}/{section_id}/pins", "section_pins")
    except ValueError as exc:
        error = str(exc)

    return {
        "complete": error is None,
        "error": error,
        "account": account,
        "boards": len(boards),
        "board_sections": len(board_sections),
        "board_pin_memberships": len(memberships),
        "unique_pin_ids": len(pins),
        "pin_ids_with_parent": len(pins_with_parent),
        "requests_by_endpoint": dict(requests),
    }


def main():
    token = os.environ.get("PINTEREST_ACCESS_TOKEN")
    if not token and sys.stdin.isatty():
        token = getpass.getpass("Pinterest access token (hidden): ")
    if not token or not re.fullmatch(r"[!-~]+", token.strip()):
        sys.exit("Provide a Pinterest access token through the hidden prompt or PINTEREST_ACCESS_TOKEN.")
    report = probe(token.strip(), build_opener(NoRedirects()))
    print(json.dumps(report, indent=2))
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    sys.exit(main())
