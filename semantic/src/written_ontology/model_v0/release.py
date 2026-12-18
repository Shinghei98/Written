"""Version and integrity check for the fixed, participant-independent ranking parameters."""

from pathlib import Path
from types import MappingProxyType

from .intake import read

VERSION = "written-model-v0.1"
WEIGHTS_FILE = Path(__file__).with_name("weights-v0.1.json")
WEIGHTS_SHA256 = "e1aa9ccaa2df00443abc96501abf16c29eb69ff3b3ed80649e12ccb8ef9f2e93"


def _readonly(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _readonly(item) for key, item in value.items()})
    return value


def load_weights(path=WEIGHTS_FILE):
    values = read(path, WEIGHTS_SHA256)
    if (
        values["schema"] != "written-ranking-weights-v1"
        or values["model_version"] != VERSION
    ):
        raise ValueError("Weight file does not match the model release")
    return _readonly(values)


WEIGHTS = load_weights()
