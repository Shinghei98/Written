"""Build the private Python 3.12 / x86-64 Lambda ZIP from local inputs only.

Run with the matching native venv: ../work/private-sol/venv/bin/python -I -B
aws/private_sol/package.py [--check]. --check validates without publishing.
"""
import argparse
import base64
import csv
import hashlib
import io
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile, TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "aws/private_sol"))
import local_counter

OUT = ROOT / "out/private-sol-release"
DEPS = OUT / "deps"
WORKER = OUT / "worker.zip"

# Reviewed transitive imports. Never collect a directory tree, local config,
# receipts, snapshots, replay inputs, or deployment definitions.
MODULES = {
    "aws/campus/profile": "source_question",
    "aws/experiments/nova": """
        adaptive_interview adaptive_plan anchor_observations anchor_reader anchor_vision automatic_evidence
        automatic_interview automatic_pipeline automatic_synthesis breadth_plan claim_graph claim_ranking
        comparative_selection conditional_deck connected_deck consolidated_plan discovery_deck dynamic_review interview_session portfolio_review
        evidence_index joint_columns pivotal_plan pivotal_rank hybrid_inventory hybrid_plan
        progressive_review sol_anchors sol_discovery sol_grant sol_observations source_deck
        speculative_interview staged_interview
    """,
    "semantic/src/written_ontology": """
        __init__ anchor_selection calendar_semantics export_adapter granularity graph healthkit
        interview_selection job_contracts mapping models normalize observation_rows public_names
        question_concepts recency safety scoring sol_calendar_context sol_contract sol_evidence
        sol_fitness sol_ical sol_local sol_personal sol_pipeline sol_questions sol_recall
        sol_standalone source_policy surfaces term_policy youtube
    """,
    "semantic/src/written_ontology/model_v0": "__init__ intake release scoring",
    "semantic/src/written_ontology/providers": "__init__ base static wikidata",
    "semantic/src/written_ontology/v1": """
        __init__ cards catalogue claims diagnosticity extraction links memory_terms scoring store subjects
    """,
    "tools": """
        direct_claims incremental_sol memory_lists music_catalogue music_dictionary music_works
        ontology_deck origin_evidence personality_reply prepare_internal_recall run_sol_analysis sol_wire sol_workload
    """,
}
RESOURCES = (
    "Written/Resources/memory-sections.json",
    "Written/Resources/personality-reply-boundary.json",
    "semantic/src/written_ontology/model_v0/weights-v0.1.json",
    "semantic/src/written_ontology/term_policy.json",
)
WORKER_CODE = ("aws/private_sol/engine.py", "aws/private_sol/handler.py",
               "aws/private_sol/local_counter.py")
COUNTER_WHEEL = "tiktoken-0.14.0-cp312-cp312-manylinux_2_28_x86_64.whl"
COUNTER_SHA = "7896eea257fe497a2b7134474d909156c6744ce8da35bce88011a960e008aa0d"
WHEELS = {
    "attrs": ("attr", "attrs"),
    "jsonschema": ("jsonschema",),
    "jsonschema_specifications": ("jsonschema_specifications",),
    "pillow": ("PIL", "pillow.libs"),
    "psycopg": ("psycopg",),
    "psycopg_binary": ("psycopg_binary", "psycopg_binary.libs"),
    "referencing": ("referencing",),
    "rpds_py": ("rpds",),
    "typing_extensions": ("typing_extensions.py",),
}
NATIVE = {"pillow", "psycopg_binary", "rpds_py"}
ENTRY = b'''from pathlib import Path
import sys

_root = Path(__file__).resolve().parent
sys.path[:0] = [str(_root / folder) for folder in (
    "aws/private_sol", ".", "tools", "semantic/src", "aws/campus",
    "aws/campus/inference", "aws/campus/profile", "aws/experiments/nova",
)]

def lambda_handler(event, context):
    import handler
    return handler.lambda_handler(event, context)
'''

# Never print a suspicious match or embed operational identifiers in code.
FORBIDDEN = re.compile(
    rb"/Users/|BEGIN [A-Z ]*PRIVATE KEY|https://[a-z0-9]+\.supabase\.co"
    rb"|\b(?:proj_|org-|sk-)[\w-]{15,}|\b(?:AKIA|ASIA)[A-Z0-9]{16}"
    rb"|\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b"
    rb"|arn:aws[^:\s]*:[^\s]*:\d{12}:",
    re.I,
)


def read(root, name):
    path = root / name
    if (not path.is_relative_to(root) or path.resolve() != path or not path.is_file()
            or path.relative_to(root).as_posix() != name or "\\" in name):
        raise ValueError("Missing or unsafe package member")
    data = path.read_bytes()
    if name.endswith(".py"):
        compile(data, name, "exec")
    return data


