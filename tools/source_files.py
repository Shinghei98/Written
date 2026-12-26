"""Owner-bound storage snapshots and verified photo downloads for the private Mac worker.

Use the worker's owner binding and repeatable-read sessions. Never enqueue,
seal or publish from here. The final job always gets a fresh all-source export.
"""
from __future__ import annotations

from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
import hmac
from io import BytesIO
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from threading import Lock
from time import monotonic

import export_internal_recall as ex
from photo_verification import CutoffFiles, Snapshot, SnapshotReads
from private_storage import OBJECT_LIMIT, StorageFailure, check_manifest_page, is_manifest_page, manifest_pages
from prepare_internal_recall import PHOTO_VISIBILITY, _bytes, visible_photos
from written_ontology.sol_pipeline import _json
from written_ontology.sol_recall import DIRECT


MANIFEST = "manifest.json"
_MANIFEST_LOAD = Lock()
PHOTO_WORKERS = 24
PHOTO_CHECK_INTERVAL = 12
PHOTO_MAX_STALENESS = 20


def _require(ok):
    if not ok:
        raise ex.Refused("Source is not current for private preparation.")


def _permitted(row):
    for entry in (row, ex._extra(row)):
        if any(str(entry.get(k, "")).strip().lower() in {"expired", "denied"}
               for k in ("status", "connection_status")):
            return False
        if entry.get("expires_at"):
            try:
                if datetime.fromisoformat(entry["expires_at"]) <= datetime.now(timezone.utc):
                    return False
            except (TypeError, ValueError):
                return False
    return True


def _digest(value):
    return sha256(_json(value).encode()).hexdigest()


HISTORICAL_READERS = ("calendar-duty", "music-evidence-only", "full-personality-report", "global-investigation-v4", "global-investigation-v3", "global-investigation-v2",
                      "global-investigation-v1", "direct-evidence-v3", "direct-evidence-v2")


def job_folder(root, job, *, historical=False):
    # Pending jobs can resume only within the same reader generation.
    # Prior folders are read solely to explain signed historical swipes.
    scope = [PHOTO_VISIBILITY, job]
    if historical == "v8":
        scope.append("direct-v8-compact-1")
    elif historical == "calendar-duty":
        scope.extend(("global-investigation-v4", "full-personality-report", "written-cards-14", historical))
    elif historical == "music-evidence-only":
        scope.extend(("global-investigation-v4", "full-personality-report", "written-cards-14"))
    elif historical == "full-personality-report":
        scope.extend(("global-investigation-v4", historical))
    elif historical in HISTORICAL_READERS:
        scope.append(historical)
    elif not historical:
        from written_ontology.v1.cards import POLICY
        scope.extend((DIRECT, "full-personality-report", POLICY, "calendar-duty"))
    return root / ("run-" + _digest(scope))


def _object_key(project, name, version):
    _require(version and version[0] and version[1] > 0)
    scope = [project.project, str(project.owner), name, version]
    if ex._photo_name(name):
        # Older JPEG files could be signed before their live check completed.
        scope.insert(0, "written-verified-photo-v2")
    return _digest(scope)


def _filename(project, key, digest):
    """Bind the exact private bytes to this project, owner, name and Storage version."""
    tag = hmac.new(project.cache_secret, (key + digest).encode(), sha256).hexdigest()
    return key + "-" + tag


def _cached(project, path, key, checksum=None):
    if not path or path.is_symlink() or not path.is_file():
        return False
    digest = sha256(_bytes(path)).hexdigest()
    if checksum is not None and checksum != digest:
        return False
    expected = _filename(project, key, digest)
    return hmac.compare_digest(path.name, expected)


def _cached_control(project, version, name):
    folder = project.cache_root / "control" / name
    _require(not folder.parent.is_symlink() and not folder.is_symlink())
    key = _object_key(project, name, version)
    for path in folder.glob(key + "-*"):
        if _cached(project, path, key):
            return path
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return None


def _store_control(project, version, name, path):
    folder = project.cache_root / "control" / name
    key = _object_key(project, name, version)
    data = _bytes(path)
    _require(len(data) == version[1])
    target = folder / _filename(project, key, sha256(data).hexdigest())
    path.replace(target)
    for old in folder.iterdir():
        if old != target and re.fullmatch("[0-9a-f]{64}-[0-9a-f]{64}", old.name):
            old.unlink(missing_ok=True)
    return target


def read_control(project, inventory, path, name):
    """The analysis request already supplied the frozen manifest, including an empty one."""
    if name == MANIFEST and isinstance(inventory, CutoffFiles):
        ex._save(path, inventory.manifest)
    else:
        project.download(path, name)


