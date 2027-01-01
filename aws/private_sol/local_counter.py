"""Offline o200k_base counter for the private and student workers.

Use the pinned tiktoken 0.14.0 native encoder and its public vocabulary.
Published workers carry the encoder and checked data alongside this module.
"""
from base64 import b64decode
from functools import lru_cache
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
LOCAL = HERE.parents[1] / "out/private-sol-release"
CACHE_KEY = "fb374d419588a4632f3f557e76b4b70aebbca790"
VOCABULARY = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
CONFIG = "76dcec69fdd2d57bec555fe2967119b43bb43adb4904c29785717707182ad42f"
LINUX = "_tiktoken.cpython-312-x86_64-linux-gnu.so"
MAC = "_tiktoken.cpython-312-darwin.so"
HASHES = {
    LINUX: "889c237c20a61bb52155821a8184989920850905f2dc1716245fd222f498e8c5",
    MAC: "53533787cd22e02c0469e1423b54286334131b1549891636bbc6b545113cedb5",
}


def verified(path, expected):
    if path.resolve() != path or not path.is_file():
        raise ValueError("Missing offline counter resource")
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError("Unrecognized offline counter resource")
    return data


@lru_cache(maxsize=1)
def encoder():
    filename = MAC if sys.platform == "darwin" else LINUX
    if (HERE.parents[1] / "entry.py").exists() or (HERE / "o200k_base.tiktoken").is_file():
        native = HERE / filename
        config, vocabulary = HERE / "o200k_base.json", HERE / "o200k_base.tiktoken"
    else:
        native = LOCAL / "measure/runtime/tiktoken" / filename
        config = LOCAL / "counter-deps/o200k_base.json"
        vocabulary = LOCAL / "token-cache" / CACHE_KEY
    settings = json.loads(verified(config, CONFIG))
    data = verified(vocabulary, VOCABULARY)
    verified(native, HASHES[filename])
    spec = spec_from_file_location("_tiktoken", native)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    ranks = {b64decode(token, validate=True): int(rank)
             for token, rank in (line.split() for line in data.splitlines() if line)}
    return module.CoreBPE(ranks, settings["special_tokens"], settings["pat_str"])


def count(body):
    return len(encoder().encode_ordinary(body.decode("utf-8")))


if __name__ == "__main__":
    # Build-time export of the public tokenizer settings from a local wheel.
    # Only the data and native encoder are used by count(). Never overwrite a
    # cached artifact or fetch vocabulary during this bootstrap.
    from unittest.mock import patch
    sys.path.insert(0, str(LOCAL / "measure/runtime"))
    from tiktoken_ext import openai_public
    with patch.object(openai_public, "load_tiktoken_bpe", return_value={}):
        settings = openai_public.o200k_base()
    raw = json.dumps({k: settings[k] for k in ("pat_str", "special_tokens")},
                     sort_keys=True, separators=(",", ":")).encode()
    if sha256(raw).hexdigest() != CONFIG:
        raise ValueError("Unexpected o200k_base settings")
    with (LOCAL / "counter-deps/o200k_base.json").open("xb") as handle:
        handle.write(raw)
