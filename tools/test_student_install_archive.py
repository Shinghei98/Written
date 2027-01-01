"""Isolated signed-install packaging tests with fake component metadata."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import plistlib
from unittest import TestCase
from unittest.mock import patch

from tools import student_install_archive as build


class Install(TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.base = Path(scratch.name)
        self.folder = self.base / "work"
        self.folder.mkdir()
        self.enterContext(patch.dict(os.environ, {
            "WRITTEN_STUDENT_PROJECT": "a"*20,
            "WRITTEN_STUDENT_PUBLISHABLE_KEY": "sb_publishable_"+"x"*32,
        }))
        self.enterContext(patch.object(build.student, "written_bindings",
                                       return_value=("a"*20, "sb_publishable_"+"x"*32, "b"*20)))

    def test_local_signed_install_no_upload_profile_changes_or_archive_move(self):
        packages = self.base / "SourcePackages"
        command = build.command(self.folder, packages)
        self.assertEqual(command[-1], "install")
        self.assertEqual(command[command.index("-configuration")+1], "Release")
        self.assertEqual(command[command.index("-clonedSourcePackagesDirPath")+1], str(packages))
        self.assertIn("-skipPackageUpdates", command)
        self.assertIn("-disableAutomaticPackageResolution", command)
        self.assertIn("DSTROOT="+str(self.folder / "Install"), command)
        self.assertIn("CURRENT_PROJECT_VERSION="+build.student.SOL_VERSION,command)
        self.assertIn("SWIFT_ACTIVE_COMPILATION_CONDITIONS="+build.student.build_flags(sol=True), command)
        self.assertNotRegex(" ".join(command), "allowProvisioning|exportArchive|CODE_SIGNING_ALLOWED|sb_publishable_|-archivePath")

    def test_snapshot_rejects_modified_sources_export_and_project_settings(self):
        files = {"Written/View.swift":b"example"}
        with patch.object(build, "inputs", return_value=files), patch.object(build,"ROOT", self.base):
            folder = build.snapshot()
            self.assertEqual(build.verify_inputs(folder),1)
            for filename, contents in [("Student.xcconfig", b"other"), ("Internal.plist", plistlib.dumps({})),
                                       ("source/Written/View.swift",b"changed")]:
                path = folder / filename
                original = path.read_bytes()
                path.write_bytes(contents)
                with self.assertRaises(ValueError):
                    build.verify_inputs(folder)
                path.write_bytes(original)
            files["Written/View.swift"] = b"changed after signing"
            with self.assertRaises(ValueError):
                build.verify_inputs(folder)

    def test_only_signed_products_and_corresponding_symbols_are_copied(self):
        app = self.folder / "Install/Applications/Written.app"
        symbols = self.folder / "DerivedData/Build/Intermediates.noindex/ArchiveIntermediates/Written/BuildProductsPath/Release-iphoneos"
        for path in (app, app / "PlugIns/NotificationService.appex"):
            path.mkdir(parents=True)
            (path / "Info.plist").write_bytes(plistlib.dumps(dict(
                CFBundleExecutable=path.stem,CFBundleShortVersionString="1.2.3")))
            (path / path.stem).write_bytes(b"unchanged")
            (symbols / (path.name+".dSYM")).mkdir(parents=True)
        (symbols / "Unused.appex.dSYM").mkdir()
        with patch.object(build, "verify_inputs"), patch.object(build.student,"verify_archive") as checks, \
                patch.object(build,"properties", return_value={"CFBundleShortVersionString":"1.2.3"}), \
                patch.object(build, "uuids",side_effect=[{"A"},{"A"},{"B"},{"B"}]):
            archive = build.assemble(self.folder)
            checks.assert_called_once_with(archive,signed=True,sol=True)
            self.assertNotIn("Distributions",build.metadata(archive / "Info.plist"))
            self.assertEqual((archive / "Products/Applications/Written.app/Written").read_bytes(), b"unchanged")
            self.assertEqual({i.name for i in (archive/"dSYMs").iterdir()},
                             {"Written.app.dSYM","NotificationService.appex.dSYM"})
            with patch.object(build,"uuids",side_effect=[{"A"},{"A"},{"B"},{"A"}]), self.assertRaisesRegex(ValueError,"symbols"):
                build.verify(self.folder)
            with self.assertRaises(FileExistsError):
                build.assemble(self.folder)