def _control(project, inventory, name):
    """An unchanged, versioned marker can be reused across independent uploads."""
    version = inventory.get(name)
    cached = _cached_control(project, version, name)
    if cached:
        return cached
    folder = project.cache_root / "control" / name
    with TemporaryDirectory(dir=folder) as temp:
        path = Path(temp) / name
        read_control(project, inventory, path, name)
        # Bind the bytes to a version using a fresh transaction after download.
        with project.connection() as db:
            inventory_for = (getattr(project, "control_files", project.files)
                             if name in {ex.IMPORT, ex.DECISION} else project.files)
            _require(inventory_for(db).get(name) == version)
        return _store_control(project, version, name, path)


def _manifest_controls(project, inventory, root_raw):
    """Stage only pages selected by this owner's verified index.

    Multiple readers can arrive together. Reuse committed pages and check
    the root and every dependency in one fresh snapshot after a batch GET.
    """
    names = manifest_pages(root_raw)
    if not names:
        return {}
    index = json.loads(root_raw)
    ex._owner(index, project.owner, required=False)
    _require(index.get("visibility") == PHOTO_VISIBILITY and ex._active(index)
             and ex._active(ex._extra(index)) and _permitted(index))
    with _MANIFEST_LOAD:
        paths, missing = {}, []
        for name in names:
            version = inventory.get(name)
            _require(version and version[0] and 0 < version[1] <= OBJECT_LIMIT)
            path = _cached_control(project, version, name)
            if path:
                paths[name] = path
            else:
                missing.append(name)
        if missing:
            with TemporaryDirectory(dir=project.cache_root) as temp:
                def download(name):
                    path = Path(temp) / name
                    try:
                        project.download(path, name)
                    except StorageFailure as exc:
                        raise ex.Refused("Photo manifest page unavailable.") from exc
                    raw = _bytes(path)
                    _require(len(raw) == inventory[name][1])
                    check_manifest_page(name, raw)

                with ThreadPoolExecutor(max_workers=min(6, len(missing))) as pool:
                    list(pool.map(download, missing))
                verifier = getattr(project, "verifier", None)
                if verifier is not None:
                    fresh = verifier.read()
                    _require(fresh.eligible)
                    latest = fresh.files
                else:
                    with project.connection() as db:
                        latest = project.files(db)
                _require(all(latest.get(n) == inventory.get(n)
                             for n in (ex.IMPORT, ex.DECISION, MANIFEST, *names)))
                for name in missing:
                    paths[name] = _store_control(project, inventory[name], name, Path(temp) / name)
        return paths


def _control_versions(snapshot):
    names = {ex.IMPORT, ex.DECISION}
    if any(c["source"] == "photos" and ex._active(c) and ex._active(ex._extra(c))
           and _permitted(c) for c in snapshot.links):
        names.add(MANIFEST)
    return {k: snapshot.files[k] for k in names if k in snapshot.files}


def _load_controls(project, snapshot, timings):
    # A single live snapshot after the parallel GETs binds all marker bytes
    # to their versions. An intervening rewrite requires a fresh read.
    for _ in range(3):
        _require(snapshot.eligible)
        if ex.IMPORT not in snapshot.files:
            return snapshot
        versions = _control_versions(snapshot)
        paths = {n: _cached_control(project, v, n) for n, v in versions.items()}
        missing = [n for n, path in paths.items() if not path]
        if not missing:
            snapshot.controls = paths
            return snapshot
        with TemporaryDirectory(dir=project.cache_root) as temp:
            before = monotonic()
            with ThreadPoolExecutor(max_workers=3) as pool:
                list(pool.map(lambda n: read_control(project, snapshot.files, Path(temp)/n, n), missing))
            if timings is not None:
                timings["control_get_s"] = timings.get("control_get_s", 0) + monotonic() - before
            snapshot = project.verifier.read()
            _require(snapshot.eligible)
            if versions != _control_versions(snapshot):
                continue
            for name in missing:
                paths[name] = _store_control(project, versions[name], name, Path(temp)/name)
            snapshot.controls = paths
            return snapshot
    raise ex.Refused("Source controls changed repeatedly.")


@contextmanager
def _source_snapshot(project, *, timings=None):
    verifier = getattr(project, "verifier", None)
    if verifier is None:
        with project.connection() as db:
            yield db
        return
    if not verifier.connections:
        before = monotonic()
        with ThreadPoolExecutor(max_workers=1) as pool:
            login = pool.submit(project.storage.prepare_login)
            snapshot = verifier.read()
            login.result()
        if timings is not None:
            timings["initial_snapshot_and_login_s"] = monotonic() - before
    else:
        snapshot = verifier.read()
    yield _load_controls(project, snapshot, timings)


