"""Exercise the worker inspection offline, including both build paths."""
from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import check_worker_scans
import inspect_images
import native_inventory
import worker_components as check


ACCOUNT = "123456789012"
RECORD = json.loads((inspect_images.HERE / "pilot-closed.json").read_text())
PREVIOUS = RECORD["previous_installation"]


def sample(worker="profile", extra=()):
    packages = ["perl-base", *extra]
    if worker == "profile":
        packages += ["tesseract-ocr", "libtiff6"]
    status = "".join(f"Package: {p}\nStatus: install ok installed\nVersion: 1.2\n\n" for p in packages)
    return {check.ENTRIES[worker]: b"", "usr/local/bin/python": b"", check.STATUS: status.encode()}


def archive(files):
    buf = BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as writer:
        for name, content in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            writer.addfile(entry, BytesIO(content))
    buf.seek(0)
    return buf


class WorkerComponents(unittest.TestCase):
    def test_debian_bash_completions_are_not_executables(self):
        bins = {"usr/bin/" + n: (0o700, 0) for n in ("mount", "umount", "nsenter")}
        extra = {"usr/share/bash-completion/completions/" + n: (0o644, 0)
                 for n in ("mount", "umount", "nsenter")}

        def check_tools(paths):
            files = {name: b"fixture" for name in paths}
            files["lib/libsqlite3.so.0"] = b"\x7fELFENABLE_FTS5"
            with tarfile.open(fileobj=archive(files), mode="r:") as image, patch(
                    "native_inventory.needed", return_value=[]):
                for name, (mode, uid) in paths.items():
                    image.getmember(name).mode = mode
                    image.getmember(name).uid = uid
                return native_inventory.inventory(image, check_tools=True)["utilities"]

        self.assertEqual(check_tools(bins), {path: "0o700" for path in bins})
        paths = bins | extra
        self.assertEqual(check_tools(paths), {path: oct(mode) for path, (mode, _) in paths.items()})
        for wrong in ({"usr/bin/mount": (0o4755, 0)}, {"usr/bin/nsenter": (0o700, 65534)},
                      {"usr/share/bash-completion/completions/mount": (0o755, 0)},
                      {"usr/share/bash-completion/completions/umount": (0o644, 65534)},
                      {"usr/local/bin/nsenter": (0o644, 0)}):
            with self.subTest(wrong=wrong), self.assertRaisesRegex(ValueError, "Unexpected utility"):
                check_tools(paths | wrong)
        with self.assertRaisesRegex(ValueError, "Missing protected tools"):
            check_tools(extra)

    def test_native_report_is_static_and_keeps_path_and_mode(self):
        fixture = {"usr/bin/mount": b"\x7fELF", "lib/libsqlite3.so.0": b"\x7fELFENABLE_FTS5",
                   "lib/libxml2.so": b"INPUT(x)", "lib/sasl2/libdigestmd5.so": b""}
        with tarfile.open(fileobj=archive(fixture), mode="r|") as image, patch(
                "native_inventory.subprocess.check_output",
                return_value="0x0001 (NEEDED) Shared library: [libmount.so.1]") as readelf:
            report = native_inventory.inventory(image)
        self.assertEqual(readelf.call_count, 2)
        self.assertEqual(readelf.call_args.args[0][:2], ["readelf", "-d"])
        self.assertEqual(report["utilities"], {"usr/bin/mount": "0o644"})
        self.assertEqual(report["sqlite_fts5"], {"lib/libsqlite3.so.0": True})
        self.assertEqual(report["native_links"]["usr/bin/mount"], ["libmount.so.1"])
        self.assertEqual(report["optional_files"], ["lib/sasl2/libdigestmd5.so"])

    def candidate(self, *, extra=None, symlinks=None, hardlinks=None, dependencies=None, worker="profile"):
        lib = "usr/lib/x86_64-linux-gnu/"
        files = {lib + "libsqlite3.so.0": 0o644}
        files["usr/local/lib/python/site-packages/psycopg_binary.libs/ldap.so"] = 0o755
        links = {"bin": "usr/bin", "lib": "usr/lib", "lib64": "usr/lib64"}
        graph = {"usr/local/lib/python/site-packages/psycopg_binary.libs/ldap.so": ["libsasl2-private.so.3"]}
        if worker == "profile":
            files.update({"usr/bin/tesseract": 0o755, lib + "libleptonica.so.6.0.0": 0o644,
                          lib + "libc.so.6": 0o755, lib + "ld-linux-x86-64.so.2": 0o755})
            links.update({lib + "libleptonica.so.6": "libleptonica.so.6.0.0",
                          "usr/lib64/ld-linux-x86-64.so.2": "/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2"})
            graph.update({"usr/bin/tesseract": ["libleptonica.so.6", "libc.so.6"],
                          lib + "libleptonica.so.6.0.0": ["libc.so.6"],
                          lib + "libc.so.6": ["ld-linux-x86-64.so.2"]})
        graph.update(dependencies or {})
        stream = BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as out:
            for path, mode in (files | (extra or {})).items():
                entry = tarfile.TarInfo(path)
                data = b"\x7fELF" + path.encode()
                entry.mode = mode
                entry.size = len(data)
                out.addfile(entry, BytesIO(data))
            for kind, mapping in [(tarfile.SYMTYPE, links | (symlinks or {})), (tarfile.LNKTYPE, hardlinks or {})]:
                for path, target in mapping.items():
                    entry = tarfile.TarInfo(path)
                    entry.type = kind
                    entry.linkname = target
                    out.addfile(entry)
        stream.seek(0)
        with tarfile.open(fileobj=stream, mode="r|") as image, patch(
                "native_inventory.needed", side_effect=lambda data: graph.get(data[4:].decode(), [])):
            return native_inventory.inventory(image, check_tools=True, worker=worker)

    def test_static_ocr_walks_system_symlinks_and_ignores_private_wheels(self):
        result = self.candidate()
        self.assertEqual(result["privileged_executables"], [])
        self.assertEqual(result["utilities"], {})
        self.assertEqual(result["ocr_closure"], ["usr/bin/tesseract",
            "usr/lib/x86_64-linux-gnu/ld-linux-x86-64.so.2", "usr/lib/x86_64-linux-gnu/libc.so.6",
            "usr/lib/x86_64-linux-gnu/libleptonica.so.6.0.0"])
        self.assertNotIn("ocr_closure", self.candidate(worker="stickers"))

    def test_ocr_missing_ambiguous_and_unwanted_transitive_dependencies(self):
        for library in ("libarchive.so.13", "libcurl.so.4", "libldap.so.2", "libsasl2.so.2", "libxml2.so.2",
                        "libexpat.so.1", "libicuuc.so.76", "libfontconfig.so.1", "libtesseract.so.5",
                        "libtiff.so.6", "libopenjp2.so.7", "libopenjp2-fedcba98.so.2.5.4"):
            with self.subTest(library=library), self.assertRaisesRegex(ValueError, "Unexpected OCR dependency"):
                self.candidate(dependencies={"usr/lib/x86_64-linux-gnu/libleptonica.so.6.0.0": [library]})
        for changes in ({"dependencies": {"usr/bin/tesseract": []}},
                        {"dependencies": {"usr/bin/tesseract": ["libleptonica.so.6", "libmissing.so.1"]}},
                        {"extra": {"usr/local/lib/libc.so.6": 0o644}},
                        {"extra": {"usr/lib/libtesseract.so.5": 0o644}},
                        {"symlinks": {"usr/lib/x86_64-linux-gnu/libleptonica.so.6": "libicuuc.so.76"},
                         "extra": {"usr/lib/x86_64-linux-gnu/libicuuc.so.76": 0o644}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.candidate(**changes)

    def test_reject_privileged_executables_and_disguised_utility_links(self):
        for worker in ("profile", "stickers"):
            for mode in (0o4755, 0o2700, 0o6111, 0o2644):
                with self.subTest(mode=mode, worker=worker), self.assertRaisesRegex(ValueError, "Privileged"):
                    self.candidate(worker=worker, extra={"usr/bin/other": mode})
            for changes in ({"symlinks": {"opt/x": "../bin/mount"}},
                            {"symlinks": {"opt/y": "/bin/nsenter", "opt/x": "y"}},
                            {"symlinks": {"usr/local/bin/mount": "/bin/other"}},
                            {"symlinks": {"bin/other": "/usr/bin/perl5.40.1"}},
                            {"symlinks": {"usr/lib/codec": "libtiff.so.6"}},
                            {"hardlinks": {"usr/bin/unexpected": "usr/bin/umount"}}):
                with self.subTest(changes=changes, worker=worker), self.assertRaisesRegex(ValueError, "alias"):
                    self.candidate(worker=worker, **changes)

    def test_minimal_runtime_forbids_legacy_files_and_system_codecs(self):
        for worker in ("profile", "stickers"):
            for filename in ("mount", "umount", "nsenter", "tiffcrop", "tiff2pdf", "tiffinfo",
                             "fax2tiff", "perl", "perl5.40.1", "libperl.so", "CPAN/Meta/YAML.pm",
                             "Module/Load.pmc", "libmount.so.1", "libtiff.so.6", "libopenjp2.so.7",
                             "libopenjp2-deadbeef.so.2.5.4"):
                with self.subTest(filename=filename, worker=worker), self.assertRaises(ValueError):
                    self.candidate(worker=worker, extra={"usr/bin/" + filename: 0o700})
            with self.assertRaisesRegex(ValueError, "system image codec"):
                self.candidate(worker=worker, dependencies={"usr/lib/x86_64-linux-gnu/libsqlite3.so.0":
                                                           ["libtiff.so.6"]})

    def test_pillow_private_codecs_are_scoped_and_reported(self):
        base = "usr/local/lib/python3.12/site-packages/"
        folder = base + "pillow.libs/"
        libs = ["libopenjp2-abcdef12.so.2.5.4", "libtiff-01abcde2.so.6.1.0"]
        module = base + "PIL/_imaging.so"
        extra = {folder + name: 0o755 for name in libs}
        extra[module] = 0o755
        for worker in ("profile", "stickers"):
            result = self.candidate(worker=worker, extra=extra, dependencies={module: libs})
            self.assertEqual(result["pillow_private_codecs"], [folder + n for n in libs])
            self.assertEqual(result["native_links"][module], libs)
            for bad in ({"extra": {folder + "libtiff.so.6": 0o755}},
                        {"extra": {folder + libs[0]: 0o777}},
                        {"symlinks": {folder + libs[0]: "/usr/lib/codec.so"}},
                        {"symlinks": {"usr/lib/codec.so": "/" + folder + libs[0]}}):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    self.candidate(worker=worker, **bad)

    def test_readelf_errors_and_malformed_dynamic_entries_fail_closed(self):
        with patch("native_inventory.subprocess.check_output", side_effect=subprocess.CalledProcessError(1, "readelf")):
            with self.assertRaises(subprocess.CalledProcessError):
                native_inventory.needed(b"bad")
        for invalid in ("", "There is no dynamic section", "0x0001 (NEEDED) unreadable\n0x0000 (NULL) 0"):
            with patch("native_inventory.subprocess.check_output", return_value=invalid):
                with self.assertRaisesRegex(ValueError, "Incomplete dynamic"):
                    native_inventory.needed(b"bad")

    def test_installed_release_has_verified_source_destination_and_closed_rules(self):
        verified = json.loads((inspect_images.HERE / RECORD["release_evidence"]).read_text())
        baseline = json.loads((inspect_images.HERE / "minimal-verified.json").read_text())
        self.assertEqual(verified["sourceZipSHA256"], baseline["sourceZipSHA256"])
        self.assertEqual(RECORD["source_zip_sha256"], verified["sourceZipSHA256"])
        self.assertEqual(verified["builderCleanup"], "DELETE_COMPLETE")
        self.assertEqual(verified["build"]["status"], "SUCCEEDED")
        for lane, repo in inspect_images.REPOS.items():
            row = verified["scans"][lane]
            stack = RECORD["stacks"][lane]
            self.assertEqual(row["contextZipSHA256"], baseline["scans"][lane]["contextZipSHA256"])
            self.assertEqual(row["digest"], stack["worker_image"])
            self.assertEqual(len(row["tasks"]), stack["task_definitions"])
            self.assertEqual(stack["rule"], "DISABLED")
            self.assertEqual([stack[key] for key in ("services", "running", "pending")], [0, 0, 0])
            counts = check_worker_scans.check_scan(row["ecrResponse"], repo, row["digest"], row["pushed"])
            self.assertEqual(counts, stack["scan_findings"])
            self.assertEqual((row["critical"], row["high"]), (0, 0))

    def test_prior_review_matches_both_release_digests_and_all_critical_and_high_findings(self):
        review = json.loads((inspect_images.HERE / "worker-image-review.json").read_text())
        native = json.loads((inspect_images.HERE / "worker-native-review.json").read_text())
        self.assertEqual(set(native["cleanup"].values()), {"DELETE_COMPLETE"})
        self.assertEqual(review["release_source_sha256"], PREVIOUS["source_zip_sha256"])
        self.assertEqual(review["inspection"]["build_status"], "SUCCEEDED")
        self.assertEqual(set(review["images"]), set(inspect_images.REPOS))
        for lane, image in review["images"].items():
            self.assertEqual(native["images"][lane]["digest"], image["digest"])
            self.assertEqual(image["digest"], PREVIOUS["stacks"][lane]["worker_image"])
            self.assertEqual(image["scan_status"], "COMPLETE")
            self.assertEqual(image["scan_counts"], PREVIOUS["stacks"][lane]["scan_findings"])
            self.assertEqual(image["inventory"]["worker"], lane)
            for severity in ("critical", "high"):
                findings = [cve for group in image[severity].values() for cve in group]
                self.assertEqual(len(findings), image["scan_counts"][severity.upper()])

    def test_build_and_stopped_container_agree(self):
        for lane in inspect_images.REPOS:
            files = sample(lane)
            with TemporaryDirectory() as tmp:
                for path, content in files.items():
                    dest = Path(tmp) / path
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(content)
                report = check.inspect(lane, check.filesystem(Path(tmp)))
            self.assertEqual(report, check.inspect(lane, check.exported(archive(files))))
            self.assertIn("perl-base", report["installed"])
            self.assertEqual("libtiff6" in report["installed"], lane == "profile")
            self.assertEqual(len(report["absent"]), 3)

    def test_security_rehearsal_preserves_all_findings_and_closed_release(self):
        report = json.loads((inspect_images.HERE / "security-verified.json").read_text())
        self.assertFalse(report["releaseApproved"])
        self.assertEqual(report["build"]["status"], "SUCCEEDED")
        self.assertEqual(report["cleanup"]["stack"], "DELETE_COMPLETE")
        self.assertEqual(set(report["cleanup"]["resources"].values()), {"DELETE_COMPLETE"})
        self.assertEqual(report["cleanup"]["sourceObjectsAfterRemoval"], 0)
        self.assertEqual(set(report["scans"]), {"profile", "stickers"})
        for lane, scan in report["scans"].items():
            installed = report["installedPilot"][lane]
            self.assertNotIn(scan["digest"], [t[1] for t in installed["tasks"]])
            self.assertEqual([r[0] for r in installed["rules"]], ["DISABLED"])
            self.assertEqual(scan["state"], "COMPLETE")
            self.assertEqual(scan["components"]["worker"], lane)
            self.assertEqual(scan["native"]["privileged_executables"], [])
            self.assertEqual(scan["counts"], {severity: sum(len(ids) for ids in packages.values())
                                              for severity, packages in scan["findings"].items()})
            self.assertEqual("ocr_closure" in scan["native"], lane == "profile")

    def test_minimal_rebuild_matches_both_pushes_and_keeps_pilot_closed(self):
        report = json.loads((inspect_images.HERE / "minimal-verified.json").read_text())
        self.assertFalse(report["releaseApproved"])
        self.assertEqual(report["build"]["status"], "SUCCEEDED")
        self.assertEqual(report["build"]["scanType"], "ECR BASIC")
        self.assertRegex(report["sourceZipSHA256"], r"^[a-f0-9]{64}$")
        self.assertEqual(report["cleanup"]["stack"], "DELETE_COMPLETE")
        self.assertEqual(report["cleanup"]["sourceObjectsAfterRemoval"], 0)
        self.assertEqual(len(report["cleanup"]["resources"]), 7)
        self.assertEqual(set(report["cleanup"]["resources"].values()), {"DELETE_COMPLETE"})
        self.assertEqual(set(report["scans"]), {"profile", "stickers"})
        self.assertEqual(len({s["digest"] for s in report["scans"].values()}), 2)
        for lane, scan in report["scans"].items():
            self.assertEqual(scan["state"], "COMPLETE")
            self.assertRegex(scan["digest"], r"^sha256:[a-f0-9]{64}$")
            self.assertEqual(scan["pushedDigest"], scan["digest"])
            repo = "written-campus-staging/rebuild-" + report["build"]["id"].split(":")[0].split("-")[-1]
            self.assertEqual(check_worker_scans.check_scan(scan["ecrResponse"], repo + "/" + lane,
                                                          scan["digest"], scan["pushedAt"]), scan["counts"])
            self.assertGreaterEqual(datetime.fromisoformat(scan["completed"]),
                                    datetime.fromisoformat(scan["pushedAt"]))
            self.assertIsNotNone(datetime.fromisoformat(scan["dbUpdated"]).tzinfo)
            self.assertEqual(scan["findings"], [])
            self.assertEqual(scan["counts"], {})
            self.assertEqual((scan["critical"], scan["high"]), (0, 0))
            components = scan["components"]
            self.assertEqual(components["worker"], lane)
            self.assertEqual(components["installed"].keys(), components["sources"].keys())
            self.assertTrue(check.COMMON <= components["installed"].keys())
            self.assertEqual(check.OCR in components["installed"], lane == "profile")
            self.assertFalse({"perl", "tiff", "util-linux"} & set(components["sources"].values()))
            self.assertEqual(scan["native"]["privileged_executables"], [])
            self.assertEqual(scan["native"]["utilities"], {})
            self.assertEqual("ocr_closure" in scan["native"], lane == "profile")
            installed = report["installedPilot"][lane]
            self.assertEqual([r[0] for r in installed["rules"]], ["DISABLED"])
            self.assertEqual({t[1] for t in installed["tasks"]}, {PREVIOUS["stacks"][lane]["worker_image"]})
            self.assertNotIn(scan["digest"], [t[1] for t in installed["tasks"]])
            cluster, = installed["clusters"]
            self.assertEqual(cluster, dict(activeServicesCount=0, pendingTasksCount=0, runningTasksCount=0))

    def test_reject_unverified_scans_and_severe_matches(self):
        source = json.loads((inspect_images.HERE / "minimal-verified.json").read_text())["scans"]["profile"]
        row = source["ecrResponse"]
        details = row["imageScanFindings"]

        def check_row(data):
            return check_worker_scans.check_scan(data, row["repositoryName"], source["digest"], source["pushedAt"])

        for changed in ({"nextToken": "more"}, {"repositoryName": "different"},
                        {"imageScanStatus": {"status": "UNSUPPORTED_IMAGE"}},
                        {"imageId": {"imageDigest": "sha256:" + "1" * 64}}):
            with self.assertRaises(ValueError):
                check_row({**row, **changed})
        for changed in ({"findings": None}, {"findingSeverityCounts": {"HIGH": 1}},
                        {"imageScanCompletedAt": "2025-01-01T00:00:00Z"},
                        {"findings": [{"severity": "HIGH"}]}, {"enhancedFindings": [{}]}):
            with self.assertRaises(ValueError):
                check_row({**row, "imageScanFindings": {**details, **changed}})
        for severity in ("CRITICAL", "HIGH", "UNDEFINED", "MEDIUM"):
            counts = {severity: 1}
            data = {**row, "imageScanFindings": {**details, "findings": [{"severity": severity}],
                                                "findingSeverityCounts": counts}}
            if severity == "MEDIUM":
                self.assertEqual(check_row(data), counts)
            else:
                with self.assertRaises(ValueError):
                    check_row(data)

    def test_packages_files_and_partial_results_cannot_pass(self):
        for package in ("libtiff-tools", "perl-modules-5.40", "libmodule-load-perl", "libcpan-meta-yaml-perl"):
            with self.assertRaisesRegex(ValueError, "package"):
                check.inspect("profile", sample(extra=[package]).items())
        for path in ("opt/perl/Module/Load.pm", "usr/bin/tiffcrop", "CPAN/Meta/YAML.pmc", "../bad"):
            with self.assertRaises(ValueError):
                check.inspect("profile", check.exported(archive({**sample(), path: b""})))
        for files in (sample("stickers"), {**sample(), check.STATUS: b""}, {}):
            with self.assertRaises(ValueError):
                check.inspect("profile", check.exported(archive(files)))

    def minimal(self, worker="profile", extra=()):
        files = {check.ENTRIES[worker]: b"job", "usr/local/bin/python": b"python",
                 "etc/os-release": b"ID=debian", "etc/ssl/certs/ca-certificates.crt": b"PEM"}
        packages = check.COMMON | {"zlib1g"} | set(extra)
        if worker == "profile":
            packages.update(check.PROFILE)
            files.update({"usr/bin/tesseract": b"binary", "usr/bin/timeout": b"binary",
                          "usr/share/tesseract-ocr/5/tessdata/eng.traineddata": b"data"})
            for name in check.LOCAL:
                files[f"usr/share/doc/{name}/copyright"] = b"license"
        status = ""
        for name in sorted(packages):
            version, source = check.LOCAL.get(name, ("1.2", "glibc" if name == "libc6" else None))
            status += f"Package: {name}\nStatus: install ok installed\nArchitecture: amd64\nVersion: {version}\n"
            if source:
                status += f"Source: {source}\n"
            status += "\n"
            files[check.INFO + name + ".list"] = b"/usr/example\n"
        files[check.STATUS] = status.encode()
        return files

    def verify(self, files, worker="profile"):
        return check.inspect(worker, check.exported(archive(files)), candidate=True)

    def test_candidate_inventory_includes_every_debian_record_and_source(self):
        for worker in ("profile", "stickers"):
            files = self.minimal(worker)
            with TemporaryDirectory() as tmp:
                for path, data in files.items():
                    dest = Path(tmp, path)
                    dest.parent.mkdir(exist_ok=True, parents=True)
                    dest.write_bytes(data)
                report = check.inspect(worker, check.filesystem(Path(tmp)), candidate=True)
            self.assertEqual(report, self.verify(files, worker))
            self.assertEqual(report["sources"]["libc6"], "glibc")
            self.assertEqual(report["sources"]["zlib1g"], "zlib1g")
            self.assertEqual(report["installed"].keys(), report["sources"].keys())
            self.assertEqual(check.OCR in report["installed"], worker == "profile")
            if worker == "profile":
                for package, (version, source) in check.LOCAL.items():
                    self.assertEqual(report["installed"][package], version)
                    self.assertEqual(report["sources"][package], source)

    def test_candidates_require_the_reduced_runtime_and_complete_ocr_package(self):
        for package in ("libxml2", "libicu76", "libldap2", "libsasl2-2", "libexpat1", "libcurl4t64",
                        "libfontconfig1", "libarchive13t64", "libtesseract5", "cmake", "g++",
                        "perl-base", "libtiff6", "util-linux", "libmount1", "libopenjp2-7"):
            with self.subTest(package=package), self.assertRaises(ValueError):
                self.verify(self.minimal(extra=[package]))
        original = self.minimal()
        for path in original:
            files = original.copy()
            del files[path]
            with self.subTest(omitted=path), self.assertRaises(ValueError):
                self.verify(files)
        for path in ("usr/bin/mount", "bin/nsenter", "bin/umount", "lib/libtiff.so.6", "usr/bin/perl",
                     "usr/lib/sasl2/libdigestmd5.so", "usr/lib/perl5/File.pm", "usr/bin/tiffcrop",
                     check.INFO + "orphan.list"):
            with self.subTest(added=path), self.assertRaises(ValueError):
                self.verify({**original, path: b"unexpected"})
        with self.assertRaises(ValueError):
            self.verify(self.minimal("stickers", ["tesseract-ocr-eng"]), "stickers")

    def test_candidate_rejects_stale_duplicate_and_forbidden_source_records(self):
        files = self.minimal()
        raw = files[check.STATUS]
        for before, after in ((b"Source: glibc", b"Source: util-linux (2.41.5-0+deb13u1)"),
                              (b"Source: glibc", b"Source: perl"), (b"Source: glibc", b"Source: tiff"),
                              (b"Source: glibc", b"Source: glibc\nSource: glibc"),
                              (b"install ok installed", b"deinstall ok config-files"),
                              (b"5.5.0-1+written2", b"5.5.0-1+written1"),
                              (b"leptonlib (1.84.1-4)", b"leptonlib (1.84.1-3)"),
                              (b"Architecture: amd64", b"Architecture: arm64")):
            self.assertIn(before, raw)
            with self.subTest(after=after), self.assertRaises(ValueError):
                self.verify({**files, check.STATUS: raw.replace(before, after, 1)})
        with self.assertRaisesRegex(ValueError, "Duplicate package"):
            self.verify({**files, check.STATUS: raw + raw})

    def test_component_check_follows_last_copy_in_both_recipes(self):
        root = inspect_images.HERE.parent
        for lane, recipe in (("profile", root / "campus/profile/Dockerfile"),
                             ("stickers", root / "stickers/Dockerfile")):
            text = recipe.read_text().split("\nFROM scratch\n")[-1]
            guard = 'RUN --network=none ["python", "-IB", "aws/campus/worker_components.py", "' + lane + '"]'
            self.assertIn("COPY --from=runtime-builder /rootfs/ /", text)
            self.assertLess(text.rindex("COPY "), text.index(guard))
            self.assertLess(text.index(guard), text.index("USER 65534:65534"))
            self.assertIn("RUN --network=none", text.split("USER 65534:65534")[-1])

    def test_scoped_temporary_inspector(self):
        doc = inspect_images.template(ACCOUNT, RECORD)
        resources = doc["Resources"]
        self.assertEqual(set(resources), {"Logs", "Project", "Inspector"})
        role = resources["Inspector"]["Properties"]
        trust, = role["AssumeRolePolicyDocument"]["Statement"]
        self.assertEqual(trust["Condition"]["StringEquals"]["aws:SourceAccount"], ACCOUNT)
        self.assertTrue(trust["Condition"]["ArnEquals"]["aws:SourceArn"]["Fn::Sub"].endswith(
            "project/${AWS::StackName}"))
        logs, token, pull = role["Policies"][0]["PolicyDocument"]["Statement"]
        self.assertEqual(logs["Resource"], {"Fn::GetAtt": ["Logs", "Arn"]})
        self.assertEqual(token["Action"], "ecr:GetAuthorizationToken")
        self.assertEqual(set(pull["Action"]), {"ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer",
                                              "ecr:BatchCheckLayerAvailability"})
        self.assertEqual(pull["Resource"], [f"arn:aws:ecr:us-east-1:{ACCOUNT}:repository/{name}"
                                            for name in inspect_images.REPOS.values()])
        project = resources["Project"]["Properties"]
        self.assertEqual(project["Source"]["Type"], "NO_SOURCE")
        self.assertFalse(project["Environment"]["PrivilegedMode"])
        self.assertEqual(project["Artifacts"]["Type"], "NO_ARTIFACTS")
        remote, = json.loads(project["Source"]["BuildSpec"])["phases"]["build"]["commands"]
        local = inspect_images.script(ACCOUNT, RECORD, pull=False)
        self.assertNotIn("docker pull", local)
        self.assertNotIn("aws ecr", local)
        self.assertEqual(remote.count("docker pull"), 2)
        for script in (remote, local):
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)
            self.assertNotRegex(script, r"docker (?:start|run|push|build)|aws (?:ecs|secretsmanager|bedrock)")
            self.assertEqual(script.count('\ndocker export "$container"'), 2)
            self.assertEqual(script.count("docker create --pull never"), 2)
            for lane, repo in inspect_images.REPOS.items():
                self.assertIn(repo + "@" + RECORD["stacks"][lane]["worker_image"], script)
                self.assertIn(f'--export {lane} --candidate', script)
                self.assertIn(f'--check-tools --worker {lane}', script)

    def test_forbid_mutable_or_untrusted_input(self):
        for value in ("latest", "sha256:" + "0" * 64 + "\nfalse"):
            record = json.loads(json.dumps(RECORD))
            record["stacks"]["profile"]["worker_image"] = value
            with self.assertRaises(ValueError):
                inspect_images.template(ACCOUNT, record)
        with self.assertRaises(ValueError):
            inspect_images.template(ACCOUNT + ";", RECORD)


if __name__ == "__main__":
    unittest.main()