def sources(check):
    paths = [f"{folder}/{module}.py" for folder, names in MODULES.items()
             for module in names.split()]
    files = {"entry.py": ENTRY}
    for name in (*paths, *RESOURCES, *WORKER_CODE):
        if check and name in WORKER_CODE and not (ROOT / name).exists():
            continue
        data = read(ROOT, name)
        if FORBIDDEN.search(data):
            raise ValueError(f"Review identifier or secret in {name}")
        files[name] = data
    return files


def counter_files():
    """Ship only the reviewed native encoder, license and local public data."""
    root = "aws/private_sol/"
    folder = OUT / "counter-deps"
    wheel = local_counter.verified(folder / COUNTER_WHEEL, COUNTER_SHA)
    with ZipFile(io.BytesIO(wheel)) as bundle:
        binary = bundle.read("tiktoken/" + local_counter.LINUX)
        license = bundle.read("tiktoken-0.14.0.dist-info/licenses/LICENSE")
    if (hashlib.sha256(binary).hexdigest() != local_counter.HASHES[local_counter.LINUX]
            or binary[:6] != b"\x7fELF\x02\x01" or binary[18:20] != b">\0"):
        raise ValueError("Invalid Linux counter binary")
    return {
        root + local_counter.LINUX: binary,
        root + "LICENSE.tiktoken": license,
        root + "o200k_base.json": local_counter.verified(folder / "o200k_base.json", local_counter.CONFIG),
        root + "o200k_base.tiktoken": local_counter.verified(
            OUT / "token-cache" / local_counter.CACHE_KEY, local_counter.VOCABULARY),
    }


def stage_native_for_test(folder):
    if sys.platform == "darwin":
        native = local_counter.MAC
        data = local_counter.verified(OUT / "measure/runtime/tiktoken" / native, local_counter.HASHES[native])
        with (Path(folder) / "aws/private_sol" / native).open("xb") as handle:
            handle.write(data)


def wheels():
    """Only take runtime files with intact wheel RECORD hashes and sizes."""
    files = {}
    for package, roots in WHEELS.items():
        dist, = DEPS.glob(f"{package}-*.dist-info")
        record = read(DEPS, dist.name + "/RECORD").decode()
        native = False
        for name, digest, size in csv.reader(io.StringIO(record)):
            parts = Path(name).parts
            if not parts or any(p in {"tests", "test", "__pycache__"} for p in parts):
                continue
            shared = name.endswith(".so") or ".so." in name
            if parts[0] == dist.name:
                if not parts[1].startswith(("LICENSE", "licenses", "METADATA", "WHEEL")):
                    continue
            elif (parts[0] not in roots or parts[-1].startswith("test_")
                  or not (shared or name.endswith(".py")
                          or name.startswith("jsonschema_specifications/schemas/"))):
                continue
            data = read(DEPS, name)
            sha = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            if name in files or digest != "sha256=" + sha or str(len(data)) != size:
                raise ValueError(f"Invalid wheel contents for {package}")
            if shared:
                if (data[:6] != b"\x7fELF\x02\x01" or data[18:20] != b">\0"
                        or (".cpython-" in name and ".cpython-312-" not in name)):
                    raise ValueError(f"Expected x86-64 Linux Python 3.12 binary for {package}")
                native = True
            files[name] = data
        if (native != (package in NATIVE)
                or not set(roots) <= {name.split("/")[0] for name in files}):
            raise ValueError(f"Missing wheel files for {package}")
    return files