def _view(project, Live, db, *, photos=None):
    """Restrict a manual verification or download benchmark to its authorized inventory."""
    if isinstance(db, Snapshot):
        class Metadata(SnapshotReads, Live):
            pass
        Live = Metadata

    class View(Live):
        def storage(self, owner, name):
            _require(owner == project.owner)
            if name in {ex.IMPORT, ex.DECISION, MANIFEST}:
                self.local[name] = (db.controls[name] if isinstance(db, Snapshot)
                                    else _control(project, self.inventory, name))
            if name == MANIFEST and not self.photo_cutoff:
                self.local.update(_manifest_controls(project, self.inventory, _bytes(self.local[name])))
            raw = super().storage(owner, name)
            if name == ex.DECISION:
                _require(_permitted(json.loads(raw)))
            return raw

        def image_names(self, owner):
            _require(owner == project.owner and photos is not None)
            _require(all(self.inventory.get(k) == v for k, v in photos.items()))
            return set(photos)

        def records(self, owner, source, kinds):
            rows = super().records(owner, source, kinds)
            # Preserve a blocked parent calendar's veto over its children.
            return [r if _permitted(r) else dict(r, excluded=True) for r in rows
                    if source != "youtube" or r.get("collected_at")]

        def current_x_pages(self, owner):
            return [dict(page, items=[r for r in page.get("items") or [] if _permitted(r)])
                    for page in super().current_x_pages(owner) if _permitted(page)]

        def superseded_preset(self, owner):
            version = super().superseded_preset(owner)
            if version:
                links = self.connections(owner, {"chatgpt"})
                _require(len(links) == 1 and _permitted(links[0])
                         and len(ex._summaries(self, owner, "chatgpt")) == 1)
            return version

    if isinstance(db, Snapshot):
        inventory = db.files
    else:
        inventory = project.files(db)
    return View(project, db, inventory, project.cache_root / "control")


def _manifest(view, owner):
    if not hasattr(view, "_photo_manifest"):
        root = json.loads(view.storage(owner, MANIFEST))
        rows = visible_photos(root, internal=True)
        view._raw_photo_manifest = root
        view._photo_manifest = dict(root, photos=rows)
    return view._photo_manifest


def _images(view, owner):
    if MANIFEST not in view.inventory:
        return {}
    manifest = _manifest(view, owner)
    ex._owner(manifest, owner, required=False)
    _require(ex._active(manifest) and ex._active(ex._extra(manifest)) and _permitted(manifest)
             and isinstance(manifest["photos"], list))
    # Do not download any image until all requested entries have passed the
    # source checks. The exporter also verifies checksums and JPEG format.
    names = set()
    for row in manifest["photos"]:
        ex._owner(row, owner, required=False)
        name = row["file"]
        _require(ex._photo_name(name) and name not in names and row["kind"] in ex.ACTIONS
                 and ex._active(row) and ex._active(ex._extra(row)) and _permitted(row))
        names.add(name)
    return {k: view.inventory[k] for k in names if k in view.inventory and view.inventory[k][0]}


def photo_inventory(project, Live, *, timings=None):
    """Read the complete visible inventory for the download-only benchmark."""
    with _source_snapshot(project, timings=timings) as db:
        view = _view(project, Live, db)
        _require(ex.IMPORT in view.inventory and MANIFEST in view.inventory)
        raw, links, _, preset = ex._state(view, project.owner, {"photos"}, private_sol=True)
        _require(json.loads(raw)["schema"] == ex.IMPORT_SCHEMA
                 and len(links) == 1 and _permitted(links[0]))
        images = _images(view, project.owner)
        manifest = _manifest(view, project.owner)
        rows = manifest["photos"]
        _require(images and not manifest.get("photos_still_to_upload") and len(rows) == len(images))
        original = view._raw_photo_manifest.copy()
        original.pop("written_at", None)
        revision = _digest([project.project, str(project.owner), sha256(raw).hexdigest(),
                            preset, links, original, images])
        checksums = {r["file"]: r["sha256"] for r in rows if "sha256" in r}
        return revision, images, checksums


def reusable_photos(project, files, *, checksums=None):
    """Yield only authenticated, verified JPEGs for identical owner and Storage versions."""
    _require(not (project.cache_root / "photos").is_symlink())
    saved = {p.name[:64]: p for p in (project.cache_root / "photos").glob("*-*")
             if re.fullmatch("[0-9a-f]{64}-[0-9a-f]{64}", p.name)}
    for name, version in files.items():
        if ex._photo_name(name) and version[0]:
            key = _object_key(project, name, version)
            path = saved.get(key)
            if _cached(project, path, key, (checksums or {}).get(name)):
                yield name, path


class PhotoDownloadError(ex.Refused):
    """Counts only. Storage errors may contain private paths or tokens."""
    def __init__(self, failed, completed):
        super().__init__(f"Private photo downloads failed: {failed}, completed: {completed}.")
        self.failed, self.completed = failed, completed


