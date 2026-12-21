"""Manage a private study from a checkout. Run with --help for commands."""

from __future__ import annotations

import argparse
import os
import sqlite3
from pathlib import Path

from ..model_v0.intake import read
from . import WAVES
from .example import example
from .pages import notebook, overview
from .results import receive, refresh
from .study import init, location, lock, prepare


def main(argv=None):
    os.umask(0o077)
    parser = argparse.ArgumentParser(
        description="Written Research v0.2 · offline operator"
    )
    sub = parser.add_subparsers(dest="action", required=True)

    def command(name, help_text):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("root", type=Path)
        return cmd

    command(
        "init", "Create a private research folder with separate blind description forms"
    )
    command("overview", "Refresh the study index and individual notebooks")
    cmd = command(
        "lock", "Freeze the reader, prompt, ranking and protocol for cases 21–30"
    )
    cmd.add_argument("--reader", required=True)
    cmd.add_argument("--prompt", required=True)
    cmd = command(
        "receive",
        "Import downloaded descriptions, reviews or interviews by participant and wave",
    )
    cmd.add_argument("files", type=Path, nargs="+")
    for name, message in [
        (
            "attach",
            "Copy a prior local v0.1 case for this participant without changing the original",
        ),
        ("prepare", "Rank a sealed single-person reader output using v0.1"),
        ("revisit", "Repeat the previous review without new observations"),
    ]:
        cmd = command(name, message)
        cmd.add_argument("number", type=int)
        if name != "revisit":
            cmd.add_argument("source", type=Path)
        if name != "attach":
            cmd.add_argument(
                "--wave",
                choices=WAVES[1:] if name == "revisit" else WAVES,
                required=name == "revisit",
                default="baseline",
            )
    demo = sub.add_parser(
        "example", help="Create a synthetic interview outside the study"
    )
    demo.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    if args.action == "example":
        try:
            example(args.file)
            print("Synthetic interview", args.file)
        except (OSError, ValueError) as err:
            parser.error(str(err))
        return
    root = args.root.resolve()
    try:
        if args.action == "init":
            init(root)
        else:
            location(root, 1, "baseline")
        if args.action == "lock":
            lock(root, args.reader, args.prompt)
        elif args.action in ("attach", "prepare", "revisit"):
            folder = prepare(
                root,
                args.number,
                getattr(args, "source", None),
                wave=getattr(args, "wave", "baseline"),
                operation=args.action,
            )
            refresh(folder)
            notebook(folder)
            print("Review", folder / "model/review.html")
        elif args.action == "receive":
            for file in args.files:
                folder = receive(root, read(file))
                notebook(folder)
                overview(root)
                print("Processed", folder)
                if (folder / "interview.html").exists():
                    print("Interview", folder / "interview.html")
        elif args.action == "overview":
            for journal in root.glob("DATA-*/*/responses.sqlite3"):
                folder = journal.parent
                notebook(folder)
        overview(root)
        print("Private study", root / "index.html")
    except (OSError, TypeError, KeyError, ValueError, sqlite3.Error) as err:
        parser.error(str(err))


if __name__ == "__main__":
    main()