# Exercise only the ZIP's source and data in an empty, disconnected working
# directory with host-native builds of the same dependencies. Linux extensions
# cannot be executed by macOS. Do not invoke the handler or create a client.
SMOKE = """
import sys
from pathlib import Path
from importlib.metadata import version

root = Path.cwd()
opened = set()

def offline(event, args):
    if event.startswith(("socket.", "subprocess.", "os.system")):
        raise RuntimeError("External operation during Lambda import")
    if event == 'open' and isinstance(args[0], str):
        opened.add(Path(args[0]).absolute())

sys.addaudithook(offline)
sys.path.insert(0, str(root))
import entry
assert callable(entry.lambda_handler) and 'handler' not in sys.modules
if (root / "aws/private_sol/engine.py").exists():
    if (root / "aws/private_sol/handler.py").exists():
        import handler
        assert callable(handler.lambda_handler)
    import engine
    assert engine.local_counter.count('bird – 雪 <|endoftext|>'.encode()) == 11
    assert 'nova_provider' not in sys.modules and 'bedrock_provider' not in sys.modules
import connected_deck, conditional_deck, anchor_vision, progressive_review, anchor_reader
import comparative_selection, discovery_deck, adaptive_plan, consolidated_plan, breadth_plan
import pivotal_plan
import hybrid_plan
connected_deck._policy(True, comparative_selection.Revision.HYBRID)
assert hybrid_plan.pivotal_plan is pivotal_plan
connected_deck._policy(True, comparative_selection.Revision.PIVOTAL)
assert pivotal_plan.breadth is breadth_plan
from jsonschema import Draft202012Validator
# Non-scoped connections build the investigation schema lazily. Check
# this inside the extracted artifact, without the checkout on sys.path.
import direct_claims
Draft202012Validator.check_schema(direct_claims.schema())
import personality_reply
assert personality_reply.reply("A short reply.") == "A short reply."
for scoped in (True, False):
    Draft202012Validator.check_schema(discovery_deck.schema(scoped))
    Draft202012Validator.check_schema(adaptive_plan.schema(scoped))
    Draft202012Validator.check_schema(consolidated_plan.schema(scoped,3))
    Draft202012Validator.check_schema(breadth_plan.schema(scoped,3))
    Draft202012Validator.check_schema(comparative_selection.extend(conditional_deck.schema(scoped)))
from PIL import Image
import psycopg, rpds
assert Path(sys.modules['jsonschema'].__file__).is_relative_to(root)
assert psycopg.pq.__impl__ == 'binary'
assert Image.core.jpeglib_version
assert rpds.HashTrieMap({'a': 1})['a'] == 1
Draft202012Validator.check_schema({'type': 'object'})
for package in sys.argv[1:]:
    name, expected = package.split('=', 1)
    assert version(name) == expected
# Catch unnecessary project code and resources as well as missing ones.
for folder in ('aws', 'tools', 'semantic', 'Written', 'docs'):
    for path in (root / folder).rglob('*'):
        if path.is_file() and path.parent.name != 'private_sol' and path not in opened:
            raise ValueError(f'Unused package file {path.relative_to(root)}')
"""


def verify(archive, app, dependencies):
    expected = app | dependencies
    native = {root for package in NATIVE for root in WHEELS[package]}
    with ZipFile(archive) as zipfile, TemporaryDirectory() as folder:
        if zipfile.namelist() != sorted(expected):
            raise ValueError("Unexpected ZIP members")
        for name, data in expected.items():
            if zipfile.read(name) != data:
                raise ValueError("ZIP verification failed")
            # Keep native extensions and their metadata from the Mac venv.
            if name.split("/")[0] not in native and ".dist-info/" not in name:
                zipfile.extract(name, folder)
        versions = [name.split(".dist-info/")[0].replace("-", "=", 1)
                    for name in dependencies if name.endswith(".dist-info/WHEEL")]
        stage_native_for_test(folder)
        subprocess.run(
            [sys.executable, "-I", "-B", "-c", SMOKE, *versions], cwd=folder,
            env=dict(PATH=os.defpath, HOME=folder, AWS_EC2_METADATA_DISABLED="true",
                     AWS_EXECUTION_ENV="AWS_Lambda_python3.12", AWS_REGION="us-east-1"),
            check=True, timeout=60,
        )


def build(check=False):
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError("Build with the Python 3.12 native venv")
    app, dependencies = sources(check) | counter_files(), wheels()
    if app.keys() & dependencies.keys():
        raise ValueError("Dependency shadows application code")
    files = app | dependencies
    size = sum(map(len, files.values()))
    archive = io.BytesIO()
    with ZipFile(archive, "w") as z:
        for name, data in sorted(files.items()):
            item = ZipInfo(name)  # fixed timestamps for reproducible builds
            item.external_attr = 0o100644 << 16
            z.writestr(item, data, compress_type=ZIP_DEFLATED, compresslevel=6)
    verify(archive, app, dependencies)
    blob = archive.getvalue()
    if check:
        missing = sorted(set(WORKER_CODE) - app.keys())
        print("Checked without publishing. Missing worker modules:", missing)
    else:
        with NamedTemporaryFile(dir=OUT, delete_on_close=False) as tmp:
            tmp.write(blob)
            tmp.close()
            os.replace(tmp.name, WORKER)
        print(WORKER.relative_to(ROOT))
    print(f"{len(files)} files, {size} bytes unpacked, {len(blob)} bytes compressed")
    print("SHA256", hashlib.sha256(blob).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="validate only, allow pending worker modules")
    build(parser.parse_args().check)