def fetch_photos(project, images, *, recheck=None, workers=PHOTO_WORKERS, checksums=None, timings=None):
    """Download privately and promote only bytes covered by a later live check.

    The caller supplies a verified, owner-specific inventory. Its recheck must
    reject changed scope or versions. Without one we compare live object versions.
    recheck_s includes work concurrent with transfer_s. Only final_recheck_s
    measures the extra wait after the last transfer.
    """
    started = monotonic()
    from PIL import Image
    checksums = dict(checksums or {})
    for name, version in images.items():
        _require(ex._photo_name(name) and version and version[0] and 0 < version[1] <= OBJECT_LIMIT)
    images = {k: tuple(v) for k, v in images.items()}
    local = dict(reusable_photos(project, images, checksums=checksums))
    cache = project.cache_root / "photos"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    pending = deque(k for k in images if k not in local)
    failed = rechecks = 0
    recheck_s = final_recheck_s = 0.0
    last_transfer = started
    staged = []

    def verify():
        nonlocal rechecks, recheck_s
        before = monotonic()
        rechecks += 1
        try:
            if recheck is not None:
                _require(recheck() is not False)
            else:
                with project.connection() as db:
                    inventory = project.files(db)
                _require(all(tuple(inventory.get(k, ())) == v for k, v in images.items()))
            return before
        finally:
            recheck_s += monotonic() - before

    def promote(batch):
        for path, target in batch:
            path.replace(target)
            local[path.name] = target

    def fetch(name):
        path = Path(temp) / name
        project.download(path, name)
        version = images[name]
        _require(not path.is_symlink() and path.stat().st_size == version[1])
        body = _bytes(path)
        digest = sha256(body).hexdigest()
        _require(checksums.get(name, digest) == digest)
        # Apply the same JPEG bounds and full decode as ex._photos before reuse.
        with Image.open(BytesIO(body)) as image:
            _require(image.format == "JPEG" and image.width * image.height <= 16_777_216)
            image.load()
        path.chmod(0o600)
        return path, cache / _filename(project, _object_key(project, name, version), digest)

    # A crash may leave a private staging directory. It is never scanned for hits.
    try:
        with (TemporaryDirectory(dir=project.cache_root, prefix=".staged-photos-") as temp,
              ThreadPoolExecutor(max_workers=workers) as pool, ThreadPoolExecutor(max_workers=1) as verifier):
            active, probe, confirmed = set(), None, started
            while active or pending:
                if probe is not None and probe.done():
                    confirmed = probe.result()
                    promote(batch)
                    probe = None
                if probe is None and monotonic() >= confirmed + PHOTO_CHECK_INTERVAL:
                    # A snapshot taken now says nothing about later arrivals.
                    batch, staged = staged, []
                    probe = verifier.submit(verify)
                cutoff = confirmed + PHOTO_MAX_STALENESS
                while (pending and len(active) < workers
                       and monotonic() < cutoff and not (probe and probe.done())):
                    active.add(pool.submit(fetch, pending.popleft()))
                if not active and not pending:
                    break
                if probe is not None:
                    # Pause only new submissions if the check runs long. Always
                    # wake on its verdict, even while every transfer is busy.
                    timeout = cutoff - monotonic()
                    done, _ = wait(active | {probe}, timeout=timeout if timeout > 0 else None,
                                   return_when=FIRST_COMPLETED)
                    done.discard(probe)
                else:
                    timeout = max(0, confirmed + PHOTO_CHECK_INTERVAL - monotonic())
                    done, _ = wait(active, timeout=timeout, return_when=FIRST_COMPLETED)
                active.difference_update(done)
                for future in done:
                    try:
                        result = future.result()
                    except Exception:
                        failed += 1
                    else:
                        staged.append(result)
                    last_transfer = monotonic()

            # Never infer approval of later files from an outstanding callback.
            before = monotonic()
            try:
                if probe is not None:
                    probe.result()
                    promote(batch)
                verifier.submit(verify).result()
            finally:
                final_recheck_s = monotonic() - before
            promote(staged)
    finally:
        if timings is not None:
            timings.update(transfer_s=last_transfer - started, rechecks=rechecks,
                           recheck_s=recheck_s, final_recheck_s=final_recheck_s)
    if failed:
        raise PhotoDownloadError(failed, len(local))
    return local


def discard_photos(project):
    """The final job now has its own links to the verified bytes."""
    controls = project.cache_root / "control"
    _require(not controls.is_symlink())
    with _MANIFEST_LOAD:
        pages = [p for p in controls.glob("manifest-*.json") if is_manifest_page(p.name)]
        for folder in (project.cache_root / "photos", controls / MANIFEST, *pages):
            if folder.exists():
                shutil.rmtree(folder)
