"""Export unambiguous style names from Written's existing public ontology, offline."""
from collections import defaultdict
import json
from pathlib import Path

from written_ontology.public_names import key


def styles(entries):
    names = defaultdict(set)
    for entry in entries:
        if entry["slice"] == "music_genres":
            for label, *_ in entry["labels"]:
                names[key(label)].add(entry["l"])
    return {alias: next(iter(options)) for alias, options in names.items() if len(options) == 1}


if __name__ == "__main__":
    tools = Path(__file__).resolve().parent
    source = tools.parent / "supabase/migrations/0346_the_recognised_headings_arrive.sql"
    entries = json.loads(source.read_text().split("$json$")[1])
    (tools / "music_style_aliases.json").write_text(
        json.dumps(styles(entries), ensure_ascii=False, sort_keys=True, indent=2) + "\n")
