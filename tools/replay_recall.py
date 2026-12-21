"""Check a frozen report and its saved responses without recreating or publishing it."""
from argparse import ArgumentParser
from pathlib import Path

from written_ontology.sol_recall import sha
from written_ontology.sol_recall_report import checked


def verify_archive(result):
    manifest = checked(result)
    responses = result/"responses"
    for relative, expected in manifest["responses"].items():
        src = responses/relative
        if (responses.is_symlink() or Path(relative).is_absolute() or ".." in Path(relative).parts
                or not src.resolve().is_relative_to(responses.resolve()) or sha(src) != expected):
            raise ValueError("Invalid archived response")
    if "questions_sha256" in manifest and sha(result/"questions.json") != manifest["questions_sha256"]:
        raise ValueError("Changed question archive")
    return len(manifest["responses"])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    count = verify_archive(parser.parse_args().result)
    print(f"Verified report and {count} archived responses.")
